"""Validation-first tests for PR B: Six 3.1 Frozen Work List workshop capabilities.

Covers:
1. Upstream/downstream knock-on impact view + cut-line knock-on warnings.
2. Man-hours & craft-bottleneck cut-line mode alongside USD budget mode.
3. Interactive set-based what-if job toggles (force_include_ids / force_exclude_ids) + broken-bundle savings loss.
4. Asset context card (synthetic prior TAR history, Norms man-hour benchmarks, condition summary, searchable Phase 7 temporary repairs).
5. Downtime screening flag (requires_downtime) with additive DB migration + mandatory rejection/deferral rationale.
6. Separable direct-job vs shared-setup (scaffold, blinding, access) hours and cost breakdown.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "impactweb" / "backend"))
sys.path.insert(0, str(REPO_ROOT / "apps" / "twin" / "backend"))

from impactweb.app import create_app as create_impactweb_app  # noqa: E402
from twin.app import create_app as create_twin_app  # noqa: E402
from twin.clients import CmmsClient, ImpactWebClient  # noqa: E402


def _make_stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, TestClient, dict[str, str]]:
    monkeypatch.setenv("AUTH_MODE", "local")
    monkeypatch.setenv("JWT_SECRET", "jwt-pr-b-test")
    db_path = tmp_path / "impactweb_pr_b.db"
    iw_app = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        twin_sync_token="sync-pr-b",
        twin_raise_token="raise-pr-b",
        auth_mode="local",
        jwt_secret="jwt-pr-b-test",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-pr-b",
        raise_token="raise-pr-b",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-pr-b", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-pr-b",
        auth_mode="local",
        jwt_secret="jwt-pr-b-test",
    )
    twin = TestClient(twin_app)

    tok = iw.post("/api/v1/auth/login", json={"email": "j.planner@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    planner_hdr = {"Authorization": f"Bearer {tok}"}
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200
    return iw, twin, planner_hdr


def test_equipment_knock_on_impact_upstream_downstream_and_shared_envelopes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Capability 1: Equipment impact endpoint returns DEXPI upstream/downstream neighbors and shared isolation peers."""
    _, twin, _ = _make_stack(tmp_path, monkeypatch)

    r = twin.get("/api/v1/plant/equipment/E-5101B/impact?exercise_id=EX-DEMO")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["tag"] == "E-5101B"
    assert isinstance(data["upstream_tags"], list) and len(data["upstream_tags"]) >= 1
    assert isinstance(data["downstream_tags"], list) and len(data["downstream_tags"]) >= 1
    assert isinstance(data["shared_envelopes"], list) and len(data["shared_envelopes"]) >= 1
    assert any(env["id"] == "ENV-510-02" for env in data["shared_envelopes"])
    assert isinstance(data["shared_clusters"], list)
    assert isinstance(data["knock_on_summary"], str) and len(data["knock_on_summary"]) > 20

    assert twin.get("/api/v1/plant/equipment/NON-EXISTENT-999/impact?exercise_id=EX-DEMO").status_code == 404


def test_cut_line_hours_mode_craft_bottlenecks_what_if_toggles_and_setup_breakdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Capabilities 2, 3, 6: Man-hours & craft bottleneck cut-line, set-based what-if toggles, broken bundles, and direct vs setup breakdown."""
    _, twin, _ = _make_stack(tmp_path, monkeypatch)

    # 1. Separable direct vs shared setup breakdown in USD mode
    r_usd = twin.post(
        "/api/v1/cut-line/evaluate",
        json={"exercise_id": "EX-DEMO", "budget_usd": 22_000_000, "budget_mode": "usd"},
    )
    assert r_usd.status_code == 200, r_usd.text
    usd = r_usd.json()
    assert usd["budget_mode"] == "usd"
    assert usd["direct_hours_above"] > 0
    assert usd["shared_setup_hours_unclustered"] >= usd["shared_setup_hours_clustered"]
    assert usd["setup_hours_saved"] == usd["shared_setup_hours_unclustered"] - usd["shared_setup_hours_clustered"]
    assert usd["setup_cost_saved_usd"] == usd["shared_setup_cost_unclustered_usd"] - usd["shared_setup_cost_clustered_usd"]
    assert usd["setup_cost_saved_usd"] > 0
    assert isinstance(usd["craft_hours_above"], dict) and sum(usd["craft_hours_above"].values()) > 0
    assert isinstance(usd["craft_caps_hours"], dict) and len(usd["craft_caps_hours"]) >= 5
    assert isinstance(usd["craft_bottlenecks"], list)
    assert isinstance(usd["item_breakdowns"], list) and len(usd["item_breakdowns"]) > 0
    first_item = usd["item_breakdowns"][0]
    assert {"request_id", "direct_hours", "shared_setup_hours_unclustered", "shared_setup_hours_bundled", "direct_cost_usd", "above_line"} <= set(first_item.keys())

    # 2. Man-hours cut-line mode counts direct + clustered shared setup hours once per cluster against hours_target
    r_hrs = twin.post(
        "/api/v1/cut-line/evaluate",
        json={"exercise_id": "EX-DEMO", "budget_usd": 20_000_000, "budget_mode": "hours", "hours_target": 75_000},
    )
    assert r_hrs.status_code == 200, r_hrs.text
    hrs = r_hrs.json()
    assert hrs["budget_mode"] == "hours"
    assert hrs["hours_target"] == 75_000
    assert hrs["above_count"] > 0 and hrs["below_count"] > 0
    assert hrs["above_total_hours"] == hrs["direct_hours_above"] + hrs["shared_setup_hours_clustered"]
    assert hrs["feasible"] is True
    assert hrs["above_total_hours"] <= 75_000

    # Tight hours_target below mandatory + required setup floor reports infeasible with exact shortfall_hours and persists in saved runs & debrief
    r_tight = twin.post(
        "/api/v1/cut-line/evaluate",
        json={
            "exercise_id": "EX-DEMO",
            "budget_usd": 20_000_000,
            "budget_mode": "hours",
            "hours_target": 10_000,
            "save_name": "Tight Hours Option",
        },
    )
    assert r_tight.status_code == 200
    tight = r_tight.json()
    assert tight["feasible"] is False
    assert tight["shortfall_hours"] == tight["above_total_hours"] - 10_000

    saved_runs = twin.get("/api/v1/cut-line/runs?exercise_id=EX-DEMO").json()
    saved_hrs = next(r for r in saved_runs if r["name"] == "Tight Hours Option")
    assert saved_hrs["budget_mode"] == "hours"
    assert saved_hrs["hours_target"] == 10_000
    assert saved_hrs["shortfall_hours"] == tight["shortfall_hours"]

    debrief = twin.get("/api/v1/debrief?exercise_id=EX-DEMO").json()
    deb_hrs = next(r for r in debrief["cut_line_vs_drb"] if r["name"] == "Tight Hours Option")
    assert deb_hrs["budget_mode"] == "hours"
    assert deb_hrs["hours_target"] == 10_000
    assert deb_hrs["shortfall_hours"] == tight["shortfall_hours"]

    # 3. Interactive set-based what-if job toggles: force-exclude a discretionary job inside an active cluster
    clusters = twin.get("/api/v1/clusters?exercise_id=EX-DEMO").json()
    above_set = set(usd["above_ids"])
    discretionary_clustered = next(
        (
            it["request_id"]
            for it in usd["item_breakdowns"]
            if it["request_id"] in above_set and not it["mandatory"] and len(it.get("cluster_ids", [])) > 0
        ),
        None,
    )
    assert discretionary_clustered is not None, "Expected at least one discretionary clustered job above line"
    # Pick a below-line job to force-include too
    below_job = usd["below_ids"][0] if usd["below_ids"] else None

    r_whatif = twin.post(
        "/api/v1/cut-line/evaluate",
        json={
            "exercise_id": "EX-DEMO",
            "budget_usd": 22_000_000,
            "budget_mode": "usd",
            "force_exclude_ids": [discretionary_clustered],
            "force_include_ids": [below_job] if below_job else [],
        },
    )
    assert r_whatif.status_code == 200, r_whatif.text
    wf = r_whatif.json()
    assert discretionary_clustered in wf["below_ids"]
    if below_job:
        assert below_job in wf["above_ids"]
    assert isinstance(wf["broken_bundle_warnings"], list) and len(wf["broken_bundle_warnings"]) >= 1
    assert isinstance(wf["knock_on_warnings"], list)
    assert "set_delta_hours" in wf and "set_delta_cost_usd" in wf
    assert clusters["scaffold_clusters"]  # sanity check clusters intact


def test_asset_context_norms_history_and_searchable_temp_repairs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Capability 4: Synthetic prior TAR history, Norms benchmarks, inspection summary, and searchable Phase 7 temporary repairs."""
    _, twin, _ = _make_stack(tmp_path, monkeypatch)

    r_ctx = twin.get("/api/v1/plant/equipment/E-5101B/context?exercise_id=EX-DEMO")
    assert r_ctx.status_code == 200, r_ctx.text
    ctx = r_ctx.json()
    assert ctx["tag"] == "E-5101B"
    assert ctx["provenance"] == "SYNTHETIC"
    assert isinstance(ctx["prior_tar_history"], list) and len(ctx["prior_tar_history"]) >= 1
    assert isinstance(ctx["norms_benchmarks"], list) and len(ctx["norms_benchmarks"]) >= 1
    assert isinstance(ctx["inspection_summary"], dict) and "condition_grade" in ctx["inspection_summary"]
    assert isinstance(ctx["temporary_repairs"], list) and len(ctx["temporary_repairs"]) >= 1

    r_all = twin.get("/api/v1/plant/temporary-repairs?exercise_id=EX-DEMO")
    assert r_all.status_code == 200, r_all.text
    all_tr = r_all.json()
    assert len(all_tr) >= 5

    r_q = twin.get("/api/v1/plant/temporary-repairs?exercise_id=EX-DEMO&q=clamp")
    assert r_q.status_code == 200
    filtered = r_q.json()
    assert len(filtered) >= 1 and len(filtered) < len(all_tr)
    assert all("clamp" in (f"{t['repair_type']} {t['summary']} {t['tag']}").lower() for t in filtered)


def test_downtime_screening_flag_additive_migration_and_mandatory_rejection_rationale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Capability 5: requires_downtime persists (including additive DB expand migration) and reject/defer/screen_out require rationale."""
    iw, twin, planner_hdr = _make_stack(tmp_path, monkeypatch)
    ta_tok = iw.post("/api/v1/auth/login", json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    ta_hdr = {"Authorization": f"Bearer {ta_tok}"}

    # Create a work request explicitly marked requires_downtime=False (online execution candidate)
    r_create = iw.post(
        "/api/v1/work-requests",
        json={
            "exercise_id": "EX-DEMO",
            "title": "Online thermography inspection on P-5101B bearing housing",
            "description": "Routine thermography and vibration check that can execute while unit is online.",
            "equipment_text": "P-5101B",
            "category": "Rotating equipment",
            "work_type_label": "OnlineInspection",
            "driver": "reliability",
            "source_group": "rotating",
            "area": "510-A",
            "ript_score": 8,
            "mandatory": False,
            "requires_downtime": False,
            "estimate_hours_by_craft": {"millwright": 12, "inspector": 8},
        },
        headers=planner_hdr,
    )
    assert r_create.status_code == 201, r_create.text
    created = r_create.json()
    assert created["requires_downtime"] is False
    wr_id = created["id"]

    # Patch requires_downtime back to True and verify
    r_patch = iw.patch(
        f"/api/v1/work-requests/{wr_id}?exercise_id=EX-DEMO",
        json={"version": 1, "requires_downtime": True},
        headers=planner_hdr,
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["requires_downtime"] is True

    # Mandatory rejection/deferral/screen_out rationale: empty or < 5 chars MUST return 422
    for bad_decision in ("reject", "defer", "screen_out"):
        r_bad = iw.post(
            f"/api/v1/work-requests/{wr_id}/decisions?exercise_id=EX-DEMO",
            json={"stage": "fit_to_frame", "kind": "final", "decision": bad_decision, "reason": "   "},
            headers=planner_hdr,
        )
        assert r_bad.status_code == 422, f"Expected 422 for blank rationale on {bad_decision}, got {r_bad.status_code}"

    # Valid rationale >= 5 chars succeeds
    r_ok = iw.post(
        f"/api/v1/work-requests/{wr_id}/decisions?exercise_id=EX-DEMO",
        json={
            "stage": "fit_to_frame",
            "kind": "final",
            "decision": "screen_out",
            "reason": "Executable online during routine maintenance window without unit outage",
        },
        headers=planner_hdr,
    )
    assert r_ok.status_code == 201, r_ok.text

    # Bulk decision also enforces non-empty rationale on reject/defer/screen_out
    r_bulk_bad = iw.post(
        "/api/v1/work-requests/bulk-decisions",
        json={
            "exercise_id": "EX-DEMO",
            "request_ids": [wr_id],
            "stage": "drb",
            "decision": "defer",
            "reason": "no",
        },
        headers=ta_hdr,
    )
    assert r_bulk_bad.status_code == 422

    # Twin sync carries requires_downtime cleanly
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200
    si = twin.get(f"/api/v1/scope-items/{wr_id}?exercise_id=EX-DEMO").json()
    assert si["requires_downtime"] is True

    # Additive migration test: simulate an older SQLite DB missing requires_downtime column
    legacy_db = tmp_path / "legacy_impactweb.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        "CREATE TABLE work_request (id TEXT, exercise_id TEXT, event_id TEXT, title TEXT, description TEXT, "
        "equipment_text TEXT, category TEXT, work_type_label TEXT, driver TEXT, source_group TEXT, area TEXT, "
        "ript_score INT, mandatory INT, estimate_hours INT, estimate_hours_by_craft_json TEXT, estimate_cost_usd INT, "
        "status TEXT, version INT, decision_reason TEXT, work_package_id TEXT, schedule_activity_id TEXT, "
        "submitted_at TEXT, updated_at TEXT, PRIMARY KEY (id, exercise_id))"
    )
    conn.execute(
        "CREATE TABLE freeze_item (id INTEGER PRIMARY KEY, freeze_id TEXT, exercise_id TEXT, request_id TEXT, "
        "request_version INT, title TEXT, description TEXT, equipment_text TEXT, category TEXT, work_type_label TEXT, "
        "driver TEXT, source_group TEXT, area TEXT, ript_score INT, mandatory INT, estimate_hours INT, "
        "estimate_hours_by_craft_json TEXT, estimate_cost_usd INT, status TEXT)"
    )
    conn.commit()
    conn.close()

    # Booting app against legacy DB must auto-add requires_downtime without crashing
    legacy_app = create_impactweb_app(
        database_url=f"sqlite:///{legacy_db}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="jwt-legacy-test",
    )
    legacy_cli = TestClient(legacy_app)
    assert legacy_cli.get("/api/v1/utils/health-check/").status_code == 200
    conn2 = sqlite3.connect(legacy_db)
    wr_cols = {row[1] for row in conn2.execute("PRAGMA table_info(work_request)").fetchall()}
    fi_cols = {row[1] for row in conn2.execute("PRAGMA table_info(freeze_item)").fetchall()}
    conn2.close()
    assert "requires_downtime" in wr_cols
    assert "requires_downtime" in fi_cols
