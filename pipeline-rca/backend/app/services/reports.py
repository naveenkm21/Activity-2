"""PDF export of a root-cause report (ReportLab). Renders only what is stored in the report record."""
from __future__ import annotations

import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle

BLUE = colors.HexColor("#1d4ed8")
GREY = colors.HexColor("#475569")


def _p(text, style):
    return Paragraph(escape(str(text if text is not None else "")).replace("\n", "<br/>"), style)


def render_pdf(report: dict, meta: dict) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"RCA report — {meta.get('title', '')}", author="PipelineRCA")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], textColor=BLUE, fontSize=16, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=colors.HexColor("#0f172a"), fontSize=12, spaceBefore=8, spaceAfter=4)
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=body, fontSize=8, textColor=GREY)
    code = ParagraphStyle("c", parent=ss["Code"], fontSize=7, leading=9, backColor=colors.HexColor("#f1f5f9"))
    el = [_p("Root-Cause Analysis Report", h1),
          _p(f"Investigation: {meta.get('title')} · Pipeline: {meta.get('pipeline')} · Generated: {meta.get('created_at')}", small),
          Spacer(1, 6), _p(report.get("conclusion_label"), h2), _p(report.get("headline"), body),
          _p(report.get("uncertainty"), small), _p("Incident summary", h2), _p(report.get("incident_summary"), body)]

    rc = report.get("root_cause")
    if rc:
        el += [_p("Leading root cause", h2), _p(f"{rc['title']} — status: {rc['status']}, evidence score {rc['score']:.2f}"
                                                 + (f", explains ~{rc['explained_fraction']:.0%} of the change" if rc.get('explained_fraction') is not None else ""), body),
               _p(rc.get("description"), body)]

    el.append(_p("Ranked hypotheses", h2))
    rows = [["#", "Hypothesis", "Status", "Score", "Explained"]]
    for h in report.get("hypotheses", []):
        rows.append([h.get("rank"), _p(h["title"], body), h["status"], f"{h['score']:.2f}",
                     f"{h['explained_fraction']:.0%}" if h.get("explained_fraction") is not None else "—"])
    t = Table(rows, colWidths=[8 * mm, 100 * mm, 22 * mm, 18 * mm, 20 * mm], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")), ("FONTSIZE", (0, 0), (-1, -1), 8),
                           ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    el.append(t)

    for h in report.get("hypotheses", [])[:6]:
        el.append(_p(f"{h['rank']}. {h['title']}", ParagraphStyle("h3", parent=body, fontName="Helvetica-Bold", spaceBefore=6)))
        el.append(_p(h.get("description"), body))
        for s in h.get("supporting", [])[:8]:
            el.append(_p(f"+ {s['title']} [{s.get('kind')}: {s['source'].get('ref') or s['source'].get('document') or ''}] — {s['reason']}", small))
        for c in h.get("contradicting", [])[:8]:
            el.append(_p(f"− {c['title']} — {c['reason']}", small))

    el.append(_p("Dependency path", h2))
    el.append(_p(" → ".join(report.get("dependency_path") or []) or "not available", body))
    el.append(_p("How the issue propagated", h2))
    for s in report.get("propagation") or []:
        el.append(_p(f"{s['step']}. {s['text']}", body))
    if not report.get("propagation"):
        el.append(_p("No propagation path (no confirmed root cause).", body))

    el.append(_p("Recommended actions", h2))
    for a in report.get("recommended_actions") or []:
        el.append(_p(f"• {a}", body))
    el.append(_p("Limitations", h2))
    for a in report.get("limitations") or []:
        el.append(_p(f"• {a}", body))
    if report.get("llm_narrative"):
        el += [_p("Model-generated narrative (from the facts above)", h2), _p(report["llm_narrative"], body)]

    el.append(_p("Diagnostic queries (read-only)", h2))
    for i, q in enumerate(report.get("diagnostic_queries") or [], 1):
        el.append(_p(f"Q{i}. {q['purpose']} — {q['validation_status']}"
                     + (f", {q['row_count']} rows, {q['duration_ms']} ms" if q['validation_status'] == 'accepted' else f": {q.get('rejection_reason')}"), small))
        el.append(Preformatted(q["sql"][:1500], code, maxLineLength=130))
        if q.get("rows"):
            el.append(_p("Result: " + "; ".join(str(dict(zip(q["columns"], r))) for r in q["rows"][:3])[:600], small))
    gw = report.get("generated_with") or {}
    el += [Spacer(1, 8), _p(f"Generated with LLM: {gw.get('llm')}. Configuration: {gw.get('config')}. "
                           "This system is diagnostic only; it made no changes to pipelines or data.", small)]
    doc.build(el)
    return buf.getvalue()
