"""Dashboard aggregates computed only from the user's stored data (no synthetic statistics)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Incident, Investigation, Pipeline, Project, User
from app.services.investigations import summary_view


def overview(db: Session, user: User) -> dict:
    rows = db.execute(select(Investigation, Pipeline.name).join(Incident, Investigation.incident_id == Incident.id)
                      .outerjoin(Pipeline, Incident.pipeline_id == Pipeline.id)
                      .where(Investigation.owner_id == user.id).order_by(Investigation.created_at.desc())).all()
    invs = [r[0] for r in rows]
    status = Counter(i.status for i in invs)
    categories = Counter(i.root_cause_category for i in invs if i.status == "completed" and i.root_cause_category)
    conclusions = Counter(i.conclusion for i in invs if i.conclusion)
    today = datetime.now(timezone.utc).date()
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    created = Counter(i.created_at.date() for i in invs)
    completed = Counter(i.completed_at.date() for i in invs if i.completed_at and i.status == "completed")
    pipelines = db.execute(select(Pipeline).join(Project).where(Project.owner_id == user.id).order_by(Pipeline.created_at)).scalars().all()
    health = []
    for p in pipelines:
        arts = p.artifacts or {}
        latest: dict[str, dict] = {}
        for r in sorted(arts.get("openlineage_runs", []), key=lambda r: r.get("event_time") or ""):
            if r.get("asset_key") and r.get("state") in ("COMPLETE", "FAIL", "ABORT"):
                latest[r["asset_key"]] = r
        dq = arts.get("dq_results", [])
        last_inv = next((i for i, pname in rows if pname == p.name), None)
        health.append({"id": str(p.id), "name": p.name, "assets": len(p.assets), "edges": len(p.dependencies),
                       "runs_observed": len(latest), "failed_runs": sum(1 for r in latest.values() if r["state"] != "COMPLETE"),
                       "dq_tests": len(dq), "dq_failures": sum(1 for t in dq if t.get("status") == "fail"),
                       "has_run_metadata": bool(latest), "has_dq_results": bool(dq),
                       "last_investigation": summary_view(last_inv, p.name) if last_inv else None})
    return {
        "totals": {"total": len(invs), "completed": status.get("completed", 0), "running": status.get("running", 0),
                   "pending": status.get("pending", 0) + status.get("running", 0), "failed": status.get("failed", 0)},
        "recent": [summary_view(i, pname) for i, pname in rows[:6]],
        "categories": [{"category": k, "count": v} for k, v in categories.most_common()],
        "conclusions": [{"conclusion": k, "count": v} for k, v in conclusions.most_common()],
        "activity": [{"date": d.isoformat(), "created": created.get(d, 0), "completed": completed.get(d, 0)} for d in days],
        "pipelines": health,
    }
