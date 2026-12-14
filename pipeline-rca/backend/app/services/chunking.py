"""Type-aware chunking. Every chunk keeps a source reference (document, line range) and the asset keys
it mentions, so retrieved evidence is traceable and can be weighted by lineage distance."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.llm.sanitize import instruction_flags
from app.services.artifacts import Document, PipelineBundle
from app.graph.sql_analysis import unified_diff

MAX_CHARS = 1400


@dataclass
class ChunkDraft:
    content: str
    start_line: int | None
    end_line: int | None
    meta: dict = field(default_factory=dict)
    asset_keys: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


def _line_windows(text: str, size: int, overlap: int) -> list[ChunkDraft]:
    lines = text.splitlines()
    out: list[ChunkDraft] = []
    step = max(1, size - overlap)
    for start in range(0, max(1, len(lines)), step):
        window = lines[start:start + size]
        if not window:
            break
        out.append(ChunkDraft("\n".join(window)[: MAX_CHARS * 2], start + 1, start + len(window)))
        if start + size >= len(lines):
            break
    return out


def _paragraphs(text: str) -> list[ChunkDraft]:
    out: list[ChunkDraft] = []
    buf: list[str] = []
    start = 1
    line_no = 0
    for para in re.split(r"\n\s*\n", text):
        n_lines = para.count("\n") + 1
        if buf and sum(len(b) for b in buf) + len(para) > MAX_CHARS:
            out.append(ChunkDraft("\n\n".join(buf), start, line_no))
            buf, start = [], line_no + 1
        buf.append(para.strip())
        line_no += n_lines + 1
    if buf:
        out.append(ChunkDraft("\n\n".join(buf), start, line_no))
    return out


def chunk_document(doc: Document, bundle: PipelineBundle | None = None) -> list[ChunkDraft]:
    t = doc.doc_type
    if t in ("sql",):
        drafts = _line_windows(doc.content, 45, 8)
    elif t in ("log",):
        drafts = _line_windows(doc.content, 20, 4)
    elif t == "git_commits" and bundle is not None:
        drafts = []
        for c in bundle.commits:
            if c.get("source_doc") != doc.name:
                continue
            for f in c["files"]:
                diff = f.get("diff") or (unified_diff(f.get("before") or "", f.get("after") or "", f.get("path") or "file")
                                         if f.get("before") is not None or f.get("after") is not None else "")
                drafts.append(ChunkDraft(f"commit {c['sha']} by {c.get('author')} on {c.get('date')}\n"
                                         f"message: {c.get('message')}\nfile: {f.get('path')}\n{diff}"[: MAX_CHARS * 2],
                                         None, None, {"commit": c["sha"], "path": f.get("path")}))
    elif t in ("git_diff",):
        drafts = [ChunkDraft(p[: MAX_CHARS * 2], None, None)
                  for p in re.split(r"^(?=commit [0-9a-f]{7,40})", doc.content, flags=re.M) if p.strip()]
    elif t in ("dbt_manifest",) and bundle is not None:
        drafts = []
        for a in bundle.lineage.assets.values():
            if "dbt" in a.provenance:
                cols = ", ".join(c.get("name", "") for c in a.columns)
                drafts.append(ChunkDraft(f"dbt {a.asset_type} {a.key} ({a.name}): {a.description}\ncolumns: {cols}\n"
                                         f"tests: {', '.join(a.meta.get('tests', []))}", None, None, {"asset": a.key}))
    elif t in ("openlineage", "dq_results", "schema", "json", "git_commits", "lineage_manual"):
        drafts = _json_chunks(doc.content)
    elif t == "csv":
        lines = doc.content.splitlines()
        drafts = [ChunkDraft(f"CSV extract {doc.name}: {doc.meta.get('rows')} rows, columns {doc.meta.get('columns')}\n"
                             + "\n".join(lines[:15]), 1, min(15, len(lines)))]
    else:
        drafts = _paragraphs(doc.content)
    return [d for d in drafts if d.content.strip()]


def _json_chunks(text: str) -> list[ChunkDraft]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    if isinstance(data, dict):
        items = data.get("results") or data.get("snapshots") or data.get("commits") or [data]
        if not isinstance(items, list):
            items = [data]
    else:
        items = data
    out: list[ChunkDraft] = []
    buf: list[str] = []
    for i, item in enumerate(items):
        s = json.dumps(item, separators=(",", ":"), default=str)
        if buf and sum(len(b) for b in buf) + len(s) > MAX_CHARS:
            out.append(ChunkDraft("\n".join(buf), None, None))
            buf = []
        buf.append(s[: MAX_CHARS * 2])
    if buf:
        out.append(ChunkDraft("\n".join(buf), None, None))
    return out


def tag_assets(drafts: list[ChunkDraft], asset_keys: list[str], doc: Document) -> None:
    patterns = {k: re.compile(r"(?<![a-z0-9_])" + re.escape(k).replace("_", "[_.]") + r"(?![a-z0-9_])", re.I)
                for k in asset_keys}
    file_key = doc.meta.get("asset_key")
    for d in drafts:
        keys = {k for k, rx in patterns.items() if rx.search(d.content)}
        if file_key:
            keys.add(file_key)
        d.asset_keys = sorted(keys)
        d.flags = instruction_flags(d.content)
