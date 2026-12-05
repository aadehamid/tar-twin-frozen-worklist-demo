"""Slice A1: Live/projected OT & API RP 584 IOW drift monitor with strict cutoff invariance and HOIS-RP-103 NII flags."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import httpx

from twin.contracts import ConnectorEnvelope, DataMode, UpstreamV2BundleLoader

VALID_MONTH_LABELS: tuple[str, ...] = tuple(f"T-{m}" for m in range(12, -1, -1))


class OtHistorianClient:
    """Dual-mode OT / IOW client reading live scoped PPC API when reachable or verified `unit5a-v2/ot/` projection."""

    def __init__(
        self,
        *,
        data_dir: Path,
        live_ppc_url: str | None = None,
        http_timeout: float = 2.0,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.live_ppc_url = live_ppc_url.rstrip("/") if live_ppc_url else None
        self._http_timeout = http_timeout
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")

    def _try_fetch_live_ot(self, cutoff_ts: str) -> tuple[dict[str, Any] | None, str | None]:
        """Attempt a live scoped PPC observable API fetch; return (payload, error_note)."""
        if not self.live_ppc_url:
            return None, None
        try:
            resp = httpx.get(
                f"{self.live_ppc_url}/api/v1/observable/unit5a/ot",
                params={"as_of_utc": cutoff_ts},
                timeout=self._http_timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict) or not isinstance(data.get("asset_streams"), list):
                return None, "Live PPC endpoint returned malformed OT payload; fell back to verified unit5a-v2 snapshot."
            return data, None
        except Exception as exc:
            return None, f"Live PPC endpoint unavailable ({type(exc).__name__}); serving verified unit5a-v2 projection."

    def get_iow_drift(
        self,
        *,
        as_of_month: str = "T-0",
        equipment_tag: str | None = None,
    ) -> dict[str, Any]:
        """Return cutoff-invariant T-12..as_of_month OT streams, API RP 584 IOW bands, and HOIS-RP-103 NII flags."""
        if as_of_month not in VALID_MONTH_LABELS:
            raise ValueError(f"Invalid as_of_month {as_of_month!r}; expected one of {VALID_MONTH_LABELS}")

        projection_doc = self._v2_loader.ot
        timeline = projection_doc["timeline_months"]
        cutoff_idx = VALID_MONTH_LABELS.index(as_of_month)
        cutoff_ts = timeline[cutoff_idx]["timestamp_utc"]

        live_doc, live_err = self._try_fetch_live_ot(cutoff_ts)
        if live_doc is not None:
            ot_doc = live_doc
            actual_mode: DataMode = "ppc_live"
            source_system = "ppc_timescaledb_historian"
            live_status = "connected"
        else:
            ot_doc = projection_doc
            actual_mode = "ppc_projection_v2"
            source_system = "ppc_unit5a_v2_ot_projection"
            live_status = "fallback_to_projection" if self.live_ppc_url else "projection_configured"

        streams_out: list[dict[str, Any]] = []
        nii_candidates: list[dict[str, Any]] = []

        for stream in ot_doc["asset_streams"]:
            if equipment_tag and stream["equipment_tag"] != equipment_tag:
                continue
            # Filter strictly by BOTH observation timestamp and publication timestamp (INFO-001 delayed publication)
            visible_points = [
                copy.deepcopy(pt)
                for pt in stream["points"]
                if str(pt.get("timestamp_utc", "")) <= cutoff_ts
                and str(pt.get("published_at_utc", "")) <= cutoff_ts
            ]
            intrusive_req = bool(stream.get("intrusive_required_regardless_of_iow", True))

            if not visible_points:
                cum_hours = 0
                latest_val = None
                latest_status = "no_data_as_of_cutoff"
                nii_eligible = False
            else:
                cum_hours = sum(int(pt["monthly_excursion_hours"]) for pt in visible_points)
                latest_pt = visible_points[-1]
                latest_val = latest_pt["value"]
                latest_status = latest_pt["iow_status"]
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
                "latest_value_as_of": latest_val,
                "latest_iow_status_as_of": latest_status,
                "cumulative_excursion_hours_as_of": cum_hours,
                "nii_eligible_as_of": nii_eligible,
                "points": visible_points,
            }
            assess_ts = stream.get("assessment_published_at_utc")
            if visible_points and isinstance(assess_ts, str) and assess_ts <= cutoff_ts:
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
            source_system=source_system,
            source_record_id=f"unit5a-iow-telemetry:{as_of_month}",
            source_updated_at=cutoff_ts,
            data_mode=actual_mode,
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
            "safety_boundary_note": projection_doc["safety_boundary_note"],
            "live_source_status": live_status,
            "live_source_error": live_err,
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
