"""One role, one issued PPC history and one selected month for each operating answer."""

from __future__ import annotations

from typing import Any

from twin.observable import INTERNAL, ObservableClient, VALID_MONTH_LABELS
from twin.unit5a_access import instant
from twin.unit5a_history import ASSUMPTION, GUARD, MAIN, MONITORED_EQUIPMENT, MONTHS, SULFUR
from twin.world_bundle import DERIVED, ECONOMICS

_STREAM_FIELDS = (
    "stream_id", "equipment_tag", "instrument_tag", "instrument_range", "opc_ua_tag",
    "metric_name", "unit", "iow_tier", "damage_mechanism", "limits", "physics_source",
)
_POINT_FIELDS = ("month_label", "timestamp_utc", "published_at_utc", "value", "monthly_excursion_hours",
                 "iow_status", "not_established_reason")
_ESTIMATE_FIELDS = ("elapsed_run_hours", "aging_rate_degc_per_1000h", "remaining_run_hours", "not_established_reason")


def _visible_stream(stream: dict, month: str, cutoff) -> dict:
    """A cumulative figure is meaningful only for an unbroken, visible series."""
    by_month = {p["month_label"]: p for p in stream["points"]
                if instant(p["timestamp_utc"]) <= cutoff and instant(p["published_at_utc"]) <= cutoff}
    total = 0
    visible = []
    for label in VALID_MONTH_LABELS:
        point = by_month.get(label)
        if not point or point.get("monthly_excursion_hours") is None or point.get("value") is None:
            total = None
        elif total is not None:
            total += point["monthly_excursion_hours"]
        if point:
            visible.append({**{k: point.get(k) for k in _POINT_FIELDS}, "cumulative_excursion_hours": total})
        if label == month:
            break

    current = by_month.get(month, {})
    value = current.get("value")
    complete = total is not None and all(point["iow_status"] for point in visible)
    eligible = (complete and total == 0 and stream.get("intrusive_required_regardless_of_iow") is False
                and all(p["iow_status"] == "normal" and p["value"] <= stream["limits"]["standard"]
                        for p in visible))
    result = {
        **{key: stream[key] for key in _STREAM_FIELDS},
        "value_basis": stream.get("value_basis", ASSUMPTION),
        "limits_basis": ASSUMPTION,
        "latest_value_as_of": value,
        "not_established_reason": current.get("not_established_reason") if value is None else None,
        "latest_iow_status_as_of": (current.get("iow_status") if value is not None else None) or "not_established",
        "cumulative_excursion_hours_as_of": total,
        "nii_eligible_as_of": eligible,
        "publication_evidence_complete": complete,
        "rejected_invalid_timestamp_points": 0,
        "points": visible,
    }
    issued = stream.get("assessment_published_at_utc")
    if complete and issued and instant(issued) <= cutoff:
        for key in ("nii_rationale", "recommended_scope_action"):
            if key in stream:
                result[key] = stream[key]
    return result


class OtHistorianClient(ObservableClient):
    def _date(self, month: str) -> dict:
        return {
            "unit_id": "5A", "site_code": "SITE-REF-A", "as_of_month": month,
            "as_of_timestamp_utc": self.cutoff(month)[0],
            "bundle_version": self.world.bundle_version if self.world else None,
            "world_version": self.world.world_version if self.world else None,
            "mode": self.world_mode,
        }

    def get_iow_drift(self, *, as_of_month: str = "T-0", equipment_tag: str | None = None) -> dict[str, Any]:
        """Return only observations and assessments delivered to this role by the cutoff."""
        _, cutoff = self.cutoff(as_of_month)
        raw = self.rows("ot", as_of_month, include=lambda s: not equipment_tag or s["equipment_tag"] == equipment_tag)
        streams = [_visible_stream(row, as_of_month, cutoff) for row in raw]
        candidates = [
            {**{key: row[key] for key in ("equipment_tag", "instrument_tag", "metric_name", "value_basis",
                                         "cumulative_excursion_hours_as_of")},
             "standard_ref": "HOIS-RP-103 / API 580",
             "advisory_note": "Candidate for Lead Inspection Engineer review of an external inspection."}
            for row in streams if row["nii_eligible_as_of"]
        ]
        expected = {equipment_tag} if equipment_tag else MONITORED_EQUIPMENT
        covered = expected <= {row["equipment_tag"] for row in streams}
        complete = covered and all(row["publication_evidence_complete"] for row in streams)
        current = any(row["latest_value_as_of"] is not None for row in streams)
        statuses_available = covered and all(s["latest_iow_status_as_of"] != "not_established" for s in streams)
        return {
            **self._date(as_of_month),
            "status": "established" if complete else "partial" if current else "not_established",
            "timeline_months": list(VALID_MONTH_LABELS),
            "advisory_role": "operating_context_only",
            "safety_boundary_note": "Operating context only. Inspection decisions require engineering review.",
            **self.provenance("ot", as_of_month),
            "summary": {
                "stream_count": len(streams),
                "critical_exceedance_count": sum(s["latest_iow_status_as_of"] == "critical_exceedance"
                                                 for s in streams) if statuses_available else None,
                "standard_exceedance_count": sum(s["latest_iow_status_as_of"] == "standard_exceedance"
                                                 for s in streams) if statuses_available else None,
                "nii_candidate_count": len(candidates) if complete else None,
                "total_excursion_hours_as_of": sum(s["cumulative_excursion_hours_as_of"] for s in streams)
                if complete else None,
            },
            "streams": streams,
            "nii_candidates": candidates,
        }

    def _estimate(self, month: str) -> tuple[dict, dict]:
        """The estimate needs its own header and point receipts in addition to the temperature."""
        model = self.projection("ot").get("catalyst")
        if not model or self.ppc_role not in INTERNAL or self.ppc_role not in model["allowed_roles"]:
            return {}, {}
        _, cutoff = self.cutoff(month)
        issued = self.delivery_receipts("ot", cutoff)
        if model["published_at_utc"] not in issued or MONTHS[month] > cutoff:
            return {}, {}
        point = next((p for p in model["points"] if p["month_label"] == month and p["published_at_utc"] in issued), {})
        return model, point

    def economics(self, month: str = "T-0") -> dict:
        """The daily and planned amounts share the issue and permissions of the schedule economics."""
        if not self.world or not self.sections("schedule", month)["economics"]:
            return {"ppc_lp_lpo_cents_per_day": None, "ppc_lp_lpo_usd_per_day": None, "ppc_lp_lpo_provenance": None,
                    "planned_duration_days": None, "planned_outage_lpo_usd": None, "lp_basis_note": None}
        costs = self.world.slices[ECONOMICS]
        return {
            "ppc_lp_lpo_cents_per_day": self.world.outage.cents_per_day,
            "ppc_lp_lpo_usd_per_day": self.world.outage.cents_per_day / 100,
            "ppc_lp_lpo_provenance": DERIVED,
            "planned_duration_days": costs["planned_duration_days"],
            "planned_outage_lpo_usd": costs["planned_lost_margin_cents"] / 100,
            "lp_basis_note": costs.get("source"),
        }

    def process_basis(self, month: str = "T-0") -> dict:
        report = self.get_iow_drift(as_of_month=month)
        rows = {s["stream_id"]: s for s in report["streams"]}
        main, guard, sulfur = (rows.get(key, {}) for key in (MAIN, GUARD, SULFUR))
        temperature = main.get("latest_value_as_of")
        model, estimate = self._estimate(month) if temperature is not None else ({}, {})
        readings = [temperature, guard.get("latest_value_as_of"), sulfur.get("latest_value_as_of"),
                    estimate.get("remaining_run_hours")]
        known = sum(v is not None for v in readings)
        return {
            **self._date(month),
            "status": "established" if known == len(readings) else "partial" if known else "not_established",
            "catalyst_aging": {
                "current_wabt_c": temperature, "value_basis": main.get("value_basis"),
                "main_gap_reason": main.get("not_established_reason"),
                "guard_gap_reason": guard.get("not_established_reason"),
                "guard_wabt_c": guard.get("latest_value_as_of"), "guard_value_basis": guard.get("value_basis"),
                "eor_wabt_c": model.get("end_of_run_limit_degc"), "model": model.get("model"),
                "provenance_class": model.get("provenance_class"),
                "controlling_equipment_tag": model.get("controlling_equipment_tag"),
                "published_at_utc": estimate.get("published_at_utc"),
                **{key: estimate.get(key) for key in _ESTIMATE_FIELDS},
            },
            "products": {"ulsd": {"sulfur_ppmw": sulfur.get("latest_value_as_of"),
                                   "not_established_reason": sulfur.get("not_established_reason"),
                                   "value_basis": sulfur.get("value_basis")}},
            "lpo_economics": self.economics(month),
        }
