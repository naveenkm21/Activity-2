from __future__ import annotations

import asyncio
import json
import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.errors import NotFound
from app.db.models import DiagnosticQuery, Investigation, InvestigationReport, Pipeline, User
from app.db.session import SessionLocal, get_db
from app.services import investigations as svc
from app.services.reports import render_pdf

router = APIRouter(prefix="/api/investigations", tags=["investigations"])


@router.get("")
def list_investigations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.list_for_user(db, user)


@router.post("", status_code=201)
async def create_investigation(
    title: str = Form(..., min_length=3, max_length=300), description: str = Form(..., min_length=10, max_length=5000),
    pipeline_id: uuid.UUID = Form(...), metric: str | None = Form(None), period_start: str | None = Form(None),
    period_end: str | None = Form(None), mode: str = Form("full"), files: list[UploadFile] | None = File(None),
    user: User = Depends(current_user), db: Session = Depends(get_db),
):
    payload = [(f.filename or "file", await f.read()) for f in (files or []) if f.filename]
    inv = svc.create_investigation(db, user, title=title, description=description, pipeline_id=pipeline_id, metric=metric,
                                   period_start=_date(period_start), period_end=_date(period_end), mode=mode, files=payload)
    return {"id": str(inv.id), "status": inv.status}


def _date(v: str | None) -> str | None:
    import datetime as dt
    if not v:
        return None
    try:
        return dt.date.fromisoformat(v[:10]).isoformat()
    except ValueError:
        from app.core.errors import ValidationFailed
        raise ValidationFailed(f"Invalid date: {v}") from None


@router.get("/{inv_id}")
def get_investigation(inv_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.detail_view(db, svc.get_owned(db, user, inv_id))


@router.delete("/{inv_id}", status_code=204)
def delete_investigation(inv_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    svc.delete(db, user, inv_id)


@router.post("/{inv_id}/rerun")
def rerun(inv_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    inv = svc.rerun(db, user, svc.get_owned(db, user, inv_id))
    return {"id": str(inv.id), "status": inv.status}


@router.get("/{inv_id}/report")
def get_report(inv_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    inv = svc.get_owned(db, user, inv_id)
    rep = db.execute(select(InvestigationReport).where(InvestigationReport.investigation_id == inv.id)).scalar_one_or_none()
    if rep is None:
        raise NotFound("Report not available yet")
    pipeline = db.get(Pipeline, inv.incident.pipeline_id) if inv.incident.pipeline_id else None
    return {"investigation": svc.summary_view(inv, pipeline.name if pipeline else None), "report": rep.content,
            "created_at": rep.created_at.isoformat()}


@router.get("/{inv_id}/report.pdf")
def report_pdf(inv_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    inv = svc.get_owned(db, user, inv_id)
    rep = db.execute(select(InvestigationReport).where(InvestigationReport.investigation_id == inv.id)).scalar_one_or_none()
    if rep is None:
        raise NotFound("Report not available yet")
    pipeline = db.get(Pipeline, inv.incident.pipeline_id) if inv.incident.pipeline_id else None
    pdf = render_pdf(rep.content, {"title": inv.incident.title, "pipeline": pipeline.name if pipeline else "-",
                                   "created_at": rep.created_at.strftime("%Y-%m-%d %H:%M UTC")})
    fname = f"rca-report-{str(inv.id)[:8]}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/{inv_id}/stream")
async def stream(inv_id: uuid.UUID, request: Request, user: User = Depends(current_user)):
    """Server-Sent Events: a snapshot whenever persisted state changes; ends when the job is finished."""
    with SessionLocal() as db:
        svc.get_owned(db, user, inv_id)

    async def gen():
        last = None
        idle = 0
        while True:
            if await request.is_disconnected():
                break
            with SessionLocal() as db:
                inv = db.get(Investigation, inv_id)
                if inv is None:
                    yield "event: error\ndata: {\"message\": \"deleted\"}\n\n"
                    break
                q_count = db.query(DiagnosticQuery).filter(DiagnosticQuery.investigation_id == inv_id).count()
                snap = {"status": inv.status, "current_agent": inv.current_agent, "error": inv.error, "queries": q_count,
                        "agents": [{"agent_name": a["agent_name"], "status": a["status"], "log_size": len(a["progress_log"]),
                                    "last": a["progress_log"][-1] if a["progress_log"] else None, "finding_count": a["finding_count"]}
                                   for a in svc.agents_view(inv)]}
            body = json.dumps(snap, default=str)
            if body != last:
                yield f"event: snapshot\ndata: {body}\n\n"
                last = body
                idle = 0
            else:
                idle += 1
                if idle % 20 == 0:
                    yield ": keep-alive\n\n"
            if snap["status"] in ("completed", "failed"):
                yield f"event: done\ndata: {json.dumps({'status': snap['status']})}\n\n"
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
