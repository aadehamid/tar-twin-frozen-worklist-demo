"""Connector envelope, IdentityCrosswalk, and offline PPC unit5a-v2 bundle loader (D22 / ADR-0083)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from twin.v2_bundle_verify import (
    EXPECTED_V2_FILES,
    FORBIDDEN_HIDDEN_TOKENS,
    PINNED_UNIT5A_V2_MANIFEST_SHA256,
    verify_unit5a_v2_bundle,
)

DataMode = Literal["ppc_live", "ppc_projection_v2"]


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

    v2 = UpstreamV2BundleLoader(data_root / "upstream" / "unit5a-v2", v1_master_path=v1_master_path)

    parsed_dexpi = parse_dexpi_sheets(
        data_root / "upstream" / "unit5a-v1" / "plant" / "dexpi",
        svg_dir=data_root / "scenario" / "dexpi",
    )
    dexpi_eq_by_tag = parsed_dexpi["dexpi_eq"]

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


__all__ = [
    "ConnectorEnvelope",
    "DataMode",
    "EXPECTED_V2_FILES",
    "FORBIDDEN_HIDDEN_TOKENS",
    "IdentityCrosswalk",
    "PINNED_UNIT5A_V2_MANIFEST_SHA256",
    "UpstreamV2BundleLoader",
    "build_identity_crosswalk",
    "parse_ice_mapping_opc_by_equipment",
    "verify_unit5a_v2_bundle",
]
