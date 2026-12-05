"""Common connector envelope, IdentityCrosswalk, and offline PPC unit5a-v2 bundle loader (D22 / ADR-0083)."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

DataMode = Literal["ppc_live", "ppc_projection_v2"]

EXPECTED_V2_FILES: tuple[str, ...] = (
    "erp/unit5a-erpnext-projection.json",
    "ot/unit5a-iow-telemetry-t12-t0.json",
    "people/unit5a-epg-roles.json",
    "schedule/unit5a-p6-baseline.json",
)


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
    """Fail-closed read-only loader for the vendored PPC `data/upstream/unit5a-v2/` snapshot."""

    def __init__(self, bundle_dir: Path, *, expected_manifest_sha256: str | None = None) -> None:
        self.bundle_dir = Path(bundle_dir)
        manifest_path = self.bundle_dir / "bundle_manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Missing unit5a-v2 bundle_manifest.json in {self.bundle_dir}")
        manifest_bytes = manifest_path.read_bytes()
        self.manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
        if expected_manifest_sha256 is not None and self.manifest_sha256 != expected_manifest_sha256:
            raise ValueError(
                f"unit5a-v2 manifest SHA-256 mismatch: expected {expected_manifest_sha256}, got {self.manifest_sha256}"
            )
        self.manifest: dict[str, Any] = json.loads(manifest_bytes.decode("utf-8"))
        entries = self.manifest.get("files", [])
        declared = tuple(sorted(str(e["path"]) for e in entries))
        if declared != EXPECTED_V2_FILES:
            raise ValueError(f"Unexpected unit5a-v2 file set: {declared}")

        loaded: dict[str, dict[str, Any]] = {}
        for entry in entries:
            rel_path = str(entry["path"])
            raw = (self.bundle_dir / rel_path).read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise ValueError(f"Digest mismatch for unit5a-v2/{rel_path}")
            loaded[rel_path] = json.loads(raw.decode("utf-8"))

        self.ot: dict[str, Any] = loaded["ot/unit5a-iow-telemetry-t12-t0.json"]
        self.erp: dict[str, Any] = loaded["erp/unit5a-erpnext-projection.json"]
        self.schedule: dict[str, Any] = loaded["schedule/unit5a-p6-baseline.json"]
        self.people: dict[str, Any] = loaded["people/unit5a-epg-roles.json"]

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
    """Join unit5a-v1 plant master, scenario envelopes/requests, and unit5a-v2 domains by canonical tag."""
    data_root = Path(data_dir)
    v1_master = json.loads((data_root / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json").read_text(encoding="utf-8"))
    envelopes = json.loads((data_root / "scenario" / "isolation-envelopes.json").read_text(encoding="utf-8"))
    work_requests = json.loads((data_root / "scenario" / "work-requests.json").read_text(encoding="utf-8"))
    answer_key = json.loads((data_root / "scenario" / "answer-key.json").read_text(encoding="utf-8"))
    v2 = UpstreamV2BundleLoader(data_root / "upstream" / "unit5a-v2")

    # Map instruments -> parent equipment OPC-UA tags
    opc_by_eq: dict[str, set[str]] = {}
    for inst in v1_master.get("instruments", []):
        parent = inst.get("parent_tag")
        if parent:
            opc_by_eq.setdefault(parent, set()).add(f"REFA.DHT.{inst['tag'].replace('-', '_')}.PV")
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

    # Map known work request IDs by true tag from scenario answer key (synthetic reference)
    wr_ids = {wr["request_id"] for wr in work_requests.get("work_requests", [])}
    wr_by_eq: dict[str, set[str]] = {}
    for row in answer_key.get("rows", []):
        tag = row.get("true_tag")
        rid = row.get("request_id")
        if tag and rid in wr_ids:
            wr_by_eq.setdefault(tag, set()).add(rid)

    crosswalk: dict[str, IdentityCrosswalk] = {}
    for eq in v1_master.get("major_equipment", []):
        tag = eq["tag"]
        crosswalk[tag] = IdentityCrosswalk(
            canonical_tag=tag,
            description=eq.get("description", ""),
            equipment_class=eq.get("equipment_class", ""),
            area=eq.get("area", ""),
            sheet=eq.get("sheet", ""),
            floc_id=eq.get("functional_location", ""),
            dexpi_id=f"DEXPI-{tag}",
            opc_ua_tags=sorted(opc_by_eq.get(tag, set())),
            erp_item_codes=sorted(erp_items_by_eq.get(tag, set())),
            erp_po_numbers=sorted(erp_pos_by_eq.get(tag, set())),
            impactweb_request_ids=sorted(wr_by_eq.get(tag, set())),
            p6_activity_ids=sorted(p6_by_eq.get(tag, set())),
            isolation_envelope_ids=sorted(env_by_eq.get(tag, set())),
        )
    return crosswalk
