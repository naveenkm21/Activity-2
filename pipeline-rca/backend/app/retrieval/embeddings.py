"""Embedding providers.

* `bge`     – BAAI/bge-small-en-v1.5 via sentence-transformers (384-d, runs on CPU).
* `hashing` – deterministic feature-hashing embedder (word + char-trigram features, 512-d).
              No download needed; much weaker semantically. Always reported as such.
* `auto`    – try `bge`, fall back to `hashing` if the model cannot be loaded (e.g. offline).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading

import numpy as np

from app.core.config import get_settings

log = logging.getLogger(__name__)
os.environ.setdefault("USE_TF", "0")
os.environ.setdefault("TRANSFORMERS_NO_TF", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
# BGE-small is a public model: never send a (possibly expired) stored Hugging Face token.
os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")


class Embedder:
    name: str
    dim: int

    def embed(self, texts: list[str]) -> np.ndarray:  # pragma: no cover - interface
        raise NotImplementedError


class HashingEmbedder(Embedder):
    def __init__(self, dim: int = 512):
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _features(self, text: str) -> list[str]:
        t = text.lower()
        words = re.findall(r"[a-z0-9_]+", t)
        feats = list(words)
        for w in words:
            feats.extend(w.split("_"))
            padded = f"#{w}#"
            feats.extend(padded[i:i + 3] for i in range(max(1, len(padded) - 2)))
        return feats

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for f in self._features(t):
                h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
                out[i, h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return out / norms


class BgeEmbedder(Embedder):
    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer  # heavy import, done lazily

        self.model = SentenceTransformer(model_name, device="cpu")
        self.dim = int(self.model.get_sentence_embedding_dimension())
        self.name = model_name.split("/")[-1]

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        v = self.model.encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(v, dtype=np.float32)


_lock = threading.Lock()
_instance: Embedder | None = None
_load_error: str | None = None


def get_embedder() -> Embedder:
    global _instance, _load_error
    with _lock:
        if _instance is not None:
            return _instance
        s = get_settings()
        provider = s.embedding_provider.lower()
        if provider in ("bge", "auto"):
            try:
                _instance = BgeEmbedder(s.embedding_model)
                log.info("embedding model loaded: %s", _instance.name)
                return _instance
            except Exception as e:  # noqa: BLE001
                _load_error = f"{type(e).__name__}: {e}"[:300]
                if provider == "bge":
                    raise
                log.warning("BGE embedder unavailable (%s); falling back to hashing embedder", _load_error)
        _instance = HashingEmbedder()
        return _instance


def embedder_status() -> dict:
    s = get_settings()
    return {"configured": s.embedding_provider, "model": s.embedding_model,
            "active": _instance.name if _instance else None, "load_error": _load_error}


def set_embedder_for_tests(e: Embedder | None) -> None:
    global _instance
    _instance = e
