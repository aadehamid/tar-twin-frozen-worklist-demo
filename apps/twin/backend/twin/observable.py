"""Read one role and one dated source per request. An unavailable source never widens access."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from twin.unit5a_access import ERP_SECTIONS, SCHEDULE_SECTIONS, delivered, instant
from twin.contracts import ConnectorEnvelope, UpstreamV2BundleLoader
from twin.world_bundle import ECONOMICS, ERP, OT, SCHEDULE, WORKFORCE, Unit5A

MONTH_PATTERN = r"^T-(?:[0-9]|1[012])$"
VALID_MONTH_LABELS = tuple(f"T-{m}" for m in range(12, -1, -1))
INTERNAL = {"Planner", "Operator", "Shift Supervisor", "Risk Analyst", "Auditor", "TAR Manager"}
ROLES = INTERNAL | {"Contractor Reviewer"}
HEADER_FIELDS = (
    "baseline_id", "calendar_id", "calendars", "event_id", "unit_id", "site_code",
    "provenance", "timestamp_basis", "data_date_utc", "published_at_utc", "evidence_revision",
    "window_start_utc", "window_end_utc", "total_shifts", "shift_hours", "allowed_roles",
)
SECTIONS = {
    "erp": ("purchase_orders", *ERP_SECTIONS),
    "schedule": (*SCHEDULE_SECTIONS, "economics", "header", "metadata"),
}


class EvidenceUnavailable(RuntimeError):
    """Safe to show to the viewer. Never include credentials or upstream exception text."""


def _parse_aware_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        return instant(raw.strip().replace("z", "Z"))
    except ValueError:
        return None


def _delivered_row(row: dict, dataset: str, issues: frozenset[str], cutoff: datetime) -> dict | None:
    """A received child cannot authorize its parent or advance the observation clock."""
    if row.get("published_at_utc") not in issues:
        return None
    if dataset == "ot":
        row = {**row, "points": [p for p in row["points"]
                                 if p.get("published_at_utc") in issues and instant(p["timestamp_utc"]) <= cutoff]}
        if row.get("assessment_published_at_utc") not in issues:
            for key in ("assessment_published_at_utc", "nii_rationale", "recommended_scope_action"):
                row.pop(key, None)
    elif row.get("_section") == "purchase_orders":
        ordered = _parse_aware_utc(row.get("ordered_at_utc"))
        if ordered is None or ordered > cutoff:
            return None
        events = [e for e in row["lifecycle_events"] if e["published_at_utc"] in issues]
        if not events:
            return None
        # ErpClient derives status from the delivered events. Never forward a later snapshot.
        row = {**row, "lifecycle_events": events}
        for key in ("status", "kitting_status", "status_published_at_utc"):
            row.pop(key, None)
    return row


class ObservableClient:
    def __init__(
        self, *, data_dir: Path, live_ppc_url: str | None = None, ppc_session_token: str | None = None,
        world: Unit5A | None = None, world_mode: str = "not_established",
        http_client: httpx.Client | None = None, ppc_role: str = "Planner", observable_reader: Any | None = None, http_timeout: float = 2.0,
    ) -> None:
        self.world = world
        self.world_mode = world_mode
        self.data_dir = Path(data_dir)
        self.live_ppc_url = live_ppc_url.rstrip("/") if live_ppc_url else None
        self.ppc_session_token = (ppc_session_token or "").strip()
        self.ppc_role = (ppc_role or "").strip()
        self._observable_reader = observable_reader
        self._http_timeout = http_timeout
        self._http_client = http_client
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")

    @property
    def live(self) -> bool:
        """A row service supplies its own grants. Both pinned bundle transports apply D23 locally."""
        return self.live_ppc_url is not None or self._observable_reader is not None

    def observation_date(self, month: str) -> tuple[str, datetime]:
        """The D23 clock is independent of a particular export's evidence ceiling."""
        if month not in VALID_MONTH_LABELS:
            raise ValueError(f"Invalid as_of_month {month!r}")
        timeline = self._v2_loader.ot.get("timeline_months")
        if not isinstance(timeline, list) or len(timeline) != len(VALID_MONTH_LABELS):
            raise EvidenceUnavailable("Incomplete observation calendar")
        row = timeline[VALID_MONTH_LABELS.index(month)]
        if not isinstance(row, dict) or row.get("label") != month:
            raise EvidenceUnavailable("Unrecognized observation date")
        raw = row.get("timestamp_utc")
        instant = _parse_aware_utc(raw)
        if instant is None:
            raise EvidenceUnavailable("Missing observation date")
        return raw, instant

    def cutoff(self, month: str) -> tuple[str, datetime]:
        raw, instant = self.observation_date(month)
        if self.world:
            bound = _parse_aware_utc(self.world.observable_cutoff)
            if bound is None:
                raise EvidenceUnavailable("Missing bundle cutoff")
            if bound < instant:
                return self.world.observable_cutoff, bound
        return raw, instant

    def _query(self, dataset: str, cutoff: str) -> list[dict]:
        if not self.ppc_session_token:
            raise EvidenceUnavailable("A PPC session is required")
        params = dict(schema="evidence", unit_id="5A",
                      dataset=dataset, requested_role=self.ppc_role, as_of_utc=cutoff)
        try:
            if self._observable_reader is not None:
                rows = self._observable_reader.query(session_token=self.ppc_session_token, **params)
            else:
                get = self._http_client.get if self._http_client is not None else httpx.get
                response = get(
                    f"{self.live_ppc_url}/api/v1/observable/query",
                    headers={"Authorization": f"Bearer {self.ppc_session_token}"},
                    params=params, timeout=self._http_timeout,
                )
                response.raise_for_status()
                rows = response.json()
                if isinstance(rows, dict):
                    for key, expected in params.items():
                        if key in {"requested_role", "as_of_utc"} and key not in rows:
                            continue
                        if rows.get(key) != expected:
                            raise ValueError(key)
                    rows = rows["records"]
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ValueError("Invalid records")
            return rows
        except Exception:
            raise EvidenceUnavailable(f"PPC {dataset} unavailable for this session") from None

    def projection(self, dataset: str) -> dict:
        """Use issued design and planning registers when no new projection is configured."""
        if self.world:
            if self.ppc_role not in self.world.roles:
                return {}
            if dataset == "people":
                # The dated authorities and contractors are D23 reference data.
                return {**self._v2_loader.people, "craft_daily_caps": self.world.slices[WORKFORCE]["craft_daily_caps"]}
            return self.world.slices[{"ot": OT, "schedule": SCHEDULE, "erp": ERP}[dataset]]
        if dataset == "ot":
            return {}
        return getattr(self._v2_loader, dataset)

    def _project(self, dataset: str) -> list[dict]:
        doc = self.projection(dataset)
        if not doc:
            return []
        if dataset == "people":
            return [doc]
        if dataset == "ot":
            return doc["asset_streams"]
        out = []
        for section in SECTIONS[dataset]:
            if section == "header":
                records = [{k: doc[k] for k in HEADER_FIELDS if k in doc}]
            elif section == "economics":
                records = [doc[section]]
            else:
                records = doc.get(section, [])
            out.extend({**row, "_section": section} for row in records)
        return out

    def delivery_receipts(self, dataset: str, cutoff: datetime) -> frozenset[str]:
        try:
            policy = self._v2_loader.manifest["access_history"]
            principal = policy["offline_principals"][self.ppc_role]
            return delivered(policy, principal, self.ppc_role, dataset, cutoff)
        except (KeyError, TypeError, ValueError, PermissionError):
            raise EvidenceUnavailable("PPC access unavailable for this observation") from None

    def rows(self, dataset: str, month: str, *, include: Callable[[dict], bool] | None = None) -> list[dict]:
        """Preserve an empty authorized result. Only offline mode reads local rows."""
        if self.ppc_role not in ROLES:
            raise EvidenceUnavailable("Unknown PPC role")
        ts, cutoff = self.cutoff(month)
        if dataset == "ot" and not self.world:
            return []
        if self.world and self.ppc_role not in self.world.roles:
            return []
        if self.live and not self.world:
            rows = self._query(dataset, ts)
        else:
            issues = self.delivery_receipts(dataset, cutoff)
            rows = self._project(dataset)
        out = []
        for record in rows:
            section = record.get("_section")
            if dataset == "schedule" and section == "economics" and not self.world:
                # An issued plan can establish dates without supplying the current LP result.
                continue
            if dataset in SECTIONS and section not in SECTIONS[dataset]:
                raise EvidenceUnavailable("Unexpected PPC record section")
            if record.get("unit_id", "5A") != "5A" or record.get("site_code", "SITE-REF-A") != "SITE-REF-A":
                raise EvidenceUnavailable("Unexpected PPC unit")
            internal = dataset in {"erp", "ot"} or section == "economics"
            if internal and self.ppc_role not in INTERNAL:
                continue
            # The authenticated reader omits grants on scoped PO and OT results.
            roles = record.get("allowed_roles")
            if roles is not None:
                if not isinstance(roles, list) or self.ppc_role not in roles:
                    continue
            elif not self.live or not (
                dataset == "ot" or section in {"purchase_orders", "metadata", "activities"}
            ):
                raise EvidenceUnavailable("Missing PPC record permissions")
            if not self.live or self.world:
                record = _delivered_row(record, dataset, issues, cutoff)
                if record is None:
                    continue
            if section == "review_records" and record.get("event_id") != "TAR-5A-2028":
                raise EvidenceUnavailable("Unexpected PPC event")
            if dataset != "ot" and section != "purchase_orders":
                key = "data_date_utc" if section == "metadata" else "published_at_utc"
                pub = _parse_aware_utc(record.get(key))
                if pub is None:
                    raise EvidenceUnavailable("Missing PPC publication date")
                if pub > cutoff:
                    continue
            if self.world and dataset == "schedule" and section == "economics":
                # Preserve the publisher's supporting artifact as a separate reference.
                record = {**record, "lp_source": f"World Model v2 · {self.world.bundle_version} · {ECONOMICS}"}
            if include is None or include(record):
                out.append(copy.deepcopy(record))
        return out

    def sections(self, dataset: str, month: str) -> dict[str, list[dict]]:
        result = {key: [] for key in SECTIONS[dataset]}
        for row in self.rows(dataset, month):
            result[row.pop("_section")].append(row)
        return result

    def people(self, month: str) -> dict:
        rows = self.rows("people", month)
        if len(rows) > 1:
            raise EvidenceUnavailable("Ambiguous PPC people projection")
        return rows[0] if rows else {}

    def provenance(self, dataset: str, month: str) -> dict:
        source = {"schedule": "p6", "ot": "ot", "erp": "erp"}[dataset]
        ts, _ = self.cutoff(month)
        if self.world:
            live = self.world_mode == "live"
            envelope = ConnectorEnvelope(
                source_system=f"ppc_world_model_v2_{source}", data_mode="ppc_live" if live else "ppc_projection_v2",
                source_record_id=f"unit5a-{dataset}:{month}", source_updated_at=ts,
                source_revision=f"{self.world.bundle_version}:{self.world.manifest_sha256[:12]}",
            )
            return {"live_source_status": "connected" if live else "projection_configured",
                    "live_source_error": None, "envelope": envelope.model_dump()}
        if dataset == "ot":
            return {"live_source_status": "not_established", "live_source_error": None, "envelope": None}
        if self.live:
            suffix = "observable_reader" if self._observable_reader is not None else "live"
            envelope = ConnectorEnvelope(source_system=f"ppc_{source}_{suffix}", data_mode="ppc_live",
                                         source_record_id=f"unit5a-{dataset}:{month}", source_updated_at=ts,
                                         source_revision="observable")
        else:
            envelope = self._v2_loader.make_envelope(source_system=f"ppc_unit5a_v2_{source}_projection",
                                                      source_record_id=f"unit5a-{dataset}:{month}", source_updated_at=ts)
        return {"live_source_status": "connected" if self.live else "projection_configured",
                "live_source_error": None, "envelope": envelope.model_dump()}
