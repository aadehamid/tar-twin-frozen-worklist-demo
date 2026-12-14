"""Counterexamples from planner questions. Exercise the HTTP boundary with the actual PPC issue."""
import json

import pytest

from test_turnaround_questions import PACK, ROOT, ask, online, online_app, said, site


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
    client, calls, cfg = online
    for table in ("permits", "risk", "repairs", "equipment", "history", "labor"):
        del calls[:]
        cfg["proposal"] = {
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": table, "op": "count"}]},
        }
        result = ask(client, "How many submissions are high risk?", use_live_ai=True)
        assert any(kind == "plan" for kind, _ in calls), table
        assert result["explanation"] == "fallback", table
        withheld(result)
    del calls[:]
    cfg["proposal"] = {
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "risk", "op": "=", "value": "High"}]}]},
    }
    result = ask(client, "How many submissions are high risk?", use_live_ai=True)
    assert any(kind == "plan" for kind, _ in calls)
    assert result["explanation"] == "live" and len(result["tables"][0]["records"]) == 103
    del calls[:]
    cfg["proposal"] = {
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "permits", "op": "count"}]},
    }
    withheld(ask(client, "How many presentations are there?", use_live_ai=True))
    assert any(kind == "plan" for kind, _ in calls)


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
    # A total over exactly the requested leaders is now supported.
    # No other qualifying records can contribute to the amount.
    first = ask(site, "What is the total cost of the top 3 jobs by hours?")
    jobs = site.app.state.sync_engine.list_scope_items("EX-DEMO")
    leaders = sorted(jobs, key=lambda row: (-row["estimate_hours"], row["request_id"]))[:3]
    assert first["tables"][0]["records"] == [r["request_id"] for r in leaders]
    assert sum(r["estimate_cost_usd"] for r in leaders) == 1_202_540
    assert "$1,202,540" in first["facts"][0]["text"]
    for question in ("How many of the 10 most expensive work requests are mandatory?",
                     "What is the average cost of the top 3 jobs by hours?",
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
    client, calls, cfg = online
    first = ask(client, "Show the top 3 jobs by hours in 510-C")
    del calls[:]
    cfg["proposal"] = {
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [{
                "source": "work",
                "op": "count",
                "from_prior": "same_population",
                "where": [{"field": "area", "op": "=", "value": "510-C"}, {"field": "mandatory", "op": "=", "value": "yes"}],
            }],
        },
    }
    response = ask(client, "How many of those jobs are mandatory?", turn=first["turn"], use_live_ai=True)
    assert any(kind == "plan" for kind, _ in calls)
    assert response["explanation"] == "live"
    assert len(response["tables"][-1]["records"]) == 1
    del calls[:]
    cfg["proposal"] = {
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [{
                "source": "work",
                "op": "sum",
                "measure": "cost",
                "where": [{"field": "cost", "op": ">", "value": "100000"}],
            }],
        },
    }
    response = ask(client, "What are the total hours for jobs with a cost over $100,000?", use_live_ai=True)
    assert any(kind == "plan" for kind, _ in calls)
    assert response["explanation"] == "fallback"
    assert response["tables"][0]["rows"][0][1] == "93,276"
    del calls[:]
    cfg["proposal"] = {
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "permits", "op": "list"}]},
    }
    withheld(ask(client, "List cold-work permits", use_live_ai=True))
    assert not any(kind == "plan" for kind, _ in calls)  # blocked by pre-model cold-work guard


def test_replacement_repeats_the_rank_and_subset_keeps_the_rows(site):
    def top(area="510-C", end="top", size=3, by="hours"):
        return ask(site, f"Show the {end} {size} jobs in {area} by {by}")
    first = top()
    for question, expected in (("What about 510-B instead?", top(area="510-B")),
                               ("How about the bottom 3?", top(end="bottom")),
                               ("What about by cost?", top(by="cost")),
                               ("What about the bottom 5 by cost in 510-A?", top("510-A", "bottom", 5, "cost"))):
        replacement = ask(site, question, turn=first["turn"])
        assert replacement["tables"] == expected["tables"], question
        visible = {r[0] for r in expected["tables"][0]["rows"]}
        another = ask(site, "What are their total hours?", turn=replacement["turn"])
        assert set(another["tables"][0]["records"]) == visible
    subset = ask(site, "How many of those are in 510-B?", turn=first["turn"])
    assert not subset["tables"] and "No matching" in said(subset)


def test_finish_uses_one_existing_trial_and_makes_no_claim_about_restart(site):
    slip = ask(site, "What if ACT-5A-100 slips by 1 shift?")
    for text in ("What is the new finish if ACT-5A-140 slips by 2 shifts?",
                 "What is the new finish for ACT-5A-140 if it slips 3 shifts?",
                 "What is the new finish for ACT-5A-140 after another delay?",
                 "What is the new finish for restart?"):
        withheld(ask(site, text, turn=slip["turn"]))
    assert "ACT-5A-100" in said(ask(site, "When will it finish now?", turn=slip["turn"]))


def test_review_status_and_permit_requirement_are_different_questions(site):
    for state in ("open", "pending", "outstanding"):
        for text in (f"How many shift reviews are {state}?", f"Which {state} shift reviews are there?"):
            row = ask(site, text)
            assert row["tables"][0]["records"] == ["SIMOPS-5A-01"] and "review required" in said(row)
    for text in ("Which activities need an approved permit?", "Which activities require issued permits?",
                 "Which activities need a permit that is approved?"):
        withheld(ask(site, text))
    for text in ("Which activities have an approved permit?", "How many permits are pending?"):
        row = ask(site, text)
        withheld(row)
        assert "draft" in said(row).lower() and "Operations" in said(row)
    assert "No matching" in said(ask(site, "How many shift reviews are approved?"))
    jobs = ask(site, "How many jobs have permits?")
    withheld(jobs)
    assert "work request" in said(jobs).lower() and "activit" in said(jobs).lower()


def test_incomplete_calendar_selector_cannot_fall_back_to_a_different_shift(site):
    for text in ("When does the night shift start?", "What time does the day 13 night shift start?",
                 "When does shift six start?", "Who works shift six?", "Who works shift twenty six?",
                 "What date does shift twenty-six end?", "Which activities are on shift eleven?",
                 "What time does night shift 25 start?", "When does day shift 26 end?",
                 "What time does shift 26 on day 11 start?"):
        withheld(ask(site, text, shift=25))
    assert "Shift 26 runs" in said(ask(site, "What time does night shift 26 start?", shift=25))
    assert "Shift 25 runs" in said(ask(site, "When does this shift end?", shift=25))


def test_the_repair_register_filters_jobs_by_request_id_and_state(site):
    register = ask(site, "List temporary repairs")
    active = {r[1] for r in register["tables"][0]["rows"] if r[3] == "no"}
    assert len(active) == 8
    for text in ("How many jobs have temporary repairs?", "Which jobs have unresolved temporary repairs?",
                 "How many jobs have temporary repairs that are open?", "Which requests have open repairs?"):
        result = ask(site, text)
        table, = result["tables"]
        assert set(table["records"]) == active and "Match =" not in said(result)
    for text in ("Which jobs have closed temporary repairs?", "How many temporary repairs are closed?"):
        result = ask(site, text)
        assert not result["tables"] and "No matching" in said(result)
    withheld(ask(site, "How many jobs have permits?"))
    withheld(ask(site, "How many jobs have late purchase orders?"))


def test_release_milestones_are_not_observation_dates(online):
    client, calls, _ = online
    for phrase in ("at freeze", "at the freeze", "a week before the outage", "two days before shutdown"):
        withheld(ask(client, f"How many jobs were mandatory {phrase}?", use_live_ai=True))
    assert not calls


def test_late_activity_filter_and_hour_threshold_are_not_delay_trials(site):
    assert ask(site, "Which activities finish late?")["tables"] == ask(site, "Which activities are late?")["tables"]
    filtered = ask(site, "How many jobs need more than 400 hours to complete?")
    assert len(filtered["tables"][0]["records"]) == 105


def test_replacing_repair_status_and_rejecting_other_job_statuses(site):
    for subject in ("jobs with open temporary repairs", "open temporary repairs"):
        start = ask(site, f"How many {subject} are there?")
        assert len(start["tables"][-1]["records"]) == 8
        answer = ask(site, "What about closed instead?", turn=start["turn"])
        assert "No matching" in said(answer)
        if subject.startswith("jobs"):
            assert "Open repair =" not in said(answer)
    for text in ("Which jobs need approval?", "How many jobs are open?", "Which jobs have expired repairs?",
                 "Which temporary repairs have expired?", "Which shifts have crews?"):
        withheld(ask(site, text))
    assert ask(site, "Which tasks need permits?")["tables"] == ask(site, "Which activities need permits?")["tables"]


@pytest.mark.parametrize("delay,crane,hot_work", [(2, "30", "30"), (5, "30, 32, 34", "30, 32"),
                                                (6, "30, 32, 34", "30, 32")])
def test_trial_compares_only_added_working_shifts_with_fixed_neighbors(site, delay, crane, hot_work):
    result = ask(site, f"What if ACT-5A-140 slips by {delay} shifts?")
    extra, = (t for t in result["tables"] if t["title"] == "New overlaps to review")
    assert "physical clash" in extra["basis"] and "assigned" in extra["basis"]
    sweep = {record: shifts for aid, record, area, shifts in extra["rows"]
             if aid == "ACT-5A-210" and area == "510-C"}
    assert sweep == {"CR-5A-01": crane, "PTW-5A-001": hot_work, "SCF-5A-01": crane, "LAY-5A-01": crane}
    assert all(record != "CR-5A-01" for aid, record, *_ in extra["rows"] if aid == "ACT-5A-160")
    assert all(record != "PTW-5A-001" for aid, record, *_ in extra["rows"] if aid == "ACT-5A-140")
    assert set(extra["records"]) == {key for row in extra["rows"] for key in row[:2]}


def test_draft_checks_are_not_field_requirements_or_authority(site):
    denied = ask(site, "Which activities need an approved permit?")
    withheld(denied)
    assert "Operations" in denied["limit"] and "draft" in denied["limit"].lower()
    links = ask(site, "Which activities have permit checks?")
    activities, permits = links["tables"]
    assert len(activities["records"]) == 16 and len(permits["records"]) == 7
    assert "in this answer" in permits["basis"]
    assert "missing link" in links["limit"].lower()


def test_event_anchor_is_distinct_from_another_observation_date(site):
    for anchor in ("after freeze", "after the scope freeze", "since the freeze"):
        assert "no baseline" in said(ask(site, f"What is the scope growth {anchor}?")).lower()
    for anchor in ("at the freeze", "two days after freeze", "before freeze", "on the freeze"):
        withheld(ask(site, f"What is the scope growth {anchor}?"))
    for anchor in ("after the promise", "after the promised date"):
        trial = ask(site, f"What if the spare bundle arrives 5 days {anchor}?", **PACK)
        assert all(t in said(trial) for t in ("78", "42", "May 17", "May 19", "PO-REF-A-2027-0104"))
    trial = ask(site, "What if the spare bundle arrives 5 days after the need date?", **PACK)
    assert all(t in said(trial) for t in ("120 h late", "May 22", "step need date"))
    for anchor in ("before the promise", "after the contract date", "after the promise as of February 3"):
        withheld(ask(site, f"What if the spare bundle arrives 5 days {anchor}?", **PACK))


def test_pending_work_uses_the_exact_displayed_predicate(site):
    for label, equivalent in (("have a pending proposal", "have a proposed match"),
                              ("are pending review", "need review"),
                              ("have no pending proposals", "have no proposals")):
        expected = ask(site, "Which work requests " + equivalent + "?")
        assert expected["tables"]
        assert ask(site, "Which jobs " + label + "?")["tables"] == expected["tables"]
    for phrase in ("Which jobs are pending?", "Which open jobs have pending proposals?",
                   "Which temporary repairs have expired?", "Which requests have pending approval?"):
        withheld(ask(site, phrase))


def test_group_dimension_is_not_a_predicate_or_an_implicit_total(site):
    first = ask(site, "How many jobs by area?")
    for dimension, example in (("risk", ["High", "103"]), ("downtime", ["yes", "196"])):
        direct = ask(site, f"Count jobs by {dimension}")
        table = direct["tables"][0]
        assert example in table["rows"] and len(table["records"]) == 200
        switched = ask(site, f"What about by {dimension}?", turn=first["turn"])
        assert switched["tables"] == direct["tables"]
    for dimension in ("contractor", "priority", "risk and area", "area by contractor", "risk owner",
                      "cost center", "hours", "score", "area code"):
        withheld(ask(site, f"Count jobs by {dimension}"))
        withheld(ask(site, f"What about by {dimension}?", turn=first["turn"]))


def test_group_replacement_preserves_the_existing_metric_and_population(site):
    for phrase in ("Total direct hours for mandatory jobs", "Average cost of mandatory jobs"):
        by_area = ask(site, phrase + " by area")
        expected = ask(site, phrase + " by risk")
        assert by_area["tables"] and "by risk" in expected["tables"][0]["basis"].lower()
        assert len(expected["tables"][0]["records"]) == 87
        assert ask(site, "What about by risk?", turn=by_area["turn"])["tables"] == expected["tables"]


@pytest.mark.parametrize("text,reference", [
    ("How many jobs by area need downtime?", "Count jobs that need downtime by area"),
    ("How many work requests by area are mandatory?", "Count mandatory jobs by area"),
    ("How many mandatory jobs does each area have?", "Count mandatory jobs by area"),
    ("How many jobs by area that are mandatory?", "Count mandatory jobs by area"),
    ("What is the average cost per job?", "What is the average cost of all jobs?"),
    ("What is the headcount per shift?", "Show headcount"),
    ("What is the total direct cost across areas?", "What is the total direct cost by area?"),
    ("How many jobs across risk tiers?", "Count jobs by risk"),
])
def test_read_the_entire_grouping_clause(site, text, reference):
    expected = ask(site, reference)["tables"]
    assert expected and ask(site, text)["tables"] == expected


def test_across_does_not_turn_a_missing_field_into_the_event_total(site):
    withheld(ask(site, "How many requests across contractors?"))
    by_area = ask(site, "Count mandatory jobs by area")
    withheld(ask(site, "What about across contractors?", turn=by_area["turn"]))
    by_risk = ask(site, "What about across risk tiers?", turn=by_area["turn"])
    assert by_risk["tables"] == ask(site, "Count mandatory jobs by risk")["tables"]


def test_event_interval_keeps_its_qualifiers_and_rejects_other_dates(site, monkeypatch):
    for phrase in ("How much scope growth was approved after freeze?", "What is the scope growth in 510-C after freeze?"):
        assert "no baseline" in said(ask(site, phrase)).lower()
    reference = ask(site, "What if the spare bundle arrives 5 days late?", **PACK)
    assert reference["tables"] and ask(site, "What if the spare bundle arrives five days after the promise?",
                                        **PACK)["tables"] == reference["tables"]
    for phrase in ("What is the scope growth in 510-C two days after freeze?",
                   "What if the spare bundle arrives five days before the promise?",
                   "What was the scope growth one week after freeze?"):
        withheld(ask(site, phrase, **PACK))
    monkeypatch.setattr(site.app.state.sync_engine, "baseline_summary", lambda key: {
        "frozen": True, "items": [], "baseline_item_count": 0, "baseline_hours": 0, "freeze_id": "EX-DEMO"})
    assert "200 new IDs" in said(ask(site, "What is the scope growth after freeze?"))
    for phrase in ("How much scope growth was approved after freeze?", "What is the scope growth in 510-C after freeze?"):
        withheld(ask(site, phrase))


def test_map_capacity_question_names_trades_and_never_counts_individual_crews(site):
    for scenario in ("hold", "refill"):
        trades = ask(site, "Which trades are over capacity?", scenario=scenario)
        assert "scaffolder" in said(trades)
        for label in ("Which crews are over capacity?", "What teams exceed capacity?"):
            answer = ask(site, label, scenario=scenario)
            assert answer["tables"] == trades["tables"]
            assert "trade" in answer["limit"].lower() and "crew" in answer["limit"].lower()
    for text in ("Which crews are over capacity in 510-C?", "Which crews are over capacity on shift 26?",
                 "Which scaffolding crews are over capacity?", "How many crews are over capacity?",
                 "Which crews are over capacity by 500 hours?", "Which shifts are over capacity?"):
        withheld(ask(site, text))
