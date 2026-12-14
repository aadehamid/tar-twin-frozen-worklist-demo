"""A request, the selected jobs and the measure on those jobs are separate choices."""

import operator

import pytest

from test_planning_groups import jobs, members, question
from test_planning_meaning import withheld
from test_planning_population import assignments
from test_turnaround_questions import PACK, ask, online, online_app, site


def ranked(rows):
    return sorted(rows, key=lambda row: (-row["estimate_cost_usd"], row["request_id"]))[:3]


def identifiers(rows):
    return {row["request_id"] for row in rows}


def check_total(table, rows, measure="cost"):
    assert set(table["records"]) == identifiers(rows)
    field = "estimate_hours" if measure == "hours" else "estimate_cost_usd"
    prefix = "" if measure == "hours" else "$"
    assert table["rows"][0][-1] == prefix + f"{sum(row[field] for row in rows):,}"


@pytest.mark.parametrize("words,compare", [
    ("exceed", operator.gt), ("over", operator.gt), ("above", operator.gt),
    ("more than", operator.gt), ("have over", operator.gt), ("are over", operator.gt),
    ("under", operator.lt), ("below", operator.lt), ("less than", operator.lt),
    ("at least", operator.ge), ("at most", operator.le), ("no more than", operator.le),
    (">", operator.gt), ("<=", operator.le), ("≥", operator.ge),
])
def test_a_threshold_refers_to_the_same_selection_in_both_orders(question, site, words, compare):
    previous = question("Show high risk jobs")
    rows = [row for row in jobs(site) if row["rbi_tier"] == "High"]
    cutoff = f"how many {words} 500 hours"
    total = "what is the total direct cost"
    expected = identifiers(row for row in rows if compare(row["estimate_hours"], 500))
    for prompt, index in ((total + " and " + cutoff, 0), (cutoff + " and " + total, 1)):
        tables = question(prompt + "?", previous)["tables"]
        assert len(tables) == 2
        check_total(tables[index], rows)
        assert set(tables[1 - index]["records"]) == expected


@pytest.mark.parametrize("predicate", [
    "exceed 1000 hours", "over 1000 hours", "have over 1000 hours",
    "are above 1000 hours", "at least 1000 hours", "cost over $400000", "> 1000 hours",
])
def test_counting_optional_jobs_does_not_replace_a_ranked_list(question, site, predicate):
    prompt = ("Show high risk jobs. Show the top 3 of those jobs by cost. "
              "How many are optional? How many " + predicate + "?")
    first, top, optional, count = question(prompt)["tables"]
    chosen = [row for row in jobs(site) if row["rbi_tier"] == "High"]
    assert set(first["records"]) == identifiers(chosen)
    assert [row[0] for row in top["rows"]] == [row["request_id"] for row in ranked(chosen)]
    assert optional["records"] == ["WR-5A-0012"]
    assert set(count["records"]) == identifiers(ranked(chosen))
    assert count["rows"][0][-1] == "3"


@pytest.mark.parametrize("new_subject", [
    "all jobs", "all work requests", "all of the jobs", "all requests", "the entire work list",
    "jobs in 510-B", "high risk jobs", "optional jobs",
])
@pytest.mark.parametrize("command", ["what is the total direct cost of ", "count "])
def test_a_new_population_is_independent_of_the_previous_ranking(question, site, command, new_subject):
    previous = question("Show the top 3 jobs by cost")
    prompt = "How many of those are mandatory and " + command + new_subject + "?"
    answer = question(prompt, previous)
    if not new_subject.startswith(("all ", "the entire ")):
        # A qualified noun in a separate clause can mean the jobs in
        # the ranking or a fresh population. Ask, then check the explicit scope.
        withheld(answer)
        assert "first" in answer["limit"]
        answer = question("How many of those are mandatory and " + command + "all " + new_subject + "?", previous)
    count, fresh = answer["tables"]
    rows = jobs(site)
    assert set(count["records"]) == identifiers(row for row in ranked(rows) if row["mandatory"])
    if new_subject == "jobs in 510-B":
        rows = [row for row in rows if row["area"] == "510-B"]
    if new_subject == "high risk jobs":
        rows = [row for row in rows if row["rbi_tier"] == "High"]
    if new_subject == "optional jobs":
        rows = [row for row in rows if not row["mandatory"]]
    if command == "count ":
        assert set(fresh["records"]) == identifiers(rows)
        assert fresh["rows"][0][-1] == str(len(rows))
    else:
        check_total(fresh, rows)


@pytest.mark.parametrize("intro", [
    "Show the top 3 jobs by cost",
    "Show high risk jobs. Show the top 3 of those jobs by cost",
    "Show high risk jobs. Show the top 3 of those jobs by cost. How many are optional",
])
@pytest.mark.parametrize("measure", ["total direct cost", "total cost", "total estimated cost", "total hours"])
def test_an_unnamed_total_uses_the_selected_jobs(question, site, intro, measure):
    reply = question(intro + ". What is the " + measure + "?")
    rows = jobs(site)
    if "risk" in intro:
        rows = [row for row in rows if row["rbi_tier"] == "High"]
    assert len(reply["tables"]) == intro.count(".") + 2
    check_total(reply["tables"][-1], ranked(rows), measure.split()[-1])


@pytest.mark.parametrize("unit", ["total headcount", "total staff", "people", "total personnel", "total hours"])
@pytest.mark.parametrize("where", ["across all areas", "in every zone", "for all areas on shift 26"])
def test_a_unit_or_area_change_preserves_the_craft(question, site, unit, where):
    previous = question("How many pipefitters work in 510-B on shift 26?")
    reply = question(f"What about {unit} {where}?", previous)
    schedule = site.app.state.schedule_client.get_schedule_and_simops()
    teams = [c for _, c in assignments(schedule, 26) if c["trade"] == "pipefitter"]
    assert members(reply) == {f"{c['crew_id']} @ 26" for c in teams}
    expected = sum(c["people"] for c in teams) * (schedule["shift_hours"] if "hours" in unit else 1)
    assert reply["tables"][0]["rows"] == [["Crew shifts", f"{expected:,}"]]
    assert "Area =" not in reply["tables"][0]["basis"]


@pytest.mark.parametrize("boundary", ["; please ", "? ", ", then ", "\n", " and could you "])
@pytest.mark.parametrize("ending", [
    "tell me the number that are mandatory", "give me the number of mandatory jobs",
    "tell me the count that are mandatory", "tell me the number of those that are mandatory",
    "show me the number which are mandatory", "give the count of those that are mandatory",
])
def test_a_second_count_is_a_command_on_both_routes(online, boundary, ending):
    client, calls, _ = online
    previous = ask(client, "Show the top 3 jobs by cost", **PACK)
    text = "Which of those jobs are optional" + boundary + ending + "?"
    for turn in (None, previous["turn"]):
        answer = ask(client, text, turn=turn, use_live_ai=True, **PACK)
        withheld(answer)
        assert "first" in answer["limit"] and "those" in answer["limit"]
    assert not calls


@pytest.mark.parametrize("prompt", [
    "What is the total cost?", "What is the total direct cost?", "What are the total hours?",
    "What is the estimated cost?", "Show total direct cost", "What is the cost?",
])
def test_a_single_total_after_a_rank_uses_the_displayed_jobs(question, site, prompt):
    initial = question("Show the top 3 jobs by cost")
    table, = question(prompt, initial)["tables"]
    check_total(table, ranked(jobs(site)), "hours" if "hours" in prompt else "cost")


@pytest.mark.parametrize("left", [
    "Of those jobs, how many are mandatory", "For those jobs, how many are mandatory",
    "How many of those jobs are mandatory", "How many are mandatory",
])
@pytest.mark.parametrize("right", ["count all jobs", "what is the total direct cost of all jobs"])
def test_explicit_all_jobs_overrides_a_leading_reference(question, site, left, right):
    initial = question("Show the top 3 jobs by cost")
    count, fresh = question(left + " and " + right + "?", initial)["tables"]
    rows = jobs(site)
    assert set(count["records"]) == identifiers(row for row in ranked(rows) if row["mandatory"])
    assert set(fresh["records"]) == identifiers(rows)
    if "cost" in right:
        check_total(fresh, rows)


@pytest.mark.parametrize("lead", ["Of those jobs, how many are mandatory", "How many of those are mandatory"])
@pytest.mark.parametrize("second,expected", [
    ("how many jobs are optional", 1),
    ("how many requests exceed 500 hours", 3),
    ("how many work requests are mandatory", 2),
    ("count jobs", 3),
    ("what is the total cost of the jobs", 3),
])
def test_repeating_a_noun_does_not_choose_a_different_population(question, site, lead, second, expected):
    original = question("Show the top 3 jobs by cost")
    chosen = ranked(jobs(site))
    left, right = question(lead + " and " + second + "?", original)["tables"]
    assert set(left["records"]) == identifiers(r for r in chosen if r["mandatory"])
    assert len(right["records"]) == expected
    assert set(right["records"]) <= identifiers(chosen)


@pytest.mark.parametrize("prompt", [
    "What is the total cost and how many jobs are there?",
    "What is the total cost and the number of jobs?",
    "What is the total direct cost and how many work requests are there?",
    "What is the total cost and count jobs?",
    "What is the total cost and how many jobs are optional?",
    "What is the total cost and how many jobs exceed 500 hours?",
])
def test_a_bare_total_cannot_mix_the_ranked_three_with_the_complete_register(question, site, prompt):
    initial = question("Show the top 3 jobs by cost")
    answer = question(prompt, initial)
    withheld(answer)
    assert "first" in answer["limit"]
    explicit = question("Of those jobs, " + prompt.lower(), initial)
    amount, count = explicit["tables"]
    chosen = ranked(jobs(site))
    check_total(amount, chosen)
    assert set(count["records"]) == identifiers(r for r in chosen if "optional" not in prompt or not r["mandatory"])


@pytest.mark.parametrize("prompt", [
    "Of those jobs, how many are mandatory and which job has the most hours?",
    "What is the total cost and count all jobs?",
    "What is the total cost and how many high risk jobs are there?",
])
def test_an_unresolved_switch_of_population_is_not_a_whole_register_answer(online, prompt):
    client, calls, _ = online
    previous = ask(client, "Show the top 3 jobs by cost", **PACK)
    response = ask(client, prompt, turn=previous["turn"], use_live_ai=True, **PACK)
    withheld(response)
    assert "first" in response["limit"] and not calls


@pytest.mark.parametrize("unit", ["headcount", "people", "personnel", "hours"])
@pytest.mark.parametrize("point", ["", " on shift 26"])
def test_moving_between_areas_retains_the_selected_craft(question, unit, point):
    original = question("How many pipefitters work in 510-B on shift 26?")
    moved = question(f"What about total {unit} in 510-C{point}?", original)
    assert not moved["tables"]
    assert "Trade = pipefitter" in moved["facts"][0]["text"] and "Area = 510-C" in moved["facts"][0]["text"]
    back = question(f"What about total {unit} in 510-B{point}?", original)
    assert members(back) == members(original)
    assert back["tables"][0]["rows"][0][-1] == ("120" if unit == "hours" else "10")
    all_staff = question(f"What about all staff in 510-C{point}?", original)
    direct = question("How many people are assigned in 510-C on shift 26?")
    assert members(all_staff) == members(direct)
    assert all_staff["tables"][0]["rows"] == [["Crew shifts", "20"]]


@pytest.mark.parametrize("count", [
    "how many jobs are there", "the number of jobs", "how many work requests are there",
    "count jobs", "how many jobs are optional", "how many jobs exceed 500 hours",
])
def test_asking_for_a_number_first_keeps_the_same_jobs_as_asking_for_cost_first(question, site, count):
    previous = question("Show the top 3 jobs by cost")
    total = "what is the total direct cost"
    a = question(f"{total} and {count}?", previous)
    b = question(f"{count} and {total}?", previous)
    withheld(a)
    withheld(b)
    assert a["limit"] == b["limit"] and "first" in a["limit"]
    explicit_a = question(f"Of those jobs, {total} and {count}?", previous)
    explicit_b = question(f"Of those jobs, {count} and {total}?", previous)
    assert len(explicit_a["tables"]) == len(explicit_b["tables"]) == 2
    check_total(explicit_a["tables"][0], ranked(jobs(site)))
    assert explicit_a["tables"] == explicit_b["tables"][::-1]


@pytest.mark.parametrize("count", ["count optional jobs", "how many optional jobs are there"])
def test_an_explicit_leading_list_governs_a_second_filter_on_that_list(question, count):
    previous = question("Show the top 3 jobs by cost")
    count1, count2 = question(f"Of those jobs, how many are mandatory and {count}?", previous)["tables"]
    assert set(count1["records"]) == {"WR-5A-0152", "WR-5A-0007"}
    assert count2["records"] == ["WR-5A-0012"]


@pytest.mark.parametrize("intro", ["Show high risk jobs", "Show the top 3 jobs by cost"])
@pytest.mark.parametrize("narrow", ["How many of those are optional", "How many are mandatory"])
@pytest.mark.parametrize("measure", [
    "How many exceed 1000 hours", "How many are high risk", "What is the total direct cost", "What are the total hours",
])
def test_a_count_and_a_later_measure_reuse_the_list_across_turns(question, site, intro, narrow, measure):
    first = question(intro)
    filtered = question(narrow + "?", first)
    back = question(measure + "?", filtered)
    together = question(f"{intro}. {narrow}? {measure}?")
    assert len(together["tables"]) == 3
    assert together["tables"][1] == filtered["tables"][0]
    assert back["tables"] == together["tables"][2:]
    rows = jobs(site)
    selected = ranked(rows) if "top" in intro else [r for r in rows if r["rbi_tier"] == "High"]
    if "total" in measure:
        check_total(back["tables"][0], selected, measure.split()[-1])
    elif "exceed" in measure:
        assert members(back) == identifiers(r for r in selected if r["estimate_hours"] > 1000)
    else:
        assert members(back) == identifiers(r for r in selected if r["rbi_tier"] == "High")
    # An explicit reference still narrows the last answer.
    same = question("What is the total cost of those jobs?", filtered)
    check_total(same["tables"][0], [row for row in selected if row["request_id"] in members(filtered)])


@pytest.mark.parametrize("n", ["three", "3", "two", "4", "30", "103"])
@pytest.mark.parametrize("prefix", ["", "How many of those are mandatory and "])
def test_a_numbered_all_reference_needs_the_exact_displayed_size(question, site, n, prefix):
    previous = question("Show the top 3 jobs by cost")
    answer = question(f"{prefix}what is the total direct cost of all {n} jobs?", previous)
    if n in {"3", "three"}:
        check_total(answer["tables"][-1], ranked(jobs(site)))
        assert len(answer["tables"]) == (2 if prefix else 1)
    else:
        withheld(answer)


@pytest.mark.parametrize("name", ["optional jobs", "jobs in 510-B", "high risk jobs"])
def test_an_unattached_second_qualifier_needs_a_subject_before_any_ai(online, name):
    client, calls, _ = online
    previous = ask(client, "Show the top 3 jobs by cost", **PACK)
    result = ask(client, f"How many of those are mandatory and how many {name} are there?",
                 turn=previous["turn"], use_live_ai=True, **PACK)
    withheld(result)
    assert "first" in result["limit"] and not calls


@pytest.mark.parametrize("text", [
    "Average number of jobs per area", "What is the mean count of work requests by area?",
    "Average jobs per area", "What is the average number of mandatory jobs per area?",
])
def test_an_average_of_job_counts_is_not_the_register_size(online, text):
    client, calls, _ = online
    answer = ask(client, text, use_live_ai=True, **PACK)
    withheld(answer)
    assert "counts" in answer["limit"] and not calls


def test_total_number_and_average_direct_cost_are_independent_questions(question, site):
    rows = jobs(site)
    count, = question("What is the total number of jobs?")["tables"]
    assert count["rows"][0][-1] == str(len(rows))
    cost, = question("What is the average direct cost of jobs?")["tables"]
    assert set(cost["records"]) == identifiers(rows)
    assert cost["rows"][0][-1] == f"${sum(r['estimate_cost_usd'] for r in rows) / len(rows):,.1f}"


@pytest.mark.parametrize("intro", ["Show high risk jobs", "Show the top 3 jobs by cost"])
@pytest.mark.parametrize("narrow", ["How many of those are optional", "How many are mandatory"])
@pytest.mark.parametrize("first,second", [
    ("how many exceed 1000 hours", "how many of those are high risk"),
    ("how many exceed 1000 hours", "what is the total cost of those jobs"),
    ("what is the total direct cost", "how many of those are high risk"),
])
def test_a_bare_measure_and_an_explicit_subset_after_a_count_need_clarification(
        online, intro, narrow, first, second):
    client, calls, _ = online
    listed = ask(client, intro, **PACK)
    selected = ask(client, narrow + "?", turn=listed["turn"], **PACK)
    for left, right in ((first, second), (second, first)):
        prompt = f"{left} and {right}?"
        for text, turn in [(prompt, selected["turn"]), (f"{intro}. {narrow}? {prompt}", "")]:
            for live in (False, True):
                answer = ask(client, text, turn=turn, use_live_ai=live, **PACK)
                withheld(answer)
                assert "first" in answer["limit"]
    assert not calls


@pytest.mark.parametrize("noun", ["jobs", "work requests", "requests"])
def test_numbered_whole_register_uses_issued_size_even_after_a_rank(question, site, noun):
    rows = jobs(site)
    total = f"What is the total direct cost of all {len(rows)} {noun}?"
    check_total(question(total)["tables"][0], rows)
    previous = question("Show the top 3 jobs by cost")
    check_total(question(total, previous)["tables"][0], rows)
    left, right = question(
        f"How many of those are mandatory and count all {len(rows)} {noun}?", previous)["tables"]
    assert set(left["records"]) == identifiers(r for r in ranked(rows) if r["mandatory"])
    assert set(right["records"]) == identifiers(rows)
    for change in (-1, 1):
        withheld(question(f"What is the total cost of all {len(rows)+change} {noun}?", previous))


@pytest.mark.parametrize("noun", ["tasks", "activities"])
def test_list_all_tasks_checks_the_issued_count(question, site, noun):
    activities = site.app.state.schedule_client.get_schedule_and_simops()["activities"]
    ids = {a["activity_id"] for a in activities}
    for prior in (None, question("Show the top 3 jobs by cost")):
        answer = question(f"List all {len(ids)} {noun}", prior)
        table, = answer["tables"]
        assert set(table["records"]) == ids
        assert {row[0] for row in table["rows"]} == ids
        withheld(question(f"List all {len(ids)+1} {noun}", prior))


@pytest.mark.parametrize("lead", ["How many of those start on shift 26", "How many of those exceed 500 hours"])
def test_a_job_count_following_an_activity_count_can_start_its_own_list(question, site, lead):
    previous = question("Show critical activities")
    a = question(lead + "?", previous)
    b = question(lead + " and how many mandatory jobs are there?", previous)
    # Zero matches have a fact with the criteria and no table.
    assert b["facts"][0]["text"] == a["facts"][0]["text"]
    if "shift 26" in lead:
        assert "0 of 26 scheduled activities" in b["facts"][0]["text"]
    assert b["tables"][:-1] == a["tables"]
    assert set(b["tables"][-1]["records"]) == identifiers(row for row in jobs(site) if row["mandatory"])


@pytest.mark.parametrize("prompt", [
    "What is the average job count per area?", "How many jobs does each area have on average?",
    "How many jobs are there on average per area?", "What is the mean work request count by area?",
])
def test_an_average_of_counts_in_either_word_order_never_returns_the_register_size(online, prompt):
    client, calls, _ = online
    answer = ask(client, prompt, use_live_ai=True, **PACK)
    withheld(answer)
    assert "counts" in answer["limit"] and not calls
