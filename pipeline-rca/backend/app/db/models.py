"""Relational schema. Portable across PostgreSQL (JSONB, native UUID) and SQLite (tests / zero-setup).

Ownership: every user-owned row is reachable from `users.id` through `owner_id` or `project_id`.
All API queries filter by the authenticated user's id.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text,
                        UniqueConstraint, Uuid)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


# --------------------------------------------------------------------------------------------- users

class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    preferences: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    projects: Mapped[list[Project]] = relationship(back_populates="owner", cascade="all, delete-orphan")


class Project(TimestampMixin, Base):
    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)

    owner: Mapped[User] = relationship(back_populates="projects")
    pipelines: Mapped[list[Pipeline]] = relationship(back_populates="project", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_project_owner_name"),)


# ----------------------------------------------------------------------------------------- pipelines

class Pipeline(TimestampMixin, Base):
    __tablename__ = "pipelines"
    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Path of the DuckDB warehouse that diagnostic queries may read (read-only).
    warehouse_path: Mapped[str | None] = mapped_column(String(1000))
    # Artifacts used by agents: git history, logs, schema snapshots, dq results, openlineage events.
    artifacts: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    project: Mapped[Project] = relationship(back_populates="pipelines")
    assets: Mapped[list[PipelineAsset]] = relationship(back_populates="pipeline", cascade="all, delete-orphan")
    dependencies: Mapped[list[PipelineDependency]] = relationship(back_populates="pipeline", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_pipeline_project_name"),)


class PipelineAsset(TimestampMixin, Base):
    __tablename__ = "pipeline_assets"
    id: Mapped[uuid.UUID] = _uuid_pk()
    pipeline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipelines.id", ondelete="CASCADE"), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(300), nullable=False)  # normalised identifier, e.g. fct_revenue
    name: Mapped[str] = mapped_column(String(300), nullable=False)  # display name
    asset_type: Mapped[str] = mapped_column(String(50), nullable=False)  # source|staging|transformation|aggregate|dashboard
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sql_text: Mapped[str | None] = mapped_column(Text)
    file_path: Mapped[str | None] = mapped_column(String(1000))
    columns: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    metrics: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)  # metric names this asset exposes
    provenance: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)  # dbt|openlineage|manual|upload
    meta: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)

    pipeline: Mapped[Pipeline] = relationship(back_populates="assets")
    __table_args__ = (UniqueConstraint("pipeline_id", "key", name="uq_asset_pipeline_key"),)


class PipelineDependency(TimestampMixin, Base):
    __tablename__ = "pipeline_dependencies"
    id: Mapped[uuid.UUID] = _uuid_pk()
    pipeline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipelines.id", ondelete="CASCADE"), index=True, nullable=False)
    upstream_asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline_assets.id", ondelete="CASCADE"), nullable=False)
    downstream_asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline_assets.id", ondelete="CASCADE"), nullable=False)
    provenance: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)

    pipeline: Mapped[Pipeline] = relationship(back_populates="dependencies")
    __table_args__ = (UniqueConstraint("upstream_asset_id", "downstream_asset_id", name="uq_dependency_edge"),)


# -------------------------------------------------------------------------------------- investigations

class Incident(TimestampMixin, Base):
    __tablename__ = "incidents"
    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False)
    pipeline_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pipelines.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    metric: Mapped[str | None] = mapped_column(String(200))
    period_start: Mapped[str | None] = mapped_column(String(10))  # ISO date
    period_end: Mapped[str | None] = mapped_column(String(10))


class Investigation(TimestampMixin, Base):
    __tablename__ = "investigations"
    id: Mapped[uuid.UUID] = _uuid_pk()
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True, nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(50), default="full", nullable=False)
    config: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    current_agent: Mapped[str | None] = mapped_column(String(50))
    structured_incident: Mapped[dict | None] = mapped_column(JSONType)
    dependency_path: Mapped[list | None] = mapped_column(JSONType)
    root_cause_category: Mapped[str | None] = mapped_column(String(50), index=True)
    conclusion: Mapped[str | None] = mapped_column(String(30))
    stats: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    incident: Mapped[Incident] = relationship()
    agent_executions: Mapped[list[AgentExecution]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan", order_by="AgentExecution.order")
    hypotheses: Mapped[list[RootCauseHypothesis]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan", order_by="RootCauseHypothesis.rank")
    __table_args__ = (Index("ix_investigation_owner_created", "owner_id", "created_at"),)


class AgentExecution(Base):
    __tablename__ = "agent_executions"
    id: Mapped[uuid.UUID] = _uuid_pk()
    investigation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True, nullable=False)
    agent_name: Mapped[str] = mapped_column(String(50), nullable=False)
    order: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)  # pending|running|completed|failed|skipped
    task: Mapped[str] = mapped_column(Text, default="", nullable=False)
    progress_log: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    output: Mapped[dict | None] = mapped_column(JSONType)
    used_llm: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    investigation: Mapped[Investigation] = relationship(back_populates="agent_executions")
    findings: Mapped[list[AgentFinding]] = relationship(back_populates="execution", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("investigation_id", "agent_name", name="uq_agent_execution"),)


class AgentFinding(TimestampMixin, Base):
    __tablename__ = "agent_findings"
    id: Mapped[uuid.UUID] = _uuid_pk()
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_executions.id", ondelete="CASCADE"), index=True, nullable=False)
    investigation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True, nullable=False)
    finding_type: Mapped[str] = mapped_column(String(60), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    severity: Mapped[str] = mapped_column(String(20), default="info", nullable=False)
    asset_key: Mapped[str | None] = mapped_column(String(300))
    source: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)  # {kind, ref, location, ...}
    data: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)

    execution: Mapped[AgentExecution] = relationship(back_populates="findings")


# ---------------------------------------------------------------------------------------------- evidence

class EvidenceDocument(TimestampMixin, Base):
    __tablename__ = "evidence_documents"
    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False)
    pipeline_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pipelines.id", ondelete="CASCADE"), index=True)
    investigation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("investigations.id", ondelete="SET NULL"), index=True)
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    doc_type: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    meta: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    origin: Mapped[str] = mapped_column(String(30), default="upload", nullable=False)  # upload|demo|system

    chunks: Mapped[list[EvidenceChunk]] = relationship(back_populates="document", cascade="all, delete-orphan",
                                                       order_by="EvidenceChunk.chunk_index")


class EvidenceChunk(Base):
    __tablename__ = "evidence_chunks"
    id: Mapped[uuid.UUID] = _uuid_pk()
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence_documents.id", ondelete="CASCADE"), index=True, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    start_line: Mapped[int | None] = mapped_column(Integer)
    end_line: Mapped[int | None] = mapped_column(Integer)
    asset_keys: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    flags: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)  # e.g. ["instruction_like"]
    meta: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)  # e.g. {"commit": sha, "path": ...}
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)
    embedding_model: Mapped[str | None] = mapped_column(String(100))

    document: Mapped[EvidenceDocument] = relationship(back_populates="chunks")


# ------------------------------------------------------------------------------------- hypotheses & SQL

class RootCauseHypothesis(TimestampMixin, Base):
    __tablename__ = "root_cause_hypotheses"
    id: Mapped[uuid.UUID] = _uuid_pk()
    investigation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    suspected_asset_key: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # supported|rejected|unresolved
    evidence_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    explained_fraction: Mapped[float | None] = mapped_column(Float)
    supporting_evidence: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    contradicting_evidence: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    score_breakdown: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)

    investigation: Mapped[Investigation] = relationship(back_populates="hypotheses")


class DiagnosticQuery(TimestampMixin, Base):
    __tablename__ = "diagnostic_queries"
    id: Mapped[uuid.UUID] = _uuid_pk()
    investigation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True, nullable=False)
    hypothesis_key: Mapped[str | None] = mapped_column(String(100))
    agent_name: Mapped[str] = mapped_column(String(50), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    sql_text: Mapped[str] = mapped_column(Text, nullable=False)
    validation_status: Mapped[str] = mapped_column(String(20), nullable=False)  # accepted|rejected
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[float | None] = mapped_column(Float)

    result: Mapped[DiagnosticQueryResult | None] = relationship(back_populates="query", cascade="all, delete-orphan",
                                                                uselist=False)


class DiagnosticQueryResult(TimestampMixin, Base):
    __tablename__ = "diagnostic_query_results"
    id: Mapped[uuid.UUID] = _uuid_pk()
    query_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("diagnostic_queries.id", ondelete="CASCADE"), unique=True, nullable=False)
    columns: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    rows: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)

    query: Mapped[DiagnosticQuery] = relationship(back_populates="result")


class InvestigationReport(TimestampMixin, Base):
    __tablename__ = "investigation_reports"
    id: Mapped[uuid.UUID] = _uuid_pk()
    investigation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), unique=True, nullable=False)
    conclusion: Mapped[str] = mapped_column(String(30), nullable=False)  # confirmed|strongly_supported|inconclusive
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[dict] = mapped_column(JSONType, nullable=False)


class AuditLog(TimestampMixin, Base):
    __tablename__ = "audit_logs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    action: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    target: Mapped[str | None] = mapped_column(String(300))
    detail: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)


# -------------------------------------------------------------------------------------------- evaluation

class EvaluationExperiment(TimestampMixin, Base):
    __tablename__ = "evaluation_experiments"
    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    modes: Mapped[list] = mapped_column(JSONType, nullable=False)
    scenario_ids: Mapped[list] = mapped_column(JSONType, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    environment: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)  # embedder, llm, seeds
    summary: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    runs: Mapped[list[EvaluationRun]] = relationship(back_populates="experiment", cascade="all, delete-orphan")


class EvaluationRun(TimestampMixin, Base):
    __tablename__ = "evaluation_runs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    experiment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluation_experiments.id", ondelete="CASCADE"), index=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(50), nullable=False)
    scenario_id: Mapped[str] = mapped_column(String(100), nullable=False)
    fault_type: Mapped[str] = mapped_column(String(50), nullable=False)
    expected_asset: Mapped[str | None] = mapped_column(String(300))
    predicted_asset: Mapped[str | None] = mapped_column(String(300))
    predicted_category: Mapped[str | None] = mapped_column(String(50))
    conclusion: Mapped[str | None] = mapped_column(String(30))
    metrics: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)

    experiment: Mapped[EvaluationExperiment] = relationship(back_populates="runs")
