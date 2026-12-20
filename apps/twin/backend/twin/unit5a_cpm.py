"""Pure replay of a PPC-issued shift network. No external services or schedule writes."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from graphlib import TopologicalSorter
from hashlib import sha256

from .unit5a_access import instant

# Consumer-visible planning inputs, independent of the private delivery register.
ISSUED_REPLAY_SHA256 = "8c4e90a4a06a895a1f276cad92689216890143d2f91aa064079f2dd2d273111c"


@dataclass
class Window:
    load: dict[int, int]  # Inclusive staffed shifts. Keys are in time order.
    drivers: tuple[str, ...]
    float_shifts: int | None = None  # Only the unchanged issue has a backward pass.

    @property
    def first(self) -> int:
        return next(iter(self.load))

    @property
    def last(self) -> int:
        return next(reversed(self.load))


def rotation(shift: int) -> str:
    return "day" if shift % 2 else "night"


def _graph(network, tasks):
    before = {key: {} for key in tasks}
    after = {key: [] for key in tasks}
    for edge in network["links"]:
        u, v = edge["predecessor"], edge["successor"]
        if (u not in tasks or v not in tasks or u in before[v] or edge["kind"] not in ("FS", "SS")
                or type(edge["lag"]) is not int or edge["lag"] < 0 or not edge["reason"].strip()):
            raise ValueError("Invalid or duplicate dependency")
        before[v][u] = edge
        after[u].append(v)
    if ([k for k in tasks if not before[k]] != [network["start_activity"]]
            or [k for k in tasks if not after[k]] != [network["handback_activity"]]):
        raise ValueError("Each activity needs a path from the outage start through handback")
    return tuple(TopologicalSorter(before).static_order()), before, after


def _release(edge, slot):
    if edge["kind"] == "FS":
        return slot.last + 1 + edge["lag"]
    # For a partial handoff both the elapsed lag and the work threshold apply.
    threshold = edge.get("required_person_shifts", 0)
    earliest = slot.first + edge["lag"]
    if not threshold:
        return earliest
    for shift, people in slot.load.items():
        threshold -= people
        if threshold <= 0:
            return max(earliest, shift + 1)
    raise ValueError("Partial handoff exceeds the planned work")


def _staffing_trial(task, start, effort, lost, pattern):
    rule = task.get("reduced_coverage")
    if not rule or pattern not in ("day", "night", "both") or type(lost) is not int or lost < 1:
        raise ValueError("No issued productivity basis for that crew change")
    crews = rule["crews_per_shift"]
    if lost > crews:
        raise ValueError("The loss exceeds the assigned crews")
    if lost == crews and pattern == "both":
        raise ValueError("No coverage remains. Handback needs a replacement or recovery date.")
    load = {}
    # Even if only one crew remains on alternate shifts it can work one unit per day.
    for shift in range(start, start + 2 * effort):
        available = crews - lost if pattern in ("both", rotation(shift)) else crews
        if available:
            load[shift] = min(effort, available * rule["people_per_crew"])
            effort -= load[shift]
            if not effort:
                return load
    raise ValueError("No feasible coverage for the remaining work")


def _calculate(network: dict, activities: list[dict], *, basis: str = "current",
          delay: tuple[str, int] | None = None,
          loss: tuple[str, int, str] | None = None,
          starts: dict[str, int] | None = None) -> dict[str, Window]:
    """Use only durations from the issue. Rebuild every start from explicit constraints.

    A delay postpones one start by elapsed shifts. A loss removes equal-sized
    crews from one or both rotations until the assigned effort is complete.
    A complete start vector requests exact placements. Reject the vector
    if a dependency forces work outside the requested window.
    """
    rows = {r["activity_id"]: r for r in activities}
    tasks = {t["activity_id"]: t for t in network["tasks"]}
    if (basis not in ("baseline", "current") or len(rows) != len(activities)
            or len(tasks) != len(network["tasks"]) or rows.keys() != tasks.keys()):
        raise ValueError("The complete matching activity set is required")
    if delay and (delay[0] not in tasks or type(delay[1]) is not int or delay[1] < 0):
        raise ValueError("A delay needs a scheduled activity and whole elapsed shifts")
    if loss and (loss[0] not in tasks or delay):
        raise ValueError("Choose one assigned activity and one change")
    if starts is not None and (
        basis != "current" or delay is not None or loss is not None
        or not isinstance(starts, dict) or starts.keys() != tasks.keys()
    ):
        raise ValueError("Supply all current starts without a second trial")
    order, before, after = _graph(network, tasks)
    plan = {}
    for key in order:
        task, row = tasks[key], rows[key]
        step = network["calendar_steps"][task["calendar_id"]]
        span = row[basis + "_finish_shift"] - row[basis + "_start_shift"]
        if step not in (1, 2) or span < 0 or span % step:
            raise ValueError("Inconsistent working calendar")
        releases = {u: _release(link, plan[u]) for u, link in before[key].items()}
        start = max([task["not_before_shift"], *releases.values()])
        drivers = tuple(u for u in releases if releases[u] == start)
        start += -start % step
        if starts is not None:
            requested = starts[key]
            if type(requested) is not int or requested < start or requested % step:
                raise ValueError(f"Invalid start for {key}. Check the calendar and dependencies.")
            if requested != start:
                drivers = ()
            start = requested
        if delay and delay[0] == key:
            if delay[1]:
                drivers = ()
            start += delay[1]
            start += -start % step
        people = row["headcount_per_shift"]
        if loss and loss[0] == key:
            load = _staffing_trial(task, start, (span // step + 1) * people, loss[1], loss[2])
        else:
            load = dict.fromkeys(range(start, start + span + 1, step), people)
        plan[key] = Window(load, drivers)

    if delay or loss or starts is not None:
        return plan

    # In the issued plan each release moves with its predecessor. Round
    # latest starts down to the previous working shift on split calendars.
    latest = {}
    for key in reversed(order):
        slot = plan[key]
        step = network["calendar_steps"][tasks[key]["calendar_id"]]
        limit = min((latest[v] - (_release(before[v][key], slot) - slot.first)
                     for v in after[key]), default=slot.first)
        latest[key] = limit - limit % step
        slot.float_shifts = latest[key] - slot.first
    return plan


def projection(network: dict) -> dict:
    return {k: v for k, v in network.items() if k not in ("allowed_roles", "deliveries")}


def replay_digest(network: dict) -> str:
    return sha256(json.dumps(projection(network), sort_keys=True).encode()).hexdigest()


def _verify_issue(network, schedule):
    if (replay_digest(network) != ISSUED_REPLAY_SHA256
            or trial_input_digest(schedule) != network["trial_input_sha256"]):
        raise ValueError("The complete issued network, schedule and review are required")


def solve(network: dict, schedule: dict, *, basis: str = "current") -> dict[str, Window]:
    """Reconstruct the exact published dates. Only simulate accepts changes."""
    _verify_issue(network, schedule)
    return _reproduce(network, schedule, basis)


def _reproduce(network, schedule, basis):
    plan = _calculate(network, schedule["activities"], basis=basis)
    for row in schedule["activities"]:
        slot = plan[row["activity_id"]]
        if ((slot.first, slot.last) != (row[basis + "_start_shift"], row[basis + "_finish_shift"])
                or (slot.float_shifts == 0) != row["is_critical"]):
            raise ValueError(f"Could not reproduce {basis} for {row['activity_id']}")
    return plan


def capacity_gaps(plan: dict[str, Window], activities: list[dict], caps: dict[str, int],
                  total_shifts: int, *, prior: list[dict] | None = None) -> list[dict]:
    """Keep the union of old and new shortfalls when comparing two plans."""
    demand = Counter()
    for row in activities:
        for shift, people in plan[row["activity_id"]].load.items():
            if shift <= total_shifts:
                demand[(shift + 1) // 2, row["primary_craft"]] += people
    previous = {(g["day"], g["trade"]): g["unfilled"] for g in prior or ()}
    gaps = []
    for day, trade in sorted(demand.keys() | previous.keys()):
        n = demand[day, trade]
        gap = max(0, n - caps[trade])
        before = previous.get((day, trade), 0)
        if gap or before:
            row = {"day": day, "trade": trade, "demand": n, "cap": caps[trade], "unfilled": gap}
            if prior is not None:
                row["change"] = gap - before
            gaps.append(row)
    return gaps


def trial_inputs(plan: dict) -> dict:
    """Project just the schedule inputs bound to this planning trial."""
    columns = ("activity_id", "baseline_start_shift", "baseline_finish_shift", "current_start_shift",
               "current_finish_shift", "primary_craft", "headcount_per_shift", "boundary_review",
               "area", "is_critical", "equipment_tags", "hazard_flags", "total_float_hours")
    inputs = {k: plan[k] for k in ("baseline_id", "window_start_utc", "shift_hours", "total_shifts",
                                   "logistics_objects", "permits", "shift_reviews")}
    inputs["activities"] = [{k: a.get(k) for k in columns} for a in plan["activities"]]
    return inputs


def trial_input_digest(plan: dict) -> str:
    """Bind the trial to the same activities, permits, logistics and dated review as the issue."""
    return sha256(json.dumps(trial_inputs(plan), sort_keys=True).encode()).hexdigest()


@dataclass
class Trial:
    windows: dict[str, Window]
    holds: list[dict]
    coverage_gaps: list[dict]


def simulate(network: dict, schedule: dict, *, basis: str = "current",
             delay: tuple[str, int] | None = None, loss: tuple[str, int, str] | None = None,
             starts: dict[str, int] | None = None) -> Trial:
    """Move work, never permits or clearances. Always return the reviews alongside the times."""
    _verify_issue(network, schedule)
    windows = _calculate(network, schedule["activities"], basis=basis, delay=delay, loss=loss, starts=starts)
    if starts is not None and any(w.last > schedule["total_shifts"] for w in windows.values()):
        raise ValueError("The requested placements exceed the issued horizon")
    resources = {r["object_id"]: r for r in schedule["logistics_objects"]}
    holds = []

    def flag(record, activity, shifts, reason, reviewer, *, issued=(), reviewers=()):
        # A trial can remove an overlap. Only a reviewer can close the issued hold.
        if shifts or issued:
            holds.append({"id": record, "activity_id": activity, "shifts": shifts,
                          "reason": reason, "reviewer": reviewer, "reviewers": list(reviewers) or [reviewer],
                          "existing": bool(issued), "issued_shifts": sorted(issued)})

    def outside(key, start, end):
        return [s for s in windows[key].load if not start <= s <= end]

    for permit in schedule["permits"]:
        for key in network["permit_checks"][permit["permit_id"]]:
            flag(permit["permit_id"], key, outside(key, permit["start_shift"], permit["end_shift"]),
                 "Outside the permit window", permit["issuer_role"])
    for task in network["tasks"]:
        key = task["activity_id"]
        for name in task["resources"]:
            r = resources[name]
            flag(name, key, outside(key, r["active_start_shift"], r["active_end_shift"]),
                 "Outside the resource window", network["owner_role"])
    start = instant(schedule["window_start_utc"])
    for review in schedule["shift_reviews"]:
        key, route = review["activity_id"], review["route"]
        # The review on radiography itself stays open even if every proposed shift moves.
        # Its staffed shifts are discontinuous. The area review spans the full window.
        if review["status"] == "review_required" and review["clearance"] is None:
            staffed = set(review["active_shifts"])
            flag(review["record_id"], key, sorted(staffed.intersection(windows[key].load)),
                 f"Open radiography review for shifts {review['start_shift']} to {review['end_shift']}. "
                 "No clearance recorded.", review["owner_role"], issued=staffed, reviewers=review["reviewers"])
        expiry = instant(review["expires_at_utc"])
        expired = [s for s in windows[key].load if s not in review["active_shifts"]
                   or start + timedelta(hours=s * schedule["shift_hours"]) > expiry]
        flag(review["record_id"], key, expired, f"Outside reviewed shifts. Review expires {review['expires_at_utc']}.",
             review["owner_role"], reviewers=review["reviewers"])
        previous = {item["activity_id"]: set(range(item["start_shift"], item["end_shift"] + 1))
                    for item in review["overlaps"]}
        for row in schedule["activities"]:
            activity = row["activity_id"]
            if activity == key or row["area"] not in review["affected_areas"]:
                continue
            affected = {s for s in windows[activity].load if review["start_shift"] <= s <= review["end_shift"]}
            known = previous.get(activity, set())
            flag(review["record_id"], activity, sorted(affected & known), "Existing area review",
                 review["owner_role"], issued=known, reviewers=review["reviewers"])
            flag(review["record_id"], activity, sorted(affected - known), "New overlap in the area review window",
                 review["owner_role"], reviewers=review["reviewers"])
            concurrent = set(windows[activity].load) & set(expired)
            flag(review["resource_id"], activity, sorted(concurrent),
                 "Work coincides with a proposed radiography shift outside the review", review["owner_role"],
                 reviewers=review["reviewers"])
        for activity in route["activity_ids"]:
            overlap = [s for s in windows[activity].load if review["start_shift"] <= s <= review["end_shift"]]
            flag(route["route_id"], activity, overlap, route["restriction"], review["owner_role"])
    issued = {r["activity_id"]: range(r["current_start_shift"], r["current_finish_shift"] + 1)
              for r in schedule["activities"]}
    for guard in network["source_holds"]:
        key = guard["activity_id"]
        before = windows[guard["prerequisite"]]
        flag(guard["prerequisite"], key, [s for s in windows[key].load if s <= before.last],
             guard["reason"], guard["reviewer"], issued=set(issued[key]) & set(issued[guard["prerequisite"]]))
    for row in schedule["activities"]:
        key = row["activity_id"]
        issue = row.get("boundary_review")
        if issue:
            flag(issue["envelope_id"], key, list(windows[key].load), "Reconcile the existing boundary discrepancy",
                 issue["owner_role"], issued=issued[key])
        flag(network["baseline_id"], key, [s for s in windows[key].load if s > schedule["total_shifts"]],
             "Beyond the outage window. Confirm staffing and handback.", network["owner_role"])
    # Cover both rotations, including existing shortages. Beyond the issued
    # calendar no cap applies and the individual holds above identify all work.
    limits = (schedule["activities"], network["daily_limits"], schedule["total_shifts"])
    prior = (network["coverage_gaps"] if basis == "current"
             else capacity_gaps(_reproduce(network, schedule, basis), *limits))
    gaps = capacity_gaps(windows, *limits, prior=prior)
    return Trial(windows, holds, gaps)
