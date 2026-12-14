"""Hybrid, dependency-aware retrieval.

score(chunk) = RRF(vector rank, BM25 rank) × dependency prior
  * vector:  FAISS IndexFlatIP over L2-normalised embeddings
  * keyword: BM25Okapi over identifier-aware tokens
  * prior:   chunks tied to assets on the incident's upstream lineage get boosted by hop distance;
             chunks tied only to assets outside the lineage are down-weighted. Disabled in ablations.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import faiss
import numpy as np
from rank_bm25 import BM25Okapi

from app.retrieval.embeddings import Embedder
from app.retrieval.tokenizer import tokenize

RRF_K = 60


@dataclass
class Chunk:
    id: str
    content: str
    source: dict  # {document, doc_type, start_line, end_line, ...}
    asset_keys: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    embedding: np.ndarray | None = None


@dataclass
class RetrievedChunk:
    chunk: Chunk
    score: float
    vector_rank: int | None
    bm25_rank: int | None
    dependency_weight: float

    def to_dict(self) -> dict:
        c = self.chunk
        return {"chunk_id": c.id, "content": c.content[:1500], "source": c.source, "asset_keys": c.asset_keys,
                "flags": c.flags, "score": round(self.score, 6), "vector_rank": self.vector_rank,
                "bm25_rank": self.bm25_rank, "dependency_weight": round(self.dependency_weight, 3)}


class HybridRetriever:
    def __init__(self, chunks: list[Chunk], embedder: Embedder):
        self.chunks = chunks
        self.embedder = embedder
        self._bm25 = BM25Okapi([tokenize(c.content) or ["_empty_"] for c in chunks]) if chunks else None
        self._index: faiss.Index | None = None
        if chunks:
            missing = [i for i, c in enumerate(chunks) if c.embedding is None or len(c.embedding) != embedder.dim]
            if missing:
                vecs = embedder.embed([chunks[i].content for i in missing])
                for j, i in enumerate(missing):
                    chunks[i].embedding = vecs[j]
            mat = np.vstack([c.embedding for c in chunks]).astype(np.float32)
            faiss.normalize_L2(mat)
            self._index = faiss.IndexFlatIP(mat.shape[1])
            self._index.add(mat)

    def search(self, query: str, *, top_k: int = 10, mode: str = "hybrid",
               dependency_distances: dict[str, int] | None = None, candidate_pool: int = 50) -> list[RetrievedChunk]:
        """mode: 'vector' | 'bm25' | 'hybrid'. dependency_distances=None disables the dependency prior."""
        if not self.chunks:
            return []
        n = len(self.chunks)
        pool = min(candidate_pool, n)
        vec_rank: dict[int, int] = {}
        bm_rank: dict[int, int] = {}
        if mode in ("vector", "hybrid") and self._index is not None:
            q = self.embedder.embed([query]).astype(np.float32)
            faiss.normalize_L2(q)
            _, idx = self._index.search(q, pool)
            vec_rank = {int(i): r for r, i in enumerate(idx[0]) if i >= 0}
        if mode in ("bm25", "hybrid") and self._bm25 is not None:
            scores = self._bm25.get_scores(tokenize(query) or ["_empty_"])
            order = np.argsort(-scores)[:pool]
            bm_rank = {int(i): r for r, i in enumerate(order) if scores[i] > 0}
        results: list[RetrievedChunk] = []
        for i in set(vec_rank) | set(bm_rank):
            base = 0.0
            if i in vec_rank:
                base += 1.0 / (RRF_K + vec_rank[i] + 1)
            if i in bm_rank:
                base += 1.0 / (RRF_K + bm_rank[i] + 1)
            w = dependency_weight(self.chunks[i].asset_keys, dependency_distances)
            results.append(RetrievedChunk(self.chunks[i], base * w, vec_rank.get(i), bm_rank.get(i), w))
        results.sort(key=lambda r: (-r.score, r.chunk.id))
        return results[:top_k]


def dependency_weight(asset_keys: list[str], distances: dict[str, int] | None) -> float:
    if distances is None:
        return 1.0
    if not asset_keys:
        return 0.8  # unattributed text: neutral-ish, slightly below lineage-linked evidence
    on_path = [distances[a] for a in asset_keys if a in distances]
    if not on_path:
        return 0.35
    return 1.0 + 1.0 / (1 + min(on_path))
