"""Keep a planner's record, issue date, selection and units across readers."""
from datetime import datetime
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


@pytest.mark.parametrize("question", [
    "Is the spare on hand?", "Is the spare ready?", "What's the status of the spare?",
    "Is this spare ready?", "Is the spare ready, and if not, why?",
])
def test_asking_about_the_spare_always_reads_the_pack(online, question):
    client, _, model = online
    model["topic"] = "materials"
    for start in ("Show the status of PO-REF-A-2027-0101", "Show the purchase orders"):
        previous = ask(client, start, **PACK)
        assert previous["tables"]
        for live in (False, True):
            reply = ask(client, question, turn=previous["turn"], **PACK, use_live_ai=live)
            assert "PO-REF-A-2027-0104" in said(reply) and "0 of 1 staged" in said(reply)
            assert "0101" not in said(reply) and not reply.get("tables")


@pytest.mark.parametrize("question", [
    "How many POs are still to arrive?", "Which supplier items are still to arrive?",
    "Which purchase orders are due?", "How many POs are due now?",
    "List purchase orders due in 5 days", "How many orders still have slack?",
    "Which purchase orders have yet to arrive?", "How many POs have no slack?",
    "Which supplier items are still to deliver?", "How many orders are promised today?",
])
def test_incomplete_delivery_proposal_cannot_mean_every_order(online, question):
    client, _, model = online
    model["proposal"] = {"reads": [{"source": "orders", "op": "count" if question.startswith("How") else "list"}]}
    for live in (False, True):
        withheld(ask(client, question, **PACK, use_live_ai=live))


@pytest.mark.parametrize("text,ids", [
    ("What's the status of PO-REF-A-2027-0101?", {"0101"}),
    ("What’s the status of PO-REF-A-2027-0101?", {"0101"}),
    ("Show the purchase orders for this equipment", {"0104", "0149"}),
    ("Which purchase orders have more than 20 weeks of lead time?", {"0101", "0104", "0108", "0115", "0129", "0133"}),
    ("Which purchase orders have at most 20 weeks of lead time?", {"0122", "0141", "0145", "0149"}),
    ("Show the top 3 purchase orders by lead time", {"0101", "0104", "0115"}),
    ("Show the bottom 2 purchase orders by lead time", {"0141", "0145"}),
    ("Show the top 2 purchase orders in transit by lead time", {"0101", "0129"}),
])
def test_order_rank_cutoff_and_scope_survive_a_wider_model_read(online, text, ids):
    client, _, model = online
    model["proposal"] = {"reads": [{"source": "orders", "op": "list"}]}
    for live in (False, True):
        answer = ask(client, text, **PACK, use_live_ai=live)
        assert len(answer["tables"]) == 1, said(answer)[:250]
        table = answer["tables"][0]
        # The trace includes every match. An explicit rank limits the displayed rows.
        expected = {r["po_number"] for r in ORDERS if r["po_number"][-4:] in ids}
        assert len(expected) == len(ids) and {row[0] for row in table["rows"]} == expected
        assert expected <= set(table["records"])
        if "top 3" in text:
            assert [row[0][-4:] for row in table["rows"]] == ["0104", "0101", "0115"]


@pytest.mark.parametrize("other", ["discovery risk", "IOW excursions"])
def test_an_issued_order_list_can_come_first_or_last(site, other):
    before = ask(site, "Show purchase orders and " + other)
    after = ask(site, "Show " + other + " and purchase orders")
    assert len(before["tables"]) == len(after["tables"]) == 2
    assert sorted(str(t) for t in before["tables"]) == sorted(str(t) for t in after["tables"])


def test_manager_reads_the_shift_identified_in_the_conversation(online):
    client, _, model = online
    model["topic"] = "brief"
    first = ask(client, "Show the shift 26 crew roster", **PACK, shift=25)
    for live in (False, True):
        answer = ask(client, "Brief the turnaround manager on that shift",
                     **PACK, shift=25, turn=first["turn"], use_live_ai=live)
        assert "Shift 26 has 6 people" in said(answer) and "Shift 25" not in said(answer)
        display = ask(client, "Brief the turnaround manager on this shift",
                      **PACK, shift=25, turn=answer["turn"], use_live_ai=live)
        assert "Shift 25 has no crew" in said(display) and "Shift 26" not in said(display)


@pytest.mark.parametrize("question", ["Show the review status for this shift", "Which crew is on this shift?"])
def test_a_selected_shift_brief_can_still_show_the_area_review(site, question):
    reply = ask(site, question, **PACK, shift=25, turn=None)
    assert "Shift 25 has no crew on the sweep" in said(reply) and not reply.get("tables")


def test_shift_brief_keeps_the_same_referenced_shift_for_the_roster(site):
    first = ask(site, "Show the shift 26 crew roster", **PACK, shift=25)
    manager = ask(site, "Brief the turnaround manager on that shift", **PACK, shift=25, turn=first["turn"])
    again = ask(site, "Show the crew for that shift", **PACK, shift=25, turn=manager["turn"])
    assert evidence(first) == evidence(again) and first["tables"]


def test_unverified_receipts_offer_a_stock_lookup_instead_of_a_guess(site):
    answer = ask(site, "How many POs are still to arrive?")
    withheld(answer)
    assert "receipt" in answer["limit"]
    issued = ask(site, answer["follow_ups"][0], turn=answer["turn"])
    assert "count 6" in said(issued) and "On Hand" in said(issued)


def test_order_rank_needs_an_explicit_quantity(site):
    withheld(ask(site, "Show the top 3 purchase orders"))


@pytest.mark.parametrize("text", [
    "Which orders are due after the outage start?",
    "Which POs are promised after the TAR start?",
    "Which purchase orders are due past the turnaround start?",
])
def test_promise_compares_to_the_calendar_even_when_the_same_orders_are_backordered(online, text):
    client, _, model = online
    model["proposal"] = {"reads": [{"source": "orders", "where": ["kitting=Backordered"]}]}
    start = next(r["window_start_utc"] for r in ERP["review_records"] if r["kind"] == "calendar")
    late = {row["po_number"] for row in ORDERS if datetime.fromisoformat(row["promised_eta_utc"]) > datetime.fromisoformat(start)}
    assert late == {"PO-REF-A-2027-0104", "PO-REF-A-2027-0115"}
    for live in (False, True):
        answer = ask(client, text, **PACK, use_live_ai=live)
        assert len(answer["tables"]) == 1, said(answer)[:206]
        table = answer["tables"][0]
        assert set(table["records"]) == late
        assert "late = yes" in table["basis"].lower() and "backordered" not in table["basis"].lower()
        if live:
            assert answer["explanation"] == "fallback"


@pytest.mark.parametrize("text", [
    "Show the purchase orders for R-5102 and this equipment",
    "Show the purchase orders for R-5102 and the selected equipment",
    "Show the purchase orders for the selected asset and R-5102",
    "Show the purchase orders for selected equipment R-5102",
    "Which activities use R-5102 and this equipment?",
    "Which permits cover tasks on R-5102 and this equipment?",
    "What is the discovery risk for R-5102 and this equipment?",
])
def test_a_named_and_a_selected_asset_are_both_references(online, text):
    client, calls, _ = online
    for live in (False, True):
        reply = ask(client, text, **PACK, use_live_ai=live)
        withheld(reply)
        assert "one equipment tag" in reply["limit"]
    assert not calls


def test_one_asset_identified_in_two_ways_is_a_single_scope(site):
    here = ask(site, "Show the purchase orders for this equipment", **PACK)
    there = ask(site, "Show the purchase orders for R-5102", **PACK)
    both = ask(site, "Show the purchase orders for E-5101B and this equipment", **PACK)
    assert evidence(here) == evidence(both)
    assert set(here["tables"][0]["records"]) == {p["po_number"] for p in ORDERS if p["equipment_tag"] == "E-5101B"}
    assert set(there["tables"][0]["records"]) == {p["po_number"] for p in ORDERS if p["equipment_tag"] == "R-5102"}


def test_stock_and_orders_have_different_populations(site):
    withheld(ask(site, "How many supplier items do we have?"))
    issued = ask(site, "How many supplier items do we have on hand?")
    assert "count 6" in said(issued) and "On Hand" in said(issued)
    register = ask(site, "How many purchase orders do we have?")
    assert "count 10" in said(register)


@pytest.mark.parametrize("text", [
    "Which orders are due after the outage start?",
    "How many POs are promised after the TAR start?",
    "Which purchase orders are late?",
    "List the late POs for this equipment",
])
def test_late_orders_need_a_visible_calendar_even_when_the_orders_are_visible(online, monkeypatch, text):
    client, _, model = online
    monkeypatch.setattr(client.app.state.erp_client, "ppc_role", "TAR Manager")
    model["proposal"] = {"reads": [{"source": "orders", "where": ["late=yes"]}]}
    for live in (False, True):
        withheld(ask(client, text, **PACK, turn=None, use_live_ai=live))
        reply = ask(client, text, **PACK, use_live_ai=live)
        withheld(reply)
        assert "outage" in reply["limit"] and "No matching" not in reply["limit"]
        assert "2028-05-01" not in said(reply)
        visible = ask(client, "Which purchase orders are backordered?", **PACK, use_live_ai=live)
        assert set(visible["tables"][0]["records"]) == {"PO-REF-A-2027-0104", "PO-REF-A-2027-0115"}


def test_a_single_unknown_promise_cannot_shorten_a_list_of_late_orders(site, monkeypatch):
    erp = site.app.state.erp_client
    journal = erp.materials_from

    def incomplete(*args, **kwargs):
        result = journal(*args, **kwargs)
        row = next(r for r in result["purchase_orders"] if r["po_number"].endswith("0104"))
        row["slips_past_tar_start"] = row["days_slack_to_tar_start"] = None
        return result

    monkeypatch.setattr(erp, "materials_from", incomplete)
    withheld(ask(site, "Which orders are due after the outage start?"))
    assert "count 2" in said(ask(site, "How many POs are backordered?"))


@pytest.mark.parametrize("operation", ["filter", "rank", "within", "group"])
def test_unavailable_order_timing_is_never_zero_even_inside_a_rank(operation):
    from twin.analyst_query import Dataset, Ranking, Read, Result, query

    data = Dataset("Purchase orders", "Order register", [
        {"id": "0104", "late": None, "slack_days": None},
        {"id": "0115", "late": True, "slack_days": -32},
    ], ("id",), "Issued orders", ("slack_days",))
    result = Result()
    read = Read(source="orders")
    if operation == "filter":
        read.where = ["slack_days<0"]
    elif operation == "rank":
        read.measure = "slack_days"
    elif operation == "within":
        read._within = (Ranking(("late=yes",), "slack_days", False, 1),)
    else:
        read.op, read.by = "count", "late"
    assert query(result, read, data) == []
    assert "outage" in result.brief.limit and not result.tables and not result.brief.facts


@pytest.mark.parametrize("text", [
    "Which planned purchase orders have the longest lead time?",
    "Which purchase orders have the longest lead time?",
    "Show the top 3 planned purchase orders by lead time",
])
def test_planned_orders_start_with_the_longest_issued_lead_time(online, text):
    client, _, model = online
    model["proposal"] = {"reads": [{"source": "orders", "op": "list"}]}
    order = sorted(ORDERS, key=lambda po: -po["lead_time_weeks"])
    for live in (False, True):
        reply = ask(client, text, use_live_ai=live)
        assert len(reply["tables"]) == 1, said(reply)[:204]
        rows = reply["tables"][0]["rows"]
        assert rows and rows[0][0] == "PO-REF-A-2027-0104"
        assert [row[:2] for row in rows] == [[p["po_number"], str(p["lead_time_weeks"])] for p in order[:len(rows)]]


@pytest.mark.parametrize("text", [
    "What happens if the tube bundle arrives 5 days late?",
    "What would happen if the tube bundle arrives five days late?",
    "What if the tube bundle arrives 5 days late?",
])
def test_named_delay_rehearsal_still_requires_a_measured_supplier_trial(online, text):
    client, _, model = online
    model["topic"] = "materials"
    for live in (False, True):
        answer = ask(client, text, **PACK, use_live_ai=live)
        assert "May 19" in said(answer) and "42 h late" in said(answer)
        assert "PO-REF-A-2027-0104" in said(answer)
        withheld(ask(client, text.replace("tube bundle", "gasket"), **PACK, use_live_ai=live))
        withheld(ask(client, "What happens if the tube bundle arrives late?", **PACK, use_live_ai=live))


@pytest.mark.parametrize("title,number", [("tube bundle pull", "130"), ("bundle re-insertion", "160")])
@pytest.mark.parametrize("delay", ["2 shifts", "2 days"])
def test_the_activity_moving_a_bundle_is_distinct_from_the_delivery(site, title, number, delay):
    baseline = ask(site, f"What if ACT-5A-{number} starts {delay} late?")
    assert baseline["tables"]
    previous = ask(site, RANKED)
    for earlier in ("", previous["turn"]):
        for text in (f"Delay the {title} by {delay}", f"If {title} starts {delay} late, does it move handback?"):
            answer = ask(site, text, turn=earlier)
            assert evidence(answer) == evidence(baseline), said(answer)[:192]


@pytest.mark.parametrize("question,topic,focus", [
    ("For the current shift, is this work pack blocked?", "pack", "method_ACT-5A-140"),
    ("Which standards apply to this work pack?", "pack", "standards"),
    ("Which procedure applies to this work pack?", "pack", "procedure"),
    ("Is the spare ready?", "materials", "spare_REFA-U5A-MAT-002"),
])
@pytest.mark.parametrize("turn", [None, ""])
def test_a_reader_cannot_move_an_unconfirmed_request_link_out_of_view(online, question, topic, focus, turn):
    client, _, model = online
    model["topic"] = topic
    model["proposal"] = ["lesson", "drawing", "spare_REFA-U5A-MAT-002"]
    required = {"method_ACT-5A-140", "spare_REFA-U5A-MAT-002", "revision", focus}
    for live in (False, True):
        answer = ask(client, question, **PACK, shift=25, turn=turn, use_live_ai=live)
        assert answer["topic"] == topic and answer["explanation"] == ("live" if live else "local")
        visible = {row["key"]: row for row in answer["facts"][:answer["visible"]]}
        assert set(visible) == required
        assert "must confirm the link to WR-5A-0147" in visible["revision"]["text"]
        assert "WP-5A-E5101B-REV1" in visible["revision"]["text"]
        assert len(answer["facts"]) == 7


def test_confirmation_clears_only_the_link_warning_and_keeps_revision_checks(site, monkeypatch):
    store = site.app.state.job_pack_registry
    scope = site.app.state.sync_engine.list_scope_items("EX-DEMO")
    packs = store.list_packages(scope_items=scope)["packages"]
    pack = next(p for p in packs if p["equipment_tag"] == PACK["tag"])
    monkeypatch.setattr(store, "preview_package", lambda tag, **kw: pack)
    basis, current = pack["planning_basis"], pack["current_revision"]
    basis["request_status"] = "confirmed"
    original = current["revision_id"]
    for stale, approved, revision, warning in (
        (False, True, original, False), (True, True, original, True),
        (False, False, original, True), (False, True, "DIFFERENT", True),
    ):
        current.update(stale=stale, revision_id=revision)
        basis["approval_applies_to_current_revision"] = approved
        answer = ask(site, "Which standards apply to this work pack?", **PACK, turn=None)
        visible = {row["key"] for row in answer["facts"][:answer["visible"]]}
        assert "standards" in visible and ("revision" in visible) == warning
        assert "Confirmed link to WR-5A-0147" in said(answer)
        assert ("Reconcile the current revision" in answer["limit"]) == warning
