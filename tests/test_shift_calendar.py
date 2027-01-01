"""Planned exposure and planned staffing use different clocks."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from twin.observable import EvidenceUnavailable
from twin.schedule_simops import P6ScheduleClient, optimize_schedule_cutline


@pytest.fixture
def client():
    return P6ScheduleClient(data_dir=ROOT / "data")


def test_planned_shifts_and_headcount_follow_the_issued_calendar(client):
    schedule = client.get_schedule_and_simops()
    tasks = {a["activity_id"]: a for a in schedule["activities"]}
    sweep = tasks["ACT-5A-210"]
    assert sweep["duration_shifts"] == 3
    assert sweep["scheduled_shifts"] == [24, 26, 28]
    assert sweep["estimated_manhours"] == 3 * 12 * 6
    assert tasks["ACT-5A-180"]["scheduled_shifts"] == list(range(22, 36))
    shifts = schedule["shift_loading"][23:28]
    assert [s["total_headcount"] for s in shifts] == [112, 90, 96, 80, 86]
    assert [s["by_craft"]["inspector"] for s in shifts] == [20, 14, 20, 14, 20]
    for sh in schedule["shift_loading"]:
        assert sh["total_headcount"] == sum(
            act["headcount_per_shift"] for act in tasks.values() if sh["shift"] in act["scheduled_shifts"]
        )


def test_continuous_review_includes_other_work_with_same_hazard_flag(client):
    plan = client.get_schedule_and_simops()
    review, = plan["shift_reviews"]
    zone = review["resource_id"]
    rows = {other: (c["overlap_start_shift"], c["overlap_end_shift"])
            for c in plan["simops_clashes"] if zone in c["involved_ids"]
            for other in c["involved_ids"] if other != zone}
    assert rows == {"ACT-5A-140": (24, 28), "ACT-5A-150": (24, 24), "ACT-5A-180": (24, 28),
                    "PTW-5A-001": (24, 28), "PTW-5A-005": (24, 28)}
    assert {r["activity_id"] for r in review["overlaps"]} == {k for k in rows if k.startswith("ACT-")}
    assert review["clearance"] is None


def test_budget_and_caps_use_worked_shifts_not_the_window():
    from world_bundle_example import WORKFORCE, example_world, planning_files
    files = planning_files()
    people = files[WORKFORCE]
    # One sweep fits alongside 14 inspectors on each shift. Two would exceed the cap.
    people["craft_daily_caps"]["inspector"] = 34
    client = P6ScheduleClient(data_dir=ROOT / "data", world=example_world(files), world_mode="pinned")
    plan = optimize_schedule_cutline(schedule_client=client, max_direct_budget_usd=50_000_000)
    rows = {a["activity_id"]: a for a in plan["selected_activities"]}
    assert "ACT-5A-210" in rows
    assert rows["ACT-5A-210"]["direct_cost_usd"] == 216 * 145
    assert plan["labor_rate_usd_per_hour"] == 145
    assert plan["projected_duration_days"] == 28
    assert plan["lpo_delta_vs_baseline_usd"] == 0


@pytest.mark.parametrize("field, value", [
    ("active_shifts", [24, 25, 26, 27, 28]), ("active_shifts", [24, 25, 26]),
    ("active_shifts", [24, 24]), ("active_shifts", [23, 28]), ("active_shifts", [24, 29]),
    ("active_shifts", []), ("active_shifts", [24, "26", 28]), ("activity_calendar_id", "absent"),
    ("resource_id", "unknown"), ("activity_id", "ACT-5A-180"), ("permit_id", "PTW-5A-001"),
])
def test_invalid_review_cannot_silently_change_the_work_week(client, field, value):
    review, = client._v2_loader.schedule["shift_reviews"]
    review[field] = value
    with pytest.raises(EvidenceUnavailable):
        client.get_schedule_and_simops()


@pytest.mark.parametrize("shifts_per_day", [True, None, 0, 3, "1"])
def test_unusable_calendar_cannot_support_a_crew_forecast(client, shifts_per_day):
    data = client._v2_loader.schedule
    calendar = data["shift_reviews"][0]["activity_calendar_id"]
    next(c for c in data["calendars"] if c["calendar_id"] == calendar)["shifts_per_day"] = shifts_per_day
    with pytest.raises(EvidenceUnavailable):
        client.get_schedule_and_simops()


def test_compact_live_header_without_activity_calendar_cannot_justify_the_sweep(client):
    rows = client.sections("schedule", "T-0")
    header, = rows.pop("header")
    rows["metadata"] = [{k: header[k] for k in ("baseline_id", "data_date_utc", "total_shifts")}]
    rows["header"] = []
    with pytest.raises(EvidenceUnavailable):
        client._check_calendar(rows, "T-0")
    rows["shift_reviews"] = []
    header, result, note = client._check_calendar(rows, "T-0")
    assert "calendar is missing" in note and not header and not result["activities"]


def test_missing_calendar_assignment_withholds_dependent_forecast(client):
    client._v2_loader.schedule["shift_reviews"].clear()
    plan = client.get_schedule_and_simops()
    assert not plan["shift_loading"]
    opt = optimize_schedule_cutline(schedule_client=client, max_direct_budget_usd=50_000_000)
    assert not opt["schedule_available"] and opt["projected_lpo_usd"] is None


def test_bad_review_record_does_not_turn_into_a_partial_plan(client):
    review, = client._v2_loader.schedule["shift_reviews"]
    del review["start_shift"]
    with pytest.raises(EvidenceUnavailable):
        client.get_schedule_and_simops()


def test_incomplete_shift_or_craft_basis_withholds_cost(client):
    client._v2_loader.people["craft_daily_caps"].pop("inspector")
    opt = optimize_schedule_cutline(schedule_client=client, max_direct_budget_usd=50_000_000)
    assert not opt["schedule_available"] and opt["projected_lpo_usd"] is None


def test_withheld_review_and_permit_do_not_turn_nights_into_continuous_work(client, monkeypatch):
    issued = client.sections

    def projection(dataset, month):
        rows = issued(dataset, month)
        if dataset == "schedule":
            rows["shift_reviews"] = []
            rows["permits"] = [p for p in rows["permits"] if p["activity_id"] != "ACT-5A-210"]
            assert any(a["activity_id"] == "ACT-5A-210" for a in rows["activities"])
        return rows

    monkeypatch.setattr(client, "sections", projection)
    plan = client.get_schedule_and_simops()
    assert not plan["schedule_available"] and not plan["network"]
    assert "calendar is missing" in plan["availability_note"]
    assert not any(plan[key] for key in ("activities", "shift_loading", "craft_cap_exceedances", "simops_clashes"))
    choice = optimize_schedule_cutline(schedule_client=client, max_direct_budget_usd=50_000_000)
    assert not choice["schedule_available"] and choice["projected_lpo_usd"] is None


def test_a_broken_source_cannot_manufacture_a_continuous_calendar(client):
    source = client._v2_loader.schedule
    source["shift_reviews"].clear()
    source["permits"] = [p for p in source["permits"] if p["permit_type"] != "radiography"]
    schedule = client.get_schedule_and_simops()
    assert not schedule["schedule_available"] and not schedule["shift_loading"]


def test_projection_without_restricted_task_does_not_need_its_calendar(client):
    rows = client.sections("schedule", "T-0")
    rows["activities"] = [a for a in rows["activities"] if a["activity_id"] == "ACT-5A-010"]
    rows["permits"] = []
    rows["shift_reviews"] = []
    header, visible, note = client._check_calendar(rows, "T-0")
    assert header and not note
    task, = visible["activities"]
    assert task["scheduled_shifts"] == [1, 2, 3, 4]


@pytest.mark.parametrize("baseline", ["OTHER", None])
def test_new_or_compact_issue_cannot_guess_the_restricted_tasks_hours(client, baseline):
    rows = client.sections("schedule", "T-0")
    rows["permits"] = []
    rows["shift_reviews"] = []
    if baseline:
        rows["header"][0]["baseline_id"] = baseline
    else:
        header = rows["header"].pop()
        rows["metadata"] = [{k: header[k] for k in ("total_shifts", "data_date_utc")}]
    header, visible, note = client._check_calendar(rows, "T-0")
    assert not header and not visible["activities"] and "calendar is missing" in note


def test_complete_visible_calendar_does_not_take_assignments_from_a_second_issue(client):
    rows = client.sections("schedule", "T-0")
    client._v2_loader.schedule["shift_reviews"].clear()
    header, visible, note = client._check_calendar(rows, "T-0")
    assert header and not note
    review, = visible["shift_reviews"]
    task, = [a for a in visible["activities"] if a["activity_id"] == review["activity_id"]]
    assert task["scheduled_shifts"] == review["active_shifts"]


def test_required_review_set_matches_both_issued_pearland_sources(client):
    import json
    from twin.schedule_simops import REQUIRES_SHIFT_REVIEW

    source = client._v2_loader.schedule
    network = json.loads((ROOT / "data/upstream/unit5a-network.json").read_text())
    expected = {r["activity_id"] for r in source["shift_reviews"]}
    restricted = {t["activity_id"] for t in network["tasks"] if t["calendar_id"] != source["calendar_id"]}
    assert expected and expected == restricted == REQUIRES_SHIFT_REVIEW
