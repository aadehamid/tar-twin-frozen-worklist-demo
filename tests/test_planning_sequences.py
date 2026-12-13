"""Verify which set each command uses, independently of the way the user separates them."""

import pytest

from test_planning_groups import jobs, members, question
from test_planning_meaning import withheld
from test_planning_population import assignments
from test_turnaround_questions import PACK, ask, online, online_app, site


@pytest.mark.parametrize("separator", ["? ", " and ", "; please ", "\n", ", then "])
@pytest.mark.parametrize("first,second,area,threshold", [
    ("How many jobs in 510-C are mandatory", "how many jobs over 500 hours are high risk", "", True),
    ("How many jobs are mandatory", "how many jobs are high risk in 510-B", "510-B", False),
    ("How many jobs are mandatory", "how many jobs in 510-B are high risk", "510-B", False),
    ("How many jobs are mandatory", "how many jobs over 500 hours are high risk outside 510-B", "!510-B", True),
    ("How many jobs are mandatory", "how many jobs outside 510-B over 500 hours are high risk", "!510-B", True),
    ("How many jobs over 500 hours are mandatory", "how many jobs are high risk", "", False),
])
def test_later_counts_belong_to_the_nearest_named_population(question, site, separator, first, second, area, threshold):
    prompt = separator.join((first, second, "how many are optional"))
    left, middle, right = question(prompt + "?")["tables"]
    assert left["records"] == question(first + "?")["tables"][0]["records"]
    scope = [r for r in jobs(site) if (not threshold or r["estimate_hours"] > 500)
             and (not area or (r["area"] == area.lstrip("!")) != area.startswith("!"))]
    assert set(middle["records"]) == {r["request_id"] for r in scope if r["rbi_tier"] == "High"}
    assert set(right["records"]) == {r["request_id"] for r in scope if not r["mandatory"]}


@pytest.mark.parametrize("intro", ["Show high risk jobs", "List jobs over 500 hours"])
@pytest.mark.parametrize("next_list,field", [
    ("Show the top 3 of those jobs by cost", "estimate_cost_usd"),
    ("List the top 3 of those jobs by hours", "estimate_hours"),
])
@pytest.mark.parametrize("join", [". ", " and ", "; please ", "\n", ", "])
def test_a_ranked_subset_becomes_the_subject_of_the_next_counts(question, site, intro, next_list, field, join):
    result = question(join.join((intro, next_list, "How many are optional", "How many are mandatory?")))
    first, ranked, *counts = result["tables"]
    chosen = [r for r in jobs(site) if r["rbi_tier"] == "High"] if "risk" in intro else [
        r for r in jobs(site) if r["estimate_hours"] > 500]
    assert set(first["records"]) == {r["request_id"] for r in chosen}
    ordered = sorted(chosen, key=lambda r: (-r[field], r["request_id"]))[:3]
    assert [row[0] for row in ranked["rows"]] == [r["request_id"] for r in ordered]
    # An empty selection yields a fact with its filters but no table.
    for required in (False, True):
        expected = {r["request_id"] for r in ordered if bool(r["mandatory"]) == required}
        if expected:
            table = counts.pop(0)
            assert set(table["records"]) == expected
            assert table["rows"][0][-1] == str(len(expected))
        else:
            flag = "yes" if required else "no"
            assert any("No matching records" in f["text"] and f"Mandatory = {flag}" in f["text"]
                       and "within the 3" in f["text"] for f in result["facts"])
    assert not counts


@pytest.mark.parametrize("first", ["How many pipefitters work", "How many pipefitter hours are assigned"])
@pytest.mark.parametrize("edit,unit", [
    ("What about all trade hours in 510-B?", "hours"),
    ("What about all crafts?", ""), ("And all trades?", ""),
    ("How about all the crafts in 510-B?", ""),
    ("What about hours across all trades?", "hours"),
    ("What about staff across all crafts?", "people"),
    ("All trades instead?", ""), ("Across all crafts?", ""),
    ("What about all crafts on shift 26?", ""),
    ("And all trades in 510-B on shift 26?", ""),
    ("What about all craft hours?", "hours"),
    ("What about all trade hrs?", "hours"),
    ("What about the total across all trades on shift 26?", ""),
    ("What about all trades combined?", ""),
    ("What about everyone?", "people"),
])
def test_an_all_crafts_edit_removes_one_filter_and_retains_the_location(question, site, first, edit, unit):
    previous = question(f"{first} in 510-B on shift 26?")
    reply = question(edit, previous)
    schedule = site.app.state.schedule_client.get_schedule_and_simops()
    area = {a["activity_id"] for a in schedule["activities"] if a["area"] == "510-B"}
    teams = [t for k, t in assignments(schedule, 26) if k in area]
    assert members(reply) == {f"{t['crew_id']} @ 26" for t in teams}
    table, = reply["tables"]
    hours = unit == "hours" or not unit and "hours" in first
    assert table["rows"] == [["Crew shifts", "288" if hours else "24"]]
    assert "Trade =" not in table["basis"]
    revised = question("What about pipefitters?", reply)
    assert len(members(revised)) == 1 and "pipefitter" in revised["tables"][0]["basis"]


@pytest.mark.parametrize("delimiter", [
    "; please ", ", please ", " and please ", ", then please ", " and then please ",
    "\n", "\r\nPlease ", "\n\n  ", " — please ", ". Please ", "? Also ", "; can you ", " and could you ",
])
@pytest.mark.parametrize("end", [
    "count how many of those are mandatory", "how many have over 1000 hours", "how many are mandatory",
    "tell me how many of those are mandatory", "how many over 1000 hours", "what is the total cost",
])
def test_an_edit_that_can_point_to_two_lists_requires_clarification(question, delimiter, end):
    original = question("Show the top 3 jobs by cost")
    text = "Which of those jobs are optional" + delimiter + end
    reply = question(text, original)
    withheld(reply)
    assert "first" in reply["limit"] and "those" in reply["limit"]


@pytest.mark.parametrize("separator", ["; please ", "\n", ", ", " and please "])
def test_the_brief_and_live_guard_share_the_same_boundaries(online, separator):
    client, calls, _ = online
    first = ask(client, "Show the top 3 jobs by cost", **PACK)
    prompt = "Which of those jobs are optional" + separator + "how many have over 1000 hours?"
    for turn in (None, first["turn"]):
        reply = ask(client, prompt, turn=turn, use_live_ai=True, **PACK)
        withheld(reply)
        assert "first" in reply["limit"] and "those" in reply["limit"]
    assert not calls


@pytest.mark.parametrize("edit,subject", [
    ("What about all areas?", "pipefitters"),
    ("And across all zones?", "pipefitters"),
    ("What about all trades in all areas?", "people"),
    ("What about all areas and all crafts?", "people"),
    ("What about all trade hours across all areas?", "hours"),
])
def test_independent_scope_changes_match_the_shift_roster(question, site, edit, subject):
    previous = question("How many pipefitters work in 510-B on shift 26?")
    response = question(edit, previous)
    schedule = site.app.state.schedule_client.get_schedule_and_simops()
    teams = [c for _, c in assignments(schedule, 26) if subject != "pipefitters" or c["trade"] == "pipefitter"]
    assert members(response) == {f"{t['crew_id']} @ 26" for t in teams}
    expected = sum(t["people"] for t in teams) * (schedule["shift_hours"] if subject == "hours" else 1)
    assert response["tables"][0]["rows"] == [["Crew shifts", f"{expected:,}"]]


@pytest.mark.parametrize("sep", [", please tell me ", " and also ", "; can you please ", ", "])
def test_a_courteous_request_is_still_a_separate_count(question, sep):
    result = question("How many jobs are high risk in 510-B" + sep + "how many are optional?")
    assert [len(t["records"]) for t in result["tables"]] == [18, 19]


@pytest.mark.parametrize("edit", [
    "What about other trades?", "What about all crews?",
    "What about other areas?", "What about all crafts except pipefitters?",
    "What about other shifts?", "What about all trades in all areas except 510-B?",
])
def test_an_unresolved_staffing_edit_cannot_repeat_the_previous_assignment(question, edit):
    previous = question("How many pipefitters work in 510-B on shift 26?")
    withheld(question(edit, previous))


@pytest.mark.parametrize("edit,field", [
    ("What about area totals?", "area"), ("And trade totals?", "trade"),
    ("What about activity totals?", "activity"),
])
def test_a_crew_breakdown_identifies_the_group(question, edit, field):
    previous = question("How many people work on shift 26?")
    reply = question(edit, previous)
    control = question(f"How many people work on shift 26 by {field}?")
    assert control["tables"] == reply["tables"] and len(reply["tables"][0]["rows"]) > 1


@pytest.mark.parametrize("measure,amount", [("cost", "$1,246,320"), ("hours", "4,896")])
@pytest.mark.parametrize("prompt,position", [
    ("Of those jobs, what is the total {measure} and how many are mandatory?", 0),
    ("What is the total {measure} of those jobs and how many are mandatory?", 0),
    ("What is their total {measure} and how many are mandatory?", 0),
    ("Show their total {measure} and how many are mandatory?", 0),
    ("Of those jobs, how many are mandatory and what is the total {measure}?", 1),
    ("How many of those jobs are mandatory and what is the total {measure}?", 1),
])
def test_a_total_and_a_count_measure_the_same_ranked_set(question, site, prompt, position, measure, amount):
    from twin.planning_subject import nested_rank_limit

    first = question("Show the top 3 jobs by cost")
    rows = sorted(jobs(site), key=lambda r: (-r["estimate_cost_usd"], r["request_id"]))[:3]
    text = prompt.format(measure=measure)
    assert not nested_rank_limit(text)
    answer = question(text, first)
    assert len(answer["tables"]) == 2
    aggregate, count = answer["tables"][position], answer["tables"][1 - position]
    assert set(aggregate["records"]) == {r["request_id"] for r in rows}
    assert aggregate["rows"][0][-1] == amount
    assert set(count["records"]) == {r["request_id"] for r in rows if r["mandatory"]}
    assert count["rows"][0][-1] == "2"


@pytest.mark.parametrize("kind", ["trades", "crafts", "areas", "zones"])
@pytest.mark.parametrize("scope", ["", " in 510-B"])
def test_both_cannot_mean_every_assignment(question, site, kind, scope):
    schedule = site.app.state.schedule_client.get_schedule_and_simops()
    roster = assignments(schedule, 26)
    assert len({c["trade"] for _, c in roster}) == 5
    assert len({a["area"] for a in schedule["activities"] if 26 in a["scheduled_shifts"]}) == 6
    initial = question(f"How many pipefitters work{scope} on shift 26?")
    response = question(f"What about both {kind}?", initial)
    withheld(response)
    assert "two" in response["limit"].lower()


@pytest.mark.parametrize("subject", ["mandatory jobs", "optional jobs", "jobs in 510-B", "jobs over 500 hours"])
def test_an_extra_filter_on_a_total_cannot_change_the_population_silently(question, subject):
    previous = question("Show the top 3 jobs by cost")
    result = question(f"What is the total cost of those {subject} and how many are mandatory?", previous)
    withheld(result)


def test_an_unresolved_pair_is_never_sent_to_a_model(online):
    client, calls, _ = online
    prior = ask(client, "How many pipefitters work on shift 26?", **PACK)
    for subject in ("areas", "trades", "of the crafts"):
        withheld(ask(client, f"What about both {subject}?", turn=prior["turn"], use_live_ai=True, **PACK))
    assert not calls


@pytest.mark.parametrize("command", [
    "Which of those jobs has the highest total cost", "Which of those jobs has the highest cost",
    "List those jobs with the most total hours", "Show the top 3 of those jobs by total cost",
    "Show the top 3 of those jobs by cost", "Show the bottom 3 of those jobs by total hours",
    "Which of those jobs has the lowest total cost", "Rank the top 3 of those jobs by total cost",
])
@pytest.mark.parametrize("separator", [" and ", "; please ", "\n"])
def test_a_measure_in_a_rank_does_not_make_it_a_total(online, command, separator):
    client, calls, _ = online
    first = ask(client, "Show high risk jobs", **PACK)
    prompt = command + separator + "how many are mandatory?"
    for turn in (first["turn"], None):
        result = ask(client, prompt, turn=turn, use_live_ai=True, **PACK)
        withheld(result)
        assert "first" in result["limit"] and "those" in result["limit"]
    assert not calls


@pytest.mark.parametrize("prompt,amount", [
    ("What is the cost of those jobs", "$1,246,320"),
    ("What do those jobs cost", "$1,246,320"),
    ("What is the combined cost of those jobs", "$1,246,320"),
    ("What are their costs", "$1,246,320"),
    ("What are the estimated hours for those jobs", "4,896"),
    ("What is the sum of their hours", "4,896"),
    ("How many hours do those jobs have", "4,896"),
])
@pytest.mark.parametrize("separator", [" and ", ", please ", "? "])
def test_a_whole_list_measure_does_not_require_the_word_total(question, prompt, amount, separator):
    first = question("Show the top 3 jobs by cost")
    text = prompt + separator + "how many are mandatory?"
    total, count = question(text, first)["tables"]
    assert set(total["records"]) == {"WR-5A-0152", "WR-5A-0007", "WR-5A-0012"}
    assert total["rows"][0][-1] == amount
    assert set(count["records"]) == {"WR-5A-0152", "WR-5A-0007"}


@pytest.mark.parametrize("prompt", [
    "Show those optional jobs and how many are mandatory?",
    "What are those optional jobs and how many are high risk?",
    "What is the combined cost of those optional jobs and how many are mandatory?",
    "What is the total cost of those jobs over 500 hours and how many are optional?",
])
def test_the_resolved_selection_blocks_an_implicit_reference_before_ai(online, prompt):
    client, calls, _ = online
    first = ask(client, "Show high risk jobs", **PACK)
    answer = ask(client, prompt, turn=first["turn"], use_live_ai=True, **PACK)
    withheld(answer)
    assert "first" in answer["limit"] and not calls


@pytest.mark.parametrize("intro", ["Show high risk jobs", "Show the top 3 jobs by cost"])
@pytest.mark.parametrize("total,measure", [
    ("What is the total cost", "estimate_cost_usd"),
    ("What is the total direct cost", "estimate_cost_usd"),
    ("Show the total estimated cost", "estimate_cost_usd"),
    ("What are the total hours", "estimate_hours"),
    ("What is the average direct cost", "estimate_cost_usd"),
    ("What is the direct cost", "estimate_cost_usd"),
    ("What are the hours", "estimate_hours"),
])
@pytest.mark.parametrize("separator", [" and ", "; please ", "? "])
def test_a_later_reference_gives_the_opening_measure_its_subject(question, site, intro, total, measure, separator):
    previous = question(intro)
    rows = jobs(site)
    chosen = ([r for r in rows if r["rbi_tier"] == "High"] if "risk" in intro else
              sorted(rows, key=lambda r: (-r["estimate_cost_usd"], r["request_id"]))[:3])
    prompt = total + separator + "how many of those are mandatory?"
    amount, count = question(prompt, previous)["tables"]
    assert set(amount["records"]) == {r["request_id"] for r in chosen}
    assert set(count["records"]) == {r["request_id"] for r in chosen if r["mandatory"]}
    if "average" not in total:
        prefix = "$" if measure == "estimate_cost_usd" else ""
        assert amount["rows"][0][-1] == prefix + f"{sum(r[measure] for r in chosen):,}"
    else:
        average = sum(r[measure] for r in chosen) / len(chosen)
        assert float(amount["rows"][0][-1].strip("$").replace(",", "")) == pytest.approx(average, abs=0.01)
    reverse = question("How many of those are mandatory" + separator + total.lower() + "?", previous)
    assert reverse["tables"] == [count, amount]


@pytest.mark.parametrize("population", ["all jobs", "jobs in 510-B", "high risk jobs"])
def test_a_named_subject_for_the_opening_measure_replaces_the_previous_rows(question, site, population):
    previous = question("Show the top 3 jobs by cost")
    chosen = jobs(site)
    if population == "jobs in 510-B":
        chosen = [r for r in chosen if r["area"] == "510-B"]
    elif population == "high risk jobs":
        chosen = [r for r in chosen if r["rbi_tier"] == "High"]
    text = f"What is the total direct cost of {population} and how many of those are mandatory?"
    amount, count = question(text, previous)["tables"]
    assert set(amount["records"]) == {r["request_id"] for r in chosen}
    assert set(count["records"]) == {r["request_id"] for r in chosen if r["mandatory"]}


@pytest.mark.parametrize("first", ["Tell me the total direct cost", "What is the total direct cost"])
@pytest.mark.parametrize("second", ["how many are mandatory?", "how many of those are mandatory?"])
def test_the_opening_measure_cannot_infer_all_jobs_from_a_field_name(question, first, second):
    previous = question("Show high risk jobs")
    amount, count = question(first + " and " + second, previous)["tables"]
    assert len(amount["records"]) == 103 and amount["rows"][0][-1] == "$18,587,160"
    assert len(count["records"]) == 64
