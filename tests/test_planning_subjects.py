"""A follow-up can change one part of a question without changing its other inputs."""
import pytest

from test_planning_meaning import withheld
from test_turnaround_questions import PACK, ask, online, online_app, said, site


def evidence(answer):
    return answer["facts"], answer["tables"]


@pytest.mark.parametrize("when", [
    "at the end of the shift", "at shift start", "by the start of the night shift",
    "if the tube bundle starts two shifts after the cutoff",
    "if the inspection starts a shift before the cutoff",
])
def test_brief_cannot_substitute_for_another_observation_or_an_unpriced_change(online, when):
    client, calls, _ = online
    for turn in (None, ""):
        withheld(ask(client, f"What could block this work pack {when}?", turn=turn, **PACK, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("question", [
    "What was the cash outlay for the Original option?",
    "What was the final bill for the Original option in dollars?",
    "What was the actual outlay for Keep review items?",
    "What did we disburse for the original scope?",
    "What are the invoiced costs of the selected option?",
])
def test_scope_estimate_does_not_establish_payments(online, question):
    client, calls, _ = online
    for turn in (None, ""):
        withheld(ask(client, question, turn=turn, **PACK, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("question", [
    "Does it exceed the budget and if so by how much?", "How much of its budget is left?",
    "Does it exceed its budget, and if so, by how much?", "How much budget does it have left?",
    "Is it over budget, and by how much?", "How much of the budget is left?",
])
def test_scope_amounts_always_replay_the_last_trial(online, question):
    client, _, _ = online
    trial = ask(client, "What changes if the budget drops to $19 million?")
    for use in (False, True):
        answer = ask(client, question, turn=trial["turn"], use_live_ai=use)
        assert "$19,640 under" in said(answer) and answer["tables"] == trial["tables"]
        assert "$20,777,520" not in answer["facts"][0]["text"]


def test_scope_and_plan_need_an_event_after_history(site):
    earlier = ask(site, "What was the actual cost in 2025?")
    for subject in ("original scope", "original plan", "original"):
        answer = ask(site, f"How much does the {subject} cost?", turn=earlier["turn"])
        withheld(answer)
        assert "Which event" in answer["limit"]
    named = ask(site, "How much does the Original option cost?", turn=earlier["turn"])
    assert "$21,965,120" in named["facts"][0]["text"]


@pytest.mark.parametrize("first, change, dimension, amount", [
    ("Show the top 3 2025 overruns by cost", "Group them by equipment", "equipment", "$293,000"),
    ("Show the top 3 2025 overruns by cost", "Group those jobs by tag", "tag", "$293,000"),
    ("What was the difference between planned and actual cost in 2025?", "Group it by cause", "cause", "$524,200"),
    ("What was the difference between planned and actual cost in 2025?", "Break it down by class", "class", "$524,200"),
    ("Show the top 3 2025 overruns by cost", "Split these by cause", "cause", "$293,000"),
])
def test_changing_groups_changes_only_the_dimension(online, first, change, dimension, amount):
    client, _, _ = online
    prior = ask(client, first)
    reference = ask(client, f"What about by {dimension}?", turn=prior["turn"])
    assert amount in said(reference)
    if "top 3" in first:
        assert len(reference["tables"]) == 1 and len(reference["tables"][0]["rows"]) == 3
        assert "$876,000" in said(reference) and "$583,000" in said(reference)
    else:
        assert len(reference["tables"]) == 3
    for use in (False, True):
        answer = ask(client, change, turn=prior["turn"], use_live_ai=use)
        assert evidence(answer) == evidence(reference)


@pytest.mark.parametrize("subject", ["turnaround jobs", "outage activities", "previous turnaround jobs", "2025 work items"])
def test_count_is_an_operation_even_with_a_qualified_noun(site, subject):
    suffix = "" if "2025" in subject else " in 2025"
    result = ask(site, f"How many {subject} had the highest actual cost{suffix}?")
    assert result["tables"][-1]["records"] == ["ACT-2025-02"]
    assert result["tables"][-1]["rows"][0][-1] == "1"


def test_work_date_belongs_to_the_activity_despite_intervening_qualifiers(site):
    ref = ask(site, "Which critical path activities with late finishes are on shift 26?")
    assert ref["tables"][-1]["records"] == ["ACT-5A-110"]
    for path in ("the critical path", "the issued critical path", "the current critical path"):
        work = ask(site, f"Which activities with late finishes on {path} are on shift 26?")
        assert work["tables"] == ref["tables"]
    finish = ask(site, "Which critical path activities have late finishes that are on shift 26?")
    assert "No matching" in said(finish) and not finish["tables"]


@pytest.mark.parametrize("command", [
    "Delay the catalyst dump by 2 shifts and check if it changes handback?",
    "Please postpone the catalyst dump by 2 shifts and see whether it delays handback.",
    "Delay ACT-5A-100 by 2 shifts, then tell me if handback changes.",
])
def test_consequence_cannot_replace_a_complete_command(site, command):
    earlier = ask(site, "What was the actual cost in 2025?")
    ref = ask(site, "What if ACT-5A-100 starts two shifts late?")
    assert "from shift 56 to 58" in said(ref)
    for turn in ("", earlier["turn"]):
        assert evidence(ask(site, command, turn=turn)) == evidence(ref)


@pytest.mark.parametrize("question", [
    "Which permits cover that activity?", "Which crews are assigned to that activity?",
    "What are the predecessors of that activity?", "What if that activity starts two shifts late?",
])
def test_visible_trial_target_and_the_delay_assumption_have_separate_ids(online, question):
    client, calls, _ = online
    trial = ask(client, "What if ACT-5A-140 slips by two shifts?")
    finish = ask(client, "What is the new finish for ACT-5A-210?", turn=trial["turn"])
    assert "ACT-5A-210" in said(finish) and "shift 30" in said(finish)
    recheck = ask(client, "What is the new finish for handback?", turn=finish["turn"])
    assert "shift 56" in said(recheck)
    named = ask(client, question.replace("that activity", "ACT-5A-210"))
    assert named["facts"]
    for use in (False, True):
        before = len(calls)
        follow = ask(client, question, turn=finish["turn"], use_live_ai=use)
        assert evidence(follow) == evidence(named)
        assert "ACT-5A-" not in str(calls[before:]).upper()
    if "permits" in question:
        assert "PTW-5A-002" in said(named) and "PTW-5A-001" not in said(named)


@pytest.mark.parametrize("noun", ["the task working", "the activity scheduled", "the task that is"])
def test_shift_description_supplies_the_population(site, noun):
    old = ask(site, "When does ACT-5A-100 start?")
    for text, reference in (
        ("Which crews are on", "Which crews are on shift 26?"),
        ("Which permits cover", "Which permits cover activities on shift 26?"),
    ):
        ref = ask(site, reference)
        assert ref["tables"] and len(ref["tables"][-1]["records"]) > 1
        for turn in ("", old["turn"]):
            actual = ask(site, f"{text} {noun} on shift 26?", turn=turn)
            assert actual["tables"] == ref["tables"]


def test_working_shift_count_uses_the_activity_calendar(site):
    named = ask(site, "When does ACT-5A-210 start?")
    for text in ("How many shifts does ACT-5A-210 work on?", "How many shifts does it work?",
                 "How many working shifts does that activity have?"):
        answer = ask(site, text, turn=named["turn"])
        assert "3 working shifts" in answer["facts"][0]["text"]
        assert answer["tables"][0]["rows"][0][-1] == "24, 26, 28"


def test_dependent_question_does_not_turn_an_incomplete_trial_into_a_roster(online):
    client, calls, _ = online
    prior = ask(client, "What if we lose a crew tonight?")
    for fragment in ("Two crews on the scaffold setups, which shifts do they work?",
                     "Two scaffold crews, who covers for them?", "Two crews, which jobs move?"):
        withheld(ask(client, fragment, turn=prior["turn"], use_live_ai=True))
    assert not calls
    assert ask(client, "Which crews are on shift 26?", turn=prior["turn"])["tables"]


@pytest.mark.parametrize("question", [
    "Which temporary repairs are outside the scope?", "Which repairs are outside this scope?",
    "Which repairs are left out of the plan?", "Which repairs are excluded from that scope?",
])
def test_omissions_use_the_same_priced_population_as_the_last_question(site, question):
    for case in ("Keep review items", "Original option"):
        prior = ask(site, f"What does the {case} cost?")
        assert prior["facts"]
        ref = ask(site, "Which repairs does that option omit?", turn=prior["turn"])
        actual = ask(site, question, turn=prior["turn"])
        assert ref["facts"] and evidence(actual) == evidence(ref)
        assert ("TR-510-03" in said(actual)) == (case == "Original option")


def test_unspecified_margin_cannot_switch_a_budget_to_trade_hours(site):
    first = ask(site, "What changes if the budget drops to $19 million?")
    for follow in ("How much headroom is left?", "How far under budget is this trial?",
                   "How much of the budget remains?", "What is our budget headroom?"):
        answer = ask(site, follow, turn=first["turn"])
        assert "$19,640 under" in said(answer), follow
    trades = ask(site, "How many trade hours do we have left?", turn=first["turn"])
    assert "4,804" in said(trades)


def test_cut_and_omission_follow_the_same_option_but_measure_different_things(site):
    first = ask(site, "How much does the Keep review items option cost?")
    cuts = ask(site, "Which repairs were cut?", turn=first["turn"])
    assert "Keep review items" in said(cuts) and "TR-510-03" not in said(cuts)
    for text in ("Which repairs are out of scope?", "Which repairs are outside the plan?",
                 "What temporary repairs are missing from this list?"):
        follow = ask(site, text, turn=cuts["turn"])
        assert "Keep review items" in said(follow) and "0 open temporary repairs" in said(follow), text
    trial = ask(site, "What changes if the budget drops to $19 million?")
    cuts = ask(site, "Which repairs were cut?", turn=trial["turn"])
    assert "$19,000,000 trial" in said(cuts) and "already omitted" in said(cuts)
    assert "$19,640 under" in said(ask(site, "How much does it cost?", turn=cuts["turn"]))


def test_crew_quantity_needs_a_subject_and_cannot_use_the_displayed_shift(site):
    previous = ask(site, "What if we lose a crew tonight?")
    for fragment in ("The two crews on the scaffold setups, which shifts do they work?",
                     "Which shifts would two scaffold crews work?", "Two crews for setup, when are they available?"):
        withheld(ask(site, fragment, turn=previous["turn"]))


@pytest.mark.parametrize("question", [
    "Count the working shifts for ACT-5A-210", "How many shifts are scheduled for ACT-5A-210?",
    "How many shifts are on ACT-5A-210?", "What is the number of shifts worked by ACT-5A-210?",
])
def test_a_count_of_shifts_cannot_be_a_count_of_activity_records(site, question):
    answer = ask(site, question)
    assert "3 working shifts" in said(answer) and "24, 26, 28" in said(answer)


def test_a_trial_correction_changes_the_intervention_and_keeps_the_inspected_job_separate(site):
    base = ask(site, "What if ACT-5A-140 starts two shifts late?")
    target = ask(site, "What is the new finish for ACT-5A-210?", turn=base["turn"])
    again = ask(site, "Make it 3 shifts instead", turn=target["turn"])
    named = ask(site, "What if ACT-5A-140 starts three shifts late?")
    assert named["facts"] and evidence(again) == evidence(named)
    separate = ask(site, "Delay that activity by 3 shifts", turn=target["turn"])
    assert "ACT-5A-210" in separate["facts"][0]["text"]
    assert "36 h" in separate["facts"][0]["text"]


def test_named_budget_uses_the_only_event_with_scope_options(site):
    history = ask(site, "What did we actually spend in 2025?")
    for question in ("Is Original over the budget?", "How much under budget is Original?"):
        answer = ask(site, question, turn=history["turn"])
        assert "$21,965,120" in said(answer) and "$34,880 under" in said(answer)
    withheld(ask(site, "Is the original plan over budget?", turn=history["turn"]))
