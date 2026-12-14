"""Dashboard, evidence repository, evaluation and settings routes."""
from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.config import get_settings
from app.core.errors import NotFound
from app.db.models import AuditLog, EvidenceChunk, EvidenceDocument, User
from app.db.session import get_db
from app.llm.provider import get_llm
from app.retrieval.embeddings import embedder_status, get_embedder
from app.schemas.api import ExperimentIn, LLMSettingsIn, PreferencesIn
from app.services import dashboard as dash_svc
from app.services import evaluation as eval_svc
from app.services.pipelines import read_document_text

router = APIRouter(prefix="/api", tags=["app"])


# ------------------------------------------------------------------ dashboard
@router.get("/dashboard")
def dashboard(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return dash_svc.overview(db, user)


# ------------------------------------------------------------------ evidence repository
@router.get("/evidence")
def list_evidence(q: str | None = Query(None, max_length=200), doc_type: str | None = None, pipeline_id: uuid.UUID | None = None,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(EvidenceDocument).where(EvidenceDocument.owner_id == user.id)
    if doc_type:
        stmt = stmt.where(EvidenceDocument.doc_type == doc_type)
    if pipeline_id:
        stmt = stmt.where(EvidenceDocument.pipeline_id == pipeline_id)
    if q:
        like = f"%{q.lower()}%"
        sub = select(EvidenceChunk.document_id).where(func.lower(EvidenceChunk.content).like(like))
        stmt = stmt.where(or_(func.lower(EvidenceDocument.filename).like(like), EvidenceDocument.id.in_(sub)))
    docs = db.execute(stmt.order_by(EvidenceDocument.created_at.desc())).scalars().all()
    counts = dict(db.execute(select(EvidenceChunk.document_id, func.count()).where(
        EvidenceChunk.document_id.in_([d.id for d in docs])).group_by(EvidenceChunk.document_id)).all()) if docs else {}
    types = sorted({t for (t,) in db.execute(select(EvidenceDocument.doc_type).where(EvidenceDocument.owner_id == user.id).distinct())})
    return {"types": types, "documents": [{
        "id": str(d.id), "filename": d.filename, "doc_type": d.doc_type, "size_bytes": d.size_bytes, "sha256": d.sha256,
        "origin": d.origin, "pipeline_id": str(d.pipeline_id) if d.pipeline_id else None,
        "investigation_id": str(d.investigation_id) if d.investigation_id else None, "meta": d.meta,
        "chunks": counts.get(d.id, 0), "created_at": d.created_at.isoformat()} for d in docs]}


@router.get("/evidence/{doc_id}")
def get_evidence(doc_id: uuid.UUID, q: str | None = Query(None, max_length=200), user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    d = db.get(EvidenceDocument, doc_id)
    if d is None or d.owner_id != user.id:
        raise NotFound("Document not found")
    text = read_document_text(d)
    chunks = [{"index": c.chunk_index, "start_line": c.start_line, "end_line": c.end_line, "asset_keys": c.asset_keys,
               "flags": c.flags, "content": c.content[:2000]} for c in d.chunks]
    if q:
        rx = re.compile(re.escape(q), re.I)
        chunks = [c for c in chunks if rx.search(c["content"])]
    return {"id": str(d.id), "filename": d.filename, "doc_type": d.doc_type, "meta": d.meta, "size_bytes": d.size_bytes,
            "origin": d.origin, "content": text[:200_000], "truncated": len(text) > 200_000, "chunks": chunks,
            "embedding_model": d.chunks[0].embedding_model if d.chunks else None}


@router.delete("/evidence/{doc_id}", status_code=204)
def delete_evidence(doc_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from pathlib import Path

    from app.db.models import Pipeline
    from app.services.pipelines import refresh_pipeline
    d = db.get(EvidenceDocument, doc_id)
    if d is None or d.owner_id != user.id:
        raise NotFound("Document not found")
    pipeline = db.get(Pipeline, d.pipeline_id) if d.pipeline_id else None
    Path(d.storage_path).unlink(missing_ok=True)
    db.delete(d)
    db.flush()
    if pipeline is not None and d.investigation_id is None:
        refresh_pipeline(db, pipeline)
    db.commit()


# ------------------------------------------------------------------ evaluation
@router.get("/evaluation/options")
def eval_options(user: User = Depends(current_user)):
    return eval_svc.options()


@router.get("/evaluation/experiments")
def list_experiments(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.db.models import EvaluationExperiment
    rows = db.execute(select(EvaluationExperiment).where(EvaluationExperiment.owner_id == user.id)
                      .order_by(EvaluationExperiment.created_at.desc())).scalars()
    return [eval_svc.view(e) for e in rows]


@router.post("/evaluation/experiments", status_code=201)
def create_experiment(body: ExperimentIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return eval_svc.view(eval_svc.create(db, user, body.name, body.modes, body.scenario_ids, body.use_llm))


@router.get("/evaluation/experiments/{exp_id}")
def get_experiment(exp_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return eval_svc.view(eval_svc.get_owned(db, user, exp_id), with_runs=True)


@router.delete("/evaluation/experiments/{exp_id}", status_code=204)
def delete_experiment(exp_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    exp = eval_svc.get_owned(db, user, exp_id)
    if exp.status in ("pending", "running"):
        from app.core.errors import ValidationFailed
        raise ValidationFailed("Wait for the experiment to finish")
    db.delete(exp)
    db.commit()


# ------------------------------------------------------------------ settings
def _mask_db(url: str) -> dict:
    dialect = url.split(":", 1)[0]
    host = re.sub(r"//[^@/]*@", "//***@", url)
    if dialect.startswith("sqlite"):
        host = "local file"
    return {"dialect": dialect.split("+")[0], "location": host.split("?")[0] if not dialect.startswith("sqlite") else host}


@router.get("/settings")
def get_settings_view(user: User = Depends(current_user)):
    s = get_settings()
    prefs = user.preferences or {}
    llm = get_llm(prefs.get("llm"))
    return {
        "llm": {"provider": llm.config.provider, "model": llm.config.model, "base_url": llm.config.base_url,
                "api_key_configured": bool(s.llm_api_key), "server_default": {"provider": s.llm_provider, "model": s.llm_model,
                                                                              "base_url": s.llm_base_url},
                "user_override": prefs.get("llm"), "user_endpoints_allowed": s.allow_user_llm_endpoints},
        "embeddings": embedder_status(),
        "database": _mask_db(s.database_url),
        "diagnostic_sql": {"engine": "DuckDB (read_only=True, external access disabled)", "row_limit": s.diagnostic_row_limit,
                           "timeout_seconds": s.diagnostic_timeout_seconds,
                           "policy": "single SELECT/WITH statement, table allow-list, denied functions, enforced LIMIT, audited"},
        "uploads": {"max_bytes": s.max_upload_bytes, "max_files": s.max_files_per_upload,
                    "allowed": sorted(__import__("app.services.artifacts", fromlist=["ALLOWED_EXTENSIONS"]).ALLOWED_EXTENSIONS)},
        "preferences": {"default_mode": "full", "retrieval_top_k": 8, "use_llm": True, **prefs.get("investigation", {})},
    }


@router.put("/settings/llm")
def put_llm(body: LLMSettingsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = get_settings()
    user = db.merge(user)
    data = body.model_dump()
    if not s.allow_user_llm_endpoints:
        data.pop("base_url", None)
    user.preferences = {**(user.preferences or {}), "llm": {k: v for k, v in data.items() if v}}
    db.add(AuditLog(user_id=user.id, action="settings.llm_updated", target=None, detail={"provider": body.provider, "model": body.model}))
    db.commit()
    return get_settings_view(user)


@router.delete("/settings/llm")
def reset_llm(user: User = Depends(current_user), db: Session = Depends(get_db)):
    user = db.merge(user)
    user.preferences = {k: v for k, v in (user.preferences or {}).items() if k != "llm"}
    db.commit()
    return get_settings_view(user)


@router.post("/settings/llm/test")
def test_llm(user: User = Depends(current_user)):
    return get_llm((user.preferences or {}).get("llm")).health()


@router.put("/settings/preferences")
def put_prefs(body: PreferencesIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user = db.merge(user)
    user.preferences = {**(user.preferences or {}), "investigation": body.model_dump()}
    db.commit()
    return get_settings_view(user)


@router.post("/settings/embeddings/warmup")
def warmup(user: User = Depends(current_user)):
    e = get_embedder()
    return {"active": e.name, **embedder_status()}


@router.get("/audit")
def audit_log(limit: int = Query(100, ge=1, le=500), user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(AuditLog).where(AuditLog.user_id == user.id).order_by(AuditLog.created_at.desc()).limit(limit)).scalars()
    return [{"action": r.action, "target": r.target, "detail": r.detail, "created_at": r.created_at.isoformat()} for r in rows]
