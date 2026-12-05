#!/usr/bin/env python3
"""Fail-closed offline verifier for the vendored PPC `data/upstream/unit5a-v2/` snapshot (D22 / ADR-0083).

Checks (100% offline, requiring zero hidden PPC files):
  1. `bundle_manifest.json` matches pinned SHA-256 digest and declares the exact 4 required files.
  2. Every declared file exists, matches its SHA-256 and byte size, and zero unlisted files exist under `unit5a-v2/`.
  3. Observable-only forbidden hidden-token scan passes over manifest and all 4 slices.
  4. Synthetic-text policy guard (`impactweb.filter.assert_synthetic_text`) passes on every slice.
  5. Cross-layer referential integrity against `data/upstream/unit5a-v1/plant/equipment-master.json`:
     all equipment tags, instrument tags, parent_tag links, units, and [low, high] instrument ranges match.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

EXPECTED_FILES: tuple[str, ...] = (
    "erp/unit5a-erpnext-projection.json",
    "ot/unit5a-iow-telemetry-t12-t0.json",
    "people/unit5a-epg-roles.json",
    "schedule/unit5a-p6-baseline.json",
)
PINNED_MANIFEST_SHA256 = "3371084ee62df3bde765177efc7f1016638391c1a97516e996d894b5a893c52d"
FORBIDDEN_HIDDEN_TOKENS: tuple[str, ...] = (
    "pearland-petroleum-hidden",
    "r2-hidden",
    "evaluation/hidden",
    "hidden_evaluation_ledger",
    "hidden_truth",
    "secret_vp_counterparty",
)


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def verify_unit5a_v2(repo_root: Path, *, check_pinned_manifest: bool = True) -> dict[str, Any]:
    v2_dir = repo_root / "data" / "upstream" / "unit5a-v2"
    v1_master_path = repo_root / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json"
    if not v2_dir.is_dir():
        raise ValueError(f"Missing vendored unit5a-v2 directory: {v2_dir}")
    if not v1_master_path.is_file():
        raise ValueError(f"Missing vendored unit5a-v1 equipment-master.json: {v1_master_path}")

    manifest_path = v2_dir / "bundle_manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Missing bundle_manifest.json in {v2_dir}")
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha = _sha256_bytes(manifest_bytes)
    if check_pinned_manifest and manifest_sha != PINNED_MANIFEST_SHA256:
        raise ValueError(
            f"unit5a-v2 bundle_manifest.json SHA-256 mismatch: expected {PINNED_MANIFEST_SHA256}, got {manifest_sha}"
        )

    low_manifest = manifest_bytes.decode("utf-8", errors="ignore").lower()
    for tok in FORBIDDEN_HIDDEN_TOKENS:
        if tok in low_manifest:
            raise ValueError(f"Forbidden hidden token {tok!r} found in unit5a-v2 bundle_manifest.json")

    manifest = json.loads(manifest_bytes.decode("utf-8"))
    if manifest.get("schema_version") != "2.0.0":
        raise ValueError(f"Unexpected schema_version: {manifest.get('schema_version')!r}")
    if manifest.get("unit_id") != "5A" or manifest.get("provenance") != "SYNTHETIC":
        raise ValueError("Manifest must declare unit_id='5A' and provenance='SYNTHETIC'")

    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise ValueError("Manifest 'files' must be a list")
    declared_paths = tuple(sorted(str(e.get("path", "")) for e in entries if isinstance(e, dict)))
    if declared_paths != EXPECTED_FILES:
        raise ValueError(f"Manifest files mismatch: expected {EXPECTED_FILES}, got {declared_paths}")

    # Zero unlisted files
    actual_rel_files = tuple(
        sorted(
            p.relative_to(v2_dir).as_posix()
            for p in v2_dir.rglob("*")
            if p.is_file() and p.name != "bundle_manifest.json"
        )
    )
    if actual_rel_files != EXPECTED_FILES:
        raise ValueError(f"Unlisted or missing files under unit5a-v2/: {actual_rel_files}")

    # Load synthetic text checker from IMPACT Web backend
    iw_backend = repo_root / "apps" / "impactweb" / "backend"
    if str(iw_backend) not in sys.path:
        sys.path.insert(0, str(iw_backend))
    from impactweb.filter import assert_synthetic_text

    docs: dict[str, dict[str, Any]] = {}
    for entry in entries:
        rel_path = str(entry["path"])
        target = v2_dir / rel_path
        raw = target.read_bytes()
        if _sha256_bytes(raw) != entry["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {rel_path}")
        if len(raw) != entry["byte_size"]:
            raise ValueError(f"Byte-size mismatch for {rel_path}")
        text = raw.decode("utf-8")
        low = text.lower()
        for tok in FORBIDDEN_HIDDEN_TOKENS:
            if tok in low:
                raise ValueError(f"Forbidden hidden token {tok!r} found in {rel_path}")
        assert_synthetic_text(text)
        parsed = json.loads(text)
        if parsed.get("unit_id") != "5A" or parsed.get("provenance") != "SYNTHETIC":
            raise ValueError(f"Payload unit_id/provenance mismatch in {rel_path}")
        docs[rel_path] = parsed

    # Cross-layer parity against unit5a-v1/plant/equipment-master.json
    master = json.loads(v1_master_path.read_text(encoding="utf-8"))
    valid_eq = {e["tag"] for e in master["major_equipment"]}
    inst_by_tag = {i["tag"]: i for i in master["instruments"]}

    ot_doc = docs["ot/unit5a-iow-telemetry-t12-t0.json"]
    for stream in ot_doc["asset_streams"]:
        eq_tag = stream["equipment_tag"]
        inst_tag = stream["instrument_tag"]
        if eq_tag not in valid_eq:
            raise ValueError(f"OT stream references unknown equipment tag: {eq_tag}")
        inst = inst_by_tag.get(inst_tag)
        if inst is None or inst.get("parent_tag") != eq_tag or inst.get("unit") != stream["unit"]:
            raise ValueError(f"OT stream {stream['stream_id']} mismatches unit5a-v1 instrument {inst_tag}")
        r_low, r_high = float(inst["range"][0]), float(inst["range"][1])
        for lim_val in stream["limits"].values():
            if not (r_low <= float(lim_val) <= r_high):
                raise ValueError(f"OT stream {stream['stream_id']} limit out of canonical range")
        for pt in stream["points"]:
            if not (r_low <= float(pt["value"]) <= r_high):
                raise ValueError(f"OT stream {stream['stream_id']} value out of canonical range")

    erp_doc = docs["erp/unit5a-erpnext-projection.json"]
    for section in ("items", "purchase_orders", "substitutions", "shadow_work_orders", "historical_actuals_2025"):
        for rec in erp_doc[section]:
            if rec["equipment_tag"] not in valid_eq:
                raise ValueError(f"ERP {section} references unknown equipment tag: {rec['equipment_tag']}")

    sched_doc = docs["schedule/unit5a-p6-baseline.json"]
    act_ids = {a["activity_id"] for a in sched_doc["activities"]}
    for act in sched_doc["activities"]:
        if not set(act["equipment_tags"]).issubset(valid_eq):
            raise ValueError(f"Schedule activity {act['activity_id']} references unknown equipment tag")
    for permit in sched_doc["permits"]:
        if permit["equipment_tag"] not in valid_eq or permit["activity_id"] not in act_ids:
            raise ValueError(f"Permit {permit['permit_id']} has invalid equipment or activity reference")

    return {
        "verified_files": len(docs),
        "manifest_sha256": manifest_sha,
        "ot_streams": len(ot_doc["asset_streams"]),
        "erp_pos": len(erp_doc["purchase_orders"]),
        "schedule_activities": len(sched_doc["activities"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify vendored PPC unit5a-v2/ snapshot offline.")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args(argv)
    summary = verify_unit5a_v2(args.repo)
    print(
        f"verify_upstream_unit5a_v2: {summary['verified_files']}/4 manifest SHA-256 digests, "
        f"{summary['ot_streams']} OT streams, {summary['erp_pos']} ERP POs, "
        f"{summary['schedule_activities']} P6 activities, synthetic-text, and offline checks passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
