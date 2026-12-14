"""Build a PipelineContext from parsed artifacts (evaluation) or from database rows (product)."""
from __future__ import annotations

from pathlib import Path

import networkx as nx
import numpy as np

from app.agents.context import PipelineContext
from app.core.config import get_settings
from app.llm.provider import LLMClient
from app.retrieval.embeddings import Embedder
from app.retrieval.hybrid import Chunk, HybridRetriever
from app.services.artifacts import PipelineBundle, add_file
from app.services.chunking import chunk_document, tag_assets
from app.sqlsafety.executor import ReadOnlyExecutor

ARTIFACT_DIRS = ("dbt_project", "lineage", "git", "logs", "schemas", "docs")


def bundle_from_directory(root: Path) -> PipelineBundle:
    """Load a scenario/demo directory. The manifest is parsed first so other files can be mapped to assets."""
    bundle = PipelineBundle()
    files = [p for d in ARTIFACT_DIRS for p in sorted((root / d).rglob("*")) if p.is_file()]
    files.sort(key=lambda p: (0 if p.name == "manifest.json" else 1 if p.suffix == ".sql" else 2, str(p)))
    for p in files:
        add_file(bundle, p.name if p.suffix != ".sql" else p.name, p.read_text(encoding="utf-8"))
    return bundle


def chunks_from_bundle(bundle: PipelineBundle) -> list[Chunk]:
    keys = list(bundle.lineage.assets)
    out: list[Chunk] = []
    for doc in bundle.documents:
        drafts = chunk_document(doc, bundle)
        tag_assets(drafts, keys, doc)
        for i, d in enumerate(drafts):
            out.append(Chunk(id=f"{doc.name}#{i}", content=d.content, asset_keys=d.asset_keys, flags=d.flags,
                             source={"document": doc.name, "doc_type": doc.doc_type, "start_line": d.start_line,
                                     "end_line": d.end_line, **d.meta}))
    return out


def context_from_bundle(bundle: PipelineBundle, warehouse: Path | None, embedder: Embedder, llm: LLMClient | None,
                        name: str = "scenario", chunks: list[Chunk] | None = None) -> PipelineContext:
    s = get_settings()
    g = bundle.lineage.build()
    runs = [r.__dict__ for r in bundle.lineage.runs]
    logs = [{"name": d.name, "content": d.content} for d in bundle.documents if d.doc_type == "log"]
    chunks = chunks if chunks is not None else chunks_from_bundle(bundle)
    return PipelineContext(
        name=name, graph=g, commits=bundle.commits, schema_snapshots=bundle.schema_snapshots, dq_results=bundle.dq_results,
        runs=runs, discrepancies=bundle.lineage.discrepancies(), logs=logs,
        retriever=HybridRetriever(chunks, embedder) if chunks else None,
        executor=ReadOnlyExecutor(warehouse, max_rows=s.diagnostic_row_limit, timeout_s=s.diagnostic_timeout_seconds),
        llm=llm)


def graph_from_rows(assets: list, deps: list) -> nx.DiGraph:
    g = nx.DiGraph()
    by_id = {}
    for a in assets:
        by_id[a.id] = a.key
        g.add_node(a.key, key=a.key, name=a.name, asset_type=a.asset_type, description=a.description, sql=a.sql_text,
                   file_path=a.file_path, columns=a.columns or [], metrics=a.metrics or [], provenance=a.provenance or [],
                   meta=a.meta or {})
    for d in deps:
        if d.upstream_asset_id in by_id and d.downstream_asset_id in by_id:
            g.add_edge(by_id[d.upstream_asset_id], by_id[d.downstream_asset_id], provenance=d.provenance or [])
    return g


def chunk_from_row(row, document) -> Chunk:
    emb = np.frombuffer(row.embedding, dtype=np.float32) if row.embedding else None
    return Chunk(id=str(row.id), content=row.content, asset_keys=row.asset_keys or [], flags=row.flags or [],
                 embedding=emb, source={"document": document.filename, "doc_type": document.doc_type,
                                        "document_id": str(document.id), "start_line": row.start_line,
                                        "end_line": row.end_line, **(row.meta or {})})
