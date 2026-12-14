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
    count, fresh = question(prompt, previous)["tables"]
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
