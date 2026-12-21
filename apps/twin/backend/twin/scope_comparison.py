"""Compare mutually exclusive options on one synchronized list, without changing it."""
from __future__ import annotations

from functools import cache
import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from twin.asset_context import list_temporary_repairs
from twin.clusters import compute_clusters_and_duplicates, in_scope, inactive_mandatory, prepare_cut_line
from twin.observable import EvidenceUnavailable, MONTH_PATTERN

BAY_TAGS = {"E-5101A", "E-5101C"}


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exercise_id: str = "EX-DEMO"
    as_of_month: str = Field(default="T-0", pattern=MONTH_PATTERN)
    preset: Literal["bay", "last_five"] = "bay"
    remove_ids: list[str] | None = Field(default=None, max_length=5)


class InvalidSelection(ValueError):
    pass


def _register(board: dict | None, computed: list[dict] | None = None, groups: list[dict] | None = None) -> dict | None:
    if not board:
        return None
    allocations = board["allocations"]
    return {
        **board, "board_pairs": len(board["duplicates"]), "computed_pairs": len(computed) if computed is not None else None,
        "pair_review": _pairs(board, computed) if computed is not None else None,
        "allocation_hours": sum(row["hours"] for row in allocations),
        "allocation_usd": sum(row["cost_usd"] for row in allocations),
        "estimate_hours": sum(row["shared_hours"] for row in groups) if groups is not None else None,
        "estimate_usd": sum(row["shared_cost_usd"] for row in groups) if groups is not None else None,
        "groups": [{k: g[k] for k in ("id", "type", "area", "name", "equipment_tags", "shared_hours", "shared_cost_usd")}
                   for g in groups or []],
    }


def _pairs(board: dict | None, computed: list[dict]) -> list[dict]:
    # Pair IDs can change when the challenge list is recomputed. Use both request IDs.
    minutes = {tuple(sorted(p["request_ids"])): p for p in board["duplicates"]} if board else {}
    flagged = {tuple(sorted(p["request_ids"])): p for p in computed}
    return [
        {"request_ids": list(key), "in_minutes": key in minutes if board else None,
         "computed": key in flagged, "decision": minutes.get(key, {}).get("decision"),
         "page": minutes.get(key, {}).get("page"), "reason": flagged.get(key, {}).get("reason")}
        for key in sorted(minutes.keys() | flagged.keys())
    ]


def _estimate(basis: dict, snapshot: str, ids: set[str], delta: int) -> dict:
    """Current PPC issue supplies estimates only. A planning decision cannot authorize a benefit."""
    identity = json.dumps([snapshot, sorted(ids), delta])
    return {
        "estimate_key": hashlib.sha256(identity.encode()).hexdigest(),
        "stage": "estimated", "source_id": basis["record_id"], "revision": basis["revision"],
        "estimate_change_usd": delta, "approved_usd": None, "realized_usd": None,
        "basis_description": "Option cost less original cost. Counts each setup once. Deferred work can still cost money.",
        "approval_role": "Finance Controller", "realization_status": "no_comparable_outcome",
        "review_status": ("needs_finance_evidence" if basis.get("financial_approval") is None
                          else "unverified_financial_record"),
    }


def _case(result: dict, original: dict, *, source: dict, snapshot: str, groups: list[dict],
          pairs: list[dict], repairs: list[dict], direct: dict[str, int], is_floor: bool) -> dict:
    before, ids = set(original["above_ids"]), set(result["above_ids"])
    added = [rid for rid in result["above_ids"] if rid not in before]
    removed = sorted(before - ids)
    caps = {row["craft"]: row["event_hours"] for row in source["crafts"]}
    by_craft = result["craft_hours_above"]
    if not by_craft.keys() <= caps.keys():
        raise EvidenceUnavailable("The estimate lacks a craft limit for selected work")
    crafts = {
        name: {"hours": by_craft.get(name, 0), "capacity": cap,
               "delta_hours": by_craft.get(name, 0) - original["craft_hours_above"].get(name, 0),
               "excess_hours": max(0, by_craft.get(name, 0) - cap)}
        for name, cap in caps.items()
    }
    affected = []
    for group in groups:
        members = set(group["request_ids"])
        if members.isdisjoint(removed):
            continue
        affected.append({
            "id": group["id"], "type": group["type"], "name": group["name"],
            "retained_ids": sorted(members & ids & before), "new_ids": sorted(members.intersection(added)),
            "removed_ids": sorted(members.intersection(removed)), "still_needed": bool(members & ids),
            "hours": group["shared_hours"], "cost_usd": group["shared_cost_usd"],
        })
    delta = result["set_delta_cost_usd"]
    return {
        "count": result["above_count"], "included_ids": result["above_ids"],
        "direct_hours": result["direct_hours_above"], "shared_hours": result["shared_setup_hours_clustered"],
        "hours": result["above_total_hours"], "cost_usd": result["above_cost_usd"],
        "shared_usd": result["shared_setup_cost_clustered_usd"], "setup_count": len(result["active_clusters"]),
        "delta_hours": result["set_delta_hours"], "delta_usd": delta,
        "delta_shared_usd": result["shared_setup_cost_clustered_usd"] - original["shared_setup_cost_clustered_usd"],
        "within_budget": result["feasible"], "crafts": crafts,
        "over_capacity_count": sum(row["excess_hours"] > 0 for row in crafts.values()),
        "added_ids": added, "removed_ids": removed, "added_direct_hours": sum(direct[rid] for rid in added),
        "pairs": [p for p in pairs if ids.issuperset(p["request_ids"])],
        "outside_repairs": [r["repair_id"] for r in repairs if not r["closed"] and r["request_id"] not in ids],
        "affected_setups": affected, "outage_change_days": None,
        "value": _estimate(source, snapshot, ids, delta) if ids != before and not is_floor else None,
    }


def compare_scope(payload: ComparisonRequest, *, scenario_dir: Path, records: list[dict],
                  items: list[dict], epoch: int, frozen: bool, budget_usd: int | None = None) -> dict:
    by_kind = {r["kind"]: r for r in records}
    if len(by_kind) != len(records):
        raise EvidenceUnavailable("Ambiguous PPC planning issue")
    board = by_kind.get("board")
    basis = by_kind.get("estimate_basis")
    challenge = by_kind.get("challenge")
    if payload.remove_ids and payload.as_of_month != "T-0":
        raise InvalidSelection("Historical observations cannot apply cuts from the current intake.")
    repairs = list_temporary_repairs(items or None, records=records) if basis else []
    effective_budget = (budget_usd if budget_usd is not None else basis["budget_usd"]) if basis else None
    doc = {
        "exercise_id": payload.exercise_id, "as_of_month": payload.as_of_month,
        "basis": basis, "calendar": by_kind.get("calendar"), "budget_usd": effective_budget,
        "challenge": challenge, "repairs": repairs, "drills": by_kind.get("drills"),
        "inactive_mandatory": [],
        "register": _register(board), "cases": {}, "selected_ids": [], "candidate_ids": [], "candidate_count": 0,
    }
    if not basis:
        return {**doc, "snapshot_status": "no_basis"}
    if payload.as_of_month != "T-0":
        return {**doc, "snapshot_status": "historical"}
    if not items:
        return {**doc, "snapshot_status": "awaiting_sync"}

    doc["inactive_mandatory"] = inactive_mandatory(items)
    active = [i for i in items if in_scope(i)]
    if not active:
        if payload.remove_ids:
            raise InvalidSelection("The selected requests have changed. Reopen the current preview.")
        return {**doc, "snapshot_status": "no_active_scope"}

    # PPC issued an open question only. The Twin cannot interpret a new board
    # decision as an instruction to edit or re-rank the IMPACT Web intake.
    if challenge and challenge.get("decision") is not None:
        if payload.remove_ids:
            raise InvalidSelection("Reconcile the board decision with IMPACT Web before comparing cuts.")
        return {**doc, "snapshot_status": "reconcile_decision"}

    clusters = compute_clusters_and_duplicates(scope_items=active, scenario_dir=scenario_dir)
    groups = clusters["scaffold_clusters"] + clusters["isolation_clusters"] + clusters["access_clusters"]
    register = _register(board, clusters["duplicate_pairs"], groups)
    pairs = register["pair_review"] if register else _pairs(None, clusters["duplicate_pairs"])
    mandatory = {i["request_id"] for i in active if i.get("mandatory")}
    direct = {i["request_id"]: i["estimate_hours"] for i in active}

    evaluate = prepare_cut_line(scope_items=active, clusters_payload=clusters, budget_usd=effective_budget)
    original = evaluate()

    def rank(*, keep: set[str] | None = None, remove: set[str] | None = None) -> dict:
        # With a fixed set, exclude every other job so the ranking cannot refill.
        excluded = direct.keys() - keep if keep is not None else remove or set()
        if not mandatory.isdisjoint(excluded):
            raise InvalidSelection("The comparison must keep every mandatory request")
        return evaluate(keep, excluded, compact=True)

    start = set(original["above_ids"])
    optional = [row for row in original["item_breakdowns"] if row["above_line"] and not row["mandatory"]]
    if payload.preset == "bay":
        candidates = [row["request_id"] for row in optional if row["resolved_tag"] in BAY_TAGS]
    else:
        candidates = [row["request_id"] for row in optional[-5:]]
    selected = candidates[:5] if payload.remove_ids is None else payload.remove_ids
    cuts = set(selected)
    if len(selected) != len(cuts) or not cuts.issubset(candidates):
        raise InvalidSelection("The selected requests have changed. Reopen the current preview.")
    protect = {r["request_id"] for r in repairs if not r["closed"]}
    if challenge:
        protect.add(challenge["request_id"])
    held = start - cuts

    @cache
    def fixed(ids: frozenset[str]) -> dict:
        return original if ids == start else rank(keep=set(ids))

    runs = {"original": original, "hold": fixed(frozenset(held)), "refill": rank(remove=cuts) if cuts else original,
            "protect": fixed(frozenset(held | (protect & direct.keys()))), "mandatory": fixed(frozenset(mandatory))}
    # Two views of the same outcome receive the same key. A change to input versions,
    # grouping, workload, allocation or exercise must not inherit a previous estimate.
    # Keep the snapshot anchored to the issued basis budget so a slider budget_usd
    # override on Clusters answers matches the preview snapshot without false 409s.
    snapshot_breakdowns = (
        original["item_breakdowns"]
        if effective_budget == basis["budget_usd"]
        else prepare_cut_line(scope_items=active, clusters_payload=clusters, budget_usd=basis["budget_usd"])()["item_breakdowns"]
    )
    identity = [payload.exercise_id, epoch, basis, snapshot_breakdowns, groups,
                sorted((i["request_id"], i.get("version"), i.get("estimate_hours_by_craft")) for i in active)]
    snapshot = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return {
        **doc, "snapshot_status": "frozen_preview" if frozen else "preview", "epoch": epoch,
        "snapshot": snapshot, "register": register,
        "candidate_ids": candidates, "candidate_count": len(candidates), "selected_ids": sorted(cuts), "preset": payload.preset,
        "cases": {k: _case(r, original, source=basis, snapshot=snapshot, groups=groups, pairs=pairs,
                           repairs=repairs, direct=direct, is_floor=k == "mandatory") for k, r in runs.items()},
    }
