"""Verify the population and unit of every answer, including later clauses and turns."""
from collections import Counter

import pytest

from test_planning_groups import jobs, members, question
from test_planning_meaning import withheld
from test_planning_population import assignments
from test_turnaround_questions import PACK, ask, online, online_app, said, site


@pytest.mark.parametrize("quantity", [
    "estimated worker hours assigned", "estimated worker hours", "estimated assigned hours",
    "estimated crew hours", "estimated person-hours", "estimated labor hours assigned",
    "estimated hours assigned", "assigned worker hours", "estimated worker-hours scheduled",
])
def test_estimated_shift_assignments_keep_both_winners(question, site, quantity):
    answer = question(f"Which activity has the most {quantity} on shift 24?")
    table, = answer["tables"]
    schedule = site.app.state.schedule_client.get_schedule_and_simops()
    hours = Counter()
    for activity, crew in assignments(schedule, 24):
        hours[activity] += crew["people"] * schedule["shift_hours"]
    assert table["title"] == "Crew shifts"
    assert {r[0] for r in table["rows"] if r[-1] == "192"} == {"ACT-5A-150", "ACT-5A-200"}
    ranked = sorted(hours.items(), key=lambda item: (-item[1], item[0]))
    assert [(a, int(h.replace(",", ""))) for a, h in table["rows"]] == ranked[:8]
    assert members(answer) == {f"{team['crew_id']} @ 24" for _, team in assignments(schedule, 24)}
    assert f"{sum(hours.values()):,}" in said(answer)
    assert all(key in said(answer) for key in ("ACT-5A-150", "ACT-5A-200", "192"))
    assert "4,224" not in said(answer)


@pytest.mark.parametrize("measure", ["people", "labor hours"])
@pytest.mark.parametrize("change,point", [
    ("What about ACT-5A-200 on shift 26?", 26), ("What about ACT-5A-200?", 26),
    ("How about ACT-5A-200 on shift 24?", 24), ("ACT-5A-200 instead?", 26),
    ("What about shift 24 for ACT-5A-200?", 24), ("What about task ACT-5A-200?", 26),
    ("And ACT-5A-200?", 26),
])
def test_a_changed_activity_keeps_the_measure_and_shift_until_replaced(question, site, measure, change, point):
    prior = question(f"How many {measure} are assigned to ACT-5A-210 on shift 26?")
    answer = question(change, prior)
    schedule = site.app.state.schedule_client.get_schedule_and_simops()
    teams = [c for k, c in assignments(schedule, point) if k == "ACT-5A-200"]
    amount = sum(c["people"] for c in teams) * (1 if measure == "people" else schedule["shift_hours"])
    assert amount == (16 if measure == "people" else 192)
    assert members(answer) == {f"{c['crew_id']} @ {point}" for c in teams}
    table, = answer["tables"]
    assert table["rows"] == [["Crew shifts", str(amount)]]
    assert "ACT-5A-200" in table["basis"] and f"Shift = {point}" in table["basis"]
    assert "4,224" not in said(answer)
    assert question("What about shift 25?", answer)["tables"] == question(
        f"How many {measure} are assigned to ACT-5A-200 on shift 25?")["tables"]


def test_an_explicit_unit_can_replace_the_prior_one_and_a_fresh_estimate_still_works(question):
    initial = question("How many worker hours are assigned to ACT-5A-210 on shift 26?")
    people = question("What about people assigned to ACT-5A-200 on shift 24?", initial)
    assert people["tables"] == question("How many people are assigned to ACT-5A-200 on shift 24?")["tables"]
    result = question("Which activity has the most estimated hours on shift 24?", people)
    assert "4,224" in said(result) and members(result) == {"ACT-5A-200"}
    assert "whole activity" in result["limit"]


@pytest.mark.parametrize("words", [
    "that have high risk and have over 800 hours", "that have over 800 hours and have high risk",
    "that are high risk and have over 800 hours", "with high risk and over 800 hours",
    "that have over 800 hours and are high risk", "over 800 hours with high risk",
])
@pytest.mark.parametrize("third", ["", " and how many jobs under 500 hours are high risk?"])
def test_a_subject_with_multiple_conditions_is_one_unit(question, site, words, third):
    answer = question(f"How many jobs {words} are mandatory and how many are optional{third or '?'}")
    high = [r for r in jobs(site) if r["rbi_tier"] == "High"]
    expected = [{r["request_id"] for r in high if r["estimate_hours"] > 800 and bool(r["mandatory"]) == required}
                for required in (True, False)]
    assert list(map(len, expected)) == [20, 23]
    if third:
        expected.append({r["request_id"] for r in high if r["estimate_hours"] < 500})
    assert [set(t["records"]) for t in answer["tables"]] == expected


@pytest.mark.parametrize("initial,later", [("over", "under"), ("under", "over")])
def test_each_omitted_subject_belongs_to_the_closest_explicit_group(question, site, initial, later):
    first = f"How many jobs {initial} 500 hours are mandatory and how many are optional"
    third = f"how many jobs {later} 500 hours are high risk"
    two = question(first + "?")
    three = question(first + " and " + third + "?")
    four = question(first + " and " + third + " and how many are mandatory?")
    assert len(two["tables"]) == 2
    assert len(three["tables"]) == 3 and three["tables"][:2] == two["tables"]
    assert len(four["tables"]) == 4 and four["tables"][:3] == three["tables"]
    for table, rule, flag in zip(four["tables"], (initial, initial, later, later), (True, False, None, True), strict=True):
        records = {r["request_id"] for r in jobs(site)
                   if (r["estimate_hours"] > 500 if rule == "over" else r["estimate_hours"] < 500)
                   and (r["rbi_tier"] == "High" if flag is None else bool(r["mandatory"]) == flag)}
        assert set(table["records"]) == records and records


@pytest.mark.parametrize("names,trades", [
    ("scaffolder and pipefitter", {"scaffolder", "pipefitter"}),
    ("pipefitter and scaffolder", {"scaffolder", "pipefitter"}),
    ("pipefitter, scaffolder and millwright", {"scaffolder", "pipefitter", "millwright"}),
    ("pipefitter & millwright", {"pipefitter", "millwright"}),
])
@pytest.mark.parametrize("where", ["all jobs", "jobs that need scaffolding", "mandatory jobs", "those jobs"])
def test_named_crafts_are_separate_facts_on_the_requested_jobs(question, site, names, trades, where):
    selected = question("Show the jobs that need scaffolding")
    linked = set(selected["tables"][-1]["records"])
    assert len(linked) == 74
    prompt = f"How many {names} hours are there for {where}?"
    answer = question(prompt, selected if where == "those jobs" else None)
    expected, records = Counter(), set()
    for r in jobs(site):
        if where in {"jobs that need scaffolding", "those jobs"} and r["request_id"] not in linked:
            continue
        if where == "mandatory jobs" and not r["mandatory"]:
            continue
        for trade in trades:
            amount = r["estimate_hours_by_craft"].get(trade)
            if amount:
                expected[trade] += amount
                records.add(f"{r['request_id']} · {trade}")
    assert set(expected) == trades - ({"millwright"} if where in {"jobs that need scaffolding", "those jobs"} else set())
    for trade in trades - expected.keys():
        assert f"No recorded hours for {trade}" in answer["limit"]
    if where != "all jobs" and where != "mandatory jobs" and "scaffolder" in trades:
        assert expected["scaffolder"] == 17784 and expected["pipefitter"] == 3520
    table = answer["tables"][-1]
    assert table["title"] == "Job and trade lines" and set(table["records"]) == records
    assert {key: int(v.replace(",", "")) for key, v in table["rows"]} == expected
    assert f"{sum(expected.values()):,}" in said(answer)
    assert all(f"{name} {amount:,} h" in said(answer) for name, amount in expected.items())


@pytest.mark.parametrize("prompt", [
    "How many pipefitter hours do those jobs need?", "How many of them are high risk?",
    "Which of these jobs has the most hours?", "What is their total cost?",
    "Group those by tag", "Which has the most hours?",
])
@pytest.mark.parametrize("first,other", [("mandatory", "optional"), ("optional", "mandatory")])
def test_two_independent_lists_require_a_choice(question, first, other, prompt):
    groups = question(f"Show {first} jobs and list {other} jobs")
    left, right = groups["tables"]
    assert not set(left["records"]) & set(right["records"])
    answer = question(prompt, groups)
    withheld(answer)
    assert "list" in answer["limit"].lower()


def test_a_fresh_subject_never_uses_the_last_list_by_default(question):
    prior = question("Show mandatory jobs and list optional jobs")
    prompt = "How many pipefitter hours do mandatory jobs need?"
    assert question(prompt, prior)["tables"] == question(prompt)["tables"]


@pytest.mark.parametrize("axes", [
    "tag and area", "area and tag", "equipment and area", "tag, area", "tag and by area",
    "area then by equipment", "equipment & zone", "tag and risk", "tag and contractor",
])
def test_filtered_regroup_must_account_for_the_complete_grouping(question, axes):
    initial = question("Show the top 3 areas by direct hours")
    rejected = question(f"Break down their mandatory jobs by {axes}", initial)
    withheld(rejected)
    if axes in {"tag and area", "area and tag", "equipment and area"}:
        assert "one grouping" in rejected["limit"]
    single = question("Break down their mandatory jobs by tag", initial)
    assert len(members(single)) == 42 and "27,780" in said(single)


@pytest.mark.parametrize("delimiter", ["; ", ";", ". ", "? ", " and ", ", then ", " and then ", "! ", " / ", " — "])
def test_a_new_command_cannot_turn_into_an_impossible_intersection(question, delimiter):
    first = question("Show the top 3 jobs by cost")
    prompt = f"Which of those jobs are optional{delimiter}count how many of those are mandatory"
    result = question(prompt, first)
    withheld(result)
    assert "first" in result["limit"] and "those" in result["limit"]
    only = question("Which of those jobs are optional?", first)
    assert len(members(only)) == 1
    assert "No matching records" in said(question("How many of those are mandatory?", only))


def test_a_model_cannot_substitute_a_single_trade_or_a_full_activity(online):
    client, _, model = online
    model["topic"] = "analysis"
    for prompt, replacement in (
        ("How many scaffolder and pipefitter hours are there for all jobs?",
         {"source": "labor", "op": "sum", "measure": "hours", "where": ["trade=pipefitter"]}),
        ("Which activity has the most estimated worker hours assigned on shift 24?",
         {"source": "activities", "measure": "hours", "where": ["shift=24"]}),
    ):
        model["proposal"] = {"reads": [replacement]}
        answer = ask(client, prompt, use_live_ai=True, **PACK)
        local = ask(client, prompt, **PACK)
        assert local["tables"] and answer["tables"] == local["tables"]
        assert answer["facts"] == local["facts"] and answer["limit"] == local["limit"]


def test_ambiguous_references_stop_before_the_model(online):
    client, calls, _ = online
    for first, prompt in (
        ("Show mandatory jobs and list optional jobs", "How many pipefitter hours do those jobs need?"),
        ("Show the top 3 areas by direct hours", "Break down their mandatory jobs by tag and area"),
        ("Show the top 3 jobs by cost", "Which of those jobs are optional; count how many of those are mandatory"),
    ):
        prior = ask(client, first, **PACK)
        withheld(ask(client, prompt, turn=prior["turn"], use_live_ai=True, **PACK))
        assert not calls


@pytest.mark.parametrize("prompt,control", [
    ("What about the fewest hours on shift 26?", "Which activity has the fewest worker hours on shift 26?"),
    ("And the most hours on shift 26?", "Which activity has the most worker hours on shift 26?"),
    ("What about estimated worker hours on shift 26?", "Which activity has the most worker hours on shift 26?"),
    ("What about shift 26 by area?", "Which area has the most worker hours on shift 26?"),
    ("What about the fewest people on shift 26?", "Which activity has the fewest people on shift 26?"),
])
def test_assignment_changes_preserve_only_the_omitted_fields(question, prompt, control):
    prior = question("Which activity has the most worker hours on shift 24?")
    response = question(prompt, prior)
    direct = question(control)
    assert direct["tables"] and direct["tables"][0]["title"] == "Crew shifts"
    assert response["tables"] == direct["tables"] and response["facts"] == direct["facts"]


def test_assignment_remembers_the_shift_read_from_the_plan(question):
    first = question("How many people are assigned to ACT-5A-210 on shift 26?")
    second = question("What about ACT-5A-200?", first)
    third = question("How many people work on that shift?", second)
    assert third["tables"] == question("How many people work on shift 26?")["tables"]
    assert third["tables"][0]["rows"] == [["Crew shifts", "96"]]


@pytest.mark.parametrize("first", [
    "How many scaffolder hours are there for all jobs?",
    "How many scaffolder hours are there for jobs that need scaffolding?",
])
def test_changing_the_trade_reuses_the_job_selection(question, first):
    prior = question(first)
    changed = question("And pipefitter hours?", prior)
    direct = question(first.replace("scaffolder", "pipefitter"))
    assert changed["tables"] == direct["tables"] and direct["tables"]


@pytest.mark.parametrize("prompt", [
    "How many jobs that have high risk and have over 800 hours are mandatory; how many are optional?",
    "How many jobs over 800 hours with high risk are mandatory? How many are optional?",
    "How many jobs that have over 800 hours and are high risk are mandatory, how many are optional?",
])
def test_a_count_across_a_punctuation_boundary_is_still_a_count(question, prompt):
    response = question(prompt)
    assert [len(t["records"]) for t in response["tables"]] == [20, 23]
