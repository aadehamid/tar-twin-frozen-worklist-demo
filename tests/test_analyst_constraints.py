"""A question must mean the same thing on each route, including after a follow-up."""
import json

import pytest

from test_planning_meaning import withheld
from test_turnaround_questions import PACK, ROOT, ask, online, online_app, said, site


def records(answer):
    return set(answer["tables"][-1]["records"])


def test_join_after_ranking_is_an_intersection(site):
    first = ask(site, "Show the top 3 jobs by hours in 510-C")
    ranked = {r[0] for r in first["tables"][-1]["rows"]}
    eligible = records(ask(site, "How many jobs use shared scaffolding?"))
    assert len(eligible) == 74 and len(ranked & eligible) == 2
    for text in ("How many of those jobs use shared scaffolding?", "How many of those use shared scaffolding?"):
        users = ask(site, text, turn=first["turn"])
        assert records(users) == ranked & eligible
        hours = ask(site, "What are their direct hours?", turn=users["turn"])
        assert records(hours) == ranked & eligible


def test_join_before_ranking_preserves_the_rank_for_followups(site):
    first = ask(site, "Show the top 3 jobs by direct hours that use shared scaffolding")
    ranked = {r[0] for r in first["tables"][-1]["rows"]}
    assert len(ranked) == 3
    mandatory = records(ask(site, "Count mandatory jobs"))
    answer = ask(site, "How many of those are mandatory?", turn=first["turn"])
    assert len(ranked & mandatory) == 2 and records(answer) == ranked & mandatory
    again = ask(site, "How many of these use shared scaffolding?", turn=answer["turn"])
    assert records(again) == ranked & mandatory


def test_originator_is_a_filter_regardless_of_the_intake_noun(site):
    requests = ask(site, "How many high-risk inspection requests are there?")
    assert len(records(requests)) == 33
    for noun in ("jobs", "tickets", "notifications", "work requests"):
        assert records(ask(site, f"How many high-risk inspection {noun} are there?")) == records(requests)
    for phrase in ("safety incident jobs", "jobs from contractors", "safety incident tickets"):
        withheld(ask(site, f"How many {phrase} are high risk?"))


def test_unfamiliar_intake_subject_still_needs_the_originator_and_type(online):
    client, _, cfg = online
    where = [{"field": "risk", "op": "=", "value": "High"}]
    cfg["proposal"] = {
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "count", "where": where}]},
    }
    for subject in ("inspection", "safety incident", "expense", "field safety"):
        withheld(ask(client, f"How many {subject} submissions are high risk?", use_live_ai=True))
    where.append({"field": "group", "op": "=", "value": "inspection"})
    verified = ask(client, "How many inspection submissions are high risk?", use_live_ai=True)
    assert verified["explanation"] == "live" and len(records(verified)) == 33


def test_individual_measures_and_compound_groups_cannot_return_a_total(site):
    answer = ask(site, "How much does each job cost?")
    assert answer["tables"][0]["columns"][:2] == ["Record", "Cost (USD)"]
    assert len(answer["tables"][0]["rows"]) == 8
    for question in ("Which area and risk have the most mandatory jobs?",
                     "Which area manager has the most mandatory work requests?",
                     "How much does each job and contractor cost?"):
        withheld(ask(site, question))


def test_group_change_keeps_order_count_and_measure(site):
    for phrase, n in (("Which area has the least direct hours for mandatory jobs?", 3),
                      ("Show the bottom 2 areas by direct hours for mandatory jobs", 2)):
        first = ask(site, phrase)
        answer = ask(site, "What about by risk instead?", turn=first["turn"])
        rows = answer["tables"][0]["rows"]
        assert len(rows) == n and rows[0] == ["Medium", "624"]
        assert len(records(answer)) == 87


def test_trade_measure_and_comparison_are_both_binding(site):
    for phrase in ("shortfall", "gap", "shortage"):
        result = ask(site, f"What are the total {phrase} hours for trades over capacity?")
        assert result["tables"][0]["rows"] == [["Trade hours", "43,156"]]
        assert result["tables"][0]["columns"][1] == "Total gap (h)"
    hours = ask(site, "What are the total required hours for trades over capacity?")
    assert hours["tables"][0]["rows"] == [["Trade hours", "84,656"]]


def test_event_capacity_has_a_craft_and_direction(site):
    over = ask(site, "Which trades are over capacity?")
    under = ask(site, "Which trades are under capacity?")
    assert len(records(over)) == 6 and len(records(under)) == 2
    assert not records(under) & records(over)
    assert records(ask(site, "Which scaffolding trades are over capacity?")) == {"scaffolder"}
    for query in ("Which welding trades are over capacity?", "Which trades are under capacity in 510-C?"):
        withheld(ask(site, query))
    withheld(ask(site, "Which trades are under capacity?", turn=None))


@pytest.mark.parametrize("request_date", ["at T minus three", "by the end of February", "at the start of March",
                                          "during late January", "as of T minus zero"])
def test_other_cutoffs_block_either_route_before_a_provider_call(online, request_date):
    client, calls, _ = online
    for turn in ("", None):
        for query in ("What changes next shift", "How many activities were visible"):
            withheld(ask(client, f"{query} {request_date}?", shift=25, turn=turn, use_live_ai=True))
    assert not calls


def test_shift_selection_cannot_revert_to_the_displayed_shift(site):
    q = "Who works on the upcoming shift?"
    answer = ask(site, q, shift=25)
    assert answer["tables"] == ask(site, "Who works on shift 26?", shift=25)["tables"]
    withheld(ask(site, q, shift=25, turn=None))
    for other in ("Which activities are planned for the first working shift?",
                  "What changes in the next shift on day 20?", "Who is working the following available shift?",
                  "What changes next shift on day twenty?", "Who works the coming shift on day 20?"):
        for turn in ("", None):
            withheld(ask(site, other, shift=25, turn=turn))


def test_originating_area_and_task_area_do_not_move_between_tables(site):
    schedule = json.loads((ROOT / "data/upstream/unit5a-v2/schedule/unit5a-p6-baseline.json").read_text())
    ids = {p["permit_id"] for p in schedule["permits"] if p["area"] == "510-C"}
    permits = ask(site, "Which permits in 510-C cover tasks?")
    assert ids and records(permits) == ids
    assert "LOTO-5A-ENV02" not in records(permits)
    linked = ask(site, "Which activities in 510-C need permits?")
    assert "LOTO-5A-ENV02" in records(linked)
    for phrase in ("ACT-5A-210", "activity ACT-5A-210", "task ACT-5A-210"):
        answer = ask(site, f"List permits for {phrase} on shift 25")
        assert not answer["tables"] and "No matching" in said(answer)
        match = ask(site, f"List permits for {phrase} on shift 26")
        assert records(match) and "PTW-5A-002" in records(match)


def test_directed_path_filter_applies_to_the_returned_endpoint(site):
    schedule = json.loads((ROOT / "data/upstream/unit5a-v2/schedule/unit5a-p6-baseline.json").read_text())
    critical = {a["activity_id"] for a in schedule["activities"] if a["is_critical"]}
    for key, direction, column in (("010", "successors", 1), ("260", "predecessors", 0)):
        all_links = ask(site, f"Show {direction} of ACT-5A-{key}")["tables"][0]["rows"]
        for adjective, keep in (("critical", True), ("non-critical", False)):
            selected = ask(site, f"Show the {adjective} {direction} of ACT-5A-{key}")
            expected = [row for row in all_links if (row[column] in critical) == keep]
            assert [row for t in selected["tables"] for row in t["rows"]] == expected


@pytest.mark.parametrize("question", [
    "What if the tube bundle arrives 5 days earlier than promised?",
    "What if the outage is 2 shifts shorter?",
    "What if we keep two scaffolding crews of six people for four shifts instead of losing them?",
    "What if we do not defer WR-5A-0171?",
    "What if we retain WR-5A-0171 rather than drop it?",
    "What if we lose and replace two scaffolding crews of six for four shifts?",
    "What if the turnaround recovers 24 hours?",
    "What if ACT-5A-140 starts two shifts sooner?",
])
def test_one_value_alone_does_not_establish_the_direction(site, question):
    withheld(ask(site, question, **PACK))


def test_named_finish_keeps_the_subject_separate_from_the_delayed_task(site):
    trial = ask(site, "What if ACT-5A-140 slips by 2 shifts?")
    sweep = ask(site, "What is the new finish for the radiography sweep?", turn=trial["turn"])
    follow = ask(site, "When will it finish now?", turn=sweep["turn"])
    assert "ACT-5A-210" in said(follow) and "shift 30" in said(follow)
    handback = ask(site, "What is the new finish for handback?", turn=follow["turn"])
    assert "shift 56" in said(handback)
    original = ask(site, "What is the new finish for ACT-5A-140?", turn=handback["turn"])
    assert "shift 34" in said(original)
    assert "shift 34" in said(ask(site, "When will it finish now?", turn=trial["turn"]))


def test_whole_list_growth_cannot_stand_in_for_a_filtered_change(site, monkeypatch):
    items = site.app.state.sync_engine.list_scope_items("EX-DEMO")
    before = [r for r in items if r["request_id"] != "WR-5A-0171"]
    monkeypatch.setattr(site.app.state.sync_engine, "baseline_summary", lambda key: {
        "frozen": True, "items": before, "baseline_item_count": len(before), "freeze_id": "EX-DEMO",
        "baseline_hours": sum(r["estimate_hours"] for r in before)})
    assert "1 new IDs" in said(ask(site, "How many requests were added since freeze?"))
    for subject in ("mandatory requests", "jobs on E-5101B", "high risk jobs", "inspection submissions"):
        withheld(ask(site, f"How many {subject} were added since freeze?"))


@pytest.mark.parametrize("wording", [
    "How many activities are complete?", "Which activities are pending review?",
    "Which activities are in progress?", "Show cancelled tasks in the schedule",
    "List activities waiting for approval", "Show the actual start of ACT-5A-140",
])
def test_planned_activity_does_not_prove_a_field_status(site, wording):
    withheld(ask(site, wording))


def test_unsupported_reference_cannot_restart_at_the_full_worklist(site):
    for text in ("How many of those jobs use shared scaffolding?", "What is their total direct cost?",
                 "What's the total cost of those jobs?", "How many of these tasks are critical?"):
        withheld(ask(site, text))


def test_spare_trade_hours_need_positive_headroom_but_within_allows_equality(site):
    from twin.analyst_plan import Context, propose_local
    from twin.analyst_query import Dataset, Result, query
    from twin.planning_evidence import PlanningQuestion

    rows = [dict(id=str(n), trade=str(n), hours=n, capacity=10,
                 gap=max(0, n - 10), headroom=max(0, 10 - n)) for n in (9, 10, 11)]
    data = Dataset("Trade hours", "boundary", rows, ("trade", "hours", "capacity", "gap"), "",
                   ("hours", "capacity", "gap", "headroom"))
    for question, expected in (("Which trades have spare capacity?", {"9"}),
                               ("Which trades have capacity to spare?", {"9"}),
                               ("Which trades are within capacity?", {"9", "10"}),
                               ("Which trades are at capacity?", {"10"}),
                               ("Which trades are above capacity?", {"11"})):
        q = PlanningQuestion(question=question, tag="E-5101B", panel="scope")
        plan = propose_local(q, Context(), None)
        assert plan and len(plan.reads) == 1 and plan.reads[0].source == "trades", question
        assert {r["id"] for r in query(Result(), plan.reads[0], data)} == expected
    for text in ("Which trades have spare capacity?", "Which trades are within capacity?"):
        assert records(ask(site, text)) == {"millwright", "instrument_tech"}
        withheld(ask(site, text, turn=None))


def test_draft_permit_and_scheduled_task_can_have_different_shift_sets(site):
    windows = ask(site, "List permits on shift 25 for ACT-5A-210")
    assert records(windows) == {"LOTO-5A-ENV02", "PTW-5A-002"}
    assert "gaps between working shifts" in windows["limit"]
    planned = ask(site, "Which permits cover activity ACT-5A-210 on shift 25?")
    assert "No matching" in said(planned) and not planned["tables"]
    assert "scheduled work" in planned["limit"]


def test_qualifier_after_link_can_still_describe_the_neighbor(site):
    rows = ask(site, "Show the critical successors of ACT-5A-010")["tables"][0]["rows"]
    for wording in ("Which successors of ACT-5A-010 are critical?",
                    "Show successors of ACT-5A-010 that are critical"):
        assert ask(site, wording)["tables"][0]["rows"] == rows
    withheld(ask(site, "Show the successors of non-critical ACT-5A-010"))


def test_permit_checks_follow_criticality_and_link_direction(site):
    schedule = json.loads((ROOT / "data/upstream/unit5a-v2/schedule/unit5a-p6-baseline.json").read_text())
    network = json.loads((ROOT / "data/upstream/unit5a-network.json").read_text())
    critical = {a["activity_id"] for a in schedule["activities"] if a["is_critical"]}
    for word, included in (("critical", True), ("non-critical", False)):
        answer = ask(site, f"Which permits cover {word} activities?")
        assert records(answer) == {p for p, ids in network["permit_checks"].items()
                                   if any((i in critical) == included for i in ids)}
    for query, column in (("Which tasks depend on ACT-5A-140?", "predecessor"),
                          ("Which tasks does ACT-5A-140 depend on?", "successor")):
        rows = ask(site, query)["tables"][0]["rows"]
        assert {tuple(row[:2]) for row in rows} == {
            (r["predecessor"], r["successor"]) for r in network["links"] if r[column] == "ACT-5A-140"}


@pytest.mark.parametrize("noun,other,qualifier", [
    ("permits", "tasks", "510-C"), ("tasks", "permits", "510-C"),
    ("permits", "tasks", "E-5101B"), ("tasks", "permits", "E-5101B"),
])
def test_preceding_modifier_belongs_to_the_next_record(site, noun, other, qualifier):
    verb = "cover" if noun == "permits" else "need"
    link = "in" if qualifier.startswith("510-") else "for"
    reference = ask(site, f"Which {noun} {verb} {other} {link} {qualifier}?")
    assert reference["tables"]
    prefixed = ask(site, f"Which {noun} {verb} {qualifier} {other}?")
    if noun == "permits" and qualifier == "510-C":
        assert "LOTO-5A-ENV02" in records(prefixed)
    assert [set(t["records"]) for t in prefixed["tables"]] == [set(t["records"]) for t in reference["tables"]]


@pytest.mark.parametrize("wording", [
    "How many trade hours are over capacity?",
    "How many hours are the trades over capacity?",
    "What are the total hours for trades above capacity?",
])
def test_bare_hours_do_not_resolve_capacity_basis(site, wording):
    answer = ask(site, wording)
    withheld(answer)
    assert "required" in answer["limit"].lower() and "shortfall" in answer["limit"].lower()
    withheld(ask(site, wording, turn=None))


def test_available_capacity_means_unused_hours(site):
    for text in ("Which trades have available capacity?", "Which trades have capacity available?",
                 "Which trades have capacity left?", "Which trades have unused capacity?"):
        assert records(ask(site, text)) == {"instrument_tech", "millwright"}


def test_only_supported_link_filters_can_select_neighbors(site):
    for text in ("Which successors of ACT-5A-010 need permits?", "Which successors of ACT-5A-010 have permits?",
                 "Show the delayed successors of ACT-5A-010", "List predecessors of ACT-5A-260 with permits"):
        withheld(ask(site, text))


def test_record_lists_and_implicit_group_names_do_not_become_filters(site):
    assert len(records(ask(site, "Show every job in 510-C"))) == 46
    for name, expected in (("originator group", "100"), ("discipline", "100"), ("risk tier", "103")):
        answer = ask(site, f"Which {name} has the most requests?")
        assert len(records(answer)) == 200
        assert answer["tables"][0]["rows"][0][1] == expected


def test_activity_reference_can_identify_a_review_or_prior_actuals(site):
    pending = ask(site, "Which shift reviews for ACT-5A-210 are pending?")
    assert records(pending) == {"SIMOPS-5A-01"}
    other = ask(site, "Which shift reviews for ACT-5A-140 are pending?")
    assert "No matching" in said(other)
    actual = ask(site, "What were the total actual hours for tasks in 2025?")
    assert len(records(actual)) == 20 and "2025" in said(actual)
    for text in ("How many activities are pending?", "How many tasks are complete in 2025?",
                 "Which activities in the schedule are complete?", "List actual hours for ACT-5A-140"):
        withheld(ask(site, text))


def test_growth_phrasing_does_not_add_a_filter(site, monkeypatch):
    items = site.app.state.sync_engine.list_scope_items("EX-DEMO")
    monkeypatch.setattr(site.app.state.sync_engine, "baseline_summary", lambda key: {
        "frozen": True, "items": items, "baseline_item_count": len(items), "freeze_id": "EX-DEMO",
        "baseline_hours": sum(r["estimate_hours"] for r in items)})
    for query in ("Show scope growth since freeze", "What's the scope growth since the freeze?"):
        assert "0 new IDs" in said(ask(site, query))
    withheld(ask(site, "What's the mandatory scope growth since freeze?"))


def test_destination_needs_a_choice_of_documented_groups(site):
    prompt = ask(site, "Which ticket destination has the most incoming work by zone?")
    withheld(prompt)
    assert "no receiving team" in prompt["limit"]
    area, source = [ask(site, q, turn=prompt["turn"]) for q in prompt["follow_ups"]]
    assert area["tables"][0]["rows"][0] == ["510-C", "46"]
    assert source["tables"][0]["rows"][0] == ["fixed equipment", "100"]


def test_capacity_order_cannot_fall_back_to_a_brief(site):
    spare = ask(site, "Which trades have available capacity?")
    total = sum(int(row[-1].replace(",", "")) for row in spare["tables"][0]["rows"])
    assert total > 0
    for phrase in ("How much capacity is left by trade?", "How much spare capacity by trade?"):
        reply = ask(site, phrase)
        assert f"{total:,}" in said(reply) and "headroom" in said(reply).lower()
        withheld(ask(site, phrase, turn=None))


def test_missing_anchor_or_unknown_qualifier_cannot_show_unfiltered_path(site):
    for question in ("Show critical path tasks with permits", "Which tasks depend on it?",
                     "Show dependencies of ACT-5A-140 that need permits", "What about by risk tier?"):
        withheld(ask(site, question))
    answered = ask(site, "Show the predecessors of ACT-5A-140")
    query = ask(site, "Which tasks depend on it?", turn=answered["turn"])
    assert query["tables"][0]["rows"] == ask(site, "Show successors of ACT-5A-140")["tables"][0]["rows"]


def test_request_match_question_uses_match_status(site):
    waiting = ask(site, "Which jobs still need an equipment match?")
    assert len(records(waiting)) == 54
    assert records(waiting) == records(ask(site, "List unmatched work requests"))


@pytest.mark.parametrize("query", [
    "Which successors of ACT-5A-010 are scheduled after shift 30?",
    "Which predecessors of ACT-5A-260 work before shift 20?",
    "Which successors of ACT-5A-010 are scheduled from shift 30?",
    "Which predecessors of ACT-5A-260 are scheduled by shift #20?",
    "Which successors of ACT-5A-010 work > shift 30?",
    "Who works before shift 30?",
    "Who works from this shift?",
    "Who works on shift 30 or later?",
    "Who is working past shift 30?",
    "How many people work up to shift 30?",
    "Who works beyond shift 30?",
    "Who works till shift 30?",
    "Who works until the end of shift 30?",
    "Who works on shift 30 and above?",
    "How many people work past shift 30?",
    "How many people work beyond shift 30?",
    "How many people work until the end of shift 30?",
    "How many people work on shift 30 and above?",
])
def test_shift_range_is_not_one_shift(site, query):
    withheld(ask(site, query))


@pytest.mark.parametrize("query,column", [
    ("For ACT-5A-140, which tasks depend on it?", "predecessor"),
    ("ACT-5A-140: what depends on it?", "predecessor"),
    ("For ACT-5A-140, what depends on this activity?", "predecessor"),
    ("For ACT-5A-140, which tasks does it depend on?", "successor"),
    ("What does ACT-5A-140 depend on?", "successor"),
])
def test_anchor_position_does_not_reverse_a_dependency(site, query, column):
    network = json.loads((ROOT / "data/upstream/unit5a-network.json").read_text())
    expected = {(r["predecessor"], r["successor"]) for r in network["links"] if r[column] == "ACT-5A-140"}
    assert expected and {tuple(row[:2]) for row in ask(site, query)["tables"][0]["rows"]} == expected


@pytest.mark.parametrize("query", [
    "Can we defer 3 jobs to free capacity?",
    "Which activities have the most spare capacity?",
    "What is the destination of the orders?",
    "What is the delivery destination?",
])
def test_cannot_offer_an_unrelated_breakdown(site, query):
    answer = ask(site, query)
    withheld(answer)
    assert not answer["follow_ups"]
    assert "originat" not in answer["limit"] and "shortfall" not in answer["limit"]


@pytest.mark.parametrize("query", [
    "What does ACT-5A-140 depend on, and who works on it?",
    "What does ACT-5A-140 depend on in the area where it works?",
    "What does ACT-5A-140 depend on and what depends on it?",
])
def test_another_clause_cannot_reverse_the_dependency(site, query):
    withheld(ask(site, query))


def test_shift_boundary_and_area_can_use_the_same_preposition(site):
    for wording in ("Which successors of ACT-5A-010 are from 510-A?",
                    "Which successors of ACT-5A-010 are from 510-A on shift 6?"):
        rows = ask(site, wording)["tables"][0]["rows"]
        assert [r[:2] for r in rows] == [["ACT-5A-010", "ACT-5A-020"]]
    withheld(ask(site, "Which successors of ACT-5A-010 are scheduled from shift 6?"))


@pytest.mark.parametrize("when", ["throughout May", "on the 20th day", "on the twentieth day", "in mid May"])
def test_handover_cannot_ignore_a_second_date(online, when):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, f"What changes next shift {when}?", shift=25, turn=turn, use_live_ai=True))
    assert not calls


def test_upcoming_comparison_targets_the_next_team_on_both_routes(site):
    for turn in ("", None):
        for word in ("upcoming", "coming", "following", "next"):
            result = ask(site, f"What changes on the {word} shift?", shift=25, turn=turn)
            assert result["topic"] == "handover" and "on shift 26" in said(result)
        withheld(ask(site, "What changes on the previous shift?", shift=25, turn=turn))


def test_day_and_night_mean_the_same_rotation_for_each_reader(site):
    linked = ask(site, "Which successors of ACT-5A-140 work days?")
    assert [r[1] for r in linked["tables"][0]["rows"]] == ["ACT-5A-160"]
    for phrase in ("work days", "are working days", "work the day shift"):
        result = ask(site, f"Which activities {phrase}?")
        assert records(result) == records(ask(site, "Which activities work on day shifts?"))
        assert "ACT-5A-210" not in records(result)
    for phrase in ("working nights", "on nights", "working night shifts"):
        withheld(ask(site, f"Show crew roster for crews {phrase}", shift=25))
        withheld(ask(site, f"How many people are {phrase} on shift 25?", shift=25))
        night = ask(site, f"How many people are {phrase} on shift 26?", shift=25)
        assert records(night) == records(ask(site, "How many people are on shift 26?"))


def test_start_and_finish_are_not_working_shift_membership(site):
    assert "No matching" in said(ask(site, "Which tasks are planned to start on shift 25?"))
    for word in ("finish", "end", "are scheduled to finish"):
        result = ask(site, f"Which tasks {word} on shift 26?")
        assert records(result) == {"ACT-5A-220"}
    assert len(records(ask(site, "Which tasks work on shift 26?"))) == 8
    for query in ("Which activities start and end on shift 25?", "Which crews finish on shift 26?",
                  "Which activities finish on night shifts?"):
        withheld(ask(site, query))


@pytest.mark.parametrize("pattern", ["Which permits cover tasks on {}?", "Which activities need permits for {}?",
                                    "Which permits on {} cover tasks?", "Which tasks on {} need permits?"])
def test_selected_tag_qualifies_the_same_side_of_a_permit_link(site, pattern):
    literal = ask(site, pattern.format("E-5101B"), **PACK)["tables"]
    assert len(literal) == 2
    for phrase in ("this equipment", "the selected asset", "this exchanger"):
        assert ask(site, pattern.format(phrase), **PACK)["tables"] == literal


def test_linked_followup_retains_subject_and_both_conditions(site):
    first = ask(site, "How many tasks in 510-C need permits?")
    assert len(first["tables"][0]["records"]) == 6
    none = ask(site, "How many of those are in 510-B?", turn=first["turn"])
    assert "No matching" in said(none) and not none["tables"]
    some = ask(site, "Which of them are critical?", turn=first["turn"])
    critical = records(ask(site, "Which tasks are critical?"))
    assert set(some["tables"][0]["records"]) == critical.intersection(first["tables"][0]["records"])
    first = ask(site, "How many permits cover tasks in 510-C?")
    reverse = ask(site, "Which of them are in 510-B?", turn=first["turn"])
    assert records(reverse) == {"LOTO-5A-ENV02"}


@pytest.mark.parametrize("phrase,expected", [
    ("How many capacity hours do the trades have?", "50,000"),
    ("How much capacity is unused?", "4,804"),
    ("How many hours of spare capacity are there?", "4,804"),
    ("How many hours of capacity do we have?", "50,000"),
])
def test_trade_hours_never_count_categories(site, phrase, expected):
    assert ask(site, phrase)["tables"][0]["rows"][0][1] == expected
    withheld(ask(site, phrase, turn=None))


def test_opposing_trade_conditions_cannot_retain_just_one_side(site):
    for phrase in ("have spare capacity and are over capacity", "are over capacity and have headroom",
                   "are at capacity and have unused capacity"):
        answer = ask(site, f"How many trades {phrase}?")
        assert not answer["tables"] and (not answer["facts"] or "No matching" in said(answer))


@pytest.mark.parametrize("phrase", [
    "with six people total for four shifts", "of six for four shifts total across both crews",
    "with six people between them for four shifts", "of six for a combined four shifts",
])
def test_multi_crew_totals_cannot_be_multiplied_by_crew_count(site, phrase):
    answer = ask(site, f"What if we lose two scaffolding crews {phrase}?")
    assert "576 h" not in said(answer)
    assert "288 h" in said(answer)


def test_supplier_offset_requires_the_right_material_and_anchor(site):
    answer = ask(site, "What if the tube bundle arrives 5 days late relative to the need date?", **PACK)
    assert "May 22, 06:00" in said(answer) and "120 h late" in said(answer)
    updated = ask(site, "What about 3 days instead?", turn=answer["turn"], **PACK)
    assert "May 20, 06:00" in said(updated) and "72 h late" in said(updated)
    for bad in ("the gasket delivery", "the wrong bundle", "the tube seal delivery", "a replacement pump"):
        withheld(ask(site, f"What if {bad} arrives 5 days late?", **PACK))
    for bad in ("the outage start", "the original installation date", "the contract date"):
        withheld(ask(site, f"What if the tube bundle arrives 5 days late relative to {bad}?", **PACK))


def test_missing_handover_breakdown_cannot_become_the_unit_total(online):
    client, calls, _ = online
    for turn in ("", None):
        for extra in ("in area 510-C", "for the inspectors", "at 7pm", "for this equipment",
                      "during the first week", "for the welding crew"):
            withheld(ask(client, f"What changes on the next shift {extra}?", shift=25, turn=turn, use_live_ai=True))
    assert not calls


def test_asked_for_tasks_does_not_return_a_crew_roster(site):
    answer = ask(site, "Which tasks are assigned on shift 26?")
    assert records(answer) == records(ask(site, "Which tasks work on shift 26?"))
    for query in ("Which tasks are due to finish on shift 26?", "Which tasks finish during shift 26?"):
        assert records(ask(site, query)) == {"ACT-5A-220"}


def test_trial_inputs_keep_their_basis_through_a_correction(site):
    trial = ask(site, "What if we lose two scaffolding crews with six people total for four shifts?")
    assert "288 h" in said(trial)
    changed = ask(site, "What about three shifts instead?", turn=trial["turn"])
    assert "216 h" in said(changed)
    for phrase in ("of six each for four shifts total across both crews", "with six people total for four shifts total",
                   "with six people for four shifts", "of six working half shifts for four shifts"):
        answer = ask(site, f"What if we lose two scaffolding crews {phrase}?")
        assert not answer["facts"] or "288 h" in said(answer)


def test_nights_only_excludes_an_activity_working_both_rotations(site):
    both = records(ask(site, "Which activities work days?"))
    nights = records(ask(site, "Which activities work nights?"))
    assert len(both) == 25 and len(nights) == 26
    for phrase in ("nights only", "only nights", "night shifts only"):
        assert records(ask(site, f"Which tasks work {phrase}?")) == nights - both == {"ACT-5A-210"}
        successors = ask(site, f"Which successors of ACT-5A-140 work {phrase}?")
        assert [row[1] for row in successors["tables"][0]["rows"]] == ["ACT-5A-210"]
    assert "No matching" in said(ask(site, "Which tasks work only days?"))


def test_gap_is_a_measure_or_a_positive_condition_on_trades(site):
    short = records(ask(site, "Which trades are over capacity?"))
    assert len(short) == 6
    for phrase in ("have shortfalls", "have a shortage", "with a gap", "have a shortfall"):
        for action in ("How many", "Which"):
            assert records(ask(site, f"{action} trades {phrase}?")) == short
    assert "4,804" in said(ask(site, "How many trade hours do we have left?"))
    assert "4,804" in said(ask(site, "How many unused hours of trade capacity do we have?"))
    assert "43,156" in said(ask(site, "How many trade hours are we short?"))
    assert "88,352" in said(ask(site, "How many hours do we need across trades?"))


def test_no_capacity_or_progress_measure_in_a_count_of_other_records(site):
    for question in ("How much capacity do our cranes have?", "How much time is left in the outage?",
                     "How many hours remain in the shutdown?", "How much unused capacity do the permits have?"):
        for turn in ("", None):
            withheld(ask(site, question, turn=turn))


def test_modal_may_does_not_select_a_different_month(site):
    for turn in ("", None):
        answer = ask(site, "What may block this work pack?", turn=turn, **PACK)
        assert answer["facts"] and answer["topic"] == "pack"
        withheld(ask(site, "What may block this work pack throughout May?", turn=turn, **PACK))
    assert records(ask(site, "Which trades may be over capacity?")) == records(ask(site, "Which trades are over capacity?"))
    future = ask(site, "Which tasks may slip?")
    withheld(future)
    assert "forecast" in future["limit"].lower()


def test_followup_counts_trades_or_adds_hours_according_to_the_requested_unit(site):
    first = ask(site, "Show trade capacity")
    for question, expected in (("How many of those are over capacity?", "6"),
                               ("How many of them have headroom?", "2"),
                               ("How many capacity hours do they have?", "50,000"),
                               ("How many of those trades are under capacity?", "2")):
        assert ask(site, question, turn=first["turn"])["tables"][0]["rows"][0][1] == expected
    selection = ask(site, "Which trades are under capacity?")
    assert "No matching" in said(ask(site, "How many of them are over capacity?", turn=selection["turn"]))
    assert "8,500" in said(ask(site, "How many capacity hours do they have?", turn=selection["turn"]))


def test_turnaround_calendar_ranges_do_not_select_a_rotation(site):
    for phrase in ("over the next three days", "on days 10 to 12", "over two nights",
                   "over the next 3 days", "in the first five days"):
        for query in ("Which critical path tasks work", "Show the roster", "Which activities work"):
            for turn in ("", None):
                withheld(ask(site, f"{query} {phrase}?", shift=25, turn=turn))
    for turn in ("", None):
        assert ask(site, "What changes for the next crew?", shift=25, turn=turn)["topic"] == "handover"


def test_group_the_subject_and_leave_its_linked_evidence_as_details(site):
    from collections import Counter
    issue = json.loads((ROOT / "data/upstream/unit5a-network.json").read_text())
    plan = json.loads((ROOT / "data/upstream/unit5a-v2/schedule/unit5a-p6-baseline.json").read_text())
    covered = set().union(*issue["permit_checks"].values())
    for q, index, wanted in [
        ("Count tasks that need permits by area", 0,
         Counter(t["area"] for t in plan["activities"] if t["activity_id"] in covered)),
        ("Count permits for tasks by area", -1,
         Counter(t["area"] for t in plan["permits"] if t["permit_id"] in issue["permit_checks"])),
    ]:
        reply = ask(site, q)
        table = reply["tables"][index]
        assert {k: int(n) for k, n in table["rows"]} == wanted
        companion = reply["tables"][-1 if index == 0 else 0]
        assert "Count" not in companion["columns"]
        follow = ask(site, "How many are there in that area?", turn=reply["turn"])
        assert follow["tables"][index]["rows"][0][1] == table["rows"][0][1]


def test_crew_size_correction_preserves_per_crew_or_total(site):
    for phrase, hours in (("of six people", 768), ("with six people total", 384)):
        trial = ask(site, f"What if we lose two scaffolding crews {phrase} for four shifts?")
        result = ask(site, "What about 8 people instead?", turn=trial["turn"])
        assert f"{hours} h" in said(result)


@pytest.mark.parametrize("question", [
    "Show the May work list", "What did the May cost report show?", "Which permits expire by May end?",
    "Show May work", "List the May shift changes", "What changed in the May forecast?",
    "What May work requests are mandatory?", "Which May permits are open?",
    "What may block the May work pack?", "What are the May labor hours?", "What changes as of May?",
])
def test_month_before_a_noun_never_reaches_a_provider(online, question):
    client, calls, _ = online
    for turn in (None, ""):
        withheld(ask(client, question, turn=turn, use_live_ai=True))
    assert not calls


def test_read_the_modal_subject_instead_of_guessing_a_list_of_verbs():
    from twin.planning_answers import outside_date
    for q in ("Which permits may conflict?", "What may hold up ACT-5A-210?", "What may block this work pack?",
              "Which trades may be over capacity?", "May I see this pack?"):
        assert not outside_date(q, "T-0", "2028-04-01T00:00:00Z")
        assert outside_date(q[:-1] + " throughout May?", "T-0", "2028-04-01T00:00:00Z")


def test_rotation_can_modify_the_crew_its_roster_or_the_work(site):
    for phrase in ("night crews", "night roster", "night assignments"):
        assert records(ask(site, f"Show the {phrase} for ACT-5A-210")) == {"U5A-210-N1"}
    for turn in ("day", "night"):
        expected = records(ask(site, f"Which tasks work {turn}s?"))
        for fragment in (f"have {turn} work", f"are scheduled for {turn}s", f"work {turn} shifts"):
            assert records(ask(site, f"Which tasks {fragment}?")) == expected
    for turn in (None, ""):
        good = ask(site, "What does the next crew on nights inherit?", shift=25, turn=turn)
        assert good["topic"] == "handover" and "on shift 26" in said(good)
        withheld(ask(site, "What does the next crew on nights inherit?", shift=26, turn=turn))


def test_remaining_capacity_and_float_do_not_require_a_forecast(site):
    for suffix in ("", " for the turnaround"):
        result = ask(site, f"How many hours of headroom remain{suffix}?")
        assert "4,804" in said(result)
    critical = records(ask(site, "Show the critical path"))
    scheduled = records(ask(site, "List scheduled tasks"))
    assert len(scheduled) == 26 and len(critical) == 9
    for verb in ("moving", "delaying", "affecting"):
        result = ask(site, f"Which tasks could slip without {verb} handback?")
        assert records(result) == scheduled - critical
        assert all(int(r[3]) > 0 for r in result["tables"][0]["rows"])
    withheld(ask(site, "Which tasks may slip?"))


@pytest.mark.parametrize("question", [
    "How many craft hours remain in the turnaround?", "How many trade hours are left in the outage?",
    "How many craft hours remain?", "Show remaining trade hours.",
    "How many trade hours do we have left in the turnaround?",
    "How many hours are left in the turnaround for trades under capacity?",
    "How many hours remain in the turnaround for trades with spare capacity?",
    "How many trade hours remain for trades with shortfalls?",
    "How many hours are left in the outage for trades with a gap?",
    "List 2-day tasks", "List two-day tasks", "List the 2-night tasks in 510-C",
    "Which tasks are planned for the day?", "Which activities are planned for the night?",
])
def test_elapsed_work_cannot_be_inferred_from_the_plan(online, question):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, question, turn=turn, use_live_ai=True))
    assert not calls


def test_unused_capacity_and_rotations_still_have_explicit_measures(site):
    for question in ("How many hours of capacity remain?", "How many capacity hours remain for the outage?",
                     "How many hours of unused capacity are left in the outage?"):
        assert ask(site, question)["tables"][0]["rows"][0][1] == "4,804"
    for rotation in ("day", "night"):
        actual = records(ask(site, f"Which tasks are planned for the {rotation} shift?"))
        assert actual == records(ask(site, f"Which tasks work {rotation}s?"))


@pytest.mark.parametrize("question", [
    "What could block this work pack as of 2028-04-01 at 12:00?",
    "What could block this work pack as of T-0 at noon?",
    "What could block this work pack as of 2028-04-01, 3 pm?",
    "What changes on the night shift?",
    "What changes on the night shift 25?",
    "What changes on shift 25 at night?",
    "What changes at night?",
    "Show a night shift huddle",
    "What is planned on night shift?",
    "What could block this work pack as of 2028-04-01 1200?",
    "What could block this work pack as of T-0, at 1500?",
    "What could block this work pack as of T-0 this morning?",
    "List 13-day tasks that finish late",
    "How many hours remain in the turnaround for trades with unused capacity hours?",
    "How many days until handback?",
    "How many shifts to handback?",
    "Which tasks could finish late?",
])
def test_unverified_time_or_forecast_is_withheld_on_both_routes(online, question):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, question, **PACK, shift=25, turn=turn, use_live_ai=True))
    assert not calls


def test_path_filters_bind_to_the_requested_edge_not_shift_membership(site):
    for edge, number in (("finish", 26), ("start", 25)):
        query = f"Which critical path tasks {edge} on shift {number}?"
        answer = ask(site, query)
        assert not answer["tables"] and "0 matching activities" in said(answer)
        working = ask(site, f"Which critical path tasks work on shift {number}?")
        assert records(working) == {"ACT-5A-110"}
    for edge, number in (("finish", 31), ("start", 23)):
        query = f"Which critical path tasks {edge} on shift {number}?"
        assert "ACT-5A-110" in records(ask(site, query))
    withheld(ask(site, "Which critical path tasks finish on nights?"))


@pytest.mark.parametrize("wording", [
    "with late finishes work on", "finish late and work on", "on shift 26 that finish late",
])
def test_slip_predicate_does_not_own_the_shift_number(site, wording):
    suffix = "" if "shift" in wording else " shift 26"
    result = ask(site, f"Which activities {wording}{suffix}?")
    assert records(result) == {f"ACT-5A-{n}" for n in (110, 140, 180, 200)}


def test_neighbor_start_and_finish_use_the_neighbor_calendar(site):
    for verb, number in (("start", 24), ("finish", 28)):
        result = ask(site, f"Which successors of ACT-5A-140 {verb} on shift {number}?")
        assert [r[1] for r in result["tables"][0]["rows"]] == ["ACT-5A-210"]
        none = ask(site, f"Which successors of ACT-5A-140 {verb} on shift 26?")
        assert "No matching" in said(none) and not none["tables"]


@pytest.mark.parametrize("metric,count,total", [("shortfall", "6", "43,156"), ("headroom", "2", "4,804")])
def test_count_the_previous_trades_before_reading_their_hours(site, metric, count, total):
    first = ask(site, f"Which trades have {metric} hours?")
    assert len(records(first)) == int(count)
    for subject in ("of those", "of them", "of those trades"):
        count_answer = ask(site, f"How many {subject} have {metric} hours?", turn=first["turn"])
        assert count_answer["tables"][0]["rows"][0][1] == count
    sum_answer = ask(site, f"How many {metric} hours do those have?", turn=first["turn"])
    assert sum_answer["tables"][0]["rows"][0][1] == total


def test_permit_window_rechecked_for_a_shift_added_in_a_follow_up(site, monkeypatch):
    from twin.analyst_sources import Evidence
    original = Evidence.dataset

    def narrow_window(self, source):
        data = original(self, source)
        if source == "activities":
            row, = [r for r in data.rows if r["activity"] == "ACT-5A-140"]
            data.rows = [dict(row, shift=[24, 25], start=24, finish=25)]
        elif source == "permits":
            row, = [r for r in data.rows if r["id"] == "PTW-5A-001"]
            data.rows = [dict(row, activity=["ACT-5A-140"], shift=[24], start=24, finish=24)]
        return data

    monkeypatch.setattr(Evidence, "dataset", narrow_window)
    prior = ask(site, "Which tasks in 510-C need hot work permits?")
    assert records(prior) == {"PTW-5A-001"}
    for shift in (25, 24):
        fresh = ask(site, f"Which tasks in 510-C on shift {shift} need hot work permits?")
        replay = ask(site, f"Which of those work on shift {shift}?", turn=prior["turn"])
        if shift == 25:
            for answer in (replay, fresh):
                assert not answer["tables"] and "No matching" in said(answer)
        else:
            assert records(fresh) == records(replay) == {"PTW-5A-001"}
            assert "matching draft permit window" in replay["limit"]


def test_supplier_pronoun_carries_only_the_selected_reference_date(site):
    first = ask(site, "What if the tube bundle arrives five days after the need date?", **PACK)
    late = ask(site, "What if it arrives three days late?", turn=first["turn"], **PACK)
    assert "May 20, 06:00" in said(late) and "72 h late" in said(late)
    explicit = ask(site, "What if it arrives three days after the promise?", turn=late["turn"], **PACK)
    assert "May 17, 00:00" in said(explicit) and "6 h ahead of need" in said(explicit)
    changed = ask(site, "What if it arrives two days late?", turn=explicit["turn"], **PACK)
    assert "May 16, 00:00" in said(changed) and "30 h ahead of need" in said(changed)
    for basis, expected in (("step need date", "May 20, 06:00"), ("supplier promise", "May 17, 00:00")):
        assert expected in said(ask(site, f"What if it arrives three days after the {basis}?", turn=late["turn"], **PACK))
    withheld(ask(site, "What if the wrong bundle arrives three days late?", turn=late["turn"], **PACK))


def test_numbered_brief_accepts_the_matching_rotation(site):
    for turn in ("", None):
        numbered = ask(site, "What changes on shift 25?", **PACK, shift=25, turn=turn)
        explicit = ask(site, "What changes on the day shift 25?", **PACK, shift=25, turn=turn)
        assert numbered["facts"] and numbered["facts"] == explicit["facts"]


def test_unanswered_trial_cannot_make_a_short_correction_a_new_brief(online):
    client, calls, _ = online
    for change, clarification in (("two crews tonight", "Scaffolding"), ("a scaffolding crew at 12:00", "two crews"),
                                  ("two crews this evening", "4 shifts")):
        attempt = ask(client, f"What if we lose {change}?", use_live_ai=True)
        withheld(attempt)
        withheld(ask(client, clarification, turn=attempt["turn"], use_live_ai=True))
        assert not calls
        fresh = ask(client, "What if we lose two scaffolding crews on nights only?", turn=attempt["turn"])
        assert "night rotation" in said(fresh) and "57" in said(fresh)


@pytest.mark.parametrize("query", [
    "Which tasks that finish behind schedule work on shift 26?",
    "Which late-finishing tasks work on shift 26?",
    "Which tasks that finish later than planned work on shift 26?",
    "Which tasks work on shift 26 and have late finishes?",
])
def test_a_finish_comparison_does_not_replace_the_work_calendar(site, query):
    expected = {f"ACT-5A-{n}" for n in (110, 140, 180, 200)}
    assert records(ask(site, query)) == expected
    critical = query.replace("tasks", "critical path tasks")
    assert records(ask(site, critical)) == {"ACT-5A-110"}


def test_finish_comparison_is_not_a_late_start(site):
    for text in ("Which tasks start late and work on shift 26?", "Which tasks have late starts on shift 26?"):
        withheld(ask(site, text))
    query = "Which tasks behind schedule finish on shift 26?"
    assert "No matching" in said(ask(site, query))
    query = "Which tasks that finish behind schedule start on shift 23?"
    assert "ACT-5A-110" in records(ask(site, query))


def test_trade_count_keeps_its_unit_when_the_predicate_mentions_hours(site):
    first = ask(site, "Which trades have shortfalls?")
    for text in ("How many of those still show shortfall hours?", "How many of them show gap hours?"):
        answer = ask(site, text, turn=first["turn"])
        assert answer["tables"][0]["rows"][0][1] == "6"
    for text in ("How many of those need extra hours?", "How many of those require overtime hours?",
                 "How many of those need more hours?"):
        withheld(ask(site, text, turn=first["turn"]))
    assert "43,156" in said(ask(site, "How many hours of shortfall do they have?", turn=first["turn"]))


@pytest.mark.parametrize("text", [
    "What could block this work pack at 0600?", "What could block this work pack by 0630?",
    "What changes overnight?", "What changes on the back shift?", "Give me a huddle for days",
    "What is the remaining duration of the turnaround?", "What is the remaining outage length?",
    "How much longer before handback?", "Which tasks would finish late?", "Which tasks can finish late?",
])
def test_missing_time_reference_cannot_use_panel_defaults(online, text):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, text, **PACK, shift=25, turn=turn, use_live_ai=True))
    assert not calls


def test_trade_follow_up_checks_the_condition_on_the_same_trades(site):
    first = ask(site, "Which trades have headroom?")
    none = ask(site, "How many of those still show shortfall hours?", turn=first["turn"])
    assert "No matching" in said(none)
    withheld(ask(site, "How many of these need shortfall hours?", turn=first["turn"]))


@pytest.mark.parametrize("query", [
    "Who is working on the back shift?", "Which tasks could end behind schedule?",
    "Which activities might finish later than planned?",
])
def test_a_roster_needs_a_known_rotation_and_a_plan_cannot_predict(site, query):
    withheld(ask(site, query))


@pytest.mark.parametrize("assumption", [
    "finishes late by 2 shifts", "ends late by two shifts", "takes 2 shifts longer",
    "finishes two shifts later", "finishes behind schedule by 2 shifts",
])
def test_a_late_finish_cannot_move_the_start(site, assumption):
    withheld(ask(site, f"If ACT-5A-100 {assumption}, which activities move?"))


@pytest.mark.parametrize("query", [
    "Which tasks would be delayed if ACT-5A-100 slips 2 shifts?",
    "What activities would be delayed if ACT-5A-100 slips by two shifts?",
    "If ACT-5A-100 starts late by 2 shifts, which tasks move?",
    "Which activities would be delayed if ACT-5A-100 starts 2 shifts late?",
])
def test_the_trial_uses_its_stated_condition_not_the_question_about_its_result(site, query):
    trial = ask(site, "What if ACT-5A-100 slips by 2 shifts?")
    assert trial["tables"] and "from shift 56 to 58" in said(trial)
    assert ask(site, query)["tables"] == trial["tables"]
    withheld(ask(site, "Which tasks would be delayed?"))


@pytest.mark.parametrize("query", [
    "What could block this work pack at 0600h?", "What could block this work pack around 0600?",
    "What could block this work pack at 0600 hours?",
])
def test_alternate_clock_formats_cannot_select_the_day(online, query):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, query, **PACK, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("metric", ["spare hours", "unused hours", "headroom hours", "spare capacity"])
def test_spare_hours_are_the_same_measure_in_a_question_and_its_follow_up(site, metric):
    first = ask(site, "Which trades have shortfalls?")
    assert len(records(first)) == 6
    assert len(records(ask(site, f"Which trades have {metric}?"))) == 2
    assert ask(site, f"How many trades have {metric}?")["tables"][0]["rows"][0][1] == "2"
    for predicate in ("have", "still show"):
        answer = ask(site, f"How many of those {predicate} {metric}?", turn=first["turn"])
        assert not answer["tables"] and "No matching" in said(answer)


def test_trade_total_follows_the_named_measure(site):
    for phrase, expected in (("shortfall", "43,156"), ("headroom", "4,804"), ("capacity", "50,000")):
        reply = ask(site, f"How many total hours of {phrase} are there?")
        assert reply["tables"][0]["rows"][0][1] == expected


def test_clock_suffix_does_not_steal_a_work_hour_threshold(site):
    full = ask(site, "How many jobs need over 1000 hours?")
    assert full["tables"]
    assert ask(site, "How many jobs need over 1000h?")["tables"] == full["tables"]


@pytest.mark.parametrize("when", ["at about 0600", "at 6 o'clock", "at six o’clock", "by 06h30"])
def test_ordinary_clock_wording_cannot_request_the_midnight_issue(online, when):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, f"What could block this work pack {when}?", **PACK, turn=turn, use_live_ai=True))
    assert not calls


def test_a_delivery_gap_is_not_a_trade_shortfall(online):
    client, calls, _ = online
    first = ask(client, "What if the tube bundle arrives five days late?", **PACK)
    assert "42 h late" in said(first)
    for turn in (first["turn"], "", None):
        withheld(ask(client, "What is the gap in hours?", turn=turn, **PACK, use_live_ai=True))
    assert not calls
    explicit = ask(client, "What are the total shortfall hours for trades over capacity?", turn=first["turn"], **PACK)
    assert "43,156" in said(explicit)


@pytest.mark.parametrize("question", [
    "What could block this work pack for 0600?",
    "What could block this work pack at 06.30 local time?",
    "What changes on the late shift?",
    "What changes for the crew on nightshift?",
    "How many days till we reach handback?",
])
def test_unbound_time_cannot_select_a_brief_or_a_count(online, question):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, question, **PACK, shift=25, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("scope", ["activities", "critical path activities"])
def test_late_finish_keeps_its_own_boundary(site, scope):
    late = ask(site, f"Which {scope} finish late on shift 26?")
    assert not late["tables"] and "matching" in said(late)
    finish = ask(site, f"Which {scope} finish late on shift 31?")
    assert records(finish) == {"ACT-5A-110"}
    working = ask(site, f"Which {scope} work on shift 26 and finish late?")
    assert "ACT-5A-110" in records(working)


@pytest.mark.parametrize("enabled", [False, True])
def test_short_of_hours_filters_the_same_trades(online, enabled):
    client, _, _ = online
    for initial, expected in (("headroom", "No matching"), ("shortfalls", "count 6")):
        first = ask(client, f"Which trades have {initial}?")
        result = ask(client, "How many of those are short of hours?", turn=first["turn"], use_live_ai=enabled)
        assert expected in said(result)


@pytest.mark.parametrize("cause", [
    "is 2 shifts late in completing the work",
    "is delayed by 2 shifts in finishing the job",
    "is 2 shifts late getting done",
])
def test_completion_condition_cannot_invent_a_start(site, cause):
    withheld(ask(site, f"If ACT-5A-100 {cause}, which activities move?"))


@pytest.mark.parametrize("noun", ["delay", "shortfall"])
def test_time_follow_up_stays_with_the_delivery(online, noun):
    client, calls, _ = online
    first = ask(client, "What if the tube bundle arrives five days late?", **PACK)
    assert "42 h late" in said(first)
    for turn in (first["turn"], "", None):
        withheld(ask(client, f"What is the {noun} in hours?", turn=turn, **PACK, use_live_ai=True))
    assert not calls


def test_later_is_not_a_replacement_offset(site):
    first = ask(site, "What if the tube bundle arrives five days after the need date?", **PACK)
    assert "May 22, 06:00" in said(first)
    later = ask(site, "What if it arrives three days later?", turn=first["turn"], **PACK)
    withheld(later)
    assert "date" in later["limit"].lower()
    corrected = ask(site, "What if it arrives three days late?", turn=first["turn"], **PACK)
    assert "May 20, 06:00" in said(corrected)


@pytest.mark.parametrize("fragment", ["Make that two crews", "Two scaffolding crews"])
def test_unresolved_trial_cannot_start_an_unrelated_brief(online, fragment):
    client, calls, _ = online
    trial = ask(client, "What if we lose a crew tonight?", use_live_ai=True)
    withheld(trial)
    withheld(ask(client, fragment, turn=trial["turn"], use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("question", [
    "What could block this work pack as of T-0 0600h?",
    "What could block this work pack for 600?",
    "What changes on the late crew?",
    "What changes for the crew on swing?",
    "How many shifts away is handback?",
    "How many days are we from handback?",
])
def test_bare_times_and_elapsed_units_never_substitute_a_panel(online, question):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, question, turn=turn, use_live_ai=True, **PACK, shift=25))
    assert not calls


def test_slip_condition_with_a_date_and_a_completion(site):
    for wording in ("have a late finish on", "finish behind schedule during", "end late on"):
        result = ask(site, f"Which tasks {wording} shift 26?")
        assert not result["tables"] and "matching" in said(result)
    withheld(ask(site, "If ACT-5A-100 is late by 2 shifts in closing out the job, what changes?"))


def test_qualifier_only_changes_to_crew_and_delivery_still_need_a_subject(online):
    client, calls, _ = online
    denied = ask(client, "What if we lose a crew tonight?")
    for fragment in ("I mean 2 scaffolding crews", "Scaffolding, two crews", "How about two rigging crews?"):
        withheld(ask(client, fragment, turn=denied["turn"], use_live_ai=True))
    first = ask(client, "What if the tube bundle arrives five days late?", **PACK)
    for metric in ("slack", "total shortfall", "gap", "difference"):
        withheld(ask(client, f"What is the {metric} in hours?", **PACK, turn=first["turn"], use_live_ai=True))
    assert not calls
    total = ask(client, "How many total hours of shortfall are there?", **PACK, turn=first["turn"])
    withheld(total)
    fresh = ask(client, "How many total hours of shortfall are there?", **PACK)
    assert "43,156" in said(fresh)


@pytest.mark.parametrize("clock", [
    "prior to 1800", "ahead of 1800", "1800 hrs", "at six", "by six o'clock",
    "as of T-0 1000h", "as of 2028-04-01 1400h", "for 2025", "today at six",
])
def test_a_clock_needs_a_dated_observation_not_an_hour_total(online, clock):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, f"What could block this work pack {clock}?", **PACK, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("prep", ["by", "for"])
def test_delay_amount_survives_time_validation(site, prep):
    straight = ask(site, f"What if ACT-5A-100 is delayed {prep} 120 hours?")
    assert "move the start by 120 h" in said(straight)
    assert straight["tables"] == ask(site, "What if ACT-5A-100 slips 10 shifts?")["tables"]
    out = ask(site, f"What if ACT-5A-100 is delayed {prep} 1200 hours?")
    withheld(out)
    assert "positive delay" in out["limit"] or "28 days" in out["limit"]
    for length in ("two shifts", "two hours", "24 hours"):
        assert ask(site, f"What if the outage is delayed {prep} {length}?")["facts"]


def test_trial_rejection_is_specific_to_the_missing_input(site):
    refused = ask(site, "What if we lose a crew tonight?")
    for beginning in ("What if we lose two scaffolding crews", "What if 2 scaffolding crews are lost"):
        answer = ask(site, beginning + " on nights?", turn=refused["turn"])
        assert "night rotation" in said(answer) and "57" in said(answer)
    one = "What if 2 scaffolding crews are lost on shift 26?"
    result = ask(site, one, turn=refused["turn"])
    withheld(result)
    assert "rotation" in result["limit"] and result["limit"] == ask(site, one)["limit"]
    ambiguous = ask(site, "What is the gap in hours?")
    answer = ask(site, "I mean the trade shortfall", turn=ambiguous["turn"])
    assert "43,156" in said(answer)


def test_issued_labor_difference_is_not_a_clock_delay(site):
    report = ask(site, "What is the difference in hours between planned and actual for 2025?")
    assert all(n in said(report) for n in ("6,625", "8,079", "1,454"))
    for question in ("How many hours late was the 2025 E-5101B opening?",
                     "How many days did the 2025 E-5101B opening take?"):
        answer = ask(site, question)
        withheld(answer)
        assert "2025" in answer["limit"] and "labor" in answer["limit"].lower()


def test_initial_supplier_offset_uses_the_issued_promise(site):
    initial = ask(site, "What if the tube bundle arrives five days later?", **PACK)
    assert "42 h late" in said(initial) and "supplier promise" in said(initial)
    relative = ask(site, "What if it arrives three days later?", **PACK, turn=initial["turn"])
    withheld(relative)
    assert "previous trial" in relative["limit"]


@pytest.mark.parametrize("when", ["at six thirty", "1800 local", "at six please", "at six am"])
def test_clock_markers_with_a_qualifier(online, when):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, "What could block this work pack " + when + "?", **PACK, turn=turn, use_live_ai=True))
    assert not calls


def test_finish_verb_and_shortfall_condition_control_the_filter(site):
    assert "No matching" in said(ask(site, "Which activities have late finishes for shift 26?"))
    first = ask(site, "Which trades have headroom?")
    for state in ("deficit", "shortfall"):
        ans = ask(site, f"How many of them are in {state}?", turn=first["turn"])
        assert "No matching" in said(ans)
    withheld(ask(site, "What if ACT-5A-100 is two shifts late because the job is taking longer?"))


def test_an_unnamed_follow_up_cannot_change_to_a_panel_brief(online):
    client, calls, _ = online
    change = ask(client, "What if the tube bundle arrives five days late?", **PACK)
    for text in ("What does that mean in hours?", "Give me the hours", "What is the delivery delay?"):
        withheld(ask(client, text, **PACK, turn=change["turn"], use_live_ai=True))
    refused = ask(client, "What if we lose a crew tonight?")
    for text in ("Scaffolding please", "The scaffolding crews"):
        withheld(ask(client, text, turn=refused["turn"], use_live_ai=True))
    assert not calls


def test_a_new_subject_after_a_decline_keeps_its_own_quantities(site):
    first = ask(site, "What if we lose a crew tonight?", **PACK)
    withheld(first)
    for text in ("What if ACT-5A-100 slips by two shifts?", "What if the tube bundle arrives five days late?",
                 "What are the jobs over 100 hours?", "What if the outage is delayed by 2 days?"):
        fresh = ask(site, text, **PACK)
        same = ask(site, text, **PACK, turn=first["turn"])
        assert fresh["facts"] and same["facts"] == fresh["facts"] and same["tables"] == fresh["tables"], text
    correction = ask(site, "Two scaffolding crews", turn=first["turn"], **PACK)
    again = ask(site, "Make that two crews", turn=correction["turn"], **PACK)
    withheld(correction)
    withheld(again)


@pytest.mark.parametrize("question", [
    "What could block this work pack for the 1800 shift?",
    "What could block this work pack at the 1800 huddle?",
    "What could block this work pack by the 1800 cutoff?",
    "How long until we complete the outage?",
    "How long to the end of the outage?",
    "How many hours did the 2025 turnaround take?",
    "How many total hours did the 2025 turnaround last?",
    "When did the 2025 turnaround start?",
    "Was the 2025 opening delayed?",
    "Was E-5101B late on its last opening?",
])
def test_elapsed_and_clock_questions_cannot_substitute_labor_or_another_brief(online, question):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, question, **PACK, shift=25, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("question,value", [
    ("How many hours were spent in the 2025 turnaround?", "8,079"),
    ("How many hours were recorded in 2025?", "8,079"),
    ("How many labor hours were spent in 2025?", "8,079"),
    ("How many total labor hours were spent in 2025?", "8,079"),
    ("What was the actual cost in 2025?", "2,346,700"),
    ("What was our cost in 2025?", "2,346,700"),
])
def test_issued_actuals_require_a_matching_measure(site, question, value):
    reply = ask(site, question)
    assert value in said(reply) and len(records(reply)) == 20


@pytest.mark.parametrize("when", [
    "at half past six", "by six-thirty", "at quarter to six", "in the next 3 hours", "within 3 hours",
])
def test_requested_observation_window_cannot_fall_back_to_pack_or_capacity(online, when):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, f"What could block this work pack {when}?", **PACK, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("words,limit", [("exceed", 100), ("have ≥", 120), ("have ≤", 120)])
def test_numeric_comparisons_use_the_amount_even_if_it_looks_like_a_time(site, words, limit):
    items = site.app.state.sync_engine.list_scope_items("EX-DEMO")
    got = ask(site, f"Which jobs {words} {limit} hours?")
    expected = {r["request_id"] for r in items
                if {"exceed": r["estimate_hours"] > limit, "have ≥": r["estimate_hours"] >= limit,
                    "have ≤": r["estimate_hours"] <= limit}[words]}
    if expected:
        assert records(got) == expected
    else:
        assert "No matching" in said(got) and not got["tables"]


def test_issued_year_adjacent_to_hours_still_scopes_the_asset(site):
    answer = ask(site, "What were the 2025 hours for E-5101B?")
    assert "590" in said(answer) and records(answer) == {"ACT-2025-04"}


def test_a_number_needs_a_duration_role_and_a_direction(site):
    for action in ("postponed", "pushed back", "delayed by"):
        result = ask(site, f"What if ACT-5A-100 is {action} 120 hours?")
        assert "move the start by 120 h" in said(result)
    for action in ("pushed", "moved", "deferred"):
        result = ask(site, f"What if ACT-5A-100 is {action} 120 hours?")
        withheld(result)
        assert "later start" in result["limit"]
    for action in ("delayed by 0600 hours", "delayed until 1200 hours", "moved to 1200 hours"):
        withheld(ask(site, f"What if ACT-5A-100 is {action}?"))


def test_lookback_compares_the_same_measure_in_either_order(site):
    expected = ("6,625", "8,079", "1,454")
    forward = ask(site, "What is the difference between planned and actual hours in 2025?")
    reverse = ask(site, "What is the difference between actual and planned hours in 2025?")
    assert all(n in said(forward) for n in expected)
    assert forward["tables"] == reverse["tables"]
    assert "2,346,700" in said(ask(site, "What did we spend in 2025?"))
    assert "524,200" in said(ask(site, "What was the cost overrun in 2025?"))
    assert "590 labor hours" in said(ask(site, "What were the last opening hours for E-5101B?"))


@pytest.mark.parametrize("request_text", [
    "How many hours were lost during the 2025 turnaround?",
    "How many hours did we save in 2025?",
    "How long was the last outage?",
])
def test_a_history_total_cannot_stand_in_for_elapsed_or_saved_time(site, request_text):
    withheld(ask(site, request_text, **PACK))


def test_comparison_phrases_do_not_become_job_qualifiers(site):
    items = site.app.state.sync_engine.list_scope_items("EX-DEMO")
    for words, symbol in (("fewer than", "<"), ("no more than", "<="), ("no less than", ">=")):
        q = f"Which jobs have {words} 500 hours?"
        r = ask(site, q)
        matches = {row["request_id"] for row in items
                   if {"<": row["estimate_hours"] < 500, "<=": row["estimate_hours"] <= 500,
                       ">=": row["estimate_hours"] >= 500}[symbol]}
        assert 0 < len(matches) < len(items) and records(r) == matches
    withheld(ask(site, "Which jobs have no supervisor and over 500 hours?"))


@pytest.mark.parametrize("text", [
    "What was the 2025 cost over budget?",
    "How much did we go over budget in 2025?",
    "How much did we exceed the budget in 2025?",
    "Which activities were over budget in 2025?",
])
def test_work_plan_is_not_an_approved_history_budget(online, text):
    client, calls, _ = online
    for turn in ("", None):
        reply = ask(client, text, turn=turn, use_live_ai=True)
        withheld(reply)
        if turn == "":
            assert "approved budget" in reply["limit"]
            assert reply["follow_ups"]
    assert not calls


@pytest.mark.parametrize("text", [
    "What was our cost in 2025 relative to the plan?",
    "What was the 2025 cost compared to planned cost?",
    "What was the total actual cost less planned cost in 2025?",
])
def test_cost_comparisons_require_both_issued_measures(site, text):
    result = ask(site, text)
    assert all(n in said(result) for n in ("1,822,500", "2,346,700", "524,200"))


@pytest.mark.parametrize("window", [
    "12 hours later", "in 2 shifts", "2 shifts from now", "two shifts later",
])
def test_future_offset_is_not_an_issued_observation(online, window):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, f"What could block this work pack {window}?", **PACK, turn=turn, use_live_ai=True))
    assert not calls
    assert "move the start by 24 h" in said(ask(client, "What if ACT-5A-100 starts 2 shifts later?"))
    assert "42 h late" in said(ask(client, "What if the tube bundle arrives five days later?", **PACK))


def test_lookback_comparison_uses_the_named_unit(site):
    for question in ("How many hours were spent in 2025 compared to the plan?",
                     "Can I see actual hours versus planned hours in 2025?"):
        reply = ask(site, question)
        assert "6,625" in said(reply) and "8,079" in said(reply) and "$" not in said(reply)
    withheld(ask(site, "What is the planned and actual cost and hours in 2025?"))
    dollars = ask(site, "What was the actual cost minus planned cost for E-5101B in 2025?")
    assert all(text in said(dollars) for text in ("88,000", "196,000", "108,000"))
    assert records(dollars) == {"ACT-2025-04"}


@pytest.mark.parametrize(("question", "answer"), [
    ("How many hours did we plan for 2025?", "6,625"),
    ("How many hours were estimated for 2025?", "6,625"),
    ("How many hours did we budget for 2025?", None),
    ("What were our 2025 estimated hours?", "6,625"),
    ("What was our 2025 labor hours estimate?", "6,625"),
    ("What was our estimated cost in 2025?", "$1,822,500"),
    ("How much did we plan to spend in 2025?", "$1,822,500"),
    ("What did the 2025 turnaround cost?", "$2,346,700"),
    ("How much did we spend in 2025?", "$2,346,700"),
    ("What did ACT-2025-04 cost?", "$196,000"),
    ("How many hours did we plan for E-5101B in 2025?", "320"),
    ("How many hours did we spend on E-5101B in 2025?", "590"),
    ("How many more hours did we need than estimated in 2025?", "1,454"),
    ("What were labor hours over plan in 2025?", "1,454"),
    ("How much did we spend above the estimate in 2025?", "$524,200"),
    ("What was the plan in 2025?", None),
    ("What was the 2025 estimate?", None),
    ("How much did we estimate for 2025?", None),
    ("How much did we exceed the estimate by in 2025?", None),
])
def test_prior_measure_has_a_basis_and_a_unit(site, question, answer):
    reply = ask(site, question)
    if answer is None:
        withheld(reply)
        return
    assert answer in said(reply)
    assert all(t["records"] for t in reply["tables"])
    if "E-5101B" in question or "ACT-2025-04" in question:
        assert records(reply) == {"ACT-2025-04"}
    if not answer.startswith("$"):
        assert "$" not in said(reply)


@pytest.mark.parametrize(("subject", "follow", "answer"), [
    ("What were actual 2025 costs?", "How much did we spend above the estimate?", "$524,200"),
    ("How much did we spend in 2025?", "What did we plan?", "$1,822,500"),
    ("What was our 2025 cost?", "What about planned?", "$1,822,500"),
    ("What was the planned 2025 cost?", "And the actual?", "$2,346,700"),
    ("What did we spend in 2025?", "How far over budget was that?", None),
    ("What were actual 2025 costs?", "What was the budget?", None),
    ("How many hours did we plan in 2025?", "How many did we actually spend?", "8,079"),
    ("What were actual 2025 costs?", "How many hours did we plan?", "6,625"),
    ("What was our planned 2025 cost?", "How long did it take?", None),
    ("What were 2025 hours?", "What about planned?", "6,625"),
])
def test_prior_measure_survives_a_follow_up(online, subject, follow, answer):
    client, calls, provider = online
    provider["proposal"] = {"reads": [{"source": "history", "op": "sum", "measure": "actual_hours"}]}
    earlier = ask(client, subject)
    for live in (False, True):
        calls.clear()
        result = ask(client, follow, turn=earlier["turn"], use_live_ai=live)
        if answer is None:
            withheld(result)
            if "budget" in follow:
                assert "approved budget" in result["limit"] and not calls
        else:
            assert answer in said(result) and records(result) == records(earlier)
            assert len(records(result)) == 20


def test_prior_measure_preserves_the_asset_and_resets_for_a_new_subject(site):
    first = ask(site, "How much did we spend on E-5101B in 2025?")
    assert "$196,000" in said(first)
    plan = ask(site, "What was the estimate?", turn=first["turn"])
    assert "$88,000" in said(plan)
    delta = ask(site, "And the difference?", turn=plan["turn"])
    assert "$108,000" in said(delta)
    for reply in (first, plan, delta):
        assert records(reply) == {"ACT-2025-04"}
    event = ask(site, "What was the total actual cost in 2025?", turn=delta["turn"])
    assert "$2,346,700" in said(event) and len(records(event)) == 20
    scope = ask(site, "What if the budget drops to $19 million?", turn=delta["turn"])
    assert "$19,000,000" in said(scope)


def test_prior_measure_comparison_does_not_drop_the_ranking(site):
    ranking = ask(site, "Show the three biggest 2025 overruns in hours")
    selected = {row[0] for row in ranking["tables"][-1]["rows"]}
    assert len(selected) == 3
    for follow in ("How many hours did we plan for those?",
                   "What was the difference between actual and planned cost for those?"):
        response = ask(site, follow, turn=ranking["turn"])
        assert response["tables"] and all(set(t["records"]) == selected for t in response["tables"])


def test_prior_amount_leads_with_variance_and_keeps_the_same_comparison(site):
    row = ask(site, "What did ACT-2025-04 take?")
    amount = ask(site, "How much did it cost?", turn=row["turn"])
    assert records(amount) == {"ACT-2025-04"} and "$196,000" in said(amount)
    over = ask(site, "How much was that above the estimate?", turn=amount["turn"])
    assert "$108,000" in over["facts"][0]["text"]
    assert "variance" in over["tables"][0]["columns"][-1].lower()
    simple = ask(site, "What was our cost?", turn=over["turn"])
    assert "$196,000" in simple["facts"][0]["text"]
    pair = ask(site, "What were the 2025 planned versus actual hours for E-5101B?")
    follow = ask(site, "What about costs?", turn=pair["turn"])
    assert [t["columns"][-1] for t in follow["tables"]] == ["Total planned cost", "Total actual cost"]
    assert all(set(t["records"]) == {"ACT-2025-04"} for t in follow["tables"])


@pytest.mark.parametrize("question", [
    "What was the cost in 2025 compared to 2028?",
    "How many jobs overran in 2025?",
    "How many tasks exceeded their estimate in 2025?",
    "How much over budget were we at the previous turnaround?",
    "What was the 2025 cost in each contractor team?",
    "How many labor hours did we estimate for the 2025 outage versus 2028?",
])
def test_prior_amounts_require_supported_populations_and_matching_issues(site, question):
    withheld(ask(site, question))


def test_prior_overrun_population_excludes_jobs_at_or_below_plan(site):
    path = ROOT / "data/upstream/unit5a-v2/erp/unit5a-erpnext-projection.json"
    entries = json.loads(path.read_text())["historical_actuals_2025"]
    for unit, field in (("cost", "cost_usd"), ("hours", "hours")):
        expected = {r["actual_id"] for r in entries if r[f"actual_{field}"] > r[f"planned_{field}"]}
        assert 0 < len(expected) < len(entries)
        for wording in ("Which jobs had", "How many jobs had"):
            response = ask(site, f"{wording} {unit} overruns in 2025?")
            assert records(response) == expected
    # The net difference counts all jobs, including the ones below plan.
    event = ask(site, "How much did we overspend in 2025?")
    assert len(records(event)) == 20 and "$524,200" in said(event)


@pytest.mark.parametrize("window", [
    "in 1.5 hours", "in half an hour", "in about 2 shifts", "in 90 minutes",
    "in a quarter of an hour", "in 2½ hours", "in 1/2 hour", "in 1 hour and 15 minutes",
    "in roughly a day", "in another couple of weeks", "within about 3 hrs", "1.5 shifts later",
    "half an hour from now", "in 30 min", "in an hour or so", "in 1.5h",
])
def test_qualified_observations_stop_before_both_providers(online, window):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, "What could block this work pack " + window + "?", **PACK, turn=turn, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("question", [
    "What was their budget?", "How much did they spend over budget?",
    "Were those jobs over their approved funding?", "What was their authorized spend?",
])
def test_prior_funding_follows_the_selected_work(online, question):
    client, calls, _ = online
    earlier = ask(client, "Show the top 3 2025 overruns by cost")
    result = ask(client, question, turn=earlier["turn"], use_live_ai=True)
    withheld(result)
    assert "approved budget" in result["limit"] and not calls


@pytest.mark.parametrize("name", [
    "approved funding", "appropriation", "funding limit", "approved spending cap",
    "authorized budget", "authorised spend",
])
def test_prior_funding_is_unavailable_in_both_modes(online, name):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, f"What was the cost overrun from the {name} in 2025?", use_live_ai=True, turn=turn))
    assert not calls


@pytest.mark.parametrize("live", [False, True])
def test_prior_comparison_and_ranking_use_one_population(online, live):
    client, _, provider = online
    provider["proposal"] = {"reads": [{"source": "candidate"}]}
    first = ask(client, "Show the top 3 2025 overruns by cost")
    ids = {r[0] for r in first["tables"][0]["rows"]}
    assert len(ids) == 3
    result = ask(client, "What was the difference between planned and actual cost for those jobs in 2025?",
                 turn=first["turn"], use_live_ai=live)
    assert all(v in said(result) for v in ("$583,000", "$876,000", "$293,000"))
    assert len(result["tables"]) == 3 and all(set(t["records"]) == ids for t in result["tables"])
    average = ask(client, "What was the average difference between planned and actual cost in 2025?", use_live_ai=live)
    assert "$26,210" in said(average)
    grouped = ask(client, "What was the difference between planned and actual cost by equipment in 2025?", use_live_ai=live)
    assert len(grouped["tables"]) == 3
    assert all(t["columns"][0] == "Equipment" and len(t["rows"]) > 1 for t in grouped["tables"])
    explicit = ask(client, "What was the difference between planned and actual cost for ACT-2025-04?", use_live_ai=live)
    assert "$108,000" in said(explicit) and records(explicit) == {"ACT-2025-04"}
    for extra in ("for WR-5A-0147", "per job", "for ACT-5A-140", "for mandatory work"):
        withheld(ask(client, f"What was the difference between planned and actual cost {extra} in 2025?", use_live_ai=live))


@pytest.mark.parametrize("scope", ["activities", "critical path activities"])
@pytest.mark.parametrize("phrase", [
    "have a late finish scheduled on", "have a late finish planned for", "have a late finish due on",
    "have late finishes on", "finish late as scheduled on",
])
def test_qualified_finish_binds_to_its_shift(site, scope, phrase):
    for shift in (26, 31):
        answer = ask(site, f"Which {scope} {phrase} shift {shift}?")
        direct = ask(site, f"Which {scope} finish late on shift {shift}?")
        assert direct["tables"] == answer["tables"] and direct["facts"] == answer["facts"]


@pytest.mark.parametrize("endpoint", [
    "to return to service", "in returning to service", "before handback", "to go back online",
    "in restarting", "for turnover", "to be ready", "to be handed over",
])
def test_a_late_endpoint_does_not_imply_a_later_start(site, endpoint):
    result = ask(site, f"What if ACT-5A-100 is two shifts late {endpoint}?")
    withheld(result)
    assert "later start" in result["limit"]
    answer = ask(site, "What if ACT-5A-100 starts two shifts late?")
    assert "24 h" in said(answer)


@pytest.mark.parametrize("wording", [
    "I mean two crews of scaffolders", "Change it to two scaffolding crews",
    "Make that two crews of scaffolders", "Change that to a crew of pipefitters",
    "Sorry, I meant two scaffold crews", "Actually, two scaffold crews please",
])
def test_incomplete_crew_change_cannot_become_a_scope_summary(online, wording):
    client, calls, _ = online
    earlier = ask(client, "What if we lose a crew tonight?", use_live_ai=True)
    for _ in range(2):
        earlier = ask(client, wording, turn=earlier["turn"], use_live_ai=True)
        withheld(earlier)
        assert "previous question" in earlier["limit"]
    assert not calls
    assert records(ask(client, "Count the mandatory jobs", turn=earlier["turn"]))


def test_prior_rank_does_not_disappear_when_the_reader_says_jobs(site):
    first = ask(site, "Show the top 3 2025 overruns by cost")
    ids = {r[0] for r in first["tables"][0]["rows"]}
    for follow, amount in (("What did those jobs cost?", "$876,000"),
                           ("What about the estimate?", "$583,000"),
                           ("What was the total planned cost for those jobs?", "$583,000")):
        result = ask(site, follow, turn=first["turn"])
        assert amount in said(result) and records(result) == ids
    # A work request is a different record. There is no confirmed crosswalk.
    withheld(ask(site, "What was the cost of those work requests in 2025?", turn=first["turn"]))


@pytest.mark.parametrize("change", [
    "is delayed by two shifts in returning to service",
    "slips two shifts in handing back the exchanger",
    "is two shifts late in meeting the turnover date",
])
def test_delay_cannot_change_the_requested_endpoint(site, change):
    withheld(ask(site, f"What if ACT-5A-100 {change}?"))
    consequence = ask(site, "Will handback slip if ACT-5A-100 starts two shifts late?")
    assert "24 h" in said(consequence)


@pytest.mark.parametrize("question", [
    "How many hours do we need?", "How much do we need to spend?", "What is the estimated cost?",
    "How many do we need to plan for?", "What are our planned hours?", "How much will we spend?",
    "How many hours do we need for those?", "What is our cost?", "How many hours will we need?",
])
def test_a_present_need_cannot_inherit_a_past_outcome(online, question):
    client, calls, _ = online
    first = ask(client, "What were actual 2025 costs?")
    for live in (False, True):
        result = ask(client, question, turn=first["turn"], use_live_ai=live)
        withheld(result)
        assert "2025" in result["limit"] and "2028" in result["limit"]
    assert not calls


def test_a_past_reference_or_a_named_event_supplies_the_basis(site):
    first = ask(site, "What were actual 2025 costs?")
    for text, amount in (("What was the estimated cost?", "$1,822,500"),
                         ("What is the planned cost for those jobs?", "$1,822,500"),
                         ("How many hours did we need?", "8,079"),
                         ("What is the 2025 planned cost?", "$1,822,500"),
                         ("What about hours?", "8,079")):
        assert amount in said(ask(site, text, turn=first["turn"])), text
    changed = ask(site, "How much capacity is unused?", turn=first["turn"])
    assert "4,804" in said(changed)


@pytest.mark.parametrize("words", [
    "have late finishes that are on", "have a late finish that is scheduled on",
    "have a late finish that is on", "have late finishes that are planned for",
    "finish late on", "have a late finish that is due on",
])
def test_shift_attaches_to_the_action_in_its_clause(site, words):
    for shift in (26, 31):
        for scope in ("activities", "critical path activities"):
            reply = ask(site, f"Which {scope} {words} shift {shift}?")
            expected = ask(site, f"Which {scope} finish late on shift {shift}?")
            assert reply["tables"] == expected["tables"] and reply["facts"] == expected["facts"]


@pytest.mark.parametrize("words", ["by", "before", "after", "up to", "through"])
def test_unresolved_finish_ranges_cannot_return_shift_members(site, words):
    withheld(ask(site, f"Which activities finish late {words} shift 26?"))


@pytest.mark.parametrize("change", [
    "is two shifts late for startup", "is two shifts late for PSSR", "is two shifts late to box up",
    "is late by two shifts for turnover", "is two shifts late on hydrotest",
    "is delayed by two shifts for startup", "slips by two shifts at inspection",
    "is two shifts late", "is late by two shifts", "is two shifts late getting materials",
    "is delayed for PSSR by two shifts", "startup slips by two shifts",
])
def test_a_late_milestone_cannot_price_an_unstated_start(online, change):
    client, _, _ = online
    for live in (False, True):
        result = ask(client, f"What if ACT-5A-100 {change}?", use_live_ai=live)
        withheld(result)
        assert "later start" in result["limit"]


def test_shorthand_and_explicit_changes_have_distinct_premises(site):
    first = ask(site, "What slips if the catalyst dump is two shifts late?")
    withheld(first)
    assert "later start" in first["limit"]
    for text in ("What slips if the catalyst dump starts two shifts late?",
                 "What if ACT-5A-100 starts two shifts later?",
                 "What if the start of ACT-5A-100 is delayed by two shifts?",
                 "If ACT-5A-100 slips two shifts, which activities move?",
                 "Will handback slip if ACT-5A-100 starts two shifts late?"):
        result = ask(site, text)
        assert "move the start by 24 h" in said(result) and "1,979,059.40" in said(result), text
        more = ask(site, "What about three shifts?", turn=result["turn"])
        assert "move the start by 36 h" in said(more)


def test_year_choice_followups_resolve_to_the_two_distinct_issues(site):
    first = ask(site, "What were actual 2025 costs?")
    ask_year = ask(site, "How much do we need to spend?", turn=first["turn"])
    withheld(ask_year)
    assert len(ask_year["follow_ups"]) == 2
    for prompt, answer, count in zip(ask_year["follow_ups"], ("$1,822,500", "$27,975,780"), (20, 200), strict=True):
        result = ask(site, prompt, turn=ask_year["turn"])
        assert answer in said(result) and len(records(result)) == count


def test_issued_finish_qualifier_preserves_the_requested_date(site):
    expected = ask(site, "Which activities finish late on shift 31?")
    for word in ("expected", "shown", "recorded", "set", "listed"):
        result = ask(site, f"Which activities have a late finish {word} on shift 31?")
        assert result["tables"] == expected["tables"]


@pytest.mark.parametrize("question", [
    "Which activities work on shift 20 and finish late on shift 26?",
    "Which activities start on shift 20 and finish late on shift 26?",
    "Which activities work on shift 26 and finish late on shift 26?",
    "Which activities on this shift finish late on shift 26?",
    "Which activities work on shift 20 and finish late on this shift?",
    "Which activities work on this shift and finish late on this shift?",
    "Which tasks work on shift 26 and start on shift 26?",
    "What permits cover tasks on this shift and finish on shift 26?",
])
def test_two_shift_clauses_cannot_drop_the_second_anchor(online, question):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, question, turn=turn, shift=25, use_live_ai=True))
    assert not calls


def test_two_shift_roles_cannot_collapse_in_a_schedule_reader():
    from twin.analyst_query import InvalidRead
    from twin.analyst_selection import finish_comparison, schedule_point
    for point in ("this shift", "shift 26"):
        for another in ("this shift", "shift 20", "shift 26"):
            text = f"which activities work on {point} and finish late on {another}?"
            with pytest.raises(InvalidRead):
                finish_comparison(text)
            with pytest.raises(InvalidRead):
                schedule_point(text, 25)
    assert schedule_point("which activities have late finishes that are on shift 26?", 25) == ("finish", 26)
    assert schedule_point("which activities work on this shift and finish late?", 25) == ("shift", 25)


@pytest.mark.parametrize("follow", [
    "Which of those jobs finished late?", "Which of those jobs slipped?",
    "Which of those jobs were completed on time?", "How many of those were delayed?",
    "Which of them were early?", "Which of those activities were on time?",
    "When did those jobs start?", "How many days did they take?",
])
def test_a_prior_population_cannot_supply_a_missing_finish(online, follow):
    client, calls, _ = online
    ranking = ask(client, "Show the top 3 2025 overruns by cost")
    for live in (False, True):
        answer = ask(client, follow, turn=ranking["turn"], use_live_ai=live)
        withheld(answer)
        assert "2025" in answer["limit"] and "lateness" in answer["limit"]
    assert not calls


@pytest.mark.parametrize("qualifier", [
    "had emergency callouts", "were urgent", "had welding", "required testing", "were high risk",
    "had unplanned shutdowns", "were cancelled", "were completed", "had rework", "were stopped",
    "involved subcontractors", "required cranes", "had quality issues", "were paid in euros",
    "had cost underruns", "ran into difficulties",
])
def test_history_qualifiers_need_a_field_and_an_operation(online, qualifier):
    client, _, provider = online
    provider["proposal"] = {"reads": [{"source": "history"}]}
    ranking = ask(client, "Show the top 3 2025 overruns by cost")
    for live in (False, True):
        withheld(ask(client, f"Which of those jobs {qualifier}?", turn=ranking["turn"], use_live_ai=live))
        withheld(ask(client, f"Which 2025 jobs {qualifier}?", use_live_ai=live))


@pytest.mark.parametrize("question", [
    "How much overtime did those crews work?", "What did those crews do?",
    "Which of those jobs required scaffolding?", "How many of those had permits?",
    "How much was that in euros?", "What was their cost in euros?",
    "What was the 2025 cost in euros?", "Which of those jobs involved materials?",
])
def test_history_reference_cannot_switch_to_a_current_brief(site, question):
    rank = ask(site, "Show the top 3 2025 overruns by cost")
    withheld(ask(site, question, turn=rank["turn"]))


def test_prior_group_keeps_a_supported_measure_after_a_reference(site):
    first = ask(site, "Show the top 3 2025 overruns by cost")
    ids = {r[0] for r in first["tables"][0]["rows"]}
    for text, expected in (("What were their estimated costs?", "$583,000"),
                           ("How much did they actually cost?", "$876,000"),
                           ("How many more hours did they need than estimated?", "775")):
        ask_again = ask(site, text, turn=first["turn"])
        assert expected in said(ask_again) and records(ask_again) == ids
    assert len(records(ask(site, "Count mandatory work requests", turn=first["turn"]))) == 87


@pytest.mark.parametrize("text", [
    "Which 2025 jobs share a crane?", "What was the LPO in 2025?",
    "How much overtime did the crews work in 2025?", "How much did we lose in production in the last turnaround?",
    "Which permits were needed in the 2025 turnaround?", "What were the staffing shortfalls in 2025?",
    "What is the schedule for the prior event?", "What was the discovery P80 in 2025?",
])
def test_history_period_precedes_any_current_topic(online, text):
    client, _, _ = online
    for turn in ("", None):
        for live in (False, True):
            withheld(ask(client, text, **PACK, shift=25, turn=turn, use_live_ai=live))


def test_last_opening_cost_does_not_turn_into_a_labor_lesson(site):
    for text, amount in (("What was the cost of the last opening for E-5101B?", "$196,000"),
                         ("What was the planned cost in the prior opening for E-5101B?", "$88,000"),
                         ("What did the last opening cost?", "$196,000")):
        result = ask(site, text, **PACK)
        assert amount in said(result) and records(result) == {"ACT-2025-04"}
    withheld(ask(site, "What was the cost of the last opening?"))
    assert "590 labor hours" in said(ask(site, "What were the last opening hours for E-5101B?"))


def test_unavailable_prior_comparison_cannot_default_to_a_net_total(site):
    first = ask(site, "Show the top 3 2025 overruns by cost")
    for q in ("Which of them were below estimate?", "Which of them were under plan?",
              "How many of those were over plan?", "Which of them exceeded the estimate?"):
        withheld(ask(site, q, turn=first["turn"]))
    withheld(ask(site, "What did that cost in 2025?"))
    cross_cycle = ask(site, "Compare the last three turnarounds for recurring failures")
    assert "one turnaround" in cross_cycle["limit"] and "three cycles" in cross_cycle["limit"]
    assert not cross_cycle["tables"]


def test_prior_record_explanation_and_cost_stay_distinct(site):
    for turn in ("", None):
        prior = ask(site, "What does ACT-2025-04 mean for E-5101B?", **PACK, turn=turn)
        assert "590" in said(prior) and "ACT-2025-04" in said(prior)
        withheld(ask(site, "What does ACT-2025-04 mean for E-5101C?", **PACK, turn=turn))
        withheld(ask(site, "What changed since pre-2025?", **PACK, turn=turn))
    price = ask(site, "What did ACT-2025-04 cost?", **PACK)
    assert "$196,000" in said(price) and records(price) == {"ACT-2025-04"}


@pytest.mark.parametrize("question", [
    "How many hours were approved in 2025?", "How many hours were approved for E-5101B in 2025?",
    "What was approved in 2025?", "What was the approved labor in 2025?",
    "How many hours were authorized for E-5101B in 2025?",
])
def test_actuals_are_not_an_approved_amount(online, question):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, question, turn=turn, use_live_ai=True))
    assert not calls


def test_a_rank_does_not_supply_approval(site):
    prior = ask(site, "Show the top 3 2025 overruns by cost")
    for q in ("Which of them were approved?", "How many hours were approved for those jobs?",
              "How many hours were approved?"):
        withheld(ask(site, q, turn=prior["turn"]))


@pytest.mark.parametrize("question", [
    "If ACT-5A-100 starts two shifts late, does it delay handback?",
    "Which tasks use E-5101B and what permits do they need?",
])
def test_an_antecedent_in_the_same_question_takes_priority_after_history(site, question):
    prior = ask(site, "Show the top 3 2025 overruns by cost")
    expected = ask(site, question)
    assert expected["tables"] and "2025" not in expected["limit"]
    result = ask(site, question, turn=prior["turn"])
    assert result["tables"] == expected["tables"] and result["facts"] == expected["facts"]
    withheld(ask(site, "How much overtime did those crews work?", turn=prior["turn"]))


@pytest.mark.parametrize("phrase", [
    "from shift 26 on", "as of shift 26", "since shift 26", "beyond shift 26", "past shift 26",
    "on or after shift 26", "on shift 26 or later", "through shift 26",
])
def test_finish_ranges_are_rejected_before_the_reader(online, phrase):
    client, calls, _ = online
    for turn in ("", None):
        withheld(ask(client, f"Which activities finish late {phrase}?", turn=turn, shift=25, use_live_ai=True))
    assert not calls


@pytest.mark.parametrize("scope", ["activities", "critical path tasks"])
@pytest.mark.parametrize("description", [
    "with late finishes", "with a late finish", "that finish late", "that finish behind schedule",
    "that have late finishes",
])
def test_a_late_finish_can_qualify_the_activity_instead_of_the_date(site, scope, description):
    for predicate, reference, number in (
        ("are on", "work on", 26), ("are scheduled for", "work on", 26),
        ("start on", "start on", 23), ("finish on", "finish on", 31),
        ("end on", "finish on", 26), ("are due to finish on", "finish on", 31),
    ):
        result = ask(site, f"Which {scope} {description} {predicate} shift {number}?")
        direct = ask(site, f"Which {scope} {reference} shift {number} and finish late?")
        if predicate == "end on":
            assert "No matching" in said(direct)
        else:
            assert "ACT-5A-110" in records(direct)
        assert result["tables"] == direct["tables"] and result["facts"] == direct["facts"]


def test_single_date_cannot_select_between_two_actions(site):
    for phrase in ("finish late or end on", "with late finishes start or finish on", "work or finish on"):
        withheld(ask(site, f"Which tasks {phrase} shift 26?"))


def test_relative_windows_and_previous_funding_stay_local_on_both_routes(online):
    client, calls, _ = online
    for turn in (None, ""):
        for when in ("within the hour", "an hour or so from now", "by the end of this day",
                     "in the coming hour", "half an hour or so later", "within this week",
                     "by end of day", "by close of business", "at the top of the hour", "in another hour"):
            withheld(ask(client, f"What could block this work pack {when}?", **PACK, turn=turn, use_live_ai=True))
        for when in ("last time", "last cycle", "in the previous cycle", "on the last shutdown"):
            withheld(ask(client, f"How much did we go over budget {when}?", **PACK, turn=turn, use_live_ai=True))
    assert not calls


def test_job_pronouns_reuse_one_issued_record_even_with_a_year(site):
    prior = ask(site, "What did ACT-2025-04 take?")
    for question, amount in (("What did that job cost?", "$196,000"), ("What did it cost in 2025?", "$196,000"),
                             ("How about its estimated cost?", "$88,000"), ("What were its actual hours?", "590"),
                             ("What did it cost?", "$196,000"), ("What did that activity cost?", "$196,000")):
        result = ask(site, question, turn=prior["turn"])
        assert records(result) == {"ACT-2025-04"} and amount in said(result), question
    fresh = ask(site, "What was the actual cost in 2025?", turn=prior["turn"])
    assert len(records(fresh)) == 20 and "$2,346,700" in said(fresh)
    many = ask(site, "Show the top 3 2025 overruns by cost")
    withheld(ask(site, "What did that job cost?", turn=many["turn"]))


def test_extremes_use_the_whole_selected_population_but_never_its_sum(site):
    prior = ask(site, "Show the top 3 2025 overruns by cost")
    subset = {r[0] for r in prior["tables"][0]["rows"]}
    for adjective, statistic, full, part in (("lowest", "Minimum", "$33,100", "$196,000"),
                                            ("minimum", "Minimum", "$33,100", "$196,000"),
                                            ("highest", "Maximum", "$412,000", "$412,000"),
                                            ("maximum", "Maximum", "$412,000", "$412,000"),
                                            ("average", "Average", "$117,335", "$292,000")):
        query = f"What was the {adjective} actual cost"
        event = ask(site, query + " in 2025?")
        assert len(records(event)) == 20 and statistic in said(event) and full in said(event), adjective
        for suffix in (" for those jobs?", "?"):
            group = ask(site, query + suffix, turn=prior["turn"])
            assert records(group) == subset and statistic in said(group) and part in said(group), adjective
    rank = ask(site, "Show the lowest 2 actual costs in 2025")
    assert [r[0] for r in rank["tables"][0]["rows"]] == ["ACT-2025-17", "ACT-2025-16"]
    withheld(ask(site, "What were the lowest and highest actual costs in 2025?"))


def test_signed_history_respects_operand_order_units_and_rank(site):
    prior = ask(site, "Show the top 3 2025 overruns by cost")
    for unit, amount in (("cost", "$524,200"), ("hours", "1,454")):
        for left, right, sign in (("planned", "actual", "-"), ("actual", "planned", "")):
            result = ask(site, f"What was {left} {unit} minus {right} {unit} in 2025?")
            assert len(result["tables"]) == 1 and len(records(result)) == 20
            assert sign + amount in said(result) and (("-" + amount) in said(result)) == bool(sign)
    result = ask(site, "What was planned cost minus actual cost for those jobs?", turn=prior["turn"])
    assert len(records(result)) == 3 and "-$293,000" in said(result)
    inverse = ask(site, "What was actual cost minus planned cost for those jobs?", turn=result["turn"])
    assert records(inverse) == records(result) and "$293,000" in said(inverse) and "-$" not in said(inverse)
    withheld(ask(site, "What was planned cost minus actual hours in 2025?"))


def test_spending_on_labor_is_not_hours_and_hours_spent_are_not_money(online):
    client, calls, _ = online
    for question in ("How much did we spend on labor in 2025?", "How much was spent on labour in 2025?",
                     "What was our 2025 labor spending?", "How much did we spend on effort last time?",
                     "How much did we spend on labor hours in 2025?"):
        for turn in (None, ""):
            withheld(ask(client, question, use_live_ai=True, turn=turn))
    assert not calls
    for text in ("How many labor hours did we spend in 2025?", "What were the actual hours spent in 2025?"):
        assert "8,079" in said(ask(client, text))


def test_modified_finish_description_leaves_work_on_the_requested_shift(site):
    for scope in ("activities", "critical path activities"):
        expected = ask(site, f"Which {scope} work on shift 26 and finish late?")
        assert len(records(expected)) == (4 if scope == "activities" else 1)
        for attribute in (" with scheduled late finishes", ", with late finishes,", " with a recorded late finish",
                          " that have scheduled late finishes", ", which finish late,"):
            result = ask(site, f"Which {scope}{attribute} are on shift 26?")
            assert result["tables"] == expected["tables"], attribute
        finish = ask(site, f"Which {scope} have late finishes that are on shift 26?")
        assert "No matching" in said(finish)


def test_issued_activity_title_can_introduce_its_own_pronoun_after_history(site):
    earlier = ask(site, "Show the top 3 2025 overruns by cost")
    for q in ("If the catalyst dump starts two shifts late, what does it change?",
              "If catalyst dump starts 2 shifts late, does it move handback?",
              "If the catalyst dump starts two shifts late, what happens to handback?"):
        fresh = ask(site, q)
        assert "ACT-5A-100" in said(fresh) and "58" in said(fresh)
        result = ask(site, q, turn=earlier["turn"])
        assert result["facts"] == fresh["facts"] and result["tables"] == fresh["tables"]
    withheld(ask(site, "If it starts two shifts late, what does it change?", turn=earlier["turn"]))


def test_incomplete_staffing_changes_remain_corrections_across_modifiers(online):
    client, calls, _ = online
    refused = ask(client, "What if we lose a crew tonight?")
    for text in ("I meant two scaffold crews for both rotations", "Change it to two crews from scaffolding",
                 "Two scaffolding crews on both rotations please", "Actually I meant the two scaffold crews on site",
                 "Two crews from the scaffolding trade", "Make it two scaffold crews for the whole event"):
        response = ask(client, text, turn=refused["turn"], use_live_ai=True)
        withheld(response)
        assert "trial" in response["limit"]
    assert not calls
    fresh = "Show the shared scaffolding setups"
    assert ask(client, fresh, turn=refused["turn"])["facts"] == ask(client, fresh)["facts"]


def test_delay_command_and_named_cause_choose_the_same_activity(site):
    example = ask(site, "What if ACT-5A-100 starts two shifts late?")
    assert "ACT-5A-100" in said(example)
    for q in ("Delay the catalyst dump by 2 shifts", "Delay catalyst dump by two shifts",
              "If we postpone the catalyst dump by 2 shifts, what happens to handback?",
              "What if we delay the start of the catalyst dump by two shifts?"):
        trial = ask(site, q)
        assert trial["facts"] == example["facts"] and trial["tables"] == example["tables"], q


def test_job_extreme_names_the_row_and_preserves_it_in_followups(site):
    for question, key, amount in (
        ("What job had the highest actual cost in 2025?", "ACT-2025-02", "$412,000"),
        ("Show the 2025 job with the highest actual cost", "ACT-2025-02", "$412,000"),
        ("Which 2025 job had the lowest actual cost?", "ACT-2025-17", "$33,100"),
    ):
        job = ask(site, question)
        assert key in job["facts"][0]["text"] and amount in said(job)
        follow = ask(site, "How much did the job cost?", turn=job["turn"])
        assert records(follow) == {key} and amount in said(follow)
    first = ask(site, "What did ACT-2025-04 take?")
    assert records(ask(site, "How much did the job cost?", turn=first["turn"])) == {"ACT-2025-04"}


def test_regroup_a_lookback_without_widening_the_selection_or_switching_measures(site):
    ranked = ask(site, "Show the top 3 2025 overruns by cost")
    subset = {row[0] for row in ranked["tables"][0]["rows"]}
    for question in ("What about by cause?", "How about by tag?", "By cause instead?"):
        grouped = ask(site, question, turn=ranked["turn"])
        assert records(grouped) == subset and "$293,000" in said(grouped), question
    mean = ask(site, "What was the average planned cost for those jobs?", turn=ranked["turn"])
    again = ask(site, "What about by cause?", turn=mean["turn"])
    assert records(again) == subset and "Average planned cost" in said(again)


def test_possessive_finish_date_has_its_own_subject(site):
    for scope in ("activities", "critical path activities"):
        for shift in (26, 31):
            direct = ask(site, f"Which {scope} finish late on shift {shift}?")
            for mark in ("'", "’"):
                question = f"Which {scope}{mark} late finishes are on shift {shift}?"
                dates = ask(site, question)
                assert dates["tables"] == direct["tables"] and dates["facts"] == direct["facts"], question


def test_relative_time_suffixes_cannot_reuse_the_current_observation(online):
    client, calls, _ = online
    for window in ("an hour out", "an hour down the line", "two hours down the road", "a day or so away"):
        for turn in (None, ""):
            withheld(ask(client, f"What could block this work pack {window}?", **PACK, turn=turn, use_live_ai=True))
    assert not calls


def test_a_directional_comparison_and_an_absolute_budget_trial_are_distinct(site):
    comparison = ask(site, "How much less was the actual cost than planned in 2025?")
    assert all(m in said(comparison) for m in ("$1,822,500", "$2,346,700", "$524,200"))
    assert "actual minus planned" in comparison["facts"][0]["text"]
    assert "$2,346,700 minus $1,822,500" in said(comparison)
    ask_budget = ask(site, "What if the previous budget drops to $19 million?", turn=comparison["turn"])
    assert "2025" not in ask_budget["limit"] and "$19,000,000" in said(ask_budget)
    withheld(ask(site, "How much did we go over budget?"))
    withheld(ask(site, "How much over budget were we last time?"))


def test_independent_grouping_after_a_failed_crew_change(site):
    refused = ask(site, "What if we lose a crew tonight?")
    for new in ("Hours by trade", "Scaffold setups", "What are the shared scaffolding setups?"):
        answer = ask(site, new, turn=refused["turn"])
        fresh = ask(site, new)
        assert fresh["tables"] and answer["tables"] == fresh["tables"] and answer["facts"] == fresh["facts"], new
    # Setups have no working calendar. A request for just one shift cannot use every setup.
    for turn in ("", refused["turn"]):
        answer = ask(site, "Scaffold setups on shift 26", turn=turn)
        withheld(answer)
        assert "trial" not in answer["limit"]


def test_time_units_on_pack_blockers_need_a_dated_issue(online):
    client, calls, _ = online
    for expression in ("two hours into the shift", "30 minutes from the cutoff", "in 30m",
                       "in the near future", "within one working day"):
        for turn in ("", None):
            withheld(ask(client, f"What could block this work pack {expression}?", **PACK,
                         turn=turn, use_live_ai=True))
    assert not calls


def test_single_job_pronouns_and_subsets_have_stable_antecedents(site):
    job = ask(site, "What did ACT-2025-04 take?")
    for pronoun in ("this job", "the same job", "that same job"):
        answer = ask(site, f"What did {pronoun} cost?", turn=job["turn"])
        assert records(answer) == {"ACT-2025-04"} and "$196,000" in said(answer)
    ranked = ask(site, "Show the top 3 2025 overruns by cost")
    low = ask(site, "What was the lowest actual cost among those jobs?", turn=ranked["turn"])
    assert len(records(low)) == 3 and "$196,000" in said(low)
    q = "Would it change handback if the catalyst dump starts 2 shifts late?"
    assert ask(site, q, turn=ranked["turn"])["facts"] == ask(site, q)["facts"]


def test_smallest_overrun_excludes_jobs_that_came_in_under_the_estimate(site):
    for unit, value in (("cost", "$4,600"), ("hours", "15")):
        amount = ask(site, f"What was the smallest overrun in {unit} in 2025?")
        assert len(records(amount)) == 15 and amount["tables"][0]["rows"][0][-1] == value
    net = ask(site, "What was the cost overrun in 2025?")
    assert len(records(net)) == 20 and "$524,200" in said(net)


@pytest.mark.parametrize("question,key,shifts", [
    ("When does the activity ACT-5A-100 start?", "ACT-5A-100", range(8, 23)),
    ("Which shift does the task ACT-5A-210 work?", "ACT-5A-210", [24, 26, 28]),
    ("When is ACT-5A-210 scheduled to finish?", "ACT-5A-210", [24, 26, 28]),
    ("What are the working shifts for ACT-5A-210?", "ACT-5A-210", [24, 26, 28]),
])
def test_explicit_subject_gets_issued_working_shifts_even_after_a_lookback(site, question, key, shifts):
    previous = ask(site, "What was the actual cost in 2025?", **PACK)
    for turn in (previous["turn"], ""):
        answer = ask(site, question, **PACK, turn=turn)
        assert "2025" not in answer["limit"] and key in answer["facts"][0]["text"]
        assert records(answer) == {key}
        assert ", ".join(map(str, shifts)) in answer["tables"][0]["rows"][0]
    withheld(ask(site, "When did ACT-5A-210 actually start?", **PACK, turn=previous["turn"]))


def test_explicit_subject_can_change_to_another_record_or_an_entire_event(site):
    job = ask(site, "What did the job ACT-2025-04 cost?")
    assert records(job) == {"ACT-2025-04"} and "$196,000" in said(job)
    repeat = ask(site, "What did it cost in 2025?", turn=job["turn"])
    assert records(repeat) == records(job)
    changed = ask(site, "What did the activity ACT-2025-02 cost?", turn=job["turn"])
    assert records(changed) == {"ACT-2025-02"} and "$412,000" in said(changed)
    for turn in ("", job["turn"]):
        assert len(records(ask(site, "Show me the job list for 2025", turn=turn))) == 20


@pytest.mark.parametrize("question,name,cost,difference", [
    ("How much under budget is the mandatory-only option?", "Mandatory only", "$15,932,660", "$6,067,340"),
    ("Was the original option over budget?", "Original", "$21,965,120", "$34,880"),
    ("What is the total cost of the original option?", "Original", "$21,965,120", "$34,880"),
    ("How much under budget is Leave space open?", "Leave space open", "$20,777,520", "$1,222,480"),
    ("How much over budget is the refill option?", "Refill to budget", "$21,970,820", "$29,180"),
    ("Is the keep review items option over budget?", "Keep review items", "$21,246,220", "$753,780"),
    ("How much under budget is the selected option?", "Leave space open", "$20,777,520", "$1,222,480"),
])
def test_explicit_subject_controls_the_estimate_and_issued_budget_difference(site, question, name, cost, difference):
    previous = ask(site, "What was the actual cost in 2025?", **PACK)
    for turn in ("", previous["turn"]):
        answer = ask(site, question, **PACK, turn=turn)
        assert "2025" not in answer["limit"]
        assert all(word in answer["facts"][0]["text"] for word in (name, cost, difference + " under", "$22,000,000"))
        assert len(answer["tables"][0]["rows"]) == 1


def test_explicit_subject_never_substitutes_the_selection_or_a_historical_job_cost(online):
    client, calls, provider = online
    for q in ("How much under budget is the mandatory-only option?", "Was the original option over budget?"):
        withheld(ask(client, q, turn=None, use_live_ai=True, **PACK))
    for turn in ("", None):
        withheld(ask(client, "Did we exceed the previous budget, and if so by how much?", turn=turn, use_live_ai=True))
    assert not calls


def test_explicit_subject_keeps_working_shifts_distinct_from_finish_dates(site):
    expected = records(ask(site, "Which activities with late finishes are on shift 26?"))
    assert len(expected) == 4
    question = "Which of the trades' activities with late finishes are on shift 26?"
    assert records(ask(site, question)) == expected
    dates = ask(site, "Which activities' late finishes are on shift 26?")
    assert "0 of 26 scheduled activities" in said(dates) and "Finish = 26" in said(dates)


def test_explicit_subject_legacy_brief_only_prices_its_selected_case(site):
    for turn in (None, ""):
        selected = ask(site, "How much under budget is the selected option?", turn=turn, scenario="protect")
        assert "$753,780 under" in selected["facts"][0]["text"]
        answer = ask(site, "How much under budget is the mandatory-only option?", turn=turn, scenario="mandatory")
        assert "$6,067,340 under" in answer["facts"][0]["text"]
        withheld(ask(site, "What does the winter option cost?", turn=turn))
    assert "$1,222,480 under" in said(ask(site, "How much over budget are we?"))
    previous = ask(site, "What did we spend in 2025?")
    withheld(ask(site, "How much budget is left?", turn=previous["turn"]))
    withheld(ask(site, "What did it cost in 2028?", turn=previous["turn"]))
    assert "$19,000,000" in said(ask(site, "If the previous budget drops to $19 million, what changes?"))


def test_explicit_subject_carries_to_delay_dependencies_and_crews_only_while_selected(site):
    for key in ("ACT-5A-100", "ACT-5A-210"):
        answer = ask(site, f"When does {key} start?")
        for follow in ("Which crews are assigned to it?", "What if it starts two shifts late?",
                       "Which tasks depend on it?"):
            direct = ask(site, follow.replace(" it", f" {key}"))
            reply = ask(site, follow, turn=answer["turn"])
            assert direct["facts"] and reply["facts"] == direct["facts"], (key, follow)
            assert reply["tables"] == direct["tables"], (key, follow)
    withheld(ask(site, "Which crews are assigned to it?"))
    ask(site, "Which crews are assigned to it?", turn=answer["turn"], status=409, **PACK)


def test_a_prior_plan_keeps_its_event_until_the_user_names_a_scope_option(site):
    event = ask(site, "What was the actual cost in 2025?")
    job = ask(site, "What did the job ACT-2025-04 cost?")
    for q in ("How much did the original plan cost?", "What did the original plan cost?",
              "How much did this plan cost?", "What was the cost of the original plan?"):
        for first, amount in ((event, "$1,822,500"), (job, "$88,000")):
            response = ask(site, q, turn=first["turn"])
            assert amount in said(response) and records(response) == records(first), q
    withheld(ask(site, "What did the current plan cost?", turn=event["turn"]))
    named = ask(site, "What did the Original option cost?", turn=event["turn"])
    assert "$21,965,120" in said(named)
    trial = ask(site, "What changes if the budget drops to $19 million?", turn=event["turn"])
    assert "$19,000,000" in said(trial) and "2025" not in trial["limit"]


def test_priced_case_shows_omitted_repairs_and_keeps_the_selected_trial_distinct(site):
    for label in ("Original", "Mandatory only", "Leave space open", "Refill to budget", "Keep review items"):
        response = ask(site, f"How much under budget is the {label} option?")
        table = response["tables"][0]
        omitted = label != "Keep review items"
        assert table["rows"][0][table["columns"].index("Repairs omitted")] == ("TR-510-03" if omitted else "None")
        assert ("TR-510-03" in str(response["facts"])) == omitted
    for turn in ("", None):
        for q in ("How much budget is left?", "How much over budget are we?", "Is this plan over budget?"):
            response = ask(site, q, turn=turn)
            assert all(word in response["facts"][0]["text"] for word in
                       ("Leave space open", "scenario", "$1,222,480", "Original", "$34,880")), q


def test_issued_activity_dates_show_the_baseline_and_current_finish_separately(site):
    result = ask(site, "When is ACT-5A-130 scheduled to finish?")
    table = result["tables"][0]
    assert records(result) == {"ACT-5A-130"}
    assert "1 shift later" in result["facts"][0]["text"]
    row = dict(zip(table["columns"], table["rows"][0], strict=True))
    assert row["Baseline shifts"] == "11–18" and row["Current shifts"] == "11–19"
    assert row["Finish change (shifts)"] == "+1"
    same = ask(site, "Which shifts does ACT-5A-210 work?")
    assert "unchanged" in same["facts"][0]["text"]
    assert "24, 26, 28" in same["tables"][0]["rows"][0]


def test_an_estimate_cannot_answer_a_budget_approval_request(online):
    client, calls, _ = online
    for turn in ("", None):
        for q in ("Which budget is approved?", "What is the approved budget for 2028?"):
            answer = ask(client, q, turn=turn, use_live_ai=True)
            withheld(answer)
            if turn == "":
                assert "Finance" in answer["limit"] and "2025" not in answer["limit"]
    assert not calls


def test_followup_pack_offsets_need_a_new_issue(online):
    client, calls, _ = online
    for when in ("two shifts from the cutoff", "a shift after the issue date", "in the future",
                 "two shifts from now", "one shift past the cutoff", "after the cutoff"):
        for turn in (None, ""):
            withheld(ask(client, f"What could block this work pack {when}?", turn=turn, use_live_ai=True, **PACK))
    assert not calls


def test_followup_actual_spend_cannot_use_any_2028_estimate(online):
    client, calls, _ = online
    for text in ("What did we spend on the Original option?", "What did we spend on the winter option?",
                 "How much have we spent on Keep review items?", "What did we pay for the selected plan?",
                 "Actual expenditure on the hold option?", "What is the actual cost of the original option?"):
        for turn in (None, ""):
            withheld(ask(client, text, turn=turn, use_live_ai=True, **PACK))
    assert not calls


def test_followup_scope_choices_belong_to_the_event_and_the_trial(site):
    event = ask(site, "What was the actual cost in 2025?")
    for q in ("What is the cost of the original plan?", "How much does the original plan cost?"):
        unclear = ask(site, q, turn=event["turn"])
        withheld(unclear)
        assert "2025" in unclear["limit"] and "2028" in unclear["limit"]
    for q, cost in (("What changes if the budget drops to $19 million?", "$18,980,360"),
                    ("What is the cost of the Original option?", "$21,965,120"),
                    ("What is the cost of the Mandatory only option?", "$15,932,660")):
        candidate = ask(site, q)
        for ref in ("this option", "that plan", "this scenario"):
            repeat = ask(site, f"What is the cost of {ref}?", turn=candidate["turn"])
            assert cost in repeat["facts"][0]["text"] and repeat["tables"] == candidate["tables"]
            selected = ask(site, "What is the cost of the selected option?", turn=repeat["turn"])
            assert "$20,777,520" in selected["facts"][0]["text"]


def test_followup_group_change_preserves_all_amounts_and_the_ranked_population(site):
    ranked = ask(site, "Show the top 3 2025 overruns by cost")
    for dimension in ("equipment", "asset", "tag", "cause", "class"):
        grouped = ask(site, f"What about by {dimension}?", turn=ranked["turn"])
        assert records(grouped) == {"ACT-2025-09", "ACT-2025-04", "ACT-2025-02"}
        assert "$293,000" in grouped["facts"][0]["text"]
        assert "$876,000 minus $583,000" in grouped["tables"][0]["basis"]
    ten = ask(site, "Show the top 10 2025 overruns by cost")
    regrouped = ask(site, "What about by cause?", turn=ten["turn"])
    assert len(regrouped["tables"][0]["rows"]) == 10
    first = ask(site, "What was the difference between planned and actual cost in 2025?")
    for dimension in ("cause", "equipment", "type"):
        first = ask(site, f"What about by {dimension}?", turn=first["turn"])
        assert len(first["tables"]) == 3
        assert all(amount in said(first) for amount in ("$1,822,500", "$2,346,700", "$524,200"))
        assert all(set(t["records"]) == records(first) for t in first["tables"])


def test_followup_count_jobs_at_an_extreme_is_not_an_amount(site):
    high = ask(site, "How many 2025 jobs had the highest actual cost?")
    assert records(high) == {"ACT-2025-02"} and high["tables"][-1]["rows"][0][-1] == "1"
    assert "$412,000" in said(high)
    same = ask(site, "What was their planned cost?", turn=high["turn"])
    assert records(same) == records(high)
    assert "$412,000" in said(ask(site, "What was the highest actual cost in 2025?"))


def test_followup_whole_jobs_are_not_equipment_charges(site):
    for question in ("How much of the cost was for equipment in 2025?", "What did equipment cost in 2025?",
                     "How much did we spend on equipment in 2025?"):
        withheld(ask(site, question))
    assert "$2,346,700" in said(ask(site, "What was the 2025 actual cost by equipment?"))


def test_followup_working_day_is_distinct_from_the_finish_after_a_qualifier(site):
    worked = ask(site, "Which activities with late finishes on the critical path are on shift 26?")
    assert records(worked) == {"ACT-5A-110"}
    all_late = ask(site, "Which activities with late finishes are on shift 26?")
    assert records(all_late) == {"ACT-5A-110", "ACT-5A-140", "ACT-5A-180", "ACT-5A-200"}
    finished = ask(site, "Which critical activities have late finishes on shift 26?")
    assert not finished['tables'] and 'No matching records' in said(finished)


def test_followup_delay_commands_distinguish_subject_from_consequence(site):
    first = ask(site, "What was the actual cost in 2025?")
    for question in ("Delay the catalyst dump by 2 shifts, does it change handback?",
                     "Delay the catalyst dump by 2 shifts, will it move handback?"):
        trial = ask(site, question, turn=first["turn"])
        direct = ask(site, question)
        assert "58" in said(direct) and direct["facts"] == trial["facts"]
    withheld(ask(site, "Delay it by 2 shifts, does it change handback?", turn=first["turn"]))


def test_followup_permit_lookup_inherits_one_issued_activity(online):
    client, calls, provider = online
    provider["proposal"] = {"reads": [{"source": "candidate"}]}
    direct = ask(client, "Which permits cover ACT-5A-100?")
    assert records(direct) == {"LOTO-5A-ENV02", "PTW-5A-004"}
    for starter in ("When does ACT-5A-100 start?", "What if ACT-5A-100 starts two shifts late?"):
        first = ask(client, starter)
        for q in ("Which permits cover that activity?", "Which permits cover it?", "Which permits cover this task?"):
            follow = ask(client, q, turn=first["turn"], use_live_ai=True)
            assert follow["tables"] == direct["tables"] and follow["facts"] == direct["facts"]
            assert all("ACT-5A-100" not in str(payload).upper() for _, payload in calls)
            withheld(ask(client, q))


def test_followup_calendar_accepts_trailing_prepositions_and_gives_one_warning(online):
    client, calls, provider = online
    provider["proposal"] = {
        "action": "execute", "route": "tool", "tool_name": "timing", "tool_args": {"activity": "ACT-5A-210"},
    }
    for q in ("What shifts does ACT-5A-210 work on?", "Which shifts is ACT-5A-210 working during?",
              "What shifts does ACT-5A-210 work?"):
        result = ask(client, q, use_live_ai=True)
        assert "24, 26, 28" in result["tables"][0]["rows"][0]
        assert result["limit"].lower().count("progress") == 1
    assert "exact working shifts" in provider["system_prompt"]


def test_followup_counted_crew_corrections_are_not_setup_or_roster_queries(site):
    first = ask(site, "What if we lose a crew tonight?")
    for question in ("Two crews for the scaffold setups", "Two scaffold setup crews on both rotations",
                     "Two scaffold groups of three crews", "2 crews for scaffold setups on shift 25"):
        withheld(ask(site, question, turn=first["turn"]))


def test_followup_named_scope_repairs_are_not_cuts_relative_to_original(site):
    for name in ("Original", "Mandatory only", "Leave space open", "Refill to budget", "Keep review items"):
        first = ask(site, f"What is the cost of the {name} option?")
        for text, turn in ((f"Which temporary repairs does {name} omit?", ""),
                           (f"How many repairs are omitted by the {name} option?", ""),
                           ("Which repairs does that option omit?", first["turn"])):
            answer = ask(site, text, turn=turn)
            assert name in answer["facts"][0]["text"]
            if name == "Keep review items":
                assert "TR-510-" not in said(answer) and "0" in answer["facts"][0]["text"]
            else:
                assert records(answer) == {"TR-510-03"} and "WR-5A-0016" in said(answer)
    for turn in (None, ""):
        withheld(ask(site, "Which temporary repairs does the winter option omit?", turn=turn))
    withheld(ask(site, "Which temporary repairs does Keep review items omit?", turn=None))


def test_followup_short_option_references_never_change_the_reference_list(site):
    for q, cost in (("What changes if the budget drops to $19 million?", "$18,980,360"),
                    ("What is the cost of the Original option?", "$21,965,120")):
        first = ask(site, q)
        for text in ("What does it cost?", "What is its cost?", "How much would it cost?", "Is it over budget?"):
            answer = ask(site, text, turn=first["turn"])
            assert cost in answer["facts"][0]["text"] and answer["tables"] == first["tables"], text
        repairs = ask(site, "Which repairs are missing from it?", turn=first["turn"])
        assert records(repairs) == {"TR-510-03"}
        answer = ask(site, "What is the cost of that option?", turn=repairs["turn"])
        assert cost in answer["facts"][0]["text"]
    options = ask(site, "Compare the scope options")
    withheld(ask(site, "What does it cost?", turn=options["turn"]))


def test_followup_cost_of_a_fixed_removal_replays_the_request(site):
    result = ask(site, "What if we drop WR-5A-0171?")
    assert "Repriced scope" == result["tables"][0]["title"]
    repeated = ask(site, "How much does this option cost?", turn=result["turn"])
    assert repeated["facts"] == result["facts"] and repeated["tables"] == result["tables"]


def test_followup_assigned_permits_and_working_shifts_have_the_same_issued_subject(site):
    first = ask(site, "When does ACT-5A-100 start?")
    dates = ask(site, "Which shifts is it working on?", turn=first["turn"])
    assert dates["tables"] == first["tables"]
    for q in ("Which permits are assigned to this task?", "Which permits cover that activity?",
              "Which permits does it need?", "What permits are linked to that same activity?"):
        reply = ask(site, q, turn=first["turn"])
        assert records(reply) == {"LOTO-5A-ENV02", "PTW-5A-004"}, q
        withheld(ask(site, q))


def test_followup_count_extreme_preserves_ties_and_filters():
    from twin.analyst_query import Dataset, Read, Result, query

    # A test fixture exercises ties even when the selected issue has a unique high.
    rows = [dict(id=str(i), actual_cost=cost, kind=kind)
            for i, (cost, kind) in enumerate([(9, "B"), (8, "A"), (7, "A"), (8, "A")])]
    data = Dataset("Jobs", "Fixture", rows, ["id"], "Fixture", {"actual_cost"})
    read = Read(source="history", op="max", measure="actual_cost", where=["kind=A"])
    read.count_extreme()
    answer = Result()
    assert [r["id"] for r in query(answer, read, data)] == ["1", "3"]
    assert answer.tables[0]["rows"][0][-1] == "2"
    follow = Read(source="history", op="sum", measure="actual_cost")
    follow.follow(read)
    assert [r["id"] for r in query(Result(), follow, data)] == ["1", "3"]


def test_resolved_subject_on_one_activity_applies_to_each_schedule_reader(site):
    first = ask(site, "When does ACT-5A-100 start?")
    for form in ("Which permits cover {}?", "Who is assigned to {}?", "Which crews cover {}?",
                 "When does {} finish?", "Which tasks depend on {}?", "What if {} starts two shifts late?"):
        direct = ask(site, form.format("ACT-5A-100"))
        assert direct["tables"], form
        for noun in ("the activity", "the task", "this activity", "the same task", "that same activity"):
            text = form.format(noun)
            response = ask(site, text, turn=first["turn"])
            assert direct["facts"] == response["facts"] and direct["tables"] == response["tables"], text
            withheld(ask(site, text))
    named = ask(site, "Which permits cover the activity ACT-5A-100?")
    assert records(named) == {"PTW-5A-004", "LOTO-5A-ENV02"}
    assert records(ask(site, "Which permits cover the critical activity?", turn=first["turn"])) == records(named)


def test_resolved_equipment_grouping_asks_for_tags_instead_of_separate_charges(site):
    for noun in ("equipment", "asset", "tag"):
        answer = ask(site, f"Which {noun} had the highest actual cost in 2025?")
        assert answer["tables"][0]["rows"][0] == ["R-5102", "$412,000"]
        assert len(records(answer)) == 20
    withheld(ask(site, "How much of the cost was for equipment in 2025?"))


def test_resolved_subject_does_not_turn_an_unrelated_table_into_an_option(site):
    other = ask(site, "How many jobs are mandatory?")
    multiple = ask(site, "Compare the scope options")
    for q in ("Which repairs are omitted?", "What is the cost of this option?"):
        fresh = ask(site, q)
        again = ask(site, q, turn=other["turn"])
        assert fresh["facts"] == again["facts"] and fresh["tables"] == again["tables"]
        withheld(ask(site, q, turn=multiple["turn"]))


def test_resolved_command_has_its_own_subject_before_the_consequence(site):
    earlier = ask(site, "What was the actual cost in 2025?")
    current = ask(site, "When does ACT-5A-210 start?")
    reference = ask(site, "What if ACT-5A-100 starts two shifts late?")
    for prefix in ("Let's delay", "Please delay", "Let us postpone", "Let’s delay"):
        text = f"{prefix} the catalyst dump by 2 shifts, does it change handback?"
        for turn in ("", earlier["turn"], current["turn"]):
            trial = ask(site, text, turn=turn)
            assert trial["tables"] == reference["tables"] and trial["facts"] == reference["facts"], (prefix, turn)
    withheld(ask(site, "Please do not delay the catalyst dump by 2 shifts, does it change handback?"))


def test_event_choice_keeps_historical_measures_on_the_same_job_population(site):
    event = ask(site, "What was the actual cost in 2025?")
    for q in ("Which equipment had the highest actual cost?", "Which tag had the highest actual cost?",
              "Show the actual cost by cause", "Which job had the highest actual cost?",
              "How many jobs had the highest actual cost?", "What was the total actual cost by equipment?"):
        direct = ask(site, q.rstrip("?") + " in 2025?")
        answer = ask(site, q, turn=event["turn"])
        assert direct["tables"] and direct["tables"] == answer["tables"] and direct["facts"] == answer["facts"], q
    assert records(ask(site, "Which equipment had the highest actual cost?", turn=event["turn"])) == records(event)
    withheld(ask(site, "How much did we spend on equipment?", turn=event["turn"]))


def test_event_choice_keeps_budget_references_on_the_latest_trial(site):
    trial = ask(site, "What changes if the budget drops to $19 million?")
    for q in ("How much over budget is it?", "How much under budget is it?", "What is the price of this option?"):
        answer = ask(site, q, turn=trial["turn"])
        assert trial["tables"] == answer["tables"]
        assert "$19,640 under" in said(answer)


def test_event_choice_does_not_price_an_unresolved_comparison_from_the_open_panel(site):
    for q in ("What is the price of the mandatory-only option?", "What does mandatory scope cost?"):
        answer = ask(site, q, **PACK)
        assert "$15,932,660" in answer["facts"][0]["text"]
        withheld(ask(site, q, turn=None, **PACK))
    for q in ("Was the original plan more expensive than the mandatory-only option?",
              "Were the original and mandatory-only options over budget?", "How expensive is the winter option?"):
        for turn in ("", None):
            answer = ask(site, q, turn=turn, **PACK)
            withheld(answer)
            assert "2025" not in answer["limit"]


def test_described_schedule_population_is_independent_of_an_earlier_activity(site):
    prior = ask(site, "When does ACT-5A-100 start?")
    for question, reference in (
        ("Which permits cover the activity on shift 24?", "Which permits cover activities on shift 24?"),
        ("Who is assigned to the task on shift 24?", "Which crews are on shift 24?"),
        ("Which crews are on shift 26, and is it a night shift?", "Which crews are on shift 26?"),
    ):
        expected = ask(site, reference)
        assert expected["tables"] and len(records(expected)) > 1
        for turn in ("", prior["turn"]):
            result = ask(site, question, turn=turn)
            assert result["tables"] == expected["tables"], question
            assert "ACT-5A-100" not in said(result)
    # A demonstrative keeps the subject even when we ask about a shift it does not work.
    empty = ask(site, "Which crews cover that task on shift 24?", turn=prior["turn"])
    assert "no crew" in said(empty) and not empty["tables"]
    assert "night" in said(ask(site, "Which crews are on shift 26, and is it a day shift?"))


def test_every_entry_to_the_history_table_checks_the_requested_cost_component(online):
    client, calls, _ = online
    for question in ("What was the equipment cost of the overruns?", "What was the equipment cost in 2025?",
                     "What were the equipment costs for the 2025 jobs?"):
        withheld(ask(client, question, use_live_ai=True))
    earlier = ask(client, "What was the actual cost in 2025?")
    for turn in ("", earlier["turn"]):
        reply = ask(client, "What is the 2028 estimated cost of equipment?", turn=turn)
        withheld(reply)
        assert "2025" not in reply["limit"]


@pytest.mark.parametrize("text", [
    "When is the task scheduled?", "When does the task run?", "Which shifts is the activity working?",
    "What if we delay the task for 2 shifts?", "What if the task's start slips by 2 shifts?",
])
def test_activity_follow_up_uses_the_same_record_as_the_explicit_question(site, text):
    prior = ask(site, "When does ACT-5A-100 start?")
    named = text.replace("the task", "ACT-5A-100").replace("the activity", "ACT-5A-100")
    expected = ask(site, named)
    assert expected["facts"] and "ACT-5A-100" in expected["facts"][0]["text"]
    answer = ask(site, text, turn=prior["turn"])
    assert answer["facts"] == expected["facts"] and answer["tables"] == expected["tables"]


def test_current_outage_duration_after_a_lookback_uses_the_issued_calendar(site):
    event = ask(site, "What was the actual cost in 2025?")
    for question in ("How long is the outage?", "How long is the turnaround?"):
        answer = ask(site, question, turn=event["turn"])
        assert "56 shifts" in said(answer)
        assert answer["facts"] == ask(site, question)["facts"]
        for past in (question.replace(" is ", " was "), question.replace("the ", "that ")):
            result = ask(site, past, turn=event["turn"])
            withheld(result)
            assert "2025" in result["limit"]


def test_whole_population_estimate_needs_an_event_and_both_suggestions_resolve(online):
    client, calls, _ = online
    event = ask(client, "What was the actual cost in 2025?")
    for text in ("What is the total estimated cost of all jobs?", "What's the estimated cost?",
                 "What is the cost of all jobs?", "What is the planned cost of this turnaround?"):
        result = ask(client, text, turn=event["turn"], use_live_ai=True)
        withheld(result)
        assert "Which event" in result["limit"] and not calls
        assert len(result["follow_ups"]) == 2
        for prompt, amount in zip(result["follow_ups"], ("$1,822,500", "$27,975,780")):
            # Each suggested question must stand alone, even if the lookback is still active.
            for context in ("", event["turn"], result["turn"]):
                assert amount in said(ask(client, prompt, turn=context)), prompt
    assert "$1,822,500" in said(ask(client, "What is the planned cost of the previous turnaround?",
                                   turn=event["turn"]))


def test_job_count_in_a_lookback_cannot_switch_to_the_work_list(site):
    event = ask(site, "What was the actual cost in 2025?")
    expected = ask(site, "How many jobs were in 2025?")
    assert "count 20." in said(expected)
    for text in ("How many jobs were there?", "How many jobs?", "How many jobs were in the outage?"):
        result = ask(site, text, turn=event["turn"])
        assert result["facts"] == expected["facts"] and result["tables"] == expected["tables"], text
    current = ask(site, "How many work requests are there?", turn=event["turn"])
    assert "count 200." in said(current)
