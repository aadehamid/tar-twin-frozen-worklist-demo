"""Counterexamples from planner questions. Exercise the HTTP boundary with the actual PPC issue."""
import json

import pytest

from test_turnaround_questions import PACK, ROOT, ask, online, said, site


def withheld(answer):
    assert not answer["facts"] and not answer.get("tables"), said(answer)[:240]


def test_follow_up_intersects_same_field_instead_of_replacing_it(site):
    outside = ask(site, "How many jobs are outside 510-C?")
    answer = ask(site, "How many of those are in 510-C?", turn=outside["turn"])
    assert "No matching" in said(answer) and "Area !=" in said(answer) and "Area =" in said(answer)
    required = ask(site, "How many jobs are mandatory?")
    assert "No matching" in said(ask(site, "How many of those are optional?", turn=required["turn"]))
    jobs = ask(site, "How many jobs are in 510-C?")
    money = ask(site, "What is their total direct cost?", turn=jobs["turn"])
    assert "$6,250,700" in said(money)
    assert set(money["tables"][0]["records"]) == set(jobs["tables"][0]["records"])
    newer = ask(site, "What about 510-B instead?", turn=jobs["turn"])
    assert "510-B" in said(newer) and "510-C" not in said(newer)


def test_excluded_from_an_area_is_never_inside_that_area(site):
    excluded = ask(site, "How many jobs are excluded from 510-C?")
    assert "Area !=" in said(excluded)
    assert len(excluded["tables"][0]["records"]) == 154


def test_cross_table_reference_requires_the_same_jobs(site):
    selected = ask(site, "How many jobs use shared scaffolding?")
    users = set(selected["tables"][-1]["records"])
    repairs = ask(site, "List open temporary repairs")
    repair_jobs = {r[1] for r in repairs["tables"][0]["rows"]}
    related = ask(site, "How many of those have open temporary repairs?", turn=selected["turn"])
    expected = users & repair_jobs
    assert len(users) == 74 and len(repair_jobs) == 8
    assert set(related["tables"][-1]["records"]) == expected if expected else "No matching" in said(related)
    withheld(ask(site, "How many of those have permits?", turn=selected["turn"]))


@pytest.mark.parametrize("limit,metric", [(3, "hours"), (8, "cost"), (5, "hours")])
def test_follow_up_uses_explicit_ranking_even_when_limit_equals_default(site, limit, metric):
    first = ask(site, f"Show the top {limit} jobs by {metric} in 510-C")
    visible = {r[0] for r in first["tables"][0]["rows"]}
    assert len(visible) == limit
    intake = site.app.state.sync_engine.list_scope_items("EX-DEMO")
    expected = [r for r in intake if r["request_id"] in visible and r["mandatory"]]
    count = ask(site, "How many of those jobs are mandatory?", turn=first["turn"])
    assert set(count["tables"][-1]["records"]) == {r["request_id"] for r in expected}
    hours = ask(site, "How many direct hours for those jobs?", turn=count["turn"])
    assert hours["tables"][-1]["rows"][0][-1] == f"{sum(r['estimate_hours'] for r in expected):,}"
    if limit == 3:
        assert len(expected) == 1
    all_jobs = ask(site, "List work requests in 510-C")
    full = ask(site, "How many of those are mandatory?", turn=all_jobs["turn"])
    assert len(full["tables"][-1]["records"]) == 16


def test_wrong_table_cannot_authorize_itself_or_clear_a_filter(online):
    client, _, cfg = online
    for table in ("permits", "risk", "repairs", "equipment", "history", "labor"):
        cfg["proposal"] = {"reads": [{"source": table, "op": "count"}]}
        result = ask(client, "How many submissions are high risk?", use_live_ai=True)
        assert result["explanation"] == "fallback", table
        withheld(result)
    cfg["proposal"] = {"reads": [{"source": "work", "op": "count", "where": ["risk=High"]}]}
    result = ask(client, "How many submissions are high risk?", use_live_ai=True)
    assert result["explanation"] == "live" and len(result["tables"][0]["records"]) == 103
    cfg["proposal"] = {"reads": [{"source": "permits", "op": "count"}]}
    withheld(ask(client, "How many presentations are there?", use_live_ai=True))


def test_a_finish_slip_cannot_become_a_start_delay(site):
    for change in ("finishes 2 shifts later", "finishes 2 shifts late", "completion slips by 2 shifts",
                   "ends a day late", "takes 2 more shifts"):
        withheld(ask(site, f"What if ACT-5A-100 {change}?"))
    assert "from shift 56 to 58" in said(ask(site, "What if ACT-5A-100 starts 2 shifts late?"))


def test_new_finish_distinguishes_trial_target_handback_and_ambiguous_names(site):
    slip = ask(site, "What if ACT-5A-140 slips by 2 shifts?")
    for name, aid, shift in [("handback", "260", 56), ("radiography sweep", "210", 30), ("ACT-5A-160", "160", 42)]:
        answer = ask(site, f"What is the new finish for {name}?", turn=slip["turn"])
        assert f"ACT-5A-{aid} · the proposed finish is shift {shift}" in said(answer)
    # Both ACT-5A-180 and ACT-5A-210 include radiography in the issued task name.
    ambiguous = ask(site, "What is the new finish for radiography?", turn=slip["turn"])
    withheld(ambiguous)
    assert all(k in ambiguous["limit"] for k in ("ACT-5A-180", "ACT-5A-210"))
    withheld(ask(site, "What is the new finish for the missing pump?", turn=slip["turn"]))


@pytest.mark.parametrize("question", [
    "What if ACT-5A-100 slips by 24 to 36 hours?",
    "What if ACT-5A-100 slips by 24 or 36 hours?",
    "What if ACT-5A-100 does not slip by 2 shifts?",
    "What if ACT-5A-100 slips by 2 or 3 shifts?",
    "What if we lose one or two scaffolding crews of six people for four shifts?",
    "What if we do not lose two scaffolding crews of six people for four shifts?",
    "What if we lose two scaffolding crews of 4 to 6 people for four shifts?",
    "What if the tube bundle arrives 2 or maybe 3 days late?",
    "What if the tube bundle doesn't arrive 3 days late?",
])
def test_quantities_and_negations_belong_to_the_entire_scenario(site, question):
    withheld(ask(site, question, **PACK))


def test_budget_needs_a_whole_target_and_no_silent_constraints(site):
    for variant in ("the budget reduction is $2 million", "there is a reduction of $2 million in the budget",
                    "the budget is $19 million and we keep the open repairs",
                    "the budget saving is $1 million", "the budget is $19M without cutting optional work"):
        withheld(ask(site, f"What if {variant}?"))
    assert "19,000,000" in said(ask(site, "If the budget is $19 million, where does that leave mandatory work?"))


def test_calendar_references_cannot_default_to_the_panel(site):
    following = ask(site, "Who works on the next shift?", shift=25)
    assert following["tables"] == ask(site, "Who works on shift 26?", shift=25)["tables"]
    withheld(ask(site, "Who works on the next shift?", shift=56))
    for wording in ("Which activities were planned for the 26th shift?",
                    "Which activities are planned for shifts 24 and also 26?",
                    "Show dependencies for ACT-5A-210 on the 25th shift",
                    "What time does the 24th shift start?"):
        withheld(ask(site, wording, shift=25))
    withheld(ask(site, "What time does the 24th shift start?", shift=25, turn=None))


@pytest.mark.parametrize("date", ["02/01", "two weeks ago", "3 days ago", "12/31", "last Friday"])
def test_unresolved_observation_date_blocks_all_provider_calls(online, date):
    client, calls, _ = online
    for fields in ({"turn": ""}, {"turn": None}):
        for question in ("How many permits were published", "What changes next shift"):
            withheld(ask(client, f"{question} as of {date}?", use_live_ai=True, **fields))
    assert not calls


def test_filters_and_output_units_are_separate(site):
    for text in ("Which trades are over 500 hours?", "How many jobs have estimated hours over 4 days?",
                 "How many jobs have hours below $200?", "How many jobs have hours above 5 weeks?"):
        withheld(ask(site, text))
    hours = ask(site, "What are the total hours for work requests with a cost over $100,000?")
    assert len(hours["tables"][0]["records"]) == 102
    assert hours["tables"][0]["rows"][0][1] == "93,276"
    for wording in ("How many estimated hours for jobs costing above $100,000?",
                    "How many direct labor hours on requests with cost above $100,000?"):
        assert ask(site, wording)["tables"][0]["rows"][0][1] == "93,276"
    money = ask(site, "What is the total direct cost of jobs with over 400 hours?")
    expected = sum(i["estimate_cost_usd"] for i in site.app.state.sync_engine.list_scope_items("EX-DEMO")
                   if i["estimate_hours"] > 400)
    assert money["tables"][0]["rows"][0][1] == f"${expected:,}"


def test_permit_type_and_review_status_must_filter_linked_results(site):
    for query in ("Which activities have cold work permits?", "How many shift reviews are approved?",
                  "Which activities need an approved permit?", "How many permits are cancelled?"):
        result = ask(site, query)
        assert not result["tables"] and (not result["facts"] or "No matching" in said(result))
    assert "SIMOPS-5A-01" in said(ask(site, "List shift reviews requiring review"))
    assert len(ask(site, "List draft permits")["tables"][0]["records"]) == 7


def test_predecessor_and_successor_questions_follow_only_the_requested_direction(site):
    issue = json.loads((ROOT / "data/upstream/unit5a-network.json").read_text())
    first = ask(site, "What about ACT-5A-140?")
    for label, index in (("predecessors", "successor"), ("successors", "predecessor")):
        expected = {(r["predecessor"], r["successor"]) for r in issue["links"] if r[index] == "ACT-5A-140"}
        for question in (f"Show the {label} of ACT-5A-140", f"Show {label}"):
            result = ask(site, question, turn=first["turn"])
            assert {(a, b) for a, b, *_ in result["tables"][0]["rows"]} == expected
    assert len(ask(site, "Show dependencies for ACT-5A-140")["tables"][0]["rows"]) == 3


def test_each_request_evaluates_one_population_and_one_intervention(site):
    for question in ("How many of the 10 most expensive work requests are mandatory?",
                     "What is the total cost of the top 3 jobs by hours?",
                     "Rank the top 35 jobs by cost", "List the top 0 jobs by cost",
                     "Show the next two shifts", "Which activities need excavation permits?",
                     "List shift reviews that have been waived",
                     "What if ACT-5A-100 ends two shifts earlier?",
                     "What if ACT-5A-100 starts two shifts early?"):
        withheld(ask(site, question))
    area = ask(site, "How many jobs are in 510-A?")
    answer = ask(site, "How about 510-B?", turn=area["turn"])
    assert answer["tables"] == ask(site, "How many jobs are in 510-B?")["tables"]
    slip = ask(site, "What if ACT-5A-100 starts 2 shifts later?")
    assert "from shift 56 to 58" in said(slip)
    for question in ("What is the new finish for ACT-5A-160 and handback?",
                     "What is the trial finish for radiography and restart?"):
        withheld(ask(site, question, turn=slip["turn"]))
    finish = ask(site, "When will handback finish now?", turn=slip["turn"])
    assert "ACT-5A-260 · the proposed finish is shift 58" in said(finish)
    assert len(ask(site, "List work permits")["tables"][0]["records"]) == 7


def test_live_read_cannot_widen_a_ranked_set_or_change_a_unit(online):
    client, _, cfg = online
    first = ask(client, "Show the top 3 jobs by hours in 510-C")
    cfg["proposal"] = {"reads": [{"source": "work", "op": "count", "where": ["area=510-C", "mandatory=yes"]}]}
    response = ask(client, "How many of those jobs are mandatory?", turn=first["turn"], use_live_ai=True)
    assert response["explanation"] == "live"
    assert len(response["tables"][-1]["records"]) == 1
    cfg["proposal"] = {"reads": [{"source": "work", "op": "sum", "measure": "cost", "where": ["cost>100000"]}]}
    response = ask(client, "What are the total hours for jobs with a cost over $100,000?", use_live_ai=True)
    assert response["explanation"] == "fallback"
    assert response["tables"][0]["rows"][0][1] == "93,276"
    cfg["proposal"] = {"reads": [{"source": "permits", "op": "list"}]}
    withheld(ask(client, "List cold-work permits", use_live_ai=True))
