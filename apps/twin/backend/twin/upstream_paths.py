"""Shared offline path and document index resolver for vendored PPC unit5a-v1/ bundle.

Resolves read-only plant engineering assets (`plant/`) and observable context documents (`context/`)
from the committed sibling `data/upstream/unit5a-v1/` bundle, falling back to `scenario_dir` only when
an isolated test constructs a synthetic temporary scenario directory without an upstream bundle.
Interactive ISA 5.1 SVGs remain under `data/scenario/dexpi/` per D18 and D21.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

STAGE_LABELS = {
    1: "Stage 1 (2025 Lookback)",
    2: "Stage 2 (May-Jun 2026 PPC-018)",
    3: "Stage 3 (2027-2028 TAR-5A-2028)",
}

_EXT_TO_FILE_FORMAT = {
    ".pdf": "pdf",
    ".eml": "eml",
    ".csv": "csv",
    ".vtt": "vtt",
    ".json": "json",
    ".html": "plotly_html",
    ".htm": "html",
    ".docx": "docx",
    ".pptx": "pptx",
    ".xlsx": "xlsx",
}


def resolve_upstream_unit5a_dir(scenario_dir: Path) -> Path | None:
    """Return the committed sibling `unit5a-v1/` bundle directory if available for `scenario_dir`."""
    sibling = scenario_dir.resolve().parent / "upstream" / "unit5a-v1"
    if (sibling / "bundle_manifest.json").is_file():
        return sibling
    return None


def resolve_equipment_master_path(scenario_dir: Path) -> Path:
    upstream = resolve_upstream_unit5a_dir(scenario_dir)
    if upstream is not None:
        cand = upstream / "plant" / "equipment-master.json"
        if cand.is_file():
            return cand
    return scenario_dir / "equipment-master.json"


def resolve_battery_limit_map_path(scenario_dir: Path) -> Path | None:
    upstream = resolve_upstream_unit5a_dir(scenario_dir)
    if upstream is not None:
        cand = upstream / "plant" / "battery-limit-stream-map.json"
        if cand.is_file():
            return cand
    return None


def resolve_dexpi_xml_dir(scenario_dir: Path) -> Path:
    upstream = resolve_upstream_unit5a_dir(scenario_dir)
    if upstream is not None:
        cand = upstream / "plant" / "dexpi"
        if cand.is_dir():
            return cand
    return scenario_dir / "dexpi"


def resolve_dexpi_svg_dir(scenario_dir: Path) -> Path:
    """Interactive ISA 5.1 SVGs stay in `data/scenario/dexpi/` per D18 and D21."""
    return scenario_dir / "dexpi"


def _load_legacy_index_overlay(scenario_dir: Path) -> dict[str, dict[str, Any]]:
    idx_path = scenario_dir / "documents" / "index.json"
    if not idx_path.is_file():
        return {}
    payload = json.loads(idx_path.read_text(encoding="utf-8"))
    return {str(d["id"]): dict(d) for d in payload.get("documents", []) if d.get("id")}


def _short_text_preview(path: Path, max_chars: int = 600) -> str:
    ext = path.suffix.lower()
    if ext not in {".eml", ".csv", ".vtt", ".json", ".txt", ".md"} or not path.is_file():
        return ""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return raw[:max_chars]


def _mark_archive(doc: dict[str, Any]) -> dict[str, Any]:
    """Keep the original bytes available only as explicit archive downloads."""
    retired = {"DOC-EML-02", "DOC-PDF-01", "DOC-PDF-02", "DOC-PDF-03", "DOC-PDF-05"}
    if (not doc.get("archive_only") and doc.get("stage") != 2
            and doc.get("id") not in retired and not str(doc.get("id", "")).startswith("ART-U5A-")):
        return doc
    note = ("This document belongs to the Unit 5A archive. Use World Model v2 for operating history, "
            "and the daily outage margin.")
    title = str(doc.get("title", doc["id"])).removeprefix("Archive · ")
    # The seal change summary contains only historical scope, hours and cost.
    # Its email body includes retired operating assumptions and stays download-only.
    summary = f"{note} {doc['summary']}" if doc["id"] == "DOC-EML-02" and doc.get("summary") else note
    return {**doc, "archive_only": True, "title": "Archive · " + title, "category": "Unit 5A archive",
            "summary": summary, "preview_text": note}


def load_supporting_documents_index(scenario_dir: Path) -> list[dict[str, Any]]:
    """Return all supporting documents from vendored `unit5a-v1/context/` (or local temp index fallback)."""
    upstream = resolve_upstream_unit5a_dir(scenario_dir)
    if upstream is not None and (upstream / "context" / "timeline-crosswalk.json").is_file():
        ctx_dir = upstream / "context"
        cw = json.loads((ctx_dir / "timeline-crosswalk.json").read_text(encoding="utf-8"))
        ev_rows = json.loads((ctx_dir / "evidence-items.json").read_text(encoding="utf-8"))
        ev_by_art = {str(r["artifact_id"]): r for r in ev_rows if isinstance(r, dict) and r.get("artifact_id")}
        overlay_by_id = _load_legacy_index_overlay(scenario_dir)

        docs: list[dict[str, Any]] = []
        for entry in cw.get("documents", []):
            doc_id = str(entry["artifact_id"])
            filename = str(entry["filename"])
            stage = int(entry.get("stage", 3))
            ts = dict(entry.get("timestamps") or {})
            pb = dict(entry.get("pid_bindings") or {})
            overlay = overlay_by_id.get(doc_id, {})
            ev = ev_by_art.get(doc_id, {})

            # Preserve exact TAR asset tags (equipment, piping lines, PSVs, valves, instruments)
            bound_tags: list[str] = []
            seen_tags: set[str] = set()
            for field in ("equipment_tags", "piping_line_numbers", "psv_tags", "valve_tags", "instrument_tags"):
                for t in pb.get(field) or []:
                    ts_val = str(t).strip()
                    if ts_val and ts_val not in seen_tags:
                        seen_tags.add(ts_val)
                        bound_tags.append(ts_val)

            doc_file = ctx_dir / "documents" / filename
            preview = str(overlay.get("preview_text") or "").strip()
            if not preview:
                preview = _short_text_preview(doc_file) or str(ev.get("claim_text") or entry.get("summary") or "")

            ext = Path(filename).suffix.lower()
            doc_type = str(entry.get("doc_type") or overlay.get("doc_type") or _EXT_TO_FILE_FORMAT.get(ext, "document"))
            file_format = _EXT_TO_FILE_FORMAT.get(ext, doc_type)
            authored_by = str(
                overlay.get("authored_by")
                or ("PPC-018 observable corpus (synthetic)" if stage == 2 else "AI-assisted document authoring")
            )

            docs.append(
                {
                    "id": doc_id,
                    "filename": filename,
                    "title": str(entry.get("title") or overlay.get("title") or doc_id),
                    "doc_type": doc_type,
                    "file_format": file_format,
                    "category": str(entry.get("category") or overlay.get("category") or entry.get("artifact_family") or "Turnaround"),
                    "authored_by": authored_by,
                    "summary": str(entry.get("summary") or overlay.get("summary") or ""),
                    "equipment_tags": bound_tags,
                    "instrument_tags": list(pb.get("instrument_tags") or []),
                    "pid_sheets": list(pb.get("pid_sheets") or []),
                    "ot_tags": list(pb.get("ot_tags") or []),
                    "decision_ids": list(entry.get("decision_ids") or []),
                    "work_request_ids": list(entry.get("work_request_ids") or overlay.get("work_request_ids") or []),
                    "change_request_ids": list(entry.get("change_request_ids") or overlay.get("change_request_ids") or []),
                    "preview_text": preview,
                    "sha256": str(entry.get("sha256") or ""),
                    "byte_size": int(entry.get("byte_size") or 0),
                    "media_type": str(entry.get("media_type") or ""),
                    "stage": stage,
                    "timeline_stage": str(entry.get("stage_label") or STAGE_LABELS.get(stage, f"Stage {stage}")),
                    "authored_at": str(ts.get("authored_at") or ""),
                    "delivered_at": str(ts.get("delivered_at") or ""),
                }
            )
        docs.sort(key=lambda d: (int(d["stage"]), str(d["authored_at"]), str(d["id"])))
        return [_mark_archive(doc) for doc in docs]

    idx_path = scenario_dir / "documents" / "index.json"
    if not idx_path.is_file():
        return []
    payload = json.loads(idx_path.read_text(encoding="utf-8"))
    return [_mark_archive(doc) for doc in payload.get("documents", [])]


def resolve_supporting_document_path(scenario_dir: Path, filename: str) -> Path | None:
    """Resolve a supporting document file safely from vendored `unit5a-v1/context/documents/` or local fallback."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename or Path(filename).name != filename:
        return None
    upstream = resolve_upstream_unit5a_dir(scenario_dir)
    if upstream is not None:
        up_root = (upstream / "context" / "documents").resolve()
        up_target = (up_root / filename).resolve()
        if up_root in up_target.parents and up_target.is_file():
            return up_target
    local_root = (scenario_dir / "documents").resolve()
    local_target = (local_root / filename).resolve()
    if local_root in local_target.parents and local_target.is_file():
        return local_target
    return None
