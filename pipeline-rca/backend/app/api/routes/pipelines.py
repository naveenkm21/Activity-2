from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db.models import Pipeline, Project, User
from app.db.session import get_db
from app.schemas.api import EdgeIn, PipelineIn, SampleIn
from app.services import pipelines as svc

router = APIRouter(prefix="/api/pipelines", tags=["pipelines"])


def _view(p: Pipeline) -> dict:
    arts = p.artifacts or {}
    return {"id": str(p.id), "name": p.name, "description": p.description, "is_demo": p.is_demo,
            "has_warehouse": bool(p.warehouse_path), "assets": len(p.assets), "edges": len(p.dependencies),
            "metrics": sorted({m.get("name") for a in p.assets for m in (a.metrics or []) if m.get("name")}),
            "sample": arts.get("sample"), "created_at": p.created_at.isoformat(),
            "counts": {"commits": len(arts.get("commits", [])), "schema_snapshots": len(arts.get("schema_snapshots", [])),
                       "dq_results": len(arts.get("dq_results", [])), "runs": len(arts.get("openlineage_runs", []))}}


@router.get("")
def list_pipelines(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Pipeline).join(Project).where(Project.owner_id == user.id).order_by(Pipeline.created_at)).scalars()
    return [_view(p) for p in rows]


@router.post("", status_code=201)
def create_pipeline(body: PipelineIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = svc.create_pipeline(db, user, body.name.strip(), body.description)
    db.commit()
    return _view(p)


@router.get("/samples")
def samples(user: User = Depends(current_user)):
    return svc.sample_catalog()


@router.post("/samples", status_code=201)
def add_sample(body: SampleIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = svc.provision_scenario(db, user, body.scenario_id)
    db.commit()
    return _view(p)


@router.get("/{pipeline_id}")
def get_pipeline(pipeline_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = svc.get_owned_pipeline(db, user, pipeline_id)
    return {**_view(p), "graph": svc.pipeline_graph(p)}


@router.delete("/{pipeline_id}", status_code=204)
def delete_pipeline(pipeline_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = svc.get_owned_pipeline(db, user, pipeline_id)
    db.delete(p)
    db.commit()


@router.get("/{pipeline_id}/assets/{key}")
def get_asset(pipeline_id: uuid.UUID, key: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.asset_detail(svc.get_owned_pipeline(db, user, pipeline_id), key)


@router.post("/{pipeline_id}/files", status_code=201)
async def upload_files(pipeline_id: uuid.UUID, files: list[UploadFile] = File(...), user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    p = svc.get_owned_pipeline(db, user, pipeline_id)
    payload = [(f.filename or "file", await f.read()) for f in files]
    docs = svc.ingest_uploads(db, user, p, payload)
    db.commit()
    return {"documents": [{"id": str(d.id), "filename": d.filename, "doc_type": d.doc_type} for d in docs], "pipeline": _view(p)}


@router.post("/{pipeline_id}/edges", status_code=201)
def add_edge(pipeline_id: uuid.UUID, body: EdgeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = svc.get_owned_pipeline(db, user, pipeline_id)
    res = svc.add_manual_edge(db, p, body.upstream, body.downstream)
    db.commit()
    return res
