"""Shared pinned verifier, connector envelope, IdentityCrosswalk, and offline PPC unit5a-v2 loader (D22 / ADR-0083)."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Literal

from pydantic import BaseModel, Field

DataMode = Literal["ppc_live", "ppc_projection_v2"]

PINNED_UNIT5A_V2_MANIFEST_SHA256 = "3371084ee62df3bde765177efc7f1016638391c1a97516e996d894b5a893c52d"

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
    """Fail-closed offline verifier shared between CLI (`verify_upstream_unit5a_v2.py`) and runtime loader.

    Rejects symlinks, nested/unlisted files, manifest SHA-256 drift, hidden tokens, non-synthetic text,
    and any tag/instrument/range mismatch against `unit5a-v1/plant/equipment-master.json`.
    Returns verified in-memory parsed payloads so callers never re-read unverified disk bytes.
    """
    v2_root = Path(v2_dir)
    if not v2_root.is_dir() or v2_root.is_symlink():
        raise ValueError(f"Missing or symlinked unit5a-v2 directory: {v2_root}")
    v2_resolved = v2_root.resolve()

    if not v1_master_path.is_file():
        raise ValueError(f"Missing vendored unit5a-v1 equipment-master.json: {v1_master_path}")

    # Walk full tree and reject ANY symlink (file or directory) plus ANY unlisted file (including nested manifests)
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

    # Cross-layer parity against unit5a-v1/plant/equipment-master.json
    master = json.loads(v1_master_path.read_text(encoding="utf-8"))
    valid_eq = {e["tag"] for e in master["major_equipment"]}
    inst_by_tag = {i["tag"]: i for i in master["instruments"]}

    ot_doc = verified_docs["ot/unit5a-iow-telemetry-t12-t0.json"]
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


def parse_ice_mapping_opc_by_equipment(ice_yaml_path: Path) -> dict[str, set[str]]:
    """Parse canonical `parent_equipment -> {plc_tag, ...}` bindings from PPC `unit5a-ice-mapping.yaml`."""
    text = ice_yaml_path.read_text(encoding="utf-8")
    opc_by_eq: dict[str, set[str]] = {}
    current_parent: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("- friendly_name:"):
            current_parent = None
        elif line.startswith("parent_equipment:"):
            current_parent = line.split(":", 1)[1].strip().strip("'\"")
        elif line.startswith("plc_tag:") and current_parent:
            plc_tag = line.split(":", 1)[1].strip().strip("'\"")
            if plc_tag:
                opc_by_eq.setdefault(current_parent, set()).add(plc_tag)
    return opc_by_eq


class ConnectorEnvelope(BaseModel):
    """Uniform provenance and freshness envelope attached to every external or PPC-projected record."""

    source_system: str
    source_record_id: str
    source_updated_at: str
    source_revision: str = "v2.0.0"
    ingested_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    provenance: str = "SYNTHETIC"
    data_mode: DataMode = "ppc_projection_v2"


class IdentityCrosswalk(BaseModel):
    """Canonical cross-domain identifier mapping for a single Unit 5A major equipment asset."""

    canonical_tag: str
    description: str
    equipment_class: str
    area: str
    sheet: str
    floc_id: str
    dexpi_id: str
    opc_ua_tags: list[str] = Field(default_factory=list)
    erp_item_codes: list[str] = Field(default_factory=list)
    erp_po_numbers: list[str] = Field(default_factory=list)
    impactweb_request_ids: list[str] = Field(default_factory=list)
    p6_activity_ids: list[str] = Field(default_factory=list)
    isolation_envelope_ids: list[str] = Field(default_factory=list)


class UpstreamV2BundleLoader:
    """Fail-closed pinned read-only loader for the vendored PPC `data/upstream/unit5a-v2/` snapshot."""

    def __init__(
        self,
        bundle_dir: Path,
        *,
        v1_master_path: Path | None = None,
        expected_manifest_sha256: str = PINNED_UNIT5A_V2_MANIFEST_SHA256,
        run_synthetic_filter: bool = False,
    ) -> None:
        self.bundle_dir = Path(bundle_dir)
        master_path = v1_master_path or (
            self.bundle_dir.parent / "unit5a-v1" / "plant" / "equipment-master.json"
        )
        verified = verify_unit5a_v2_bundle(
            self.bundle_dir,
            master_path,
            expected_manifest_sha256=expected_manifest_sha256,
            run_synthetic_filter=run_synthetic_filter,
        )
        self.manifest_sha256: str = str(verified["manifest_sha256"])
        self.manifest: dict[str, Any] = verified["manifest"]
        docs = verified["verified_docs"]
        self.ot: dict[str, Any] = docs["ot/unit5a-iow-telemetry-t12-t0.json"]
        self.erp: dict[str, Any] = docs["erp/unit5a-erpnext-projection.json"]
        self.schedule: dict[str, Any] = docs["schedule/unit5a-p6-baseline.json"]
        self.people: dict[str, Any] = docs["people/unit5a-epg-roles.json"]

    def make_envelope(
        self,
        *,
        source_system: str,
        source_record_id: str,
        source_updated_at: str,
        data_mode: DataMode = "ppc_projection_v2",
    ) -> ConnectorEnvelope:
        return ConnectorEnvelope(
            source_system=source_system,
            source_record_id=source_record_id,
            source_updated_at=source_updated_at,
            source_revision=f"unit5a-v2:{self.manifest_sha256[:12]}",
            provenance=str(self.manifest.get("provenance", "SYNTHETIC")),
            data_mode=data_mode,
        )


def build_identity_crosswalk(data_dir: Path) -> dict[str, IdentityCrosswalk]:
    """Join unit5a-v1 DEXPI XML & ICE mapping, scenario envelopes/requests, and verified unit5a-v2 domains."""
    from twin.plant_loader import parse_dexpi_sheets

    data_root = Path(data_dir)
    v1_master_path = data_root / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json"
    ice_mapping_path = data_root / "upstream" / "unit5a-v1" / "ot" / "unit5a-ice-mapping.yaml"
    v1_master = json.loads(v1_master_path.read_text(encoding="utf-8"))
    envelopes = json.loads((data_root / "scenario" / "isolation-envelopes.json").read_text(encoding="utf-8"))
    work_requests = json.loads((data_root / "scenario" / "work-requests.json").read_text(encoding="utf-8"))
    answer_key = json.loads((data_root / "scenario" / "answer-key.json").read_text(encoding="utf-8"))

    # Load verified, manifest-pinned unit5a-v2 snapshot (rejects tampered payload + refreshed manifest)
    v2 = UpstreamV2BundleLoader(data_root / "upstream" / "unit5a-v2", v1_master_path=v1_master_path)

    # Authoritative XML DEXPI IDs directly from pyDEXPI parser
    parsed_dexpi = parse_dexpi_sheets(
        data_root / "upstream" / "unit5a-v1" / "plant" / "dexpi",
        svg_dir=data_root / "scenario" / "dexpi",
    )
    dexpi_eq_by_tag = parsed_dexpi["dexpi_eq"]

    # Authoritative OPC-UA channels directly from PPC unit5a-ice-mapping.yaml (handles many-to-one .SP/.OP)
    opc_by_eq = parse_ice_mapping_opc_by_equipment(ice_mapping_path)
    for stream in v2.ot.get("asset_streams", []):
        opc_by_eq.setdefault(stream["equipment_tag"], set()).add(stream["opc_ua_tag"])

    erp_items_by_eq: dict[str, set[str]] = {}
    for item in v2.erp.get("items", []):
        erp_items_by_eq.setdefault(item["equipment_tag"], set()).add(item["item_code"])

    erp_pos_by_eq: dict[str, set[str]] = {}
    for po in v2.erp.get("purchase_orders", []):
        erp_pos_by_eq.setdefault(po["equipment_tag"], set()).add(po["po_number"])

    p6_by_eq: dict[str, set[str]] = {}
    for act in v2.schedule.get("activities", []):
        for eq in act.get("equipment_tags", []):
            p6_by_eq.setdefault(eq, set()).add(act["activity_id"])

    env_by_eq: dict[str, set[str]] = {}
    for env in envelopes.get("envelopes", []):
        env_id = env.get("id") or env.get("envelope_id")
        if not env_id:
            continue
        for eq in env.get("equipment_tags", []):
            env_by_eq.setdefault(eq, set()).add(str(env_id))

    wr_ids = {wr["request_id"] for wr in work_requests.get("work_requests", [])}
    wr_by_eq: dict[str, set[str]] = {}
    for row in answer_key.get("rows", []):
        tag = row.get("true_tag")
        rid = row.get("request_id")
        if tag and str(tag).lower() != "none" and rid in wr_ids:
            wr_by_eq.setdefault(str(tag), set()).add(rid)

    crosswalk: dict[str, IdentityCrosswalk] = {}
    for eq in v1_master.get("major_equipment", []):
        tag = eq["tag"]
        dexpi_rec = dexpi_eq_by_tag.get(tag)
        if dexpi_rec is None or not dexpi_rec.get("dexpi_id"):
            raise ValueError(f"Canonical equipment tag {tag!r} missing from DEXPI XML sheets")
        crosswalk[tag] = IdentityCrosswalk(
            canonical_tag=tag,
            description=eq.get("description", ""),
            equipment_class=eq.get("equipment_class", ""),
            area=eq.get("area", ""),
            sheet=eq.get("sheet", ""),
            floc_id=eq.get("functional_location", ""),
            dexpi_id=str(dexpi_rec["dexpi_id"]),
            opc_ua_tags=sorted(opc_by_eq.get(tag, set())),
            erp_item_codes=sorted(erp_items_by_eq.get(tag, set())),
            erp_po_numbers=sorted(erp_pos_by_eq.get(tag, set())),
            impactweb_request_ids=sorted(wr_by_eq.get(tag, set())),
            p6_activity_ids=sorted(p6_by_eq.get(tag, set())),
            isolation_envelope_ids=sorted(env_by_eq.get(tag, set())),
        )
    return crosswalk
