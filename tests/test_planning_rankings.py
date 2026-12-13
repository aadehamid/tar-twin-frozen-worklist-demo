"""A ranking names the rows, a requested attribute names the value to report."""
from collections import Counter

import pytest

from test_planning_groups import jobs, members, question
from test_planning_meaning import withheld
from test_planning_references import ERP
from test_turnaround_questions import PACK, ask, online, online_app, said, site


@pytest.mark.parametrize("prompt,key,sign", [
    ("What is the cost of the top 3 jobs by hours in 510-C?", "estimate_hours", -1),
    ("Show the prices of the top 3 work requests by direct hours in 510-C", "estimate_hours", -1),
    ("What is the cost of the bottom 3 jobs by hours in 510-C?", "estimate_hours", 1),
    ("Show hours for the top 3 jobs by cost in 510-C", "estimate_cost_usd", -1),
    ("Show hours for the bottom 3 jobs by cost in 510-C", "estimate_cost_usd", 1),
    ("What are the hours of the 3 most expensive jobs in 510-C?", "estimate_cost_usd", -1),
])
def test_rank_and_display_are_distinct_on_every_turn(question, site, prompt, key, sign):
    eligible = [r for r in jobs(site) if r["area"] == "510-C"]
    selected = sorted(eligible, key=lambda row: (sign * row[key], row["request_id"]))[:3]
    hours = sum(r["estimate_hours"] for r in selected)
    cost = sum(r["estimate_cost_usd"] for r in selected)
    if key == "estimate_hours" and sign == -1:
        assert (selected[2]["request_id"], hours, cost) == ("WR-5A-0029", 3332, 809720)
    answer = question(prompt)
    ids = {r["request_id"] for r in selected}
    assert members(answer) == ids
    table = answer["tables"][0]
    assert [r[0] for r in table["rows"]] == [r["request_id"] for r in selected]
    for row, job in zip(table["rows"], selected, strict=True):
        fields = dict(zip(table["columns"], row, strict=True))
        assert fields["Hours"] == f"{job['estimate_hours']:,}"
        assert fields["Cost (USD)"] == f"${job['estimate_cost_usd']:,}"
    display = f"{cost:,}" if key == "estimate_hours" else f"{hours:,}"
    assert display in answer["facts"][0]["text"]
    for text, amount in (("What are their total hours?", f"{hours:,}"), ("What is their total cost?", f"{cost:,}")):
        follow = question(text, answer)
        assert members(follow) == ids and amount in said(follow)
    assert members(question("How many of those are mandatory?", answer)) == {
        row["request_id"] for row in selected if row["mandatory"]}


def test_two_independent_rankings_use_their_own_direction_and_measure(question, site):
    requests = jobs(site)
    activities = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    for prompt, rows, key, primary, secondary in (
        ("Which job has the most hours and which job has the fewest hours?",
         requests, "request_id", "estimate_hours", "estimate_hours"),
        ("Which activity has the most hours and which activity has the least float?",
         activities, "activity_id", "estimated_manhours", "total_float_hours"),
    ):
        first, last = question(prompt)["tables"]
        assert set(first["records"]) == {r[key] for r in rows if r[primary] == max(v[primary] for v in rows)}
        assert set(last["records"]) == {r[key] for r in rows if r[secondary] == min(v[secondary] for v in rows)}
    for prompt in ("Which job has the most and fewest hours?", "Which jobs have the highest hours and lowest cost?",
                   "Which activities have both the most hours and the least float?"):
        withheld(question(prompt))


@pytest.mark.parametrize("prompt", [
    "Which jobs have the lowest estimated hours in 510-E?",
    "Which requests have the fewest estimated hours in 510-E?",
    "Show work requests with the lowest direct hours in 510-E",
    "Show jobs with the least hours in 510-E",
    "Which jobs in 510-E have the lowest estimated hours?",
])
def test_plural_selects_all_and_only_the_tied_jobs(question, site, prompt):
    expected = {r["request_id"] for r in jobs(site) if r["area"] == "510-E" and r["estimate_hours"] == 180}
    assert expected == {"WR-5A-0088", "WR-5A-0100", "WR-5A-0101"}
    first = question(prompt)
    assert members(first) == expected
    assert all(row[1] == "180" for row in first["tables"][0]["rows"])
    count = question("How many of those?", first)
    assert members(count) == expected and "count 3." in said(count)
    low = question("Which of those jobs cost the least?", first)
    assert members(low) == {"WR-5A-0101"} and "$40,400" in said(low)


@pytest.mark.parametrize("text,key,kind", [
    ("Which jobs have the highest cost?", "estimate_cost_usd", max),
    ("Show the most expensive work requests", "estimate_cost_usd", max),
    ("Which jobs cost the least?", "estimate_cost_usd", min),
    ("Which jobs need the most hours?", "estimate_hours", max),
])
def test_plural_extremes_follow_the_requested_unit(question, site, text, key, kind):
    issued = jobs(site)
    expected = {r["request_id"] for r in issued if r[key] == kind(v[key] for v in issued)}
    answer = question(text)
    assert members(answer) == expected
    assert members(question("How many of those?", answer)) == expected


@pytest.mark.parametrize("follow", [
    "Break those jobs down by equipment", "Group those requests by tag",
    "Show those work requests by equipment", "Break down those tickets by equipment",
    "Split those jobs by equipment", "Break the same jobs down by equipment",
])
def test_naming_the_members_of_a_group_does_not_change_the_measure(question, site, follow):
    original = question("Show the top 3 areas by direct hours")
    answer = question(follow, original)
    hours = [r for r in jobs(site) if r["area"] in {"510-B", "510-C", "510-A"}]
    assert members(answer) == {r["request_id"] for r in hours}
    assert "68,876" in answer["facts"][0]["text"] and len(hours) == 117
    assert answer["tables"] == question("Break that down by equipment", original)["tables"]
    count = question("Count those jobs by equipment", original)
    assert count["tables"][0]["columns"][-1] == "Count" and members(count) == members(answer)


@pytest.mark.parametrize("subject,field", [("cost", "cost_usd"), ("hours", "hours")])
def test_history_replacement_repeats_the_comparison_while_a_breakdown_uses_the_winners(question, subject, field):
    prior = question(f"Show the top 3 2025 {subject} overruns grouped by cause")
    ranked = question("By equipment instead?", prior)
    actual = [j for j in ERP["historical_actuals_2025"] if j["actual_" + field] > j["planned_" + field]]
    assert members(ranked) == {r["actual_id"] for r in actual}
    assert len(actual) == 15
    totals = Counter()
    for job in actual:
        totals[job["equipment_tag"]] += job["actual_" + field] - job["planned_" + field]
    table = ranked["tables"][0]
    assert [r[0] for r in table["rows"]] == [tag for tag, value in totals.most_common(3)]
    assert f"{int(sum(totals.values())):,}" in ranked["facts"][0]["text"]
    subset = question("Break those jobs down by equipment", prior)
    assert len(members(subset)) == 3 and members(subset) < members(ranked)
    if subject == "cost":
        assert "$530,700" in said(ranked) and "$293,000" in said(subset)


@pytest.mark.parametrize("follow", [
    "Break that down by status", "By status instead?", "What about by equipment?",
    "Break those down by tag", "How many critical ones?", "How many of those were critical?",
    "Which ones were standard?", "By equipment?", "How many of those were normal?",
])
def test_event_limit_survives_followup_without_substituting_signal_states(online, follow):
    client, calls, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "candidate"}]}
    first = ask(client, "How many IOW excursions were recorded?", **PACK, turn="")
    assert "separate excursions" in first["facts"][0]["text"]
    for live in (False, True):
        calls.clear()
        answer = ask(client, follow, **PACK, turn=first["turn"], use_live_ai=live)
        withheld(answer)
        assert "cumulative" in answer["limit"].lower() and not calls
        withheld(ask(client, "How many critical ones?", **PACK, turn=answer["turn"], use_live_ai=live))


@pytest.mark.parametrize("predicate,positive", [
    ("recorded an excursion", True), ("recorded excursions", True), ("recorded any excursion", True),
    ("recorded an IOW excursion", True), ("have had an excursion", True),
    ("have recorded an excursion", True), ("where an excursion was recorded", True),
    ("had at least one excursion", True), ("with one or more excursions", True),
    ("with no recorded excursions", False), ("without an excursion", False),
    ("recorded no excursions", False), ("did not record an excursion", False),
    ("have not recorded any excursions", False), ("never had an excursion", False),
])
def test_signal_membership_uses_presence_of_time_not_a_count_of_events(question, site, predicate, positive):
    streams = site.app.state.ot_client.get_iow_drift(as_of_month="T-0")["streams"]
    expected = {r["stream_id"] for r in streams if (r["cumulative_excursion_hours_as_of"] > 0) == positive}
    result = question(f"How many IOW signals {predicate}?")
    assert len(expected) == (8 if positive else 3)
    assert members(result) == expected
    assert result["tables"][0]["rows"] == [["Operating signals", str(len(expected))]]
    assert "Excursion hours " + ("> 0" if positive else "= 0") in result["tables"][0]["basis"]
    assert members(question("By status?", result)) == expected


@pytest.mark.parametrize("prompt", [
    "How many signals recorded exactly one excursion?", "How many signals recorded two excursions?",
    "How many signals had more than one excursion?", "How many IOW excursions by status?",
    "How many IOW excursions per equipment tag?", "How many critical events per signal?",
])
def test_event_counts_cannot_be_inferred_from_positive_duration(question, prompt):
    withheld(question(prompt))


def test_group_ranking_cost_and_hours_keep_the_population_through_the_next_comparison(question, site):
    issued = jobs(site)
    for measure, key in (("cost", "estimate_cost_usd"), ("hours", "estimate_hours")):
        totals = Counter()
        for job in issued:
            totals[job["area"]] += job[key]
        winners = [area for area, _ in totals.most_common(3)]
        answer = question(f"Show the top three areas by {measure}")
        assert [r[0] for r in answer["tables"][0]["rows"]] == winners
        subset = [r for r in issued if r["area"] in winners]
        ordered = sorted(Counter(r["area"] for r in subset).items(), key=lambda pair: (pair[1], pair[0]))
        count = question("Which of those areas has the fewest jobs?", answer)
        assert members(count) == {r["request_id"] for r in subset}
        assert count["tables"][0]["rows"] == [[area, str(n)] for area, n in ordered]
        assert members(question("How many direct hours there?", count)) == {
            r["request_id"] for r in subset if r["area"] == ordered[0][0]}


def test_ranked_work_distinguishes_a_job_measure_from_an_extreme_in_each_area(question):
    row = question("Which jobs have the highest hours per job in 510-C?")
    assert members(row) == {"WR-5A-0171"}
    for grouping in ("per area", "in each area", "for every area", "by area"):
        withheld(question("Which jobs have the highest hours " + grouping + "?"))


def test_critical_path_rank_uses_the_measure_and_keeps_tied_activities(question, site):
    issued = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    path = [r for r in issued if r["is_critical"]]
    for phrase, field, choose in (("most hours", "estimated_manhours", max),
                                  ("least float", "total_float_hours", min)):
        target = choose(r[field] for r in path)
        expected = {r["activity_id"] for r in path if r[field] == target}
        result = question(f"Which critical path activities have the {phrase}?")
        assert members(result) == expected
        assert members(question("How many of those?", result)) == expected


def test_event_recount_repeats_the_limit_and_never_enables_status_counts(question):
    first = question("Show IOW excursions for the selected exchanger")
    recount = question("How many of those?", first)
    assert members(recount) == members(first)
    assert "cannot count separate excursions" in recount["facts"][0]["text"]
    assert "E-5101B" in said(recount)
    withheld(question("By status?", recount))
    withheld(question("How many of those were critical?", recount))
    signals = question("List IOW signals with an excursion by status")
    expected = question("How many IOW signals recorded an excursion by status?")
    assert len(members(signals)) == 8 and signals["tables"] == expected["tables"]
    assert "latest status" in signals["limit"].lower()
