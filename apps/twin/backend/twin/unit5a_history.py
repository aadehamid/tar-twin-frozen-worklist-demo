"""Check publisher identities and monthly joins without importing either archived history."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

from twin.unit5a_access import instant
from twin.world_bundle_consumer import BundleRefused

MAIN = "IOW-5A-R5102-WABT"
GUARD = "IOW-5A-R5101-WABT"
SULFUR = "IOW-5A-E5104-SULFUR"
ASSUMPTION = "INHERITED_ASSUMPTION"
# Instrument identities, never readings or assumed process limits.
SIGNALS = {
    MAIN: ("R-5102", "TT-5202", "degC"),
    GUARD: ("R-5101", "TT-5221", "degC"),
    SULFUR: ("E-5104", "AI-5102", "ppmw"),
    "IOW-5A-H5101-COT": ("H-5101", "TT-5216", "degC"),
}
# A unit-wide total requires the modeled, derived and inherited streams.
MONITORED_EQUIPMENT = frozenset(tag for tag, _, _ in SIGNALS.values()) | {
    "E-5101A", "E-5101B", "C-5101", "K-5101", "D-5104", "D-5105", "D-5106",
}
MONTHS = {
    f"T-{12-i}": datetime(2027 + (3+i)//12, (3+i)%12 + 1, 1, tzinfo=timezone.utc)
    for i in range(13)
}


def _require(condition: Any, field: str) -> None:
    if not condition:
        raise BundleRefused(f"Invalid Unit 5A {field}")


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _names(values: Any) -> bool:
    return isinstance(values, list) and all(map(_text, values)) and len(values) == len(set(values))


def _number(value: Any) -> bool:
    if type(value) is int:
        return abs(value) <= 2**53 - 1  # Last exact integer that can reach the browser.
    return type(value) is float and math.isfinite(value)


def _date(value: Any, field: str) -> datetime:
    try:
        return instant(value)
    except (ValueError, TypeError):
        raise BundleRefused(f"Invalid Unit 5A {field} date") from None


def _publication(value: Any, field: str) -> None:
    """Receipt IDs contain the publisher's exact text. Never normalize a key to gain access."""
    message = f"{field} publication key (expected YYYY-MM-DDTHH:MM:SSZ)"
    published = _date(value, message)
    _require(published.isoformat(timespec="seconds").replace("+00:00", "Z") == value, message)


def check_publications(value: Any, field: str) -> None:
    """Also check schedule rows and nested ERP lifecycle events before serving a bundle."""
    if isinstance(value, list):
        for row in value:
            check_publications(row, field)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key == "published_at_utc" or key.endswith("_published_at_utc"):
                _publication(child, field)
            elif isinstance(child, (list, dict)):
                check_publications(child, field)


def scoped_roles(view: dict, principal_scope: dict) -> frozenset[str]:
    """A publisher role can narrow D23 access. An absent resource grants nothing."""
    _require(view.get("read_only") is True and view.get("view") == "unit5a_tar"
             and isinstance(view.get("allowed_roles"), list), "workforce view")
    caps = view.get("craft_daily_caps")
    _require(isinstance(caps, dict) and all(_text(k) and type(v) is int and v >= 0
                                            for k, v in caps.items()), "workforce limits")
    _require(isinstance(principal_scope, dict), "principal scope")
    scope = principal_scope.get("tar_p6", [])
    _require(_names(scope), "tar_p6 scope")
    roles, seen = set(), set()
    for row in view["allowed_roles"]:
        _require(isinstance(row, dict) and _text(row.get("role")) and row["role"] not in seen
                 and _names(row.get("canonical_roles")) and _names(row.get("person_ids")), "workforce role")
        seen.add(row["role"])
        if set(scope).intersection(row["canonical_roles"]):
            roles.add(row["role"])
    return frozenset(roles)


def _points(series: dict, field: str):
    _require(_names(series.get("allowed_roles")), f"{field} roles")
    _publication(series.get("published_at_utc"), field)
    _require(isinstance(series.get("points"), list), f"{field} points")
    seen = set()
    for row in series["points"]:
        _require(isinstance(row, dict), f"{field} point")
        label = row.get("month_label")
        _require(_text(label) and label in MONTHS and label not in seen, f"{field} month")
        seen.add(label)
        _require(_date(row.get("timestamp_utc"), field) == MONTHS[label], f"{field} observation")
        _publication(row.get("published_at_utc"), field)
        reason = row.get("not_established_reason")
        _require(reason is None or _text(reason), f"{field} reason")
        yield row


def _check_stream(row: dict, instruments: dict, equipment: set[str]) -> None:
    tag, instrument, unit = (row.get(k) for k in ("equipment_tag", "instrument_tag", "unit"))
    _require(all(map(_text, (tag, instrument, unit))) and tag in equipment, "stream equipment")
    identity = (tag, instrument, unit)
    stream_id = row["stream_id"]
    if stream_id in SIGNALS or tag in {s[0] for s in SIGNALS.values()}:
        _require(SIGNALS.get(stream_id) == identity, "stream identity")
    sensor = instruments.get(instrument, {})
    _require(sensor.get("parent_tag") == tag and sensor.get("unit") == unit, "stream instrument")
    opc = f"REFA.DHT.{instrument.replace('-', '_')}.PV"
    _require(row.get("opc_ua_tag") == opc and (not sensor.get("ot_tags") or opc in sensor["ot_tags"]), "stream tag")
    limits = row.get("instrument_range")
    _require(isinstance(limits, list) and len(limits) == 2 and all(map(_number, limits))
             and limits[0] < limits[1] and limits == sensor.get("range"), "stream range")
    bands = row.get("limits")
    _require(isinstance(bands, dict) and all(_number(bands.get(k)) for k in ("informational", "standard", "critical"))
             and bands["informational"] <= bands["standard"] <= bands["critical"], "stream limits")
    expected = {MAIN: "WORLD_MODEL", SULFUR: "WORLD_MODEL", GUARD: "DERIVED_FROM_WORLD_MODEL",
                "IOW-5A-H5101-COT": "DERIVED_FROM_WORLD_MODEL"}.get(stream_id, ASSUMPTION)
    _require("value_basis" not in row or row["value_basis"] == expected, "stream basis")
    _require(all(_text(row.get(k)) for k in ("metric_name", "iow_tier", "damage_mechanism", "physics_source")),
             "stream description")
    if "assessment_published_at_utc" in row:
        _publication(row["assessment_published_at_utc"], "stream assessment")
    for point in _points(row, "stream"):
        value = point.get("value")
        _require(value is None or (_number(value) and limits[0] <= value <= limits[1]), "stream reading")
        _require(point.get("iow_status") in (None, "normal", "informational_alert", "standard_exceedance",
                                              "critical_exceedance"), "stream status")
        hours = point.get("monthly_excursion_hours")
        _require(hours is None or (_number(hours) and hours >= 0), "stream hours")


def _index(rows: Any, field: str) -> dict[str, dict]:
    _require(isinstance(rows, list), field)
    indexed = {}
    for row in rows:
        _require(isinstance(row, dict) and _text(row.get("tag")) and row["tag"] not in indexed, field)
        indexed[row["tag"]] = row
    return indexed


def check_history(doc: dict, master: dict) -> None:
    """Reject ambiguous time series. A missing stream or estimate remains unknown."""
    equipment = set(_index(master.get("major_equipment"), "equipment"))
    instruments = _index(master.get("instruments"), "instruments")
    _require(isinstance(doc.get("asset_streams"), list), "streams")
    ids, tags = set(), set()
    for row in doc["asset_streams"]:
        _require(isinstance(row, dict) and _text(row.get("stream_id")) and row["stream_id"] not in ids,
                 "stream identifier")
        _check_stream(row, instruments, equipment)
        _require(row["equipment_tag"] not in tags, "stream equipment")
        ids.add(row["stream_id"])
        tags.add(row["equipment_tag"])
    if "catalyst" not in doc:
        return
    model = doc["catalyst"]
    _require(isinstance(model, dict) and model.get("unit_id") == "5A" and model.get("event_id") == "TAR-5A-2028"
             and model.get("controlling_equipment_tag") == "R-5102" and model.get("temperature_stream_id") == MAIN
             and MAIN in ids and model.get("provenance_class") == "ESTIMATED" and _text(model.get("model")),
             "catalyst identity")
    end = model.get("end_of_run_limit_degc")
    _require(end is None or _number(end), "catalyst temperature limit")
    for point in _points(model, "catalyst"):
        for key in ("elapsed_run_hours", "aging_rate_degc_per_1000h", "remaining_run_hours"):
            value = point.get(key)
            _require(value is None or (_number(value) and value >= 0), f"catalyst {key}")
