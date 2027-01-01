"""Serialized, idempotent per-exercise sync engine bridging IMPACT Web + CMMS to the Twin."""

from __future__ import annotations

import copy
import json
import threading
from collections import defaultdict
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from twin.asset_context import list_temporary_repairs
from twin.observable import EvidenceUnavailable, ObservableClient
from twin.clients import CmmsClient, ImpactWebClient
from twin.clusters import compute_clusters_and_duplicates, evaluate_cut_line, in_scope
from twin.matcher import ALLOWED_WORK_TYPE_LABELS, AiClientConfig, MatchingPipeline, ai_cache_stats
from twin.upstream_paths import resolve_equipment_master_path
from twin.telemetry_iow import OtHistorianClient
from twin.unit5a_history import ASSUMPTION
from twin.scope_comparison import ComparisonRequest, compare_scope
from twin.world_bundle import duration_example, workshop_value


class ExerciseSyncState:
    def __init__(self, exercise_id: str):
        self.exercise_id = exercise_id
        self.cursor_seq: int = 0
        self.epoch: int = 1
        self.exercise_meta: dict[str, Any] = {}
        self.scope_items: dict[str, dict[str, Any]] = {}
        self.manual_reviews: dict[str, dict[str, Any]] = {}  # request_id -> {version, equipment_text, decision...}
        self.baseline_freeze_id: str | None = None
        self.baseline_frozen_at: str | None = None
        self.baseline_list_version: int = 0
        self.baseline_items: list[dict[str, Any]] = []
        self.match_by_version: dict[str, dict[str, Any]] = {}  # f"{request_id}@v{version}" -> match snapshot
        self.change_events: dict[str, dict[str, Any]] = {}  # keyed by change_request_id (unique!)
        self.all_change_requests: list[dict[str, Any]] = []
        self.saved_cut_line_runs: list[dict[str, Any]] = []
        self.cluster_validations: dict[str, dict[str, Any]] = {}  # cluster_id -> {status, validated_by, validated_at, note}
        self.match_rate_history: list[dict[str, Any]] = []
        self.last_synced_at: str | None = None

    def active_planning_items(self) -> list[dict[str, Any]]:
        return [it for it in self.scope_items.values() if in_scope(it)]


def _item_view(item: dict[str, Any]) -> dict[str, Any]:
    """Expose disposition separately from tag confidence without persisting a second status."""
    view = copy.deepcopy(item)
    view["active"] = in_scope(item)
    return view


def _record_match_rate(series: list[dict], active: list[dict], step: str, at: str) -> None:
    total = len(active)
    accepted = sum(it["match_status"] == "accepted" for it in active)
    rate = round(accepted / total, 4) if total else None
    sample = {
        "clock_step": step, "at": at, "total_active": total, "accepted_count": accepted,
        "match_rate": rate, "display": f"{round(rate * 100, 1)}%" if rate is not None else "n/a",
    }
    if series and series[-1]["clock_step"] == step:
        series[-1] = sample
    else:
        series.append(sample)


def _inspection_review(items: list[dict], historian: OtHistorianClient, month: str) -> tuple[dict, bool]:
    """A work-list flag requests review. Only complete operating evidence can support it."""
    flagged = [it for it in items if it.get("nii_candidate")]
    if not flagged:
        return {}, True
    streams = historian.get_iow_drift(as_of_month=month)["streams"]
    by_tag = {s["equipment_tag"]: s for s in streams}
    candidates = {}
    complete = True
    for item in flagged:
        stream = by_tag.get(item.get("resolved_tag"))
        if not stream or not stream["publication_evidence_complete"]:
            complete = False
        elif stream["nii_eligible_as_of"]:
            candidates[item["request_id"]] = stream["value_basis"]
    return candidates, complete


def _offset_candidates(active_items: list[dict[str, Any]], inspection: dict) -> list[dict[str, Any]]:
    """Read-only suggestions, using the same eligible work in a change draft and the KPI view."""
    offset_pool = [
        it for it in active_items
        if not it.get("mandatory")
        and not it.get("critical_path")
        and not it.get("lookback_temp_repair_id")
        and (not it.get("nii_candidate") or it["request_id"] in inspection)
    ]
    offset_pool.sort(
        key=lambda it: (
            0 if not it.get("requires_downtime", True) else (1 if it.get("nii_candidate") else 2),
            int(it.get("ript_score", 25)),
            -int(it.get("estimate_hours", 0)),
            it["request_id"],
        )
    )
    return [
        {
            "request_id": it["request_id"],
            "tag": it.get("resolved_tag") or (it.get("proposal") or {}).get("tag") or it.get("equipment_text"),
            "title": it["title"],
            "area": it["area"],
            "ript_score": int(it["ript_score"]),
            "estimate_hours": int(it["estimate_hours"]),
            "estimate_cost_usd": int(it["estimate_cost_usd"]),
            "rationale": (
                "Fails Downtime Test (online-executable during normal operation)"
                if not it.get("requires_downtime", True)
                else (
                    "Refer for API 580/581 NII review."
                    + (" The operating evidence is an inherited assumption."
                       if inspection[it["request_id"]] == ASSUMPTION else "")
                    if it["request_id"] in inspection
                    else f"Low-RIPT discretionary scope (RIPT {it['ript_score']}, non-critical path)"
                )
            ),
        }
        for it in offset_pool[:8]
    ]


class SyncEngine:
    """One serialized sync per exercise at a time (docs/design.md section 5.2)."""

    def __init__(
        self,
        *,
        plant_store: Any,
        scenario_dir: Path,
        asset_keys: dict[str, str] | None = None,
        impactweb_client: ImpactWebClient | None = None,
        cmms_client: CmmsClient | None = None,
        ai_config: AiClientConfig | None = None,
        recorded_ai_responses: dict[str, dict[str, Any]] | None = None,
        match_rate_gate: float = 0.95,
    ):
        self.plant_store = plant_store
        self.asset_keys = asset_keys
        self.scenario_dir = scenario_dir
        self.ppc: ObservableClient | None = None
        self.impactweb_client = impactweb_client
        self.cmms_client = cmms_client
        self.ai_config = ai_config or AiClientConfig.from_env()
        self.recorded_ai_responses = (
            self._load_recorded_ai_fixtures() if recorded_ai_responses is None else recorded_ai_responses
        )
        self.match_rate_gate = match_rate_gate

        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._states: dict[str, ExerciseSyncState] = {}
        self._handback_client: Any | None = None
        self._cmms_rows: list[dict[str, Any]] = []
        self._pipeline: MatchingPipeline | None = None
        self._answer_key_rows: list[dict[str, Any]] = []
        ak_path = scenario_dir / "answer-key.json"
        if ak_path.is_file():
            self._answer_key_rows = json.loads(ak_path.read_text(encoding="utf-8")).get("rows", [])
        cfg_path = scenario_dir / "scenario-config.json"
        self._scenario_config: dict[str, Any] = (
            json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
        )
        self.ot: OtHistorianClient | None = None

    def _history(self) -> OtHistorianClient:
        if self.ot is None:
            # Direct callers without an application instance have no operating source.
            self.ot = OtHistorianClient(data_dir=Path(__file__).resolve().parents[4] / "data")
        return self.ot

    def _load_recorded_ai_fixtures(self) -> dict[str, dict[str, Any]]:
        fix_path = self.scenario_dir / "matcher-ai-fixtures.json"
        if fix_path.is_file():
            return json.loads(fix_path.read_text(encoding="utf-8")).get("by_request_id", {})
        return {}

    def _ensure_pipeline(self) -> MatchingPipeline:
        if self._pipeline is not None:
            return self._pipeline
        if self.cmms_client is not None:
            self._cmms_rows = self.cmms_client.list_equipment()
        else:
            self._cmms_rows = self._fallback_cmms_from_scenario()
        self._pipeline = MatchingPipeline(
            cmms_rows=self._cmms_rows,
            plant_equipment=self.plant_store.list_equipment(),
            envelopes=self.plant_store.list_envelopes(),
            ai_config=self.ai_config,
            recorded_ai_responses=self.recorded_ai_responses,
        )
        return self._pipeline

    def _fallback_cmms_from_scenario(self) -> list[dict[str, Any]]:
        master = json.loads(resolve_equipment_master_path(self.scenario_dir).read_text(encoding="utf-8"))
        unit_id = str(self._scenario_config.get("unit_id", "5A"))
        rows: list[dict[str, Any]] = []
        for eq in master["major_equipment"]:
            rows.append({**eq, "unit": unit_id, "status": "active"})
        for psv in master["psvs"]:
            rows.append({**psv, "equipment_class": "psv", "shacl_class": "ReliefValve", "parent_tag": psv["protects_tag"], "unit": unit_id, "status": "active"})
        for v in master["valves"]:
            rows.append({**v, "equipment_class": "valve", "shacl_class": "BlockValve" if v["role"] == "block" else "Valve", "parent_tag": v["parent_equipment"], "unit": unit_id, "status": "active"})
        for inst in master["instruments"]:
            rows.append({**inst, "equipment_class": "instrument", "shacl_class": "Instrument", "parent_tag": inst["measures_tag"], "unit": unit_id, "status": "active"})
        for seg in master["piping_segments"]:
            rows.append({**seg, "tag": seg["line_number"], "equipment_class": "piping", "shacl_class": "PipingSegment", "parent_tag": seg["parent_equipment"], "unit": unit_id, "status": "active"})
        for inact in master["inactive_or_external_tags"]:
            t = inact["tag"]
            cls = "exchanger" if t.startswith("E-") else ("pump" if t.startswith("P-") else ("compressor" if t.startswith("K-") else "psv"))
            rows.append({**inact, "equipment_class": cls, "shacl_class": "Asset", "area": f"{inact['unit']}-X", "sheet": ""})
        return rows

    def _serialize_state(self, state: ExerciseSyncState) -> dict[str, Any]:
        return {
            "exercise_id": state.exercise_id,
            "cursor_seq": state.cursor_seq,
            "epoch": state.epoch,
            "exercise_meta": state.exercise_meta,
            "scope_items": state.scope_items,
            "manual_reviews": state.manual_reviews,
            "baseline_freeze_id": state.baseline_freeze_id,
            "baseline_frozen_at": state.baseline_frozen_at,
            "baseline_list_version": state.baseline_list_version,
            "baseline_items": state.baseline_items,
            "match_by_version": state.match_by_version,
            "change_events": state.change_events,
            "all_change_requests": state.all_change_requests,
            "saved_cut_line_runs": state.saved_cut_line_runs,
            "cluster_validations": state.cluster_validations,
            "match_rate_history": state.match_rate_history,
            "last_synced_at": state.last_synced_at,
        }

    def _hydrate_state(self, snap: dict[str, Any]) -> ExerciseSyncState:
        st = ExerciseSyncState(snap["exercise_id"])
        st.cursor_seq = int(snap.get("cursor_seq", 0))
        st.epoch = int(snap.get("epoch", 1))
        st.exercise_meta = dict(snap.get("exercise_meta", {}))
        st.scope_items = dict(snap.get("scope_items", {}))
        for it in st.scope_items.values():
            self._stamp_classification(it)
        st.manual_reviews = dict(snap.get("manual_reviews", {}))
        st.baseline_freeze_id = snap.get("baseline_freeze_id")
        st.baseline_frozen_at = snap.get("baseline_frozen_at")
        st.baseline_list_version = int(snap.get("baseline_list_version", 0))
        st.baseline_items = list(snap.get("baseline_items", []))
        st.match_by_version = dict(snap.get("match_by_version", {}))
        st.change_events = dict(snap.get("change_events", {}))
        st.all_change_requests = list(snap.get("all_change_requests", []))
        st.saved_cut_line_runs = list(snap.get("saved_cut_line_runs", []))
        st.cluster_validations = dict(snap.get("cluster_validations", {}))
        st.match_rate_history = list(snap.get("match_rate_history", []))
        st.last_synced_at = snap.get("last_synced_at")
        return st

    def _get_state(self, exercise_id: str) -> ExerciseSyncState:
        if exercise_id not in self._states:
            persisted = (
                self.plant_store.load_exercise_state(exercise_id)
                if hasattr(self.plant_store, "load_exercise_state")
                else None
            )
            if persisted is not None:
                self._states[exercise_id] = self._hydrate_state(persisted)
            else:
                self._states[exercise_id] = ExerciseSyncState(exercise_id)
        return self._states[exercise_id]

    def _push_scope_to_graph_store(self, state: ExerciseSyncState) -> None:
        if not hasattr(self.plant_store, "set_scope_graph"):
            return
        nodes, rels = self._scope_graph(state)
        self.plant_store.set_scope_graph(
            state.exercise_id, nodes, rels, sync_snapshot=self._serialize_state(state)
        )

    def scope_graph(self, exercise_id: str) -> tuple[list[dict], list[dict]]:
        """Combine the current exercise with a local schedule without copying either to another store."""
        with self._locks[exercise_id]:
            return self._scope_graph(self._get_state(exercise_id))

    def _scope_graph(self, state: ExerciseSyncState) -> tuple[list[dict], list[dict]]:
        scope_nodes: list[dict[str, Any]] = []
        scope_rels: list[dict[str, Any]] = []
        ex = state.exercise_id
        for it in state.scope_items.values():
            skey = f"wr:{ex}:{it['request_id']}"
            raw_wt = str(it.get("work_type_label", "GeneralCleanup"))
            safe_wt = raw_wt if raw_wt in ALLOWED_WORK_TYPE_LABELS else "GeneralCleanup"
            scope_nodes.append(
                {
                    "key": skey,
                    "labels": ["ScopeItem", safe_wt],
                    "props": {
                        "exercise_id": ex,
                        "request_id": it["request_id"],
                        "version": it["version"],
                        "title": it["title"],
                        "driver": it["driver"],
                        "source_group": it["source_group"],
                        "area": it["area"],
                        "ript": it["ript_score"],
                        "mandatory": bool(it.get("mandatory", False)),
                        "estimate_hours": max(1, int(it["estimate_hours"])),
                        "estimate_cost_usd": max(1, int(it["estimate_cost_usd"])),
                        "status": it["status"],
                        "match_status": it["match_status"],
                        "match_method": it.get("match_method", ""),
                        "classification_origin": it.get("classification_origin", ""),
                        "ai_source": it.get("ai_source", "none"),
                        "resolved_tag": it["resolved_tag"] or "",
                    },
                }
            )
            if it["match_status"] == "accepted" and it["resolved_tag"]:
                tag = it["resolved_tag"]
                target_key = self._asset_key_for_tag(tag)
                if target_key:
                    scope_rels.append(
                        {
                            "from": skey,
                            "to": target_key,
                            "type": "RESOLVES_TO",
                            "props": {
                                "method": it["match_method"],
                                "confidence": it["confidence"],
                                "status": "accepted",
                            },
                        }
                    )
        return scope_nodes, scope_rels

    def _asset_key_for_tag(self, tag: str) -> str | None:
        # Exports and subsequent writes must resolve the same plant assets even
        # before matching is available after a restart.
        if self.asset_keys is not None:
            return self.asset_keys.get(tag)
        if self.plant_store.get_equipment(tag) is not None:
            return f"eq:{tag}"
        cmms = self._pipeline.cmms_by_tag.get(tag) if self._pipeline else None
        if cmms is None:
            return None
        cls = cmms.get("equipment_class")
        if cls == "psv":
            return f"psv:{tag}"
        if cls == "valve":
            return f"valve:{tag}"
        if cls == "instrument":
            return f"inst:{tag}"
        if cls == "piping":
            return f"pipe:{tag}"
        return f"eq:{tag}"

    def sync_exercise(
        self,
        exercise_id: str = "EX-DEMO",
        *,
        use_ai: bool = False,
        live_ai: bool = False,
        expected_epoch: int | None = None,
    ) -> dict[str, Any]:
        """Pull latest IMPACT Web state + change feed for exercise_id in one serialized step."""
        with self._locks[exercise_id]:
            pipeline = self._ensure_pipeline()
            state = self._get_state(exercise_id)

            if self.impactweb_client is not None:
                ex_meta = self.impactweb_client.get_exercise(exercise_id)
                current_epoch = int(ex_meta.get("epoch", 1))
                if expected_epoch is not None and int(expected_epoch) != current_epoch:
                    raise RuntimeError(
                        f"Stale sync epoch {expected_epoch}; exercise {exercise_id} is now at epoch {current_epoch}"
                    )
                if current_epoch != state.epoch:
                    # Exercise was reset in IMPACT Web -> wipe stale state cleanly
                    state = ExerciseSyncState(exercise_id)
                    state.epoch = current_epoch
                    self._states[exercise_id] = state
                state.exercise_meta = ex_meta
                wrs = self.impactweb_client.list_work_requests(exercise_id)
                feed = self.impactweb_client.get_changes(exercise_id, after_seq=state.cursor_seq)
                crs = self.impactweb_client.list_change_requests(exercise_id)
                freeze_id = ex_meta.get("freeze_id")
                if freeze_id and state.baseline_freeze_id != freeze_id:
                    state.baseline_items = self.impactweb_client.get_freeze_items(freeze_id)
                    state.baseline_freeze_id = freeze_id
                    state.baseline_frozen_at = datetime.now(timezone.utc).isoformat()
                    state.baseline_list_version = 1
            else:
                if expected_epoch is not None and int(expected_epoch) != state.epoch:
                    raise RuntimeError(
                        f"Stale sync epoch {expected_epoch}; exercise {exercise_id} is now at epoch {state.epoch}"
                    )
                wl = json.loads((self.scenario_dir / "work-requests.json").read_text(encoding="utf-8"))
                wrs = [
                    {
                        "id": r["request_id"],
                        "exercise_id": exercise_id,
                        "event_id": r["event_id"],
                        "title": r["title"],
                        "description": r["description"],
                        "equipment_text": r["equipment_text"],
                        "category": r["category"],
                        "work_type_label": r["work_type_label"],
                        "driver": r["driver"],
                        "source_group": r["source_group"],
                        "area": r["area"],
                        "ript_score": r["ript_score"],
                        "mandatory": r["mandatory"],
                        "requires_downtime": r.get("requires_downtime", True),
                        "damage_mechanism": r.get("damage_mechanism", ""),
                        "rbi_tier": r.get("rbi_tier", "medium"),
                        "nii_candidate": bool(r.get("nii_candidate", False)),
                        "critical_path": bool(r.get("critical_path", False)),
                        "ifc_gate_status": r.get("ifc_gate_status", "n/a"),
                        "lookback_temp_repair_id": r.get("lookback_temp_repair_id"),
                        "prior_tar_2025_hours": int(r.get("prior_tar_2025_hours") or 0),
                        "estimate_hours": r["estimate_hours"],
                        "estimate_hours_by_craft": r["estimate_hours_by_craft"],
                        "estimate_cost_usd": r["estimate_cost_usd"],
                        "status": "candidate",
                        "version": 1,
                        "updated_at": "",
                    }
                    for r in wl["work_requests"]
                ]
                feed = []
                crs = []
                ev_id = str(self._scenario_config.get("event_id", "TAR-5A-2028"))
                state.exercise_meta = {
                    "id": exercise_id,
                    "name": f"{ev_id} Scripted Demo",
                    "mode": "demo",
                    "starting_fixture": "seeded",
                    "clock_step": "candidate_list",
                    "twin_write_through": False,
                    "allow_external_ai": True,
                    "frozen": False,
                    "freeze_id": None,
                    "epoch": 1,
                }

            # Planning mode enforces rules-only matching by default unless facilitator turns allow_external_ai on.
            is_planning = state.exercise_meta.get("mode") == "planning"
            allow_ai = bool(state.exercise_meta.get("allow_external_ai", not is_planning))
            effective_use_ai = bool(use_ai and allow_ai)
            live_allowed = (
                effective_use_ai and self.impactweb_client is not None
                and state.exercise_meta.get("allow_external_ai") is True
            )
            effective_live_ai = bool(live_allowed and live_ai)

            # Upsert scope items + preserve human review decisions while equipment_text is unchanged
            new_scope: dict[str, dict[str, Any]] = {}
            for wr in wrs:
                rid = wr["id"]
                existing = state.scope_items.get(rid)
                manual = state.manual_reviews.get(rid)
                if (
                    existing is not None
                    and existing["version"] == wr["version"]
                    and existing["equipment_text"] == wr["equipment_text"]
                    and existing["status"] == wr["status"]
                    and existing["estimate_hours"] == wr["estimate_hours"]
                    and existing.get("matched_with_ai") == effective_use_ai
                    and not (existing.get("mapping_trace") or {}).get("ai_error")
                    and existing["title"] == wr["title"]
                    and existing["description"] == wr["description"]
                    and existing["area"] == wr["area"]
                    # A regular refresh keeps live proposals until consent or input changes.
                    and (live_allowed if existing.get("matched_with_live_ai") else not effective_live_ai)
                ):
                    self._stamp_classification(existing)
                    new_scope[rid] = existing
                    continue

                matched = pipeline.match_work_request(wr, use_ai=effective_use_ai, live_ai=effective_live_ai)
                item = {
                    "request_id": rid,
                    "exercise_id": exercise_id,
                    "event_id": wr.get("event_id", self._scenario_config.get("event_id", "TAR-5A-2028")),
                    "version": wr["version"],
                    "title": wr["title"],
                    "description": wr["description"],
                    "equipment_text": wr["equipment_text"],
                    "category": wr["category"],
                    "work_type_label": wr.get("work_type_label", "GeneralCleanup"),
                    "driver": wr["driver"],
                    "source_group": wr["source_group"],
                    "area": wr["area"],
                    "ript_score": wr["ript_score"],
                    "mandatory": wr.get("mandatory", False),
                    "requires_downtime": bool(wr.get("requires_downtime", True)),
                    "damage_mechanism": wr.get("damage_mechanism", ""),
                    "rbi_tier": wr.get("rbi_tier", "medium"),
                    "nii_candidate": bool(wr.get("nii_candidate", False)),
                    "critical_path": bool(wr.get("critical_path", False)),
                    "ifc_gate_status": wr.get("ifc_gate_status", "n/a"),
                    "lookback_temp_repair_id": wr.get("lookback_temp_repair_id"),
                    "prior_tar_2025_hours": int(wr.get("prior_tar_2025_hours") or 0),
                    "estimate_hours": wr["estimate_hours"],
                    "estimate_hours_by_craft": wr.get("estimate_hours_by_craft", {}),
                    "estimate_cost_usd": wr["estimate_cost_usd"],
                    "status": wr["status"],
                    # A later change-control deletion also says "deleted", but has its own version.
                    "merged_duplicate": wr["status"] == "deleted" and any(
                        d["kind"] == "final" and d["decision"] == "merge_duplicate"
                        and d["request_version"] == wr["version"] for d in wr.get("decisions", [])
                    ),
                    "match_status": matched["match_status"],
                    "resolved_tag": matched["resolved_tag"],
                    "match_method": matched["match_method"],
                    "confidence": matched["confidence"],
                    "proposal": matched["proposal"],
                    "mapping_trace": matched["mapping_trace"],
                    "matched_with_ai": effective_use_ai,
                    "matched_with_live_ai": bool(effective_live_ai and not (matched["mapping_trace"] or {}).get("ai_error")),
                }
                # Re-apply manual review decision if equipment_text did not change
                if manual and manual["equipment_text"] == wr["equipment_text"]:
                    self._apply_manual_decision_to_item(item, manual)
                else:
                    self._stamp_classification(item)
                new_scope[rid] = item
                state.match_by_version[f"{rid}@v{item['version']}"] = self._match_snapshot(item)

            for rid, item in new_scope.items():
                vkey = f"{rid}@v{item['version']}"
                if vkey not in state.match_by_version:
                    state.match_by_version[vkey] = self._match_snapshot(item)

            # Ensure every frozen item version has a pinned match snapshot (even if already past frozen version)
            if state.baseline_items:
                for bi in state.baseline_items:
                    brid = bi["request_id"]
                    bver = int(bi.get("request_version", 1))
                    bkey = f"{brid}@v{bver}"
                    if bkey not in state.match_by_version:
                        frozen_match = pipeline.match_work_request(
                            {
                                "id": brid,
                                "title": bi.get("title", ""),
                                "description": bi.get("description", ""),
                                "equipment_text": bi.get("equipment_text", ""),
                                "area": bi.get("area", ""),
                                "work_type_label": bi.get("work_type_label", "GeneralCleanup"),
                                "updated_at": "",
                            },
                            use_ai=effective_use_ai,
                            live_ai=effective_live_ai,
                        )
                        state.match_by_version[bkey] = {
                            "match_status": frozen_match["match_status"],
                            "resolved_tag": frozen_match["resolved_tag"],
                            "work_type_label": bi.get("work_type_label", "GeneralCleanup"),
                            "findings": (frozen_match.get("mapping_trace") or {}).get("findings") or [],
                        }

            state.scope_items = new_scope
            state.all_change_requests = crs

            # Record approved change requests as unique ChangeEvents (deduped on change_request_id!)
            for cr in crs:
                if cr.get("status") == "approved":
                    cr_id = cr["id"]
                    if cr_id not in state.change_events:
                        state.change_events[cr_id] = {
                            "change_request_id": cr_id,
                            "request_id": cr.get("request_id"),
                            "type": cr.get("change_type"),
                            "mandatory": bool(cr.get("mandatory")),
                            "hours_delta": int(cr.get("hours_delta", 0)),
                            "cost_delta_usd": int(cr.get("cost_delta_usd", 0)),
                            "reason": cr.get("reason", ""),
                            "raised_by": cr.get("raised_by_name") or cr.get("raised_by", ""),
                            "raised_via": cr.get("raised_via", "iw"),
                            "source_group": cr.get("source_group") or "fixed_equipment",
                            "at": cr.get("decided_at") or cr.get("created_at"),
                        }

            # Advance cursor monotonically
            if feed:
                state.cursor_seq = max(state.cursor_seq, max(int(e["seq"]) for e in feed))
            state.last_synced_at = datetime.now(timezone.utc).isoformat()

            # Sample match rate at the current clock step (display "n/a" when 0 active items)
            _record_match_rate(state.match_rate_history, state.active_planning_items(),
                               str(state.exercise_meta.get("clock_step", "candidate_list")), state.last_synced_at)

            self._push_scope_to_graph_store(state)

            return {
                "exercise_id": exercise_id,
                "epoch": state.epoch,
                "cursor_seq": state.cursor_seq,
                "synced_count": len(state.scope_items),
                "feed_events_applied": len(feed),
                "baseline_freeze_id": state.baseline_freeze_id,
                "baseline_item_count": len(state.baseline_items),
                "change_event_count": len(state.change_events),
                "growth_hours": sum(ev["hours_delta"] for ev in state.change_events.values()),
                "ai_used": effective_use_ai,
                "live_decisions_ready": bool(effective_live_ai and self.ai_config.decision_ready and new_scope
                                             and all(it.get("matched_with_live_ai") for it in new_scope.values())),
                "last_synced_at": state.last_synced_at,
            }

    @staticmethod
    def _stamp_classification(item: dict[str, Any]) -> None:
        """Set explicit classification_origin and ai_source so UI never guesses Code vs AI."""
        trace = item.get("mapping_trace") or {}
        ai_prop = trace.get("ai_proposal")
        ai_error = trace.get("ai_error")
        if isinstance(ai_prop, dict):
            raw_src = str(ai_prop.get("source") or "")
            if raw_src in {"live", "live_ai"}:
                ai_source = "live_ai"
            elif raw_src == "recorded_fixture":
                ai_source = "recorded_fixture"
            else:
                ai_source = "unknown"
            verdict = ai_prop.get("verdict") or {}
            outcome = str(verdict.get("outcome") or "")
            picked = ai_prop.get("picked_tag") or (verdict.get("tag") if outcome == "proposal" else None)
        else:
            ai_source = "unavailable" if ai_error else "none"
            outcome = ""
            picked = None

        status = item.get("match_status")
        method = item.get("match_method")
        proposal = item.get("proposal") or {}
        decided_origin = (trace.get("decision") or {}).get("classification_origin")

        if decided_origin in {"human_override", "ai_proposed", "deterministic_code"}:
            origin = decided_origin
        elif status == "rejected" or method == "human_review":
            origin = "human_override"
        elif isinstance(ai_prop, dict):
            if picked or proposal.get("method") == "ai":
                origin = "ai_proposed"
            elif outcome == "rejected":
                origin = "ai_rejected"
            else:
                origin = "ai_abstained"
        elif method in {"exact", "alias", "fuzzy"}:
            origin = "deterministic_code"
        else:
            origin = "code_unmatched"

        item["classification_origin"] = origin
        item["ai_source"] = ai_source

    def _apply_manual_decision_to_item(self, item: dict[str, Any], manual: dict[str, Any]) -> None:
        pipeline = self._ensure_pipeline()
        action = manual["action"]
        if action in {"accept", "pick_another"}:
            tag = manual["tag"]
            cmms = pipeline.cmms_by_tag.get(tag, {})
            eq_meta = pipeline.plant_by_tag.get(tag, {})
            item["match_status"] = "accepted"
            item["resolved_tag"] = tag
            recorded_method = manual.get("proposal_method")
            recorded_tag = manual.get("proposal_tag")
            if recorded_method is not None:
                matches_proposal = bool(action == "accept" and recorded_tag == tag)
                item["match_method"] = recorded_method if matches_proposal else "human_review"
            else:
                prop = item.get("proposal")
                matches_proposal = bool(action == "accept" and prop and tag == prop.get("tag"))
                item["match_method"] = prop["method"] if matches_proposal else "human_review"
            decided_origin = (
                "ai_proposed"
                if (matches_proposal and item["match_method"] == "ai")
                else "human_override"
            )
            item["confidence"] = 1.0
            item["mapping_trace"]["decision"] = {
                "outcome": "accepted",
                "decided_by": manual["reviewer"],
                "decided_at": manual["decided_at"],
                "reason": manual["reason"],
                "classification_origin": decided_origin,
            }
            item["mapping_trace"]["result"] = {
                "tag": tag,
                "sheet": cmms.get("sheet", ""),
                "area": cmms.get("area", ""),
                "envelopes": pipeline.envelopes_by_tag.get(tag, []),
                "plot_position": eq_meta.get("plot_position"),
            }
        elif action == "reject":
            item["match_status"] = "rejected"
            item["resolved_tag"] = None
            item["mapping_trace"]["decision"] = {
                "outcome": "rejected",
                "decided_by": manual["reviewer"],
                "decided_at": manual["decided_at"],
                "reason": manual["reason"],
                "classification_origin": "human_override",
            }
            item["mapping_trace"]["result"] = None
        self._stamp_classification(item)

    def decide_review(
        self,
        *,
        exercise_id: str,
        request_id: str,
        action: str,
        reviewer: str,
        reason: str = "",
        tag: str | None = None,
        expected_epoch: int | None = None,
    ) -> dict[str, Any]:
        with self._locks[exercise_id]:
            pipeline = self._ensure_pipeline()
            state = self._get_state(exercise_id)
            if self.impactweb_client is not None:
                ex_meta = self.impactweb_client.get_exercise(exercise_id)
                live_epoch = int(ex_meta.get("epoch", 1))
                if ex_meta.get("mode") == "planning" and expected_epoch is None:
                    raise RuntimeError(
                        f"Missing required X-Exercise-Epoch header for planning-mode match review (current epoch is {live_epoch})"
                    )
                if expected_epoch is not None and int(expected_epoch) != live_epoch:
                    raise RuntimeError(
                        f"Stale match review epoch {expected_epoch}; exercise {exercise_id} is now at epoch {live_epoch}"
                    )
                if live_epoch != state.epoch:
                    raise RuntimeError(
                        f"Stale twin state epoch {state.epoch}; exercise {exercise_id} reset to epoch {live_epoch}. Sync before reviewing."
                    )
            elif expected_epoch is not None and int(expected_epoch) != state.epoch:
                raise RuntimeError(
                    f"Stale match review epoch {expected_epoch}; exercise {exercise_id} is now at epoch {state.epoch}"
                )
            item = state.scope_items.get(request_id)
            if item is None:
                raise KeyError(f"ScopeItem {request_id} not found in {exercise_id}")
            if not in_scope(item):
                raise RuntimeError("Request outside active scope. Check its current decision in IMPACT Web.")
            chosen_tag = tag
            if action == "accept":
                if chosen_tag is None and item.get("proposal"):
                    chosen_tag = item["proposal"]["tag"]
                if not chosen_tag:
                    raise ValueError("Cannot accept without a proposed or supplied tag")
            if action in {"accept", "pick_another"}:
                if not chosen_tag or chosen_tag not in pipeline.active_u5a_tags:
                    raise ValueError(f"Tag {chosen_tag!r} is not an active Unit 5A tag")

            prop_at_decision = item.get("proposal") or {}
            manual = {
                "action": action,
                "tag": chosen_tag,
                "reviewer": reviewer,
                "reason": reason,
                "equipment_text": item["equipment_text"],
                "proposal_method": prop_at_decision.get("method"),
                "proposal_tag": prop_at_decision.get("tag"),
                "decided_at": datetime.now(timezone.utc).isoformat(),
            }
            state.manual_reviews[request_id] = manual
            self._apply_manual_decision_to_item(item, manual)
            state.match_by_version[f"{request_id}@v{item['version']}"] = self._match_snapshot(item)
            self._push_scope_to_graph_store(state)
            return _item_view(item)

    def _match_snapshot(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "match_status": item.get("match_status"),
            "resolved_tag": item.get("resolved_tag"),
            "work_type_label": item.get("work_type_label", "GeneralCleanup"),
            "findings": copy.deepcopy((item.get("mapping_trace") or {}).get("findings") or []),
        }

    def list_scope_items(self, exercise_id: str) -> list[dict[str, Any]]:
        state = self._get_state(exercise_id)
        return [_item_view(v) for _, v in sorted(state.scope_items.items())]

    def repair_obligations(self, month: str = "T-0") -> list[dict]:
        if self.ppc is None:
            self.ppc = ObservableClient(data_dir=self.scenario_dir.parent)
        return list_temporary_repairs([], records=self.ppc.sections("erp", month)["review_records"],
                                      equipment=self.plant_store.list_equipment())

    def get_exercise_epoch(self, exercise_id: str) -> int:
        """Return the authoritative exercise epoch without mutating cached sync state (wipe/reload belongs to sync_exercise)."""
        state = self._get_state(exercise_id)
        if self.impactweb_client is not None:
            ex_meta = self.impactweb_client.get_exercise(exercise_id)
            return int(ex_meta.get("epoch", state.epoch))
        return int(state.epoch)

    def get_scope_item(self, exercise_id: str, request_id: str) -> dict[str, Any] | None:
        state = self._get_state(exercise_id)
        it = state.scope_items.get(request_id)
        return _item_view(it) if it else None

    def matching_summary(self, exercise_id: str) -> dict[str, Any]:
        state = self._get_state(exercise_id)
        active = state.active_planning_items()
        total = len(active)
        accepted = sum(1 for it in active if it["match_status"] == "accepted")
        proposed = sum(1 for it in active if it["match_status"] == "needs_review" and it.get("proposal") is not None)
        needs_review = sum(1 for it in active if it["match_status"] == "needs_review")
        rejected = sum(1 for it in active if it["match_status"] == "rejected")
        rate = (accepted / total) if total > 0 else None
        coverage = ((accepted + proposed) / total) if total > 0 else None

        by_area: dict[str, dict[str, Any]] = {}
        by_source: dict[str, dict[str, Any]] = {}
        by_origin: dict[str, int] = {
            "deterministic_code": 0,
            "code_unmatched": 0,
            "ai_proposed": 0,
            "ai_abstained": 0,
            "ai_rejected": 0,
            "human_override": 0,
        }
        for it in active:
            self._stamp_classification(it)
            origin_key = str(it.get("classification_origin") or "code_unmatched")
            by_origin[origin_key] = by_origin.get(origin_key, 0) + 1
            for grp_map, key in ((by_area, it["area"]), (by_source, it["source_group"])):
                b = grp_map.setdefault(key, {"key": key, "total": 0, "accepted": 0, "needs_review": 0})
                b["total"] += 1
                if it["match_status"] == "accepted":
                    b["accepted"] += 1
                elif it["match_status"] == "needs_review":
                    b["needs_review"] += 1
        for m in (by_area, by_source):
            for b in m.values():
                b["match_rate"] = round(b["accepted"] / b["total"], 4) if b["total"] else 0.0

        return {
            "exercise_id": exercise_id,
            "total_active": total,
            "accepted_count": accepted,
            "proposal_coverage_count": accepted + proposed,
            "needs_review_count": needs_review,
            "rejected_count": rejected,
            "match_rate": round(rate, 4) if rate is not None else None,
            "proposal_coverage_rate": round(coverage, 4) if coverage is not None else None,
            "gate_threshold": self.match_rate_gate,
            "gate_passed": bool(rate is not None and rate >= self.match_rate_gate),
            "by_area": sorted(by_area.values(), key=lambda x: x["key"]),
            "by_source_group": sorted(by_source.values(), key=lambda x: x["key"]),
            "by_origin": by_origin,
            "ai_cache": ai_cache_stats(),
        }

    def featured_walkthrough(self, exercise_id: str) -> dict[str, Any]:
        """Read-only curated deterministic + AI decision model example pair from already-synced scope."""
        state = self._get_state(exercise_id)
        pipeline = self._ensure_pipeline()
        items = sorted(state.scope_items.values(), key=lambda x: x["request_id"])

        det_item = next(
            (
                it
                for it in items
                if it.get("match_status") == "accepted"
                and it.get("resolved_tag") in pipeline.plant_by_tag
                and not (it.get("mapping_trace") or {}).get("ai_proposal")
            ),
            items[0] if items else None,
        )
        def _ai_picked(it: dict[str, Any]) -> str | None:
            ap = (it.get("mapping_trace") or {}).get("ai_proposal") or {}
            verdict = ap.get("verdict") or {}
            return ap.get("picked_tag") or (verdict.get("tag") if verdict.get("outcome") == "proposal" else None)

        ai_item = next(
            (
                it
                for it in items
                if (it.get("mapping_trace") or {}).get("ai_proposal")
                and _ai_picked(it) in pipeline.plant_by_tag
            ),
            next((it for it in items if (it.get("mapping_trace") or {}).get("ai_proposal")), det_item),
        )

        def _loc_for(tag: str | None) -> dict[str, Any]:
            eq = pipeline.plant_by_tag.get(tag or "", {})
            return {
                "tag": tag,
                "area": eq.get("area") or "",
                "sheet": eq.get("sheet") or "",
                "description": eq.get("description") or "",
                "envelopes": pipeline.envelopes_by_tag.get(tag or "", []),
                "plot_position": eq.get("plot_position"),
            }

        det_tag = det_item.get("resolved_tag") if det_item else None
        det_trace = (det_item.get("mapping_trace") or {}) if det_item else {}
        ai_prop = ((ai_item.get("mapping_trace") or {}).get("ai_proposal") or {}) if ai_item else {}
        ai_tag = ai_prop.get("picked_tag") or (ai_item.get("proposal") or {}).get("tag") if ai_item else None
        ai_trace = (ai_item.get("mapping_trace") or {}) if ai_item else {}

        return {
            "exercise_id": exercise_id,
            "deterministic": {
                "request_id": det_item["request_id"] if det_item else "",
                "title": det_item["title"] if det_item else "",
                "source_group": det_item["source_group"] if det_item else "",
                "raw_equipment_text": det_item["equipment_text"] if det_item else "",
                "normalized_text": det_trace.get("normalized_text", ""),
                "match_method": det_item.get("match_method", "exact_tag") if det_item else "exact_tag",
                "resolved_tag": det_tag,
                "how_it_worked": (
                    f"Deterministic normalization parsed '{det_item['equipment_text']}' directly against the CMMS/TLM "
                    f"active Unit 5A registry and verified work-type compatibility on {det_tag} with zero AI calls."
                    if det_item
                    else "No deterministic example loaded."
                ),
                "location": _loc_for(det_tag),
            },
            "ai_decider": {
                "request_id": ai_item["request_id"] if ai_item else "",
                "title": ai_item["title"] if ai_item else "",
                "source_group": ai_item["source_group"] if ai_item else "",
                "raw_equipment_text": ai_item["equipment_text"] if ai_item else "",
                "normalized_text": ai_trace.get("normalized_text", ""),
                "ai_engine": "AI decision model",
                "model_version": ai_prop.get("model_version") or "decision-model",
                "proposed_tag": ai_tag,
                "confidence": (ai_item.get("proposal") or {}).get("confidence", 0.0) if ai_item else 0.0,
                "evidence_fact": ai_prop.get("evidence_text") or "",
                "ai_rationale": ai_prop.get("ai_reason") or "",
                "how_it_worked": (
                    f"Free text '{ai_item['equipment_text']}' had no direct Unit 5A tag. Deterministic code built a bounded "
                    f"candidate list of compatible Unit 5A equipment, the AI decision model selected {ai_tag} using plant topology facts, "
                    f"and the match waits in Review for planner confirmation."
                    if ai_item
                    else "No AI example loaded."
                ),
                "location": _loc_for(ai_tag),
            },
        }

    def review_queue(self, exercise_id: str) -> list[dict[str, Any]]:
        state = self._get_state(exercise_id)
        pending = (it for it in state.active_planning_items() if it["match_status"] == "needs_review")
        return [_item_view(it) for it in sorted(pending, key=lambda row: row["request_id"])]

    def matching_lab_step(self, exercise_id: str, request_id: str) -> dict[str, Any]:
        it = self.get_scope_item(exercise_id, request_id)
        if it is None:
            raise KeyError(f"ScopeItem {request_id} not found")
        ak_map = {r["request_id"]: r for r in self._answer_key_rows}
        return {
            "item": it,
            "answer_key": ak_map.get(request_id),
        }

    def matching_lab_compare(self, exercise_id: str, *, live_ai: bool = False) -> dict[str, Any]:
        pipeline = self._ensure_pipeline()
        state = self._get_state(exercise_id)
        if live_ai:
            active = {item["request_id"] for item in state.active_planning_items()}
            seed = json.loads((self.scenario_dir / "work-requests.json").read_text(encoding="utf-8"))
            rows = [dict(row, id=row["request_id"]) for row in seed["work_requests"] if row["request_id"] in active]
            return pipeline.run_lab_comparison(rows, self._answer_key_rows, live_ai=True)
        wrs = [
            {
                "id": it["request_id"],
                "title": it["title"],
                "description": it["description"],
                "equipment_text": it["equipment_text"],
                "area": it["area"],
                "work_type_label": it["work_type_label"],
                "updated_at": "",
            }
            for _, it in sorted(state.scope_items.items())
        ]
        return pipeline.run_lab_comparison(wrs, self._answer_key_rows, live_ai=live_ai)

    def clusters_and_duplicates(self, exercise_id: str) -> dict[str, Any]:
        state = self._get_state(exercise_id)
        data = compute_clusters_and_duplicates(
            scope_items=list(state.scope_items.values()),
            scenario_dir=self.scenario_dir,
        )
        confirmed_count = 0
        rejected_count = 0
        pending_count = 0
        confirmed_hours = 0
        confirmed_cost = 0
        active_epoch = max(state.epoch, int(state.exercise_meta.get("epoch", state.epoch)))
        epoch_verified = True
        if state.cluster_validations:
            if self.impactweb_client is None:
                # Fail closed when IMPACT Web is absent and cannot verify the live exercise epoch
                epoch_verified = False
            else:
                try:
                    live_meta = self.impactweb_client.get_exercise(exercise_id)
                    state.exercise_meta = live_meta
                    live_epoch = int(live_meta.get("epoch", state.epoch))
                    active_epoch = max(active_epoch, live_epoch)
                    if live_epoch != state.epoch:
                        state.cluster_validations = {
                            k: v for k, v in state.cluster_validations.items() if int(v.get("epoch", -1)) == live_epoch
                        }
                except Exception:
                    # Fail closed on stale-validation exposure if IMPACT Web cannot confirm the live epoch
                    epoch_verified = False
        for key in ("isolation_clusters", "scaffold_clusters", "access_clusters"):
            for cluster in data.get(key, []):
                raw_rec = state.cluster_validations.get(cluster["id"])
                # Ignore any validation record whose epoch does not match the verified live exercise epoch
                rec = (
                    raw_rec
                    if (epoch_verified and raw_rec and int(raw_rec.get("epoch", -1)) == active_epoch)
                    else None
                )
                status = rec["status"] if rec else "pending"
                cluster["validation_status"] = status
                cluster["validated_by"] = rec.get("validated_by") if rec else None
                cluster["validated_at"] = rec.get("validated_at") if rec else None
                cluster["validation_note"] = rec.get("note", "") if rec else ""
                if status == "confirmed":
                    confirmed_count += 1
                    confirmed_hours += int(cluster.get("shared_hours", 0))
                    confirmed_cost += int(cluster.get("shared_cost_usd", 0))
                elif status == "rejected":
                    rejected_count += 1
                else:
                    pending_count += 1
        data["total_bundle_count"] = confirmed_count + rejected_count + pending_count
        data["confirmed_bundle_count"] = confirmed_count
        data["rejected_bundle_count"] = rejected_count
        data["pending_bundle_count"] = pending_count
        data["confirmed_shared_hours_saved"] = confirmed_hours
        data["confirmed_shared_cost_saved_usd"] = confirmed_cost
        return data

    def validate_cluster(
        self,
        exercise_id: str,
        cluster_id: str,
        *,
        decision: str,
        validated_by: str,
        note: str = "",
        expected_epoch: int | None = None,
    ) -> dict[str, Any]:
        with self._locks[exercise_id]:
            state = self._get_state(exercise_id)
            if self.impactweb_client is not None:
                try:
                    ex_meta = self.impactweb_client.get_exercise(exercise_id)
                except Exception as exc:
                    raise ConnectionError(
                        f"Failed to verify exercise state from IMPACT Web before validating bundle: {exc}"
                    ) from exc
                state.exercise_meta = ex_meta
                live_epoch = int(ex_meta.get("epoch", 1))
                if state.epoch != live_epoch:
                    state.cluster_validations = {
                        k: v for k, v in state.cluster_validations.items() if int(v.get("epoch", -1)) == live_epoch
                    }
                    try:
                        self._push_scope_to_graph_store(state)
                    except Exception:
                        pass
                    raise RuntimeError(
                        f"Twin state is at stale epoch {state.epoch}; exercise {exercise_id} is now at epoch {live_epoch}. Run sync first."
                    )
                if ex_meta.get("mode") == "planning":
                    if ex_meta.get("clock_step") not in {"candidate_list", "fit_to_frame", "challenge", "drb"}:
                        raise RuntimeError(
                            f"Bundle validation is closed in phase '{ex_meta.get('clock_step')}'"
                        )
                    if expected_epoch is None:
                        raise RuntimeError(
                            f"Missing required X-Exercise-Epoch header for planning-mode bundle validation (current epoch is {live_epoch})"
                        )
                if expected_epoch is not None and int(expected_epoch) != live_epoch:
                    raise RuntimeError(
                        f"Stale exercise epoch {expected_epoch}; exercise {exercise_id} is now at epoch {live_epoch}"
                    )
            elif expected_epoch is not None and int(expected_epoch) != state.epoch:
                raise RuntimeError(
                    f"Stale exercise epoch {expected_epoch}; exercise {exercise_id} is now at epoch {state.epoch}"
                )

            data = compute_clusters_and_duplicates(
                scope_items=list(state.scope_items.values()),
                scenario_dir=self.scenario_dir,
            )
            all_cl = data["isolation_clusters"] + data["scaffold_clusters"] + data["access_clusters"]
            target = next((c for c in all_cl if c["id"] == cluster_id), None)
            if target is None:
                raise KeyError(f"Cluster {cluster_id} not found in exercise {exercise_id}")

            prev_entry = copy.deepcopy(state.cluster_validations.get(cluster_id))
            if decision == "reset":
                state.cluster_validations.pop(cluster_id, None)
            elif decision == "confirm":
                state.cluster_validations[cluster_id] = {
                    "status": "confirmed",
                    "epoch": state.epoch,
                    "validated_by": validated_by,
                    "validated_at": datetime.now(timezone.utc).isoformat(),
                    "note": note.strip(),
                }
            elif decision == "reject":
                state.cluster_validations[cluster_id] = {
                    "status": "rejected",
                    "epoch": state.epoch,
                    "validated_by": validated_by,
                    "validated_at": datetime.now(timezone.utc).isoformat(),
                    "note": note.strip(),
                }
            else:
                raise ValueError(f"Unsupported bundle validation decision: {decision}")

            self._push_scope_to_graph_store(state)

            # Re-verify live epoch after durable Twin write (Twin stays read-only toward IMPACT Web per D9):
            # if a concurrent IMPACT Web reset incremented the epoch mid-request, roll back and return 409.
            if self.impactweb_client is not None:
                try:
                    post_ex = self.impactweb_client.get_exercise(exercise_id)
                except Exception as exc:
                    if prev_entry is None:
                        state.cluster_validations.pop(cluster_id, None)
                    else:
                        state.cluster_validations[cluster_id] = prev_entry
                    self._push_scope_to_graph_store(state)
                    raise ConnectionError(
                        f"Failed to re-verify exercise epoch from IMPACT Web after validating bundle: {exc}"
                    ) from exc
                post_epoch = int(post_ex.get("epoch", 1))
                if post_epoch != state.epoch:
                    state.exercise_meta = post_ex
                    # Clear all validations from the superseded epoch so cluster/KPI reads never expose reset-era confirmations before sync
                    state.cluster_validations = {
                        k: v for k, v in state.cluster_validations.items() if int(v.get("epoch", -1)) == post_epoch
                    }
                    try:
                        self._push_scope_to_graph_store(state)
                    except Exception:
                        pass
                    raise RuntimeError(
                        f"Concurrent reset detected during bundle validation: exercise {exercise_id} moved to epoch {post_epoch}. Sync and retry."
                    )

            updated = self.clusters_and_duplicates(exercise_id)
            all_updated = updated["isolation_clusters"] + updated["scaffold_clusters"] + updated["access_clusters"]
            return next(c for c in all_updated if c["id"] == cluster_id)

    def planning_snapshot(self, payload: ComparisonRequest) -> dict:
        """Read the request versions, freeze and epoch together, before any outside call."""
        exercise_id = payload.exercise_id
        with self._locks[exercise_id]:
            state = self._get_state(exercise_id)
            return {
                "epoch": state.epoch, "frozen": state.baseline_freeze_id is not None,
                "items": self.list_scope_items(exercise_id) if payload.as_of_month == "T-0" else [],
            }

    def compare_scope(self, payload: ComparisonRequest, records: list[dict]) -> dict:
        return compare_scope(payload, scenario_dir=self.scenario_dir, records=records,
                             **self.planning_snapshot(payload))

    def evaluate_cut_line(
        self,
        exercise_id: str,
        budget_usd: int,
        save_name: str | None = None,
        saved_by: str = "",
        *,
        as_of_month: str = "T-0",
        budget_mode: str = "usd",
        hours_target: int | None = None,
        force_include_ids: list[str] | None = None,
        force_exclude_ids: list[str] | None = None,
        equipment_adjacency: dict[str, dict[str, list[dict[str, str]]]] | None = None,
    ) -> dict[str, Any]:
        obligations = self.repair_obligations(as_of_month)
        with self._locks[exercise_id]:
            state = self._get_state(exercise_id)
            clusters = self.clusters_and_duplicates(exercise_id)
            lpo_day = self._history().economics(as_of_month)["ppc_lp_lpo_usd_per_day"]
            result = evaluate_cut_line(
                scope_items=list(state.scope_items.values()),
                clusters_payload=clusters,
                budget_usd=budget_usd,
                budget_mode=budget_mode,
                hours_target=hours_target,
                force_include_ids=force_include_ids,
                force_exclude_ids=force_exclude_ids,
                equipment_adjacency=equipment_adjacency,
                envelopes=self.plant_store.list_envelopes(),
                temporary_repairs=obligations,
                lpo_usd_per_day=lpo_day,
            )
            result["as_of_month"] = as_of_month
            if save_name:
                run_rec = {
                    "as_of_month": as_of_month,
                    "id": f"CLR-{len(state.saved_cut_line_runs) + 1:03d}",
                    "name": save_name,
                    "budget_usd": budget_usd,
                    "budget_mode": result.get("budget_mode", "usd"),
                    "hours_target": result.get("hours_target"),
                    "saved_by": saved_by or "planner",
                    "at": datetime.now(timezone.utc).isoformat(),
                    "feasible": result["feasible"],
                    "shortfall_usd": result["shortfall_usd"],
                    "shortfall_hours": result.get("shortfall_hours", 0),
                    "above_count": result["above_count"],
                    "below_count": result["below_count"],
                    "above_request_ids": list(result.get("above_ids", [])),
                    "below_request_ids": list(result.get("below_ids", [])),
                    "shared_cost_saved_usd": result.get("shared_cost_saved_usd", 0),
                }
                state.saved_cut_line_runs.append(run_rec)
                self._push_scope_to_graph_store(state)
            return result

    def list_cut_line_runs(self, exercise_id: str) -> list[dict[str, Any]]:
        state = self._get_state(exercise_id)
        return copy.deepcopy(state.saved_cut_line_runs)

    def debrief_report(self, exercise_id: str, as_of_month: str = "T-0") -> dict[str, Any]:
        """Build complete Phase 8 debrief report (docs/interactive-planning.md section 3.8)."""
        state = self._get_state(exercise_id)
        baseline = self.baseline_summary(exercise_id)
        kpis = self.kpis_summary(exercise_id, as_of_month)
        matching = self.matching_summary(exercise_id)
        clusters = self.clusters_and_duplicates(exercise_id)
        val_panel = self.value_panel(exercise_id, as_of_month)

        history: dict[str, Any] = {}
        if self.impactweb_client is not None:
            try:
                history = self.impactweb_client.get_exercise_history(exercise_id)
            except Exception:
                history = {}

        # 1. Match rate over time (ensure current snapshot is represented; 0 active items -> "n/a")
        rate_series = copy.deepcopy(state.match_rate_history)
        cur_step = str(history.get("clock_step") or state.exercise_meta.get("clock_step") or "candidate_list")
        active_now = state.active_planning_items()
        _record_match_rate(rate_series, active_now, cur_step, state.last_synced_at or datetime.now(timezone.utc).isoformat())

        # 2. Shared costs: bundled vs missed against planted key (seeded/partial) or final-list reference (blank)
        starting_fixture = str(history.get("starting_fixture") or state.exercise_meta.get("starting_fixture") or "seeded")
        all_detected = clusters["isolation_clusters"] + clusters["scaffold_clusters"] + clusters["access_clusters"]
        active_accepted_ids = {it["request_id"] for it in active_now}
        bundled_clusters: list[dict[str, Any]] = []
        missed_clusters: list[dict[str, Any]] = []
        if starting_fixture in {"seeded", "partial"}:
            from twin.clusters import (
                access_shared_hours,
                isolation_shared_hours,
                load_craft_rates,
                scaffold_shared_hours,
            )

            cd_path = self.scenario_dir / "clusters-and-duplicates.json"
            planted = json.loads(cd_path.read_text(encoding="utf-8")) if cd_path.is_file() else {}
            plot_doc = json.loads((self.scenario_dir / "plot-plan.json").read_text(encoding="utf-8"))
            eq_doc = json.loads(resolve_equipment_master_path(self.scenario_dir).read_text(encoding="utf-8"))
            env_doc = json.loads((self.scenario_dir / "isolation-envelopes.json").read_text(encoding="utf-8"))
            pos_by_tag = {str(e["tag"]): e for e in plot_doc.get("equipment", [])}
            eq_by_tag = {str(e["tag"]): e for e in eq_doc.get("major_equipment", [])}
            env_by_id = {str(e["id"]): e for e in env_doc.get("envelopes", [])}
            craft_rates = load_craft_rates(self.scenario_dir)
            answer_clusters = (
                planted.get("isolation_clusters", [])
                + planted.get("scaffold_clusters", [])
                + planted.get("access_clusters", [])
            )
            detected_by_id = {c["id"]: c for c in all_detected}
            detected_by_sig = {
                (str(c.get("type", "")), frozenset(c.get("equipment_tags", []))): c for c in all_detected
            }
            credited_det_ids: set[str] = set()
            for ac in answer_clusters:
                ctype = str(ac.get("type", ""))
                etags = [str(t) for t in ac.get("equipment_tags", [])]
                etags_set = frozenset(etags)
                sig = (ctype, etags_set)
                det = detected_by_sig.get(sig) or detected_by_id.get(ac["id"])
                if det is None:
                    superset_matches = [
                        c
                        for c in all_detected
                        if str(c.get("type", "")) == ctype
                        and etags_set.issubset(frozenset(c.get("equipment_tags", [])))
                    ]
                    if superset_matches:
                        superset_matches.sort(key=lambda c: (len(c.get("equipment_tags", [])), str(c.get("id", ""))))
                        det = superset_matches[0]
                if det and len(det.get("request_ids", [])) >= 2:
                    det_id = str(det["id"])
                    if det_id not in credited_det_ids:
                        credited_det_ids.add(det_id)
                        bundled_clusters.append(det)
                else:
                    if ctype == "scaffold":
                        m_hrs = scaffold_shared_hours(etags, pos_by_tag, eq_by_tag)
                        m_cost = m_hrs * craft_rates["scaffolder"]
                    elif ctype == "access":
                        m_hrs = access_shared_hours(etags, eq_by_tag)
                        m_cost = m_hrs * craft_rates["crane_rigging"]
                    elif ctype == "isolation" and ac.get("id") in env_by_id:
                        m_hrs = isolation_shared_hours(env_by_id[ac["id"]])
                        m_cost = m_hrs * craft_rates["pipefitter"]
                    else:
                        m_hrs = int(ac.get("shared_hours", 0))
                        m_cost = int(ac.get("shared_cost_usd", 0))
                    missed_clusters.append(
                        {
                            "id": ac["id"],
                            "name": ac.get("name", ac["id"]),
                            "shared_hours": m_hrs,
                            "shared_cost_usd": m_cost,
                            "reason": "Fewer than 2 active matched jobs remained bundled in this cluster",
                        }
                    )
            key_source = "planted_answer_key"
        else:
            for det in all_detected:
                kept = [rid for rid in det.get("request_ids", []) if rid in active_accepted_ids]
                if len(kept) >= 2:
                    bundled_clusters.append(det)
                else:
                    missed_clusters.append(
                        {
                            "id": det["id"],
                            "name": det.get("name", det["id"]),
                            "shared_hours": int(det.get("shared_hours", 0)),
                            "shared_cost_usd": int(det.get("shared_cost_usd", 0)),
                            "reason": "Co-located cluster not retained with 2+ jobs",
                        }
                    )
            key_source = "computed_final_list_reference"

        # 3. Cut line options vs actual DRB decisions
        drb_final_by_req: dict[str, str] = {}
        for d in history.get("decisions", []):
            if d.get("stage") == "drb" and d.get("kind") == "final":
                drb_final_by_req[str(d["request_id"])] = str(d["decision"])
        cut_line_vs_drb: list[dict[str, Any]] = []
        for run in state.saved_cut_line_runs:
            above_set = set(run.get("above_request_ids", []))
            below_set = set(run.get("below_request_ids", []))
            drb_accepted = {rid for rid, dec in drb_final_by_req.items() if dec == "accept"}
            drb_cut = {rid for rid, dec in drb_final_by_req.items() if dec in {"reject", "defer", "screen_out", "remove"}}
            cut_line_vs_drb.append(
                {
                    "id": run.get("id", run["name"]),
                    "name": run["name"],
                    "budget_usd": run["budget_usd"],
                    "budget_mode": run.get("budget_mode", "usd"),
                    "hours_target": run.get("hours_target"),
                    "saved_by": run.get("saved_by", ""),
                    "at": run.get("at", ""),
                    "feasible": run.get("feasible", True),
                    "shortfall_usd": run.get("shortfall_usd", 0),
                    "shortfall_hours": run.get("shortfall_hours", 0),
                    "above_count": run.get("above_count", len(above_set)),
                    "below_count": run.get("below_count", len(below_set)),
                    "drb_accepted_total": len(drb_accepted),
                    "matched_above_and_accepted": len(above_set & drb_accepted),
                    "accepted_from_below_line": sorted(below_set & drb_accepted),
                    "cut_from_above_line": sorted(above_set & drb_cut),
                }
            )

        # 4. Growth after freeze (mandatory vs discretionary, pending/rejected, material >= 10%)
        frozen_hours_by_req = {bi["request_id"]: int(bi.get("estimate_hours", 0)) for bi in state.baseline_items}
        cum_delta_by_req: dict[str, int] = defaultdict(int)
        for ev in state.change_events.values():
            rid = ev.get("request_id")
            if rid:
                cum_delta_by_req[str(rid)] += int(ev.get("hours_delta", 0))
        material_changes: list[dict[str, Any]] = []
        for rid, delta in sorted(cum_delta_by_req.items()):
            base_h = frozen_hours_by_req.get(rid, 0)
            if base_h > 0 and abs(delta) * 10 >= base_h:
                material_changes.append(
                    {
                        "request_id": rid,
                        "frozen_hours": base_h,
                        "cumulative_hours_delta": delta,
                        "pct_of_frozen_hours": round((abs(delta) / base_h) * 100.0, 1),
                    }
                )
            elif base_h == 0 and delta > 0:
                material_changes.append(
                    {
                        "request_id": rid,
                        "frozen_hours": 0,
                        "cumulative_hours_delta": delta,
                        "pct_of_frozen_hours": 100.0,
                    }
                )

        # 5. Chronological decision timeline with actor and timestamp
        timeline: list[dict[str, Any]] = []
        user_names = history.get("user_names", {})
        for ev in history.get("feed", []):
            et = ev.get("entity_type")
            act = ev.get("action")
            pl = ev.get("payload") or {}
            if et == "clock":
                by_id = str(pl.get("by", "facilitator"))
                timeline.append(
                    {
                        "at": ev["created_at"],
                        "kind": "clock",
                        "actor": user_names.get(by_id, by_id),
                        "summary": f"Clock moved from {pl.get('from_step')} to {pl.get('to_step')}",
                    }
                )
            elif et == "inject":
                by_id = str(pl.get("by", "facilitator"))
                timeline.append(
                    {
                        "at": ev["created_at"],
                        "kind": "inject",
                        "actor": user_names.get(by_id, by_id),
                        "summary": f"Inject {pl.get('inject_id')} applied in {pl.get('phase')}: {pl.get('title', '')}",
                    }
                )
            elif et == "freeze":
                frz_meta = history.get("freeze") or {}
                timeline.append(
                    {
                        "at": ev["created_at"],
                        "kind": "freeze",
                        "actor": frz_meta.get("frozen_by", "TA manager"),
                        "summary": f"Frozen list {pl.get('freeze_id')} captured {pl.get('item_count', 0)} DRB-accepted items",
                    }
                )
        for d in history.get("decisions", []):
            timeline.append(
                {
                    "at": d["decided_at"],
                    "kind": f"{d['stage']}_{d['kind']}",
                    "actor": d["decided_by"],
                    "summary": f"{d['request_id']} (v{d['request_version']}): {d['stage']} {d['kind']} = {d['decision']}",
                }
            )
        for cr in state.all_change_requests:
            if cr.get("status") in {"approved", "rejected"}:
                dec_by = str(cr.get("decided_by") or "TA manager")
                timeline.append(
                    {
                        "at": cr.get("decided_at") or cr.get("created_at") or "",
                        "kind": f"change_request_{cr['status']}",
                        "actor": user_names.get(dec_by, dec_by),
                        "summary": f"{cr['id']} ({cr['change_type']}, {cr['hours_delta']:+d} h) {cr['status']} by {user_names.get(dec_by, dec_by)}",
                    }
                )
        timeline.sort(key=lambda row: row.get("at", ""))

        # 6. Facilitator talking points grounded in actual exercise data
        talking_points: list[str] = [
            "Which duplicate or overlapping work requests got past the challenge review, and why?",
            "Which post-freeze additions could have been caught during inspection or operations scoping before freeze?",
        ]
        if baseline["frozen"] and not baseline["ready_for_use"]:
            talking_points.append(
                f"The list froze below the {int(self.match_rate_gate * 100)}% equipment match gate "
                f"({round((baseline['frozen_match_rate'] or 0.0) * 100, 1)}%). Which unresolved tags need field verification?"
            )
        if missed_clusters:
            talking_points.append(
                f"{len(missed_clusters)} shared-setup cluster(s) were not bundled cleanly. What stopped teams from combining scaffold or isolation boundaries?"
            )
        if kpis["discretionary_growth_hours"] > 0:
            talking_points.append(
                f"{kpis['discretionary_growth_hours']} discretionary hours were approved after freeze. Could those have waited for the next turnaround?"
            )

        return {
            "exercise_id": exercise_id,
            "mode": history.get("mode") or state.exercise_meta.get("mode", "demo"),
            "starting_fixture": starting_fixture,
            "clock_step": cur_step,
            "epoch": state.epoch,
            "frozen": baseline["frozen"],
            "ready_for_use": baseline["ready_for_use"],
            "match_rate_over_time": rate_series,
            "current_match_rate": matching["match_rate"],
            "shared_costs": {
                "answer_key_source": key_source,
                "bundled_clusters": bundled_clusters,
                "missed_clusters": missed_clusters,
                "bundled_hours": sum(int(c.get("shared_hours", 0)) for c in bundled_clusters),
                "missed_hours": sum(int(c.get("shared_hours", 0)) for c in missed_clusters),
                "shared_cost_saved_usd": sum(int(c.get("shared_cost_usd", 0)) for c in bundled_clusters),
            },
            "cut_line_vs_drb": cut_line_vs_drb,
            "growth_after_freeze": {
                "baseline_hours": baseline["baseline_hours"],
                "approved_growth_hours": kpis["growth_hours"],
                "approved_growth_cost_usd": kpis["growth_cost_usd"],
                "mandatory_growth_hours": kpis["mandatory_growth_hours"],
                "discretionary_growth_hours": kpis["discretionary_growth_hours"],
                "pending_count": kpis["pending_count"],
                "rejected_count": kpis["rejected_count"],
                "material_changes": material_changes,
            },
            "decision_timeline": timeline,
            "talking_points": talking_points,
            "value_assumptions": val_panel,
        }

    def _classify_frozen_outcome(self, match_snap: dict[str, Any] | None) -> str:
        """One of four frozen outcomes (docs/verification.md section 2): matched, unresolved, unit_general, incompatible."""
        if match_snap is None:
            return "unresolved"
        if match_snap.get("match_status") == "accepted" and match_snap.get("resolved_tag"):
            return "matched"
        findings = match_snap.get("findings") or ((match_snap.get("mapping_trace") or {}).get("findings") or [])
        if any(f.get("kind") in {"incompatible_class", "wrong_unit", "retired_tag"} for f in findings):
            return "incompatible"
        if match_snap.get("work_type_label") == "GeneralCleanup":
            return "unit_general"
        return "unresolved"

    def baseline_summary(self, exercise_id: str) -> dict[str, Any]:
        state = self._get_state(exercise_id)
        frozen = state.baseline_freeze_id is not None
        baseline_items = state.baseline_items
        total = len(baseline_items)
        matched = 0
        outcome_counts: dict[str, int] = {"matched": 0, "unresolved": 0, "unit_general": 0, "incompatible": 0}
        enriched_items: list[dict[str, Any]] = []
        for bi in baseline_items:
            rid = bi["request_id"]
            bver = int(bi.get("request_version", 1))
            # Always evaluate readiness strictly against the frozen request_version snapshot,
            # never against a later post-freeze version of the request.
            snap = state.match_by_version.get(f"{rid}@v{bver}")
            outcome = self._classify_frozen_outcome(snap)
            outcome_counts[outcome] += 1
            if outcome == "matched":
                matched += 1
            enriched_items.append(
                {
                    "request_id": rid,
                    "request_version": bver,
                    "title": bi.get("title", ""),
                    "area": bi.get("area", ""),
                    "source_group": bi.get("source_group", ""),
                    "estimate_hours": int(bi.get("estimate_hours", 0)),
                    "estimate_cost_usd": int(bi.get("estimate_cost_usd", 0)),
                    "resolved_tag": snap.get("resolved_tag") if snap else None,
                    "outcome": outcome,
                }
            )

        frozen_rate = round(matched / total, 4) if total > 0 else None
        ready_for_use = bool(frozen and frozen_rate is not None and frozen_rate >= self.match_rate_gate)
        baseline_hours = sum(int(bi.get("estimate_hours", 0)) for bi in baseline_items)
        baseline_cost = sum(int(bi.get("estimate_cost_usd", 0)) for bi in baseline_items)

        return {
            "exercise_id": exercise_id,
            "event_id": str(self._scenario_config.get("event_id", "TAR-5A-2028")),
            "frozen": frozen,
            "freeze_id": state.baseline_freeze_id,
            "frozen_at": state.baseline_frozen_at,
            "list_version": state.baseline_list_version,
            "baseline_item_count": total,
            "baseline_hours": baseline_hours,
            "baseline_cost_usd": baseline_cost,
            "frozen_matched_count": matched,
            "frozen_match_rate": frozen_rate,
            "gate_threshold": self.match_rate_gate,
            "ready_for_use": ready_for_use,
            "outcome_counts": outcome_counts,
            "items": enriched_items,
            # Release-one scope rule: 4.1 and 4.2 stay schema slots only, null with no features.
            "reserved_slots": {
                "work_packages_4_1": {
                    "status": "schema_slot_only",
                    "work_packages": None,
                    "standards": None,
                    "materials": None,
                    "redlines": None,
                },
                "execution_plan_4_2": {
                    "status": "schema_slot_only",
                    "activities": None,
                    "logistics_objects": None,
                    "permits": None,
                },
            },
        }

    def kpis_summary(self, exercise_id: str, as_of_month: str = "T-0") -> dict[str, Any]:
        state = self._get_state(exercise_id)
        baseline = self.baseline_summary(exercise_id)
        matching = self.matching_summary(exercise_id)
        clusters = self.clusters_and_duplicates(exercise_id)

        # Refresh live exercise_meta if IMPACT Web is connected so twin_write_through reflects current switch
        ex_meta = dict(state.exercise_meta)
        if self.impactweb_client is not None:
            try:
                ex_meta = self.impactweb_client.get_exercise(exercise_id)
                state.exercise_meta = ex_meta
            except Exception:
                pass

        events = list(state.change_events.values())
        growth_hours = sum(int(ev["hours_delta"]) for ev in events)
        growth_cost = sum(int(ev["cost_delta_usd"]) for ev in events)
        mandatory_hours = sum(int(ev["hours_delta"]) for ev in events if ev.get("mandatory"))
        discretionary_hours = sum(int(ev["hours_delta"]) for ev in events if not ev.get("mandatory"))
        adds_approved = sum(1 for ev in events if ev.get("type") == "add")
        deletes_approved = sum(1 for ev in events if ev.get("type") == "delete")
        changes_approved = sum(1 for ev in events if ev.get("type") == "change")

        all_crs = state.all_change_requests
        pending_count = sum(1 for c in all_crs if c.get("status") == "pending")
        rejected_count = sum(1 for c in all_crs if c.get("status") == "rejected")

        baseline_hours = baseline["baseline_hours"]
        growth_pct = (round((growth_hours / baseline_hours) * 100.0, 2)
                      if baseline["frozen"] and baseline_hours > 0 else None)

        all_cl = clusters["isolation_clusters"] + clusters["scaffold_clusters"] + clusters["access_clusters"]
        hours_bundled = sum(int(c["shared_hours"]) for c in all_cl)
        duplicate_hours = sum(int(p["overlap_hours"]) for p in clusters["duplicate_pairs"])

        # --- Six 3.1 best-practice rollups ---
        active_items = state.active_planning_items()
        lpo_econ = self._history().economics(as_of_month)
        ppc_lp_lpo = lpo_econ["ppc_lp_lpo_usd_per_day"]
        workshop = workshop_value(self._scenario_config)
        ap_bench = self._scenario_config.get("ap_networks_benchmarks") or {}
        ap_avg = float(ap_bench.get("industry_avg_scope_growth_pct", 19.0))
        ap_top = float(ap_bench.get("top_quartile_scope_growth_pct", 7.0))
        # The workshop references have no comparable peer population or observation window.
        scope_growth_benchmark = {
            "growth_pct": growth_pct,
            "ap_networks_avg_pct": ap_avg,
            "top_quartile_pct": ap_top,
            "quartile_band": None,
            "comparison_status": "requires_freeze" if growth_pct is None else "no_comparable_period",
            **lpo_econ,
            "workshop_default_lpo_usd_per_day": workshop.cents_per_day // 100,
            "workshop_default_lpo_provenance": workshop.provenance,
        }

        # Enhancement #2: API 580/581 RBSR + API 571 damage mechanisms + NII deferral candidates
        rbi_counts: dict[str, int] = defaultdict(int)
        dmg_counts: dict[str, int] = defaultdict(int)
        inspection, assessed = _inspection_review(active_items, self._history(), as_of_month)
        nii_candidates: list[dict[str, Any]] = []
        for it in active_items:
            tier = str(it.get("rbi_tier") or "medium")
            rbi_counts[tier] += 1
            dm = str(it.get("damage_mechanism") or "").strip()
            if dm and dm.lower() != "none":
                dmg_counts[dm] += 1
            if it["request_id"] in inspection:
                nii_candidates.append(
                    {
                        "value_basis": inspection[it["request_id"]],
                        "request_id": it["request_id"],
                        "tag": it.get("resolved_tag") or (it.get("proposal") or {}).get("tag") or it.get("equipment_text"),
                        "title": it["title"],
                        "estimate_hours": int(it["estimate_hours"]),
                        "estimate_cost_usd": int(it["estimate_cost_usd"]),
                        "damage_mechanism": dm,
                    }
                )
        rbi_and_nii_summary = {
            "rbi_tier_counts": dict(rbi_counts),
            "top_damage_mechanisms": [
                {"mechanism": m, "count": c}
                for m, c in sorted(dmg_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
            ],
            "nii_candidate_count": len(nii_candidates) if assessed else None,
            "nii_deferral_hours": sum(c["estimate_hours"] for c in nii_candidates) if assessed else None,
            "nii_deferral_cost_usd": sum(c["estimate_cost_usd"] for c in nii_candidates) if assessed else None,
            "nii_candidates": nii_candidates,
        }

        # Enhancement #3: Critical-path protection & One-In, One-Out late-scope offset suggestions
        cp_items = [
            {
                "request_id": it["request_id"],
                "tag": it.get("resolved_tag") or (it.get("proposal") or {}).get("tag") or it.get("equipment_text"),
                "title": it["title"],
                "estimate_hours": int(it["estimate_hours"]),
                "estimate_cost_usd": int(it["estimate_cost_usd"]),
                "status": it["status"],
            }
            for it in active_items
            if it.get("critical_path")
        ]
        critical_path_summary = {
            "driver_path": "R-5101 / R-5102 catalyst unload, screen, and dense-load reload",
            "item_count": len(cp_items),
            "total_hours": sum(c["estimate_hours"] for c in cp_items),
            "lpo_usd_per_day": ppc_lp_lpo,
            "items": cp_items,
        }

        # Enhancement #4: T-18 capital tie-in IFC gate status
        capital_tie_ins = [
            {
                "request_id": it["request_id"],
                "tag": it.get("resolved_tag") or (it.get("proposal") or {}).get("tag") or it.get("equipment_text"),
                "title": it["title"],
                "ifc_gate_status": it.get("ifc_gate_status", "ifc_verified"),
                "estimate_hours": int(it["estimate_hours"]),
                "estimate_cost_usd": int(it["estimate_cost_usd"]),
            }
            for it in active_items
            if it.get("driver") == "capital"
            or it.get("ifc_gate_status") in {"ifc_verified", "verified", "missing_ifc_warning", "missing_ifc"}
        ]

        # Enhancement #5: 2025 Phase 7 Lookback temporary repairs coverage
        try:
            obligations = self.repair_obligations(as_of_month)
        except EvidenceUnavailable:
            obligations = None
        open_lookback_trs = [tr for tr in (obligations or []) if not tr["closed"]]
        active_request_ids = {it["request_id"] for it in active_items}
        lookback_uncovered = [tr["repair_id"] for tr in open_lookback_trs if tr["request_id"] not in active_request_ids]

        # Enhancement #6: Pre-freeze Cold Eyes 5-gate readiness checklist + prior TAR-5A-2025 hours comparison
        online_active = [
            {"request_id": it["request_id"], "title": it["title"], "tag": it.get("resolved_tag") or it.get("equipment_text")}
            for it in active_items
            if not it.get("requires_downtime", True)
        ]
        missing_ifc_items = [c for c in capital_tie_ins if c["ifc_gate_status"] not in {"ifc_verified", "verified"}]
        dup_count = len(clusters["duplicate_pairs"])
        bundles_reviewed = clusters["confirmed_bundle_count"] + clusters["rejected_bundle_count"]
        total_bundles = clusters["total_bundle_count"]

        cold_eyes_gates = [
            {
                "id": "tag_match_95",
                "label": "Equipment tag match rate >= 95%",
                "passed": bool(matching["gate_passed"]),
                "actual": (f"{matching['match_rate']:.1%} ({matching['accepted_count']}/{matching['total_active']})"
                           if matching["match_rate"] is not None else "No active requests"),
                "detail": "At least 95% of active work requests must resolve to an active Unit 5A CMMS/DEXPI tag before freeze.",
            },
            {
                "id": "downtime_test",
                "label": "100% Downtime Test (no online-executable scope)",
                "passed": len(online_active) == 0,
                "actual": f"{len(active_items) - len(online_active)}/{len(active_items)} require shutdown ({len(online_active)} online-executable)",
                "detail": (
                    "All active scope requires unit downtime."
                    if not online_active
                    else "Screen out online-executable jobs: " + ", ".join(f"{o['request_id']} ({o['tag']})" for o in online_active[:4])
                ),
                "flagged_request_ids": [o["request_id"] for o in online_active],
            },
            {
                "id": "lookback_repairs_locked",
                "label": "Open 2025 repairs have designated work in scope",
                "passed": obligations is not None and not lookback_uncovered,
                "actual": (
                    "Register unavailable" if obligations is None
                    else f"{len(open_lookback_trs) - len(lookback_uncovered)}/{len(open_lookback_trs)} temporary repairs covered"
                ),
                "detail": (
                    "Check access to the repair register before review." if obligations is None
                    else "Missing designated work for " + ", ".join(lookback_uncovered) if lookback_uncovered
                    else "All open repairs have designated requests. Closure still needs inspection evidence."
                ),
            },
            {
                "id": "capital_ifc_verified",
                "label": "100% T-18 capital tie-ins IFC-verified",
                "passed": len(missing_ifc_items) == 0,
                "actual": f"{len(capital_tie_ins) - len(missing_ifc_items)}/{len(capital_tie_ins)} IFC verified",
                "detail": (
                    "All capital tie-in work requests have Issued-for-Construction drawings."
                    if not missing_ifc_items
                    else "Missing T-18 IFC drawings on: " + ", ".join(f"{c['request_id']} ({c['tag']})" for c in missing_ifc_items)
                ),
                "flagged_request_ids": [c["request_id"] for c in missing_ifc_items],
            },
            {
                "id": "duplicates_and_bundles",
                "label": "0 unresolved duplicates and bundles reviewed",
                "passed": dup_count == 0 and (total_bundles == 0 or bundles_reviewed >= total_bundles),
                "actual": f"{dup_count} duplicate pairs, {bundles_reviewed}/{total_bundles} bundles reviewed",
                "detail": "Confirm or reject candidate shared-setup bundles and resolve cross-discipline duplicates before DRB sign-off.",
            },
        ]
        cold_eyes_checklist = {
            "passed_count": sum(1 for g in cold_eyes_gates if g["passed"]),
            "total_gates": len(cold_eyes_gates),
            "ready_for_cold_eyes": all(g["passed"] for g in cold_eyes_gates),
            "gates": cold_eyes_gates,
        }

        current_2028_hours = sum(int(it.get("estimate_hours", 0)) for it in active_items)
        prior_2025_hours = sum(int(it.get("prior_tar_2025_hours") or 0) for it in active_items)
        delta_2025_hours = current_2028_hours - prior_2025_hours
        delta_2025_pct = round((delta_2025_hours / prior_2025_hours) * 100.0, 1) if prior_2025_hours > 0 else 0.0
        prior_tar_2025_comparison = {
            "prior_event_id": str(self._scenario_config.get("prior_event_id", "TAR-5A-2025")),
            "current_event_id": str(self._scenario_config.get("event_id", "TAR-5A-2028")),
            "prior_2025_hours": prior_2025_hours,
            "current_2028_hours": current_2028_hours,
            "delta_hours": delta_2025_hours,
            "delta_pct": delta_2025_pct,
        }

        return {
            "exercise_id": exercise_id,
            "as_of_month": as_of_month,
            "frozen": baseline["frozen"],
            "freeze_id": baseline["freeze_id"],
            "ready_for_use": baseline["ready_for_use"],
            "twin_write_through": bool(ex_meta.get("twin_write_through", False)),
            "baseline_hours": baseline_hours,
            "baseline_item_count": baseline["baseline_item_count"],
            "growth_hours": growth_hours,
            "growth_cost_usd": growth_cost,
            "growth_pct_of_baseline": growth_pct,
            "mandatory_growth_hours": mandatory_hours,
            "discretionary_growth_hours": discretionary_hours,
            "adds_approved": adds_approved,
            "deletes_approved": deletes_approved,
            "changes_approved": changes_approved,
            "pending_count": pending_count,
            "rejected_count": rejected_count,
            "change_events": events,
            "all_change_requests": all_crs,
            "tag_match_rate": matching["match_rate"],
            "confirmed_match_count": matching["accepted_count"],
            "unresolved_match_count": matching["needs_review_count"] + matching["rejected_count"],
            "total_active_items": matching["total_active"],
            "hours_bundled": hours_bundled,
            "confirmed_shared_hours_saved": clusters["confirmed_shared_hours_saved"],
            "confirmed_shared_cost_saved_usd": clusters["confirmed_shared_cost_saved_usd"],
            "confirmed_bundle_count": clusters["confirmed_bundle_count"],
            "rejected_bundle_count": clusters["rejected_bundle_count"],
            "total_bundle_count": clusters["total_bundle_count"],
            "duplicate_hours_flagged": duplicate_hours,
            "duplicate_pair_count": len(clusters["duplicate_pairs"]),
            "scope_growth_benchmark": scope_growth_benchmark,
            "rbi_and_nii_summary": rbi_and_nii_summary,
            "critical_path_summary": critical_path_summary,
            "one_in_one_out_offsets": _offset_candidates(active_items, inspection),
            "capital_tie_ins": capital_tie_ins,
            "cold_eyes_checklist": cold_eyes_checklist,
            "prior_tar_2025_comparison": prior_tar_2025_comparison,
            "last_synced_at": state.last_synced_at,
        }

    def value_panel(self, exercise_id: str, as_of_month: str = "T-0") -> dict[str, Any]:
        """Focus-area brief defaults for 3.1, explicitly labeled as unvalidated assumptions (docs/scenario-spec.md section 6)."""
        kpis = self.kpis_summary(exercise_id, as_of_month)
        levers = [
            {
                "lever": "Shared costs bundled",
                "default_usd": 1_130_000,
                "display_amount": "$1.13M",
                "unvalidated_assumption": True,
                "basis": "Focus-area brief 3.1 default assumption",
            },
            {
                "lever": "Scope removed or avoided",
                "default_usd": 750_000,
                "display_amount": "$0.75M",
                "unvalidated_assumption": True,
                "basis": "Focus-area brief 3.1 default assumption",
            },
            {
                "lever": "Duration (0.3 days)",
                "default_usd": 600_000,
                "display_amount": "$0.60M",
                "unvalidated_assumption": True,
                "basis": "Focus-area brief 3.1 default assumption",
            },
            {
                "lever": "Planning hours saved (250 hours)",
                "default_usd": 40_000,
                "display_amount": "$0.04M",
                "unvalidated_assumption": True,
                "basis": "Focus-area brief 3.1 default assumption",
            },
        ]
        basis = self._history().process_basis(as_of_month)
        lpo_econ = basis.pop("lpo_economics")
        workshop = workshop_value(self._scenario_config)
        workshop_lpo = workshop.cents_per_day // 100
        return {
            **basis,
            "exercise_id": exercise_id,
            "unvalidated_assumption": True,
            "assumption_notice": (
                "The four workshop figures are unvalidated assumptions. The LP outage estimate and the measured "
                "demo counts are shown separately."
            ),
            "levers": levers,
            "total_default_usd": sum(lv["default_usd"] for lv in levers),
            "total_display": "about $2.5M",
            "ppc_lp_economics": {
                **lpo_econ,
                "workshop_default_lpo_usd_per_day": workshop_lpo,
                "workshop_default_lpo_provenance": workshop.provenance,
                "duration_0_3_day_ppc_usd": duration_example(lpo_econ["ppc_lp_lpo_cents_per_day"]),
                "duration_0_3_day_workshop_usd": duration_example(workshop.cents_per_day),
            },
            "battery_limits": self._scenario_config.get("battery_limits") or {},
            "measured_in_demo": {
                "hours_bundled": kpis["hours_bundled"],
                "duplicate_pair_count": kpis["duplicate_pair_count"],
                "duplicate_hours_flagged": kpis["duplicate_hours_flagged"],
                "baseline_hours": kpis["baseline_hours"],
                "post_freeze_growth_hours": kpis["growth_hours"],
                "tag_match_rate": kpis["tag_match_rate"],
            },
        }

    def change_request_prefill(self, exercise_id: str, tag: str, as_of_month: str = "T-0") -> dict[str, Any]:
        """Build plain-text prefill evidence for raising a post-freeze change request from the Twin."""
        state = self._get_state(exercise_id)
        ex_meta = dict(state.exercise_meta)
        if self.impactweb_client is not None:
            try:
                ex_meta = self.impactweb_client.get_exercise(exercise_id)
                state.exercise_meta = ex_meta
            except Exception:
                pass

        eq = self.plant_store.get_equipment(tag)
        if eq is None:
            raise KeyError(f"Equipment {tag} not found in Unit 5A plant graph")

        active_items = state.active_planning_items()
        matching_jobs = [it for it in active_items if it.get("resolved_tag") == tag]
        clusters = self.clusters_and_duplicates(exercise_id)
        shared_scaffolds = [c["id"] for c in clusters["scaffold_clusters"] if tag in c["equipment_tags"]]
        shared_access = [c["id"] for c in clusters["access_clusters"] if tag in c["equipment_tags"]]
        shared_envelopes = list(eq.get("envelopes", []))

        # The original workshop provides exactly one illustrative change. A match
        # to equipment does not show that a job is scheduled or a setup is open.
        late_path = self.scenario_dir / "late-scope.json"
        example = {}
        if exercise_id == "EX-DEMO" and tag == "C-5101" and late_path.is_file():
            row = json.loads(late_path.read_text(encoding="utf-8")).get("live_walkthrough_add") or {}
            tray_work = any(j.get("match_status") == "accepted" and j.get("work_type_label") == "TrayInspection"
                            for j in matching_jobs)
            if tray_work and row.get("equipment_tag") == tag and row.get("envelope_id") in shared_envelopes:
                example = row
        prefilled_title = example.get("title", f"Post-freeze scope addition on {tag} ({eq['description']})")
        prefilled_reason = f"Workshop assumption only. {example['reason']}" if example else ""

        is_critical_path = tag in {"R-5101", "R-5102"} or any(j.get("critical_path") for j in matching_jobs)
        inspection, _ = _inspection_review(active_items, self._history(), as_of_month)
        ppc_lp_lpo = self._history().economics(as_of_month)["ppc_lp_lpo_usd_per_day"]

        return {
            "exercise_id": exercise_id,
            "equipment_tag": tag,
            "equipment_description": eq["description"],
            "area": eq["area"],
            "sheet": eq["sheet"],
            "frozen": bool(ex_meta.get("frozen", state.baseline_freeze_id is not None)),
            "twin_write_through": bool(ex_meta.get("twin_write_through", False)),
            "matched_request_count": len(matching_jobs),
            "matched_requests": [{"request_id": j["request_id"], "title": j["title"]} for j in matching_jobs[:8]],
            "shared_envelopes": shared_envelopes,
            "shared_scaffolds": shared_scaffolds,
            "shared_access": shared_access,
            "shared_setup_hours_saved": None,
            "setup_hours_assumption": example.get("shared_setup_hours_saved"),
            "is_critical_path": is_critical_path,
            "ppc_lp_lpo_usd_per_day": ppc_lp_lpo,
            "as_of_month": as_of_month,
            "one_in_one_out_offsets": _offset_candidates(active_items, inspection)[:5],
            "prefilled_title": prefilled_title,
            "prefilled_equipment_text": f"{tag} {eq['description']}",
            "prefilled_reason": prefilled_reason,
            "default_hours_delta": example.get("hours_delta"),
            "default_cost_delta_usd": example.get("cost_delta_usd"),
            "default_source_group": "operations",
            "default_driver": "operations",
        }

    def reset_exercise_scope(self, exercise_id: str) -> dict[str, Any]:
        """Rewind and clear Twin synced scope for exercise_id so restore can replay cleanly from seq 0."""
        with self._locks[exercise_id]:
            fresh = ExerciseSyncState(exercise_id)
            self._states[exercise_id] = fresh
            if hasattr(self.plant_store, "set_scope_graph"):
                self.plant_store.set_scope_graph(
                    exercise_id,
                    [],
                    [],
                    sync_snapshot=self._serialize_state(fresh),
                )
            return {"exercise_id": exercise_id, "cursor_seq": 0, "reset": True}

    def purge_exercise(self, exercise_id: str) -> dict[str, Any]:
        """Remove a deleted exercise from in-memory state and Neo4j so backup cutoffs stay aligned with IMPACT Web."""
        with self._locks[exercise_id]:
            existed = exercise_id in self._states
            self._states.pop(exercise_id, None)
            if hasattr(self.plant_store, "purge_exercise"):
                self.plant_store.purge_exercise(exercise_id)
            return {"exercise_id": exercise_id, "purged": True, "existed_in_memory": existed}

    def attach_handback_client(self, cow_client: Any) -> None:
        """Attach ControlOfWorkClient so paired backups include and atomically restore PSSR handback records."""
        self._handback_client = cow_client

    def get_authoritative_approved_scope_ids(self, exercise_id: str) -> set[str]:
        """Read-only lookup of authoritative frozen baseline + approved late-add request IDs (excludes pre-DRB accepted items)."""
        st = self._states.get(exercise_id)
        if st is None:
            return set()
        approved: set[str] = {
            str(bi.get("request_id") or bi.get("id") or "")
            for bi in st.baseline_items
            if bi.get("request_id") or bi.get("id")
        }
        for cr in getattr(st, "all_change_requests", []):
            if str(cr.get("status", "")).lower() != "approved":
                continue
            rid = str(cr.get("request_id") or "")
            ctype = str(cr.get("change_type", "")).lower()
            if ctype == "add" and rid:
                approved.add(rid)
            elif ctype == "delete" and rid:
                approved.discard(rid)
        return approved

    def export_twin_only_backup(self) -> dict[str, Any]:
        """Export twin-only state + per-exercise cursor watermarks (docs/hosting.md section 5)."""
        live_exercise_ids: set[str] | None = None
        if self.impactweb_client is not None:
            wm_resp = self.impactweb_client.get_watermarks()
            raw_cutoffs = wm_resp.get("cutoffs")
            if isinstance(raw_cutoffs, dict):
                live_exercise_ids = {str(k) for k in raw_cutoffs.keys()}
                known_ids = set(self._states.keys())
                if hasattr(self.plant_store, "list_exercise_ids"):
                    known_ids.update(self.plant_store.list_exercise_ids())
                for stale_id in sorted(known_ids - live_exercise_ids):
                    self.purge_exercise(stale_id)

        if live_exercise_ids is not None:
            exercise_ids = sorted(live_exercise_ids)
        else:
            exercise_ids = sorted(set(self._states.keys()) | {"EX-DEMO"})
        cutoffs: dict[str, int] = {}
        exercises: dict[str, dict[str, Any]] = {}
        for ex_id in exercise_ids:
            st = self._get_state(ex_id)
            cutoffs[ex_id] = int(st.cursor_seq)
            exercises[ex_id] = {
                "cursor_seq": int(st.cursor_seq),
                "epoch": int(st.epoch),
                "manual_reviews": copy.deepcopy(st.manual_reviews),
                "saved_cut_line_runs": copy.deepcopy(st.saved_cut_line_runs),
                "match_by_version": copy.deepcopy(st.match_by_version),
                "wave_c_handback": (
                    self._handback_client.export_exercise_state(ex_id)
                    if self._handback_client is not None
                    else {}
                ),
            }
        return {
            "format_version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "cutoffs": cutoffs,
            "exercises": exercises,
        }

    def import_twin_only_backup(self, bundle: dict[str, Any]) -> dict[str, Any]:
        """Restore twin-only state after fail-closed watermark verification held under per-exercise locks."""
        if not isinstance(bundle, dict):
            raise RuntimeError("Backup bundle must be a JSON object")
        bundle_cutoffs = bundle.get("cutoffs")
        exercises_data = bundle.get("exercises")
        if not isinstance(bundle_cutoffs, dict) or not bundle_cutoffs:
            raise RuntimeError("Backup bundle is missing required non-empty 'cutoffs' map")
        if not isinstance(exercises_data, dict) or not exercises_data:
            raise RuntimeError("Backup bundle is missing required non-empty 'exercises' map")

        missing_cutoffs = sorted(set(exercises_data.keys()) - set(bundle_cutoffs.keys()))
        if missing_cutoffs:
            raise RuntimeError(f"Backup exercises omitted from cutoffs map: {', '.join(missing_cutoffs)}")

        live_cutoffs: dict[str, int] | None = None
        if self.impactweb_client is not None:
            try:
                wm_resp = self.impactweb_client.get_watermarks()
                raw_cutoffs = wm_resp.get("cutoffs")
                if not isinstance(raw_cutoffs, dict):
                    raise RuntimeError("IMPACT Web watermarks payload missing cutoffs map")
                live_cutoffs = {str(k): int(v) for k, v in raw_cutoffs.items()}
            except Exception as exc:
                raise RuntimeError(f"Failed to verify IMPACT Web watermarks before restore: {exc}") from exc

        # Pre-validate IMPACT Web cutoffs for every exercise before mutating any exercise state
        for ex_id in sorted(exercises_data.keys()):
            exp_int = int(bundle_cutoffs[ex_id])
            if live_cutoffs is not None:
                if ex_id not in live_cutoffs:
                    raise RuntimeError(f"Exercise {ex_id} not present in IMPACT Web watermarks")
                if live_cutoffs[ex_id] != exp_int:
                    raise RuntimeError(
                        f"Backup cutoff mismatch for {ex_id}: bundle={exp_int}, IMPACT Web={live_cutoffs[ex_id]}"
                    )

        # Acquire ALL per-exercise locks in deterministic order so validation and restore are all-or-nothing
        ordered_ex_ids = sorted(exercises_data.keys())
        restored_exercises: list[str] = []
        with ExitStack() as stack:
            for ex_id in ordered_ex_ids:
                stack.enter_context(self._locks[ex_id])

            # Phase 1: validate EVERY exercise's twin cursor BEFORE mutating any exercise
            states_to_restore: list[tuple[str, ExerciseSyncState, dict[str, Any]]] = []
            for ex_id in ordered_ex_ids:
                exp_int = int(bundle_cutoffs[ex_id])
                st = self._get_state(ex_id)
                if st.cursor_seq != exp_int:
                    raise RuntimeError(
                        f"Backup cutoff mismatch for {ex_id}: bundle={exp_int}, twin cursor={st.cursor_seq}"
                    )
                states_to_restore.append((ex_id, st, exercises_data[ex_id]))

            # Phase 2: all cutoffs verified; now apply every exercise's restored state
            for ex_id, st, payload in states_to_restore:
                st.manual_reviews = copy.deepcopy(payload.get("manual_reviews") or {})
                st.saved_cut_line_runs = copy.deepcopy(payload.get("saved_cut_line_runs") or [])
                if payload.get("match_by_version"):
                    st.match_by_version.update(copy.deepcopy(payload["match_by_version"]))
                for rid, manual in st.manual_reviews.items():
                    item = st.scope_items.get(rid)
                    if item is not None and item.get("equipment_text") == manual.get("equipment_text"):
                        self._apply_manual_decision_to_item(item, manual)
                        st.match_by_version[f"{rid}@v{item['version']}"] = self._match_snapshot(item)
                self._push_scope_to_graph_store(st)
                if self._handback_client is not None and "wave_c_handback" in payload:
                    self._handback_client.import_exercise_state(ex_id, payload.get("wave_c_handback") or {})
                restored_exercises.append(ex_id)

        return {"restored_exercises": restored_exercises, "cutoffs": bundle_cutoffs}
