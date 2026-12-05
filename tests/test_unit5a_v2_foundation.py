"""Acceptance tests for TAR Foundation: vendored unit5a-v2/ verifier, IdentityCrosswalk, and eval_experiment.py."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
if str(TWIN_BACKEND) not in sys.path:
    sys.path.insert(0, str(TWIN_BACKEND))


def test_verify_upstream_unit5a_v2_cli_passes_offline():
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "verify_upstream_unit5a_v2.py"), "--repo", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"verify_upstream_unit5a_v2 failed:\n{proc.stdout}\n{proc.stderr}"
    assert "4/4" in proc.stdout


def test_upstream_v2_loader_and_identity_crosswalk():
    from twin.contracts import ConnectorEnvelope, UpstreamV2BundleLoader, build_identity_crosswalk

    loader = UpstreamV2BundleLoader(REPO_ROOT / "data" / "upstream" / "unit5a-v2")
    assert loader.manifest["bundle_id"] == "unit5a-v2"
    assert loader.manifest["provenance"] == "SYNTHETIC"
    assert len(loader.ot["asset_streams"]) == 11
    assert len(loader.erp["purchase_orders"]) == 10
    assert len(loader.schedule["activities"]) >= 24
    assert len(loader.people["authorities"]) >= 6

    env = loader.make_envelope(source_system="ppc_erpnext_projection", source_record_id="PO-REF-A-2027-0101", source_updated_at="2028-02-15T00:00:00Z")
    assert isinstance(env, ConnectorEnvelope)
    assert env.data_mode == "ppc_projection_v2"
    assert env.provenance == "SYNTHETIC"

    crosswalk = build_identity_crosswalk(REPO_ROOT / "data")
    assert len(crosswalk) == 32
    r5102 = crosswalk["R-5102"]
    assert r5102.canonical_tag == "R-5102"
    assert r5102.floc_id
    assert "REFA.DHT.TT_5202.PV" in r5102.opc_ua_tags
    assert "REFA-U5A-MAT-001" in r5102.erp_item_codes
    assert "ACT-5A-100" in r5102.p6_activity_ids
    assert "ENV-510-02" in r5102.isolation_envelope_ids

    e5101b = crosswalk["E-5101B"]
    assert "REFA-U5A-MAT-002" in e5101b.erp_item_codes
    assert "ACT-5A-130" in e5101b.p6_activity_ids


def test_eval_experiment_deterministic_matcher_benchmark(tmp_path: Path):
    log_path = tmp_path / "experiments.jsonl"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "eval_experiment.py"),
            "--repo",
            str(REPO_ROOT),
            "--target",
            "matcher",
            "--log-jsonl",
            str(log_path),
            "--skip-checks",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"eval_experiment failed:\n{proc.stdout}\n{proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["target"] == "matcher"
    assert payload["metric_name"] == "exact_match_f1"
    assert 0.5 <= payload["metric_value"] <= 1.0
    assert payload["secondary_metrics"]["total_requests"] == 200
    assert log_path.is_file()
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["metric_value"] == payload["metric_value"]


def test_synthetic_filter_allows_full_ppc_v2_ids_but_blocks_standalone_tags():
    iw_backend = REPO_ROOT / "apps" / "impactweb" / "backend"
    if str(iw_backend) not in sys.path:
        sys.path.insert(0, str(iw_backend))
    from impactweb.filter import assert_synthetic_text

    assert_synthetic_text("PO-REF-A-2027-0101 MFG-WO-2028-5101 ACT-2025-01 TAR-5A-2032")
    for blocked in ("A-2027", "WO-2028", "ACT-2025"):
        with pytest.raises(ValueError):
            assert_synthetic_text(f"Unexpected standalone tag {blocked}")


def test_upstream_v2_loader_rejects_manifest_pin_mismatch():
    from twin.contracts import UpstreamV2BundleLoader

    with pytest.raises(ValueError):
        UpstreamV2BundleLoader(REPO_ROOT / "data" / "upstream" / "unit5a-v2", expected_manifest_sha256="0" * 64)

