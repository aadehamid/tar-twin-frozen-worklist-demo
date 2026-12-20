"""Contract and parity tests for the offline PPC Unit 5A modules in TAR."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from twin import unit5a_access, unit5a_cpm, unit5a_network_access

UPSTREAM = ROOT / "data/upstream"
CUTOFF = datetime(2028, 3, 15, tzinfo=UTC)


def test_instant_accepts_valid_aware_timestamps_and_normalizes_utc():
    assert unit5a_access.instant("2028-03-15T12:00:00Z") == datetime(2028, 3, 15, 12, 0, 0, tzinfo=UTC)
    assert unit5a_access.instant("2028-03-15 12:00:00+02:00") == datetime(2028, 3, 15, 10, 0, 0, tzinfo=UTC)
    assert unit5a_access.instant("2028-03-15T12:00:00.123456Z") == datetime(
        2028, 3, 15, 12, 0, 0, 123456, tzinfo=UTC
    )
    assert unit5a_access.instant("2028-03-15t12:00:00,5-0500") == datetime(
        2028, 3, 15, 17, 0, 0, 500000, tzinfo=UTC
    )
    assert unit5a_access.instant("  2028-03-15T00:00Z  ") == datetime(2028, 3, 15, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        123,
        "",
        "2028-03-15",
        "2028-03-15T12:00:00",
        "2028-03-15T12:00:00.1234567Z",
        "2028-03-15T12:00:00.123456789+00:00",
        "2028-03-15T12:00:00+00",
        "2028-03-15T12:00:00+01:99",
        "9999-12-31T23:59:59-05:00",
    ],
)
def test_instant_rejects_naive_submicrosecond_malformed_and_overflow(bad):
    with pytest.raises(ValueError):
        unit5a_access.instant(bad)


def test_unit5a_access_is_standalone_stdlib_module():
    src = ROOT / "apps/twin/backend/twin/unit5a_access.py"
    spec = importlib.util.spec_from_file_location("_tar_unit5a_access_standalone", src)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    assert mod.instant("2028-03-15T12:00:00Z").tzinfo == timezone.utc
    with pytest.raises(ValueError):
        mod.instant("2028-03-15T12:00:00.1234567Z")


def test_read_offline_trial_matches_read_offline_network_and_digest():
    source = UPSTREAM / "unit5a-v2"
    path = UPSTREAM / "unit5a-network.json"
    network_only = unit5a_network_access.read_offline_network(
        path,
        expected_sha256=unit5a_network_access.ISSUED_SHA256,
        source=source,
        role="Planner",
        cutoff=CUTOFF,
    )
    network, plan = unit5a_network_access.read_offline_trial(path, source=source, cutoff=CUTOFF)
    assert network == network_only
    assert len(network["tasks"]) == 26
    assert len(plan["activities"]) == 26
    assert set(plan.keys()) == {
        "baseline_id",
        "window_start_utc",
        "shift_hours",
        "total_shifts",
        "logistics_objects",
        "permits",
        "shift_reviews",
        "activities",
    }
    expected_digest = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    assert unit5a_cpm.trial_input_digest(plan) == expected_digest
    assert network["trial_input_sha256"] == expected_digest


def test_simulate_with_exact_starts_vector_and_adversarial_rejections():
    source = UPSTREAM / "unit5a-v2"
    path = UPSTREAM / "unit5a-network.json"
    network, plan = unit5a_network_access.read_offline_trial(path, source=source, cutoff=CUTOFF)
    issued = unit5a_cpm.simulate(network, plan)
    starts = {k: w.first for k, w in issued.windows.items()}
    replayed = unit5a_cpm.simulate(network, plan, starts=starts)
    assert {k: w.first for k, w in replayed.windows.items()} == starts
    assert sum(row["unfilled"] for row in replayed.coverage_gaps) == sum(
        row["unfilled"] for row in issued.coverage_gaps
    )
    assert replayed.holds == issued.holds

    # Missing key and extra key
    missing = dict(starts)
    first_key = next(iter(missing))
    del missing[first_key]
    with pytest.raises(ValueError, match="without a second trial"):
        unit5a_cpm.simulate(network, plan, starts=missing)
    with pytest.raises(ValueError, match="without a second trial"):
        unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-EXTRA": 1})

    # Combined with another trial or non-current basis
    with pytest.raises(ValueError, match="without a second trial"):
        unit5a_cpm.simulate(network, plan, delay=(first_key, 1), starts=starts)
    with pytest.raises(ValueError, match="without a second trial"):
        unit5a_cpm.simulate(network, plan, basis="baseline", starts=starts)

    # Type check rejects bool even though isinstance(True, int) is True
    with pytest.raises(ValueError, match="Invalid start"):
        unit5a_cpm.simulate(network, plan, starts=starts | {first_key: True})

    # Early start below released window
    with pytest.raises(ValueError, match="Invalid start"):
        unit5a_cpm.simulate(network, plan, starts=starts | {first_key: starts[first_key] - 1})

    # Horizon overrun (shift all starts uniformly past total_shifts so dependencies stay valid)
    shift_delta = plan["total_shifts"] + (plan["total_shifts"] % 2)
    with pytest.raises(ValueError, match="exceed the issued horizon"):
        unit5a_cpm.simulate(network, plan, starts={k: v + shift_delta for k, v in starts.items()})

    # Off-grid start for a single-rotation task (step == 2)
    single_rot = next(
        (t["activity_id"] for t in network["tasks"] if network["calendar_steps"][t["calendar_id"]] == 2),
        None,
    )
    assert single_rot is not None
    with pytest.raises(ValueError, match="Invalid start"):
        unit5a_cpm.simulate(network, plan, starts=starts | {single_rot: starts[single_rot] + 1})


def test_instant_handles_negative_offset_in_range():
    # Boundary check just below UTC overflow.
    assert unit5a_access.instant("9999-12-31T18:59:59-05:00") == datetime(
        9999, 12, 31, 23, 59, 59, tzinfo=UTC
    )
    # Check that an exact microsecond offset resolves accurately.
    dt = unit5a_access.instant("2028-03-15T00:00:00.000001+00:01")
    assert dt == datetime(2028, 3, 14, 23, 59, 0, 1, tzinfo=UTC)
    assert dt - datetime(2028, 3, 14, 23, 59, 0, 0, tzinfo=UTC) == timedelta(microseconds=1)
