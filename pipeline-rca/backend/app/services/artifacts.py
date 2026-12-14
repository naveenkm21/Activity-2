"""Parse pipeline artifacts (uploaded or generated) into a structured `PipelineBundle`.

Supported inputs: dbt manifest.json, dbt run_results.json (data-quality tests), OpenLineage events
(JSON array or NDJSON), git history (JSON export or `git log -p` / unified diff text), schema snapshots
(JSON), manual lineage (JSON), SQL model files, execution logs, CSV extracts and free-text docs.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.graph.lineage import LineageBuilder, normalize_identifier

ALLOWED_EXTENSIONS = {".sql", ".csv", ".json", ".jsonl", ".ndjson", ".log", ".txt", ".md", ".yml", ".yaml",
                      ".diff", ".patch"}


@dataclass
class Document:
    name: str
    doc_type: str
    content: str
    meta: dict = field(default_factory=dict)


@dataclass
class PipelineBundle:
    lineage: LineageBuilder = field(default_factory=LineageBuilder)
    commits: list[dict] = field(default_factory=list)
    schema_snapshots: list[dict] = field(default_factory=list)
    dq_results: list[dict] = field(default_factory=list)
    documents: list[Document] = field(default_factory=list)
    csv_profiles: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    def artifacts_payload(self) -> dict:
        """Structured artifacts persisted on the Pipeline row (JSON)."""
        return {"commits": self.commits, "schema_snapshots": self.schema_snapshots, "dq_results": self.dq_results,
                "openlineage_runs": [r.__dict__ for r in self.lineage.runs], "csv_profiles": self.csv_profiles,
                "lineage_discrepancies": self.lineage.discrepancies(), "meta": self.meta}


# ----------------------------------------------------------------------------- detection

def detect_doc_type(filename: str, text: str) -> tuple[str, object | None]:
    ext = PurePosixPath(filename.lower()).suffix
    if ext == ".sql":
        return "sql", None
    if ext == ".csv":
        return "csv", None
    if ext == ".log":
        return "log", None
    if ext in (".diff", ".patch"):
        return "git_diff", None
    if ext in (".md", ".txt", ".yml", ".yaml"):
        if ext == ".txt" and text.lstrip().startswith("commit ") and "diff --git" in text:
            return "git_diff", None
        return "document", None
    if ext in (".jsonl", ".ndjson"):
        events = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
        return ("openlineage", events) if events and all("eventType" in e for e in events) else ("json", events)
    if ext == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            if "nodes" in data and ("sources" in data or "metadata" in data):
                return "dbt_manifest", data
            if isinstance(data.get("results"), list) and all("unique_id" in r for r in data["results"]):
                return "dq_results", data
            if isinstance(data.get("commits"), list):
                return "git_commits", data["commits"]
            if isinstance(data.get("snapshots"), list):
                return "schema", data["snapshots"]
            if "columns" in data and ("asset" in data or "table" in data):
                return "schema", [data]
            if "edges" in data and "assets" in data:
                return "lineage_manual", data
            if "eventType" in data:
                return "openlineage", [data]
        if isinstance(data, list) and data and isinstance(data[0], dict):
            if all("eventType" in e for e in data):
                return "openlineage", data
            if all("sha" in e for e in data):
                return "git_commits", data
            if all("columns" in e and ("asset" in e or "table" in e) for e in data):
                return "schema", data
        return "json", data
    return "document", None


# ----------------------------------------------------------------------------- parsing

def add_file(bundle: PipelineBundle, filename: str, text: str) -> str:
    """Parse one file into the bundle. Returns the detected document type."""
    doc_type, parsed = detect_doc_type(filename, text)
    meta: dict = {}
    if doc_type == "dbt_manifest":
        bundle.lineage.load_dbt_manifest(parsed)  # type: ignore[arg-type]
        meta["models"] = len([n for n in parsed.get("nodes", {}).values() if n.get("resource_type") == "model"])  # type: ignore[union-attr]
    elif doc_type == "openlineage":
        bundle.lineage.load_openlineage_events(parsed)  # type: ignore[arg-type]
        meta["events"] = len(parsed)  # type: ignore[arg-type]
    elif doc_type == "lineage_manual":
        bundle.lineage.load_manual(parsed)  # type: ignore[arg-type]
    elif doc_type == "dq_results":
        for r in parsed["results"]:  # type: ignore[index]
            uid = r.get("unique_id", "")
            asset = r.get("asset_key") or _asset_from_test_id(uid, bundle)
            bundle.dq_results.append({"test": uid.split(".")[-1] if "." in uid else uid, "unique_id": uid,
                                      "asset_key": asset, "status": r.get("status"), "failures": r.get("failures"),
                                      "message": r.get("message"), "run_at": _run_at(r),
                                      "source_doc": filename})
        meta["tests"] = len(parsed["results"])  # type: ignore[index]
    elif doc_type == "git_commits":
        for c in parsed:  # type: ignore[union-attr]
            bundle.commits.append(_normalise_commit(c, filename, bundle))
        meta["commits"] = len(parsed)  # type: ignore[arg-type]
    elif doc_type == "git_diff":
        commits = parse_git_patch(text, filename, bundle)
        bundle.commits.extend(commits)
        meta["commits"] = len(commits)
    elif doc_type == "schema":
        for s in parsed:  # type: ignore[union-attr]
            bundle.schema_snapshots.append({"asset_key": normalize_identifier(s.get("asset") or s.get("table")),
                                            "captured_at": s.get("captured_at"), "columns": s.get("columns", []),
                                            "source_doc": filename})
        meta["snapshots"] = len(parsed)  # type: ignore[arg-type]
    elif doc_type == "sql":
        key = normalize_identifier(PurePosixPath(filename).stem)
        if key in bundle.lineage.assets:
            if not bundle.lineage.assets[key].sql:
                bundle.lineage.assets[key].sql = text
        meta["asset_key"] = key
    elif doc_type == "csv":
        prof = profile_csv(filename, text)
        bundle.csv_profiles.append(prof)
        meta.update({"rows": prof["rows"], "columns": [c["name"] for c in prof["columns"]]})
    elif doc_type == "log":
        meta["lines"] = text.count("\n") + 1
        meta["errors"] = len(re.findall(r"\b(ERROR|FATAL|FAIL(ED)?)\b", text))
    bundle.documents.append(Document(filename, doc_type, text, meta))
    return doc_type


def _run_at(r: dict) -> str | None:
    if r.get("run_at"):
        return r["run_at"]
    timing = r.get("timing") or []
    return timing[-1].get("completed_at") if timing else None


def _asset_from_test_id(uid: str, bundle: PipelineBundle) -> str | None:
    for key in sorted(bundle.lineage.assets, key=len, reverse=True):
        if key in uid:
            return key
    return None


def _asset_for_path(path: str, bundle: PipelineBundle) -> str | None:
    stem = normalize_identifier(PurePosixPath(path).stem)
    for key, a in bundle.lineage.assets.items():
        if a.file_path and PurePosixPath(a.file_path).name == PurePosixPath(path).name:
            return key
    return stem if stem in bundle.lineage.assets else (stem if path.endswith(".sql") else None)


def _normalise_commit(c: dict, filename: str, bundle: PipelineBundle) -> dict:
    files = []
    for f in c.get("files", []):
        files.append({"path": f.get("path"), "asset_key": f.get("asset_key") or _asset_for_path(f.get("path", ""), bundle),
                      "before": f.get("before"), "after": f.get("after"), "diff": f.get("diff")})
    return {"sha": c.get("sha"), "author": c.get("author"), "date": c.get("date"), "message": c.get("message", ""),
            "files": files, "source_doc": filename}


_COMMIT_RX = re.compile(r"^commit ([0-9a-f]{7,40})", re.M)


def parse_git_patch(text: str, filename: str, bundle: PipelineBundle) -> list[dict]:
    """Parse `git log -p` output or a bare unified diff into commit records.

    `before`/`after` are reconstructed when the current file content is known (from the dbt manifest);
    otherwise only the hunks are kept and analysed textually.
    """
    blocks = _COMMIT_RX.split(text)
    commits: list[dict] = []
    if len(blocks) == 1:
        blocks = ["", "uncommitted", text]
    for i in range(1, len(blocks), 2):
        sha, body = blocks[i], blocks[i + 1]
        author = (re.search(r"^Author:\s*(.+)$", body, re.M) or [None, None])[1]
        date = (re.search(r"^Date:\s*(.+)$", body, re.M) or [None, None])[1]
        header = body.split("diff --git", 1)[0]
        msg = "\n".join(ln.strip() for ln in header.splitlines() if ln.startswith("    ")).strip()
        files = []
        for fpart in body.split("diff --git")[1:]:
            m = re.search(r"\+\+\+ b/(\S+)", fpart)
            path = m.group(1) if m else fpart.split()[0].removeprefix("a/")
            diff = "diff --git" + fpart
            key = _asset_for_path(path, bundle)
            after = bundle.lineage.assets[key].sql if key and key in bundle.lineage.assets else None
            before = reverse_apply(after, diff) if after else None
            files.append({"path": path, "asset_key": key, "before": before, "after": after if before else None,
                          "diff": diff.strip()})
        commits.append({"sha": sha, "author": author, "date": date, "message": msg, "files": files,
                        "source_doc": filename})
    return commits


def reverse_apply(after: str, diff: str) -> str | None:
    """Recover the pre-change file from the post-change file and a unified diff. None if it does not apply."""
    lines = after.splitlines()
    hunks = re.split(r"^@@[^\n]*@@[^\n]*$", diff, flags=re.M)[1:]
    for h in hunks:
        new_part, old_part = [], []
        for ln in h.splitlines():
            if ln.startswith("+") and not ln.startswith("+++"):
                new_part.append(ln[1:])
            elif ln.startswith("-") and not ln.startswith("---"):
                old_part.append(ln[1:])
            elif ln.startswith(" "):
                new_part.append(ln[1:])
                old_part.append(ln[1:])
            elif ln == "":
                continue
        if not new_part:
            return None
        for start in range(len(lines) - len(new_part) + 1):
            if [x.rstrip() for x in lines[start:start + len(new_part)]] == [x.rstrip() for x in new_part]:
                lines[start:start + len(new_part)] = old_part
                break
        else:
            return None
    return "\n".join(lines)


def profile_csv(filename: str, text: str, max_rows: int = 50_000) -> dict:
    reader = csv.reader(io.StringIO(text))
    header = next(reader, [])
    counts = [0] * len(header)
    nulls = [0] * len(header)
    numeric = [True] * len(header)
    rows = 0
    for row in reader:
        rows += 1
        if rows > max_rows:
            break
        for i, v in enumerate(row[: len(header)]):
            counts[i] += 1
            if v.strip() == "" or v.strip().lower() in ("null", "none", "nan"):
                nulls[i] += 1
            else:
                try:
                    float(v)
                except ValueError:
                    numeric[i] = False
    cols = [{"name": h, "null_rate": round(nulls[i] / rows, 4) if rows else 0.0,
             "type": "numeric" if numeric[i] and rows else "text"} for i, h in enumerate(header)]
    return {"file": filename, "rows": min(rows, max_rows), "columns": cols}


def validate_text_payload(filename: str, raw: bytes, max_bytes: int) -> str:
    """Validate an uploaded file and decode it. Raises ValueError with a user-facing message."""
    name = PurePosixPath(filename.replace("\\", "/")).name
    ext = PurePosixPath(name.lower()).suffix
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"{name}: file type '{ext or 'none'}' is not allowed")
    if len(raw) == 0:
        raise ValueError(f"{name}: file is empty")
    if len(raw) > max_bytes:
        raise ValueError(f"{name}: file exceeds the {max_bytes // (1024 * 1024)} MB limit")
    if b"\x00" in raw[:8192]:
        raise ValueError(f"{name}: binary content is not allowed")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{name}: file must be UTF-8 text") from None
    if ext in (".json",):
        try:
            json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"{name}: invalid JSON ({e.msg} at line {e.lineno})") from None
    if ext in (".jsonl", ".ndjson"):
        for n, ln in enumerate(text.splitlines(), 1):
            if ln.strip():
                try:
                    json.loads(ln)
                except json.JSONDecodeError:
                    raise ValueError(f"{name}: invalid JSON on line {n}") from None
    if ext == ".csv":
        first = text.splitlines()[0] if text.splitlines() else ""
        if "," not in first and ";" not in first and "\t" not in first and len(first.split()) > 1:
            raise ValueError(f"{name}: CSV header could not be detected")
    return text


def safe_filename(filename: str) -> str:
    name = PurePosixPath(filename.replace("\\", "/")).name
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "file"
    return name[:150]
