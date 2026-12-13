"""Keep a planner's record, issue date, selection and units across readers."""
import json

import pytest

from test_planning_meaning import withheld
from test_planning_subjects import evidence
from test_turnaround_questions import PACK, ROOT, ask, online, online_app, said, site


ERP = json.loads((ROOT / "data/upstream/unit5a-v2/erp/unit5a-erpnext-projection.json").read_text())
ORDERS = ERP["purchase_orders"]
RANKED = "Show the top 3 2025 overruns by cost"


@pytest.mark.parametrize("text", [
    "Is the spare on hand if the supplier misses the promise?",
    "Will the spare arrive in time for handback?",
    "Will the part be on site before startup?",
    "Can we count on delivery by mechanical completion?",
    "Do we have the spare if the supplier slips?",
    "Can the supplier deliver it in time?",
    "Will the order get here before startup?",
    "Would the part be in stock after the outage?",
    "Is that PO kitted if the order is delayed?",
    "When will the spare actually arrive?",
    "Will PO-REF-A-2027-0101 arrive by handback?",
    "Are the parts available when we hand the unit back?",
])
def test_a_promise_does_not_establish_a_future_state(online, text):
    client, calls, _ = online
    for turn in (None, ""):
        for live in (False, True):
            withheld(ask(client, text, **PACK, shift=25, turn=turn, use_live_ai=live))
    assert not calls


@pytest.mark.parametrize("text", [
    "List permits on shift 25", "Which permits cover shift 25?",
    "Show the permits for this shift", "List the shift 25 crews",
    "List the purchase orders", "Show the backordered POs",
    "Which purchase orders are on hand?", "Which orders are in transit?",
    "How many purchase orders are backordered?", "List spares that are ready",
    "Which materials are staged?", "Show all spare parts",
    "Show me the inventory", "List the spares for this equipment",
])
def test_selection_only_never_substitutes_a_summary_for_a_register(online, text):
    client, calls, _ = online
    for live in (False, True):
        withheld(ask(client, text, **PACK, shift=25, turn=None, use_live_ai=live))
    assert not calls


@pytest.mark.parametrize("text", [
    "List spares that are ready", "List purchase orders that are ready", "Which materials are staged?",
    "Show all spare parts", "Show me the inventory", "List the spares for this equipment",
    "List all purchase orders with missing certificates", "How many POs were received yesterday?",
    "Which orders are on hand or in transit?", "Which POs have been invoiced?",
    "Which orders are in transit but not kitted?", "Which POs were delivered late?",
    "How many POs are on time for handback?", "How many purchase orders are not on hand?",
])
def test_unsupported_register_or_condition_does_not_expand_to_every_order(online, text):
    client, _, model = online
    model["proposal"] = {"reads": [{"source": "orders", "op": "list"}]}
    for live in (False, True):
        withheld(ask(client, text, **PACK, shift=25, use_live_ai=live))


def test_permit_list_and_shift_brief_answer_different_questions(online):
    client, _, model = online
    model["topic"] = "shift"
    for live in (False, True):
        permits = ask(client, "List permits on shift 25", **PACK, shift=25, use_live_ai=live)
        assert len(permits["tables"]) == 1 and len(permits["tables"][0]["records"]) == 5
        assert "draft" in said(permits).lower()
        brief = ask(client, "What is blocking this shift?", **PACK, shift=25, use_live_ai=live)
        assert "SIMOPS-5A-01" in said(brief) and "Shift 25 has no crew" in said(brief)


@pytest.mark.parametrize("text,field,value", [
    ("How many purchase orders are backordered?", "kitting_status", "Backordered"),
    ("List back-ordered purchase orders", "kitting_status", "Backordered"),
    ("Show the kitted POs", "kitting_status", "Kitted"),
    ("Which orders have partial kits?", "kitting_status", "Partial"),
    ("Which purchase orders have a substitution pending?", "kitting_status", "Substitution Pending"),
    ("Which purchase orders are on hand?", "status", "On Hand"),
    ("How many POs are in transit?", "status", "In Transit"),
    ("Show at-risk purchase orders", "status", "At Risk"),
])
def test_order_predicates_match_issued_values_even_if_the_model_drops_one(online, text, field, value):
    client, _, model = online
    expected = {row["po_number"] for row in ORDERS if row[field] == value}
    assert 0 < len(expected) < len(ORDERS)
    count = text.startswith("How many")
    model["proposal"] = {"reads": [{"source": "orders", "op": "count" if count else "list"}]}
    for live in (False, True):
        answer = ask(client, text, **PACK, use_live_ai=live)
        assert len(answer["tables"]) == 1, said(answer)[:160]
        assert set(answer["tables"][0]["records"]) == expected, said(answer)[:160]
        assert value in answer["tables"][0]["basis"]
        if count:
            assert f"count {len(expected)}" in said(answer)
        if live:
            assert answer["explanation"] == "fallback"


def test_a_subset_of_orders_keeps_both_status_fields(site):
    initial = ask(site, "Which orders are in transit?")
    reply = ask(site, "How many of those have a substitution pending?", turn=initial["turn"])
    assert set(reply["tables"][0]["records"]) == {"PO-REF-A-2027-0129"}
    assert "count 1" in said(reply)
    narrowed = ask(site, "Which purchase orders are in transit and partially kitted?")
    assert set(narrowed["tables"][0]["records"]) == {"PO-REF-A-2027-0101"}


@pytest.mark.parametrize("text", ["Is that PO ready?", "What is the status of that order?",
                                  "Is it on hand?", "How about its kitting status?"])
def test_an_order_question_follows_the_order_and_never_the_displayed_pack(online, text):
    client, calls, model = online
    for live in (False, True):
        model["topic"] = "analysis"
        first = ask(client, "Show the status of PO-REF-A-2027-0101", **PACK)
        for question in (text, "Is that purchase order ready?"):
            del calls[:]
            first = ask(client, question, turn=first["turn"], **PACK, use_live_ai=live)
            assert "PO-REF-A-2027-0101" in said(first) and "In Transit" in said(first)
            assert "Partial" in said(first) and "0104" not in said(first)
            assert "0101" not in str(calls)
        ambiguous = ask(client, "Show the purchase orders", **PACK)
        withheld(ask(client, text, turn=ambiguous["turn"], **PACK, use_live_ai=live))


@pytest.mark.parametrize("initial", [
    "Show the shift 26 crew roster", "List permits on shift 26", "Which tasks are on shift 26?",
])
def test_a_shift_follow_up_reads_the_issued_shift_without_moving_the_panel(online, initial):
    client, _, model = online
    for live in (False, True):
        previous = ask(client, initial, **PACK, shift=25)
        assert previous["tables"]
        model["topic"] = "analysis"
        for text in ("What is blocking that shift?", "What is blocking that shift?"):
            previous = ask(client, text, **PACK, shift=25, turn=previous["turn"], use_live_ai=live)
            assert "Shift 26 has " in said(previous) and "Shift 25" not in said(previous)
        current = ask(client, "What is blocking this shift?", **PACK, shift=25, turn=previous["turn"], use_live_ai=live)
        assert "Shift 25 has no crew" in said(current)
        withheld(ask(client, "What is blocking that shift?", **PACK, shift=25, use_live_ai=live))


@pytest.mark.parametrize("question", [
    "Give the same numbers by equipment", "Use the same figures by equipment",
    "Can I see those totals by equipment?", "Break the same values down by equipment",
    "Show me those numbers by equipment instead", "Show those figures by equipment, please.",
])
def test_an_unchanged_result_by_equipment_does_not_count_equipment(online, question):
    client, _, model = online
    model["proposal"] = {"reads": [{"source": "equipment", "op": "count"}]}
    for start in (RANKED, "What was the difference between planned and actual cost in 2025?"):
        prior = ask(client, start)
        expected = ask(client, "By equipment", turn=prior["turn"])
        assert ("$293,000" if start == RANKED else "$524,200") in said(expected)
        for live in (False, True):
            answer = ask(client, question, turn=prior["turn"], use_live_ai=live)
            assert evidence(answer) == evidence(expected), said(answer)[:180]


@pytest.mark.parametrize("quantity", [
    "person-hours", "person hours", "person‑hours", "manhours", "man-hours", "labour-hours",
    "labor hours", "actual craft hours", "additional person-hours",
])
def test_hours_are_quantities_even_after_a_ranked_job_selection(online, quantity):
    client, _, model = online
    model["proposal"] = {"reads": [{"source": "history", "op": "count"}]}
    prior = ask(client, RANKED)
    for live in (False, True):
        result = ask(client, f"How many of those {quantity} were spent?", turn=prior["turn"], use_live_ai=live)
        expected = "2,875" if "additional" not in quantity else "775"
        assert expected in result["facts"][0]["text"], said(result)[:184]
        assert len(result["tables"][0]["records"]) == 3


def test_the_verified_shift_can_move_between_the_brief_roster_and_permit_reader(site):
    previous = ask(site, "Show the shift 26 crew roster", **PACK, shift=25)
    initial = evidence(previous)
    previous = ask(site, "What is blocking that shift?", turn=previous["turn"], **PACK, shift=25)
    assert "Shift 26 has 6 people" in said(previous)
    previous = ask(site, "Show the crew for that shift", turn=previous["turn"], **PACK, shift=25)
    assert evidence(previous) == initial
    permits = ask(site, "Show permits on that shift", turn=previous["turn"], **PACK, shift=25)
    assert evidence(permits) == evidence(ask(site, "List permits on shift 26", **PACK, shift=25))
    withheld(ask(site, "What is blocking that shift?", **PACK, shift=25, turn=None))


def test_named_order_and_shift_followups_require_the_original_conversation(online):
    client, calls, _ = online
    a = ask(client, "List purchase orders for E-5101B", **PACK, shift=25)
    expected = {row["po_number"] for row in ORDERS if row["equipment_tag"] == "E-5101B"}
    assert len(expected) == 2
    assert set(a["tables"][0]["records"]) == expected
    withheld(ask(client, "Is that PO ready?", **PACK, shift=25, turn=a["turn"]))
    for first, text in (("Show PO-REF-A-2027-0101", "Is it ready?"), ("Show the shift 26 roster", "What blocks that shift?")):
        a = ask(client, first, **PACK, shift=25)
        assert a["tables"]
        ask(client, text, **PACK, shift=24, turn=a["turn"], status=409, use_live_ai=True)
        ask(client, text, **PACK, shift=25, turn=a["turn"], status=409, as_of_month="T-3", use_live_ai=True)
    assert not calls
