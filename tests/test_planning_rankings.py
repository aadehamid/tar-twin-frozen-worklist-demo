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
    fact = answer["facts"][0]["text"]
    assert display in fact
    if key == "estimate_hours":
        assert "in estimated direct costs" in fact
        assert ("most hours" if sign < 0 else "fewest hours") in fact
    else:
        assert "estimated hours" in fact
        assert ("highest estimated direct cost" if sign < 0 else "lowest estimated direct cost") in fact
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
    assert recount["facts"][0]["text"].startswith("PPC cannot count separate excursions. The signal recorded time")
    assert "E-5101B" in said(recount)
    withheld(question("By status?", recount))
    withheld(question("How many of those were critical?", recount))
    signals = question("List IOW signals with an excursion by status")
    expected = question("How many IOW signals recorded an excursion by status?")
    assert len(members(signals)) == 8 and signals["tables"] == expected["tables"]
    assert "latest status" in signals["limit"].lower()


@pytest.mark.parametrize("text,measure,number,direction", [
    ("Which 3 jobs have the most hours?", "estimate_hours", 3, -1),
    ("Which three jobs have the most direct hours?", "estimate_hours", 3, -1),
    ("Show the 5 jobs with the highest cost", "estimate_cost_usd", 5, -1),
    ("Which two work requests cost the least?", "estimate_cost_usd", 2, 1),
    ("Show the 4 jobs with the fewest hours", "estimate_hours", 4, 1),
    ("Which five requests have the lowest estimated cost?", "estimate_cost_usd", 5, 1),
])
def test_number_before_a_record_noun_sets_the_requested_size(question, site, text, measure, number, direction):
    ordered = sorted(jobs(site), key=lambda r: (direction * r[measure], r["request_id"]))[:number]
    answer = question(text)
    expected = [r["request_id"] for r in ordered]
    assert [row[0] for row in answer["tables"][0]["rows"]] == expected
    count = question("How many of those?", answer)
    assert members(count) == set(expected)
    assert f"count {number}." in said(count)


@pytest.mark.parametrize("text,measure,number,direction", [
    ("Which 5 activities have the least float?", "total_float_hours", 5, 1),
    ("Which five tasks have the least float?", "total_float_hours", 5, 1),
    ("Show the two activities with the most float", "total_float_hours", 2, -1),
    ("Which 3 activities have the fewest hours?", "estimated_manhours", 3, 1),
    ("Show the 3 highest planned hours activities", "estimated_manhours", 3, -1),
])
def test_fixed_number_of_activities_uses_id_at_a_tied_cutoff(question, site, text, measure, number, direction):
    activities = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    ranking = sorted(activities, key=lambda r: (direction * r[measure], r["activity_id"]))
    answer = question(text)
    expected = [r["activity_id"] for r in ranking[:number]]
    assert [row[0] for row in answer["tables"][0]["rows"]] == expected
    assert f"Showing {number} of {len(activities)}" in answer["facts"][0]["text"]
    if ranking[number - 1][measure] == ranking[number][measure]:
        assert "Ties at the cutoff" in answer["tables"][0]["basis"]
    count = question("How many of those?", answer)
    assert members(count) == set(expected) and f"count {number}." in said(count)


@pytest.mark.parametrize("prompt", [
    "What is the cost of the 3 jobs with the most hours in 510-C?",
    "What is the total cost of the three jobs with the most direct hours in 510-C?",
    "What is the total cost of the top 3 jobs by hours in 510-C?",
    "Show the price of the three work requests in 510-C with the highest hours",
    "What is the total cost of the top 3 jobs by labor hours in 510-C?",
])
def test_named_total_is_only_over_the_ranked_members(question, prompt):
    result = question(prompt)
    assert members(result) == {"WR-5A-0171", "WR-5A-0147", "WR-5A-0029"}
    assert "$809,720" in result["facts"][0]["text"]
    assert "3,332" in said(question("What are their total hours?", result))


@pytest.mark.parametrize("prompt", [
    "Which area has the highest scaffold cost?",
    "Which area has the highest scaffolding cost?",
    "What is the total scaffold cost by area?",
    "Show the top 3 areas by cost for scaffolding",
])
def test_shared_scaffold_cost_compares_the_issued_setups_not_the_jobs(question, site, prompt):
    from twin.clusters import compute_clusters_and_duplicates, in_scope

    active = [r for r in jobs(site) if in_scope(r)]
    shared = compute_clusters_and_duplicates(scope_items=active, scenario_dir=site.app.state.scenario_dir)
    scaffolds = shared["scaffold_clusters"]
    totals = Counter()
    for setup in scaffolds:
        totals[setup["area"]] += setup["shared_cost_usd"]
    result = question(prompt)
    assert members(result) == {g["id"] for g in scaffolds}
    tab = result["tables"][0]
    assert tab["title"] == "Shared setups" and "Kind = scaffold" in tab["basis"]
    expected = sorted(totals.items(), key=lambda x: (-x[1], x[0]))
    assert tab["rows"] == [[area, f"${value:,}"] for area, value in expected[:3 if "top" in prompt else 8]]
    assert f"${sum(totals.values()):,}" in result["facts"][0]["text"]


@pytest.mark.parametrize("prompt", [
    "Which zone has the highest labor cost?", "Which area has the highest labour costs?",
    "What is the total labor cost of mandatory jobs?", "How much do we spend on labor by area?",
    "Which area has the highest labor cost for jobs?", "Which zone has the highest craft cost?",
    "What is the cost of labor for the top five jobs by hours?",
])
def test_the_source_has_effort_but_no_labor_price(online, prompt):
    client, calls, _ = online
    for live in (False, True):
        for turn in ("", None):
            answer = ask(client, prompt, **PACK, turn=turn, use_live_ai=live)
            withheld(answer)
            assert "labor hours" in answer["limit"].lower()
            assert not calls


@pytest.mark.parametrize("prompt", [
    "Show 0 activities with the least float", "Show the 31 activities with the least float",
    "Which tasks have the 5 least hours and 2 most float?",
    "Which jobs have the highest scaffolding cost?", "Which area has the highest scaffold cost for jobs?",
    "What is the cost of scaffolding for mandatory jobs?", "How many 3 jobs have the most hours?",
])
def test_unsupported_size_or_charge_never_becomes_an_unrelated_ranking(question, prompt):
    withheld(question(prompt))


def test_the_critical_path_as_a_condition_preserves_the_named_activities(question, site):
    activities = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    for direction, label in ((1, "least"), (-1, "most")):
        ordered = sorted(activities, key=lambda r: (direction * r["total_float_hours"], r["activity_id"]))[:5]
        first = question(f"Which five activities have the {label} float?")
        members_on_path = {r["activity_id"] for r in ordered if r["is_critical"]}
        answer = question("How many of those are on the critical path?", first)
        if members_on_path:
            assert members(answer) == members_on_path
            assert f"count {len(members_on_path)}." in said(answer)
        else:
            assert "No matching records" in said(answer) and not answer["tables"]
        most = max(r["estimated_manhours"] for r in ordered)
        follow = question("Which of those needs the most hours?", first)
        assert members(follow) == {r["activity_id"] for r in ordered if r["estimated_manhours"] == most}


@pytest.mark.parametrize("question_text", [
    "Show the three work requests with the highest cost by area",
    "Show the 3 activities with the fewest hours per area",
    "Show the top three jobs by hours for every area",
])
def test_a_numbered_record_rank_is_not_a_ranking_of_groups(question, question_text):
    withheld(question(question_text))


@pytest.mark.parametrize("first,follow", [
    ("Which 3 jobs have the most hours?", "Which of the 3 jobs costs the least?"),
    ("Show the top 3 jobs by hours", "Which of those three jobs costs the least?"),
    ("Show the 3 jobs with the most hours", "Of the three jobs, which costs the least?"),
    ("Show the top 3 jobs by hours", "Which one of the three jobs costs the least?"),
    ("Show the top three jobs by hours", "Which of the three work requests costs the least?"),
    ("Which 3 jobs have the most hours?", "Which of those three costs the least?"),
])
def test_an_explicit_count_can_name_existing_jobs(question, site, first, follow):
    issued = sorted(jobs(site), key=lambda row: (-row["estimate_hours"], row["request_id"]))[:3]
    minimum = min(r["estimate_cost_usd"] for r in issued)
    expected = {r["request_id"] for r in issued if r["estimate_cost_usd"] == minimum}
    prior = question(first)
    answer = question(follow, prior)
    assert members(answer) == expected and f"${minimum:,}" in answer["facts"][0]["text"]
    assert members(question("How many of those?", answer)) == expected


def test_numbered_subset_questions_preserve_rows_groups_and_tie_cutoffs(question, site):
    areas = question("Show the top three areas by cost")
    for text in ("Which of the three areas has the fewest jobs?", "Which of those 3 zones has the fewest jobs?",
                 "Of the three areas, which area has the fewest jobs?"):
        ranked = question(text, areas)
        assert len(members(ranked)) == 117
        assert ranked["tables"][0]["rows"][0] == ["510-B", "32"]
        assert "28,508" in said(question("How many direct hours there?", ranked))

    activities = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    selected = sorted(activities, key=lambda r: (r["total_float_hours"], r["activity_id"]))[:5]
    highest = max(r["estimated_manhours"] for r in selected)
    first = question("Which five activities have the least float?")
    for text in ("Which of the 5 activities needs the most hours?", "Which of those five tasks needs the most hours?"):
        answer = question(text, first)
        assert members(answer) == {r["activity_id"] for r in selected if r["estimated_manhours"] == highest}

    work = question("Show the top 3 jobs by hours in 510-C")
    assert members(question("Which of the 3 jobs costs the least?", work)) == {"WR-5A-0029"}
    assert "809,720" in said(question("What is the total cost of the 3 jobs?", work))
    for text in ("How many of the 3 jobs are mandatory?", "How many of those three are mandatory?"):
        assert question(text, work)["tables"] == question("How many of those jobs are mandatory?", work)["tables"]


@pytest.mark.parametrize("text", [
    "Which of the 3 jobs costs the least?", "Which of the three areas has the fewest jobs?",
    "Which of the 5 activities needs the most hours?", "Which of these three tasks has the least float?",
    "Which of the 10 jobs cost the least?",
])
def test_a_numbered_reference_requires_the_same_population(question, site, text):
    withheld(question(text))
    withheld(question(text, question("Show the top 2 jobs by cost")))
    prior = question("Show the top 3 activities by hours")
    if "these three tasks" in text:
        table = question(text, prior)
        rows = prior["tables"][0]["rows"]
        candidates = {row[0] for row in rows}
        issued = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
        tasks = [r for r in issued if r["activity_id"] in candidates]
        amount = min(r["total_float_hours"] for r in tasks)
        assert members(table) == {r["activity_id"] for r in tasks if r["total_float_hours"] == amount}
    else:
        withheld(question(text, prior))


def test_check_the_size_actually_returned_not_just_the_requested_limit(question):
    prior = question("Show the top 30 jobs by hours in 510-E")
    assert len(prior["tables"][0]["rows"]) == 22
    withheld(question("Which of the 30 jobs costs the least?", prior))
    answer = question("Which of the 22 jobs costs the least?", prior)
    assert members(answer) == members(question("Which job has the lowest cost in 510-E?"))


@pytest.mark.parametrize("term", ["longest job", "shortest job", "longest jobs", "three longest jobs",
                                  "shortest work request", "5 shortest jobs in 510-C"])
def test_longest_job_does_not_rank_by_cost_or_substitute_labor_hours(online, term):
    client, calls, _ = online
    for live in (False, True):
        for turn in ("", None):
            answer = ask(client, f"What is the cost of the {term}?", **PACK, turn=turn, use_live_ai=live)
            withheld(answer)
            assert "labor hours" in answer["limit"].lower() and "duration" in answer["limit"].lower()
            assert not calls


def test_single_and_numbered_references_use_the_records_just_selected(question):
    many = question("Show the top 3 jobs by hours in 510-C")
    one = question("Which of the 3 jobs costs least?", many)
    for prompt in ("What does that job cost?", "What is the price of that work request?"):
        assert members(question(prompt, one)) == {"WR-5A-0029"}
        withheld(question(prompt, many))
        withheld(question(prompt))
    tied = question("Which jobs have the lowest hours in 510-E?")
    assert members(question("Which of the three jobs costs least?", tied)) == {"WR-5A-0101"}
    withheld(question("Which of the eight jobs costs least?", question("Show the jobs in 510-C")))


@pytest.mark.parametrize("prompt", [
    "Which of the top 3 jobs by hours has the lowest cost?",
    "What is the lowest cost among the top 3 jobs by hours?",
    "Which job in the top 3 by hours has the lowest cost?",
    "Which of the top 5 activities by hours has the least float?",
    "Which of the bottom 3 jobs by cost needs the most hours?",
    "How many of the 3 jobs with the most hours are mandatory?",
    "Which of the 3 jobs with the highest cost are mandatory?",
    "Which of those three jobs ranked by cost are mandatory?",
    "Which of the three jobs that need the most hours are mandatory?",
    "Of the top three jobs by hours in 510-C, which costs the least?",
    "Which of the top three jobs by hours are mandatory?",
    "How many of the three most expensive jobs are mandatory?",
])
def test_nested_rank_requires_two_questions_even_after_a_matching_size(online, prompt):
    client, calls, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "candidate"}]}
    earlier = ["Show the top 3 jobs by cost", "Show the top 3 jobs by hours",
               "Which jobs have the lowest hours in 510-E?", "Show the top 5 activities by hours"]
    prior = [ask(client, text, **PACK, turn="") for text in earlier]
    assert [len(a["tables"][0]["rows"]) for a in prior] == [3, 3, 3, 5]
    for turn in ("", None, *(a["turn"] for a in prior)):
        for live in (False, True):
            result = ask(client, prompt, **PACK, turn=turn, use_live_ai=live)
            withheld(result)
            assert "first" in result["limit"].lower() and "those" in result["limit"].lower()
            assert not calls


def test_nested_rank_two_questions_use_the_requested_order(question, site):
    hours = question("Show the top 3 jobs by hours")
    assert members(question("Which of those jobs costs the least?", hours)) == {"WR-5A-0199"}
    assert members(question("Of the three jobs, which costs the least?", hours)) == {"WR-5A-0199"}
    top_jobs = sorted(jobs(site), key=lambda r: (-r["estimate_hours"], r["request_id"]))[:3]
    assert [row[0] for row in hours["tables"][0]["rows"]] == [r["request_id"] for r in top_jobs]
    assert members(question("How many of those jobs are mandatory?", hours)) == {
        row["request_id"] for row in top_jobs if row["mandatory"]}
    cheap = sorted(jobs(site), key=lambda r: (r["estimate_cost_usd"], r["request_id"]))[:3]
    bottom = question("Show the bottom 3 jobs by cost")
    assert members(question("Which of those jobs needs the most hours?", bottom)) == {
        r["request_id"] for r in cheap if r["estimate_hours"] == max(v["estimate_hours"] for v in cheap)}
    activities = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    top = sorted(activities, key=lambda r: (-r["estimated_manhours"], r["activity_id"]))[:5]
    first = question("Show the top 5 activities by hours")
    assert members(question("Which of those activities has the least float?", first)) == {
        r["activity_id"] for r in top if r["total_float_hours"] == min(v["total_float_hours"] for v in top)}
