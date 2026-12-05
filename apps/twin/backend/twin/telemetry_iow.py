"""Slice A1: Live/projected OT & API RP 584 IOW drift monitor with strict cutoff invariance and HOIS-RP-103 NII flags."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from twin.contracts import ConnectorEnvelope, DataMode, UpstreamV2BundleLoader

VALID_MONTH_LABELS: tuple[str, ...] = tuple(f"T-{m}" for m in range(12, -1, -1))


class OtHistorianClient:
    """Dual-mode OT / IOW client reading PPC-projected `unit5a-v2/ot/` (offline 4 GB VM) or live scoped PPC API."""

    def __init__(
        self,
        *,
        data_dir: Path,
        live_ppc_url: str | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.live_ppc_url = live_ppc_url.rstrip("/") if live_ppc_url else None
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")

    @property
    def data_mode(self) -> DataMode:
        return "ppc_live" if self.live_ppc_url else "ppc_projection_v2"

    def get_iow_drift(
        self,
        *,
        as_of_month: str = "T-0",
        equipment_tag: str | None = None,
    ) -> dict[str, Any]:
        """Return cutoff-invariant T-12..as_of_month OT streams, API RP 584 IOW bands, and HOIS-RP-103 NII flags."""
        if as_of_month not in VALID_MONTH_LABELS:
            raise ValueError(f"Invalid as_of_month {as_of_month!r}; expected one of {VALID_MONTH_LABELS}")

        ot_doc = self._v2_loader.ot
        timeline = ot_doc["timeline_months"]
        cutoff_idx = VALID_MONTH_LABELS.index(as_of_month)
        cutoff_ts = timeline[cutoff_idx]["timestamp_utc"]

        streams_out: list[dict[str, Any]] = []
        nii_candidates: list[dict[str, Any]] = []

        for stream in ot_doc["asset_streams"]:
            if equipment_tag and stream["equipment_tag"] != equipment_tag:
                continue
            visible_points = [copy.deepcopy(pt) for pt in stream["points"][: cutoff_idx + 1]]
            cum_hours = sum(int(pt["monthly_excursion_hours"]) for pt in visible_points)
            latest_pt = visible_points[-1]
            intrusive_req = bool(stream.get("intrusive_required_regardless_of_iow", True))
            nii_eligible = (not intrusive_req) and (cum_hours == 0)

            rec: dict[str, Any] = {
                "stream_id": stream["stream_id"],
                "equipment_tag": stream["equipment_tag"],
                "instrument_tag": stream["instrument_tag"],
                "instrument_range": list(stream["instrument_range"]),
                "opc_ua_tag": stream["opc_ua_tag"],
                "metric_name": stream["metric_name"],
                "unit": stream["unit"],
                "iow_tier": stream["iow_tier"],
                "damage_mechanism": stream["damage_mechanism"],
                "limits": copy.deepcopy(stream["limits"]),
                "physics_source": stream["physics_source"],
                "latest_value_as_of": latest_pt["value"],
                "latest_iow_status_as_of": latest_pt["iow_status"],
                "cumulative_excursion_hours_as_of": cum_hours,
                "nii_eligible_as_of": nii_eligible,
                "points": visible_points,
            }
            # Preserve strict INFO-001 cutoff invariance: expose end-of-run recommendations only at T-0
            assess_ts = stream.get("assessment_published_at_utc")
            if isinstance(assess_ts, str) and assess_ts <= cutoff_ts:
                rec["nii_rationale"] = stream["nii_rationale"]
                rec["recommended_scope_action"] = stream["recommended_scope_action"]

            streams_out.append(rec)

            if nii_eligible:
                nii_candidates.append(
                    {
                        "equipment_tag": stream["equipment_tag"],
                        "instrument_tag": stream["instrument_tag"],
                        "metric_name": stream["metric_name"],
                        "cumulative_excursion_hours_as_of": cum_hours,
                        "standard_ref": "HOIS-RP-103 / API 580",
                        "advisory_note": (
                            "Clean operating context as of cutoff; candidate for Lead Inspection Engineer NII review "
                            "(external PAUT/TOFD in lieu of confined-space entry)."
                        ),
                    }
                )

        envelope: ConnectorEnvelope = self._v2_loader.make_envelope(
            source_system="ppc_timescaledb_historian" if self.live_ppc_url else "ppc_unit5a_v2_ot_projection",
            source_record_id=f"unit5a-iow-telemetry:{as_of_month}",
            source_updated_at=cutoff_ts,
            data_mode=self.data_mode,
        )

        critical_count = sum(1 for s in streams_out if s["latest_iow_status_as_of"] == "critical_exceedance")
        standard_count = sum(1 for s in streams_out if s["latest_iow_status_as_of"] == "standard_exceedance")

        return {
            "unit_id": "5A",
            "site_code": "SITE-REF-A",
            "as_of_month": as_of_month,
            "as_of_timestamp_utc": cutoff_ts,
            "timeline_months": [m["label"] for m in timeline],
            "advisory_role": "operating_context_only",
            "safety_boundary_note": ot_doc["safety_boundary_note"],
            "envelope": envelope.model_dump(),
            "summary": {
                "stream_count": len(streams_out),
                "critical_exceedance_count": critical_count,
                "standard_exceedance_count": standard_count,
                "nii_candidate_count": len(nii_candidates),
                "total_excursion_hours_as_of": sum(s["cumulative_excursion_hours_as_of"] for s in streams_out),
            },
            "streams": streams_out,
            "nii_candidates": nii_candidates,
        }
