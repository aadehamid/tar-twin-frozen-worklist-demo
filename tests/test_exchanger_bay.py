"""Only the issued illustration can accompany the dated PPC schedule."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys
from xml.etree import ElementTree

from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))
from twin.app import create_app

BAY = ROOT / "data/upstream/unit5a-bay"
API = "/api/v1/schedule/bay/"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("PPC_OBSERVABLE_API_URL", raising=False)
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("PPC_ROLE", "Contractor Reviewer")
    with TestClient(create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")) as http:
        yield http


def test_pinned_pair_and_scope(client):
    manifest = json.loads((BAY / "manifest.json").read_bytes())
    response = client.get(API + "study")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    study = response.json()
    assert study["baseline_id"] == "BL-TAR-5A-2028-REV1"
    assert study["shift_review_id"] == "SIMOPS-5A-01"
    assert study["purpose"] == "planning_illustration"
    assert study["clearance"] is None and study["route_geometry"]["status"] == "unverified"
    assert not {"allowed_roles", "deliveries", "receipts", "principal", "economics"} & study.keys()
    assert "principal-" not in response.text
    expected = [f"E-5101{s}" for s in "ABC"]
    assert [row["tag"] for row in study["assets"]] == expected
    assert study["frame"]["svg"]["units_per_m"] == 1000
    svg = study["elevation"].encode()
    assert hashlib.sha256(svg).hexdigest() == manifest["sha256"]["bay.svg"]
    assert [e.get("id") for e in ElementTree.fromstring(svg) if e.get("id")] == expected
    glb = client.get(API + "model")
    assert glb.status_code == 200 and glb.headers["content-type"] == "model/gltf-binary"
    assert "no-store" in glb.headers["cache-control"]
    assert glb.content.startswith(b"glTF")
    assert hashlib.sha256(glb.content).hexdigest() == manifest["sha256"]["bay.glb"]


@pytest.mark.parametrize("asset", ["study", "model"])
def test_not_public_or_historical(client, monkeypatch, asset):
    url = API + asset
    assert client.get(url + "?as_of_month=T-13").status_code == 422
    assert client.get(url + "?exercise_id=UNKNOWN").status_code == 403
    for month in range(1, 13):
        earlier = client.get(url, params={"as_of_month": f"T-{month}"})
        assert earlier.status_code == 404
        assert "no-store" in earlier.headers["cache-control"]
        assert "5101" not in earlier.text
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "false")
    with TestClient(create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")) as closed:
        assert closed.get(url).status_code in (401, 403)


@pytest.mark.parametrize("asset", ["study", "model"])
def test_issue_and_permission_checked_on_every_read(client, monkeypatch, asset):
    sc = client.app.state.schedule_client
    url = API + asset
    assert client.get(url).is_success
    with monkeypatch.context() as m:
        m.setattr(sc, "live_ppc_url", "https://unattested.invalid")
        assert client.get(url).status_code == 503
    with monkeypatch.context() as m:
        m.setattr(sc, "ppc_role", "Unknown")
        assert client.get(url).status_code == 503
    with monkeypatch.context() as m:
        m.setitem(sc._v2_loader.schedule, "shift_reviews", [])
        assert client.get(url).status_code == 404
    with monkeypatch.context() as m:
        m.setitem(sc._v2_loader.schedule, "baseline_id", "Unissued")
        assert client.get(url).status_code == 404
    history = sc._v2_loader.manifest["access_history"]
    with monkeypatch.context() as m:
        m.delitem(history["deliveries"]["schedule"]["2028-03-15T00:00:00Z"]["receipts"], sc.ppc_role)
        assert client.get(url).status_code == 404
    with monkeypatch.context() as m:
        m.setitem(history["offline_principals"], sc.ppc_role, "principal-tar-planner")
        assert client.get(url).status_code == 503


@pytest.mark.parametrize("section", ["activities", "permits", "logistics_objects"])
def test_bay_needs_every_authorized_schedule_row(client, monkeypatch, section):
    # The offline role can still read the header and review when a row is restricted.
    schedule = client.app.state.schedule_client
    assert schedule.world is None
    original = schedule._v2_loader.schedule[section]
    monkeypatch.setitem(original[0], "allowed_roles", ["Planner"])
    header, rows, _ = schedule._issued_schedule("T-0")
    assert header and rows["shift_reviews"] and len(rows[section]) < len(original)
    for asset in ("study", "model"):
        assert client.get(API + asset).status_code == 404, "drawing issued for a partial plan"


def test_reject_changed_files_and_preserve_elevation_without_glb(client, tmp_path, monkeypatch):
    copy = tmp_path / "upstream"
    shutil.copytree(BAY, copy / BAY.name)
    for folder, filename in (("unit5a-v1", "plant/equipment-master.json"),
                             ("unit5a-v2", "bundle_manifest.json"),
                             ("unit5a-v2", "schedule/unit5a-p6-baseline.json")):
        path = copy / folder / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(BAY.parent / folder / filename, path)
    monkeypatch.setattr(client.app.state.schedule_client, "data_dir", tmp_path)
    assert client.get(API + "model").is_success
    (copy / BAY.name / "bay.glb").write_bytes(b"changed")
    assert client.get(API + "model").status_code == 503
    assert client.get(API + "study").is_success
    (copy / BAY.name / "bay.svg").write_bytes(b"<svg/>")
    assert client.get(API + "study").status_code == 503
    shutil.copyfile(BAY / "bay.svg", copy / BAY.name / "bay.svg")
    (copy / BAY.name / "manifest.json").write_bytes(b"{}")
    assert client.get(API + "study").status_code == 503


def test_no_roster_or_clash_replay_for_asset_reads(client, monkeypatch):
    from twin import schedule_simops

    def unused(*args, **kwargs):
        raise AssertionError("The issued asset should not recompute staffing or conflicts")

    schedule = client.app.state.schedule_client
    monkeypatch.setattr(schedule, "people", unused)
    monkeypatch.setattr(schedule_simops, "detect_simops_clashes", unused)
    for asset in ("study", "model"):
        assert client.get(API + asset).status_code == 200
    schedule._v2_loader.schedule["activities"][0]["current_start_shift"] = 0
    assert client.get(API + "study").status_code == 503
