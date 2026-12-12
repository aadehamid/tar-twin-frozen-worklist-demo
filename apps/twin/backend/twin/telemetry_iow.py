"""Slice A1: Live/projected OT & API RP 584 IOW drift monitor with strict cutoff invariance and HOIS-RP-103 NII flags."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from twin.observable import EvidenceUnavailable, ObservableClient, VALID_MONTH_LABELS, _parse_aware_utc

_REQUIRED_STREAM_KEYS: frozenset[str] = frozenset(
    {
        "stream_id",
        "equipment_tag",
        "instrument_tag",
        "instrument_range",
        "opc_ua_tag",
        "metric_name",
        "unit",
        "iow_tier",
        "damage_mechanism",
        "limits",
        "physics_source",
        "points",
    }
)


def _is_stream(record: dict) -> bool:
    return (_REQUIRED_STREAM_KEYS.issubset(record) and isinstance(record["points"], list)
            and isinstance(record["limits"], dict))


class OtHistorianClient(ObservableClient):
    def get_iow_drift(
        self,
        *,
        as_of_month: str = "T-0",
        equipment_tag: str | None = None,
    ) -> dict[str, Any]:
        """Return cutoff-invariant T-12..as_of_month OT streams, API RP 584 IOW bands, and HOIS-RP-103 NII flags."""
        projection_doc = self._v2_loader.ot
        timeline = projection_doc["timeline_months"]
        cutoff_ts, cutoff_dt = self.cutoff(as_of_month)
        def selected(stream: dict) -> bool:
            if not _is_stream(stream):
                raise EvidenceUnavailable("Invalid PPC telemetry")
            return not equipment_tag or stream["equipment_tag"] == equipment_tag

        raw_streams = self.rows("ot", as_of_month, include=selected)
        streams_out: list[dict[str, Any]] = []
        nii_candidates: list[dict[str, Any]] = []

        for stream in raw_streams:
            # Parse BOTH observation and publication timestamps as timezone-aware UTC instants (INFO-001).
            # Reject any point with missing, naive, or unparseable timestamps and flag incomplete evidence.
            parsed_visible: list[tuple[datetime, dict[str, Any]]] = []
            invalid_ts_count = 0
            for pt in stream.get("points", []):
                if not isinstance(pt, dict):
                    invalid_ts_count += 1
                    continue
                obs_dt = _parse_aware_utc(pt.get("timestamp_utc"))
                pub_dt = _parse_aware_utc(pt.get("published_at_utc"))
                if obs_dt is None or pub_dt is None:
                    invalid_ts_count += 1
                    continue
                if obs_dt <= cutoff_dt and pub_dt <= cutoff_dt:
                    parsed_visible.append((obs_dt, pt))

            parsed_visible.sort(key=lambda item: item[0])
            visible_points = [pt for _, pt in parsed_visible]
            publication_evidence_complete = invalid_ts_count == 0

            # Derive intrusive requirement fail-closed (True if absent on live record & unknown in projection)
            intrusive_req = stream.get("intrusive_required_regardless_of_iow") is not False
            if self.live and "intrusive_required_regardless_of_iow" not in stream:
                intrusive_req = stream.get("nii_eligible_as_of") is not True

            if not publication_evidence_complete:
                cum_hours = sum(int(pt.get("monthly_excursion_hours", 0)) for pt in visible_points)
                latest_val = visible_points[-1]["value"] if visible_points else None
                latest_status = "incomplete_publication_evidence"
                nii_eligible = False
            elif not visible_points:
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
                "limits": stream["limits"],
                "physics_source": stream["physics_source"],
                "latest_value_as_of": latest_val,
                "latest_iow_status_as_of": latest_status,
                "cumulative_excursion_hours_as_of": cum_hours,
                "nii_eligible_as_of": nii_eligible,
                "publication_evidence_complete": publication_evidence_complete,
                "rejected_invalid_timestamp_points": invalid_ts_count,
                "points": visible_points,
            }
            assess_dt = _parse_aware_utc(stream.get("assessment_published_at_utc"))
            if (
                publication_evidence_complete
                and visible_points
                and (
                    (assess_dt is not None and assess_dt <= cutoff_dt)
                    or ("nii_rationale" in stream and "assessment_published_at_utc" not in stream)
                )
            ):
                if "nii_rationale" in stream:
                    rec["nii_rationale"] = stream["nii_rationale"]
                if "recommended_scope_action" in stream:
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
            **self.provenance("ot", as_of_month),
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
