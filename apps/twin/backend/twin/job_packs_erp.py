"""Slice B1: Versioned WorkPackageRevision, ERPNext/v2 ErpClient, Cold Eyes gates, and EPG contractor review lane."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from twin.clusters import in_scope
from twin.asset_context import list_temporary_repairs
from twin.observable import EvidenceUnavailable, ObservableClient, _parse_aware_utc

TAR_START_DT = datetime(2028, 5, 1, 6, 0, 0, tzinfo=timezone.utc)
INITIAL_REV1_PUBLISHED_UTC = "2028-02-01T00:00:00Z"

ContractorAction = Literal["comment", "acknowledge_revision", "flag_field_constraint"]

_EQUIPMENT_STANDARDS: dict[str, list[str]] = {
    "reactor": ["API 510", "API RP 941 (HTHA)", "ASME PCC-1", "OSHA 29 CFR 1910.119(l)"],
    "exchanger": ["API 510", "TEMA Class R", "ASME PCC-1", "API RP 584"],
    "heater": ["API 560", "API 573", "ASME B31.3", "API RP 584"],
    "column": ["API 510", "API 579-1", "ASME PCC-1", "OSHA 29 CFR 1910.119(l)"],
    "compressor": ["API 617", "API 682", "ASME PCC-1"],
    "vessel": ["API 510", "API 580", "HOIS-RP-103"],
    "pump": ["API 610", "API 682"],
}


class RevisionConflictError(RuntimeError):
    """Raised when a mutation targets a superseded, stale, or mismatched revision or exercise epoch."""


class ScopeEditPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    change_summary: str = Field(min_length=3, max_length=500)
    expected_epoch: int | None = Field(default=None, ge=1)


class CreateRevisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision_note: str = Field(min_length=3, max_length=500)
    redline_summary: str | None = Field(default=None, max_length=500)
    expected_epoch: int | None = Field(default=None, ge=1)


class ContractorReviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contractor_id: str = Field(min_length=3, max_length=40)
    action: ContractorAction
    note: str = Field(min_length=3, max_length=1000)
    expected_revision_id: str = Field(min_length=4, max_length=64)
    expected_epoch: int | None = Field(default=None, ge=1)


class ErpClient(ObservableClient):
    def get_materials_readiness(self, *, as_of_month: str = "T-0") -> dict[str, Any]:
        return self.materials_from(self.sections("erp", as_of_month), as_of_month)

    def materials_from(self, rows: dict[str, list[dict]], as_of_month: str) -> dict[str, Any]:
        cutoff_ts, cutoff_dt = self.cutoff(as_of_month)
        raw_pos = rows["purchase_orders"]
        raw_subs = rows["substitutions"]
        reviews = rows["review_records"]
        if len({r["kind"] for r in reviews}) != len(reviews):
            raise EvidenceUnavailable("Ambiguous PPC review revision")
        calendar = next((r for r in reviews if r["kind"] == "calendar"), {})
        start = _parse_aware_utc(calendar.get("window_start_utc"))
        # SKU descriptions are static dictionary data. Join only to visible purchase orders.
        catalog = {it["item_code"]: it for it in self.projection("erp").get("items", [])}
        items_by_code = {}

        visible_subs: list[dict[str, Any]] = []
        pending_tech_sub_pos: set[str] = set()
        for sub in raw_subs:
            is_tech = sub.get("kind") == "technical" or bool(sub.get("engineering_review_required"))
            routing_roles = (
                ["Lead Inspection Engineer", "Process Safety Lead"]
                if is_tech
                else ["Materials & Logistics Lead"]
            )
            enriched = copy.deepcopy(sub)
            enriched.pop("_section", None)
            enriched["routing_roles"] = routing_roles
            enriched["blocks_cold_eyes"] = is_tech and str(sub.get("metallurgy_signoff_status", "")).lower() != "approved"
            if enriched["blocks_cold_eyes"]:
                pending_tech_sub_pos.add(str(sub.get("po_number", "")))
            visible_subs.append(enriched)

        # Resolve each PO strictly from lifecycle_events with published_at_utc <= cutoff_dt.
        # Prefer event-level promised_eta_utc / lead_time_weeks when supplied, and compare unrounded timestamps.
        weeks_until_tar = round((start - cutoff_dt).total_seconds() / (7 * 86400), 1) if start else None
        resolved_pos: list[dict[str, Any]] = []
        for po in raw_pos:
            events = po.get("lifecycle_events", [])
            visible_events: list[tuple[datetime, dict[str, Any]]] = []
            for ev in events:
                ev_dt = _parse_aware_utc(ev.get("published_at_utc"))
                if ev_dt is not None and ev_dt <= cutoff_dt:
                    visible_events.append((ev_dt, copy.deepcopy(ev)))
            if not visible_events:
                continue
            visible_events.sort(key=lambda pair: pair[0])
            latest_ev = visible_events[-1][1]
            status_as_of = str(latest_ev["status"])
            kitting_as_of = str(latest_ev["kitting_status"])

            # Carry forward ETA and lead time independently across chronological visible events
            # so a later status-only update never erases an earlier ETA slip.
            effective_eta_str = str(po.get("promised_eta_utc") or "")
            effective_lead_weeks = int(po.get("lead_time_weeks", 0))
            for _, ev in visible_events:
                if ev.get("promised_eta_utc"):
                    effective_eta_str = str(ev["promised_eta_utc"])
                if ev.get("lead_time_weeks") is not None:
                    effective_lead_weeks = int(ev["lead_time_weeks"])
            eta_dt = _parse_aware_utc(effective_eta_str)
            slack_seconds = (start - eta_dt).total_seconds() if start and eta_dt else None
            # Unrounded check: even 1 second after the issued start is a slip
            slips_past_tar_start = slack_seconds < 0 if slack_seconds is not None else None
            days_slack_display = int(round(slack_seconds / 86400)) if slack_seconds is not None else None
            item_meta = catalog.get(po["item_code"], {})
            if item_meta.get("equipment_tag") == po["equipment_tag"]:
                items_by_code[po["item_code"]] = {k: item_meta[k] for k in (
                    "equipment_tag", "item_code", "item_name", "item_group", "stock_uom") if k in item_meta}
            else:
                item_meta = {}

            if po["po_number"] in pending_tech_sub_pos or kitting_as_of == "Substitution Pending":
                feasibility = "pending_technical_substitution"
            elif status_as_of == "At Risk" and not slips_past_tar_start:
                feasibility = "at_risk"
            elif slack_seconds is None:
                feasibility = "timing_unverified"
            elif status_as_of == "On Hand" and kitting_as_of == "Kitted":
                feasibility = "feasible_on_hand"
            elif slips_past_tar_start:
                feasibility = "critical_slip_past_tar_start"
            elif status_as_of == "In Transit":
                feasibility = "feasible_in_transit"
            else:
                feasibility = "ordered_tracking"

            resolved_pos.append(
                {
                    "po_number": po["po_number"],
                    "item_code": po["item_code"],
                    "item_name": item_meta.get("item_name", po["item_code"]),
                    "item_group": item_meta.get("item_group", "Unit 5A Material"),
                    "unit_cost_usd": po.get("unit_cost_usd"),
                    "equipment_tag": po["equipment_tag"],
                    "supplier": po["supplier"],
                    "warehouse": po["warehouse"],
                    "ordered_at_utc": po["ordered_at_utc"],
                    "promised_eta_utc": effective_eta_str,
                    "lead_time_weeks": effective_lead_weeks,
                    "is_long_lead": effective_lead_weeks >= 40,
                    "slips_past_tar_start": slips_past_tar_start,
                    "days_slack_to_tar_start": days_slack_display,
                    "status": status_as_of,
                    "kitting_status": kitting_as_of,
                    "status_as_of_utc": latest_ev["published_at_utc"],
                    "feasibility_status": feasibility,
                }
            )

        resolved_pos.sort(
            key=lambda r: (
                r["days_slack_to_tar_start"] if r["days_slack_to_tar_start"] is not None else 99999,
                r["po_number"],
            )
        )

        unverified = any(p["slips_past_tar_start"] is None for p in resolved_pos)
        return {
            "unit_id": "5A",
            "site_code": "SITE-REF-A",
            "erp_system": self.projection("erp").get("erp_system") if not self.live else "PPC observable",
            "as_of_month": as_of_month,
            "as_of_timestamp_utc": cutoff_ts,
            "tar_start_utc": calendar.get("window_start_utc"),
            "weeks_until_tar_start": weeks_until_tar,
            **self.provenance("erp", as_of_month),
            "review_records": reviews,
            "summary": {
                "po_count": len(resolved_pos),
                "long_lead_po_count": sum(1 for p in resolved_pos if p["is_long_lead"]),
                "kitted_count": sum(1 for p in resolved_pos if p["kitting_status"] == "Kitted"),
                "at_risk_slip_count": None if unverified else sum(
                    1 for p in resolved_pos if p["slips_past_tar_start"]
                ),
                "pending_technical_substitution_count": sum(
                    1 for s in visible_subs if s["blocks_cold_eyes"]
                ),
            },
            "items": list(items_by_code.values()),
            "purchase_orders": resolved_pos,
            "substitutions": visible_subs,
        }


class JobPackRegistry:
    """Durable, epoch-isolated registry of immutable WorkPackageRevisions, role-owned Cold Eyes gates, and EPG contractor reviews."""

    def __init__(
        self,
        *,
        data_dir: Path,
        plant_store: Any,
        erp_client: ErpClient,
        state_db_path: Path | None = None,
        baseline_pipeline_factory: Any | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.plant_store = plant_store
        self.erp_client = erp_client
        self._state_db_path = Path(state_db_path) if state_db_path else None
        self._baseline_pipeline_factory = baseline_pipeline_factory
        # As-issued engineering forms part of the immutable baseline, even if the
        # upstream drawing changes before the first read of this exercise.
        self._issued_orders = self._orders(erp_client.projection("erp").get("review_records", []))
        self._lock = threading.Lock()
        self._packages_by_key: dict[tuple[str, int], dict[str, dict[str, Any]]] = {}
        self._pinned_rev1_scope_items: list[dict[str, Any]] = self._load_pinned_baseline_scope_items()
        if self._state_db_path is not None:
            self._init_db()

    def _load_pinned_baseline_scope_items(self) -> list[dict[str, Any]]:
        """Bind REV1's baseline fingerprint to a deterministically matched immutable scenario snapshot."""
        scen_dir = self.data_dir / "scenario"
        wr_path = scen_dir / "work-requests.json"
        if not wr_path.is_file() or self._baseline_pipeline_factory is None:
            return []
        try:
            raw = json.loads(wr_path.read_text(encoding="utf-8"))
            rows = raw.get("work_requests", raw) if isinstance(raw, dict) else raw
            if not isinstance(rows, list):
                return []
            pipeline = self._baseline_pipeline_factory()
            out: list[dict[str, Any]] = []
            for r in rows:
                if not isinstance(r, dict):
                    continue
                if r.get("status") == "deleted":
                    continue
                matched = pipeline.match_work_request(r, use_ai=False, live_ai=False)
                out.append(
                    {
                        "request_id": str(r.get("request_id") or r.get("id") or ""),
                        "version": int(r.get("version") or 1),
                        "title": str(r.get("title") or ""),
                        "description": str(r.get("description") or ""),
                        "equipment_text": str(r.get("equipment_text") or ""),
                        "category": str(r.get("category") or ""),
                        "estimate_hours": float(r.get("estimate_hours") or 0.0),
                        "estimate_cost_usd": float(r.get("estimate_cost_usd") or 0.0),
                        "status": str(r.get("status") or ""),
                        "resolved_tag": str(matched.get("resolved_tag") or ""),
                    }
                )
            return out
        except Exception:
            return []

    def _init_db(self) -> None:
        assert self._state_db_path is not None
        self._state_db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self._state_db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wave_b_job_packs (
                    exercise_id TEXT NOT NULL,
                    exercise_epoch INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (exercise_id, exercise_epoch)
                )
                """
            )
            conn.commit()

    def _load_persisted(self, exercise_id: str, exercise_epoch: int) -> dict[str, dict[str, Any]] | None:
        if self._state_db_path is None:
            return None
        with sqlite3.connect(self._state_db_path) as conn:
            row = conn.execute(
                "SELECT payload_json FROM wave_b_job_packs WHERE exercise_id = ? AND exercise_epoch = ?",
                (exercise_id, exercise_epoch),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row[0])

    def _save_persisted(self, exercise_id: str, exercise_epoch: int, pkgs: dict[str, dict[str, Any]]) -> None:
        if self._state_db_path is None:
            return
        blob = json.dumps(pkgs, sort_keys=True)
        with sqlite3.connect(self._state_db_path) as conn:
            conn.execute(
                """
                INSERT INTO wave_b_job_packs (exercise_id, exercise_epoch, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT(exercise_id, exercise_epoch) DO UPDATE SET payload_json = excluded.payload_json
                """,
                (exercise_id, exercise_epoch, blob),
            )
            conn.commit()

    @staticmethod
    def _orders(records: list[dict]) -> dict[str, dict]:
        return {r["equipment_tag"]: r for r in records if r["kind"] == "work_order"}

    def _snapshot(self, month: str, *, write: bool = False) -> dict:
        snap = self.erp_client.get_materials_readiness(as_of_month=month)
        snap["people"] = self.erp_client.people(month)
        if write:
            # Build the same evidence the result view will require before any mutation.
            list_temporary_repairs([], records=snap["review_records"])
            if not snap["tar_start_utc"]:
                raise EvidenceUnavailable("No authorized work package calendar")
        return snap

    def _order_link(self, pkg: dict, snap: dict, scope: list[dict]) -> tuple[dict | None, str]:
        order = self._orders(snap["review_records"]).get(pkg["equipment_tag"])
        if not order:
            return None, "no_order"
        requests = [i for i in scope if i["request_id"] in order["request_ids"]]
        if any(not in_scope(r) for r in requests):
            return order, "outside_active_scope"
        if len(requests) == len(order["request_ids"]) and all(
                r.get("resolved_tag") == pkg["equipment_tag"] for r in requests):
            return order, "confirmed"
        return order, "confirmation_required"

    def _require_active_order(self, pkg: dict, snap: dict, scope: list[dict]) -> None:
        if self._order_link(pkg, snap, scope)[1] == "outside_active_scope":
            raise RevisionConflictError("Request outside active scope. Check the decision in IMPACT Web.")

    def _planning_basis(self, pkg: dict, rev: dict | None, snap: dict, scope: list[dict]) -> dict | None:
        order, request_status = self._order_link(pkg, snap, scope)
        if not order or not rev:
            return None
        records = {r["kind"]: r for r in snap["review_records"]}

        def linked(kind: str):
            row = records.get(kind)
            if row and row["order_id"] == order["record_id"] and row["revision_id"] == order["revision_id"]:
                return row
            return None

        materials = linked("materials")
        required = [row for row in materials["lines"] if row["required"]] if materials else []
        unmet = sum(max(0, line["quantity"] - line["staged_qty"]) for line in required) if required else None
        return {
            "order": order, "assignments": linked("assignments"), "materials": materials, "unmet_quantity": unmet,
            "request_status": request_status,
            "approval_applies_to_current_revision": (
                request_status != "outside_active_scope" and not rev["stale"] and order["status"] == "approved_for_planning"
                and rev["revision_id"] == order["revision_id"] and bool(order["approved_by"])
            ),
        }

    def _compute_scope_fingerprint(
        self,
        equipment_tag: str,
        scope_edit_seq: int,
        scope_items: list[dict[str, Any]],
        snap: dict | None = None,
    ) -> str:
        """Bind revision fingerprint to real sync.py WorkRequest versions, descriptions, estimates, and drawings."""
        eq = self.plant_store.get_equipment(equipment_tag) or {}
        relevant = sorted(
            [
                {
                    "request_id": str(it.get("request_id") or it.get("id") or ""),
                    "version": int(it.get("version") or 1),
                    "title": str(it.get("title") or ""),
                    "description": str(it.get("description") or ""),
                    "equipment_text": str(it.get("equipment_text") or ""),
                    "category": str(it.get("category") or ""),
                    "estimate_hours": float(it.get("estimate_hours") or it.get("estimated_hours") or 0.0),
                    "estimate_cost_usd": float(it.get("estimate_cost_usd") or 0.0),
                    "status": str(it.get("status") or ""),
                    "resolved_tag": str(it.get("resolved_tag") or ""),
                }
                for it in scope_items
                if equipment_tag in {it.get("resolved_tag"), it.get("equipment_tag"), it.get("tag")}
            ],
            key=lambda x: x["request_id"],
        )
        orders = self._issued_orders if snap is None else self._orders(snap["review_records"])
        order = orders.get(equipment_tag)
        raw = json.dumps(
            {
                "tag": equipment_tag,
                **({"engineering": order} if order else {}),
                "sheet": str(eq.get("sheet", "")),
                "edit_seq": scope_edit_seq,
                "items": relevant,
            },
            sort_keys=True,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def _required_bom_by_equipment(self) -> dict[str, list[str]]:
        erp_doc = self.erp_client.projection("erp")
        bom: dict[str, list[str]] = {}
        for it in erp_doc.get("items", []):
            # Exclude optional if-found discovery kits from mandatory base BOM
            if it.get("item_group") == "Unit 5A Discovery Kits":
                continue
            bom.setdefault(str(it["equipment_tag"]), []).append(str(it["item_code"]))
        for k in bom:
            bom[k].sort()
        return bom

    def _existing_packages(self, exercise_id: str, epoch: int) -> dict[str, dict[str, Any]] | None:
        cached = self._packages_by_key.get((exercise_id, epoch))
        return cached if cached is not None else self._load_persisted(exercise_id, epoch)

    def _ensure_exercise_packages(
        self,
        exercise_id: str,
        exercise_epoch: int,
        scope_items: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        key = (exercise_id, exercise_epoch)
        loaded = self._existing_packages(exercise_id, exercise_epoch)
        if loaded is not None:
            self._packages_by_key[key] = loaded
            return loaded

        pkgs = self._initial_packages()
        self._packages_by_key[key] = pkgs
        self._save_persisted(exercise_id, exercise_epoch, pkgs)
        return pkgs

    def _initial_packages(self, only_tag: str | None = None) -> dict[str, dict[str, Any]]:
        bom_map = self._required_bom_by_equipment()
        target_specs = [
            ("WP-5A-R5102", "R-5102", "R-5102 Main Reactor Catalyst Reload & HTHA Inspection"),
            ("WP-5A-E5101B", "E-5101B", "E-5101B · Exchanger inspection and reinstatement review"),
            ("WP-5A-H5101", "H-5101", "H-5101 Charge Heater Decoke & P91 Radiant Coil Repair"),
            ("WP-5A-C5101", "C-5101", "C-5101 Product Stripper Top-6 Monel Tray Deck Replacement"),
            ("WP-5A-K5101", "K-5101", "K-5101 Recycle H2 Compressor Dry Gas Seal Cartridge Swap"),
            ("WP-5A-R5101", "R-5101", "R-5101 Guard Reactor Catalyst Screen & Quench Internals"),
            ("WP-5A-E5101A", "E-5101A", "E-5101A/C Feed/Effluent Exchanger Hydroblast & ASME PCC-1 Closure"),
            ("WP-5A-D5102", "D-5102", "D-5102 Cold HP Separator Boot Repair & Temporary-Repair Closure"),
        ]
        pkgs: dict[str, dict[str, Any]] = {}
        for pkg_id, eq_tag, title in target_specs:
            if only_tag is not None and eq_tag != only_tag:
                continue
            eq = self.plant_store.get_equipment(eq_tag) or {}
            eq_class = str(eq.get("equipment_class", "vessel"))
            area = str(eq.get("area", "510-B"))
            # Bind REV1 strictly to the pinned as-issued baseline snapshot so live edits before first read stale REV1
            fp = self._compute_scope_fingerprint(eq_tag, 0, self._pinned_rev1_scope_items)
            rev1 = {
                "revision_id": f"{pkg_id}-REV1",
                "revision_number": 1,
                "issued_at_utc": INITIAL_REV1_PUBLISHED_UTC,
                "published_at_utc": INITIAL_REV1_PUBLISHED_UTC,
                "issued_by": "Lead Inspection Engineer",
                "scope_fingerprint": fp,
                "status": "current",
                "revision_note": "Initial frozen-list engineering job pack baseline.",
                "redlines": [
                    {
                        "redline_id": f"RL-{eq_tag}-01",
                        "sheet": str(eq.get("sheet", "U5A-PID-001")),
                        "summary": f"Marked positive isolation blind points and NDE weld zones for {eq_tag}.",
                    }
                ],
            }
            pkgs[pkg_id] = {
                "package_id": pkg_id,
                "equipment_tag": eq_tag,
                "equipment_class": eq_class,
                "area": area,
                "sheet": str(eq.get("sheet", "")),
                "title": title,
                "standards": list(_EQUIPMENT_STANDARDS.get(eq_class, ["API 510", "ASME PCC-1"])),
                "required_item_codes": list(bom_map.get(eq_tag, [])),
                "scope_edit_seq": 0,
                "scope_edits": [],
                "revisions": [rev1],
                "contractor_reviews": [],
            }
        return pkgs

    def preview_package(self, tag: str, *, exercise_id: str, epoch: int, as_of_month: str,
                        scope_items: list[dict], erp_rows: dict) -> dict | None:
        """Read one revision without seeding a ledger or fetching a second ERP issue."""
        if not erp_rows["review_records"]:
            return None
        _, cutoff = self.erp_client.cutoff(as_of_month)
        erp = self.erp_client.materials_from(erp_rows, as_of_month)
        erp["people"] = self.erp_client.people(as_of_month)
        with self._lock:
            packages = self._existing_packages(exercise_id, epoch)
            if packages is None:
                packages = self._initial_packages(only_tag=tag)
            pkg = next((p for p in packages.values() if p["equipment_tag"] == tag), None)
            if pkg:
                return self._build_package_view(pkg, as_of_month=as_of_month, cutoff_dt=cutoff,
                                                erp_snap=erp, scope_items=scope_items)
        return None

    def _build_package_view(
        self,
        pkg: dict[str, Any],
        *,
        as_of_month: str,
        cutoff_dt: datetime,
        erp_snap: dict[str, Any],
        scope_items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        eq_tag = pkg["equipment_tag"]
        auths = {a["role"]: a for a in erp_snap["people"].get("authorities", [])}

        # Filter revisions, scope_edits, and contractor_reviews strictly by published_at_utc <= cutoff_dt (INFO-001)
        visible_edits = [
            copy.deepcopy(ed)
            for ed in pkg["scope_edits"]
            if (_parse_aware_utc(ed.get("published_at_utc")) or datetime.max.replace(tzinfo=timezone.utc)) <= cutoff_dt
        ]
        visible_edit_seq = max((int(ed["edit_seq"]) for ed in visible_edits), default=0)

        visible_revs = [
            copy.deepcopy(rev)
            for rev in pkg["revisions"]
            if (_parse_aware_utc(rev.get("published_at_utc")) or datetime.max.replace(tzinfo=timezone.utc)) <= cutoff_dt
        ]
        visible_reviews = [
            copy.deepcopy(cr)
            for cr in pkg["contractor_reviews"]
            if (_parse_aware_utc(cr.get("published_at_utc")) or datetime.max.replace(tzinfo=timezone.utc)) <= cutoff_dt
        ]

        effective_scope_items = scope_items if scope_items and as_of_month == "T-0" else self._pinned_rev1_scope_items
        live_fp = self._compute_scope_fingerprint(eq_tag, visible_edit_seq, effective_scope_items, erp_snap)
        if visible_revs:
            for prev in visible_revs[:-1]:
                prev["status"] = "superseded"
                prev["stale"] = False
            current_rev = visible_revs[-1]
            # At T-0, compare against current live synchronized scope; at historical replays, compare edit_seq drift
            is_stale = (
                current_rev["scope_fingerprint"] != live_fp
                if as_of_month == "T-0"
                else int(current_rev.get("edit_seq", 0)) != visible_edit_seq
            )
            current_rev["stale"] = is_stale
            current_rev["status"] = "stale_scope_changed" if is_stale else "current"
        else:
            current_rev = None
            is_stale = False

        basis = self._planning_basis(pkg, current_rev, erp_snap, effective_scope_items)
        pkg_pos = [p for p in erp_snap["purchase_orders"] if p["equipment_tag"] == eq_tag]
        pkg_subs = [s for s in erp_snap["substitutions"] if s["equipment_tag"] == eq_tag]
        required_items = list(pkg.get("required_item_codes", []))
        covered_items = {p["item_code"] for p in pkg_pos}
        missing_bom_items = sorted(set(required_items) - covered_items)

        active_trs = [
            r
            for r in list_temporary_repairs(scope_items if as_of_month == "T-0" else None, records=erp_snap["review_records"],
                                                equipment=[{"tag": eq_tag, "area": pkg["area"]}])
            if eq_tag in {r.get("tag"), r.get("parent_equipment")}
        ]

        tech_sub_blocked = any(s["blocks_cold_eyes"] for s in pkg_subs)
        mat_slip_blocked = any(p["feasibility_status"] == "critical_slip_past_tar_start" for p in pkg_pos)
        mat_all_kitted = bool(pkg_pos) and not missing_bom_items and all(p["kitting_status"] == "Kitted" for p in pkg_pos)

        # Gate 1: Engineering basis & revision
        if current_rev is None:
            eng_status = "pending_package_issue"
            eng_reason = f"Initial engineering job pack has not yet been issued as of {as_of_month}."
        elif basis and basis["request_status"] == "outside_active_scope":
            eng_status = "outside_active_scope"
            eng_reason = "Request outside active scope. Check the decision in IMPACT Web."
        elif is_stale:
            eng_status = "blocked"
            eng_reason = "Work package revision is stale after scope change; issue a new immutable revision."
        elif basis and (basis["request_status"] != "confirmed" or basis["order"]["moc"]["screening"] == "pending"):
            eng_status = "pending_review"
            eng_reason = "Confirm the request and reconcile the inspection method and change screening."
        elif tech_sub_blocked:
            eng_status = "blocked"
            eng_reason = "Pending technical metallurgy substitution requires Lead Inspection Engineer sign-off."
        else:
            eng_status = "ready_for_signoff"
            eng_reason = "Engineering basis, standards, and redlines attached; awaiting named role sign-off."

        # Gate 2: Materials & long-lead kitting (NEVER claim ready when required BOM items lack PO evidence)
        if missing_bom_items:
            mat_status = "unverified_missing_po"
            mat_reason = (
                f"Purchasing evidence is incomplete at {as_of_month}. Materials review remains open."
            )
        elif basis and basis["unmet_quantity"]:
            mat_status = "blocked"
            mat_reason = "Required spare is not staged. Compare the promised arrival with its step need date."
        elif tech_sub_blocked:
            mat_status = "blocked"
            mat_reason = "Material kitting held pending technical metallurgy substitution disposition."
        elif mat_slip_blocked:
            mat_status = "blocked"
            mat_reason = "Promised delivery falls after the planned start. Check the required date."
        elif any(p["feasibility_status"] in {"at_risk", "pending_technical_substitution"} for p in pkg_pos):
            mat_status = "blocked"
            mat_reason = "Purchasing flagged a supply risk or a pending substitution."
        elif any(p["slips_past_tar_start"] is None for p in pkg_pos):
            mat_status = "timing_unverified"
            mat_reason = "Check the outage calendar and promise dates before reviewing material timing."
        elif mat_all_kitted:
            mat_status = "ready_for_signoff"
            mat_reason = "All required BOM items received on hand and kitted in warehouse/laydown."
        elif pkg_pos:
            mat_status = "in_progress"
            mat_reason = "Required BOM POs ordered or in transit; tracking toward laydown yard kitting milestone."
        else:
            mat_status = "pending_bom_verification"
            mat_reason = "No long-lead BOM items listed; confirm standard maintenance stores stock with Materials Lead."

        # Gate 3: Operations isolation & LOTO
        ops_status = "pending_field_verification"
        ops_reason = (
            "Graph-derived candidate isolation envelope available; requires Area Operations Authority "
            "field LOTO and blind-list verification prior to execution."
        )

        # Gate 4: Process safety & MOC
        if active_trs or tech_sub_blocked:
            saf_status = "blocked"
            saf_reason = (
                "Open temporary repair or technical metallurgy change triggers OSHA 29 CFR 1910.119(l) MOC closure "
                "prior to Process Safety Lead clearance."
            )
        else:
            saf_status = "ready_for_signoff"
            saf_reason = "No open temporary repair or metallurgy MOC blocker detected; awaiting Process Safety Lead check."

        gates = [
            {
                "gate_id": "engineering_basis",
                "gate_name": "Engineering basis & revision",
                "owner_role": "Lead Inspection Engineer",
                "owner_name": auths.get("Lead Inspection Engineer", {}).get("display_name", "Lead Inspection Engineer"),
                "status": eng_status,
                "reason": eng_reason,
            },
            {
                "gate_id": "materials_kitting",
                "gate_name": "Materials & long-lead kitting",
                "owner_role": "Materials & Logistics Lead",
                "owner_name": auths.get("Materials & Logistics Lead", {}).get("display_name", "Materials & Logistics Lead"),
                "status": mat_status,
                "reason": mat_reason,
            },
            {
                "gate_id": "operations_isolation",
                "gate_name": "Operations isolation & LOTO",
                "owner_role": "Area Operations Authority",
                "owner_name": auths.get("Area Operations Authority", {}).get("display_name", "Area Operations Authority"),
                "status": ops_status,
                "reason": ops_reason,
            },
            {
                "gate_id": "safety_moc",
                "gate_name": "Process safety & MOC",
                "owner_role": "Process Safety Lead",
                "owner_name": auths.get("Process Safety Lead", {}).get("display_name", "Process Safety Lead"),
                "status": saf_status,
                "reason": saf_reason,
            },
        ]

        eligible_contractors = [
            {
                "contractor_id": c["contractor_id"],
                "name": c["name"],
                "disciplines": list(c["disciplines"]),
                "allowed_actions": list(c["allowed_actions"]),
            }
            for c in erp_snap["people"].get("contractors", [])
            if pkg["area"] in c.get("assigned_areas", [])
        ]

        return {
            "package_id": pkg["package_id"],
            "equipment_tag": eq_tag,
            "equipment_class": pkg["equipment_class"],
            "area": pkg["area"],
            "sheet": pkg["sheet"],
            "title": pkg["title"],
            "standards": list(pkg["standards"]),
            "required_item_codes": [code for code in required_items if code in covered_items],
            "missing_bom_item_codes": [],
            "missing_bom_count": len(missing_bom_items),
            "current_revision": current_rev,
            "planning_basis": basis,
            "revision_history": visible_revs,
            "scope_edits": visible_edits,
            "materials": pkg_pos,
            "substitutions": pkg_subs,
            "active_temporary_repairs": active_trs,
            "cold_eyes_gates": gates,
            "eligible_contractors": eligible_contractors,
            "contractor_reviews": visible_reviews,
        }

    def list_packages(
        self,
        *,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
        as_of_month: str = "T-0",
        scope_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        _, cutoff_dt = self.erp_client.cutoff(as_of_month)
        erp_snap = self._snapshot(as_of_month)
        items = scope_items or []
        with self._lock:
            pkgs = self._ensure_exercise_packages(exercise_id, exercise_epoch, items) if erp_snap["review_records"] else {}
            packages = [
                self._build_package_view(
                    pkg,
                    as_of_month=as_of_month,
                    cutoff_dt=cutoff_dt,
                    erp_snap=erp_snap,
                    scope_items=items,
                )
                for pkg in pkgs.values()
            ]
        return {
            "unit_id": "5A",
            "exercise_id": exercise_id,
            "exercise_epoch": exercise_epoch,
            "as_of_month": as_of_month,
            "read_only_historical_replay": as_of_month != "T-0",
            "readiness_policy_note": (
                "Cold Eyes readiness is tracked across four independent named role gates; "
                "this view intentionally omits any single collapsed green readiness score."
            ),
            "erp_readiness": {k: v for k, v in erp_snap.items() if k != "people"},
            "contractors": copy.deepcopy(erp_snap["people"].get("contractors", [])),
            "authorities": copy.deepcopy(erp_snap["people"].get("authorities", [])),
            "packages": packages,
        }

    def record_scope_edit(
        self,
        *,
        package_id: str,
        payload: ScopeEditPayload,
        actor_name: str,
        actor_user_id: str,
        actor_role: str,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
        as_of_month: str = "T-0",
        scope_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if as_of_month != "T-0":
            raise RevisionConflictError("Historical cutoff replays are read-only; switch to T-0 to record scope edits.")
        if payload.expected_epoch is not None and payload.expected_epoch != exercise_epoch:
            raise RevisionConflictError(
                f"Stale exercise epoch {payload.expected_epoch}; active epoch is {exercise_epoch}"
            )
        cutoff_ts, cutoff_dt = self.erp_client.cutoff(as_of_month)
        # Validate and fetch ERP snapshot BEFORE mutating or committing storage so failed reads never leave partial commits
        erp_snap = self._snapshot(as_of_month, write=True)
        items = scope_items or []
        with self._lock:
            pkgs = self._ensure_exercise_packages(exercise_id, exercise_epoch, items)
            if package_id not in pkgs:
                raise KeyError(f"Unknown work package: {package_id}")
            self._require_active_order(pkgs[package_id], erp_snap, items)
            candidate_pkgs = copy.deepcopy(pkgs)
            pkg = candidate_pkgs[package_id]
            pkg["scope_edit_seq"] += 1
            pkg["scope_edits"].append(
                {
                    "edit_seq": pkg["scope_edit_seq"],
                    "edited_by": actor_name,
                    "actor_user_id": actor_user_id,
                    "actor_role": actor_role,
                    "change_summary": payload.change_summary,
                    "published_at_utc": cutoff_ts,
                    "recorded_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
            self._save_persisted(exercise_id, exercise_epoch, candidate_pkgs)
            self._packages_by_key[(exercise_id, exercise_epoch)] = candidate_pkgs
            snap = copy.deepcopy(pkg)
        return self._build_package_view(
            snap,
            as_of_month=as_of_month,
            cutoff_dt=cutoff_dt,
            erp_snap=erp_snap,
            scope_items=items,
        )

    def create_revision(
        self,
        *,
        package_id: str,
        payload: CreateRevisionPayload,
        actor_name: str,
        actor_user_id: str,
        actor_role: str,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
        as_of_month: str = "T-0",
        scope_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if as_of_month != "T-0":
            raise RevisionConflictError("Historical cutoff replays are read-only; switch to T-0 to issue revisions.")
        if payload.expected_epoch is not None and payload.expected_epoch != exercise_epoch:
            raise RevisionConflictError(
                f"Stale exercise epoch {payload.expected_epoch}; active epoch is {exercise_epoch}"
            )
        cutoff_ts, cutoff_dt = self.erp_client.cutoff(as_of_month)
        erp_snap = self._snapshot(as_of_month, write=True)
        items = scope_items or []
        with self._lock:
            pkgs = self._ensure_exercise_packages(exercise_id, exercise_epoch, items)
            if package_id not in pkgs:
                raise KeyError(f"Unknown work package: {package_id}")
            self._require_active_order(pkgs[package_id], erp_snap, items)
            candidate_pkgs = copy.deepcopy(pkgs)
            pkg = candidate_pkgs[package_id]
            for prev in pkg["revisions"]:
                prev["status"] = "superseded"
            next_num = len(pkg["revisions"]) + 1
            effective_items = items if items else self._pinned_rev1_scope_items
            fp = self._compute_scope_fingerprint(pkg["equipment_tag"], pkg["scope_edit_seq"], effective_items, erp_snap)
            prior_redlines = copy.deepcopy(pkg["revisions"][-1]["redlines"])
            if payload.redline_summary:
                prior_redlines.append(
                    {
                        "redline_id": f"RL-{pkg['equipment_tag']}-{next_num:02d}",
                        "sheet": pkg["sheet"] or "U5A-PID-001",
                        "summary": payload.redline_summary,
                    }
                )
            pkg["revisions"].append(
                {
                    "revision_id": f"{package_id}-REV{next_num}",
                    "revision_number": next_num,
                    "edit_seq": pkg["scope_edit_seq"],
                    "issued_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "published_at_utc": cutoff_ts,
                    "issued_by": actor_name,
                    "actor_user_id": actor_user_id,
                    "actor_role": actor_role,
                    "scope_fingerprint": fp,
                    "status": "current",
                    "revision_note": payload.revision_note,
                    "redlines": prior_redlines,
                }
            )
            self._save_persisted(exercise_id, exercise_epoch, candidate_pkgs)
            self._packages_by_key[(exercise_id, exercise_epoch)] = candidate_pkgs
            snap = copy.deepcopy(pkg)
        return self._build_package_view(
            snap,
            as_of_month=as_of_month,
            cutoff_dt=cutoff_dt,
            erp_snap=erp_snap,
            scope_items=items,
        )

    def add_contractor_review(
        self,
        *,
        package_id: str,
        payload: ContractorReviewPayload,
        actor_name: str,
        actor_user_id: str,
        actor_role: str,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
        as_of_month: str = "T-0",
        scope_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if as_of_month != "T-0":
            raise RevisionConflictError("Historical cutoff replays are read-only; switch to T-0 to log reviews.")
        if payload.expected_epoch is not None and payload.expected_epoch != exercise_epoch:
            raise RevisionConflictError(
                f"Stale exercise epoch {payload.expected_epoch}; active epoch is {exercise_epoch}"
            )
        erp_snap = self._snapshot(as_of_month, write=True)
        contractors = {c["contractor_id"]: c for c in erp_snap["people"].get("contractors", [])}
        contractor = contractors.get(payload.contractor_id)
        if contractor is None:
            raise KeyError(f"Unknown EPG contractor_id: {payload.contractor_id}")
        cutoff_ts, cutoff_dt = self.erp_client.cutoff(as_of_month)
        items = scope_items or []
        with self._lock:
            pkgs = self._ensure_exercise_packages(exercise_id, exercise_epoch, items)
            if package_id not in pkgs:
                raise KeyError(f"Unknown work package: {package_id}")
            candidate_pkgs = copy.deepcopy(pkgs)
            pkg = candidate_pkgs[package_id]
            if pkg["area"] not in contractor.get("assigned_areas", []):
                raise PermissionError(
                    f"Contractor {payload.contractor_id} is assigned to {contractor.get('assigned_areas')}, "
                    f"not package area {pkg['area']}"
                )
            if payload.action not in contractor.get("allowed_actions", []):
                raise PermissionError(
                    f"Action {payload.action!r} is not permitted for contractor role {contractor.get('review_lane_role')}"
                )
            if payload.action == "acknowledge_revision":
                self._require_active_order(pkg, erp_snap, items)
            current_rev = pkg["revisions"][-1]
            if payload.expected_revision_id != current_rev["revision_id"]:
                raise RevisionConflictError(
                    f"Revision mismatch: reviewed {payload.expected_revision_id}, but active revision is "
                    f"{current_rev['revision_id']}. Refresh and review the latest revision."
                )
            effective_items = items if items else self._pinned_rev1_scope_items
            live_fp = self._compute_scope_fingerprint(pkg["equipment_tag"], pkg["scope_edit_seq"], effective_items, erp_snap)
            if payload.action == "acknowledge_revision" and current_rev["scope_fingerprint"] != live_fp:
                raise RevisionConflictError(
                    f"Cannot acknowledge stale revision {current_rev['revision_id']}; issue a refreshed revision first."
                )
            pkg["contractor_reviews"].append(
                {
                    "review_id": f"CR-{package_id}-{len(pkg['contractor_reviews']) + 1:03d}",
                    "contractor_id": payload.contractor_id,
                    "contractor_name": contractor["name"],
                    "review_lane_role": contractor["review_lane_role"],
                    "entry_source": "site_transcribed_for_contractor",
                    "submitted_by": actor_name,
                    "actor_user_id": actor_user_id,
                    "actor_role": actor_role,
                    "revision_id": current_rev["revision_id"],
                    "action": payload.action,
                    "note": payload.note,
                    "published_at_utc": cutoff_ts,
                    "recorded_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
            self._save_persisted(exercise_id, exercise_epoch, candidate_pkgs)
            self._packages_by_key[(exercise_id, exercise_epoch)] = candidate_pkgs
            snap = copy.deepcopy(pkg)
        return self._build_package_view(
            snap,
            as_of_month=as_of_month,
            cutoff_dt=cutoff_dt,
            erp_snap=erp_snap,
            scope_items=items,
        )
