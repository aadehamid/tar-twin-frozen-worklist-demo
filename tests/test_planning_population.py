"""Check scope membership and the unit of each value against the issued PPC rows."""
from collections import Counter

import pytest

from test_planning_groups import jobs, members, question
from test_planning_meaning import withheld
from test_turnaround_questions import PACK, ask, online, online_app, said, site


@pytest.mark.parametrize("prompt", [
    "Of those jobs, which has the most hours, then how many of those are mandatory?",
    "Which of those jobs are optional and how many of those are mandatory?",
    "What are the total hours of those optional jobs and how many of those are mandatory?",
    "List the optional jobs among those and how much do those jobs cost?",
    "Show those high risk jobs and what is their total cost?",
    "Which of those jobs has the most hours and what is their cost?",
    "Of those, which has the most hours and then which of those has the lowest cost?",
])
def test_a_subset_and_its_parent_need_distinct_references(question, prompt):
    original = question("Show the top 3 jobs by cost")
    response = question(prompt, original)
    withheld(response)
    assert "first" in response["limit"] and "those" in response["limit"]


@pytest.mark.parametrize("prompt,required", [
    ("Break down their jobs by equipment instead", None),
    ("Break down their mandatory jobs by equipment", True),
    ("Break that down by equipment for their mandatory jobs", True),
    ("Group their mandatory requests by tag instead", True),
    ("Show their optional jobs by equipment", False),
    ("Split their optional jobs by equipment instead", False),
    ("Break down the mandatory jobs in those areas by equipment", True),
])
@pytest.mark.parametrize("unit,field", [("hours", "estimate_hours"), ("cost", "estimate_cost_usd")])
def test_an_additional_filter_is_applied_after_the_ranking(question, site, prompt, required, unit, field):
    rows = jobs(site)
    totals = Counter()
    for row in rows:
        totals[row["area"]] += row[field]
    areas = {area for area, _ in totals.most_common(3)}
    subset = [r for r in rows if r["area"] in areas and (required is None or bool(r["mandatory"]) == required)]
    opening = question(f"Show the top 3 areas by direct {unit}")
    result = question(prompt, opening)
    assert members(result) == {r["request_id"] for r in subset}
    amount = sum(r[field] for r in subset)
    assert f"{amount:,}" in result["facts"][0]["text"]
    assert result["tables"][0]["columns"][0] == "Equipment"
    if unit == "hours":
        assert (len(subset), amount) == {None: (117, 68876), True: (42, 27780), False: (75, 41096)}[required]


@pytest.mark.parametrize("first,second", [("optional", "mandatory"), ("mandatory", "optional")])
@pytest.mark.parametrize("place", ["", " in 510-C"])
def test_explicit_subject_overrides_only_the_conflicting_default(question, site, first, second, place):
    response = question(f"For {first} jobs{place}, how many are high risk and how many {second} jobs are high risk?")
    left, right = response["tables"]
    for table, population in ((left, first), (right, second)):
        selected = [r for r in jobs(site) if (not place or r["area"] == "510-C")
                    and bool(r["mandatory"]) == (population == "mandatory") and r["rbi_tier"] == "High"]
        assert set(table["records"]) == {r["request_id"] for r in selected}
        assert table["rows"][0][-1] == str(len(selected))
        if not place:
            assert len(selected) == (64 if population == "mandatory" else 39)


def test_a_fresh_conflicting_predicate_is_different_from_a_later_intersection(question):
    withheld(question("For optional jobs, how many are high risk and how many are mandatory?"))
    original = question("Show optional jobs")
    assert "No matching records" in said(question("How many of those are mandatory?", original))


def assignments(schedule, shift):
    # Read the schedule and its own crew roster without using the analyst's projection.
    active = {a["activity_id"] for a in schedule["activities"] if shift in a["scheduled_shifts"]}
    rotation = "day" if shift % 2 else "night"
    return [(t["activity_id"], c) for t in schedule["network"]["tasks"] if t["activity_id"] in active
            for c in t["assignments"] if c["rotation"] == rotation]


def test_activity_hours_for_every_shift_come_from_its_assigned_crews(site):
    schedule = site.app.state.schedule_client.get_schedule_and_simops()
    for shift in range(1, 57):
        crews = assignments(schedule, shift)
        result = ask(site, f"How many activity hours are scheduled on shift {shift}?", **PACK)
        total = sum(c["people"] for _, c in crews) * schedule["shift_hours"]
        if not crews:
            assert "No matching records" in said(result)
            continue
        assert members(result) == {f"{crew['crew_id']} @ {shift}" for _, crew in crews}
        assert result["tables"][0]["rows"] == [["Crew shifts", f"{total:,}"]]
        if shift == 26:
            assert total == 1152


@pytest.mark.parametrize("prompt,expected", [
    ("How many activity hours are scheduled on shift 26?", 1152),
    ("How many hours do the tasks require on shift 26?", 1152),
    ("How many work hours are scheduled on shift 26?", 1152),
    ("How many people are assigned to ACT-5A-210 on shift 26?", 6),
    ("How many inspectors are assigned to ACT-5A-210 on shift 26?", 6),
    ("What is the headcount for ACT-5A-210 on shift 26?", 6),
    ("How many labor hours are assigned to ACT-5A-210 on shift 26?", 72),
    ("How many worker-hours on shift 26 for ACT-5A-210?", 72),
])
def test_shift_sum_is_neither_the_task_count_nor_the_entire_estimate(question, prompt, expected):
    response = question(prompt)
    table, = response["tables"]
    assert table["rows"] == [["Crew shifts", f"{expected:,}"]]
    assert "Shift = 26" in table["basis"]
    if "ACT-" in prompt:
        assert "Activity = ACT-5A-210" in table["basis"]
        assert members(response) == {"U5A-210-N1 @ 26"}


@pytest.mark.parametrize("prompt", [
    "Which activity has the most worker hours on shift 26?",
    "On shift 26, which activity has the most worker hours?",
    "Which task has the most labor hours on shift 26?",
    "Which task on shift 26 has the highest assigned hours?",
    "Which activity has the most people on shift 26?",
    "Which activity has the fewest crew hours on shift 26?",
])
def test_rank_shift_assignments_by_activity(question, site, prompt):
    schedule = site.app.state.schedule_client.get_schedule_and_simops()
    totals = Counter()
    for activity, crew in assignments(schedule, 26):
        totals[activity] += crew["people"] * (1 if "people" in prompt else schedule["shift_hours"])
    response = question(prompt)
    table, = response["tables"]
    expected = (min if "fewest" in prompt else max)(totals.values())
    assert table["title"] == "Crew shifts"
    assert table["rows"][0][0] in {key for key, value in totals.items() if value == expected}
    assert table["rows"][0][-1] == str(expected)
    assert "4,224" not in said(response)


def test_estimates_have_an_explicit_time_basis(question):
    response = question("Which activity has the most estimated hours on shift 26?")
    assert members(response) == {"ACT-5A-200"}
    assert "4,224" in said(response)
    assert "whole activity" in response["limit"].lower()


@pytest.mark.parametrize("prompt", [
    "How many electricians are assigned to ACT-5A-210 on shift 26?",
    "How many temporary workers are assigned to ACT-5A-210 on shift 26?",
    "How many people are assigned to ACT-5A-210 and ACT-5A-200 on shift 26?",
    "How many worker hours are assigned to tasks starting on shift 26?",
    "How many people and hours are assigned to ACT-5A-210 on shift 26?",
])
def test_unknown_or_ambiguous_crew_request_never_becomes_a_total(question, prompt):
    withheld(question(prompt))


@pytest.mark.parametrize("prompt", [
    "Which area has the highest scaffolding hours for jobs that need scaffolding?",
    "How many scaffold hours for jobs with a shared scaffold?",
    "What are the hours of scaffolding for mandatory jobs?",
])
def test_setup_and_craft_must_be_distinguished(question, prompt):
    result = question(prompt)
    withheld(result)
    assert "shared" in result["limit"].lower() and "scaffolder" in result["limit"].lower()


@pytest.mark.parametrize("prompt", [
    "How much is the equipment cost for jobs with scaffolding?",
    "What is the material cost of jobs needing scaffolding?",
    "What is the equipment cost of those jobs?",
    "How much do those jobs cost in equipment?",
])
def test_setup_membership_never_proves_a_cost_component(question, prompt):
    prior = question("Show the jobs that need scaffolding") if "those" in prompt else None
    withheld(question(prompt, prior))


def test_shared_setup_craft_and_direct_cost_are_separate(question):
    shared = question("Which area has the highest scaffolding hours?")
    assert shared["tables"][0]["rows"][0] == ["510-E", "1,720"]
    craft = question("Which area has the most scaffolder hours on jobs that need scaffolding?")
    assert craft["tables"][-1]["rows"][0] == ["510-B", "5,328"]
    direct = question("What is the total cost of jobs requiring scaffolding?")
    assert direct["tables"][-1]["rows"] == [["Active requests", "$16,698,920"]]
    assert len(direct["tables"][-1]["records"]) == 74
    by_tag = question("Show the direct cost of jobs with scaffolding by equipment")
    assert "$16,698,920" in said(by_tag)



@pytest.mark.parametrize("prompt", [
    "How many high risk jobs are mandatory and how many are optional?",
    "How many high risk requests are mandatory and how many are optional?",
    "For high-risk jobs, how many are mandatory and how many are optional?",
])
def test_elliptical_counts_share_the_subject_but_not_the_predicate(question, site, prompt):
    high = {r["request_id"] for r in jobs(site) if r["rbi_tier"] == "High"}
    left, right = question(prompt)["tables"]
    assert (len(left["records"]), len(right["records"])) == (64, 39)
    assert set(left["records"]).isdisjoint(right["records"])
    assert set(left["records"]) | set(right["records"]) == high


def test_breakdown_names_the_ranked_groups_or_their_members(question):
    opening = question("Show the top 3 areas by direct hours")
    for phrase in ("Split those areas by tag", "Regroup their jobs by tag instead"):
        answer = question(phrase, opening)
        assert len(members(answer)) == 117 and "68,876" in said(answer)
    subset = question("Now group their high-risk jobs by tag", opening)
    assert "43,772" in said(subset)


@pytest.mark.parametrize("prompt", [
    "How many scaffold hours are there?",
    "How many shared scaffold hours are there?",
    "How many scaffolding hours?",
])
def test_shared_hours_do_not_count_scaffolds(question, prompt):
    shared = question(prompt)
    assert shared["tables"][0]["rows"] == [["Shared setups", "7,480"]]


@pytest.mark.parametrize("trade", ["scaffolder", "pipefitter"])
def test_craft_hours_are_filtered_by_request_and_trade_in_either_order(question, site, trade):
    initial = question("Show the jobs that need scaffolding")
    selected = set(initial["tables"][-1]["records"])
    lines = {r["request_id"]: r["estimate_hours_by_craft"][trade] for r in jobs(site)
             if r["request_id"] in selected and r["estimate_hours_by_craft"].get(trade)}
    assert len(selected) == 74 and lines
    for answer in (question(f"How many {trade} hours do those jobs use?", initial),
                   question(f"How many {trade} hours do jobs with scaffolding need?")):
        table = answer["tables"][-1]
        assert table["rows"] == [["Job and trade lines", f"{sum(lines.values()):,}"]]
        assert set(table["records"]) == {f"{key} · {trade}" for key in lines}


def test_moving_a_shift_total_keeps_hours_instead_of_switching_to_headcount(question):
    initial = question("How many activity hours on shift 26?")
    again = question("What about shift 25?", initial)
    assert again["tables"] == question("How many worker hours on shift 25?")["tables"]
    assert again["tables"][0]["rows"] == [["Crew shifts", "1,080"]]


def test_assignment_verbs_and_activity_estimates_use_separate_hours(question):
    for prompt in ("Which activity is assigned the most hours on shift 26?",
                   "Which activity has the most hours assigned to it on shift 26?",
                   "Which of the activities on shift 26 has the most worker hours?"):
        assert question(prompt)["tables"][0]["rows"][0] == ["ACT-5A-200", "192"]
    assert question("How many crew hours are needed in 510-C on shift 26?")["tables"][0]["rows"][0][1] == "240"
    assert question("How many are working on ACT-5A-210 on shift 26?")["tables"][0]["rows"][0][1] == "6"
    assert question("What is ACT-5A-210's planned headcount on shift 26?")["tables"][0]["rows"][0][1] == "6"
    estimate = question("How many estimated activity hours for tasks on shift 26?")
    assert estimate["tables"][0]["rows"] == [["Scheduled activities", "17,784"]]



@pytest.mark.parametrize("prompt", [
    "How much is the equipment cost for jobs with scaffolding?",
    "Which area has the highest scaffolding hours for jobs that need scaffolding?",
    "Of those jobs, which has the most hours, then how many of those are mandatory?",
    "Show the total cost and hours of all jobs that require scaffolding",
])
def test_ambiguous_or_unavailable_measure_cannot_be_filled_in_by_a_model(online, prompt):
    client, calls, _ = online
    for turn in (None, ""):
        withheld(ask(client, prompt, turn=turn, use_live_ai=True, **PACK))
        assert not calls


@pytest.mark.parametrize("prompt", [
    "How many activity hours are scheduled on shift 26?",
    "Which activity has the most worker hours on shift 26?",
    "How many people are assigned to ACT-5A-210 on shift 26?",
])
def test_a_model_cannot_replace_shift_work_with_a_task_estimate(online, prompt):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "activities", "op": "sum", "measure": "hours", "where": ["shift=26"]}]}
    baseline = ask(client, prompt, turn="", **PACK)
    result = ask(client, prompt, turn="", use_live_ai=True, **PACK)
    assert result["explanation"] == "fallback"
    assert result["facts"] == baseline["facts"] and result["tables"] == baseline["tables"]
    assert result["tables"][0]["title"] == "Crew shifts"


@pytest.mark.parametrize("prompt", [
    "How many people are working on this task on shift 26?",
    "How many worker hours does the activity need on shift 26?",
    "How many people are assigned to a task on shift 26?",
    "How many hours for that task on shift 26?",
    "What is the headcount for this activity on shift 26?",
])
def test_a_numbered_shift_does_not_identify_a_single_task(question, prompt):
    for previous in (None, question("Show activities on shift 26")):
        answer = question(prompt, previous)
        withheld(answer)
        assert "activity ID" in answer["limit"]


def test_a_shift_can_still_be_qualified_by_task_id_or_grouping(question):
    answer = question("How many people are working on task ACT-5A-210 on shift 26?")
    assert members(answer) == {"U5A-210-N1 @ 26"}
    by_task = question("How many worker hours by activity on shift 26?")
    assert by_task["tables"][0]["rows"][0] == ["ACT-5A-200", "192"]


@pytest.mark.parametrize("phrase", [
    "jobs over 500 hours", "jobs with over 500 hours", "jobs in 510-C over 500 hours",
    "jobs with high risk", "high risk requests", "work requests outside 510-C with high risk",
    "jobs that are high risk", "jobs with high risk over 500 hours",
])
def test_conditions_on_both_sides_of_the_noun_survive_in_the_second_count(question, site, phrase):
    answer = question(f"How many {phrase} are mandatory and how many are optional?")
    left, right = answer["tables"]
    selected = jobs(site)
    if "high risk" in phrase:
        selected = [row for row in selected if row["rbi_tier"] == "High"]
    if "over 500" in phrase:
        selected = [row for row in selected if row["estimate_hours"] > 500]
    if "510-C" in phrase:
        selected = [row for row in selected if (row["area"] == "510-C") == ("outside" not in phrase)]
    for table, required in ((left, True), (right, False)):
        assert set(table["records"]) == {r["request_id"] for r in selected if bool(r["mandatory"]) == required}


@pytest.mark.parametrize("first,second", [
    ("over 500 hours", "under 500 hours"), ("over 1000 hours", "over 500 hours"),
    ("at least 1000 hours", "at most 500 hours"), ("under 200 hours", "over 500 hours"),
    ("over 500 hours", "under 800 hours"),
])
def test_a_second_named_job_population_sets_its_own_bound(question, site, first, second):
    answer = question(f"For jobs {first}, how many are high risk and how many jobs {second} are high risk?")
    high = [row for row in jobs(site) if row["rbi_tier"] == "High"]
    for label, table in zip((first, second), answer["tables"], strict=True):
        op, number = label.removesuffix(" hours").rsplit(" ", 1)
        limit = int(number)
        eligible = {"over": lambda x: x > limit, "under": lambda x: x < limit,
                    "at least": lambda x: x >= limit, "at most": lambda x: x <= limit}[op]
        expected = {row["request_id"] for row in high if eligible(row["estimate_hours"])}
        assert set(table["records"]) == expected and expected


def test_empty_result_explains_only_the_requested_threshold(question, site):
    high = [row for row in jobs(site) if row["rbi_tier"] == "High"]
    assert len(high) == 103 and min(row["estimate_hours"] for row in high) == 152
    response = question("For jobs over 500 hours, how many are high risk and how many jobs under 100 hours are high risk?")
    first, empty = response["facts"]
    assert "count 74" in first["text"]
    assert "No matching records" in empty["text"] and "Hours < 100" in empty["text"]
    assert "Hours > 500" not in empty["text"]


@pytest.mark.parametrize("negative", ["not high risk", "that are not high risk"])
def test_second_subject_replaces_a_negative_condition(question, site, negative):
    original, named = question(
        f"For jobs {negative}, how many are mandatory and how many high-risk jobs are mandatory?")["tables"]
    assert (len(original["records"]), len(named["records"])) == (23, 64)
    assert set(original["records"]).isdisjoint(named["records"])
    assert set(original["records"] + named["records"]) == {r["request_id"] for r in jobs(site) if r["mandatory"]}


@pytest.mark.parametrize("prompt", [
    "For jobs over 500 hours, how many are high risk and how many are under 100 hours?",
    "For jobs over 500 hours, how many are high risk and how many jobs under 400 hours and over 200 hours are high risk?",
])
def test_competing_limits_without_one_explicit_replacement_need_clarification(question, prompt):
    withheld(question(prompt))


def test_hours_that_still_need_a_tag_are_not_the_winning_piece_of_equipment(question):
    first = question("Show the top 3 areas by direct hours")
    result = question("Break down their mandatory jobs by equipment", first)
    assert result["tables"][0]["rows"][0] == ["Unknown", "11,852"]
    assert "without a confirmed equipment tag" in result["facts"][0]["text"]
    assert "showing 8 of 29 groups" in result["tables"][0]["basis"]


def test_grouped_shift_demands_show_the_requested_value_first(question):
    result = question("Which activity has the most worker hours on shift 26?")
    assert result["facts"][0]["text"].startswith("ACT-5A-200 has the most worker hours, 192 of 1,152.")
    assert "12 planned hours per shift" in result["limit"]
