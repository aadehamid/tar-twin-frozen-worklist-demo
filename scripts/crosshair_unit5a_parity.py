"""Optional CrossHair contracts for PPC-synced Unit 5A timestamp and CPM bounds."""
from __future__ import annotations

from datetime import UTC

from twin.unit5a_access import instant
from twin.unit5a_cpm import Window, _calculate


def instant_preserves_utc_second(second: int) -> bool:
    """Valid UTC seconds round-trip through instant() without loss.

    pre: 0 <= second <= 59
    post: __return__
    """
    raw = f"2028-03-15T12:34:{second:02d}Z"
    dt = instant(raw)
    return (
        dt.tzinfo == UTC
        and dt.year == 2028
        and dt.month == 3
        and dt.day == 15
        and dt.hour == 12
        and dt.minute == 34
        and dt.second == second
    )


def instant_preserves_utc_hour(hour: int) -> bool:
    """Valid UTC hours round-trip through instant().

    pre: 0 <= hour <= 23
    post: __return__
    """
    raw = f"2028-03-15T{hour:02d}:34:00Z"
    dt = instant(raw)
    return dt.tzinfo == UTC and dt.hour == hour and dt.minute == 34


def instant_preserves_utc_minute(minute: int) -> bool:
    """Valid UTC minutes round-trip through instant().

    pre: 0 <= minute <= 59
    post: __return__
    """
    raw = f"2028-03-15T12:{minute:02d}:00Z"
    dt = instant(raw)
    return dt.tzinfo == UTC and dt.hour == 12 and dt.minute == minute


def instant_rejects_seven_fractional_digits(digit: int) -> bool:
    """Sub-microsecond timestamps always raise ValueError instead of truncating.

    pre: 0 <= digit <= 9
    post: __return__
    """
    raw = f"2028-03-15T12:00:00.123456{digit}Z"
    try:
        instant(raw)
    except ValueError:
        return True
    return False


def instant_rejects_naive_hour(hour: int) -> bool:
    """Naive timestamps without a timezone always raise ValueError.

    pre: 0 <= hour <= 23
    post: __return__
    """
    raw = f"2028-03-15T{hour:02d}:00:00"
    try:
        instant(raw)
    except ValueError:
        return True
    return False


def starts_rejects_early_or_off_grid(requested: int) -> bool:
    """On a step=2 task with not_before_shift=1, aligned start is 2 and only even starts >= 2 pass.

    pre: -4 <= requested <= 12
    post: __return__
    """
    network = {
        "calendar_steps": {"CAL-DAY": 2},
        "start_activity": "A1",
        "handback_activity": "A1",
        "tasks": [
            {
                "activity_id": "A1",
                "calendar_id": "CAL-DAY",
                "not_before_shift": 1,
                "duration_shifts": 1,
                "assignments": [{"trade": "boilermaker", "people": 2}],
            }
        ],
        "links": [],
    }
    activities = [
        {
            "activity_id": "A1",
            "baseline_start_shift": 2,
            "baseline_finish_shift": 2,
            "current_start_shift": 2,
            "current_finish_shift": 2,
            "primary_craft": "boilermaker",
            "headcount_per_shift": 2,
        }
    ]
    valid = requested >= 2 and (requested % 2 == 0)
    try:
        plan = _calculate(network, activities, starts={"A1": requested})
    except ValueError:
        return not valid
    w = plan["A1"]
    return valid and isinstance(w, Window) and w.first == requested
