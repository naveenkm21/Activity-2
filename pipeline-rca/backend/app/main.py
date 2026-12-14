"""FastAPI application entry point."""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import auth, investigations, misc, pipelines
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import configure_logging
from app.db.models import Base
from app.db.session import engine

log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    s = get_settings()
    if s.auto_create_schema:
        Base.metadata.create_all(engine)
    from app.services import evaluation, investigations as inv_svc
    n = inv_svc.mark_interrupted()
    evaluation.recover_interrupted()
    if n:
        log.warning("marked %d interrupted investigations as failed", n)

    def warm():
        from app.retrieval.embeddings import get_embedder
        e = get_embedder()
        log.info("embedder ready: %s", e.name)
    threading.Thread(target=warm, daemon=True).start()
    log.info("%s started (env=%s, db=%s, llm=%s)", s.app_name, s.environment, s.database_url.split(":")[0], s.llm_provider)
    yield


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="PipelineRCA API", version="1.0.0", lifespan=lifespan,
                  description="Dependency-aware multi-agent root-cause analysis for data engineering pipelines. "
                              "All diagnostic SQL is read-only.")
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origin_list, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code, content={"error": exc.code, "message": exc.message, "details": exc.details})

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        errors = [{"field": ".".join(str(x) for x in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"error": "validation_failed", "message": "Invalid request", "details": {"errors": errors}})

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse(status_code=500, content={"error": "internal_error", "message": "Unexpected server error"})

    @app.get("/api/health", tags=["meta"])
    def health():
        from app.retrieval.embeddings import embedder_status
        return {"status": "ok", "embeddings": embedder_status(), "llm_provider": s.llm_provider}

    for r in (auth.router, pipelines.router, investigations.router, misc.router):
        app.include_router(r)
    return app


app = create_app()
