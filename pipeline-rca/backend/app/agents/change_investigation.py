"""Agent 3 — Change Investigation.

Collects technical evidence for the candidate assets. Every finding carries a source reference
(`source`) and a stable evidence id (`evidence_id`) so the report can cite it and evaluation can score it.

Evidence sources:
  code     git commits touching candidate models → structural SQL diff (sqlglot)
  schema   consecutive schema snapshots → added/removed/retyped columns
  tests    failing data-quality tests (dbt run_results)
  logs     WARN/ERROR lines near the incident date + ingestion completeness check
  runs     OpenLineage run states (failed / missing runs)
  data     read-only profiling: volume & measure per day, duplicate keys, anomaly onset along the path
  docs     hybrid (dependency-aware) retrieval over all indexed documents
"""
from __future__ import annotations

import datetime as dt
import re
import statistics

from app.agents.context import Emitter, InvestigationConfig, PipelineContext, make_finding, parse_date, ratio
from app.graph.lineage import LineageBuilder
from app.graph.sql_analysis import diff_sql, unified_diff

NAME = "change_investigation"

CHANGE_CATEGORY = {
    "predicate_added": "filter_change", "predicate_removed": "filter_change",
    "join_type_changed": "join_change", "join_condition_changed": "join_change", "join_added": "join_change",
    "join_removed": "join_change", "aggregation_changed": "aggregation_change", "dedup_removed": "duplicate_records",
    "dedup_added": "transformation_logic", "expression_changed": "transformation_logic", "text_changed": "transformation_logic",
}
LOG_HINTS = [
    ("missing_data", r"partial load|timed out|skipped|not available|missing partition|0 rows|incomplete"),
    ("duplicate_records", r"duplicat|re-?deliver|replay|reprocess"),
    ("schema_change", r"schema|contract|data ?type|type .*->|minor units|column \w+:"),
    ("pipeline_failure", r"\berror\b|exception|out of memory|failed|fatal|abort|skip relation"),
]
_LOG_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})\s+(?:\[?\s*)(INFO|WARN(?:ING)?|ERROR|FATAL|DEBUG)?", re.I)


def investigate(ctx: PipelineContext, si: dict, dep: dict, config: InvestigationConfig, emit: Emitter) -> dict:
    findings: list[dict] = []
    examined: set[str] = set()
    candidates = set(dep["candidate_assets"])
    D = parse_date(si.get("period_end")) or _latest_commit_day(ctx) or dt.date.today()
    window_start = D - dt.timedelta(days=config.lookback_days)
    resolver = LineageBuilder()
    resolver.assets = {k: None for k in ctx.graph.nodes}  # type: ignore[assignment]

    # ---------------------------------------------------------------- code changes
    out_of_scope = 0
    for c in ctx.commits:
        cdate = parse_date(c.get("date"))
        for f in c.get("files", []):
            key = f.get("asset_key")
            if not key:
                continue
            if key not in candidates:
                out_of_scope += 1
                continue
            examined.add(key)
            before, after = f.get("before"), f.get("after")
            if before is None or after is None:
                changes = [{"change_type": "text_changed", "description": "Code changed (diff only)", "before": None,
                            "after": None, "detail": {"diff": (f.get("diff") or "")[:3000]}}]
            else:
                changes = [ch.to_dict() for ch in diff_sql(before, after)]
            for ch in changes:
                days_before = (D - cdate).days if cdate else None
                findings.append(make_finding(
                    NAME, "code_change", f"{ch['description']} in {key}",
                    detail=f"Commit {c['sha'][:10]} by {c.get('author')} on {c.get('date')}: \"{c.get('message', '').strip()}\"",
                    severity="high" if days_before is not None and 0 <= days_before <= 2 else "medium",
                    asset_key=key, evidence_id=f"commit:{c['sha']}", category_hint=CHANGE_CATEGORY.get(ch["change_type"]),
                    source={"kind": "git_commit", "ref": c["sha"], "location": f.get("path"), "document": c.get("source_doc"),
                            "author": c.get("author"), "date": c.get("date")},
                    data={**ch, "commit": c["sha"], "message": c.get("message"), "days_before_incident": days_before,
                          "within_window": bool(cdate and window_start <= cdate <= D),
                          "before_sql": before, "after_sql": after,
                          "diff": f.get("diff") or (unified_diff(before or "", after or "", f.get("path") or key))},
                    timestamp=c.get("date")))
    emit(NAME, "log", {"message": f"Analysed {len(ctx.commits)} commits; {out_of_scope} file changes outside the lineage scope"})

    # ---------------------------------------------------------------- schema snapshots
    by_asset: dict[str, list[dict]] = {}
    for s in ctx.schema_snapshots:
        by_asset.setdefault(s["asset_key"], []).append(s)
    for key, snaps in by_asset.items():
        if key not in candidates:
            continue
        examined.add(key)
        snaps.sort(key=lambda s: s.get("captured_at") or "")
        for prev, cur in zip(snaps, snaps[1:]):
            p = {c["name"]: (c.get("type") or "").lower() for c in prev["columns"]}
            q = {c["name"]: (c.get("type") or "").lower() for c in cur["columns"]}
            retyped = {c: (p[c], q[c]) for c in p if c in q and p[c] != q[c]}
            added, removed = sorted(set(q) - set(p)), sorted(set(p) - set(q))
            if not (retyped or added or removed):
                continue
            parts = [f"{c}: {a} → {b}" for c, (a, b) in retyped.items()] + [f"+{c}" for c in added] + [f"-{c}" for c in removed]
            findings.append(make_finding(
                NAME, "schema_change", f"Schema of {key} changed ({', '.join(parts)})",
                detail=f"Snapshots {prev.get('captured_at')} → {cur.get('captured_at')}",
                severity="high" if retyped or removed else "low", asset_key=key, evidence_id=f"schema:{key}",
                category_hint="schema_change", source={"kind": "schema_snapshot", "ref": key, "document": cur.get("source_doc"),
                                                       "location": cur.get("captured_at")},
                data={"retyped": retyped, "added": added, "removed": removed}, timestamp=cur.get("captured_at")))

    # ---------------------------------------------------------------- data-quality tests
    for t in ctx.dq_results:
        if t.get("status") not in ("fail", "error", "warn"):
            continue
        key = t.get("asset_key")
        if key not in candidates:
            continue
        examined.add(key)
        name = t.get("test", "")
        hint = "duplicate_records" if name.startswith("unique") else "missing_data" if "row_count" in name else \
            "schema_change" if "range" in name or "type" in name else "data_quality"
        findings.append(make_finding(
            NAME, "dq_failure", f"Data-quality test failed: {name}", detail=t.get("message") or "",
            severity="high", asset_key=key, evidence_id=f"dq:{name}", category_hint=hint,
            source={"kind": "dq_test", "ref": name, "document": t.get("source_doc"), "location": t.get("run_at")},
            data={"failures": t.get("failures"), "status": t.get("status")}, timestamp=t.get("run_at")))

    # ---------------------------------------------------------------- logs
    for log in ctx.logs:
        findings.extend(_scan_log(log, candidates, D, resolver, examined))

    # ---------------------------------------------------------------- OpenLineage runs
    latest: dict[str, dict] = {}
    for r in sorted(ctx.runs, key=lambda r: r.get("event_time") or ""):
        if r.get("asset_key") and r.get("state") in ("COMPLETE", "FAIL", "ABORT"):
            latest[r["asset_key"]] = r
    for key, r in latest.items():
        if key not in candidates:
            continue
        examined.add(key)
        if r["state"] in ("FAIL", "ABORT"):
            findings.append(make_finding(
                NAME, "run_failure", f"Latest run of {key} failed ({r['state']})", detail=r.get("message") or "",
                severity="high", asset_key=key, evidence_id=f"run:{key}", category_hint="pipeline_failure",
                source={"kind": "openlineage_run", "ref": r.get("run_id"), "location": r.get("event_time"), "job": r.get("job")},
                timestamp=r.get("event_time")))

    # ---------------------------------------------------------------- data profiling (read-only SQL)
    profiles: dict[str, dict] = {}
    measure_chain: dict[str, str] = {}
    if ctx.executor and ctx.executor.available:
        path = [a for a in dep.get("primary_path") or [] if ctx.in_warehouse(a)]
        if si.get("metric_asset") and si.get("metric_column") and path:
            measure_chain = ctx.measure_chain(si["metric_asset"], si["metric_column"], path)
        to_profile = path if dep.get("enabled") and path else sorted(a for a in candidates if ctx.in_warehouse(a))
        for key in to_profile:
            prof = _profile_asset(ctx, key, D, measure_chain.get(key) or _guess_measure(ctx, key, si), emit)
            if prof:
                profiles[key] = prof
                examined.add(key)
                findings.extend(_profile_findings(key, prof))
        if dep.get("enabled") and path:
            onset = _locate_onset(path, profiles, si)
            if onset:
                findings.append(onset)
    emit(NAME, "log", {"message": f"Profiled {len(profiles)} assets with read-only queries"})

    # ---------------------------------------------------------------- retrieval
    retrieved: list[dict] = []
    if ctx.retriever:
        names = [ctx.asset(a).get("name", a) for a in (dep.get("primary_path") or [])[:6]]
        query = " ".join(filter(None, [si.get("metric"), si.get("symptom"), si.get("incident_type"),
                                       si.get("_raw_text"), " ".join(names)]))
        distances = dep.get("distances") if (config.dependency_aware_retrieval and dep.get("enabled")) else None
        hits = ctx.retriever.search(query, top_k=config.retrieval_top_k, mode=config.retrieval_mode,
                                    dependency_distances=distances)
        for h in hits:
            d = h.to_dict()
            retrieved.append(d)
            src = d["source"]
            ev_id = _chunk_evidence_id(src)
            findings.append(make_finding(
                NAME, "retrieved_document", f"Retrieved: {src.get('document')}" + (f" (lines {src.get('start_line')}-{src.get('end_line')})" if src.get("start_line") else ""),
                detail=d["content"][:600], severity="info", asset_key=(d["asset_keys"] or [None])[0],
                evidence_id=ev_id, source={"kind": "document_chunk", "ref": d["chunk_id"], **src},
                data={"score": d["score"], "vector_rank": d["vector_rank"], "bm25_rank": d["bm25_rank"],
                      "dependency_weight": d["dependency_weight"], "asset_keys": d["asset_keys"], "flags": d["flags"]}))
        flagged = sum(1 for d in retrieved if "instruction_like" in d["flags"])
        emit(NAME, "log", {"message": f"Retrieved {len(retrieved)} chunks ({config.retrieval_mode}, dependency prior "
                                      f"{'on' if distances else 'off'}); {flagged} flagged as instruction-like (treated as data)"})
    return {"findings": findings, "profiles": profiles, "measure_chain": measure_chain, "retrieved": retrieved,
            "assets_examined": sorted(examined), "analysis_date": D.isoformat()}


def _latest_commit_day(ctx: PipelineContext) -> dt.date | None:
    days = [parse_date(c.get("date")) for c in ctx.commits]
    days = [d for d in days if d]
    return max(days) + dt.timedelta(days=1) if days else None


def _chunk_evidence_id(src: dict) -> str:
    doc = src.get("document") or ""
    t = src.get("doc_type")
    if t == "git_commits" and src.get("commit"):
        return f"commit:{src['commit']}"
    if t == "log":
        return f"log:{doc}"
    if t == "schema":
        return f"schemadoc:{doc}"
    return f"doc:{doc}"


def _scan_log(log: dict, candidates: set[str], D: dt.date, resolver: LineageBuilder, examined: set[str]) -> list[dict]:
    out: list[dict] = []
    name = log["name"]
    lines = log["content"].splitlines()
    groups: dict[tuple[str | None, str], list[tuple[int, str]]] = {}
    partitions: dict[str, dict] = {}
    last_asset: tuple[str | None, int] = (None, -100)
    job_date: dt.date | None = None
    for i, line in enumerate(lines, 1):
        m = _LOG_LINE.match(line)
        if not m:
            continue
        jd = re.search(r"(?:partition_date|data_date|ds|logical_date)[=:\s]+(\d{4}-\d{2}-\d{2})", line)
        if jd:
            job_date = parse_date(jd.group(1))
        elif re.search(r"job (started|starting)|running with", line, re.I):
            job_date = None
        day = parse_date(m.group(1))
        if job_date is not None:
            if job_date != D:
                continue  # line belongs to a job processing another data date
        elif not day or not (D <= day <= D + dt.timedelta(days=1)):
            continue
        level = (m.group(3) or "INFO").upper()
        assets = {resolver.resolve_key(x) for x in re.findall(r"\b([a-z_]+\.[a-z_]+)\b", line)}
        asset = next((a for a in assets if a in candidates), None)
        if any(a not in candidates for a in assets) and asset is None:
            last_asset = (None, i)
            continue  # line about an out-of-scope asset
        if asset:
            last_asset = (asset, i)
        elif not assets and last_asset[0] and i - last_asset[1] <= 12:
            asset = last_asset[0]  # lines of the same job inherit its asset
        pm = re.search(r"partition (\d+)/(\d+)", line)
        if pm and asset:
            p = partitions.setdefault(asset, {"total": int(pm.group(2)), "loaded": set(), "line": i})
            if re.search(r"\bloaded\b", line, re.I) and level == "INFO":
                p["loaded"].add(int(pm.group(1)))
        if level not in ("WARN", "WARNING", "ERROR", "FATAL") and not re.search(r"\berror\b", line, re.I):
            if not re.search(r"contract .*changed", line, re.I):
                continue
        hint = next((cat for cat, rx in LOG_HINTS if re.search(rx, line, re.I)), "data_quality")
        groups.setdefault((asset, hint), []).append((i, line.strip()))
    for (asset, hint), items in groups.items():
        if asset:
            examined.add(asset)
        first, last = items[0][0], items[-1][0]
        out.append(make_finding(
            NAME, "log_event", f"{len(items)} log line(s) in {name} indicate {hint.replace('_', ' ')}" + (f" for {asset}" if asset else ""),
            detail="\n".join(t for _, t in items[:6]), severity="high" if hint != "data_quality" else "medium",
            asset_key=asset, evidence_id=f"log:{name}", category_hint=hint,
            source={"kind": "log", "ref": name, "document": name, "start_line": first, "end_line": last},
            data={"lines": [n for n, _ in items]}))
    for asset, p in partitions.items():
        complete = len(p["loaded"]) >= p["total"]
        out.append(make_finding(
            NAME, "ingestion_completeness",
            f"Ingestion log: {len(p['loaded'])}/{p['total']} partitions loaded for {asset}",
            detail="All partitions were loaded." if complete else "Some partitions were not loaded.",
            severity="info" if complete else "high", asset_key=asset, evidence_id=f"log:{name}",
            category_hint="missing_data", source={"kind": "log", "ref": name, "document": name, "start_line": p["line"]},
            data={"complete": complete, "loaded": sorted(p["loaded"]), "total": p["total"]}))
    return out


def _guess_measure(ctx: PipelineContext, key: str, si: dict) -> str | None:
    cols = ctx.columns(key)
    metric = (si.get("metric") or "").lower().split()
    for c in cols:
        if any(w and w in c.lower() for w in metric):
            return c
    for c in cols:
        if c.lower() in ("amount", "value", "revenue", "total", "total_revenue", "spend"):
            return c
    return None


def _profile_asset(ctx: PipelineContext, key: str, D: dt.date, measure: str | None, emit: Emitter) -> dict | None:
    dc = ctx.date_column(key)
    if not dc:
        return None
    start = D - dt.timedelta(days=7)
    mexpr = f", SUM({measure}) AS m" if measure else ""
    rec = ctx.executor.run(
        f"SELECT CAST({dc} AS DATE) AS d, COUNT(*) AS n{mexpr} FROM {key} "
        f"WHERE CAST({dc} AS DATE) BETWEEN DATE '{start.isoformat()}' AND DATE '{D.isoformat()}' GROUP BY 1 ORDER BY 1",
        purpose=f"Profile daily volume{' and ' + measure if measure else ''} of {key}", agent=NAME)
    emit(NAME, "query", {"purpose": rec.purpose, "status": rec.validation_status, "rows": rec.row_count})
    if not rec.ok:
        return None
    rows = {r[0]: r for r in rec.rows}
    today = rows.get(D.isoformat())
    base_rows = [r for d, r in rows.items() if d < D.isoformat()]
    med_n = statistics.median([r[1] for r in base_rows]) if base_rows else None
    med_m = statistics.median([float(r[2]) for r in base_rows if r[2] is not None]) if measure and base_rows else None
    prof = {"asset": key, "date_column": dc, "measure": measure, "date": D.isoformat(),
            "rows_today": today[1] if today else 0, "rows_baseline": med_n,
            "measure_today": float(today[2]) if today and measure and today[2] is not None else None,
            "measure_baseline": med_m, "present_today": today is not None,
            "latest_date": max(rows) if rows else None, "sql": rec.sql}
    prof["rows_ratio"] = ratio(prof["rows_today"], med_n)
    prof["measure_ratio"] = ratio(prof["measure_today"], med_m)
    uk = ctx.unique_key(key)
    if uk and uk in ctx.columns(key):
        dup = ctx.executor.run(
            f"SELECT COUNT(*) - COUNT(DISTINCT {uk}) AS duplicate_keys FROM {key} WHERE CAST({dc} AS DATE) = DATE '{D.isoformat()}'",
            purpose=f"Check duplicate {uk} values in {key} on {D}", agent=NAME)
        prof["duplicate_keys"] = dup.scalar() if dup.ok else None
    return prof


def _profile_findings(key: str, p: dict) -> list[dict]:
    out = []
    src = {"kind": "sql_profile", "ref": key, "query": p["sql"]}
    if not p["present_today"]:
        out.append(make_finding(NAME, "freshness", f"{key} has no rows for {p['date']} (latest: {p['latest_date']})",
                                severity="high", asset_key=key, evidence_id=f"profile:{key}", category_hint="pipeline_failure",
                                source=src, data=p))
        return out
    rr, mr = p.get("rows_ratio"), p.get("measure_ratio")
    if rr is not None and abs(rr - 1) > 0.15:
        out.append(make_finding(NAME, "volume_anomaly",
                                f"{key}: {p['rows_today']} rows on {p['date']} vs median {p['rows_baseline']:.0f} ({(rr - 1) * 100:+.1f}%)",
                                severity="medium", asset_key=key, evidence_id=f"profile:{key}",
                                category_hint="missing_data" if rr < 1 else "duplicate_records", source=src, data=p))
    if mr is not None and abs(mr - 1) > 0.15 and (rr is None or abs(rr - 1) <= 0.15):
        out.append(make_finding(NAME, "value_anomaly",
                                f"{key}: {p['measure']} total changed {(mr - 1) * 100:+.1f}% while row volume is normal",
                                severity="medium", asset_key=key, evidence_id=f"profile:{key}",
                                category_hint="schema_change" if mr > 5 or mr < 0.2 else "transformation_logic", source=src, data=p))
    if p.get("duplicate_keys"):
        out.append(make_finding(NAME, "duplicate_keys", f"{key}: {p['duplicate_keys']} duplicate key values on {p['date']}",
                                severity="high", asset_key=key, evidence_id=f"profile:{key}",
                                category_hint="duplicate_records", source=src, data=p))
    return out


def _locate_onset(path: list[str], profiles: dict[str, dict], si: dict) -> dict | None:
    """Find the most upstream asset on the path where the incident's deviation first appears."""
    obs = si.get("observation") or {}
    target = obs.get("measured_change_pct")
    missing = obs.get("status") == "missing_value"
    tol = max(0.08, abs(target or 0) / 100 * 0.5)
    states = []
    onset = None
    for key in path:
        p = profiles.get(key)
        if not p:
            continue
        if missing:
            deviates = not p["present_today"]
        else:
            r = p.get("measure_ratio") if p.get("measure_ratio") is not None else p.get("rows_ratio")
            deviates = r is not None and abs(r - 1) >= tol
        states.append({"asset": key, "deviates": deviates, "rows_ratio": p.get("rows_ratio"),
                       "measure_ratio": p.get("measure_ratio"), "present_today": p["present_today"]})
        if deviates and onset is None:
            onset = key
    if not states:
        return None
    if onset is None:
        title = "No deviation found in the profiled assets on the incident date"
    else:
        upstream_ok = [s["asset"] for s in states if s["asset"] != onset and path.index(s["asset"]) < path.index(onset)]
        title = f"Anomaly first appears at {onset}" + (f" (upstream {', '.join(upstream_ok)} normal)" if upstream_ok else "")
    return make_finding(NAME, "anomaly_onset", title, severity="high" if onset else "info", asset_key=onset,
                        evidence_id=f"profile:{onset}" if onset else None,
                        source={"kind": "propagation_analysis", "ref": "per-asset profiling along the dependency path"},
                        data={"onset": onset, "states": states, "tolerance": tol})
