"""PPC network must come from matching, dated, role-eligible inputs."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from twin.schedule_simops import P6ScheduleClient

BASE = ROOT / "data/upstream"


@pytest.fixture
def client(tmp_path):
    dest = tmp_path / "upstream"
    shutil.copytree(BASE / "unit5a-v2", dest / "unit5a-v2")
    shutil.copytree(BASE / "unit5a-v1", dest / "unit5a-v1")
    shutil.copyfile(BASE / "unit5a-network.json", dest / "unit5a-network.json")
    return P6ScheduleClient(data_dir=tmp_path, ppc_role="Planner")


def test_network_does_not_create_a_second_calendar(client):
    current = client.get_schedule_and_simops()
    assert current["network"]["id"] == "U5A-NET-01"
    assert len(current["network"]["coverage_gaps"]) == len(current["craft_cap_exceedances"]) == 20
    assert len(current["network"]["tasks"]) == len(current["activities"]) == 26
    assert current["network"]["release_authority"] is None
    assert "receipt_id" not in json.dumps(current["network"])
    past = client.get_schedule_and_simops(as_of_month="T-3")
    assert not past.get("network") and "U5A-210-N1" not in json.dumps(past)
    client.ppc_role = "Contractor Reviewer"
    scoped = client.get_schedule_and_simops()
    assert scoped["network"]["id"] == "U5A-NET-01"
    assert not scoped["economics"] and "1979059" not in json.dumps(scoped)


def test_changed_receipt_issue_and_missing_rows_block_network_only(client, monkeypatch):
    path = client.data_dir / "upstream/unit5a-network.json"
    original = path.read_bytes()
    doc = json.loads(original)
    doc["tasks"][0]["assignments"][0]["people"] = 42
    path.write_text(json.dumps(doc))
    changed = client.get_schedule_and_simops()
    assert not changed.get("network") and changed["schedule_available"]
    path.write_bytes(original)
    get = client.sections

    def incomplete(dataset, month):
        rows = get(dataset, month)
        if dataset == "schedule":
            rows["activities"] = rows["activities"][:-1]
        return rows

    monkeypatch.setattr(client, "sections", incomplete)
    assert not client.get_schedule_and_simops().get("network")
    monkeypatch.setattr(client, "sections", get)
    monkeypatch.setattr(client, "people", lambda *_: {})
    assert not client.get_schedule_and_simops().get("network")


def test_signed_reader_needs_its_own_network_and_cannot_fall_back(client):
    # Simulate the same authorized base schedule with and without a supplement.
    expected = client.get_schedule_and_simops()["network"]
    requests = []

    class Reader:
        available = True

        def query(self, *, dataset, **_):
            return client.rows(dataset, "T-0")

        def read_network(self, **kwargs):
            requests.append(kwargs)
            if not self.available:
                raise PermissionError("private details")
            return {**expected, "deliveries": "private", "allowed_roles": ["private"]}

    reader = Reader()
    signed = P6ScheduleClient(data_dir=client.data_dir, ppc_session_token="signed-example",
                              ppc_role="Planner", observable_reader=reader)
    assert signed.get_schedule_and_simops()["network"] == expected
    request, = requests
    assert request["requested_role"] == "Planner" and request["session_token"] == "signed-example"
    assert request["as_of_utc"] == signed.cutoff("T-0")[0]
    reader.available = False
    unavailable = signed.get_schedule_and_simops()
    assert unavailable["schedule_available"] and not unavailable.get("network")
    assert "private" not in json.dumps(unavailable)
    reader.available = True
    reader.read_network = lambda **kwargs: {**expected, "coverage_gaps": []}
    assert not signed.get_schedule_and_simops().get("network")
