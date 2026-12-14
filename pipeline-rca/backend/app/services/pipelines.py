"""Pipelines: provisioning (demo / sample scenarios / user-defined), evidence indexing and graph materialisation.

The pipeline's graph is *derived* from its documents (dbt manifest, OpenLineage events, manual lineage)
plus manual edges, using exactly the same parsing path as the evaluation harness.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import uuid
from pathlib import Path

import duckdb
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFound, ValidationFailed
from app.db.models import EvidenceChunk, EvidenceDocument, Pipeline, PipelineAsset, PipelineDependency, Project, User
from app.evaluation.runner import load_or_build
from app.evaluation.scenarios import catalog
from app.graph.lineage import graph_to_payload
from app.retrieval.embeddings import get_embedder
from app.services.artifacts import PipelineBundle, add_file, safe_filename, validate_text_payload
from app.services.chunking import chunk_document, tag_assets
from app.agents.builders import ARTIFACT_DIRS

log = logging.getLogger(__name__)
DEMO_SCENARIO = "filter_change_a"
_DOC_ORDER = {"dbt_manifest": 0, "lineage_manual": 1, "openlineage": 2, "sql": 3}


# ----------------------------------------------------------------------------------- ownership

def get_owned_pipeline(db: Session, user: User, pipeline_id: uuid.UUID) -> Pipeline:
    p = db.execute(select(Pipeline).join(Project).where(Pipeline.id == pipeline_id, Project.owner_id == user.id)).scalar_one_or_none()
    if p is None:
        raise NotFound("Pipeline not found")
    return p


def default_project(db: Session, user: User) -> Project:
    proj = db.execute(select(Project).where(Project.owner_id == user.id).order_by(Project.created_at)).scalars().first()
    if proj is None:
        proj = Project(owner_id=user.id, name="Default project", description="Created automatically")
        db.add(proj)
        db.flush()
    return proj


# ----------------------------------------------------------------------------------- documents

def read_document_text(doc: EvidenceDocument) -> str:
    return Path(doc.storage_path).read_text(encoding="utf-8")


def store_document(db: Session, *, owner: User, project: Project, pipeline: Pipeline | None, filename: str, text: str,
                   origin: str, investigation_id: uuid.UUID | None = None) -> EvidenceDocument:
    s = get_settings()
    raw = text.encode("utf-8")
    doc_id = uuid.uuid4()
    folder = s.upload_dir / str(owner.id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{doc_id}_{safe_filename(filename)}"
    path.write_bytes(raw)
    doc = EvidenceDocument(id=doc_id, owner_id=owner.id, project_id=project.id, pipeline_id=pipeline.id if pipeline else None,
                           investigation_id=investigation_id, filename=safe_filename(filename), doc_type="pending",
                           size_bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(), storage_path=str(path), origin=origin)
    db.add(doc)
    db.flush()
    return doc


def pipeline_documents(db: Session, pipeline: Pipeline, investigation_id: uuid.UUID | None = None) -> list[EvidenceDocument]:
    q = select(EvidenceDocument).where(EvidenceDocument.pipeline_id == pipeline.id)
    docs = list(db.execute(q).scalars())
    docs = [d for d in docs if d.investigation_id is None or d.investigation_id == investigation_id]
    return sorted(docs, key=lambda d: (_DOC_ORDER.get(d.doc_type, 9), d.created_at, d.filename))


def bundle_for(db: Session, pipeline: Pipeline, investigation_id: uuid.UUID | None = None) -> tuple[PipelineBundle, list[EvidenceDocument]]:
    """Re-parse the pipeline's (and optionally an investigation's) documents into a bundle."""
    bundle = PipelineBundle()
    docs = pipeline_documents(db, pipeline, investigation_id)
    # parse in dependency order: manifests/lineage first so SQL, commits and logs can be mapped to assets
    first = [d for d in docs if d.filename.endswith("manifest.json") or d.doc_type in ("dbt_manifest", "lineage_manual", "openlineage")]
    rest = [d for d in docs if d not in first]
    for d in first + rest:
        try:
            add_file(bundle, d.filename, read_document_text(d))
        except (OSError, ValueError, json.JSONDecodeError) as e:
            log.warning("could not parse %s: %s", d.filename, e)
    for edge in (pipeline.artifacts or {}).get("manual_edges", []):
        bundle.lineage.add_edge(edge["upstream"], edge["downstream"], "manual")
    return bundle, first + rest


def index_documents(db: Session, pipeline: Pipeline, docs: list[EvidenceDocument], bundle: PipelineBundle) -> int:
    """Classify, chunk, tag and embed documents that have not been indexed yet."""
    embedder = get_embedder()
    keys = list(bundle.lineage.assets)
    by_name = {d.name: d for d in bundle.documents}
    n_chunks = 0
    for doc in docs:
        parsed = by_name.get(doc.filename)
        if parsed is None:
            continue
        doc.doc_type = parsed.doc_type
        doc.meta = {k: v for k, v in parsed.meta.items() if isinstance(v, (str, int, float, list, bool))}
        if doc.chunks:
            continue
        drafts = chunk_document(parsed, bundle)
        tag_assets(drafts, keys, parsed)
        vecs = embedder.embed([d.content for d in drafts]) if drafts else np.zeros((0, 1))
        for i, d in enumerate(drafts):
            db.add(EvidenceChunk(document_id=doc.id, chunk_index=i, content=d.content, start_line=d.start_line,
                                 end_line=d.end_line, asset_keys=d.asset_keys, flags=d.flags, meta=d.meta,
                                 embedding=vecs[i].astype(np.float32).tobytes(), embedding_model=embedder.name))
            n_chunks += 1
    db.flush()
    return n_chunks


def materialise_graph(db: Session, pipeline: Pipeline, bundle: PipelineBundle) -> None:
    """Replace the pipeline's asset/dependency rows with the reconciled lineage graph."""
    for dep in list(pipeline.dependencies):
        db.delete(dep)
    db.flush()  # deletes must hit the database before identical edges are re-inserted
    existing = {a.key: a for a in pipeline.assets}
    g = bundle.lineage.build()
    for key, data in g.nodes(data=True):
        a = existing.get(key) or PipelineAsset(pipeline_id=pipeline.id, key=key)
        a.name = data.get("name") or key
        a.asset_type = data.get("asset_type") or "other"
        a.description = data.get("description") or ""
        a.sql_text = data.get("sql")
        a.file_path = data.get("file_path")
        a.columns = data.get("columns") or []
        a.metrics = data.get("metrics") or []
        a.provenance = data.get("provenance") or []
        a.meta = data.get("meta") or {}
        if key not in existing:
            db.add(a)
            existing[key] = a
    for key, a in list(existing.items()):
        if key not in g:
            db.delete(a)
            existing.pop(key)
    db.flush()
    for u, v, d in g.edges(data=True):
        db.add(PipelineDependency(pipeline_id=pipeline.id, upstream_asset_id=existing[u].id,
                                  downstream_asset_id=existing[v].id, provenance=d.get("provenance") or []))
    arts = bundle.artifacts_payload()
    arts["manual_edges"] = (pipeline.artifacts or {}).get("manual_edges", [])
    arts["sample"] = (pipeline.artifacts or {}).get("sample")
    pipeline.artifacts = json.loads(json.dumps(arts, default=str))
    db.flush()
    db.expire(pipeline, ["assets", "dependencies"])


def refresh_pipeline(db: Session, pipeline: Pipeline) -> dict:
    bundle, docs = bundle_for(db, pipeline)
    materialise_graph(db, pipeline, bundle)
    n = index_documents(db, pipeline, [d for d in docs if d.investigation_id is None], bundle)
    return {"assets": len(bundle.lineage.assets), "edges": len(bundle.lineage.edges), "new_chunks": n}


# ----------------------------------------------------------------------------------- provisioning

def sample_catalog() -> list[dict]:
    return [{"id": s.id, "title": s.title, "fault_type": s.fault_type, "suite": s.suite} for s in catalog()]


def provision_scenario(db: Session, user: User, scenario_id: str, *, name: str | None = None, demo: bool = False) -> Pipeline:
    if scenario_id not in {s.id for s in catalog()}:
        raise NotFound("Unknown sample scenario")
    project = default_project(db, user)
    pname = name or (f"Revenue Analytics (demo)" if demo else f"Sample: {scenario_id}")
    exists = db.execute(select(Pipeline).where(Pipeline.project_id == project.id, Pipeline.name == pname)).scalar_one_or_none()
    if exists:
        return exists
    sb = load_or_build(scenario_id)
    s = get_settings()
    wh_dir = s.warehouse_dir / f"sample_{scenario_id}"
    wh_dir.mkdir(parents=True, exist_ok=True)
    wh = wh_dir / "warehouse.duckdb"
    if not wh.exists():
        shutil.copy2(sb.warehouse_path, wh)
    p = Pipeline(project_id=project.id, name=pname, warehouse_path=str(wh), is_demo=True,
                 description=("Synthetic revenue pipeline with a controlled fault injected on 2026-12-10. "
                              "Raw Transactions → Cleaned Transactions → Revenue Transformation → Daily Aggregation → Revenue Dashboard."),
                 artifacts={})
    db.add(p)
    db.flush()
    root = sb.root
    files = [f for d in ARTIFACT_DIRS for f in sorted((root / d).rglob("*")) if f.is_file()]
    for f in files:
        store_document(db, owner=user, project=project, pipeline=p, filename=f.name, text=f.read_text(encoding="utf-8"), origin="demo")
    refresh_pipeline(db, p)
    p.artifacts = {**p.artifacts, "sample": {"scenario_id": scenario_id, "incident": sb.incident}}
    return p


def provision_demo(db: Session, user: User) -> Pipeline:
    return provision_scenario(db, user, DEMO_SCENARIO, demo=True)


def create_pipeline(db: Session, user: User, name: str, description: str) -> Pipeline:
    project = default_project(db, user)
    if db.execute(select(Pipeline).where(Pipeline.project_id == project.id, Pipeline.name == name)).scalar_one_or_none():
        raise ValidationFailed("A pipeline with this name already exists")
    p = Pipeline(project_id=project.id, name=name, description=description, artifacts={})
    db.add(p)
    db.flush()
    return p


def ingest_uploads(db: Session, user: User, pipeline: Pipeline, files: list[tuple[str, bytes]],
                   investigation_id: uuid.UUID | None = None) -> list[EvidenceDocument]:
    """Validate, store, parse and index uploaded files. CSVs become read-only queryable tables."""
    s = get_settings()
    if len(files) > s.max_files_per_upload:
        raise ValidationFailed(f"At most {s.max_files_per_upload} files per upload")
    texts: list[tuple[str, str]] = []
    errors = []
    for name, raw in files:
        try:
            texts.append((name, validate_text_payload(name, raw, s.max_upload_bytes)))
        except ValueError as e:
            errors.append(str(e))
    if errors:
        raise ValidationFailed("Some files were rejected", details={"errors": errors})
    project = db.get(Project, pipeline.project_id)
    docs = [store_document(db, owner=user, project=project, pipeline=pipeline, filename=n, text=t, origin="upload",
                           investigation_id=investigation_id) for n, t in texts]
    for n, t in texts:
        if n.lower().endswith(".csv"):
            _load_csv_table(pipeline, n, t)
    bundle, all_docs = bundle_for(db, pipeline, investigation_id)
    if investigation_id is None:
        materialise_graph(db, pipeline, bundle)
    index_documents(db, pipeline, docs, bundle)
    return docs


def _load_csv_table(pipeline: Pipeline, filename: str, text: str) -> None:
    """Load an uploaded CSV into the pipeline's own DuckDB warehouse (trusted ingestion path, not the diagnostic one)."""
    s = get_settings()
    if pipeline.is_demo:
        return  # demo warehouses are shared and immutable
    if not pipeline.warehouse_path:
        d = s.warehouse_dir / f"pipeline_{pipeline.id}"
        d.mkdir(parents=True, exist_ok=True)
        pipeline.warehouse_path = str(d / "warehouse.duckdb")
    table = re.sub(r"[^a-z0-9_]", "_", Path(filename).stem.lower()).strip("_")[:60] or "upload"
    if table[0].isdigit():
        table = "t_" + table
    tmp = Path(pipeline.warehouse_path).with_suffix(f".{uuid.uuid4().hex}.csv")
    tmp.write_text(text, encoding="utf-8")
    try:
        con = duckdb.connect(pipeline.warehouse_path)
        try:
            con.execute(f'CREATE OR REPLACE TABLE "{table}" AS SELECT * FROM read_csv_auto(?, header=true)', [str(tmp)])
        finally:
            con.close()
    finally:
        tmp.unlink(missing_ok=True)


def add_manual_edge(db: Session, pipeline: Pipeline, upstream: str, downstream: str) -> dict:
    up, down = upstream.strip(), downstream.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.]{1,200}", up) or not re.fullmatch(r"[A-Za-z0-9_.]{1,200}", down) or up == down:
        raise ValidationFailed("Asset keys must be identifiers (letters, digits, _ and .) and differ")
    edges = list((pipeline.artifacts or {}).get("manual_edges", []))
    edges.append({"upstream": up, "downstream": down})
    pipeline.artifacts = {**(pipeline.artifacts or {}), "manual_edges": edges}
    return refresh_pipeline(db, pipeline)


# ----------------------------------------------------------------------------------- views

def pipeline_graph(pipeline: Pipeline) -> dict:
    import networkx as nx
    g = nx.DiGraph()
    by_id = {a.id: a for a in pipeline.assets}
    for a in pipeline.assets:
        g.add_node(a.key, name=a.name, asset_type=a.asset_type, description=a.description, provenance=a.provenance,
                   columns=a.columns, metrics=a.metrics, file_path=a.file_path, has_sql=bool(a.sql_text),
                   meta={k: v for k, v in (a.meta or {}).items() if k in ("tests", "materialized", "date_column", "unique_key", "url")})
    for d in pipeline.dependencies:
        g.add_edge(by_id[d.upstream_asset_id].key, by_id[d.downstream_asset_id].key, provenance=d.provenance)
    payload = graph_to_payload(g)
    runs = (pipeline.artifacts or {}).get("openlineage_runs", [])
    latest: dict[str, dict] = {}
    for r in sorted(runs, key=lambda r: r.get("event_time") or ""):
        if r.get("asset_key") and r.get("state") in ("COMPLETE", "FAIL", "ABORT"):
            latest[r["asset_key"]] = r
    dq = (pipeline.artifacts or {}).get("dq_results", [])
    for n in payload["nodes"]:
        r = latest.get(n["key"])
        n["last_run"] = {"state": r["state"], "time": r["event_time"], "message": r.get("message")} if r else None
        n["failing_tests"] = [t["test"] for t in dq if t.get("asset_key") == n["key"] and t.get("status") == "fail"]
    payload["discrepancies"] = (pipeline.artifacts or {}).get("lineage_discrepancies", [])
    return payload


def asset_detail(pipeline: Pipeline, key: str) -> dict:
    a = next((a for a in pipeline.assets if a.key == key), None)
    if a is None:
        raise NotFound("Asset not found")
    by_id = {x.id: x.key for x in pipeline.assets}
    ups = sorted(by_id[d.upstream_asset_id] for d in pipeline.dependencies if by_id.get(d.downstream_asset_id) == key)
    downs = sorted(by_id[d.downstream_asset_id] for d in pipeline.dependencies if by_id.get(d.upstream_asset_id) == key)
    import networkx as nx
    g = nx.DiGraph([(by_id[d.upstream_asset_id], by_id[d.downstream_asset_id]) for d in pipeline.dependencies])
    g.add_node(key)
    commits = [c for c in (pipeline.artifacts or {}).get("commits", []) if any(f.get("asset_key") == key for f in c["files"])]
    return {"key": a.key, "name": a.name, "asset_type": a.asset_type, "description": a.description, "sql": a.sql_text,
            "file_path": a.file_path, "columns": a.columns, "metrics": a.metrics, "provenance": a.provenance,
            "meta": a.meta, "direct_upstream": ups, "direct_downstream": downs,
            "all_upstream": sorted(nx.ancestors(g, key)), "all_downstream": sorted(nx.descendants(g, key)),
            "commits": [{"sha": c["sha"], "date": c["date"], "author": c["author"], "message": c["message"]} for c in commits],
            "dq_results": [t for t in (pipeline.artifacts or {}).get("dq_results", []) if t.get("asset_key") == key]}
