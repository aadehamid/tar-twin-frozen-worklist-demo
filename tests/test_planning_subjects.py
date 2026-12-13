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


@pytest.mark.parametrize("question", [
    "What is stopping this work pack at the end of the shift?",
    "What is the status of the pack at the start of shift 25?",
    "What could prevent work on this package halfway through the shift?",
])
def test_a_shift_boundary_cannot_select_the_pack_brief(site, question):
    for turn in (None, ""):
        withheld(ask(site, question, **PACK, turn=turn, shift=25))


@pytest.mark.parametrize("phrase", ["Please group them by equipment", "Please split these by equipment.",
                                    "Can you group them by equipment?"])
def test_regrouping_a_ranked_variance_never_switches_to_spend(site, phrase):
    first = ask(site, "Show the top 3 2025 overruns by cost")
    ref = ask(site, "By equipment", turn=first["turn"])
    assert "$293,000" in said(ref)
    assert evidence(ask(site, phrase, turn=first["turn"])) == evidence(ref)


@pytest.mark.parametrize("question", ["Which temporary repairs could we miss?", "Did we miss any repairs?",
                                      "Which repairs will be outside the scope?"])
def test_an_omission_question_never_returns_the_register(site, question):
    prior = ask(site, "How much does Keep review items cost?")
    answer = ask(site, question, turn=prior["turn"])
    if answer["facts"]:
        assert "Keep review items" in said(answer) and "0 open temporary repairs" in said(answer)
    else:
        withheld(answer)


def test_unanswered_budget_cannot_reuse_page_value(site):
    first = ask(site, "What changes if our budget goes down to $19 million?")
    withheld(first)
    withheld(ask(site, "Is this below the planned budget?", turn=first["turn"]))


def test_correction_after_inspection_still_changes_only_the_offset(site):
    trial = ask(site, "What if ACT-5A-140 slips by two shifts?")
    view = ask(site, "What is the new finish for ACT-5A-210?", turn=trial["turn"])
    reference = ask(site, "What if ACT-5A-140 slips by three shifts?")
    follow = ask(site, "Make that three shifts instead", turn=view["turn"])
    assert reference["facts"] and evidence(follow) == evidence(reference)


@pytest.mark.parametrize("question", ["Which activity has the most shifts?", "Which activity has the fewest working shifts?"])
def test_shift_ranking_cannot_show_unranked_activity_rows(site, question):
    withheld(ask(site, question))


@pytest.mark.parametrize("question", [
    "Is this work pack ready, and if not, what is blocking it?",
    "What could block this work pack this shift?",
    "What has to happen before this pack is ready?",
    "What could block this work pack for the current shift?",
    "What could block this work pack during the selected shift?",
])
def test_current_readiness_uses_the_work_pack_on_both_routes(site, question):
    for turn in ("", None):
        ref = ask(site, "What could block this work pack?", **PACK, turn=turn, shift=25)
        actual = ask(site, question, **PACK, turn=turn, shift=25)
        assert ref["facts"] and actual["facts"] == ref["facts"]


def test_board_question_does_not_ask_for_a_price(site):
    for turn in ("", None):
        reference = ask(site, "What should the board review?", turn=turn)
        actual = ask(site, "Which option should the board pick?", turn=turn)
        assert reference["facts"] and actual["facts"] == reference["facts"]


@pytest.mark.parametrize("query,explicit", [
    ("Which crews does the task have on shift 26?", "Which crews are on ACT-5A-210 on shift 26?"),
    ("What permits does the task need on shift 26?", "What permits does ACT-5A-210 need on shift 26?"),
])
def test_finite_verb_keeps_the_named_task_inside_a_shift(online, query, explicit):
    client, _, _ = online
    prior = ask(client, "When does ACT-5A-210 start?")
    named = ask(client, explicit)
    assert named["tables"] and "ACT-5A-210" in str(named["tables"])
    for use in (False, True):
        check = ask(client, query, turn=prior["turn"], use_live_ai=use)
        assert evidence(check) == evidence(named)
    withheld(ask(client, query))


@pytest.mark.parametrize("question,label,count", [
    ("Which mandatory jobs does the Original option remove?", "Original", 0),
    ("Which repairs does the Original option cut?", "Original", 0),
    ("Which mandatory jobs did Leave space open remove?", "Leave space open", 5),
    ("Which mandatory jobs did the selected option remove?", "Leave space open", 5),
    ("How many temporary repair jobs did the Keep review items option cut?", "Keep review items", 4),
])
def test_explicit_alternative_wins_in_cut_questions(site, question, label, count):
    prior = ask(site, "How much does the Keep review items option cost?")
    for turn in ("", prior["turn"]):
        actual = ask(site, question, turn=turn)
        assert f"{label} removes {count} requests" in said(actual)
        assert "0 are mandatory" in said(actual)


@pytest.mark.parametrize("question", [
    "Which mandatory jobs did the winter option remove?",
    "Which repairs did the winter option cut?",
    "Which mandatory jobs did Original and Keep review items remove?",
    "Which mandatory jobs were cut in 510-C?",
])
def test_unknown_or_qualified_cut_never_uses_another_case(site, question):
    prior = ask(site, "How much does the Keep review items option cost?")
    withheld(ask(site, question, turn=prior["turn"]))


@pytest.mark.parametrize("prompt", ["Shift 26 crews?", "For shift 26 which crews are on?", "Shift #26 crew assignments?"])
def test_shift_identifier_is_not_a_crew_count_after_a_rejected_change(site, prompt):
    previous = ask(site, "What if we lose a crew tonight?")
    reference = ask(site, "Which crews are on shift 26?")
    assert len(reference["tables"][0]["records"]) == 8
    assert evidence(ask(site, prompt, turn=previous["turn"])) == evidence(reference)


@pytest.mark.parametrize("subject", ["the winter project", "the cooling tower", "the missing job"])
def test_unknown_crew_owner_cannot_return_a_whole_shift(site, subject):
    prior = ask(site, "When does ACT-5A-210 start?")
    for turn in ("", prior["turn"]):
        withheld(ask(site, f"Which crews does {subject} have on shift 26?", turn=turn))


def test_possession_uses_the_activity_even_with_a_pronoun(site):
    prior = ask(site, "When does ACT-5A-210 start?")
    answer = ask(site, "Which crews does it have on shift 26?", turn=prior["turn"])
    assert answer["tables"][0]["records"] == ["U5A-210-N1"]
    withheld(ask(site, "Which crews does it have on shift 26?"))


@pytest.mark.parametrize("qualifier", ["for shift 25", "on shift 25", "at shift #25"])
def test_displayed_number_does_not_replace_a_pack_with_the_shift_brief(site, qualifier):
    for turn in ("", None):
        ref = ask(site, "What could block this pack?", **PACK, turn=turn, shift=25)
        answer = ask(site, f"What could block this pack {qualifier}?", **PACK, turn=turn, shift=25)
        assert ref["facts"] and answer["facts"] == ref["facts"]
        withheld(ask(site, f"What could block this pack {qualifier}?", **PACK, turn=turn, shift=24))


@pytest.mark.parametrize("form", [
    "Is the work pack for shift 25 ready?", "Is this pack during shift #25 ready?",
    "For the current shift, is this work pack blocked?", "On shift 25, what could block this pack?",
    "Is the work package on the selected shift ready?",
])
def test_the_selected_shift_is_a_qualifier_wherever_it_occurs(site, form):
    for turn in ("", None):
        ref = ask(site, "What could block this work pack?", **PACK, turn=turn, shift=25)
        actual = ask(site, form, **PACK, turn=turn, shift=25)
        assert ref["facts"] and actual["facts"] == ref["facts"]
        if "25" in form:
            withheld(ask(site, form, **PACK, turn=turn, shift=24))


@pytest.mark.parametrize("form", [
    "Which packs are blocked on shift 25?", "Which work packs are blocked?",
    "List the blocked job packages for the selected shift",
])
def test_a_single_pack_cannot_establish_a_roster_of_blocked_packs(online, form):
    client, calls, _ = online
    for turn in ("", None):
        answer = ask(client, form, **PACK, turn=turn, shift=25, use_live_ai=True)
        withheld(answer)
        assert "one" in answer["limit"].lower() and "pack" in answer["limit"].lower()
    assert not calls


@pytest.mark.parametrize("form", [
    "Will this pack be ready after the spare arrives?", "Is this pack ready before startup?",
    "What could block this pack after isolation?", "What will block this pack once the crane arrives?",
    "Is this pack ready when the inspection ends?", "Is this work pack ready by shift 25?",
])
def test_a_different_observation_cannot_use_the_present_pack_or_another_brief(online, form):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, form, **PACK, turn=turn, shift=25, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("prompt", [
    "What is the budget for this turnaround?", "Is this turnaround over budget?",
    "How much under budget is the current outage?", "What is this turnaround's budget?",
])
def test_an_explicit_turnaround_budget_means_the_issued_event(site, prompt):
    trial = ask(site, "What changes if the budget drops to $19 million?", **PACK)
    for turn in (None, "", trial["turn"]):
        answer = ask(site, prompt, **PACK, turn=turn)
        assert answer["facts"] and "$22,000,000" in said(answer)
        assert "$20,777,520" in said(answer) and "$19,640" not in said(answer)


@pytest.mark.parametrize("prompt", [
    "I mean the crew on shift 26", "Make it shift 26", "Actually, I meant shift 26",
    "Change that to shift 26", "I mean the scaffold crews on shift 26, who are they?",
])
def test_a_correction_needs_a_complete_premise_even_with_a_shift(online, prompt):
    client, calls, _ = online
    first = ask(client, "What if we lose a crew tonight?")
    next_answer = ask(client, prompt, turn=first["turn"], use_live_ai=True)
    withheld(next_answer)
    assert "trial" in next_answer["limit"] and not calls
    ref = ask(client, "Which crews are on shift 26?")
    resumed = ask(client, "Shift 26 crews?", turn=next_answer["turn"])
    assert ref["tables"] and evidence(resumed) == evidence(ref)


@pytest.mark.parametrize("question", [
    "What did this turnaround cost?", "How much did the turnaround cost?",
    "What was the cost of this turnaround?", "Was this turnaround over budget?",
    "What was the budget for this turnaround?", "How much did the current outage cost?",
])
def test_past_event_money_never_uses_the_current_estimate(site, question):
    prior = ask(site, "What was the actual cost in 2025?")
    for turn in (None, "", prior["turn"]):
        answer = ask(site, question, turn=turn)
        if turn == prior["turn"] and question == "How much did the turnaround cost?":
            assert "$2,346,700" in said(answer) and "$20,777,520" not in said(answer)
        else:
            withheld(answer)


@pytest.mark.parametrize("question", ["Will the pack be ready at startup?", "Will this pack be ready for startup?",
                                     "Will this pack be ready in time for the next test?"])
def test_forecast_of_pack_readiness_has_no_issued_observation(site, question):
    for turn in (None, ""):
        withheld(ask(site, question, turn=turn, **PACK))


@pytest.mark.parametrize("topic", ["analysis", "shift", "value"])
def test_a_model_cannot_turn_the_selected_pack_into_another_summary(online, topic):
    client, calls, provider = online
    provider["topic"] = topic
    for turn in ("", None):
        for text in ("For the current shift, is this work pack blocked?", "Is the work pack for shift 25 ready?"):
            ref = ask(client, text, **PACK, turn=turn, shift=25)
            actual = ask(client, text, **PACK, turn=turn, shift=25, use_live_ai=True)
            assert ref["facts"] and actual["facts"] == ref["facts"]
            assert actual["topic"] == "pack"
    assert not any(kind == "plan" for kind, _ in calls)


@pytest.mark.parametrize("text,kind", [
    ("Crews on shift 26?", "crews"), ("Shift 26 crew roster", "crews"),
    ("Crew for shift 26?", "crews"), ("Roster on shift 26", "crews"),
    ("Tasks on shift 26?", "tasks"), ("Shift 26 activities", "tasks"),
    ("Activities for shift 26", "tasks"), ("Shift 26 tasks?", "tasks"),
])
def test_shift_lookup_after_decline_is_not_a_correction(site, text, kind):
    trial = ask(site, "What if we lose a crew tonight?")
    withheld(trial)
    reference = ask(site, f"Which {kind} are on shift 26?")
    assert len(reference["tables"][0]["records"]) == 8
    for turn in ("", trial["turn"]):
        assert evidence(ask(site, text, turn=turn)) == evidence(reference)


@pytest.mark.parametrize("question", [
    "Is this pack ready at startup?", "Is this pack going to be ready?",
    "Is this pack still blocked at handback?", "Is the package ready for restart?",
    "Is this pack ready by the test?", "Is this pack going to be blocked?",
])
def test_pack_milestone_is_not_an_issued_observation(online, question):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, question, **PACK, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("noun", ["turnaround", "outage", "event"])
def test_event_estimate_and_actual_are_different_reads(site, noun):
    prior = ask(site, "What was the actual cost in 2025?")
    for turn in ("", None):
        for adjective in ("estimated", "planned"):
            price = ask(site, f"What was the {adjective} cost of this {noun}?", turn=turn)
            assert "$20,777,520" in said(price) and "$2,346,700" not in said(price)
    for query in ("What did this {} cost?", "What was the estimated cost of this {}?",
                  "What was the actual cost of this {}?"):
        answer = ask(site, query.format(noun), turn=prior["turn"])
        withheld(answer)
        assert "Which event" in answer["limit"]
    assert "$2,346,700" in said(ask(site, f"What did that {noun} cost?", turn=prior["turn"]))


def test_work_added_needs_a_frozen_list_instead_of_a_price(site):
    answer = ask(site, "How much work was added for this turnaround?")
    withheld(answer)
    assert "no baseline" in answer["limit"].lower()



@pytest.mark.parametrize("question", [
    "How much more than planned did this turnaround cost?",
    "Did this turnaround cost more than planned?",
    "What did this turnaround cost compared to the estimated cost?",
])
def test_past_variance_cannot_use_an_estimate_alone(site, question):
    for turn in (None, ""):
        withheld(ask(site, question, turn=turn))
