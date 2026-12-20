"""Contract and parity tests for the offline PPC Unit 5A modules in TAR."""
from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from twin import observable, unit5a_access, unit5a_cpm, unit5a_network_access

UPSTREAM = ROOT / "data/upstream"
CUTOFF = datetime(2028, 3, 15, tzinfo=UTC)
PINNED_ISSUED_NETWORK_SHA256 = "aa78c2508db1545fe00763a0f69abe2e3cfee2bcbf0ae0126e993930b11fbd0f"
PINNED_TRIAL_INPUT_SHA256 = "f62bc8ae4076c68eaf22623542536f7978fa53b9b2ebaa730087a2e681115be0"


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
    # Boundary checks just inside UTC range (both upper and lower).
    assert unit5a_access.instant("9999-12-31T18:59:59-05:00") == datetime(
        9999, 12, 31, 23, 59, 59, tzinfo=UTC
    )
    assert unit5a_access.instant("0001-01-01T05:00:00+05:00") == datetime(
        1, 1, 1, 0, 0, 0, tzinfo=UTC
    )
    dt = unit5a_access.instant("2028-03-15T00:00:00.000001+00:01")
    assert dt == datetime(2028, 3, 14, 23, 59, 0, 1, tzinfo=UTC)
    assert dt - datetime(2028, 3, 14, 23, 59, 0, 0, tzinfo=UTC) == timedelta(microseconds=1)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        123,
        "",
        "2028-03-15",
        "2028-03-15T12:00:00",
        "2028-03-15T12:00:00z",
        "2028-03-15T12:00:00.Z",
        "2028-03-15T12:00:00.1234567Z",
        "2028-03-15T12:00:00,1234567Z",
        "2028-03-15T12:00:00.123456789+00:00",
        "2028-03-15T12:00:00+00",
        "2028-03-15T12:00:00+01:99",
        "2028-03-15T12:00:00+24:00",
        "2028-03-15T12:00:00-24:00",
        "9999-12-31T23:59:59-05:00",
        "0001-01-01T00:00:00+05:00",
    ],
)
def test_instant_rejects_naive_submicrosecond_malformed_and_overflow(bad):
    with pytest.raises(ValueError):
        unit5a_access.instant(bad)


def test_observable_parse_aware_utc_matches_strict_bounds_and_allows_lowercase_z():
    assert observable._parse_aware_utc("2028-03-15T00:00:00z") == datetime(2028, 3, 15, 0, 0, tzinfo=UTC)
    assert observable._parse_aware_utc("2028-03-15T00:00:00.123456+00:00") == datetime(
        2028, 3, 15, 0, 0, 0, 123456, tzinfo=UTC
    )
    for bad in (
        None,
        "2028-03-15T00:00:00",
        "2028-03-15T00:00:00.0000009Z",
        "2028-03-15T00:00:00,1234567z",
        "9999-12-31T23:59:59-05:00",
        "0001-01-01T00:00:00+05:00",
        "2028-03-15T12:00:00+24:00",
    ):
        assert observable._parse_aware_utc(bad) is None


def test_delivered_fails_closed_on_submicrosecond_or_overflow_timestamps():
    valid_pub = "2028-03-14T00:00:00Z"
    submicro_pub = "2028-03-15T00:00:00.0000009Z"
    history = {
        "context": dict(unit5a_access.CONTEXT),
        "grants": {
            "principal-tar-planner": [
                {
                    "role": "Planner",
                    "recorded_at_utc": "2028-03-01T00:00:00Z",
                    "start_utc": "2028-03-01T00:00:00Z",
                    "end_utc": None,
                    "effect": "allow",
                }
            ]
        },
        "deliveries": {
            "schedule": {
                valid_pub: {
                    "source_recorded_at_utc": "2028-03-01T00:00:00Z",
                    "receipts": {
                        "Planner": {
                            "receipt_id": unit5a_access.receipt_id("schedule", valid_pub, "Planner"),
                            "available_at_utc": "2028-03-14T12:00:00Z",
                        }
                    },
                },
                submicro_pub: {
                    "source_recorded_at_utc": "2028-03-01T00:00:00Z",
                    "receipts": {
                        "Planner": {
                            "receipt_id": unit5a_access.receipt_id("schedule", submicro_pub, "Planner"),
                            "available_at_utc": "2028-03-15T00:00:00Z",
                        }
                    },
                },
            }
        },
    }
    # Sub-microsecond batch is excluded; valid control batch is still delivered.
    assert unit5a_access.delivered(
        history, "principal-tar-planner", "Planner", "schedule", CUTOFF
    ) == frozenset({valid_pub})

    overflow_history = deepcopy(history)
    overflow_history["grants"]["principal-tar-planner"][0]["recorded_at_utc"] = "0001-01-01T00:00:00+05:00"
    with pytest.raises(PermissionError):
        unit5a_access.delivered(overflow_history, "principal-tar-planner", "Planner", "schedule", CUTOFF)


def test_unit5a_access_is_standalone_stdlib_module():
    src = ROOT / "apps/twin/backend/twin/unit5a_access.py"
    spec = importlib.util.spec_from_file_location("_tar_unit5a_access_standalone", src)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    assert mod.instant("2028-03-15T12:00:00Z").tzinfo == timezone.utc
    with pytest.raises(ValueError):
        mod.instant("2028-03-15T12:00:00.1234567Z")


def test_read_offline_trial_matches_read_offline_network_and_pinned_digests():
    source = UPSTREAM / "unit5a-v2"
    path = UPSTREAM / "unit5a-network.json"
    network_only = unit5a_network_access.read_offline_network(
        path,
        expected_sha256=PINNED_ISSUED_NETWORK_SHA256,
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
    assert expected_digest == PINNED_TRIAL_INPUT_SHA256
    assert unit5a_cpm.trial_input_digest(plan) == PINNED_TRIAL_INPUT_SHA256
    assert network["trial_input_sha256"] == PINNED_TRIAL_INPUT_SHA256


def test_read_offline_trial_rejects_cutoff_tamper_unlisted_file_and_symlink(tmp_path):
    source = tmp_path / "unit5a-v2"
    path = tmp_path / "unit5a-network.json"
    shutil.copytree(UPSTREAM / "unit5a-v2", source)
    shutil.copyfile(UPSTREAM / "unit5a-network.json", path)

    # Pre-publication cutoff must fail closed.
    with pytest.raises(PermissionError):
        unit5a_network_access.read_offline_trial(
            path, source=source, cutoff=datetime(2028, 1, 1, tzinfo=UTC)
        )

    # Tampered network file fails digest pin.
    original = path.read_bytes()
    doc = json.loads(original)
    doc["tasks"][0]["assignments"][0]["people"] = 99
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        unit5a_network_access.read_offline_trial(path, source=source, cutoff=CUTOFF)
    path.write_bytes(original)

    # Unlisted file in source directory is rejected.
    extra = source / "unlisted.json"
    extra.write_text("{}")
    with pytest.raises(ValueError):
        unit5a_network_access.read_offline_trial(path, source=source, cutoff=CUTOFF)
    extra.unlink()

    # Symlinked network path and symlinked source directory are rejected.
    link_path = tmp_path / "network-link.json"
    link_path.symlink_to(path)
    with pytest.raises((PermissionError, ValueError)):
        unit5a_network_access.read_offline_trial(link_path, source=source, cutoff=CUTOFF)

    link_source = tmp_path / "source-link"
    link_source.symlink_to(source)
    with pytest.raises((PermissionError, ValueError)):
        unit5a_network_access.read_offline_trial(path, source=link_source, cutoff=CUTOFF)


def test_simulate_with_exact_starts_vector_and_adversarial_rejections():
    source = UPSTREAM / "unit5a-v2"
    path = UPSTREAM / "unit5a-network.json"
    network, plan = unit5a_network_access.read_offline_trial(path, source=source, cutoff=CUTOFF)
    issued = unit5a_cpm.simulate(network, plan)
    starts = {k: w.first for k, w in issued.windows.items()}

    # Independent pinned schedule checks on the issued baseline.
    assert list(issued.windows["ACT-5A-210"].load.keys()) == [24, 26, 28]
    assert issued.windows["ACT-5A-260"].last == 56
    assert plan["total_shifts"] == 56

    # Replaying issued starts matches full loads, clears backward-pass float, and preserves coverage gaps.
    replayed = unit5a_cpm.simulate(network, plan, starts=starts)
    assert {k: w.load for k, w in replayed.windows.items()} == {k: w.load for k, w in issued.windows.items()}
    assert all(w.float_shifts is None for w in replayed.windows.values())
    assert replayed.coverage_gaps == issued.coverage_gaps
    assert replayed.holds == issued.holds

    # Non-identity valid move: shift ACT-5A-210 (float=16, step=2) from 24 to 26.
    moved = unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-5A-210": 26})
    assert list(moved.windows["ACT-5A-210"].load.keys()) == [26, 28, 30]
    assert moved.windows["ACT-5A-210"].drivers == ()
    assert moved.windows["ACT-5A-210"].float_shifts is None
    assert moved.windows["ACT-5A-210"].load == {
        shift + 2: people for shift, people in issued.windows["ACT-5A-210"].load.items()
    }

    # Dependency checks:
    # - SS-only link (ACT-5A-030 -> ACT-5A-080, lag 2) releases at shift 6.
    # - FS link (ACT-5A-100 -> ACT-5A-110) releases at shift 23.
    # - Unmask SS partial handoff (ACT-5A-080 -> ACT-5A-100, lag 2, required_person_shifts=32):
    #   on the issued baseline ACT-5A-030 FS and ACT-5A-080 SS both release at 8, so shift
    #   ACT-5A-080 to 7 (and ACT-5A-090 to 9) while holding ACT-5A-030 fixed; FS permits 8,
    #   but SS demands 9.
    assert starts["ACT-5A-080"] == 6
    assert starts["ACT-5A-100"] == 8
    assert starts["ACT-5A-110"] == 23
    with pytest.raises(ValueError, match="Invalid start for ACT-5A-080"):
        unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-5A-080": 5})
    with pytest.raises(ValueError, match="Invalid start for ACT-5A-100"):
        unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-5A-080": 7, "ACT-5A-090": 9})
    with pytest.raises(ValueError, match="Invalid start for ACT-5A-110"):
        unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-5A-110": 22})

    # Exact horizon boundary: w.last == 56 passes, w.last == 57 fails.
    assert issued.windows["ACT-5A-260"].first == 54
    assert issued.windows["ACT-5A-260"].last == 56
    with pytest.raises(ValueError, match="exceed the issued horizon"):
        unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-5A-260": 55})

    # Root not_before_shift check (ACT-5A-010 has zero predecessors).
    assert starts["ACT-5A-010"] == 1
    with pytest.raises(ValueError, match="Invalid start for ACT-5A-010"):
        unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-5A-010": 0})

    # Missing key, extra key, empty dict, and non-dict.
    missing = dict(starts)
    del missing["ACT-5A-010"]
    for bad_starts in (missing, starts | {"ACT-EXTRA": 1}, {}, []):
        with pytest.raises(ValueError, match="without a second trial"):
            unit5a_cpm.simulate(network, plan, starts=bad_starts)

    # Combined with valid delay, valid loss, or non-current basis.
    valid_loss = ("ACT-5A-080", 1, "both")
    assert unit5a_cpm.simulate(network, plan, loss=valid_loss).windows["ACT-5A-080"].last > issued.windows["ACT-5A-080"].last
    with pytest.raises(ValueError, match="without a second trial"):
        unit5a_cpm.simulate(network, plan, delay=("ACT-5A-010", 1), starts=starts)
    with pytest.raises(ValueError, match="without a second trial"):
        unit5a_cpm.simulate(network, plan, loss=valid_loss, starts=starts)
    with pytest.raises(ValueError, match="without a second trial"):
        unit5a_cpm.simulate(network, plan, basis="baseline", starts=starts)

    # Type check rejects bool even though isinstance(True, int) is True.
    with pytest.raises(ValueError, match="Invalid start"):
        unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-5A-010": True})

    # Off-grid start for a step=2 night-rotation task (ACT-5A-210).
    assert network["calendar_steps"][
        next(t["calendar_id"] for t in network["tasks"] if t["activity_id"] == "ACT-5A-210")
    ] == 2
    with pytest.raises(ValueError, match="Invalid start for ACT-5A-210"):
        unit5a_cpm.simulate(network, plan, starts=starts | {"ACT-5A-210": 25})
