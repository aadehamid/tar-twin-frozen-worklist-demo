"""A request keeps its subject, scope, units and time even when the proposed read is plausible."""
import pytest

from test_planning_meaning import withheld
from test_planning_subjects import evidence
from test_turnaround_questions import PACK, ask, online, online_app, said, site

RANKED = "Show the top 3 2025 overruns by cost"
ORDER = "Show the status of PO-REF-A-2027-0101"


@pytest.mark.parametrize("text", ["Will the spare be staged?", "Will it be staged?"])
def test_staging_at_issue_does_not_settle_the_future(online, text):
    client, _, model = online
    model["topic"] = "materials"
    for turn in (None, ""):
        for live in (False, True):
            answer = ask(client, text, **PACK, turn=turn, use_live_ai=live)
            assert "future staging" in answer["limit"].lower()
            if text == "Will the spare be staged?":
                assert answer["facts"]
                assert "0 of 1 staged" in said(answer)
                assert "must confirm the link" in said(answer)
            else:
                withheld(answer)


@pytest.mark.parametrize("text", [
    "What is its need date?", "What is its staging status?", "Is that PO on time?",
    "When is it due?", "Is it staged?", "Show the delivery date of that purchase order",
])
def test_an_order_status_cannot_replace_a_different_measure(online, monkeypatch, text):
    client, calls, _ = online
    for role in ("Planner", "TAR Manager"):
        monkeypatch.setattr(client.app.state.erp_client, "ppc_role", role)
        first = ask(client, ORDER, **PACK)
        assert first["tables"][0]["records"] == ["PO-REF-A-2027-0101"]
        for live in (False, True):
            calls.clear()
            out = ask(client, text, **PACK, turn=first["turn"], use_live_ai=live)
            withheld(out)
            assert "2028-04-05" not in said(out)
            assert "0104" not in said(out)
            assert not calls


@pytest.mark.parametrize("text", [
    "What permit covers this shift?", "Is there a permit for this shift?",
    "What permit is linked to shift 25?",
])
def test_a_review_window_does_not_answer_a_permit_lookup(online, text):
    client, calls, model = online
    model["topic"] = "shift"
    for live in (False, True):
        calls.clear()
        out = ask(client, text, **PACK, shift=25, turn=None, use_live_ai=live)
        withheld(out)
        assert not calls and "conversation" in out["limit"]
    answer = ask(client, text, **PACK, shift=25)
    if text != "What permit is linked to shift 25?":
        assert len(answer["tables"][0]["records"]) == 5 and "draft" in said(answer)


@pytest.mark.parametrize("question", [
    "Show at-risk IOW excursions and purchase orders",
    "Show backordered IOW excursions and purchase orders",
    "List on-hand discovery risk and purchase orders",
    "Show purchase orders and at-risk IOW excursions",
])
def test_a_filter_cannot_move_from_signals_or_risk_to_orders(online, question):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "orders", "where": ["status=At Risk"]}, {"source": "signals"}]}
    for live in (False,):
        withheld(ask(client, question, **PACK, use_live_ai=live))


@pytest.mark.parametrize("request_form", [
    "Break down the same numbers by equipment in a table",
    "Show those results by equipment as a table, please",
    "Group them by equipment in tabular form",
])
def test_formatting_preserves_the_three_ranked_records_and_variance(online, request_form):
    client, _, model = online
    initial = ask(client, RANKED)
    expected = ask(client, "Break down the same numbers by equipment", turn=initial["turn"])
    assert "$293,000" in said(expected) and "3 of 20" in said(expected)
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "equipment", "op": "count", "by": "tag"}]}
    for live in (False,):
        out = ask(client, request_form, turn=initial["turn"], use_live_ai=live)
        assert evidence(out) == evidence(expected), said(out)[:220]


@pytest.mark.parametrize("unit", ["work hours", "work-hours", "working hours", "work hrs", "workhours"])
def test_how_many_refers_to_work_hours_not_work_records(online, unit):
    client, _, model = online
    initial = ask(client, RANKED)
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "history", "op": "count"}]}
    for live in (False,):
        out = ask(client, f"How many of those {unit} were spent?", turn=initial["turn"], use_live_ai=live)
        assert "total actual hours 2,875" in said(out), said(out)[:216]
        assert "3 of 20" in said(out)
    rows = ask(client, "How many of those jobs?", turn=initial["turn"])
    assert "count 3" in said(rows)


@pytest.mark.parametrize("prefix", [
    "What is the discovery risk for", "Show IOW excursions for", "Show the profile of",
])
def test_a_selected_equipment_description_is_a_reference_for_every_reader(online, prefix):
    client, calls, model = online
    model["topic"] = "analysis"
    explicit = ask(client, f"{prefix} E-5101B?", **PACK)
    assert "E-5101B" in said(explicit)
    for live in (False, True):
        for text in ("this heat exchanger", "the selected heat exchanger"):
            current = ask(client, f"{prefix} {text}?", **PACK, use_live_ai=live)
            assert evidence(current) == evidence(explicit), said(current)[:220]
            calls.clear()
            withheld(ask(client, f"{prefix} R-5102 and {text}?", **PACK, use_live_ai=live))
            assert not calls


@pytest.mark.parametrize("text", [
    "What needs my attention?", "What are the five decisions I should escalate to management?",
])
def test_escalation_retains_each_required_pack_fact(site, text):
    direct = ask(site, "Is this work pack blocked?", **PACK, shift=25)
    assert direct["visible"] == 3
    escalation = ask(site, text, **PACK, shift=25)
    visible = escalation["facts"][:escalation["visible"]]
    for row in direct["facts"][:direct["visible"]]:
        assert any(row["text"] in f["text"] and row["source"] in f["source"] for f in visible), row["key"]


@pytest.mark.parametrize("question", [
    "Show at-risk purchase orders and IOW excursions",
    "Show IOW excursions and at-risk purchase orders",
    "Show backordered POs and IOW excursions",
])
def test_an_order_condition_stays_on_its_clause(site, question):
    combined = ask(site, question)
    assert len(combined["tables"]) == 2, said(combined)[:170]
    orders, signals = combined["tables"]
    assert set(orders["records"]) == {"PO-REF-A-2027-0104", "PO-REF-A-2027-0115"}
    condition = "Status = At Risk" if "at-risk" in question else "Kitting = Backordered"
    assert condition in orders["basis"]
    assert signals == ask(site, "Show IOW excursions")["tables"][0]


@pytest.mark.parametrize("text", [
    "What is its need date?", "What is its staging status?", "Is that PO staged?",
    "When is that order needed?",
])
def test_only_an_exact_issued_line_supplies_the_pack_quantity(online, text):
    client, calls, _ = online
    for key in ("PO-REF-A-2027-0104", "PO-REF-A-2028-0149"):
        first = ask(client, f"Show the status of {key}", **PACK)
        assert first["tables"][0]["records"] == [key]
        for live in (False, True):
            calls.clear()
            out = ask(client, text, **PACK, turn=first["turn"], use_live_ai=live)
            assert not calls
            if key == "PO-REF-A-2027-0104":
                assert "PO-REF-A-2027-0104" in said(out)
                assert "0 of 1 staged" in said(out) and "needed May 17" in said(out)
                assert "must confirm the link" in said(out)
            else:
                withheld(out)
                assert "May 17" not in said(out)


@pytest.mark.parametrize("description", [
    "the heat exchanger on screen", "the selected exchanger", "this piece of equipment", "this HX",
])
def test_a_selected_asset_can_never_turn_into_a_site_count(site, description):
    for prefix in ("Show discovery risk for", "Show IOW excursions for", "Show the profile of"):
        expected = ask(site, f"{prefix} E-5101B", **PACK)
        selected = ask(site, f"{prefix} {description}", **PACK)
        assert evidence(selected) == evidence(expected), said(selected)[:178]
        withheld(ask(site, f"{prefix} {description} and R-5102", **PACK))


@pytest.mark.parametrize("description", [
    "this cooler", "this pump", "the selected charge heater", "this vessel", "this unknown machine",
])
def test_a_wrong_plant_class_cannot_read_the_selected_exchanger_or_all_equipment(site, description):
    for prefix in ("Show discovery risk for", "Show IOW excursions for", "Show the profile of"):
        withheld(ask(site, f"{prefix} {description}", **PACK))


def test_presentation_words_do_not_grant_unrequested_rows_or_hide_a_filter(site):
    first = ask(site, RANKED)
    for change in ("for contractors only", "in a table of overtime", "for shift 25"):
        withheld(ask(site, f"Break down the same numbers by equipment {change}", turn=first["turn"]))
    for text in ("How many of those overtime hours were spent?", "How many of those person-days were spent?"):
        withheld(ask(site, text, turn=first["turn"]))


@pytest.mark.parametrize(("question", "predicate"), [
    ("Which on hand POs are promised after the TAR start?", "Status = On Hand"),
    ("Which on-hand POs are promised after the TAR start?", "Status = On Hand"),
    ("How many kitted orders are due after the outage start?", "Kitting = Kitted"),
])
def test_promised_after_start_is_a_calendar_comparison(online, question, predicate):
    client, _, model = online
    model["topic"] = "materials"
    for live in (False, True):
        out = ask(client, question, **PACK, use_live_ai=live)
        assert f"0 of 10 purchase orders · {predicate}, Late = yes" in said(out), said(out)[:265]
        assert "future staging" not in out["limit"]


def test_the_current_spare_does_not_need_a_forecast_warning(site):
    for turn in (None, ""):
        answer = ask(site, "Is the spare ready?", **PACK, turn=turn)
        assert "0 of 1 staged" in said(answer)
        assert "future staging" not in answer["limit"]


@pytest.mark.parametrize(("question", "operation", "suffix"), [
    ("Count purchase orders and IOW excursions", "Count", ""),
    ("What is the number of purchase orders and IOW excursions?", "Count", ""),
    ("Show the total count of IOW excursions and purchase orders", "Count", ""),
    ("How many purchase orders and IOW excursions for E-5101B are there?", "Count", " for E-5101B"),
    ("How many IOW excursions and purchase orders are there?", "Count", ""),
    ("Show purchase orders and IOW excursions for this equipment", "Show", " for E-5101B"),
    ("Show IOW excursions and purchase orders for E-5101B", "Show", " for E-5101B"),
    ("How many purchase orders and IOW excursions are there for this equipment?", "Count", " for E-5101B"),
])
def test_joint_register_questions_share_the_operation_and_selection(online, question, operation, suffix):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "orders", "op": "count"}, {"source": "signals"}]}
    expected = [ask(client, f"{operation} {name}{suffix}", **PACK)["tables"][0]
                for name in ("purchase orders", "IOW excursions")]
    if operation == "Count":
        assert all("Count" in t["basis"] for t in expected)
    if suffix:
        assert all("E-5101B" in t["basis"] for t in expected)
    for live in (False,):
        out = ask(client, question, **PACK, use_live_ai=live)
        assert out["tables"] == expected, said(out)[:280]


@pytest.mark.parametrize("question", [
    "Keep the current filter and count mandatory ones", "What does this column show?",
    "Show discovery risk using this filter", "Show IOW excursions for this week",
])
def test_table_references_and_dates_never_select_an_asset(online, question):
    client, calls, _ = online
    for tag in ("E-5101B", "FL-5101A"):
        initial = ask(client, "Show all work requests in area 510-C", tag=tag)
        for turn in (initial["turn"], None):
            calls.clear()
            out = ask(client, question, tag=tag, turn=turn, use_live_ai=True)
            withheld(out)
            assert "selected equipment" not in out["limit"]
            if "week" not in question:
                assert "table" in out["limit"].lower()
            assert not calls


def test_this_unit_covers_the_whole_issued_population(site):
    out = ask(site, "What is the discovery risk for this unit?", **PACK)
    assert out["tables"] == ask(site, "Show discovery risk", **PACK)["tables"]
    assert len(out["tables"][0]["records"]) == 20


@pytest.mark.parametrize("other", ["this unit and another unit", "unit 5B"])
def test_another_unit_cannot_use_the_5a_totals(online, other):
    client, calls, _ = online
    for turn in (None, ""):
        withheld(ask(client, f"Show discovery risk for {other}", **PACK, turn=turn, use_live_ai=True))
    assert not calls


def test_table_formatting_keeps_the_issued_filter_tag(site):
    current = dict(tag="FL-5101A", panel="pack", request_id=None)
    explicit = ask(site, "Show the profile of FL-5101A", **current)
    assert "FL-5101A" in said(explicit)
    answer = ask(site, "Show the profile of this filter in a table", **current)
    assert evidence(answer) == evidence(explicit)


@pytest.mark.parametrize("question", [
    "Count purchase orders and IOW excursions", "How many IOW excursions are there?",
    "Count IOW signals", "How many IOW events?",
])
def test_monitoring_points_cannot_count_separate_events(online, question):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "signals", "op": "count"}]}
    for live in (False,):
        answer = ask(client, question, **PACK, use_live_ai=live)
        assert "separate excursions" in answer["limit"].lower()
        signals = answer["tables"][-1]
        assert signals["title"] == "Operating signals" and signals["rows"][0][-1] == "11"
        assert "8 of 11 signals recorded time outside" in said(answer)
        if "orders" in question:
            assert answer["tables"][0]["rows"][0][-1] == "10"


@pytest.mark.parametrize(("question", "positive"), [
    ("How many signals have IOW excursions?", True),
    ("How many signals recorded excursions?", True),
    ("Which signals have nonzero excursion hours?", True),
    ("Show all IOW signals where excursions were recorded", True),
    ("List signals with recorded excursion hours", True),
    ("How many IOW signals have no excursions?", False),
    ("Show operating signals without excursions", False),
])
def test_operating_signal_condition_keeps_exact_issued_ids(site, question, positive):
    issued = site.app.state.ot_client.get_iow_drift(as_of_month="T-0")["streams"]
    expected = {s["stream_id"] for s in issued if (s["cumulative_excursion_hours_as_of"] > 0) == positive}
    assert len(expected) == (8 if positive else 3)
    out = ask(site, question, **PACK)
    assert set(out["tables"][0]["records"]) == expected, said(out)[:230]
    assert ("Excursion hours > 0" if positive else "Excursion hours = 0") in out["tables"][0]["basis"]


@pytest.mark.parametrize("question", [
    "How many IOW excursion hours are there?", "How many hours of IOW excursions?",
    "What are the total IOW excursion hours?",
])
def test_excursion_hours_belong_to_a_signal(site, question):
    one = ask(site, question.rstrip("?") + " for E-5101B?", **PACK)
    assert "728" in said(one) and "count 1" not in said(one).lower(), said(one)[:230]
    assert one["tables"][0]["records"] == ["IOW-5A-E5101B-PRESS"]
    many = ask(site, question, **PACK)
    withheld(many)
    assert "overlap" in many["limit"].lower()


@pytest.mark.parametrize("phrase", ["Tell me about this pack", "Tell me about this work pack"])
def test_pack_subject_does_not_depend_on_the_asset_reader(online, phrase):
    client, _, model = online
    model["topic"] = "pack"
    for turn in (None, ""):
        for live in (False, True):
            out = ask(client, phrase, **PACK, turn=turn, use_live_ai=live)
            assert "0 of 1 staged" in said(out) and "must confirm the link" in said(out)


@pytest.mark.parametrize("wording", [
    "Show operating limits for this drum",
    "What is the likelihood of finding additional work on this drum?",
    "Show IOW excursions for the drum shown here",
    "Show the profile of this knockout drum",
])
def test_an_equipment_description_must_match_issued_plant_data(online, wording):
    client, calls, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "signals"}]}
    explicit = wording.replace("this drum", "D-5104").replace("the drum shown here", "D-5104")
    explicit = explicit.replace("this knockout drum", "D-5104")
    expected = ask(client, explicit, tag="D-5104", request_id=None)
    assert "D-5104" in said(expected), said(expected)[:250]
    for live in (False,):
        out = ask(client, wording, tag="D-5104", request_id=None, use_live_ai=live)
        assert evidence(out) == evidence(expected), said(out)[:260]
        for tag in ("E-5101B", "D-5102"):
            calls.clear()
            withheld(ask(client, wording, tag=tag, request_id=None, use_live_ai=live))
            assert not calls


@pytest.mark.parametrize("question", [
    "Show the operating conditions for the tank shown here",
    "What is the likelihood of finding extra work on this tower?",
    "Show discovery risk for the item I selected",
    "Show operating limits for this assembly",
])
def test_an_unresolved_subject_cannot_read_the_whole_unit(online, question):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "signals"}]}
    for live in (False,):
        for turn in (None, ""):
            withheld(ask(client, question, tag="D-5104", request_id=None, use_live_ai=live, turn=turn))


@pytest.mark.parametrize("tag", ["E-5101B", "FL-5101A", "C-5101"])
def test_even_a_matching_asset_cannot_claim_a_table_qualifier(online, tag):
    client, calls, _ = online
    first = ask(client, "Show critical IOW excursions", tag=tag)
    assert len(first["tables"][0]["records"]) == 3
    for text in ("How many IOW excursions are in the current filter?", "Show discovery risk in the current filter",
                 "What is the risk in the current column?"):
        for turn in (first["turn"], None):
            calls.clear()
            out = ask(client, text, tag=tag, turn=turn, use_live_ai=True)
            withheld(out)
            assert "table" in out["limit"].lower() and not calls


@pytest.mark.parametrize(("tag", "question"), [
    ("FL-5101A", "Is the selected filter ready?"), ("C-5101", "Is this column blocked?"),
])
def test_asset_readiness_cannot_be_settled_from_a_table_or_pack(site, tag, question):
    for turn in (None, ""):
        out = ask(site, question, tag=tag, request_id=None, turn=turn, panel="pack")
        withheld(out)
        assert "table" not in out["limit"].lower()


def test_limits_are_distinct_from_the_latest_reading(site):
    limits = ask(site, "Show operating limits for D-5104")["tables"][0]
    assert limits["records"] == ["IOW-5A-D5104-CLEAN"]
    assert limits["columns"] == ["Instrument", "Equipment", "Limits", "Units"]
    assert limits["rows"] == [["PT-5111", "D-5104", "Informational 81, standard 85, critical 90", "bar"]]
    conditions = ask(site, "Show operating conditions for D-5104")["tables"][0]
    assert "Value" in conditions["columns"] and "Status" in conditions["columns"]


@pytest.mark.parametrize("subject", ["this job", "this work request", "the selected request"])
def test_a_single_request_summary_cannot_expand_to_all_200(online, subject):
    client, calls, _ = online
    for prompt in ("Tell me about", "Show"):
        question = f"{prompt} {subject}"
        for live in (False, True):
            calls.clear()
            answer = ask(client, question, **PACK, use_live_ai=live)
            assert answer["tables"][0]["records"] == [PACK["request_id"]]
            assert not calls
            for key in (None, "WR-INVALID", "WR-5A-9999"):
                withheld(ask(client, question, **dict(PACK, request_id=key), use_live_ai=live))
                assert not calls
            withheld(ask(client, question, **PACK, turn=None, use_live_ai=live))


@pytest.mark.parametrize("question", [
    "What does this request cost?", "Is this job mandatory?", "What is this job?",
    "What is the cost of this work request?",
])
def test_a_single_request_property_cannot_expand_to_all_200(site, question):
    out = ask(site, question, **PACK)
    assert out["tables"][0]["records"] == [PACK["request_id"]]
    for t in out["tables"]:
        assert "Request = WR-5A-0147" in t["basis"]


@pytest.mark.parametrize("text", [
    "Show discovery risk for the current machine", "Show operating limits for a drum",
    "Show IOW excursions for the equipment in view", "Show discovery risk for the active filter",
])
def test_dangling_descriptions_cannot_use_the_unfiltered_register(site, text):
    withheld(ask(site, text, **PACK))


@pytest.mark.parametrize("question", [
    "Which pumps have IOW excursions?", "Show IOW excursions for the exchangers",
    "Which drums have the highest discovery risk?", "Show discovery risk for the valves",
    "Which pipes have IOW excursions?", "Show IOW excursions for the compressors",
])
def test_a_class_qualifier_cannot_be_lost_in_a_whole_unit_read(online, question):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "signals"}]}
    for turn in (None, ""):
        for live in (False,):
            withheld(ask(client, question, turn=turn, **PACK, use_live_ai=live))


@pytest.mark.parametrize("question", [
    "How many hours of critical IOW excursions does E-5101B have?",
    "How many hours of standard IOW excursions did E-5101B have?",
    "Show critical IOW excursion hours for this equipment",
    "How many hours was E-5101B above its critical operating limit?",
    "What was the longest IOW excursion?", "What was the shortest excursion on PT-5109?",
    "What is the average duration of an IOW excursion?",
])
def test_cumulative_hours_cannot_time_one_event_or_severity(online, question):
    client, calls, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "signals", "op": "sum", "measure": "excursion_hours"}]}
    for turn in (None, ""):
        for live in (False, True):
            calls.clear()
            out = ask(client, question, **PACK, turn=turn, use_live_ai=live)
            withheld(out)
            assert "cumulative" in out["limit"].lower()
            assert not calls


@pytest.mark.parametrize("noun", ["pump", "drum", "vessel", "heater"])
def test_a_wrong_asset_cannot_authorize_a_brief_about_another_tag(online, noun):
    client, calls, model = online
    model["topic"] = "scope"
    for turn in (None, ""):
        calls.clear()
        out = ask(client, f"Is there mandatory work on this {noun}?", **PACK, turn=turn, use_live_ai=True)
        withheld(out)
        assert not calls


@pytest.mark.parametrize("tag", ["E-5102", "E-5104", "A-5101"])
def test_cooler_name_is_checked_against_the_issued_description(site, tag):
    params = dict(tag=tag, request_id=None)
    for prefix in ("Show IOW excursions for", "Show the profile of", "Show discovery risk for"):
        expected = ask(site, f"{prefix} {tag}", **params)
        actual = ask(site, f"{prefix} this cooler", **params)
        assert evidence(actual) == evidence(expected)
        assert actual["limit"] == expected["limit"]


@pytest.mark.parametrize("prompt", [
    "What is the current problem with E-5101B?", "Show the current profile of E-5101B",
    "What are the current concerns about E-5101B?", "Give me the current summary for the heat exchanger shown here",
])
def test_current_can_describe_the_measure_instead_of_the_tag(site, prompt):
    expected = ask(site, "Show the profile of E-5101B", **PACK)
    actual = ask(site, prompt, **PACK)
    assert "ACT-5A-140" in said(actual)
    assert evidence(actual) == evidence(expected)


@pytest.mark.parametrize(("question", "follow", "key"), [
    ("Show this request", "Break those down by area", "WR-5A-0147"),
    ("Show the status of PO-REF-A-2027-0101", "What about by status?", "PO-REF-A-2027-0101"),
    ("Show IOW excursions for the selected exchanger", "How many of those?", "E-5101B"),
])
def test_an_inherited_record_id_stays_local_across_another_follow_up(online, question, follow, key):
    client, calls, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "candidate"}]}
    first = ask(client, question, **PACK)
    expected = ask(client, follow, **PACK, turn=first["turn"])
    assert key in said(expected)
    actual = ask(client, follow, **PACK, turn=first["turn"], use_live_ai=True)
    assert evidence(actual) == evidence(expected)
    assert any(kind == "plan" for kind, _ in calls)
    assert all(key.lower() not in text.lower() for _, text in calls)


def test_critical_is_the_latest_reading_and_not_the_period_of_all_hours(site):
    out = ask(site, "Which equipment has critical IOW excursions?")
    assert "latest status" in out["limit"].lower()
    assert "standard limit" in out["limit"].lower() and "all severities" not in out["limit"].lower()
    assert "inherited" in out["limit"].lower()
    assert set(row[0] for row in out["tables"][0]["rows"]) == {"C-5101", "E-5101B", "H-5101"}


def test_readings_and_limits_both_include_the_instrument_unit(site):
    answer = ask(site, "What are the latest IOW readings and operating limits for E-5101B?")
    table = answer["tables"][0]
    assert table["records"] == ["IOW-5A-E5101B-PRESS"]
    row = dict(zip(table["columns"], table["rows"][0], strict=True))
    assert row["Limits"] == "Informational 97, standard 102, critical 108"
    assert row["Value"] == "110.5" and row["Units"] == "bar"
    assert row["Status"] == "critical exceedance"


@pytest.mark.parametrize("question", [
    "Where is the greatest likelihood of finding extra work on opening?",
    "Which equipment has the greatest discovery probability?",
    "Which equipment has the highest discovery probability?",
])
def test_discovery_superlatives_retain_every_joint_leader(online, question):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "risk", "measure": "probability", "op": "max", "limit": 1}]}
    for live in (False,):
        out = ask(client, question, use_live_ai=live)
        rows = out["tables"][0]["rows"]
        assert {tuple(row) for row in rows[:2]} == {("E-5101B", "80%"), ("H-5101", "80%")}
        assert len(rows) > 2 and float(rows[2][-1].rstrip("%")) < 80


@pytest.mark.parametrize("question,rate,leaders", [
    ("Where is the greatest likelihood of finding extra work on opening?", "80%", {"E-5101B", "H-5101"}),
    ("Which equipment has the lowest discovery probability?", "6%", {"D-5104", "D-5105", "D-5106"}),
    ("What is the maximum discovery probability?", "80%", {"E-5101B", "H-5101"}),
])
def test_tied_groups_keep_every_leader_in_the_finding_and_follow_ups(online, question, rate, leaders):
    client, _, model = online
    model["topic"] = "analysis"
    model["proposal"] = {"reads": [{"source": "risk", "op": "count", "where": ["tag=E-5101B"]}]}
    for live in (False,):
        first = ask(client, question, use_live_ai=live)
        finding = first["facts"][0]["text"]
        assert rate in finding and all(tag in finding for tag in leaders)
        opts = {"turn": first["turn"], "use_live_ai": live}
        total = ask(client, "How many of those?", **opts)
        assert total["tables"][0]["rows"][0][-1] == str(len(leaders))
        assert set(total["tables"][0]["records"]) == leaders
        rows = ask(client, "Which ones?", **opts)["tables"][0]
        assert {row[0] for row in rows["rows"]} == leaders
        repeated = ask(client, "How many of them?", use_live_ai=live, turn=total["turn"])
        assert set(repeated["tables"][0]["records"]) == leaders
        for unclear in ("How many there?", "What is the discovery probability there?",
                        "Show the top 3 jobs there by hours"):
            answer = ask(client, unclear, **opts)
            withheld(answer)
            assert "group" in answer["limit"].lower()


@pytest.mark.parametrize("first,area,n", [
    ("Which area has the most jobs?", "510-C", 46),
    ("Which area has the fewest jobs?", "510-D", 19),
    ("Which area has the most direct hours?", "510-B", 32),
])
def test_leading_group_keeps_its_members_for_a_subset(site, first, area, n):
    # The scope register has one request per row. Count the issued members directly.
    records = [i for i in site.app.state.sync_engine.list_scope_items("EX-DEMO") if i["area"] == area]
    assert len(records) == n
    lead = ask(site, first)
    assert lead["tables"][0]["rows"][0][0] == area
    all_matches = ask(site, "How many of those?", turn=lead["turn"])
    assert set(all_matches["tables"][0]["records"]) == {i["request_id"] for i in records}
    subset = ask(site, "How many of those are mandatory?", turn=lead["turn"])
    reference = ask(site, f"Count mandatory requests in {area}")
    assert set(subset["tables"][0]["records"]) == set(reference["tables"][0]["records"])
    if area == "510-C":
        assert subset["tables"][0]["rows"][0][1] == "16"


def test_breakdown_is_not_a_request_for_the_leading_group(site):
    all_areas = ask(site, "How many jobs are there by area?")
    assert len(ask(site, "How many of those?", turn=all_areas["turn"])["tables"][0]["records"]) == 200
    there = ask(site, "How many are there in that area?", turn=all_areas["turn"])
    assert len(there["tables"][0]["records"]) == 46
    # An area is not an automatic join to a different register.
    withheld(ask(site, "Show the discovery risk there", turn=all_areas["turn"]))


@pytest.mark.parametrize("first,follow", [
    ("", "How many jobs there?"),
    ("", "How many assets have that probability?"),
    ("What is the average discovery probability?", "How many assets have that probability?"),
    ("Which equipment has the highest discovery probability?", "Which tags are in that area?"),
    ("How many jobs by area?", "How many assets have that probability?"),
    ("Which equipment has the most requests?", "How many jobs in that area?"),
])
def test_missing_group_or_wrong_dimension_never_opens_an_unfiltered_table(site, first, follow):
    turn = ask(site, first)["turn"] if first else ""
    withheld(ask(site, follow, turn=turn))


@pytest.mark.parametrize("question", [
    "How many assets have that probability?", "How many have that probability?",
    "How many equipment tags share that probability?", "How many assets have the same probability?",
])
def test_reference_to_the_leading_probability(site, question):
    first = ask(site, "Which equipment has the highest discovery probability?")
    result = ask(site, question, turn=first["turn"])
    assert result["tables"][0]["rows"][0][-1] == "2"
    assert set(result["tables"][0]["records"]) == {"E-5101B", "H-5101"}


def test_regroup_after_naming_a_leader_keeps_the_original_register(site):
    first = ask(site, "Which area has the most work requests?")
    again = ask(site, "Show the same numbers by equipment", turn=first["turn"])
    expected = ask(site, "Count requests in 510-C by equipment")
    assert len(expected["tables"][0]["records"]) == 46
    assert again["tables"][0]["rows"] == expected["tables"][0]["rows"]
    assert set(again["tables"][0]["records"]) == set(expected["tables"][0]["records"])


def test_partial_history_does_not_answer_a_complete_status_question(site, monkeypatch):
    ot = site.app.state.ot_client
    report = ot.get_iow_drift()
    report["status"] = "partial"
    report["streams"][0].update(latest_value_as_of=None, latest_iow_status_as_of="not_established",
                                 publication_evidence_complete=False, cumulative_excursion_hours_as_of=None)
    monkeypatch.setattr(ot, "get_iow_drift", lambda **_: report)
    answer = ask(site, "Which equipment has critical IOW excursions?")
    assert not answer["tables"] and not answer["facts"]
    assert "not established" in answer["limit"].lower()
