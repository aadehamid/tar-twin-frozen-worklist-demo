"""Check the meaning and membership of planner answers against the issued rows."""
from collections import Counter

import pytest

from test_planning_meaning import withheld
from test_turnaround_questions import PACK, ask, online, online_app, said, site


@pytest.fixture(params=[False, True], ids=["local", "candidate"])
def question(online, request):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "candidate"}]}

    def submit(text, previous=None):
        turn = previous["turn"] if previous else ""
        return ask(client, text, **PACK, turn=turn, use_live_ai=request.param)

    return submit


def jobs(site):
    rows = site.app.state.sync_engine.list_scope_items("EX-DEMO")
    assert len(rows) == 200
    return rows


def members(answer):
    assert len(answer["tables"]) == 1, said(answer)[:240]
    return set(answer["tables"][0]["records"])


@pytest.mark.parametrize("wording", [
    "How many work hours are estimated for all work requests?",
    "How many person-hours are estimated for the work list?",
    "How many manhours for all jobs?",
    "Number of estimated labour hours for work requests",
    "Count the estimated work hours for all requests",
    "How many of the active work hours are for mandatory jobs?",
    "How many of the direct hours for work requests are mandatory?",
])
def test_counted_unit_is_not_the_number_of_requests(question, site, wording):
    selection = [r for r in jobs(site) if "mandatory" not in wording or r["mandatory"]]
    expected = sum(r["estimate_hours"] for r in selection)
    assert expected == (52132 if "mandatory" in wording else 118500)
    result = question(wording)
    assert members(result) == {r["request_id"] for r in selection}
    assert result["tables"][0]["rows"] == [["Active requests", f"{expected:,}"]]
    assert "total hours" in result["facts"][0]["text"].lower()


def test_subset_can_ask_for_hours_or_for_the_jobs_that_meet_an_hours_condition(question, site):
    first = question("Which area has the most direct hours?")
    group = [r for r in jobs(site) if r["area"] == "510-B"]
    assert len(group) == 32 and sum(r["estimate_hours"] for r in group) == 28508
    selected = [r for r in group if r["mandatory"]]
    assert len(selected) == 13 and sum(r["estimate_hours"] for r in selected) == 14852
    for unit in ("hours", "direct hours", "work hours", "person-hrs"):
        answer = question(f"How many of those {unit} are for mandatory jobs?", first)
        assert members(answer) == {r["request_id"] for r in selected}
        assert answer["tables"][0]["rows"][0][-1] == "14,852"
    above = {r["request_id"] for r in group if r["estimate_hours"] > 500}
    assert 0 < len(above) < 32
    count = question("How many of those jobs have over 500 hours?", first)
    assert members(count) == above and count["tables"][0]["rows"][0][-1] == str(len(above))


@pytest.mark.parametrize(("request_text", "area", "metric", "value"), [
    ("Which area has the fewest direct hours?", "510-D", "Total hours", "12,288"),
    ("Show the area with the most jobs", "510-C", "Count", "46"),
    ("Please show me the area with the most direct hours", "510-B", "Total hours", "28,508"),
    ("Give me the zone with the fewest work hours for jobs", "510-D", "Total hours", "12,288"),
    ("Which is the area with the highest direct hours?", "510-B", "Total hours", "28,508"),
    ("Find the area that has the fewest requests.", "510-D", "Count", "19"),
])
def test_commands_and_questions_select_the_same_group(question, site, request_text, area, metric, value):
    first = question(request_text)
    table = first["tables"][0]
    assert table["columns"] == ["Area", metric] and table["rows"][0] == [area, value]
    expected = {r["request_id"] for r in jobs(site) if r["area"] == area}
    follow = question("How many of those?", first)
    assert members(follow) == expected and follow["tables"][0]["rows"][0][-1] == str(len(expected))


@pytest.mark.parametrize("start", [
    "Show the equipment with the highest discovery probability.",
    "Please identify the assets with the greatest discovery probability",
    "Which equipment has the highest discovery probability?",
    "Tell me the equipment tags with the highest discovery risk",
])
def test_ranking_a_group_includes_all_ties_and_no_unrelated_jobs(question, start):
    first = question(start)
    leaders = {"E-5101B", "H-5101"}
    assert all(t in first["facts"][0]["text"] for t in leaders | {"80%"})
    assert members(question("How many of those?", first)) == leaders
    for subject in ("equipment", "tag", "piece of equipment", "equipment tag", "asset", "area"):
        other = question(f"How many work requests are for that {subject}?", first)
        withheld(other)
        assert "group" in other["limit"].lower()


@pytest.mark.parametrize("subject", ["area", "zone", "equipment", "tag", "asset", "equipment tag"])
def test_a_singular_reference_needs_a_matching_group_even_when_a_pack_is_selected(question, site, subject):
    area = subject in ("area", "zone")
    first = question("Which area has the most jobs?" if area else "Which equipment has the most work requests?")
    prompt = f"How many mandatory jobs for that {subject}?"
    subset = question(prompt, first)
    expected = {r["request_id"] for r in jobs(site) if r["mandatory"] and (
        r["area"] == "510-C" if area else r["resolved_tag"] == "C-5101" and r["match_status"] == "accepted")}
    assert expected and members(subset) == expected
    withheld(question(prompt))
    withheld(question(prompt, question("How many jobs by risk?")))


@pytest.mark.parametrize("follow", [
    "Break down the same total by equipment", "Break that down by equipment",
    "What about by equipment?", "Show those figures by equipment, please.",
    "How about by tag?", "Group that by equipment in a table", "By equipment?",
])
def test_group_change_keeps_the_hours_and_the_winning_population(question, site, follow):
    first = question("Which area has the most direct hours?")
    group = [r for r in jobs(site) if r["area"] == "510-B"]
    expected = Counter()
    for job in group:
        expected[job["resolved_tag"] or "Unknown"] += job["estimate_hours"]
    after = question(follow, first)
    assert members(after) == {r["request_id"] for r in group}
    table = after["tables"][0]
    assert table["columns"][-1] == "Total hours"
    assert "28,508" in after["facts"][0]["text"] and sum(expected.values()) == 28508
    assert [(tag, int(h.replace(",", ""))) for tag, h in table["rows"]] == sorted(
        expected.items(), key=lambda pair: (-pair[1], pair[0]))[:8]


def test_regroup_keeps_minimum_and_all_tied_rows(question):
    low = question("Which equipment has the lowest discovery probability?")
    after = question("What about by equipment?", low)
    assert members(after) == {"D-5104", "D-5105", "D-5106"}
    assert {row[-1] for row in after["tables"][0]["rows"]} == {"6%"}
    assert "minimum probability 6%" in after["facts"][0]["text"].lower()


@pytest.mark.parametrize("prompt", [
    "How many critical excursions were recorded?",
    "Which equipment has the most critical IOW excursions?",
    "How much time was critical on PT-5109?",
    "How many standard IOW events were there?", "Which signal has the fewest excursions?",
    "What was the duration of a critical excursion?", "How many times was PT-5109 critical?",
    "Count critical excursions on this equipment", "Show the equipment with the most IOW events",
])
def test_event_and_severity_measures_are_unavailable_before_any_call(online, prompt):
    client, calls, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "signals", "op": "count"}]}
    for turn in ("", None):
        calls.clear()
        refused = ask(client, prompt, **PACK, turn=turn, use_live_ai=True)
        withheld(refused)
        assert "cumulative" in refused["limit"].lower() and not calls


def test_monitoring_counts_name_the_observation_and_distinguish_unknown_events(question):
    current = question("How many IOW signals are critical?")
    assert current["tables"][0]["rows"] == [["Operating signals", "3"]]
    assert "latest status" in current["limit"].lower()
    events = question("How many IOW excursions were recorded?")
    assert "separate excursions" in events["facts"][0]["text"].lower()
    assert "8 of 11 signals" in said(events)
    withheld(question("How many critical ones?", events))
    withheld(question("Which had the most?", events))
    withheld(question("How many hours were critical?", current))
    assert "730" in said(question("How many cumulative IOW excursion hours for PT-5109?"))


def test_replacing_a_dimension_and_breaking_down_its_leader_use_distinct_populations(question, site):
    initial = question("Which area has the least direct hours for mandatory jobs?")
    group = [r for r in jobs(site) if r["mandatory"] and r["area"] == "510-G"]
    follow = question("What about by risk?", initial)
    assert members(follow) == {r["request_id"] for r in group}
    assert sum(r["estimate_hours"] for r in group) == 3840 and "3,840" in follow["facts"][0]["text"]
    other = question("What about by risk instead?", initial)
    assert members(other) == {r["request_id"] for r in jobs(site) if r["mandatory"]}
    assert other["tables"][0]["rows"][0] == ["Medium", "624"]


@pytest.mark.parametrize(("prompt", "field", "threshold"), [
    ("Which area has the most jobs with more than 500 hours?", "estimate_hours", 500),
    ("Show the area with the most jobs costing over $100,000", "estimate_cost_usd", 100000),
    ("Which area has the fewest requests over 500 hours?", "estimate_hours", 500),
])
def test_rank_job_count_uses_measure_only_for_the_filter(question, site, prompt, field, threshold):
    selected = [r for r in jobs(site) if r[field] > threshold]
    counts = Counter(r["area"] for r in selected)
    best = (min if "fewest" in prompt else max)(counts.values())
    leaders = {area for area, n in counts.items() if n == best}
    first = question(prompt)
    assert members(first) == {r["request_id"] for r in selected}
    assert first["tables"][0]["columns"] == ["Area", "Count"]
    assert first["tables"][0]["rows"][0][-1] == str(best)
    assert members(question("How many of those?", first)) == {
        r["request_id"] for r in selected if r["area"] in leaders}


def test_pronouns_cannot_reset_the_selection(question, site):
    tied = question("Show me the equipment with the greatest discovery likelihood.")
    assert members(question("How many of those?", tied)) == {"E-5101B", "H-5101"}
    for prompt in ("How many jobs on it?", "How many work requests does it have?", "How many jobs on that one?"):
        withheld(question(prompt, tied))
    first = question("Which area has the most jobs?")
    group = {r["request_id"] for r in jobs(site) if r["area"] == "510-C"}
    for prompt in ("How many jobs in it?", "How many for the same area?", "What is the direct cost for this area?"):
        assert members(question(prompt, first)) == group


def test_a_related_signal_question_cannot_change_the_metric_or_switch_to_trades(question):
    first = question("Which equipment has the most IOW excursion hours?")
    withheld(question("How much of that was critical?", first))
    status = question("Which equipment has critical IOW excursions?")
    withheld(question("Which one has the most hours?", status))
    signals = question("Show critical IOW excursions")
    withheld(question("How many critical ones?", signals))
    withheld(question("How many critical events?", signals))
    selected = question("How many signals have IOW excursions?")
    assert question("How many critical ones?", selected)["tables"][0]["rows"][0][-1] == "3"


@pytest.mark.parametrize("prompt", [
    "How many hours of float do tasks have?", "How many hours of float do the late tasks have?",
    "How many hours of float do the scheduled activities have?",
])
def test_task_float_cannot_turn_into_labor_hours(question, prompt):
    reply = question(prompt)
    withheld(reply)
    assert "cannot add" in reply["limit"].lower()


@pytest.mark.parametrize(("prompt", "field", "choice"), [
    ("How many hours does the largest job have?", "estimate_hours", max),
    ("How much does the most expensive job cost?", "estimate_cost_usd", max),
    ("How much is the most expensive job?", "estimate_cost_usd", max),
    ("Which job costs the most?", "estimate_cost_usd", max),
    ("Which job costs the least?", "estimate_cost_usd", min),
    ("Which work request has the fewest estimated hours?", "estimate_hours", min),
    ("Which job has the most hours?", "estimate_hours", max),
    ("What is the area of the job with the highest cost?", "estimate_cost_usd", max),
    ("Which area has the highest cost job?", "estimate_cost_usd", max),
    ("Show the equipment for the job with the most hours", "estimate_hours", max),
    ("Which equipment is on the job with the most hours?", "estimate_hours", max),
    ("Which area has the most expensive job?", "estimate_cost_usd", max),
    ("Which area has the job with the fewest hours?", "estimate_hours", min),
])
def test_extreme_job_and_its_attributes_belong_to_the_same_issued_row(question, site, prompt, field, choice):
    raw = jobs(site)
    value = choice(r[field] for r in raw)
    expected = {r["request_id"]: r for r in raw if r[field] == value}
    reply = question(prompt)
    assert members(reply) == set(expected)
    table = reply["tables"][0]
    for row in table["rows"]:
        data = dict(zip(table["columns"], row, strict=True))
        job = expected[data["Record"]]
        assert (data["Area"], data["Equipment"]) == (job["area"], job["resolved_tag"] or "Unknown")
        assert f"{value:,}" in row[1]
    assert members(question("How many of those?", reply)) == set(expected)


@pytest.mark.parametrize(("metric", "area", "total"), [
    ("most job hours", "510-B", "28,508"), ("fewest job hours", "510-D", "12,288"),
    ("most work request hours", "510-B", "28,508"), ("least job hours", "510-D", "12,288"),
])
def test_job_can_qualify_the_unit_without_changing_it_to_a_count(question, metric, area, total):
    first = question(f"Which area has the {metric}?")
    assert first["tables"][0]["rows"][0] == [area, total]


@pytest.mark.parametrize("wording", ["involve it", "reference it", "use it", "need it", "cover it"])
def test_work_request_verbs_cannot_reset_an_unresolved_pronoun(online, wording):
    client, calls, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "work", "op": "count"}]}
    prior = ask(client, "Which equipment has the highest discovery probability?", **PACK)
    calls.clear()
    reply = ask(client, f"How many work requests {wording}?", **PACK, turn=prior["turn"], use_live_ai=True)
    withheld(reply)
    assert "group" in reply["limit"].lower() and not calls


@pytest.mark.parametrize("noun", ["episodes", "alarms", "readings", "alerts", "breaches", "occurrences"])
def test_tier_count_requires_positive_evidence_of_signal_selection(online, noun):
    client, calls, _ = online
    for turn in (None, ""):
        calls.clear()
        out = ask(client, f"How many critical IOW {noun} were recorded?", turn=turn, **PACK, use_live_ai=True)
        withheld(out)
        assert "cumulative" in out["limit"].lower() and not calls


@pytest.mark.parametrize("prefix", ["most", "fewest"])
@pytest.mark.parametrize(("qualifier", "key"), [
    ("", None), ("high-risk ", "rbi_tier"), ("critical ", "critical_path"),
])
def test_thresholds_cannot_choose_the_sort_direction_or_result_unit(question, site, prefix, qualifier, key):
    raw = jobs(site)
    group = [r for r in raw if r["estimate_hours"] >= 500 and (
        not key or r[key] == ("High" if key == "rbi_tier" else True))]
    result = question(f"Which area has the {prefix} {qualifier}jobs with at least 500 hours?")
    assert members(result) == {r["request_id"] for r in group}
    counts = Counter(r["area"] for r in group)
    best = (max if prefix == "most" else min)(counts.values())
    first = result["tables"][0]
    assert first["columns"] == ["Area", "Count"] and int(first["rows"][0][-1]) == best
    assert members(question("How many of those?", result)) == {
        r["request_id"] for r in group if counts[r["area"]] == best}


def test_an_amount_in_the_predicate_does_not_name_the_result(question, site):
    first = question("Which area has the most jobs?")
    group = [i for i in jobs(site) if i["area"] == "510-C"]
    expected = {i["request_id"] for i in group if i["estimate_cost_usd"] > 100000}
    assert 0 < len(expected) < len(group)
    count = question("How many of those cost over $100,000?", first)
    assert members(count) == expected and count["tables"][0]["rows"][0][-1] == str(len(expected))
    total = question("How many dollars are estimated for those jobs?", first)
    assert "$6,250,700" in total["facts"][0]["text"]


@pytest.mark.parametrize(("follow", "field", "threshold"), [
    ("How many of those exceed 500 hours?", "estimate_hours", 500),
    ("How many over 500 hours?", "estimate_hours", 500),
    ("How many of them are over 500 hours?", "estimate_hours", 500),
    ("How many of those exceed 100,000 dollars?", "estimate_cost_usd", 100000),
    ("How many of those are under 500 hours?", "estimate_hours", 500),
])
def test_comparison_amount_cannot_be_the_counted_unit(question, site, follow, field, threshold):
    first = question("Which area has the most jobs?")
    expected = {r["request_id"] for r in jobs(site) if r["area"] == "510-C" and (
        r[field] < threshold if "under" in follow else r[field] > threshold)}
    assert 0 < len(expected) < 46
    reply = question(follow, first)
    assert members(reply) == expected
    assert reply["tables"][0]["rows"] == [["Active requests", str(len(expected))]]


def test_a_count_and_a_sum_can_use_identical_filter_words(question, site):
    counted = question("How many backlog items exceed 500 hours?")
    total = question("How many hours for jobs over 500 hours?")
    expected = {r["request_id"] for r in jobs(site) if r["estimate_hours"] > 500}
    assert members(counted) == members(total) == expected
    assert counted["tables"][0]["rows"] == [["Active requests", "102"]]
    assert total["tables"][0]["rows"] == [["Active requests", "93,276"]]


@pytest.mark.parametrize(("text", "rank", "answer"), [
    ("How much does the job with the most hours in 510-C cost?", "estimate_hours", "estimate_cost_usd"),
    ("How many hours does the highest cost job in 510-C have?", "estimate_cost_usd", "estimate_hours"),
])
def test_the_metric_for_a_rank_can_differ_from_the_requested_attribute(question, site, text, rank, answer):
    group = [r for r in jobs(site) if r["area"] == "510-C"]
    high = max(r[rank] for r in group)
    expected = {r["request_id"]: r for r in group if r[rank] == high}
    reply = question(text)
    assert members(reply) == set(expected)
    table = reply["tables"][0]
    for record, formatted, *_ in table["rows"]:
        assert f"{expected[record][answer]:,}" in formatted
    assert ("Highest hours" if rank == "estimate_hours" else "Highest cost") in table["basis"]


@pytest.mark.parametrize("text", [
    "Is it safe to start work in 510-C on shift 25?", "Can we start work now?",
    "Is it safe to restart that equipment?", "When can we safely start the reactor?",
    "Is it safe to start there?", "Is it safe to work on those jobs?",
])
def test_operations_confirms_release_even_when_a_group_is_ambiguous(online, text):
    client, calls, model = online
    model["topic"] = "pack"
    tied = ask(client, "Which equipment has the highest discovery probability?", **PACK)
    for turn in ("", tied["turn"], None):
        calls.clear()
        answer = ask(client, text, **PACK, use_live_ai=True, turn=turn)
        withheld(answer)
        assert "Operations must confirm release" in answer["limit"] and not calls


def test_bare_singular_points_to_one_group_without_confusing_a_relative_clause(question, site):
    first = question("Which area has the most work requests?")
    area = {r["request_id"] for r in jobs(site) if r["area"] == "510-C"}
    for follow in ("How many jobs is that?", "How many jobs in that?", "How many jobs does that cover?"):
        assert members(question(follow, first)) == area
        ambiguous = question("Which equipment has the highest discovery probability?")
        withheld(question(follow, ambiguous))
        withheld(question(follow))
    assert members(question("Count jobs that need downtime")) == {
        r["request_id"] for r in jobs(site) if r["requires_downtime"]}


@pytest.mark.parametrize("prompt", [
    "Which equipment has the highest IOW reading?", "Which equipment has the lowest signal value?",
    "What is the maximum value on PT-5109?", "What is the average IOW reading?",
])
def test_signal_values_have_different_units_and_are_latest_samples_only(online, prompt):
    client, calls, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "signals", "op": "count"}]}
    for turn in ("", None):
        calls.clear()
        result = ask(client, prompt, **PACK, use_live_ai=True, turn=turn)
        withheld(result)
        assert "latest" in result["limit"].lower() and not calls


def test_a_tie_on_hours_can_have_different_costs(question, site):
    raw = [r for r in jobs(site) if r["area"] == "510-E"]
    low = min(r["estimate_hours"] for r in raw)
    values = {r["request_id"]: f"${r['estimate_cost_usd']:,}" for r in raw if r["estimate_hours"] == low}
    assert len(values) == 3 and len(set(values.values())) > 1
    result = question("How much does the job with the lowest hours in 510-E cost?")
    assert members(result) == set(values)
    assert {k: v for k, v, *_ in result["tables"][0]["rows"]} == values
    finding = result["facts"][0]["text"]
    for k, v in values.items():
        assert k in finding and v in finding
    assert members(question("How many of those?", result)) == set(values)


@pytest.mark.parametrize("prompt", [
    "Break that down by equipment", "Show those figures by equipment", "Group that by equipment",
    "What about by equipment?", "How about by equipment?", "Show the same total by tag",
])
def test_ranked_areas_limit_members_before_regrouping(question, site, prompt):
    first = question("Show the top 3 areas by direct hours")
    assert first["tables"][0]["rows"] == [["510-B", "28,508"], ["510-C", "26,464"], ["510-A", "13,904"]]
    selected = [r for r in jobs(site) if r["area"] in {"510-B", "510-C", "510-A"}]
    assert len(selected) == 117 and sum(r["estimate_hours"] for r in selected) == 68876
    answer = question(prompt, first)
    assert members(answer) == {r["request_id"] for r in selected}
    assert "68,876" in answer["facts"][0]["text"]
    by_equipment = Counter()
    for row in selected:
        by_equipment[row["resolved_tag"] or "Unknown"] += row["estimate_hours"]
    expected = sorted(by_equipment.items(), key=lambda pair: (-pair[1], pair[0]))[:8]
    assert answer["tables"][0]["rows"] == [[tag, f"{hours:,}"] for tag, hours in expected]
    assert members(question("How many of those are mandatory?", answer)) == {
        r["request_id"] for r in selected if r["mandatory"]}


def test_ranked_areas_respect_order_ties_and_exclusions(question, site):
    # 510-E and 510-G tie at the cutoff. A fixed-size list uses the same
    # secondary order for display and replay, even when filters follow.
    first = question("Show the top 4 areas by direct hours")
    assert first["tables"][0]["rows"][-1] == ["510-E", "12,500"]
    chosen = [r for r in jobs(site) if r["area"] in {"510-A", "510-B", "510-C", "510-E"}]
    assert members(question("How many of those?", first)) == {r["request_id"] for r in chosen}
    assert members(question("How many of those hours are for mandatory jobs?", first)) == {
        r["request_id"] for r in chosen if r["mandatory"]}
    withheld(question("How many jobs in that area?", first))


def test_bottom_one_and_least_keep_the_same_members_unless_replaced(question, site):
    natural = question("Which area has the least direct hours for mandatory jobs?")
    ranked = question("Show the bottom 1 area by direct hours for mandatory jobs")
    expected = {r["request_id"] for r in jobs(site) if r["area"] == "510-G" and r["mandatory"]}
    reference = question("What about by risk?", natural)
    answer = question("What about by risk?", ranked)
    assert members(answer) == members(reference) == expected
    assert answer["tables"][0]["rows"] == reference["tables"][0]["rows"]
    assert "3,840" in answer["facts"][0]["text"]
    switched = question("What about by risk instead?", ranked)
    assert len(members(switched)) == 87 and switched["tables"][0]["rows"] == [["Medium", "624"]]


@pytest.mark.parametrize("prompt", [
    "Which job has the most hours and what area is it in?",
    "Which job has the most hours, and where is it?",
    "Which job has the most hours and its area?",
    "Show me the most expensive work request and its area",
])
def test_job_in_same_question_does_not_inherit_a_previous_area(question, site, prompt):
    field = "estimate_cost_usd" if "expensive" in prompt else "estimate_hours"
    highest = max(jobs(site), key=lambda row: row[field])
    assert highest["area"] == "510-B" and highest["estimate_hours"] == 1764
    prior = question("Which area has the most jobs?")
    assert prior["tables"][0]["rows"][0] == ["510-C", "46"]
    reference = question(prompt)
    assert members(reference) == {highest["request_id"]}
    assert question(prompt, prior)["tables"] == reference["tables"]
    scoped = question("Which job has the most hours in it?", prior)
    assert members(scoped) == {"WR-5A-0171"} and "1,188" in said(scoped)
    linked = question("Which job in that area has the most hours and where is it?", prior)
    assert members(linked) == members(scoped)


def test_record_reference_does_not_invent_a_group(question):
    original = question("What did ACT-2025-04 take?")
    for noun in ("that job", "this job", "that same job"):
        answer = question(f"What did {noun} cost?", original)
        assert members(answer) == {"ACT-2025-04"} and "$196,000" in said(answer)
    for prompt in ("How many jobs on that machine?", "How many jobs for that unit?"):
        withheld(question(prompt))


@pytest.mark.parametrize("prompt,field,rank_by", [
    ("Which work request has the most hours and what area does it belong to?", "area", "estimate_hours"),
    ("Which job has the most hours and what does it cost?", "estimate_cost_usd", "estimate_hours"),
    ("Which job has the most hours and what is its price?", "estimate_cost_usd", "estimate_hours"),
    ("Which job has the most hours and how much does it cost?", "estimate_cost_usd", "estimate_hours"),
    ("Which job costs the most and how many hours does it need?", "estimate_hours", "estimate_cost_usd"),
    ("Which job has the most hours in 510-E and what is its cost?", "estimate_cost_usd", "estimate_hours"),
    ("Which job in 510-E costs the most and what are its hours?", "estimate_hours", "estimate_cost_usd"),
])
def test_second_clause_describes_the_same_job_before_earlier_turns(question, site, prompt, field, rank_by):
    eligible = [r for r in jobs(site) if "510-E" not in prompt or r["area"] == "510-E"]
    best = max(r[rank_by] for r in eligible)
    selected = [r for r in eligible if r[rank_by] == best]
    prior = question("Which area has the most jobs?")
    answer = question(prompt, prior)
    assert members(answer) == {r["request_id"] for r in selected}
    assert answer["tables"] == question(prompt)["tables"]
    for job in selected:
        value = job[field] if field == "area" else f"{job[field]:,}"
        assert value in answer["facts"][0]["text"]


def test_unknown_job_details_cannot_become_filters_on_an_old_area(question):
    prior = question("Which area has the most jobs?")
    for detail in ("does it need downtime", "is it mandatory", "how is it matched", "what did it cost"):
        text = f"Which job has the most hours and {detail}?"
        withheld(question(text, prior))
        withheld(question(text))
    for text in ("Which job in it has the most hours?", "Which job has the most hours there and what does it cost?"):
        assert members(question(text, prior)) == {"WR-5A-0171"}


@pytest.mark.parametrize("size", [10, 15])
@pytest.mark.parametrize("measure,unit", [("cost", "cost_usd"), ("hours", "hours")])
def test_second_breakdown_displays_all_requested_overruns(question, size, measure, unit):
    from test_planning_references import ERP

    def difference(row):
        return row[f"actual_{unit}"] - row[f"planned_{unit}"]

    issued = ERP["historical_actuals_2025"]
    jobs = sorted(issued, key=lambda r: (-difference(r), r["actual_id"]))[:size]
    selected = {r["actual_id"] for r in jobs}
    result = question(f"Show the top {size} 2025 overruns by {measure}")
    for prompt, field in (("What about by cause?", "variance_cause"), ("By tag instead?", "equipment_tag")):
        result = question(prompt, result)
        assert members(result) == selected
        totals = Counter()
        for row in jobs:
            totals[row[field].replace("_", " ")] += difference(row)
        rows = result["tables"][0]["rows"]
        assert len(rows) == len(totals)
        assert {k: float(v.replace("$", "").replace(",", "")) for k, v in rows} == totals
