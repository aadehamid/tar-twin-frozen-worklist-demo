"""Check that the evidence answers the request, even when the panel suggests another subject."""
import pytest

from test_planning_meaning import withheld
from test_planning_subjects import evidence
from test_turnaround_questions import PACK, ask, online, online_app, said, site


@pytest.mark.parametrize("text", [
    "Is this pack ready by mechanical completion?",
    "Is this pack ready if not all the prerequisites are met?",
    "What if not all the materials are ready for this work pack?",
    "Is this pack ready at the first hold point?",
    "Will the work package be ready come Monday?",
    "Would this pack be ready assuming a late shipment?",
    "How soon will this pack be ready?",
    "Can I count on this work pack being ready in time for commissioning?",
    "Is the pack ready through the turnaround?",
    "Is the pack ready with only some of the spares?",
    "What is the status of all work packs?",
    "Which packs are ready for the outage?",
    "Show readiness for our work packages",
    "What is the status of each work pack?",
    "Is every work package ready?",
    "Which pack is ready?",
    "Are any work packs missing materials?",
    "What is the status of both job packs?",
    "How many work packs remain on hold?",
    "What is the status of the pack for H-5101?",
])
def test_require_one_pack_and_a_current_observation(online, text):
    client, calls, _ = online
    for turn in ("", None):
        for use in (False, True):
            withheld(ask(client, text, **PACK, turn=turn, use_live_ai=use))
    assert not calls


@pytest.mark.parametrize("text", [
    "Is this pack ready, or are materials holding it up?",
    "Are materials blocking this work pack?",
    "Is this work package blocked by the spare?",
    "Is the work pack for E-5101B ready?",
    "What is the status of this package?",
    "What is the readiness of the work package?",
    "Can you check whether this pack is ready?",
    "What is the current status of this work pack?",
    "What could prevent work on this package?",
    "Is this pack blocked? If so, what is blocking it?",
    "Is this pack ready? If not, why not?",
    "What do we need before this pack is ready?",
    "Is this shift's pack ready?",
])
def test_bound_pack_does_not_change_with_secondary_terms_or_a_model(online, text):
    client, calls, provider = online
    for turn in ("", None):
        ref = ask(client, "What could block this work pack?", **PACK, turn=turn)
        assert ref["facts"] and "IRIS" in said(ref)
        for live in (False, True):
            provider["topic"] = "shift"
            result = ask(client, text, **PACK, turn=turn, use_live_ai=live)
            assert result["topic"] == "pack"
            assert result["facts"] == ref["facts"], said(result)[:190]
            assert result.get("tables", []) == ref.get("tables", [])
    assert not any(kind == "plan" for kind, _ in calls)


@pytest.mark.parametrize("prompt", [
    "What has the current turnaround cost?", "What has this outage cost us so far?",
    "How much has our outage cost to date?", "How much has this turnaround cost?",
    "What has this event cost so far?", "What have we spent on the current turnaround?",
    "What did this outage cost us?", "How much has the 2028 turnaround cost the business?",
    "What has the selected event cost?", "What has the current turnaround actually cost?",
])
def test_current_event_has_no_spending_record(online, prompt):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, prompt, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("question", [
    "What has this turnaround cost?", "How much has this outage cost?",
    "What has this event cost us so far?", "What has this turnaround cost to date?",
])
def test_perfect_tense_needs_the_event_after_history(online, question):
    client, calls, _ = online
    past = ask(client, "What was the actual cost in 2025?")
    for use in (False, True):
        answer = ask(client, question, turn=past["turn"], use_live_ai=use)
        withheld(answer)
        assert "Which event" in answer["limit"]
    assert not calls


@pytest.mark.parametrize("question", [
    "What is the remaining budget?", "What is the gap to budget?",
    "What is our budget gap?", "What is the gap to the budget?", "What is left in the budget?",
    "How much is left in the budget?", "How much budget is remaining?",
    "What’s the remaining budget?", "How much is left of the budget?",
    "What is the balance of the budget?", "What is its remaining budget?",
    "How much headroom do we have?", "What is the budget?", "Show the remaining budget",
])
def test_budget_question_carries_the_trial_without_requiring_an_exact_syntax(online, question):
    client, _, _ = online
    first = ask(client, "What changes if the budget drops to $19 million?")
    for live in (False, True):
        after = ask(client, question, turn=first["turn"], use_live_ai=live)
        assert "$19,640 under" in said(after) and "$19,000,000" in said(after)
        assert after["tables"] == first["tables"]
        assert "$20,777,520" not in str(after["facts"])


@pytest.mark.parametrize("prompt", [
    "What is the remaining budget after overtime?", "What is the remaining budget for 510-A?",
    "What is the gap to budget for the midnight option?", "How much is left in the labor budget?",
    "How much of the money remains for permits?",
])
def test_trial_cannot_substitute_a_general_estimate_for_an_unpriced_part(site, prompt):
    prior = ask(site, "What if our budget is $19 million?")
    withheld(ask(site, prompt, turn=prior["turn"]))



RANKED = "Show the top 3 2025 overruns by cost"
COMPARED = "What was the difference between planned and actual cost in 2025?"


@pytest.mark.parametrize("start", [RANKED, COMPARED])
@pytest.mark.parametrize("prompt", [
    "Show it grouped by equipment", "Show them grouped by equipment",
    "Can you please show that broken down by equipment?",
    "Break those results out by equipment", "Show that split by equipment",
    "Give me the same breakdown by equipment", "Now group it by equipment",
    "How about breaking that down by equipment?", "Please group that by equipment instead",
    "Could you show the results by equipment?", "Group those same jobs by equipment",
    "Show me a breakdown by equipment", "By equipment please",
])
def test_regroup_replays_measures_as_well_as_ranked_rows(online, prompt, start):
    client, _, _ = online
    prior = ask(client, start)
    reference = ask(client, "What about by equipment?", turn=prior["turn"])
    assert ("$293,000" if start == RANKED else "$524,200") in said(reference)
    assert len(reference["tables"]) == (1 if start == RANKED else 3)
    for live in (False, True):
        actual = ask(client, prompt, turn=prior["turn"], use_live_ai=live)
        assert evidence(actual) == evidence(reference), said(actual)[:220]


@pytest.mark.parametrize("prompt", [
    "How many of those hours were spent?", "How many of these hours were used?",
    "How many of the actual hours?", "How many of their hours did they use?",
    "How many of those labor hours did we spend?", "How many of those hrs were used?",
    "How many actual labor hours did those jobs take?",
    "How many hours did they actually use?", "How many of those dollars did we spend?",
])
def test_a_quantity_of_hours_or_dollars_is_not_a_quantity_of_jobs(online, prompt):
    client, _, _ = online
    before = ask(client, RANKED)
    ref = ask(client, "What was their actual " + ("cost?" if "dollars" in prompt else "labor effort?"),
              turn=before["turn"])
    assert ("$876,000" if "dollars" in prompt else "2,875") in said(ref)
    for use in (False, True):
        current = ask(client, prompt, turn=before["turn"], use_live_ai=use)
        assert evidence(current) == evidence(ref), said(current)[:200]


@pytest.mark.parametrize("prompt", [
    "How many of those jobs?", "How many of them?", "How many of those records?",
])
def test_the_unit_can_still_be_a_record(site, prompt):
    prior = ask(site, RANKED)
    assert "count 3" in said(ask(site, prompt, turn=prior["turn"]))


def test_duration_is_distinct_from_reported_labor_hours(site):
    prior = ask(site, RANKED)
    withheld(ask(site, "How many hours did those jobs take?", turn=prior["turn"]))


@pytest.mark.parametrize("action,noun,shift", [
    ("finish on", "finish", 28), ("start on", "start", 24),
    ("begin in", "start", 24), ("end on", "finish", 28),
    ("finish", "finish", 28),
])
def test_one_start_and_finish_for_a_task_that_works_three_shifts(online, action, noun, shift):
    client, _, _ = online
    prior = ask(client, "When does ACT-5A-210 start?")
    for subject, turn in (("ACT-5A-210", ""), ("the task", prior["turn"])):
        query = f"How many shifts does {subject} {action}?"
        for live in (False, True):
            answer = ask(client, query, turn=turn, use_live_ai=live)
            assert f"1 {noun} shift" in said(answer) and f"shift {shift}" in said(answer)
            assert "3 working shifts" not in said(answer)
            assert "24, 26, 28" in str(answer["tables"])
    assert "3 working shifts" in said(ask(client, "How many shifts does ACT-5A-210 work?"))


@pytest.mark.parametrize("prompt", [
    "A crew on the scaffold setups, which shifts does it work?",
    "A team on the scaffold setup, which shifts does it cover?",
    "One crew on the scaffold setups, which shifts does it work?",
    "A scaffold crew, what shifts will it work?", "A crew on setup, who are they?",
    "An inspection crew, which shift does it work?",
    "The scaffold crew, which shifts do they work?",
])
def test_indefinite_crew_plus_consequence_is_not_the_displayed_roster(online, prompt):
    client, calls, _ = online
    before = ask(client, "What if we lose a crew tonight?")
    result = ask(client, prompt, turn=before["turn"], use_live_ai=True)
    withheld(result)
    assert "trial" in result["limit"] and not calls


@pytest.mark.parametrize("question", [
    "Which shifts do scaffold crews work?", "What shifts is the inspection crew assigned to?",
    "Which shifts is a crew on?", "A crew on the scaffold setups, which shifts does it work?",
])
def test_crew_to_shifts_question_does_not_default_to_the_displayed_shift(site, question):
    withheld(ask(site, question))


@pytest.mark.parametrize("form", [
    "What is the breakdown by equipment?", "What's that by equipment?",
    "What do those results look like by equipment?", "What are the totals by equipment?",
])
def test_a_breakdown_is_still_the_same_comparison(site, form):
    before = ask(site, COMPARED)
    ref = ask(site, "Group them by equipment", turn=before["turn"])
    assert len(ref["tables"]) == 3
    assert evidence(ask(site, form, turn=before["turn"])) == evidence(ref)


@pytest.mark.parametrize("prompt", [
    "Can the pack be released when the inspection is complete?", "Is this pack clear to go?",
    "Is this pack good to go after operations signs off?", "Can we issue this pack if a hold is open?",
    "What happens to the pack if the spare is late?", "Will this work package be available at start-up?",
])
def test_pack_without_status_keyword_still_cannot_answer_a_forecast_or_release(online, prompt):
    client, calls, _ = online
    for turn in ("", None):
        for use in (True, False):
            withheld(ask(client, prompt, turn=turn, use_live_ai=use, **PACK))
    assert calls == []


@pytest.mark.parametrize("text", [
    "What would block this pack?", "What are the main blockers to the work pack?",
    "What is blocking this pack at the moment?", "What is holding up this pack right now?",
    "Is this work package missing materials?", "Is the spare holding up this pack?",
])
def test_an_ordinary_pack_check_survives_context_or_secondary_terms(site, text):
    for turn in ("", None):
        answer = ask(site, text, turn=turn, **PACK)
        assert answer["topic"] == "pack" and "IRIS" in said(answer)


@pytest.mark.parametrize("prompt", [
    "How far off budget are we?", "How much remains in the budget?", "Are we within the new budget?",
    "What is the cost?", "What is the new cost estimate?", "What is our current estimate?",
    "What is the cost now?", "What does that leave in the budget?",
])
def test_a_bare_price_or_balance_means_the_last_priced_case(site, prompt):
    trial = ask(site, "What if our budget is $19 million?")
    assert "$19,640 under" in said(trial)
    after = ask(site, prompt, turn=trial["turn"])
    assert evidence(after) == evidence(trial)
    issued = ask(site, "What is the price of the mandatory-only option?")
    assert "$15,932,660" in said(issued)
    assert evidence(ask(site, prompt, turn=issued["turn"])) == evidence(issued)


@pytest.mark.parametrize("price", [
    "Are we still under the old budget?", "What is the new budget for trades?",
    "How does this affect the forecast cost?", "What is the cost for cranes?",
])
def test_unknown_price_cannot_leak_the_panel_price_after_a_trial(site, price):
    prior = ask(site, "What if our budget is $19 million?")
    withheld(ask(site, price, turn=prior["turn"]))


@pytest.mark.parametrize("event", ["shutdown", "TAR"])
def test_an_actual_for_the_current_event_is_never_an_estimate(site, event):
    earlier = ask(site, "What was the actual cost in 2025?")
    for turn in (None, "", earlier["turn"]):
        withheld(ask(site, f"What did this {event} cost?", turn=turn))


@pytest.mark.parametrize("prompt,number", [
    ("Show the shift 26 crew roster", 26), ("List the shift 24 crew assignments", 24),
    ("Show shift #24 crews", 24), ("Show me the shift 26 roster", 26),
    ("Which shift 24 crews are assigned?", 24),
])
def test_numbered_roster_is_not_a_reverse_shift_lookup(online, prompt, number):
    client, _, _ = online
    expected = ask(client, f"Crews on shift {number}?", shift=23)
    assert expected["tables"] and f"shift {number}" in said(expected).lower()
    for live in (False, True):
        result = ask(client, prompt, shift=23, use_live_ai=live)
        assert evidence(result) == evidence(expected), said(result)[:175]


@pytest.mark.parametrize("prompt", [
    "Will this pack be complete by mechanical completion?",
    "Is this pack on track for start-up?",
    "Does this pack have everything it needs for handback?",
    "Can this work package meet the deadline?",
    "How much does this pack cost?", "What is the cost of this pack?",
    "What will this pack's revision be at handback?",
    "Which standards will apply to this work pack next year?",
    "Will this work pack be signed by lunch?",
])
def test_an_unknown_pack_request_does_not_get_a_topic_summary(online, prompt):
    client, calls, _ = online
    for turn in (None, ""):
        withheld(ask(client, prompt, **PACK, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("question,key", [
    ("What is the revision of this pack?", "revision"),
    ("What is this work pack's drawing number?", "drawing"),
    ("Which procedure applies to this work package?", "procedure"),
    ("Which standards apply to this work pack?", "standards"),
    ("Show me the drawing for the selected pack", "drawing"),
    ("What revision is this pack on?", "revision"),
    ("What is the inspection method for this package?", "method"),
    ("May I see this pack?", "method"),
])
def test_the_issued_pack_documents_remain_available(online, question, key):
    client, _, proposal = online
    proposal["topic"] = "shift"
    for turn in (None, ""):
        for live in (False, True):
            response = ask(client, question, **PACK, turn=turn, use_live_ai=live)
            assert response["topic"] == "pack"
            assert response["facts"][0]["key"].startswith(key)


@pytest.mark.parametrize("question", [
    "What is the current cost estimate?", "What's the estimated cost?",
    "What is the cost estimate?", "What is our cost?", "What is the total estimated cost?",
])
def test_an_unqualified_estimate_needs_the_event_only_after_a_lookback(online, question):
    client, _, proposal = online
    proposal["topic"] = "shift"
    history = ask(client, "What was the actual cost in 2025?")
    trial = ask(client, "What changes if the budget drops to $19 million?")
    for live in (False, True):
        for turn in (None, ""):
            answer = ask(client, question, turn=turn, use_live_ai=live)
            assert "$20,777,520" in said(answer), said(answer)[:175]
        ambiguous = ask(client, question, turn=history["turn"], use_live_ai=live)
        if "current" in question:
            assert "$20,777,520" in said(ambiguous)
        else:
            withheld(ambiguous)
            assert "Which event" in ambiguous["limit"]
        priced = ask(client, question, turn=trial["turn"], use_live_ai=live)
        assert evidence(priced) == evidence(trial)


@pytest.mark.parametrize("question", [
    "What has the biggest cost?", "What has changed in the cost estimate?",
    "What is the largest cost?", "What has the lowest cost?", "What changed in the budget?",
])
def test_a_cost_comparison_without_a_subject_is_not_a_bill_or_a_whole_panel_price(site, question):
    from twin.planning_subject import actual_spend
    assert not actual_spend(question)
    for turn in (None, ""):
        answer = ask(site, question, turn=turn)
        withheld(answer)
        assert "actual spending" not in answer["limit"]


def test_a_dated_maximum_is_still_available_and_to_date_is_not_an_estimate(site):
    assert "$412,000" in said(ask(site, "What has the biggest cost in 2025?"))
    for turn in (None, ""):
        for text in ("What is the cost to date?", "What has it cost us so far?",
                     "What has our shutdown cost?", "What is the cost so far?"):
            withheld(ask(site, text, turn=turn))


@pytest.mark.parametrize("prompt", [
    "Will it be ready by mechanical completion?", "Will it be complete by handback?",
    "Is it on track for start-up?", "Is it ready if not all prerequisites are met?",
    "Will this be ready tomorrow?", "What would block it at shift end?",
    "When will it be ready?", "What will its status be at handback?",
])
def test_pack_boundary_holds_if_a_follow_up_leaves_the_noun_out(online, prompt):
    client, calls, _ = online
    prior = ask(client, "What is the status of this pack?", **PACK)
    for turn in (None, "", prior["turn"]):
        withheld(ask(client, prompt, **PACK, turn=turn, use_live_ai=True))
    assert not calls


def test_pack_reference_carries_the_evidence_but_not_an_unrelated_activity(site):
    answer = ask(site, "Is this pack ready?", **PACK)
    for follow in ("Is it ready?", "What is blocking it?", "What is its status?"):
        current = ask(site, follow, **PACK, turn=answer["turn"])
        assert current["facts"] == answer["facts"] and "IRIS" in said(current)
    task = ask(site, "When does ACT-5A-210 start?", **PACK)
    assert "shift 28" in said(ask(site, "When does it finish?", **PACK, turn=task["turn"])).lower()


@pytest.mark.parametrize("prompt", [
    "Will we be ready for handback?", "Will everything be ready by start-up?",
    "Will the job be ready by handback?", "When will we be ready?",
    "Will the inspection be ready by Monday?", "When was the last inspection?",
    "Will the inspection method be agreed by handback?",
    "When will the drawing be approved?", "Will the order be complete for startup?",
])
def test_implicit_readiness_cannot_take_the_panel_brief(online, prompt):
    client, calls, provider = online
    provider["topic"] = "pack"
    for turn in (None, ""):
        for live in (False, True):
            withheld(ask(client, prompt, **PACK, turn=turn, use_live_ai=live))
    assert not calls


def test_implicit_readiness_after_a_refusal_cannot_bypass_it(online):
    client, calls, provider = online
    provider["topic"] = "pack"
    prior = ask(client, "Will this pack be ready by handback?", **PACK)
    withheld(prior)
    for text in ("Will it be ready by handback?", "Will it be ready by mechanical completion?",
                 "When will it be ready?", "Will everything be ready for handback?"):
        reply = ask(client, text, **PACK, turn=prior["turn"], use_live_ai=True)
        withheld(reply)
        prior = reply
    assert not calls


@pytest.mark.parametrize("text,topic,expected", [
    ("Is this spare ready?", "materials", "PO-REF-A-2027-0104"),
    ("Is that spare ready?", "materials", "PO-REF-A-2027-0104"),
    ("What is the status of this PO?", "materials", "PO-REF-A-2027-0104"),
    ("What is blocking this shift?", "shift", "510-C"),
    ("Is the spare on hand?", "materials", "Alloy 825"),
])
@pytest.mark.parametrize("suggestion", ["pack", "analysis", "scope", "value", "handover"])
def test_a_named_subject_keeps_its_issued_record(online, text, topic, expected, suggestion):
    client, calls, model = online
    model["topic"] = suggestion
    prior = ask(client, "Is this pack ready, or are materials holding it up?", **PACK, shift=25)
    for turn in (None, "", prior["turn"]):
        for live in (False, True):
            reply = ask(client, text, shift=25, **PACK, turn=turn, use_live_ai=live)
            assert reply["topic"] == topic, said(reply)[:170]
            assert expected in str(reply["facts"][0]), said(reply)[:180]
    assert not any(kind == "plan" for kind, _ in calls)


@pytest.mark.parametrize("text,key", [
    ("Which procedure is on the order?", "procedure"),
    ("Which drawing does the order reference?", "drawing"),
    ("What is the inspection method?", "method"),
    ("Is the inspection method agreed?", "method"),
    ("What is the current revision?", "revision"),
    ("What is the drawing number?", "drawing"),
    ("Does API-510 apply?", "standards"),
    ("Which standards apply?", "standards"),
    ("What could block release?", "method"),
    ("What is blocking us?", "method"),
])
def test_reviewed_document_lookups_without_a_pack_noun(site, text, key):
    for turn in (None, ""):
        reply = ask(site, text, turn=turn, **PACK)
        assert reply["topic"] == "pack" and reply["facts"][0]["key"].startswith(key)


@pytest.mark.parametrize("question,topic,record", [
    ("What is the status of the spare at the moment?", "materials", "PO-REF-A-2027-0104"),
    ("Is the spare blocked by the supplier?", "materials", "PO-REF-A-2027-0104"),
    ("Is the spare ready, and if not, why?", "materials", "PO-REF-A-2027-0104"),
    ("What is blocking the bay at shift 25?", "shift", "SIMOPS-5A-01"),
    ("What is blocking the bay at the moment?", "shift", "SIMOPS-5A-01"),
])
def test_a_current_lookup_has_no_new_readiness_condition(online, question, topic, record):
    client, _, provider = online
    provider["topic"] = "pack"
    for turn in ("", None):
        for live in (False, True):
            out = ask(client, question, **PACK, turn=turn, shift=25, use_live_ai=live)
            assert out["topic"] == topic, said(out)[:160]
            assert record in str(out["facts"][0])


@pytest.mark.parametrize("question", [
    "Is the spare ready if not all the prerequisites are met?",
    "Will the spare be ready by startup?", "What is the status of the spare at handback?",
    "Is the spare ready by mechanical completion?", "What is blocking the bay at the end of shift 25?",
    "Will the spare be staged by handback?", "What is blocking the bay at shift 26?",
])
def test_readiness_still_needs_the_right_observation(site, question):
    for turn in ("", None):
        withheld(ask(site, question, **PACK, turn=turn, shift=25))


@pytest.mark.parametrize("question", ["What does 510-PID-002 show?", "Show me sheet 510-PID-002"])
@pytest.mark.parametrize("panel", ["scope", "pack", "shift"])
def test_an_explicit_sheet_must_match_the_selected_order(site, panel, question):
    for turn in (None, ""):
        args = {**PACK, "turn": turn, "panel": panel}
        out = ask(site, question, **args)
        assert out["topic"] == "pack"
        assert out["facts"][0]["sheet"] == "510-PID-002"
        withheld(ask(site, question.replace("002", "004"), **args))
