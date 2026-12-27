"""Bounded checks of the real Unit 5A reader and display decisions. See docs/verification.md."""

from twin.observable import _delivered_row
from twin.telemetry_iow import _visible_stream
from twin.unit5a_access import instant
from twin.unit5a_history import check_history, scoped_roles
from twin.world_bundle import SCENARIO_ASSUMPTION, workshop_value
from twin.world_bundle_consumer import BundleRefused
from world_bundle_example import DATES, EQUIPMENT, OT, unit5a

_ISSUE = unit5a()
_MAIN = _ISSUE[OT]["asset_streams"][0]
_ESTIMATE = _ISSUE[OT]["catalyst"]


def resource_scope(has_resource: bool, mapped: bool, other_resource: bool) -> bool:
    """Only a canonical role on tar_p6 may grant a local mapping.

    post: __return__ == (has_resource and mapped)
    """
    view = dict(view="unit5a_tar", read_only=True, craft_daily_caps={},
                allowed_roles=[dict(role="Planner", canonical_roles=["Engineer"] if mapped else [], person_ids=[])])
    grant = {"ot_history": ["Engineer"] if other_resource else []}
    if has_resource:
        grant["tar_p6"] = ["Engineer"]
    return "Planner" in scoped_roles(view, grant)


def visible_receipts(header: bool, point: bool) -> bool:
    """Neither a header nor a point can deliver the other.

    post: __return__ == (header and point)
    """
    series = {"published_at_utc": DATES[0], "points": [{"published_at_utc": DATES[1]}]}
    dates = frozenset(d for d, include in zip(DATES[:2], (header, point)) if include)
    result = _delivered_row(series, "ot", dates)
    return bool(result and result["points"])


def inspection_candidate(missing: bool, adverse: bool, required: bool, hours: int) -> bool:
    """No inspection alternative on a gap, adverse point, mandatory inspection or excursion.

    pre: 0 <= hours <= 744
    post: __return__ == (not (missing or adverse or required) and hours == 0)
    """
    stream = dict(_MAIN, points=[dict(row) for row in _MAIN["points"][:2]])
    stream["intrusive_required_regardless_of_iow"] = required
    stream["points"][1]["monthly_excursion_hours"] = hours
    if adverse:
        stream["points"][0]["iow_status"] = "critical_exceedance"
    if missing:
        stream["points"].pop(0)
    return _visible_stream(stream, "T-11", instant(DATES[1]))["nii_eligible_as_of"]


def temperature_link(other_reactor: bool, duplicate: bool, wrong_date: bool) -> bool:
    """Only an unambiguous main reactor month can carry the estimate.

    post: __return__ == (not (other_reactor or duplicate or wrong_date))
    """
    model = dict(_ESTIMATE, points=[dict(_ESTIMATE["points"][1])])
    doc = {"asset_streams": [dict(_MAIN, points=_MAIN["points"][1:2])], "catalyst": model}
    if other_reactor:
        model["temperature_stream_id"] = _ISSUE[OT]["asset_streams"][1]["stream_id"]
    if duplicate:
        model["points"].append(model["points"][0])
    if wrong_date:
        model["points"][-1]["timestamp_utc"] = DATES[0]
    try:
        check_history(doc, _ISSUE[EQUIPMENT])
    except BundleRefused:
        return False
    return True


def workshop_label(dollars: int, labelled: bool) -> int | None:
    """A positive workshop value needs the assumption label before display.

    pre: -1 <= dollars <= 1000000000
    post: __return__ == (dollars * 100 if labelled and dollars > 0 else None)
    """
    scenario = dict(workshop_default_lpo_usd_per_day=dollars,
                    workshop_default_lpo_provenance=SCENARIO_ASSUMPTION if labelled else "DERIVED")
    try:
        return workshop_value(scenario).cents_per_day
    except ValueError:
        return None
