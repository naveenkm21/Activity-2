"""Read-only diagnostic query execution against a pipeline's DuckDB warehouse.

The connection is separate from the application database, opened `read_only=True`, with external
file/network access disabled and locked configuration. Every call (accepted or rejected) is recorded
through the `audit` callback so investigations keep a full trail of diagnostic SQL.
"""
from __future__ import annotations

import datetime as dt
import decimal
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import duckdb

from app.sqlsafety.validator import validate_select

log = logging.getLogger(__name__)


@dataclass
class QueryRecord:
    purpose: str
    sql: str
    agent: str
    hypothesis_key: str | None
    validation_status: str  # accepted|rejected
    rejection_reason: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    error: str | None = None
    duration_ms: float | None = None

    @property
    def ok(self) -> bool:
        return self.validation_status == "accepted" and self.error is None

    def scalar(self, col: str | int = 0) -> Any:
        if not self.rows:
            return None
        idx = self.columns.index(col) if isinstance(col, str) else col
        return self.rows[0][idx]

    def as_dicts(self) -> list[dict]:
        return [dict(zip(self.columns, r)) for r in self.rows]

    def to_dict(self) -> dict:
        return {"purpose": self.purpose, "sql": self.sql, "agent": self.agent, "hypothesis_key": self.hypothesis_key,
                "validation_status": self.validation_status, "rejection_reason": self.rejection_reason,
                "columns": self.columns, "rows": self.rows, "row_count": self.row_count, "truncated": self.truncated,
                "error": self.error, "duration_ms": self.duration_ms}


def _jsonable(v: Any) -> Any:
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, (bytes, bytearray)):
        return "<binary>"
    return v


class ReadOnlyExecutor:
    def __init__(self, warehouse_path: str | Path | None, *, max_rows: int = 200, timeout_s: float = 10.0,
                 audit: Callable[[QueryRecord], None] | None = None):
        self.path = Path(warehouse_path) if warehouse_path else None
        self.max_rows = max_rows
        self.timeout_s = timeout_s
        self.audit = audit
        self.records: list[QueryRecord] = []
        self._tables: set[str] | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.path is not None and self.path.exists()

    def _connect(self) -> duckdb.DuckDBPyConnection:
        con = duckdb.connect(str(self.path), read_only=True, config={"enable_external_access": "false"})
        con.execute("SET lock_configuration = true")
        return con

    def tables(self) -> set[str]:
        if self._tables is None:
            if not self.available:
                self._tables = set()
            else:
                con = self._connect()
                try:
                    self._tables = {r[0].lower() for r in con.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema='main'").fetchall()}
                finally:
                    con.close()
        return self._tables

    def columns(self, table: str) -> list[tuple[str, str]]:
        if not self.available or table.lower() not in self.tables():
            return []
        con = self._connect()
        try:
            return [(r[0], r[1]) for r in con.execute(
                "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
                [table]).fetchall()]
        finally:
            con.close()

    def run(self, sql: str, *, purpose: str, agent: str, hypothesis_key: str | None = None,
            params: list[Any] | None = None) -> QueryRecord:
        if not self.available:
            rec = QueryRecord(purpose, sql, agent, hypothesis_key, "rejected", "no warehouse is configured for this pipeline")
            return self._finish(rec)
        v = validate_select(sql, self.tables(), self.max_rows)
        if not v.ok:
            rec = QueryRecord(purpose, sql, agent, hypothesis_key, "rejected", v.reason)
            return self._finish(rec)
        rec = QueryRecord(purpose, v.sql, agent, hypothesis_key, "accepted")
        t0 = time.perf_counter()
        con = self._connect()
        timer = threading.Timer(self.timeout_s, con.interrupt)
        try:
            timer.start()
            cur = con.execute(v.sql, params or [])
            rows = cur.fetchmany(self.max_rows + 1)
            rec.columns = [d[0] for d in cur.description or []]
            rec.truncated = len(rows) > self.max_rows
            rec.rows = [[_jsonable(x) for x in r] for r in rows[: self.max_rows]]
            rec.row_count = len(rec.rows)
        except Exception as e:  # noqa: BLE001 - surface any engine error as a recorded result
            rec.error = str(e).splitlines()[0][:500]
        finally:
            timer.cancel()
            con.close()
            rec.duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        return self._finish(rec)

    def _finish(self, rec: QueryRecord) -> QueryRecord:
        with self._lock:
            self.records.append(rec)
        if rec.validation_status == "rejected":
            log.warning("diagnostic SQL rejected (%s): %s", rec.rejection_reason, rec.sql[:200])
        if self.audit:
            try:
                self.audit(rec)
            except Exception:  # pragma: no cover
                log.exception("audit callback failed")
        return rec
