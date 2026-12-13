"""The subject, scope and unit of each comparison come from the words the planner used."""
from collections import Counter

import pytest

from test_planning_groups import jobs, members, question
from test_planning_meaning import withheld
from test_turnaround_questions import PACK, ask, online, online_app, said, site


@pytest.mark.parametrize("prompt", [
    "What is the cost of the top 3 jobs by hours with the lowest cost?",
    "Show the top 3 jobs by hours that have the highest cost",
    "Show the top 3 jobs by hours with the highest hours",
    "What are the hours of the bottom three jobs by cost with the most hours?",
    "What is the float of the five activities with the most hours and the least float?",
    "Show the 3 most expensive requests with the fewest hours",
    "Which job has the lowest cost in the top 3 by hours?",
    "Show the top 3 jobs with the lowest hours",
    "Show the bottom 3 activities by hours with the highest float",
    "How many of the three jobs on the work list with the most hours are mandatory?",
    "How many of the 3 jobs in the intake with the most hours are mandatory?",
    "Which of the three requests on the work list ranked by hours are mandatory?",
    "Of the three jobs on the work list that have the most hours, which are mandatory?",
    "Which of the three jobs in 510-A with the lowest cost need the most hours?",
    "Which of those three jobs in our register with the most hours are mandatory?",
    "Which of these three jobs on the work list by hours are mandatory?",
])
def test_a_second_selection_does_not_reorder_or_reuse_the_first(question, prompt):
    for prior in (None, question("Show the top 3 jobs by cost")):
        result = question(prompt, prior)
        withheld(result)
        assert "first" in result["limit"] and "those" in result["limit"]


@pytest.mark.parametrize("prompt", [
    "How many of the three jobs on the work list with the most hours are mandatory?",
    "What is the cost of the top 3 jobs by hours with the lowest cost?",
    "How many IOW signals had an event?",
    "Which area has the highest scaffold cost for jobs that need scaffolding?",
])
def test_unresolved_scope_never_falls_back_to_a_selected_record_or_a_model(online, prompt):
    client, calls, _ = online
    for turn in (None, ""):
        for live in (True, False):
            withheld(ask(client, prompt, turn=turn, use_live_ai=live, **PACK))
            assert not calls


def test_two_steps_preserve_both_rank_and_display_and_the_issued_unit(question, site):
    result = question("What is the cost of the top 3 jobs by hours?")
    top = sorted(jobs(site), key=lambda r: (-r["estimate_hours"], r["request_id"]))[:3]
    assert members(result) == {r["request_id"] for r in top}
    assert "$1,202,540" in result["facts"][0]["text"]
    cheapest = question("Which of the three jobs costs the least?", result)
    assert members(cheapest) == {"WR-5A-0199"} and "$359,140" in cheapest["facts"][0]["text"]
    assert all(r["mandatory"] for r in top)
    assert members(question("How many of those jobs are mandatory?", result)) == members(result)
    assert question("Show the three jobs with the fewest hours")["tables"] == question(
        "Show the bottom three jobs by hours")["tables"]


def winning_ids(data, field, choose, key):
    extreme = choose(row[field] for row in data)
    return {row[key] for row in data if row[field] == extreme}


@pytest.mark.parametrize("qualifier,required", [
    ("For optional jobs", False), ("Among the optional work requests", False),
    ("For mandatory jobs", True), ("For the mandatory requests", True),
])
@pytest.mark.parametrize("operation,field", [("hours", "estimate_hours"), ("cost", "estimate_cost_usd")])
def test_a_leading_work_filter_applies_to_both_comparisons(question, site, qualifier, required, operation, field):
    issued = [row for row in jobs(site) if bool(row["mandatory"]) == required]
    answer = question(f"{qualifier}, which job has the highest {operation} and which job has the lowest {operation}?")
    first, second = answer["tables"]
    for table, choose in ((first, max), (second, min)):
        assert set(table["records"]) == winning_ids(issued, field, choose, "request_id")
        assert "Mandatory = " + ("yes" if required else "no") in table["basis"]
    if not required and operation == "hours":
        assert second["records"] == ["WR-5A-0088"]


@pytest.mark.parametrize("text", [
    "For optional jobs, which job has the most hours and which job has the fewest hours?",
    "Among optional jobs which job has the most hours and which job has the fewest hours?",
    "For optional jobs, which job has the most hours and which has the fewest hours?",
    "For optional jobs, which job has the most hours and which task has the least float?",
])
def test_comparison_cannot_switch_to_the_whole_register_or_a_different_one(question, text):
    result = question(text)
    if "task" in text:
        withheld(result)
    else:
        assert len(result["tables"]) == 2
        assert result["tables"][1]["records"] == ["WR-5A-0088"]


@pytest.mark.parametrize("point", ["On shift 26", "During shift 26", "For shift 26", "On shift 24"])
def test_rank_activities_on_a_shift_not_the_crews_or_the_whole_schedule(question, site, point):
    shift = int(point.split()[-1])
    scheduled = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    active = [r for r in scheduled if shift in r["scheduled_shifts"]]
    answer = question(f"{point}, which activity has the most hours and which activity has the least float?")
    hours, slack = answer["tables"]
    for table, field, choose in ((hours, "estimated_manhours", max), (slack, "total_float_hours", min)):
        assert table["title"] == "Scheduled activities"
        assert set(table["records"]) == winning_ids(active, field, choose, "activity_id")
        assert f"Shift = {shift}" in table["basis"]
    if shift == 26:
        assert hours["records"] == ["ACT-5A-200"] and slack["records"] == ["ACT-5A-110"]


@pytest.mark.parametrize("prompt", [
    "Which activity has the most hours on shift 26?",
    "On shift 26, which activity has the most hours?",
    "Which activity on shift 26 has the most hours?",
])
def test_shift_qualifies_the_activity(prompt, question):
    result = question(prompt)
    assert members(result) == {"ACT-5A-200"}
    assert result["tables"][0]["title"] == "Scheduled activities"


@pytest.mark.parametrize("prompt", [
    "Break down their jobs by equipment",
    "Break that down by equipment for those jobs",
    "Break down their requests by equipment",
    "Group their work requests by tag",
    "Split their tickets by equipment",
    "Split them by equipment for these requests",
    "Group by equipment for the same work requests",
    "Break it down by equipment for those jobs please",
    "Show those jobs by equipment",
])
@pytest.mark.parametrize("unit,field", [("hours", "estimate_hours"), ("cost", "estimate_cost_usd")])
def test_presenting_the_same_jobs_preserves_measure_and_membership(question, site, prompt, unit, field):
    rows = jobs(site)
    totals = Counter()
    for row in rows:
        totals[row["area"]] += row[field]
    areas = {a for a, _ in totals.most_common(3)}
    selected = [row for row in rows if row["area"] in areas]
    amount = sum(row[field] for row in selected)
    prior = question(f"Show the top 3 areas by direct {unit}")
    response = question(prompt, prior)
    assert members(response) == {r["request_id"] for r in selected}
    assert f"{amount:,}" in response["facts"][0]["text"]
    if unit == "hours":
        assert (len(selected), amount) == (117, 68876)
    assert response["tables"] == question("Break that down by equipment", prior)["tables"]


def test_explicit_count_still_replaces_the_previous_sum(question):
    prior = question("Show the top 3 areas by direct hours")
    count = question("Count their jobs by equipment", prior)
    assert len(members(count)) == 117
    assert count["tables"][0]["columns"][-1] == "Count"
    for prompt in ("Break that down by equipment for those activities",
                   "Break down their activities by equipment"):
        withheld(question(prompt, prior))


@pytest.mark.parametrize("prompt", [
    "Which area has the highest scaffold cost for jobs that need scaffolding?",
    "Which area has the highest scaffolding cost for jobs with a shared scaffold?",
    "Show the shared scaffold charge for jobs that require scaffolding",
    "How much is the cost of scaffolding for requests that use a scaffold?",
    "What is the cost of the scaffold for jobs that need scaffolding?",
    "What does scaffolding cost for mandatory jobs that require a scaffold?",
    "What is the scaffold cost for optional jobs?",
])
def test_a_setup_price_cannot_become_the_price_of_the_work_using_it(question, prompt):
    result = question(prompt)
    withheld(result)
    assert "scaffold" in result["limit"].lower() and "direct" in result["limit"].lower()


def test_separate_setup_cost_and_job_cost_are_still_available(question):
    shared = question("Which area has the highest scaffold cost?")
    assert shared["tables"][0]["rows"][0] == ["510-E", "$335,400"]
    direct = question("Which area has the highest direct cost for jobs that need scaffolding?")
    assert direct["tables"][-1]["rows"][0] == ["510-B", "$5,541,420"]


@pytest.mark.parametrize("text", [
    "How many IOW signals had an event?", "How many signals had events?",
    "Which IOW signals did not have an event?", "How many IOW signals had no events?",
    "How many instruments recorded an event?", "How many IOW signals have had events?",
    "How many IOW signals had at least one event?", "Show operating signals without events",
    "How many IOW events per instrument?", "Which IOW signals had exactly one event?",
])
def test_unidentified_event_cannot_become_a_signal_count(question, text):
    result = question(text)
    withheld(result)
    assert "signal" in result["limit"].lower()


def test_event_follow_up_requires_a_measurable_predicate(question):
    signals = question("Show operating signals")
    for prompt in ("How many of those had an event?", "Which of those had no events?"):
        withheld(question(prompt, signals))
    positive = question("How many signals recorded an excursion?")
    assert len(members(positive)) == 8
    assert "Excursion hours > 0" in positive["tables"][0]["basis"]


@pytest.mark.parametrize("text", [
    "Which task has the most estimated hours and which has the least float on shift 26?",
    "Which activity on shift 26 has the most hours and which has the least float?",
    "Which job has the most hours and which job has the fewest hours for optional jobs?",
    "Which optional job has the most hours and which job has the fewest hours?",
    "Which mandatory job has the most hours and which job has the fewest hours?",
])
def test_partial_shared_filter_needs_an_explicit_scope_for_both_comparisons(question, text):
    withheld(question(text))


def test_independent_second_question_cannot_restrict_the_first(question, site):
    whole, optional = question(
        "Which job has the lowest hours and what are the total hours of optional jobs?")["tables"]
    all_jobs = jobs(site)
    assert set(whole["records"]) == winning_ids(all_jobs, "estimate_hours", min, "request_id")
    assert set(optional["records"]) == {r["request_id"] for r in all_jobs if not r["mandatory"]}
    assert f'{sum(r["estimate_hours"] for r in all_jobs if not r["mandatory"]):,}' in str(optional["rows"])


@pytest.mark.parametrize("text", [
    "Break down the jobs by equipment", "Break this down by equipment for the jobs in those areas",
    "Group by equipment for jobs in those areas", "Split the work requests by equipment",
    "Show the breakdown by equipment for their jobs", "Break it down for those jobs by equipment",
])
def test_group_qualifier_keeps_the_original_measure(question, text):
    first = question("Show the top 3 areas by direct hours")
    answer = question(text, first)
    assert len(members(answer)) == 117
    assert answer["tables"] == question("Break that down by equipment", first)["tables"]


@pytest.mark.parametrize("prompt", [
    "What is the shared cost for the jobs with scaffolding?",
    "Which area has the highest shared setup cost for requests that need scaffolding?",
    "How much is the shared charge for jobs with a scaffold?",
    "What is the scaffold price per job for jobs with scaffolding?",
])
def test_a_charge_on_a_shared_resource_is_not_a_whole_work_request(question, prompt):
    result = question(prompt)
    withheld(result)
    assert "scaffold" in result["limit"].lower()


@pytest.mark.parametrize("predicate,positive", [
    ("show an excursion", True), ("reported an excursion", True),
    ("saw excursions", True), ("experienced an excursion", True),
    ("did not have an excursion", False), ("showed no excursions", False),
])
def test_a_signal_predicate_cannot_disappear_from_the_count(question, predicate, positive):
    result = question(f"How many IOW signals {predicate}?")
    assert len(members(result)) == (8 if positive else 3)
    assert result["tables"] == question("How many IOW signals " + (
        "had an excursion?" if positive else "had no excursions?"))["tables"]


@pytest.mark.parametrize("prompt", [
    "For those jobs, which has the most hours and which has the lowest cost?",
    "Which of those jobs has the most hours and which has the lowest cost?",
    "Which of those jobs has the most hours and which of those jobs has the lowest cost?",
    "For these jobs, which job has the most hours and which job has the lowest cost?",
    "Of those, which has the most hours and which has the lowest cost?",
    "Among those jobs which has the most hours and which has the lowest cost?",
    "Which of them has the most hours and which one has the lowest cost?",
    "Which of the three jobs has the most hours and which has the lowest cost?",
    "Which of those three jobs has the most hours and which job has the lowest cost?",
])
@pytest.mark.parametrize("scope", ["", " in 510-C"])
def test_parallel_extremes_both_use_the_displayed_selection(question, site, prompt, scope):
    rows = [job for job in jobs(site) if not scope or job["area"] == "510-C"]
    selected = sorted(rows, key=lambda r: (-r["estimate_cost_usd"], r["request_id"]))[:3]
    first = question("Show the top 3 jobs by cost" + scope)
    assert {r["request_id"] for r in selected} == {row[0] for row in first["tables"][0]["rows"]}
    high, low = question(prompt, first)["tables"]
    assert set(high["records"]) == winning_ids(selected, "estimate_hours", max, "request_id")
    assert set(low["records"]) == winning_ids(selected, "estimate_cost_usd", min, "request_id")
    if not scope:
        assert high["records"] == ["WR-5A-0152"] and low["records"] == ["WR-5A-0012"]


@pytest.mark.parametrize("prompt", [
    "Of those, how many are mandatory and how many are optional?",
    "For those jobs, how many are mandatory and how many are optional?",
    "How many of those jobs are mandatory and how many are optional?",
    "How many of the three jobs are mandatory and how many are optional?",
    "Of them, how many are mandatory and how many are optional?",
    "Of these, how many are mandatory and how many are optional?",
])
def test_parallel_counts_partition_one_selection(question, site, prompt):
    selected = sorted(jobs(site), key=lambda r: (-r["estimate_cost_usd"], r["request_id"]))[:3]
    first = question("Show the top 3 jobs by cost")
    for reverse in (False, True):
        text = prompt.replace("mandatory", "other").replace("optional", "mandatory").replace(
            "other", "optional") if reverse else prompt
        tables = question(text, first)["tables"]
        assert len(tables) == 2
        for table, required in zip(tables, (not reverse, reverse)):
            assert set(table["records"]) == {r["request_id"] for r in selected if bool(r["mandatory"]) == required}
            assert table["rows"][0][-1] == ("2" if required else "1")


@pytest.mark.parametrize("prompt", [
    "For those activities, which has the most hours and which has the least float?",
    "Which of these activities has the most hours and which has the least float?",
    "Which of those has the most hours and which activity has the least float?",
])
def test_parallel_rankings_reuse_the_same_scheduled_activities(question, site, prompt):
    activities = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    selected = sorted(activities, key=lambda r: (-r["estimated_manhours"], r["activity_id"]))[:5]
    prior = question("Show the top 5 activities by hours")
    hours, slack = question(prompt, prior)["tables"]
    assert set(hours["records"]) == winning_ids(selected, "estimated_manhours", max, "activity_id")
    assert set(slack["records"]) == winning_ids(selected, "total_float_hours", min, "activity_id")


def test_an_explicit_chain_still_narrows_the_first_answer(question, site):
    original = question("Show the top 3 jobs by cost")
    result = question("How many jobs in 510-C are high risk and how many of those are mandatory?", original)
    group = [r for r in jobs(site) if r["area"] == "510-C" and r["rbi_tier"] == "High"]
    risk, mandatory = result["tables"]
    assert set(risk["records"]) == {r["request_id"] for r in group}
    assert set(mandatory["records"]) == {r["request_id"] for r in group if r["mandatory"]}


@pytest.mark.parametrize("prompt", [
    "Of those jobs, what are the total hours and what is the total cost?",
    "What are the total hours for those jobs and what is their total cost?",
    "Of those jobs, how many are mandatory and what is the total cost?",
    "Of those, how many are mandatory, how many are optional?",
])
def test_two_quantities_cannot_collapse_into_one_table(question, site, prompt):
    group = sorted(jobs(site), key=lambda r: (-r["estimate_cost_usd"], r["request_id"]))[:3]
    first = question("Show the top 3 jobs by cost")
    left, right = question(prompt, first)["tables"]
    assert set(left["records"]) == {r["request_id"] for r in group if "mandatory" not in prompt or r["mandatory"]}
    assert set(right["records"]) == {r["request_id"] for r in group if "optional" not in prompt or not r["mandatory"]}
    if "hours" in prompt:
        assert f'{sum(r["estimate_hours"] for r in group):,}' in str(left["rows"])
    if "cost" in prompt:
        assert "$1,246,320" in str(right["rows"])


def test_a_present_status_and_a_shift_headcount_keep_their_units(question):
    signals = question("Which IOW signals show critical status?")
    assert len(members(signals)) == 3
    assert members(signals) == members(question("Which IOW signals are critical?"))
    coverage = question("How many people are working on tasks on shift 26?")
    assert coverage["tables"] == question("How many people are working on shift 26?")["tables"]
    assert "total people 96" in said(coverage)
    withheld(question("How many people are working on critical tasks on shift 26?"))


def test_the_two_directions_in_a_float_ranking_offer_a_concrete_way_forward(question):
    answer = question("Show the top 5 activities with the least float")
    withheld(answer)
    assert "bottom" in answer["limit"] and "float" in answer["limit"]
    assert question("Show the bottom 5 activities by float")["tables"] == question(
        "Show the five activities with the least float")["tables"]


@pytest.mark.parametrize("prompt", [
    "What do jobs needing scaffolding cost?", "What do jobs that need scaffolding cost?",
    "How much do jobs requiring a scaffold cost?",
])
def test_the_cost_of_whole_jobs_is_separate_from_a_scaffold_charge(question, site, prompt):
    table = question(prompt)["tables"][-1]
    rows = [r for r in jobs(site) if r["request_id"] in table["records"]]
    assert len(rows) == 74
    assert f'${sum(r["estimate_cost_usd"] for r in rows):,}' in str(table["rows"])


@pytest.mark.parametrize("population", ["", "For optional jobs, "])
@pytest.mark.parametrize("prompt,left,right", [
    ("Which area has the highest cost and which has the lowest cost?", "cost", "cost"),
    ("Which area has the most hours and which has the fewest hours?", "hours", "hours"),
    ("Which area has the most hours and which has the lowest cost?", "hours", "cost"),
    ("Which zone has the most hours and which has the lowest cost?", "hours", "cost"),
    ("Which area has the most hours and which area has the lowest cost?", "hours", "cost"),
])
def test_two_area_rankings_keep_both_area_totals(question, site, population, prompt, left, right):
    selection = [r for r in jobs(site) if not population or not r["mandatory"]]
    answer = question(population + prompt)
    first, second = answer["tables"]
    for table, measure, choose in ((first, left, max), (second, right, min)):
        sums = Counter()
        for row in selection:
            sums[row["area"]] += row["estimate_hours" if measure == "hours" else "estimate_cost_usd"]
        assert len(sums) == 7 and "by area" in table["basis"]
        assert {k: int(v.replace(",", "").lstrip("$")) for k, v in table["rows"]} == sums
        assert table["rows"][0][0] == choose(sums, key=sums.get)


def test_the_previous_area_ranking_is_not_a_job_ranking(question, site):
    prior = question("Show the top 3 areas by direct hours")
    hours, costs = question("Of those areas, which has the most hours and which has the lowest cost?", prior)["tables"]
    totals = Counter()
    for row in jobs(site):
        totals[row["area"]] += row["estimate_hours"]
    areas = {name for name, _ in totals.most_common(3)}
    for table in (hours, costs):
        assert {r[0] for r in table["rows"]} == areas
    assert hours["rows"][0][0] == "510-B"
    assert costs["rows"][0][0] == min(areas, key=lambda a: sum(
        row["estimate_cost_usd"] for row in jobs(site) if row["area"] == a))


@pytest.mark.parametrize("text", [
    "Which area has the highest cost and which has the lowest average cost?",
    "Which area has the most hours and which job has the lowest cost?",
    "Which area has the most jobs and which has the fewest hours?",
])
def test_an_ambiguous_change_of_group_or_operation_needs_separate_questions(question, text):
    withheld(question(text))


@pytest.mark.parametrize("prompt", [
    "Of those, how many are high risk and how many of those are mandatory?",
    "Of those, how many are optional and how many of those are mandatory?",
    "Of these, how many are mandatory and how many of them are optional?",
    "For those jobs, how many are high risk and how many of these are mandatory?",
    "Of those, how many are optional and how much do those jobs cost?",
    "How many of those jobs are mandatory and what is the total cost of those jobs?",
    "How many of those jobs are mandatory and how many of them have over 500 hours?",
])
def test_a_second_reference_after_a_count_needs_two_steps(question, prompt):
    prior = question("Show the top 3 jobs by cost")
    result = question(prompt, prior)
    withheld(result)
    assert "first" in result["limit"] and "those" in result["limit"]


def test_a_count_in_the_next_turn_uses_the_selected_subset(question):
    prior = question("Show the top 3 jobs by cost")
    selected = question("Of those jobs, how many are optional?", prior)
    assert members(selected) == {"WR-5A-0012"}
    assert members(question("How many of those have over 500 hours?", selected)) == members(selected)
