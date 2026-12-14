"""Identifier-aware tokenizer for BM25.

Technical text is full of identifiers (`fct_revenue`, `raw.transactions`, `order_type`, `SUM(`,
`ERR_CONN_TIMEOUT`). We keep the full identifier *and* its parts so that both exact and partial
matches score.
"""
from __future__ import annotations

import re

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_.$]*|\d+(?:\.\d+)?%?")
_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "was", "be", "by", "with", "as", "at",
         "it", "this", "that", "from", "are", "were", "has", "have", "had", "not", "but", "if", "then", "than"}


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for m in _TOKEN.finditer(text):
        tok = m.group(0).lower().rstrip(".")
        if not tok or tok in _STOP:
            continue
        out.append(tok)
        if "." in tok:
            parts = [p for p in tok.split(".") if p]
            out.extend(parts)
            out.append("_".join(parts))
        if "_" in tok:
            out.extend(p for p in tok.replace(".", "_").split("_") if p and p not in _STOP)
    return out
