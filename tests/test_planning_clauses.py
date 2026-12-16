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


@pytest.mark.parametrize("first", [
    "How many people are assigned to ACT-5A-210 on shift 26?",
    "Which activity has the most worker hours on shift 24?",
    "Which area has the fewest people on shift 26?",
    "How many people work in 510-B on shift 26?",
    "How many pipefitters are working on shift 26?",
])
@pytest.mark.parametrize("command", [
    "how many people work on shift 26?", "which activity has the most people on shift 26?",
    "what is the headcount on shift 26?", "how many worker hours on shift 26?",
    "which activity has the fewest worker hours on shift 26?", "how many people on shift 26 by area?",
])
def test_a_complete_crew_question_stands_on_its_own_after_and(question, first, command):
    prior = question(first)
    assert prior["tables"] and prior["tables"][0]["title"] == "Crew shifts"
    fresh = question(command)
    assert fresh["tables"] and len(members(fresh)) == 8
    again = question("And " + command, prior)
    assert again["tables"] == fresh["tables"] and again["facts"] == fresh["facts"]


@pytest.mark.parametrize("unit", ["people", "worker hours"])
@pytest.mark.parametrize("edit,suffix", [
    ("What about all activities on shift 26?", ""),
    ("What about all tasks?", ""),
    ("What about all activities on that shift?", ""),
    ("What about the whole shift?", ""),
    ("What about by activity?", " by activity"),
    ("What about {unit} by activity on that shift?", " by activity"),
    ("And {unit} by task on shift 26?", " by activity"),
])
def test_a_request_for_all_activities_releases_the_previous_task(question, unit, edit, suffix):
    prior = question(f"How many {unit} are assigned to ACT-5A-210 on shift 26?")
    assert len(members(prior)) == 1
    result = question(edit.format(unit=unit), prior)
    fresh = question(f"How many {unit} work on shift 26{suffix}?")
    assert len(members(fresh)) == 8
    assert result["tables"] == fresh["tables"] and result["facts"] == fresh["facts"]
    assert "Activity = ACT-5A-210" not in said(result)


@pytest.mark.parametrize("source", [
    "Show mandatory jobs and list optional jobs",
    "How many jobs are mandatory and how many are optional?",
    "Show optional jobs and list mandatory jobs",
])
@pytest.mark.parametrize("direct", [
    "What are the high-risk jobs?", "What are the mandatory jobs?", "What are the high risk work requests?",
    "What are the high-risk jobs in area 510-B?",
])
def test_a_named_subject_after_two_lists_starts_a_new_lookup(question, source, direct):
    prior = question(source)
    assert len(prior["tables"]) == 2
    expected = question(direct)
    actual = question(direct, prior)
    assert expected["tables"] and actual["tables"] == expected["tables"]
    assert expected["facts"] == actual["facts"]


@pytest.mark.parametrize("prompt", [
    "What are optional?", "Which have high risk?", "How many are mandatory?",
    "And how many are optional?", "What are those jobs?", "Which of them have high risk?",
])
def test_a_bare_predicate_is_still_ambiguous(question, prompt):
    prior = question("Show mandatory jobs and list optional jobs")
    response = question(prompt, prior)
    withheld(response)
    assert "list" in response["limit"].lower()


@pytest.mark.parametrize("sep", [": ", ":", " — ", " – "])
@pytest.mark.parametrize("scope,command,sizes", [
    ("Shift 26", "how many people are assigned?", [8]),
    ("In 510-B", "how many jobs are mandatory and how many are optional?", [13, 19]),
    ("For jobs over 500 hours", "how many are mandatory and how many are optional?", [43, 59]),
])
def test_punctuation_after_a_scope_does_not_create_a_command(question, scope, command, sizes, sep):
    expected = question(scope + ", " + command)
    assert [len(t["records"]) for t in expected["tables"]] == sizes
    result = question(scope + sep + command)
    assert result["tables"] == expected["tables"] and result["facts"] == expected["facts"]


@pytest.mark.parametrize("sep", [": ", ":", " — "])
def test_a_colon_between_commands_still_separates_them(question, sep):
    prior = question("Show the top 3 jobs by cost")
    reply = question(f"Which of those jobs are optional{sep}count how many of those are mandatory", prior)
    withheld(reply)
    assert "first" in reply["limit"] and "those" in reply["limit"]


def test_a_total_cannot_inherit_the_only_assigned_task_from_a_model(online):
    client, _, model = online
    prior = ask(client, "How many people are assigned to ACT-5A-210 on shift 26?", **PACK)
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "coverage", "op": "sum", "measure": "people",
                                    "where": ["activity=ACT-5A-210", "shift=26"]}]}
    for edit in ("What about all activities on shift 26?", "And how many people work on shift 26?"):
        answer = ask(client, edit, turn=prior["turn"], use_live_ai=True, **PACK)
        assert answer["tables"][0]["rows"] == [["Crew shifts", "96"]]
        assert len(members(answer)) == 8


@pytest.mark.parametrize("edit,control", [
    ("What about all the activities on shift 26?", "How many people work on shift 26?"),
    ("And the total staff for shift 26?", "How many people work on shift 26?"),
    ("What about the shift total?", "How many people work on shift 26?"),
    ("What about the total for shift 26?", "How many people work on shift 26?"),
    ("What about all hours on shift 26?", "How many worker hours on shift 26?"),
    ("What about shift 26 in 510-B?", "How many people work in 510-B on shift 26?"),
    ("What about area 510-C on that shift?", "How many people work in 510-C on shift 26?"),
    ("What about the total number of people assigned across all activities on shift 26?",
     "How many people work on shift 26?"),
])
def test_an_explicit_shift_or_area_total_replaces_a_single_task(question, edit, control):
    prior = question("How many people are assigned to ACT-5A-210 on shift 26?")
    result = question(edit, prior)
    direct = question(control)
    assert direct["tables"] and result["tables"] == direct["tables"]
    assert result["facts"] == direct["facts"]


@pytest.mark.parametrize("edit", [
    "What about all shifts?", "What about all shifts for ACT-5A-200?",
    "What about people on all shifts?", "And how many worker hours are assigned to that activity?",
    "And how many worker hours are assigned to the task?",
])
def test_a_previous_shift_cannot_fill_an_unresolved_selection(question, edit):
    prior = question("How many people are assigned to ACT-5A-210 on shift 26?")
    withheld(question(edit, prior))


def test_a_breakdown_of_area_staffing_stays_within_the_area(question):
    prior = question("How many people work in 510-B on shift 26?")
    prompt = "How many people by activity in 510-B on shift 26?"
    breakdown = question("What about by activity?", prior)
    assert members(prior) == members(breakdown)
    assert breakdown["tables"] == question(prompt)["tables"]


@pytest.mark.parametrize("edit,direct", [
    ("What about 510-B?", "Which activity has the most people in 510-B on shift 26?"),
    ("What about 510-B on shift 26?", "Which activity has the most people in 510-B on shift 26?"),
    ("What about area 510-C on that shift?", "Which activity has the most people in 510-C on shift 26?"),
    ("What about the fewest people in 510-B on shift 26?", "Which activity has the fewest people in 510-B on shift 26?"),
    ("What about the total in 510-B on shift 26?", "How many people work in 510-B on shift 26?"),
    ("What about ACT-5A-210?", "How many people are assigned to ACT-5A-210 on shift 26?"),
])
def test_a_new_area_keeps_the_ranking_unless_a_total_is_requested(question, edit, direct):
    prior = question("Which activity has the most people on shift 26?")
    result = question(edit, prior)
    fresh = question(direct)
    assert result["tables"] == fresh["tables"] and fresh["tables"]
    assert result["facts"] == fresh["facts"]


@pytest.mark.parametrize("scope,totals", [
    ("For jobs which are high risk", [64, 39]),
    ("For jobs which have over 500 hours", [43, 59]),
    ("For jobs which are high risk and have over 800 hours", [20, 23]),
    ("For the work list", [87, 113]),
])
@pytest.mark.parametrize("separator", [": ", ":", " — "])
def test_a_relative_clause_does_not_start_a_command(question, scope, totals, separator):
    command = "how many are mandatory and how many are optional?"
    plain = question(scope + ", " + command)
    actual = question(scope + separator + command)
    assert [len(t["records"]) for t in actual["tables"]] == totals
    assert actual["tables"] == plain["tables"] and actual["facts"] == plain["facts"]


@pytest.mark.parametrize("intro", [
    "Which jobs are high risk?", "Show high risk jobs.", "List high risk jobs, then",
    "What are the high risk jobs?", "Show high risk jobs and", "Which jobs are high risk in 510-B?",
])
@pytest.mark.parametrize("tail", [
    "How many are mandatory?", "How many are mandatory and how many are optional?",
    "How many of those are mandatory and how many are optional?",
])
def test_a_list_is_the_subject_of_its_following_counts(question, site, intro, tail):
    response = question(intro + " " + tail)
    first, *rest = response["tables"]
    population = {j["request_id"] for j in jobs(site) if j["rbi_tier"] == "High"
                  and ("510-B" not in intro or j["area"] == "510-B")}
    required = {j["request_id"] for j in jobs(site) if j["mandatory"]}
    assert set(first["records"]) == population
    expected = [population & required]
    if "optional" in tail:
        expected.append(population - required)
    assert [set(t["records"]) for t in rest] == expected
    if "510-B" not in intro:
        assert len(expected[0]) == 64


@pytest.mark.parametrize("command", [
    "Show the top 3 jobs by cost. How many are optional?",
    "Show the top 3 jobs by cost and how many are optional?",
    "Show the top 3 jobs by cost. How many of those are optional?",
])
def test_an_omitted_subject_after_a_ranking_counts_only_the_ranked_jobs(question, command):
    ranked, count = question(command)["tables"]
    assert len(ranked["rows"]) == 3
    assert count["records"] == ["WR-5A-0012"] and count["rows"][0][-1] == "1"


@pytest.mark.parametrize("tail", ["How many are mandatory?", "How many of them are high risk?"])
def test_a_second_list_makes_an_unqualified_count_ambiguous(question, tail):
    response = question("Show mandatory jobs and list optional jobs. " + tail)
    withheld(response)


def test_a_new_noun_after_a_list_can_start_a_separate_population(question):
    first, second = question("Which jobs are high risk? How many jobs are mandatory?")["tables"]
    assert len(first["records"]) == 103 and len(second["records"]) == 87


@pytest.mark.parametrize("area", ["510-B", "510-C"])
@pytest.mark.parametrize("first,edit", [
    ("How many pipefitters are working on shift 26?", "What about {area}?"),
    ("How many pipefitters are working on shift 26?", "And {area} on shift 26?"),
    ("How many people work in {area} on shift 26?", "What about pipefitters on shift 26?"),
    ("How many people work in {area} on shift 26?", "What about pipefitters?"),
    ("How many people work in {area} on shift 26?", "And the pipefitters?"),
])
def test_an_edited_crew_count_needs_both_the_location_and_the_craft(question, first, edit, area):
    prior = question(first.format(area=area))
    changed = question(edit.format(area=area), prior)
    direct = question(f"How many pipefitters work in {area} on shift 26?")
    if area == "510-B":
        assert direct["tables"][0]["rows"] == [["Crew shifts", "10"]]
    else:
        assert "No matching records" in said(direct)
    assert changed["tables"] == direct["tables"] and changed["facts"] == direct["facts"]


def test_a_crew_total_can_change_units_without_losing_the_task(question):
    initial = question("How many people are assigned to ACT-5A-210 on shift 26?")
    hours = question("What about the total hours?", initial)
    assert hours["tables"][0]["rows"] == [["Crew shifts", "72"]]
    assert members(hours) == members(initial)
    entire = question("What about the whole shift?", hours)
    assert entire["tables"][0]["rows"] == [["Crew shifts", "1,152"]]


def test_a_new_trade_does_not_widen_an_area_after_two_edits(question):
    first = question("How many pipefitters are working on shift 26?")
    here = question("What about 510-B?", first)
    all_trades = question("What about all people in 510-B on shift 26?", here)
    assert all_trades["tables"][0]["rows"] == [["Crew shifts", "24"]]
    again = question("What about pipefitters?", all_trades)
    assert again["tables"] == here["tables"]
    assert again["tables"][0]["rows"] == [["Crew shifts", "10"]]


@pytest.mark.parametrize("first", [
    "In 510-B which jobs are high risk?", "In 510-B show high risk jobs.",
    "In 510-B, which jobs are high risk?", "In 510-B: which jobs are high risk?",
])
def test_a_complete_scoped_command_keeps_its_own_result(question, first):
    response = question(first + " How many are mandatory?")
    selected, counted = response["tables"]
    assert len(selected["records"]) == 18 and len(counted["records"]) == 11
    assert set(counted["records"]) < set(selected["records"])


@pytest.mark.parametrize("first", [
    "How much do the high-risk jobs cost?", "What are the total hours for high risk jobs?",
    "How many high risk jobs?", "What are the total hours by area for the high-risk jobs?",
    "Which area has the most high-risk jobs?", "In 510-B how much do high-risk jobs cost?",
])
@pytest.mark.parametrize("tail", [
    "How many are mandatory?", "How many are mandatory and how many are optional?",
])
def test_a_total_or_winning_group_supplies_the_records_for_an_omitted_count(question, site, first, tail):
    result = question(first + " " + tail)
    summary, *counts = result["tables"]
    high = [j for j in jobs(site) if j["rbi_tier"] == "High"]
    if "510-B" in first:
        high = [j for j in high if j["area"] == "510-B"]
    assert set(summary["records"]) == {j["request_id"] for j in high}
    if first.startswith("Which area"):
        sizes = Counter(j["area"] for j in high)
        high = [j for j in high if sizes[j["area"]] == max(sizes.values())]
        assert len(high) == 22
    flags = [True, False] if "optional" in tail else [True]
    expected = [{j["request_id"] for j in high if bool(j["mandatory"]) == flag} for flag in flags]
    assert [set(t["records"]) for t in counts] == expected
    if first.startswith("Which area"):
        assert len(expected[0]) == 10
    elif "510-B" not in first:
        assert len(expected[0]) == 64


@pytest.mark.parametrize("lead,expected", [
    ("High risk jobs", [64, 39]), ("Jobs over 500 hours", [43, 59]),
    ("High risk jobs in 510-B", [11, 7]), ("510-B", [13, 19]), ("Area 510-B", [13, 19]),
])
@pytest.mark.parametrize("sep", [": ", ", ", " — "])
@pytest.mark.parametrize("noun", [" jobs", ""])
def test_a_caption_qualifies_every_count_below_it(question, lead, expected, sep, noun):
    result = question(f"{lead}{sep}how many{noun} are mandatory and how many are optional?")
    assert [len(t["records"]) for t in result["tables"]] == expected
    assert not (set(result["tables"][0]["records"]) & set(result["tables"][1]["records"]))


@pytest.mark.parametrize("edit", [
    "What about all staff in 510-B?", "What about all personnel in 510-B?",
    "What about all workers in 510-B?", "What about the total in 510-B?",
    "What about the total in 510-B on shift 26?", "What about the total staff in 510-B?",
    "What about all people in 510-B?", "What about all persons in 510-B?",
])
def test_an_explicit_area_total_releases_the_previous_craft(question, edit):
    initial = question("How many pipefitters are working on shift 26?")
    area = question(edit, initial)
    direct = question("How many people work in 510-B on shift 26?")
    assert direct["tables"][0]["rows"] == [["Crew shifts", "24"]]
    assert area["tables"] == direct["tables"] and area["facts"] == direct["facts"]


@pytest.mark.parametrize("prompt,amount", [
    ("Shift 26 in 510-B: how many people are assigned?", "24"),
    ("Area 510-B: how many jobs are high risk?", "18"),
])
def test_a_compound_shift_or_area_caption_is_one_scope(question, prompt, amount):
    table, = question(prompt)["tables"]
    assert table["rows"][0][-1] == amount


def test_a_total_for_a_new_task_can_change_craft_without_losing_the_shift(question):
    initial = question("How many pipefitters are working on shift 26?")
    updated = question("What about the total number of people on ACT-5A-210?", initial)
    direct = question("How many people are assigned to ACT-5A-210 on shift 26?")
    assert updated["tables"] == direct["tables"] and members(updated) == {"U5A-210-N1 @ 26"}
