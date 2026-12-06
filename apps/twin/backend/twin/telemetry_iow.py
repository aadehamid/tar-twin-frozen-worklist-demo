"""Slice A1: Live/projected OT & API RP 584 IOW drift monitor with strict cutoff invariance and HOIS-RP-103 NII flags."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from twin.contracts import ConnectorEnvelope, DataMode, UpstreamV2BundleLoader

VALID_MONTH_LABELS: tuple[str, ...] = tuple(f"T-{m}" for m in range(12, -1, -1))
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


def _parse_aware_utc(raw: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp with an explicit timezone offset into UTC; return None if missing or naive."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith(("Z", "z")):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def _validate_scoped_stream_records(records: Any) -> list[dict[str, Any]] | None:
    """Validate that scoped PPC observable records match the `Unit5AObservableReader` OT contract."""
    if not isinstance(records, list) or not records:
        return None
    validated: list[dict[str, Any]] = []
    for item in records:
        if not isinstance(item, dict):
            return None
        if not _REQUIRED_STREAM_KEYS.issubset(item.keys()):
            return None
        if not isinstance(item.get("points"), list) or not isinstance(item.get("limits"), dict):
            return None
        validated.append(item)
    return validated


class OtHistorianClient:
    """Dual-mode OT / IOW client reading live scoped PPC observable API or verified `unit5a-v2/ot/` projection."""

    def __init__(
        self,
        *,
        data_dir: Path,
        live_ppc_url: str | None = None,
        ppc_session_token: str | None = None,
        ppc_role: str = "Planner",
        observable_reader: Any | None = None,
        http_timeout: float = 2.0,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.live_ppc_url = live_ppc_url.rstrip("/") if live_ppc_url else None
        self.ppc_session_token = (ppc_session_token or "").strip() or None
        self.ppc_role = (ppc_role or "Planner").strip()
        self._observable_reader = observable_reader
        self._http_timeout = http_timeout
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")

    def _try_fetch_live_ot(self, cutoff_ts: str) -> tuple[list[dict[str, Any]] | None, str | None, str | None]:
        """Attempt an authenticated scoped PPC observable read (`schema=historian, unit_id=5A, dataset=ot`).

        Returns `(records, source_system, error_note)`. Never claims `ppc_live` without an authenticated,
        schema/unit-validated response matching PPC `Unit5AObservableReader.query(...)`.
        """
        if self._observable_reader is not None:
            if not self.ppc_session_token:
                return (
                    None,
                    None,
                    "Missing PPC_SESSION_TOKEN for authenticated observable reader; fell back to verified unit5a-v2 snapshot.",
                )
            try:
                raw = self._observable_reader.query(
                    session_token=self.ppc_session_token,
                    requested_role=self.ppc_role,
                    schema="historian",
                    unit_id="5A",
                    dataset="ot",
                    as_of_utc=cutoff_ts,
                )
                validated = _validate_scoped_stream_records(raw)
                if validated is None:
                    return (
                        None,
                        None,
                        "Authenticated PPC observable reader returned invalid OT records; fell back to unit5a-v2 snapshot.",
                    )
                return validated, "ppc_observable_reader_historian", None
            except Exception as exc:
                return (
                    None,
                    None,
                    f"Authenticated PPC observable reader rejected/failed ({type(exc).__name__}); serving verified unit5a-v2 projection.",
                )

        if not self.live_ppc_url:
            return None, None, None

        if not self.ppc_session_token:
            return (
                None,
                None,
                "Missing PPC_SESSION_TOKEN for live PPC observable API; serving verified unit5a-v2 projection.",
            )

        try:
            resp = httpx.get(
                f"{self.live_ppc_url}/api/v1/observable/query",
                headers={"Authorization": f"Bearer {self.ppc_session_token}"},
                params={
                    "schema": "historian",
                    "unit_id": "5A",
                    "dataset": "ot",
                    "requested_role": self.ppc_role,
                    "as_of_utc": cutoff_ts,
                },
                timeout=self._http_timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                validated = _validate_scoped_stream_records(data)
            elif isinstance(data, dict):
                if (
                    data.get("schema") != "historian"
                    or data.get("unit_id") != "5A"
                    or data.get("dataset") != "ot"
                ):
                    return (
                        None,
                        None,
                        "Live PPC observable envelope failed schema/unit/dataset validation; fell back to unit5a-v2 snapshot.",
                    )
                validated = _validate_scoped_stream_records(data.get("records"))
            else:
                validated = None

            if validated is None:
                return (
                    None,
                    None,
                    "Live PPC observable endpoint returned malformed OT records; fell back to verified unit5a-v2 snapshot.",
                )
            return validated, "ppc_timescaledb_historian", None
        except Exception as exc:
            return (
                None,
                None,
                f"Live PPC observable endpoint unavailable or unauthorized ({type(exc).__name__}); serving verified unit5a-v2 projection.",
            )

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
        cutoff_dt = _parse_aware_utc(cutoff_ts)
        if cutoff_dt is None:
            raise ValueError(f"Corrupt timeline cutoff timestamp: {cutoff_ts!r}")

        projection_by_stream_id = {s["stream_id"]: s for s in projection_doc["asset_streams"]}
        live_configured = bool(self.live_ppc_url or self._observable_reader is not None)
        live_records, live_source_system, live_err = self._try_fetch_live_ot(cutoff_ts)
        if live_records is not None:
            raw_streams = live_records
            actual_mode: DataMode = "ppc_live"
            source_system = live_source_system or "ppc_timescaledb_historian"
            live_status = "connected"
        else:
            raw_streams = projection_doc["asset_streams"]
            actual_mode = "ppc_projection_v2"
            source_system = "ppc_unit5a_v2_ot_projection"
            live_status = "fallback_to_projection" if live_configured else "projection_configured"

        streams_out: list[dict[str, Any]] = []
        nii_candidates: list[dict[str, Any]] = []

        for stream in raw_streams:
            if equipment_tag and stream["equipment_tag"] != equipment_tag:
                continue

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
                    parsed_visible.append((obs_dt, copy.deepcopy(pt)))

            parsed_visible.sort(key=lambda item: item[0])
            visible_points = [pt for _, pt in parsed_visible]
            publication_evidence_complete = invalid_ts_count == 0

            # Derive intrusive requirement fail-closed (True if absent on live record & unknown in projection)
            proj_meta = projection_by_stream_id.get(stream["stream_id"], {})
            if "intrusive_required_regardless_of_iow" in stream:
                intrusive_req = bool(stream["intrusive_required_regardless_of_iow"])
            elif "intrusive_required_regardless_of_iow" in proj_meta:
                intrusive_req = bool(proj_meta["intrusive_required_regardless_of_iow"])
            else:
                intrusive_req = True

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
                "limits": copy.deepcopy(stream["limits"]),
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
