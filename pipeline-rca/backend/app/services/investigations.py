"""Investigation lifecycle: create → run in a background worker → persist every agent transition → report.

Progress shown in the UI is read from the database (agent_executions, diagnostic_queries), so it reflects
real execution, survives page reloads, and interrupted jobs are detected on restart.
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.builders import chunk_from_row
from app.agents.context import AGENT_LABELS, AGENT_ORDER, AGENT_TASKS, InvestigationConfig, PipelineContext
from app.agents.orchestrator import run_investigation
from app.core.config import get_settings
from app.core.errors import NotFound, ValidationFailed
from app.db.models import (AgentExecution, AgentFinding, AuditLog, DiagnosticQuery, DiagnosticQueryResult, EvidenceChunk,
                           EvidenceDocument, Incident, Investigation, InvestigationReport, Pipeline, Project,
                           RootCauseHypothesis, User)
from app.db.session import session_scope
from app.llm.provider import get_llm
from app.retrieval.embeddings import get_embedder
from app.retrieval.hybrid import HybridRetriever
from app.services import pipelines as pipeline_svc
from app.sqlsafety.executor import QueryRecord, ReadOnlyExecutor

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="investigation")
_db_lock = threading.Lock()  # serialise writes from the worker (SQLite friendliness)

MODES = {
    "full": {},
    "no_dependency_graph": dict(use_dependency_graph=False, dependency_aware_retrieval=False),
    "no_dependency_retrieval": dict(dependency_aware_retrieval=False),
    "no_correlation": dict(evidence_correlation=False),
    "no_validation": dict(hypothesis_validation=False),
}


def now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------------------------- create

def create_investigation(db: Session, user: User, *, title: str, description: str, pipeline_id: uuid.UUID,
                         metric: str | None, period_start: str | None, period_end: str | None, mode: str,
                         files: list[tuple[str, bytes]]) -> Investigation:
    if mode not in MODES:
        raise ValidationFailed(f"Unknown mode '{mode}'")
    pipeline = pipeline_svc.get_owned_pipeline(db, user, pipeline_id)
    incident = Incident(owner_id=user.id, project_id=pipeline.project_id, pipeline_id=pipeline.id, title=title.strip(),
                        description=description.strip(), metric=(metric or None), period_start=period_start or None,
                        period_end=period_end or None)
    db.add(incident)
    db.flush()
    prefs = (user.preferences or {}).get("investigation", {})
    cfg = InvestigationConfig(**MODES[mode], retrieval_top_k=int(prefs.get("retrieval_top_k", 8)),
                              use_llm=bool(prefs.get("use_llm", True)))
    inv = Investigation(incident_id=incident.id, owner_id=user.id, status="pending", mode=mode, config=cfg.to_dict())
    db.add(inv)
    db.flush()
    for i, name in enumerate(AGENT_ORDER):
        db.add(AgentExecution(investigation_id=inv.id, agent_name=name, order=i, status="pending", task=AGENT_TASKS[name]))
    if files:
        pipeline_svc.ingest_uploads(db, user, pipeline, files, investigation_id=inv.id)
    db.commit()
    submit(inv.id)
    return inv


def submit(investigation_id: uuid.UUID) -> None:
    _pool.submit(_run_job, investigation_id)


def rerun(db: Session, user: User, inv: Investigation) -> Investigation:
    if inv.status in ("pending", "running"):
        raise ValidationFailed("Investigation is already running")
    for model in (AgentFinding, RootCauseHypothesis, DiagnosticQuery, InvestigationReport):
        for row in db.execute(select(model).where(model.investigation_id == inv.id)).scalars():
            db.delete(row)
    for ex in inv.agent_executions:
        ex.status, ex.output, ex.error, ex.progress_log, ex.started_at, ex.completed_at, ex.used_llm = \
            "pending", None, None, [], None, None, False
    inv.status, inv.error, inv.conclusion, inv.root_cause_category, inv.completed_at = "pending", None, None, None, None
    db.commit()
    submit(inv.id)
    return inv


def mark_interrupted() -> int:
    with session_scope() as db:
        rows = db.execute(select(Investigation).where(Investigation.status.in_(("pending", "running")))).scalars().all()
        for inv in rows:
            inv.status = "failed"
            inv.error = "Interrupted: the server restarted while this investigation was running. Use 'Re-run'."
            for ex in inv.agent_executions:
                if ex.status in ("pending", "running"):
                    ex.status = "failed" if ex.status == "running" else "skipped"
        return len(rows)


# ------------------------------------------------------------------------------------- context

def build_context(db: Session, inv: Investigation, user: User) -> PipelineContext:
    incident = inv.incident
    pipeline = db.get(Pipeline, incident.pipeline_id) if incident.pipeline_id else None
    if pipeline is None:
        raise NotFound("The investigation's pipeline no longer exists")
    bundle, docs = pipeline_svc.bundle_for(db, pipeline, inv.id)
    embedder = get_embedder()
    chunks = []
    doc_by_id = {d.id: d for d in docs}
    rows = db.execute(select(EvidenceChunk).where(EvidenceChunk.document_id.in_(list(doc_by_id)))).scalars().all() if docs else []
    for r in rows:
        c = chunk_from_row(r, doc_by_id[r.document_id])
        if r.embedding_model != embedder.name:
            c.embedding = None  # stale embedding from another model → recompute
        chunks.append(c)
    s = get_settings()
    llm_prefs = (user.preferences or {}).get("llm") or {}
    if not s.allow_user_llm_endpoints:
        llm_prefs = {k: v for k, v in llm_prefs.items() if k != "base_url"}

    def audit(rec: QueryRecord) -> None:
        _persist_query(inv.id, user.id, rec)

    return PipelineContext(
        name=pipeline.name, graph=bundle.lineage.build(), commits=bundle.commits, schema_snapshots=bundle.schema_snapshots,
        dq_results=bundle.dq_results, runs=[r.__dict__ for r in bundle.lineage.runs], discrepancies=bundle.lineage.discrepancies(),
        logs=[{"name": d.name, "content": d.content} for d in bundle.documents if d.doc_type == "log"],
        retriever=HybridRetriever(chunks, embedder) if chunks else None,
        executor=ReadOnlyExecutor(pipeline.warehouse_path, max_rows=s.diagnostic_row_limit,
                                  timeout_s=s.diagnostic_timeout_seconds, audit=audit),
        llm=get_llm(llm_prefs))


# ------------------------------------------------------------------------------------- job

def _persist_query(inv_id: uuid.UUID, user_id: uuid.UUID, rec: QueryRecord) -> None:
    with _db_lock, session_scope() as db:
        q = DiagnosticQuery(investigation_id=inv_id, hypothesis_key=rec.hypothesis_key, agent_name=rec.agent, purpose=rec.purpose,
                            sql_text=rec.sql, validation_status=rec.validation_status, rejection_reason=rec.rejection_reason,
                            duration_ms=rec.duration_ms)
        db.add(q)
        db.flush()
        if rec.validation_status == "accepted":
            db.add(DiagnosticQueryResult(query_id=q.id, columns=rec.columns, rows=rec.rows, row_count=rec.row_count,
                                         truncated=rec.truncated, error=rec.error))
        db.add(AuditLog(user_id=user_id, action=f"diagnostic_query.{rec.validation_status}", target=str(inv_id),
                        detail={"agent": rec.agent, "purpose": rec.purpose, "sql": rec.sql[:4000],
                                "reason": rec.rejection_reason, "error": rec.error, "duration_ms": rec.duration_ms}))


def _jsonable(o):
    return json.loads(json.dumps(o, default=str))


class DbEmitter:
    def __init__(self, inv_id: uuid.UUID):
        self.inv_id = inv_id
        self.used_llm: dict[str, bool] = {}

    def __call__(self, agent: str, event: str, payload: dict | None = None) -> None:
        payload = payload or {}
        with _db_lock, session_scope() as db:
            ex = db.execute(select(AgentExecution).where(AgentExecution.investigation_id == self.inv_id,
                                                         AgentExecution.agent_name == agent)).scalar_one()
            inv = db.get(Investigation, self.inv_id)
            stamp = now().isoformat()
            if event == "start":
                ex.status, ex.started_at = "running", now()
                inv.current_agent = agent
                ex.progress_log = [*ex.progress_log, {"t": stamp, "type": "start", "message": f"{AGENT_LABELS[agent]} started"}]
            elif event in ("log", "query", "hypothesis"):
                msg = payload.get("message") or (
                    f"Query [{payload.get('status')}] {payload.get('purpose')} → {payload.get('rows')} rows" if event == "query"
                    else f"#{payload.get('rank')} [{payload.get('status')}] {payload.get('title')} (score {payload.get('score')})")
                ex.progress_log = [*ex.progress_log, {"t": stamp, "type": event, "message": msg}][-200:]
            elif event == "complete":
                out = payload.get("output") or {}
                ex.status, ex.completed_at = "completed", now()
                ex.progress_log = [*ex.progress_log, {"t": stamp, "type": "complete",
                                                      "message": f"Completed in {payload.get('duration_ms')} ms"}]
                self._store_output(db, inv, ex, agent, out)
            elif event == "fail":
                ex.status, ex.completed_at, ex.error = "failed", now(), payload.get("error")
                ex.progress_log = [*ex.progress_log, {"t": stamp, "type": "error", "message": payload.get("error")}]

    def _store_output(self, db: Session, inv: Investigation, ex: AgentExecution, agent: str, out: dict) -> None:
        if agent == "metric_interpreter":
            si = {k: v for k, v in out.items() if not k.startswith("_")}
            inv.structured_incident = _jsonable(si)
            ex.used_llm = bool(si.get("used_llm"))
            ex.output = _jsonable(si)
        elif agent in ("dependency_discovery", "change_investigation"):
            findings = out.get("findings") or []
            for f in findings:
                data = {k: v for k, v in (f.get("data") or {}).items()}
                db.add(AgentFinding(execution_id=ex.id, investigation_id=inv.id, finding_type=f["finding_type"],
                                    title=f["title"][:500], detail=f.get("detail") or "", severity=f.get("severity", "info"),
                                    asset_key=f.get("asset_key"), source=_jsonable({**f.get("source", {}),
                                                                                    "evidence_id": f.get("evidence_id"),
                                                                                    "finding_id": f["id"],
                                                                                    "category_hint": f.get("category_hint")}),
                                    data=_jsonable(data)))
            summary = {k: v for k, v in out.items() if k != "findings"}
            summary["finding_count"] = len(findings)
            ex.output = _jsonable(summary)
            if agent == "dependency_discovery":
                inv.dependency_path = out.get("primary_path") or []
        elif agent == "hypothesis_testing":
            hyps = out.get("hypotheses") or []
            for h in hyps:
                db.add(RootCauseHypothesis(investigation_id=inv.id, rank=h["rank"], category=h["category"], title=h["title"][:500],
                                           description=h.get("description") or "", suspected_asset_key=h.get("asset_key"),
                                           status=h["status"], evidence_score=h["score"], explained_fraction=h.get("explained_fraction"),
                                           supporting_evidence=_jsonable(h["supporting"]),
                                           contradicting_evidence=_jsonable(h["contradicting"]),
                                           rationale=_jsonable(h["validation"]).get("summary", ""),
                                           score_breakdown=_jsonable(h["score_breakdown"])))
            ex.output = {"hypotheses": len(hyps), "supported": sum(h["status"] == "supported" for h in hyps),
                         "rejected": sum(h["status"] == "rejected" for h in hyps),
                         "validation": _jsonable([{"key": h["key"], **{k: v for k, v in h["validation"].items() if k != "queries"}}
                                                  for h in hyps])}
            ex.used_llm = any(h.get("llm_proposed") for h in hyps)
        elif agent == "explanation":
            report = _jsonable(out)
            db.add(InvestigationReport(investigation_id=inv.id, conclusion=report["conclusion"], summary=report["headline"],
                                       content=report))
            inv.conclusion = report["conclusion"]
            rc = report.get("root_cause")
            inv.root_cause_category = rc["category"] if rc and report["conclusion"] != "inconclusive" else "inconclusive"
            ex.used_llm = bool(report.get("llm_narrative"))
            ex.output = {"conclusion": report["conclusion"], "headline": report["headline"]}


def _run_job(inv_id: uuid.UUID) -> None:
    try:
        with session_scope() as db:
            inv = db.get(Investigation, inv_id)
            if inv is None:
                return
            user = db.get(User, inv.owner_id)
            inv.status, inv.started_at = "running", now()
            incident = {"title": inv.incident.title, "description": inv.incident.description, "metric": inv.incident.metric,
                        "period_start": inv.incident.period_start, "period_end": inv.incident.period_end}
            config = InvestigationConfig.from_dict(inv.config)
            db.flush()
            ctx = build_context(db, inv, user)
        state = run_investigation(ctx, incident, config, DbEmitter(inv_id))
        with _db_lock, session_scope() as db:
            inv = db.get(Investigation, inv_id)
            inv.status, inv.completed_at, inv.current_agent = "completed", now(), None
            inv.stats = _jsonable({"timings_ms": state.get("timings"),
                                   "assets_examined": len(state["investigation"]["assets_examined"]),
                                   "queries_executed": sum(1 for r in ctx.executor.records if r.validation_status == "accepted"),
                                   "queries_rejected": sum(1 for r in ctx.executor.records if r.validation_status == "rejected"),
                                   "retrieved_chunks": len(state["investigation"]["retrieved"]),
                                   "llm": ctx.llm.label if ctx.llm else "none", "llm_calls": ctx.llm.calls if ctx.llm else 0,
                                   "embedder": get_embedder().name})
    except Exception as e:  # noqa: BLE001
        log.exception("investigation %s failed", inv_id)
        with _db_lock, session_scope() as db:
            inv = db.get(Investigation, inv_id)
            if inv is not None:
                inv.status, inv.error, inv.completed_at = "failed", f"{type(e).__name__}: {e}"[:2000], now()
                for ex in inv.agent_executions:
                    if ex.status == "pending":
                        ex.status = "skipped"
                    elif ex.status == "running":
                        ex.status, ex.error = "failed", str(e)[:2000]


# ------------------------------------------------------------------------------------- reads

def get_owned(db: Session, user: User, inv_id: uuid.UUID) -> Investigation:
    inv = db.get(Investigation, inv_id)
    if inv is None or inv.owner_id != user.id:
        raise NotFound("Investigation not found")
    return inv


def summary_view(inv: Investigation, pipeline_name: str | None = None) -> dict:
    return {"id": str(inv.id), "title": inv.incident.title, "status": inv.status, "mode": inv.mode,
            "metric": (inv.structured_incident or {}).get("metric") or inv.incident.metric,
            "pipeline_id": str(inv.incident.pipeline_id) if inv.incident.pipeline_id else None, "pipeline_name": pipeline_name,
            "conclusion": inv.conclusion, "root_cause_category": inv.root_cause_category, "current_agent": inv.current_agent,
            "created_at": inv.created_at.isoformat(), "completed_at": inv.completed_at.isoformat() if inv.completed_at else None,
            "error": inv.error}


def agents_view(inv: Investigation) -> list[dict]:
    return [{"agent_name": ex.agent_name, "label": AGENT_LABELS[ex.agent_name], "order": ex.order, "status": ex.status,
             "task": ex.task, "progress_log": ex.progress_log, "used_llm": ex.used_llm, "error": ex.error,
             "started_at": ex.started_at.isoformat() if ex.started_at else None,
             "completed_at": ex.completed_at.isoformat() if ex.completed_at else None,
             "finding_count": len(ex.findings), "output": ex.output} for ex in inv.agent_executions]


def detail_view(db: Session, inv: Investigation) -> dict:
    pipeline = db.get(Pipeline, inv.incident.pipeline_id) if inv.incident.pipeline_id else None
    findings = db.execute(select(AgentFinding).where(AgentFinding.investigation_id == inv.id)
                          .order_by(AgentFinding.created_at)).scalars().all()
    queries = db.execute(select(DiagnosticQuery).where(DiagnosticQuery.investigation_id == inv.id)
                         .order_by(DiagnosticQuery.created_at)).scalars().all()
    report = db.execute(select(InvestigationReport).where(InvestigationReport.investigation_id == inv.id)).scalar_one_or_none()
    uploads = db.execute(select(EvidenceDocument).where(EvidenceDocument.investigation_id == inv.id)).scalars().all()
    return {
        **summary_view(inv, pipeline.name if pipeline else None),
        "incident": {"title": inv.incident.title, "description": inv.incident.description, "metric": inv.incident.metric,
                     "period_start": inv.incident.period_start, "period_end": inv.incident.period_end},
        "config": inv.config, "structured_incident": inv.structured_incident, "dependency_path": inv.dependency_path or [],
        "stats": inv.stats, "agents": agents_view(inv),
        "findings": [{"id": str(f.id), "agent": f.execution.agent_name, "finding_type": f.finding_type, "title": f.title,
                      "detail": f.detail, "severity": f.severity, "asset_key": f.asset_key, "source": f.source,
                      "data": _trim_data(f.data), "created_at": f.created_at.isoformat()} for f in findings],
        "hypotheses": [{"id": str(h.id), "rank": h.rank, "category": h.category, "title": h.title, "description": h.description,
                        "asset_key": h.suspected_asset_key, "status": h.status, "score": h.evidence_score,
                        "explained_fraction": h.explained_fraction, "supporting": h.supporting_evidence,
                        "contradicting": h.contradicting_evidence, "validation_summary": h.rationale,
                        "score_breakdown": h.score_breakdown} for h in inv.hypotheses],
        "queries": [query_view(q) for q in queries],
        "uploads": [{"id": str(d.id), "filename": d.filename, "doc_type": d.doc_type, "size_bytes": d.size_bytes} for d in uploads],
        "has_report": report is not None,
    }


def _trim_data(d: dict) -> dict:
    out = {}
    for k, v in (d or {}).items():
        if isinstance(v, str) and len(v) > 6000:
            v = v[:6000] + "…"
        out[k] = v
    return out


def query_view(q: DiagnosticQuery) -> dict:
    r = q.result
    return {"id": str(q.id), "agent": q.agent_name, "hypothesis_key": q.hypothesis_key, "purpose": q.purpose, "sql": q.sql_text,
            "validation_status": q.validation_status, "rejection_reason": q.rejection_reason, "duration_ms": q.duration_ms,
            "created_at": q.created_at.isoformat(),
            "result": {"columns": r.columns, "rows": r.rows[:50], "row_count": r.row_count, "truncated": r.truncated,
                       "error": r.error} if r else None}


def list_for_user(db: Session, user: User) -> list[dict]:
    rows = db.execute(select(Investigation, Pipeline.name).join(Incident, Investigation.incident_id == Incident.id)
                      .outerjoin(Pipeline, Incident.pipeline_id == Pipeline.id)
                      .where(Investigation.owner_id == user.id).order_by(Investigation.created_at.desc())).all()
    return [summary_view(inv, pname) for inv, pname in rows]


def delete(db: Session, user: User, inv_id: uuid.UUID) -> None:
    inv = get_owned(db, user, inv_id)
    if inv.status in ("pending", "running"):
        raise ValidationFailed("Wait for the investigation to finish before deleting it")
    incident = inv.incident
    for d in db.execute(select(EvidenceDocument).where(EvidenceDocument.investigation_id == inv.id)).scalars():
        try:
            from pathlib import Path
            Path(d.storage_path).unlink(missing_ok=True)
        except OSError:
            pass
        db.delete(d)
    db.delete(inv)
    db.flush()
    remaining = db.execute(select(Investigation).where(Investigation.incident_id == incident.id)).first()
    if remaining is None:
        db.delete(incident)
    db.add(AuditLog(user_id=user.id, action="investigation.deleted", target=str(inv_id), detail={}))
    db.commit()


def project_for(db: Session, user: User) -> Project:
    return pipeline_svc.default_project(db, user)
