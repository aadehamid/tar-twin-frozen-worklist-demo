"""Stdlib-only fail-closed verifier for the vendored PPC `data/upstream/unit5a-v2/` snapshot (D22 / ADR-0083).

Kept strictly free of third-party imports so `scripts/verify_upstream_unit5a_v2.py` can run
under bare system `python3` while `twin.contracts.UpstreamV2BundleLoader` shares the exact
same verification implementation at runtime.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
from typing import Any

PINNED_UNIT5A_V2_MANIFEST_SHA256 = "a58b63c9e0a8b6cc836d9f5032b16379c1ea04129691c5bb748c4b239d48df4c"

EXPECTED_V2_FILES: tuple[str, ...] = (
    "erp/unit5a-erpnext-projection.json",
    "ot/unit5a-iow-telemetry-t12-t0.json",
    "people/unit5a-epg-roles.json",
    "schedule/unit5a-p6-baseline.json",
)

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


def _load_assert_synthetic_text(repo_root: Path):
    iw_backend = repo_root / "apps" / "impactweb" / "backend"
    if iw_backend.is_dir() and str(iw_backend) not in sys.path:
        sys.path.insert(0, str(iw_backend))
    from impactweb.filter import assert_synthetic_text

    return assert_synthetic_text


def verify_unit5a_v2_bundle(
    v2_dir: Path,
    v1_master_path: Path,
    *,
    expected_manifest_sha256: str = PINNED_UNIT5A_V2_MANIFEST_SHA256,
    repo_root: Path | None = None,
    run_synthetic_filter: bool = True,
) -> dict[str, Any]:
    """Fail-closed offline verifier shared between CLI (`verify_upstream_unit5a_v2.py`) and runtime loader."""
    v2_root = Path(v2_dir)
    if not v2_root.is_dir() or v2_root.is_symlink():
        raise ValueError(f"Missing or symlinked unit5a-v2 directory: {v2_root}")
    v2_resolved = v2_root.resolve()

    if not v1_master_path.is_file():
        raise ValueError(f"Missing vendored unit5a-v1 equipment-master.json: {v1_master_path}")

    actual_rel_files: list[str] = []
    for item in sorted(v2_root.rglob("*")):
        if item.is_symlink():
            raise ValueError(f"Symlink rejected inside unit5a-v2 bundle: {item.relative_to(v2_root).as_posix()}")
        if item.is_file():
            if not item.resolve().is_relative_to(v2_resolved):
                raise ValueError(f"Bundle file resolves outside unit5a-v2 root: {item}")
            actual_rel_files.append(item.relative_to(v2_root).as_posix())

    expected_full_inventory = tuple(sorted(("bundle_manifest.json", *EXPECTED_V2_FILES)))
    if tuple(sorted(actual_rel_files)) != expected_full_inventory:
        raise ValueError(
            f"Bundle inventory mismatch: expected {expected_full_inventory}, got {tuple(sorted(actual_rel_files))}"
        )

    manifest_path = v2_root / "bundle_manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha = _sha256_bytes(manifest_bytes)
    if manifest_sha != expected_manifest_sha256:
        raise ValueError(
            f"unit5a-v2 bundle_manifest.json SHA-256 mismatch: expected {expected_manifest_sha256}, got {manifest_sha}"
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
    if declared_paths != EXPECTED_V2_FILES:
        raise ValueError(f"Manifest files mismatch: expected {EXPECTED_V2_FILES}, got {declared_paths}")

    assert_synthetic = None
    if run_synthetic_filter:
        root = repo_root or v2_resolved.parents[2]
        assert_synthetic = _load_assert_synthetic_text(root)

    verified_docs: dict[str, dict[str, Any]] = {}
    for entry in entries:
        rel_path = str(entry["path"])
        target = v2_root / rel_path
        if target.is_symlink() or not target.resolve().is_relative_to(v2_resolved):
            raise ValueError(f"Unsafe or symlinked bundle payload path: {rel_path}")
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
        if assert_synthetic is not None:
            assert_synthetic(text)
        parsed = json.loads(text)
        if parsed.get("unit_id") != "5A" or parsed.get("provenance") != "SYNTHETIC":
            raise ValueError(f"Payload unit_id/provenance mismatch in {rel_path}")
        verified_docs[rel_path] = parsed

    master = json.loads(v1_master_path.read_text(encoding="utf-8"))
    eq_by_tag = {e["tag"]: e for e in master["major_equipment"]}
    valid_eq = set(eq_by_tag.keys())
    inst_by_tag = {i["tag"]: i for i in master["instruments"]}

    ot_doc = verified_docs["ot/unit5a-iow-telemetry-t12-t0.json"]
    for stream in ot_doc["asset_streams"]:
        eq_tag = stream["equipment_tag"]
        inst_tag = stream["instrument_tag"]
        if eq_tag not in valid_eq:
            raise ValueError(f"OT stream references unknown equipment tag: {eq_tag}")
        eq = eq_by_tag[eq_tag]
        inst = inst_by_tag.get(inst_tag)
        if inst is None or inst.get("parent_tag") != eq_tag or inst.get("unit") != stream["unit"]:
            raise ValueError(f"OT stream {stream['stream_id']} mismatches unit5a-v1 instrument {inst_tag}")
        r_low, r_high = float(inst["range"][0]), float(inst["range"][1])
        for lim_val in stream["limits"].values():
            if not (r_low <= float(lim_val) <= r_high):
                raise ValueError(f"OT stream {stream['stream_id']} limit out of canonical range")
        for pt in stream["points"]:
            val = float(pt["value"])
            if not (r_low <= val <= r_high):
                raise ValueError(f"OT stream {stream['stream_id']} value out of canonical range")
            if stream["unit"] == "bar" and val > float(eq["design_pressure_barg"]):
                raise ValueError(f"OT stream {stream['stream_id']} pressure exceeds canonical design_pressure_barg")
            if stream["unit"] == "degC" and val > float(eq["design_temp_c"]):
                raise ValueError(f"OT stream {stream['stream_id']} temperature exceeds canonical design_temp_c")
        if stream.get("nii_eligible_operating_context"):
            basis = float(eq["operating_pressure_barg"]) if stream["unit"] == "bar" else float(eq["operating_temp_c"])
            tol = max(1.0, basis * 0.05)
            for pt in stream["points"]:
                if abs(float(pt["value"]) - basis) > tol:
                    raise ValueError(
                        f"NII stream {stream['stream_id']} value {pt['value']} deviates from canonical operating basis {basis}"
                    )

    erp_doc = verified_docs["erp/unit5a-erpnext-projection.json"]
    for section in ("items", "purchase_orders", "substitutions", "shadow_work_orders", "historical_actuals_2025"):
        for rec in erp_doc[section]:
            if rec["equipment_tag"] not in valid_eq:
                raise ValueError(f"ERP {section} references unknown equipment tag: {rec['equipment_tag']}")

    sched_doc = verified_docs["schedule/unit5a-p6-baseline.json"]
    act_ids = {a["activity_id"] for a in sched_doc["activities"]}
    for act in sched_doc["activities"]:
        if not set(act["equipment_tags"]).issubset(valid_eq):
            raise ValueError(f"Schedule activity {act['activity_id']} references unknown equipment tag")
    for permit in sched_doc["permits"]:
        if permit["equipment_tag"] not in valid_eq or permit["activity_id"] not in act_ids:
            raise ValueError(f"Permit {permit['permit_id']} has invalid equipment or activity reference")

    return {
        "manifest": manifest,
        "manifest_sha256": manifest_sha,
        "verified_files": len(verified_docs),
        "verified_docs": verified_docs,
        "ot_streams": len(ot_doc["asset_streams"]),
        "erp_pos": len(erp_doc["purchase_orders"]),
        "schedule_activities": len(sched_doc["activities"]),
    }
