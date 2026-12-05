"""Acceptance tests for Wave A: Slice A1 (OT/IOW drift & HOIS-RP-103 NII) and Slice A2 (isolation, cascades, MOC/deferral)."""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
if str(TWIN_BACKEND) not in sys.path:
    sys.path.insert(0, str(TWIN_BACKEND))

from twin.app import create_app as create_twin_app  # noqa: E402


def _make_client() -> TestClient:
    app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
    )
    return TestClient(app)


def test_slice_a1_telemetry_iow_t0_and_strict_cutoff_invariance():
    client = _make_client()

    r_t0 = client.get("/api/v1/telemetry/iow", params={"as_of_month": "T-0"})
    assert r_t0.status_code == 200
    body = r_t0.json()
    assert body["unit_id"] == "5A"
    assert body["advisory_role"] == "operating_context_only"
    assert body["envelope"]["data_mode"] == "ppc_projection_v2"
    assert body["envelope"]["provenance"] == "SYNTHETIC"
    assert len(body["streams"]) == 11

    by_eq = {s["equipment_tag"]: s for s in body["streams"]}
    assert by_eq["R-5102"]["cumulative_excursion_hours_as_of"] > 400
    assert by_eq["R-5102"]["latest_iow_status_as_of"] == "standard_exceedance"
    assert by_eq["H-5101"]["latest_iow_status_as_of"] == "critical_exceedance"
    assert by_eq["E-5101B"]["latest_iow_status_as_of"] == "critical_exceedance"
    assert by_eq["D-5104"]["nii_eligible_as_of"] is True
    assert by_eq["D-5105"]["nii_eligible_as_of"] is True
    assert by_eq["D-5106"]["nii_eligible_as_of"] is True
    assert len(body["nii_candidates"]) == 3

    # Strict T-12 cutoff invariance: only 1 point visible, zero excursion hours, no future recommendations leaked
    r_t12 = client.get("/api/v1/telemetry/iow", params={"as_of_month": "T-12"})
    assert r_t12.status_code == 200
    early = r_t12.json()
    for stream in early["streams"]:
        assert len(stream["points"]) == 1
        assert stream["points"][0]["month_label"] == "T-12"
        assert stream["cumulative_excursion_hours_as_of"] == 0
        assert "recommended_scope_action" not in stream

    # Invalid month returns 422
    assert client.get("/api/v1/telemetry/iow", params={"as_of_month": "T-99"}).status_code == 422


def test_slice_a2_positive_isolation_graph_verification_and_child_scope_cascade():
    client = _make_client()

    r = client.get("/api/v1/isolation/verify/R-5102", params={"work_type": "catalyst_reload"})
    assert r.status_code == 200
    data = r.json()
    assert data["equipment_tag"] == "R-5102"
    assert "ENV-510-02" in data["candidate_envelopes"]
    assert data["boundary_valve_count"] > 0
    assert len(data["protected_relief_valves"]) >= 1
    assert data["safety_advisory_label"] == "graph-derived candidate isolation envelope"
    serialized = str(data).lower()
    assert "safe to open" not in serialized
    assert "verified safe" not in serialized

    # Child-scope cascade must cover scaffold, insulation, blinding, NDE, and ASME PCC-1 bolting
    kinds = {t["category"] for t in data["child_scope_cascade"]["tasks"]}
    assert {"scaffold", "insulation", "blinding", "nde", "asme_pcc1_bolting"}.issubset(kinds)
    assert data["child_scope_cascade"]["total_cascade_hours"] > 0

    # Non-envelope driver KT-5101 returns explicit non-hydrocarbon isolation note
    r_kt = client.get("/api/v1/isolation/verify/KT-5101")
    assert r_kt.status_code == 200
    assert r_kt.json()["candidate_envelopes"] == []

    # Unknown equipment returns 404
    assert client.get("/api/v1/isolation/verify/Z-9999").status_code == 404


def test_slice_a2_engineering_basis_deferral_and_osha_moc_screening():
    client = _make_client()

    # 1) Critical-IOW asset (R-5102) with alloy/PSV modification triggers MOC and blocks routine deferral
    r_crit = client.post(
        "/api/v1/engineering/assess",
        json={
            "equipment_tag": "R-5102",
            "request_id": "WR-5A-0002",
            "proposed_deferral_cycle": "TAR-5A-2032",
            "replacement_in_kind": False,
            "changes_metallurgy": True,
            "modifies_psv_or_safety_device": False,
            "changes_operating_envelope": False,
            "temporary_repair_extension": False,
            "as_of_month": "T-0",
        },
    )
    assert r_crit.status_code == 200
    crit = r_crit.json()
    assert crit["engineering_basis"]["equipment_tag"] == "R-5102"
    assert crit["engineering_basis"]["cumulative_iow_excursion_hours"] > 400
    assert crit["deferral_assessment"]["disposition"] == "not_deferrable_without_rbi_exception"
    assert "Lead Inspection Engineer" in crit["deferral_assessment"]["required_signoff_roles"]
    assert crit["moc_screening"]["moc_required"] is True
    assert crit["moc_screening"]["regulation_ref"] == "OSHA 29 CFR 1910.119(l)"
    assert crit["moc_screening"]["routing_role"] == "Process Safety Lead"

    # 2) Clean NII vessel (D-5104) replacement-in-kind requires no MOC and is eligible for RBI deferral/NII review
    r_clean = client.post(
        "/api/v1/engineering/assess",
        json={
            "equipment_tag": "D-5104",
            "proposed_deferral_cycle": "TAR-5A-2032",
            "replacement_in_kind": True,
            "changes_metallurgy": False,
            "modifies_psv_or_safety_device": False,
            "changes_operating_envelope": False,
            "temporary_repair_extension": False,
            "as_of_month": "T-0",
        },
    )
    assert r_clean.status_code == 200
    clean = r_clean.json()
    assert clean["deferral_assessment"]["disposition"] == "candidate_for_nii_or_deferral_review"
    assert clean["moc_screening"]["moc_required"] is False

    # 3) Extra forbidden fields rejected (422)
    r_bad = client.post(
        "/api/v1/engineering/assess",
        json={"equipment_tag": "R-5102", "auto_approve_safety": True},
    )
    assert r_bad.status_code == 422
