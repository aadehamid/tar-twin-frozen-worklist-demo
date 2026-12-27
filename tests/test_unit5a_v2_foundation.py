"""Acceptance tests for TAR Foundation: vendored unit5a-v2/ verifier, IdentityCrosswalk, and eval_experiment.py."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
if str(TWIN_BACKEND) not in sys.path:
    sys.path.insert(0, str(TWIN_BACKEND))


@pytest.mark.parametrize("flags", [(), ("-I", "-S")], ids=["normal", "standard-library-only"])
def test_verify_upstream_unit5a_v2_cli_passes_offline(flags):
    proc = subprocess.run(
        [sys.executable, *flags, str(REPO_ROOT / "scripts" / "verify_upstream_unit5a_v2.py"), "--repo", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"verify_upstream_unit5a_v2 failed:\n{proc.stdout}\n{proc.stderr}"
    assert "4/4" in proc.stdout


def test_upstream_v2_loader_and_identity_crosswalk_match_dexpi_and_ice():
    from twin.contracts import ConnectorEnvelope, UpstreamV2BundleLoader, build_identity_crosswalk

    loader = UpstreamV2BundleLoader(REPO_ROOT / "data" / "upstream" / "unit5a-v2")
    assert loader.manifest["bundle_id"] == "unit5a-v2"
    assert loader.manifest["provenance"] == "SYNTHETIC"
    assert len(loader.ot["asset_streams"]) == 11
    assert len(loader.erp["purchase_orders"]) == 10
    assert len(loader.schedule["activities"]) >= 24
    assert len(loader.people["authorities"]) >= 6

    env = loader.make_envelope(
        source_system="ppc_erpnext_projection",
        source_record_id="PO-REF-A-2027-0101",
        source_updated_at="2028-02-15T00:00:00Z",
    )
    assert isinstance(env, ConnectorEnvelope)
    assert env.data_mode == "ppc_projection_v2"
    assert env.provenance == "SYNTHETIC"

    crosswalk = build_identity_crosswalk(REPO_ROOT / "data")
    assert len(crosswalk) == 32

    # Verify real DEXPI XML IDs (not synthetic prefixes)
    r5102 = crosswalk["R-5102"]
    assert r5102.dexpi_id == "R_5102"
    assert r5102.floc_id
    assert "REFA.DHT.TT_5202.PV" in r5102.opc_ua_tags
    assert "REFA-U5A-MAT-001" in r5102.erp_item_codes
    assert "ACT-5A-100" in r5102.p6_activity_ids
    assert "ENV-510-02" in r5102.isolation_envelope_ids

    # Verify multi-channel ICE OPC-UA bridge on E-5104 (AIC-5102 has .SP and .OP, NOT .PV)
    e5104 = crosswalk["E-5104"]
    assert e5104.dexpi_id == "E_5104"
    assert "REFA.DHT.AIC_5102.SP" in e5104.opc_ua_tags
    assert "REFA.DHT.AIC_5102.OP" in e5104.opc_ua_tags
    assert "REFA.DHT.AIC_5102.PV" not in e5104.opc_ua_tags

    e5101b = crosswalk["E-5101B"]
    assert e5101b.dexpi_id == "E_5101B"
    assert "REFA-U5A-MAT-002" in e5101b.erp_item_codes
    assert "ACT-5A-130" in e5101b.p6_activity_ids
    # Static crosswalk must NEVER leak answer-key.json work-request solutions
    assert all(entry.impactweb_request_ids == [] for entry in crosswalk.values())
    # Runtime caller may attach confirmed matches explicitly
    with_accepted = build_identity_crosswalk(REPO_ROOT / "data", accepted_requests_by_tag={"R-5102": ["WR-5A-0002"]})
    assert with_accepted["R-5102"].impactweb_request_ids == ["WR-5A-0002"]
    assert with_accepted["R-5101"].impactweb_request_ids == []


def test_eval_experiment_exact_abstention_counts_and_retention_statuses(tmp_path: Path):
    log_path = tmp_path / "experiments.jsonl"
    # 1) --skip-checks from parent cwd with relative --repo emits 'unevaluated' (never 'keep') and meets baseline floor
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "eval_experiment.py"),
            "--repo",
            REPO_ROOT.name,
            "--target",
            "matcher",
            "--log-jsonl",
            str(log_path),
            "--skip-checks",
        ],
        cwd=REPO_ROOT.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"eval_experiment failed:\n{proc.stdout}\n{proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["target"] == "matcher"
    assert payload["metric_name"] == "exact_match_f1"
    assert payload["status"] == "unevaluated"
    assert payload["metric_value"] >= 0.861357
    sec = payload["secondary_metrics"]
    assert sec["total_requests"] == 200
    assert sec["true_positives"] >= 146
    assert sec["false_positives"] == 0
    assert sec["true_positives"] + sec["false_negatives"] == 193
    assert sec["true_negatives"] == 7

    # 2) Score below baseline emits 'discard' and non-zero exit code
    proc_discard = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "eval_experiment.py"),
            "--repo",
            str(REPO_ROOT),
            "--target",
            "matcher",
            "--baseline-score",
            "0.99",
            "--skip-checks",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_discard.returncode == 1
    assert json.loads(proc_discard.stdout)["status"] == "discard"


def test_synthetic_filter_allows_full_ppc_v2_ids_but_blocks_standalone_tags():
    iw_backend = REPO_ROOT / "apps" / "impactweb" / "backend"
    if str(iw_backend) not in sys.path:
        sys.path.insert(0, str(iw_backend))
    from impactweb.filter import assert_synthetic_text

    assert_synthetic_text("PO-REF-A-2027-0101 MFG-WO-2028-5101 ACT-2025-01 TAR-5A-2032")
    assert_synthetic_text("po-ref-a-2027-0101 mfg-wo-2028-5101 act-2025-01 e-5101b mid-2028 pre-2025")
    for blocked in (
        "A-2027",
        "WO-2028",
        "ACT-2025",
        "PO-REF-A-2027-9999",
        "MFG-WO-2028-5199",
        "MFG-WO-2028-5100",
        "ACT-2025-00",
        "ACT-2025-21",
        "ACT-2025-99",
        "act-2025-99",
        "po-ref-a-2027-9999",
        "cdu-101",
        "d-4105",
        "510-p-99999",
    ):
        with pytest.raises(ValueError):
            assert_synthetic_text(f"Unexpected non-bundle token {blocked}")


def test_default_loader_and_verifier_reject_tampered_manifest_nested_manifest_and_symlinks(tmp_path: Path):
    from twin.contracts import UpstreamV2BundleLoader, verify_unit5a_v2_bundle

    v1_master = REPO_ROOT / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json"

    # 1) Default loader rejects a changed payload paired with a refreshed manifest (pinned manifest SHA check)
    copy_tamper = tmp_path / "tamper"
    shutil.copytree(REPO_ROOT / "data" / "upstream" / "unit5a-v2", copy_tamper)
    erp_p = copy_tamper / "erp" / "unit5a-erpnext-projection.json"
    erp_doc = json.loads(erp_p.read_text(encoding="utf-8"))
    erp_doc["items"][0]["equipment_tag"] = "E-5101B"
    new_raw = (json.dumps(erp_doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
    erp_p.write_bytes(new_raw)
    m_p = copy_tamper / "bundle_manifest.json"
    m_doc = json.loads(m_p.read_text(encoding="utf-8"))
    for e in m_doc["files"]:
        if e["path"] == "erp/unit5a-erpnext-projection.json":
            e["sha256"] = hashlib.sha256(new_raw).hexdigest()
            e["byte_size"] = len(new_raw)
    m_p.write_text(json.dumps(m_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        UpstreamV2BundleLoader(copy_tamper, v1_master_path=v1_master)

    # 2) Nested people/bundle_manifest.json rejected
    copy_nested = tmp_path / "nested"
    shutil.copytree(REPO_ROOT / "data" / "upstream" / "unit5a-v2", copy_nested)
    (copy_nested / "people" / "bundle_manifest.json").write_text('{"sneaky": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="inventory mismatch"):
        verify_unit5a_v2_bundle(copy_nested, v1_master, repo_root=REPO_ROOT, run_synthetic_filter=False)

    # 3) Symlinked payload pointing outside bundle rejected
    copy_sym = tmp_path / "symlinked"
    shutil.copytree(REPO_ROOT / "data" / "upstream" / "unit5a-v2", copy_sym)
    ext_file = tmp_path / "external_people.json"
    ext_file.write_bytes((copy_sym / "people" / "unit5a-epg-roles.json").read_bytes())
    (copy_sym / "people" / "unit5a-epg-roles.json").unlink()
    (copy_sym / "people" / "unit5a-epg-roles.json").symlink_to(ext_file)
    with pytest.raises(ValueError, match="Symlink rejected"):
        verify_unit5a_v2_bundle(copy_sym, v1_master, repo_root=REPO_ROOT, run_synthetic_filter=False)
