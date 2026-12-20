"""Optional bounded CrossHair checks for PPC-synced Unit 5A timestamp and CPM helpers.

These are finite test bounds, not unbounded formal proofs. See docs/verification.md
for what each contract checks, what it omits, and how to run it.
"""
from __future__ import annotations

from datetime import UTC

from twin.unit5a_access import instant
from twin.unit5a_cpm import Window, _calculate


def instant_preserves_utc_second(second: int) -> bool:
    """Check one fixed UTC timestamp template across integer seconds 0 through 59.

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
        and dt.microsecond == 0
    )


def instant_preserves_utc_hour(hour: int) -> bool:
    """Check one fixed UTC timestamp template across integer hours 0 through 23.

    pre: 0 <= hour <= 23
    post: __return__
    """
    raw = f"2028-03-15T{hour:02d}:34:00Z"
    dt = instant(raw)
    return (
        dt.tzinfo == UTC
        and dt.year == 2028
        and dt.month == 3
        and dt.day == 15
        and dt.hour == hour
        and dt.minute == 34
        and dt.second == 0
        and dt.microsecond == 0
    )


def instant_preserves_utc_minute(minute: int) -> bool:
    """Check one fixed UTC timestamp template across integer minutes 0 through 59.

    pre: 0 <= minute <= 59
    post: __return__
    """
    raw = f"2028-03-15T12:{minute:02d}:00Z"
    dt = instant(raw)
    return (
        dt.tzinfo == UTC
        and dt.year == 2028
        and dt.month == 3
        and dt.day == 15
        and dt.hour == 12
        and dt.minute == minute
        and dt.second == 0
        and dt.microsecond == 0
    )


def instant_rejects_seven_fractional_digits(digit: int) -> bool:
    """Check 10 fixed 7-digit dot-Z strings (digit 0 through 9) raise ValueError.

    Does not cover 8 or more digits, comma decimals, non-Z offsets, or arbitrary inputs.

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
    """Check 24 fixed naive ISO strings (hour 0 through 23) raise ValueError.

    Does not cover space separators, HH:MM, fractional seconds, or date-only inputs.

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
    """Check 17 integer starts (-4 through 12) on a single-task, zero-link night calendar.

    Even starts >= 2 match the aligned start (not_before_shift=1, step=2). Does not
    cover dependency links, multi-shift spans, or simulate()'s horizon ceiling.

    pre: -4 <= requested <= 12
    post: __return__
    """
    network = {
        "calendar_steps": {"CAL-NIGHT": 2},
        "start_activity": "A1",
        "handback_activity": "A1",
        "tasks": [
            {
                "activity_id": "A1",
                "calendar_id": "CAL-NIGHT",
                "not_before_shift": 1,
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
    return (
        valid
        and isinstance(w, Window)
        and w.first == requested
        and w.last == requested
        and w.load == {requested: 2}
        and w.drivers == ()
        and w.float_shifts is None
    )
