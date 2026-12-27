"""Bounded checks of the real Unit 5A reader and display decisions. See docs/verification.md."""

from types import SimpleNamespace

from twin.observable import EvidenceUnavailable, _delivered_row
from twin.telemetry_iow import OtHistorianClient, _visible_stream
from twin.unit5a_access import CONTEXT, instant, receipt_id
from twin.unit5a_history import check_history, check_publications, scoped_roles
from twin.world_bundle import SCENARIO_ASSUMPTION, OutageValue, Unit5A, workshop_value
from twin.world_bundle_consumer import BundleRefused
from world_bundle_example import DATES, EQUIPMENT, OT, unit5a

_ISSUE = unit5a()
_MAIN = _ISSUE[OT]["asset_streams"][0]
_ESTIMATE = _ISSUE[OT]["catalyst"]


def resource_scope(has_resource: bool, mapped: bool, other_resource: bool, writable: bool, duplicate: bool) -> bool:
    """Only a canonical role on tar_p6 may grant a local mapping.

    post: __return__ == (has_resource and mapped and not writable and not duplicate)
    """
    view = dict(view="unit5a_tar", read_only=not writable, craft_daily_caps={},
                allowed_roles=[dict(role="Planner", canonical_roles=["Engineer"] if mapped else [], person_ids=[])])
    grant = {"ot_history": ["Engineer"] if other_resource else []}
    if has_resource:
        grant["tar_p6"] = ["Engineer"]
    if duplicate:
        view["allowed_roles"].append(view["allowed_roles"][0])
    try:
        return "Planner" in scoped_roles(view, grant)
    except BundleRefused:
        return False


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


def temperature_link(other_reactor: bool, duplicate: bool, wrong_date: bool, wrong_tag: bool, derived: bool) -> bool:
    """Only an unambiguous main reactor month can carry the estimate.

    post: __return__ == (not (other_reactor or duplicate or wrong_date or wrong_tag or derived))
    """
    model = dict(_ESTIMATE, points=[dict(_ESTIMATE["points"][1])])
    doc = {"asset_streams": [dict(_MAIN, points=_MAIN["points"][1:2])], "catalyst": model}
    if wrong_tag:
        model["controlling_equipment_tag"] = "R-5101"
    if derived:
        model["provenance_class"] = "DERIVED"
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


def inspection_observation(second: bool, change: int) -> bool:
    """Vary either month of an otherwise complete and normal pair.

    pre: 0 <= change <= 10
    post: __return__ == (change == 0 or change == 10)
    """
    stream = dict(_MAIN, points=[dict(row) for row in _MAIN["points"][:2]],
                  intrusive_required_regardless_of_iow=False)
    row = stream["points"][1 if second else 0]
    if change == 1:
        row["iow_status"] = "critical_exceedance"
    elif change == 2:
        row["iow_status"] = "standard_exceedance"
    elif change == 3:
        row["iow_status"] = "informational_alert"
    elif change == 4:
        row["iow_status"] = None
    elif change == 5:
        row["value"] = None
    elif change == 6:
        row["monthly_excursion_hours"] = None
    elif change == 7:
        row["value"] = stream["limits"]["standard"] + 1
    elif change == 8:
        row["monthly_excursion_hours"] = 1
    elif change == 9:
        stream["points"].remove(row)
    elif change == 10:
        row["value"] = stream["limits"]["standard"]
    return _visible_stream(stream, "T-11", instant(DATES[1]))["nii_eligible_as_of"]


def estimate_fields(field: int, example: int) -> bool:
    """A gap and zero are valid. A boolean and a negative estimate are invalid.

    pre: 0 <= field <= 2
    pre: 0 <= example <= 4
    post: __return__ == (example <= 2)
    """
    point = dict(_ESTIMATE["points"][1])
    field_name = ("elapsed_run_hours", "aging_rate_degc_per_1000h", "remaining_run_hours")[field]
    point[field_name] = (None, 0, 1.5, False, -1)[example]
    doc = dict(asset_streams=[dict(_MAIN, points=_MAIN["points"][1:2])],
               catalyst=dict(_ESTIMATE, points=[point]))
    try:
        check_history(doc, _ISSUE[EQUIPMENT])
    except BundleRefused:
        return False
    return True


def publication_key(variant: int, field: int) -> bool:
    """An alias for the same instant cannot serve as a publication key.

    pre: 0 <= variant <= 3 and 0 <= field <= 2
    post: __return__ == (variant == 0)
    """
    key = ("published_at_utc", "assessment_published_at_utc", "status_published_at_utc")[field]
    stamp = DATES[0][:-1] + ("Z", ".000000Z", "+00:00", ".1Z")[variant]
    try:
        check_publications({"nested": [{key: stamp}]}, "sample")
    except BundleRefused:
        return False
    return True


class _DatedHistorian(OtHistorianClient):
    """Supply the dated policy, clock and one series in memory. Use the normal delivery code."""

    def __init__(self, batches: dict, denied: bool):
        grant = dict(role="Planner", recorded_at_utc=DATES[0], start_utc=DATES[0], end_utc=None, effect="allow")
        grants = [grant, dict(grant, effect="deny")] if denied else [grant]
        history = dict(context=CONTEXT, offline_principals={"Planner": "example"},
                       grants={"example": grants}, deliveries={"ot": batches})
        self._v2_loader = SimpleNamespace(manifest={"access_history": history})
        series = dict(_MAIN, points=_MAIN["points"][2:3], assessment_published_at_utc=DATES[1],
                      nii_rationale="Review")
        doc = dict(asset_streams=[series], catalyst=dict(_ESTIMATE, points=_ESTIMATE["points"][2:3]))
        self.world = Unit5A("example", "example", OutageValue(1, "DERIVED"), {OT: doc},
                            DATES[2], frozenset({"Planner"}), "0" * 64)
        self.live_ppc_url = self._observable_reader = None
        self.ppc_role = "Planner"

    def observation_date(self, month):
        assert month == "T-10"
        return DATES[2], instant(DATES[2])


def estimate_delivery(header: bool, assessment: bool, point: bool, alias: bool, denied: bool) -> tuple:
    """The selected month, assessment and header need separate dated batches.

    post: __return__[0] == (header and not denied)
    post: __return__[1] == (header and assessment and not denied)
    post: __return__[2] == (header and point and not alias and not denied)
    post: __return__[3] == (header and not denied)
    post: __return__[4] == (header and point and not alias and not denied)
    """
    batches = {}
    for date, include in zip(DATES[:3], (header, assessment, point)):
        if include:
            key = date.replace("Z", ".000000Z") if date == DATES[2] and alias else date
            receipt = dict(receipt_id=receipt_id("ot", key, "Planner"), available_at_utc=date)
            batches[key] = dict(source_recorded_at_utc=date, receipts={"Planner": receipt})
    client = _DatedHistorian(batches, denied)
    try:
        rows = client.rows("ot", "T-10")
    except EvidenceUnavailable:
        rows = []
    try:
        model, estimate = client._estimate("T-10")
    except EvidenceUnavailable:
        model, estimate = {}, {}
    return (bool(rows), bool(rows and rows[0].get("nii_rationale")),
            bool(rows and rows[0]["points"]), bool(model), bool(estimate))
