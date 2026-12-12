"""Optional offline integration test against the PPC checkout that published the pinned delivery."""
from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path
import secrets
import sys

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from twin.job_packs_erp import ErpClient
from twin.observable import EvidenceUnavailable, VALID_MONTH_LABELS
from twin.schedule_simops import P6ScheduleClient
from twin.telemetry_iow import OtHistorianClient
from twin.v2_bundle_verify import PINNED_UNIT5A_V2_MANIFEST_SHA256

ROLES = {"Planner": "tar-planner", "Contractor Reviewer": "contractor-mech", "TAR Manager": "tar-manager",
         "Operator": "ops-authority", "Shift Supervisor": "ops-authority",
         "Risk Analyst": "risk-auditor", "Auditor": "risk-auditor"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ppc-root", type=Path, required=True)
    parent = parser.parse_args().ppc_root.resolve()
    if (parent / "generators/unit5a_access.py").read_bytes() != (ROOT / "apps/twin/backend/twin/unit5a_access.py").read_bytes():
        raise SystemExit("The offline access policy differs from PPC")
    sys.path.insert(0, str(parent))
    from generators.unit5a_observable_query import Unit5AObservableReader, issue_principal_session_token

    secret = secrets.token_hex(24)
    reader = Unit5AObservableReader(ROOT / "data/upstream/unit5a-v2", session_secret=secret,
                                   expected_manifest_sha256=PINNED_UNIT5A_V2_MANIFEST_SHA256)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method != "GET" or request.url.path != "/api/v1/observable/query":
            return httpx.Response(404)
        params = dict(request.url.params)
        token = request.headers["Authorization"].removeprefix("Bearer ")
        rows = reader.query(session_token=token, **params)
        return httpx.Response(200, json={**params, "records": rows})

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        denied = issue_principal_session_token("principal-contractor-mech", secret=secret)
        for channel in ({"observable_reader": reader},
                        {"live_ppc_url": "https://ppc.invalid", "http_client": transport}):
            try:
                ErpClient(data_dir=ROOT / "data", ppc_role="Planner", ppc_session_token=denied,
                          **channel).get_materials_readiness()
            except EvidenceUnavailable:
                continue
            raise SystemExit("The reader accepted a role outside the principal's grants")
        def compare(role, months, *, delayed=False):
            token = issue_principal_session_token("principal-" + ROLES[role], secret=secret)
            channels = [{}, {"observable_reader": reader, "ppc_session_token": token},
                        {"live_ppc_url": "https://ppc.invalid", "http_client": transport, "ppc_session_token": token}]
            checked = 0
            for cls, method in [(ErpClient, "get_materials_readiness"), (P6ScheduleClient, "get_schedule_and_simops"),
                                (OtHistorianClient, "get_iow_drift"), (ErpClient, "people")]:
                clients = [cls(data_dir=ROOT / "data", ppc_role=role, **channel) for channel in channels]
                for month in months:
                    def response(client):
                        if method == "people":
                            return client.people(month)
                        result = getattr(client, method)(as_of_month=month)
                        return {key: value for key, value in result.items()
                                if key not in {"envelope", "live_source_status", "erp_system"}}

                    if delayed:
                        issued = response(clients[0])
                        clients[0]._v2_loader.manifest["access_history"] = deepcopy(reader._history)
                    local, direct, http = map(response, clients)
                    if local != direct or direct != http or (delayed and issued == local):
                        raise SystemExit(f"Reader discrepancy in {method} for {role} at {month}, delayed={delayed}")
                    checked += 1
            return checked

        count = sum(compare(role, VALID_MONTH_LABELS) for role in ROLES)
        # Counterfactuals after pin verification. Mutate disposable copies only.
        # Delay the final OT reading and assessment, a status update, the schedule and the people file.
        order = next(o for o in reader._verified_docs["erp/unit5a-erpnext-projection.json"]["purchase_orders"]
                     if len(o["lifecycle_events"]) > 1)
        for dataset, batches in reader._history["deliveries"].items():
            stamp = (order["lifecycle_events"][-1]["published_at_utc"] if dataset == "erp"
                     else max(key for key, batch in batches.items() if "Planner" in batch["receipts"]))
            batches[stamp]["receipts"]["Planner"]["available_at_utc"] = "2028-04-02T00:00:00Z"
        compare("Planner", ["T-0"], delayed=True)
    print(f"{count} dated views and four delayed deliveries matched across file, PPC reader and simulated HTTP.")


if __name__ == "__main__":
    main()
