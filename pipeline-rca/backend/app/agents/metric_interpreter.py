"""Agent 1 — Metric Interpreter.

Turns a natural-language incident into a structured representation, then *verifies* the reported symptom
against the metric's own table with a read-only query (reported vs. measured change).
"""
from __future__ import annotations

import datetime as dt
import re
import statistics

from app.agents.context import Emitter, PipelineContext, parse_date
from app.llm.provider import LLMError
from app.llm.sanitize import wrap_untrusted

NAME = "metric_interpreter"

_DOWN = r"decreas\w*|drop\w*|fell|fall\w*|declin\w*|down|lower|reduc\w*|collaps\w*|plummet\w*|dip\w*|lost"
_UP = r"increas\w*|spik\w*|rose|rise|rising|jump\w*|higher|surg\w*|inflat\w*|doubl\w*|too high|up"
_STALE = r"not updat\w*|stale|no data|hasn'?t (been )?(updated|refreshed)|not refresh\w*|latest value (is|shown is) from|missing (today|figure)|no \w+ figure"
_FAIL = r"\bfail\w*|\berror\w*|crash\w*|abort\w*|did not run|didn'?t run"
_DQ = r"duplicat\w*|\bnulls?\b|invalid|corrupt\w*|malformed"
_SCHEMA = r"schema|column (missing|renamed|added)|data ?type|type mismatch"
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def interpret(ctx: PipelineContext, incident: dict, *, use_llm: bool, emit: Emitter) -> dict:
    text = f"{incident.get('title', '')}. {incident.get('description', '')}".strip()
    low = text.lower()
    catalog = ctx.metric_catalog()
    emit(NAME, "log", {"message": f"Parsing incident text ({len(text)} chars); {len(catalog)} metrics in catalogue"})

    # ---------------------------------------------------------------- metric
    metric, metric_source = None, None
    selected = (incident.get("metric") or "").strip().lower()
    if selected:
        metric = next((m for m in catalog if m["name"].lower() == selected), None)
        metric_source = "form" if metric else None
    if metric is None:
        best = (0, None)
        for m in catalog:
            for syn in [m["name"].lower(), *[s.lower() for s in m.get("synonyms", [])]]:
                if re.search(rf"(?<![a-z]){re.escape(syn)}(?![a-z])", low) and len(syn) > best[0]:
                    best = (len(syn), m)
        metric = best[1]
        metric_source = "text" if metric else None

    # ---------------------------------------------------------------- direction / magnitude / type
    direction = None
    if re.search(_STALE, low):
        direction = "missing"
    elif re.search(rf"\b({_DOWN})\b", low):
        direction = "decrease"
    elif re.search(rf"\b({_UP})\b", low):
        direction = "increase"
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*(%|percent)", low)
    change = float(m.group(1)) if m else None
    if change is not None and direction == "decrease" and change > 0:
        change = -change
    baseline = "previous_day" if re.search(r"yesterday|previous day|prior day|day before", low) else \
        "previous_week" if re.search(r"last week|previous week|week over week|wow", low) else \
        "trailing_average" if re.search(r"average|usual|normal", low) else None

    if direction == "missing" or re.search(_STALE, low):
        incident_type = "stale_data"
    elif re.search(_FAIL, low) and not metric:
        incident_type = "pipeline_failure"
    elif re.search(_DQ, low):
        incident_type = "data_quality"
    elif re.search(_SCHEMA, low):
        incident_type = "schema_issue"
    elif metric or change is not None:
        incident_type = "metric_anomaly"
    else:
        incident_type = "unknown"

    # ---------------------------------------------------------------- period
    period_end = parse_date(incident.get("period_end"))
    period_start = parse_date(incident.get("period_start"))
    dates = [parse_date(x) for x in re.findall(r"\d{4}-\d{2}-\d{2}", text)]
    ref_year = (period_end or dt.date.today()).year
    for mon, day in re.findall(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b", low):
        try:
            dates.append(dt.date(ref_year, _MONTHS[mon], int(day)))
        except ValueError:
            pass
    dates = sorted(d for d in dates if d)
    if period_end is None and dates:
        period_end = dates[-1]
    if period_start is None and len(dates) >= 2:
        period_start = dates[0]

    symptom = {"decrease": "Unexpected decrease", "increase": "Unexpected increase",
               "missing": "Missing / not updated values"}.get(direction or "", "Unclear symptom")
    used_llm = False

    # ---------------------------------------------------------------- optional LLM extraction (validated)
    if use_llm and ctx.llm and ctx.llm.enabled and (metric is None or direction is None or change is None):
        try:
            names = [c["name"] for c in catalog]
            out = ctx.llm.chat_json(
                "You extract structured fields from data-pipeline incident reports. Reply with JSON only: "
                '{"metric": one of the allowed metric names or null, "direction": "decrease"|"increase"|"missing"|null, '
                '"change_pct": number or null, "baseline": "previous_day"|"previous_week"|"trailing_average"|null}. '
                "Never invent values that are not stated in the report.",
                f"Allowed metrics: {names}\n{wrap_untrusted(text, 'incident report')}")
            used_llm = True
            if metric is None and out.get("metric") in names:
                metric = next(c for c in catalog if c["name"] == out["metric"])
                metric_source = "llm"
            if direction is None and out.get("direction") in ("decrease", "increase", "missing"):
                direction = out["direction"]
            if change is None and isinstance(out.get("change_pct"), (int, float)) and str(abs(out["change_pct"])).split(".")[0] in text:
                change = float(out["change_pct"])  # accepted only if the number appears in the report
            if baseline is None and out.get("baseline") in ("previous_day", "previous_week", "trailing_average"):
                baseline = out["baseline"]
            emit(NAME, "log", {"message": f"LLM extraction merged (provider {ctx.llm.label})"})
        except LLMError as e:
            emit(NAME, "log", {"message": f"LLM extraction unavailable: {e}; using rule-based result"})

    missing = []
    if metric is None:
        missing.append("affected metric (not found in the pipeline's metric catalogue)")
    if period_end is None:
        missing.append("incident date / time period")
    if change is None and direction not in ("missing",):
        missing.append("magnitude of the change")
    if baseline is None and direction in ("decrease", "increase"):
        missing.append("comparison baseline (assumed: previous day)")
        baseline = "previous_day"

    structured = {
        "metric": metric["name"] if metric else None, "metric_source": metric_source,
        "metric_asset": metric["asset"] if metric else None, "metric_column": metric.get("column") if metric else None,
        "metric_date_column": metric.get("date_column") if metric else None,
        "dashboard": metric.get("dashboard") if metric else None,
        "symptom": symptom, "direction": direction, "reported_change_pct": change, "baseline": baseline,
        "incident_type": incident_type, "period_start": period_start.isoformat() if period_start else None,
        "period_end": period_end.isoformat() if period_end else None, "missing_information": missing,
        "status": "pending", "used_llm": used_llm, "observation": None,
    }

    # ---------------------------------------------------------------- verify against the metric table
    if metric and period_end and ctx.in_warehouse(metric["asset"]):
        structured["observation"] = observe_metric(ctx, metric["asset"], metric["column"],
                                                   metric.get("date_column") or ctx.date_column(metric["asset"]),
                                                   period_end, baseline or "previous_day", emit)
        obs = structured["observation"]
        if obs.get("status") == "missing_value" and structured["direction"] != "missing":
            structured["symptom"] += " (measured: no value for the incident date)"
            structured["incident_type"] = "stale_data"
    emit(NAME, "log", {"message": f"Metric={structured['metric']} direction={direction} change={change} type={incident_type}"})
    return structured


def observe_metric(ctx: PipelineContext, asset: str, column: str, date_col: str | None, day: dt.date,
                   baseline: str, emit: Emitter) -> dict:
    if not date_col:
        return {"status": "no_date_column"}
    start = day - dt.timedelta(days=8)
    rec = ctx.executor.run(
        f"SELECT CAST({date_col} AS DATE) AS d, SUM({column}) AS v FROM {asset} "
        f"WHERE CAST({date_col} AS DATE) BETWEEN DATE '{start.isoformat()}' AND DATE '{day.isoformat()}' GROUP BY 1 ORDER BY 1",
        purpose=f"Verify reported change: daily {column} from {asset}", agent=NAME)
    emit(NAME, "query", {"purpose": rec.purpose, "status": rec.validation_status, "rows": rec.row_count})
    if not rec.ok:
        return {"status": "query_failed", "error": rec.error or rec.rejection_reason}
    series = {r[0]: (float(r[1]) if r[1] is not None else None) for r in rec.rows}
    today = series.get(day.isoformat())
    prev_day = series.get((day - dt.timedelta(days=1)).isoformat())
    prior = [v for d, v in series.items() if d < day.isoformat() and v is not None]
    if baseline == "previous_week":
        base = series.get((day - dt.timedelta(days=7)).isoformat())
    elif baseline == "trailing_average":
        base = statistics.mean(prior[-7:]) if prior else None
    else:
        base = prev_day
    noise = statistics.pstdev(prior[-7:]) / statistics.mean(prior[-7:]) if len(prior) >= 3 and statistics.mean(prior[-7:]) else None
    out = {"asset": asset, "column": column, "date": day.isoformat(), "value": today, "baseline_value": base,
           "baseline": baseline, "series": [{"date": d, "value": v} for d, v in sorted(series.items())],
           "trailing_cv": round(noise, 4) if noise is not None else None, "query_sql": rec.sql}
    if today is None:
        out["status"] = "missing_value"
        out["latest_date"] = max(series) if series else None
        out["measured_change_pct"] = None
    elif base:
        out["status"] = "ok"
        out["measured_change_pct"] = round((today - base) / base * 100, 2)
    else:
        out["status"] = "no_baseline"
        out["measured_change_pct"] = None
    return out
