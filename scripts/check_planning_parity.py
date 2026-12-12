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
    for module in ("unit5a_access.py", "unit5a_network_access.py", "unit5a_cpm.py"):
        if (parent / "generators" / module).read_bytes() != (ROOT / "apps/twin/backend/twin" / module).read_bytes():
            raise SystemExit(f"The offline copy of {module} differs from PPC")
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

        def compare(role, months, *, delayed=None):
            token = issue_principal_session_token("principal-" + ROLES[role], secret=secret)
            channels = [{}, {"observable_reader": reader, "ppc_session_token": token},
                        {"live_ppc_url": "https://ppc.invalid", "http_client": transport, "ppc_session_token": token}]
            checked = 0
            for dataset, cls, method in [
                ("erp", ErpClient, "get_materials_readiness"), ("schedule", P6ScheduleClient, "get_schedule_and_simops"),
                ("ot", OtHistorianClient, "get_iow_drift"), ("people", ErpClient, "people"),
            ]:
                if delayed and dataset != delayed:
                    continue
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
                    if dataset == "schedule":
                        # HTTP supports only the sealed base contract. Compare all of it, and separately
                        # check the signed Python supplement against the authorized offline projection.
                        if http["network"] is not None:
                            raise SystemExit("The HTTP adapter substituted local planning data")
                        if local["network"] != direct["network"]:
                            raise SystemExit(f"Network mismatch for {role} at {month}")
                        if role == "Planner" and month == "T-0" and not delayed and not direct["network"]:
                            raise SystemExit("Expected a signed PPC network for the Planner")
                        if delayed and local["network"]:
                            raise SystemExit("A delayed schedule still supplied a network")
                    expected_http = {**local, "network": None} if dataset == "schedule" else local
                    if local != direct or expected_http != http or (delayed and issued == local):
                        raise SystemExit(f"Reader discrepancy in {method} for {role} at {month}, delayed={delayed}")
                    if delayed:
                        if dataset == "schedule":
                            withheld = not local["schedule_available"] and not local["activities"] and local["craft_daily_caps"]
                        elif dataset == "people":
                            withheld = local == {}
                        elif dataset == "ot":
                            withheld = bool(local["streams"]) and all(
                                "nii_rationale" not in stream and len(stream["points"]) == 12
                                for stream in local["streams"]
                            )
                        else:
                            po, = [r for r in local["purchase_orders"] if r["po_number"] == order["po_number"]]
                            withheld = po["status_as_of_utc"] == order["lifecycle_events"][-2]["published_at_utc"]
                        if not withheld:
                            raise SystemExit(f"The delayed {dataset} batch was not withheld")
                    checked += 1
            return checked

        count = sum(compare(role, VALID_MONTH_LABELS) for role in ROLES)
        # Counterfactuals after pin verification. Mutate disposable copies only.
        # Delay the final OT reading and assessment, a status update, the schedule and the people file.
        order = next(o for o in reader._verified_docs["erp/unit5a-erpnext-projection.json"]["purchase_orders"]
                     if len(o["lifecycle_events"]) > 1)
        normal = reader._history
        for dataset in normal["deliveries"]:
            reader._history = deepcopy(normal)
            batches = reader._history["deliveries"][dataset]
            stamp = (order["lifecycle_events"][-1]["published_at_utc"] if dataset == "erp"
                     else max(key for key, batch in batches.items() if "Planner" in batch["receipts"]))
            batches[stamp]["receipts"]["Planner"]["available_at_utc"] = "2028-04-02T00:00:00Z"
            if compare("Planner", ["T-0"], delayed=dataset) != 1:
                raise SystemExit(f"Unverified dataset {dataset}")
    print(f"{count} base views and four delayed deliveries matched across file, PPC reader and simulated HTTP.")
    print("Planning supplement matched signed Python reads. Base-only HTTP withheld the supplement.")


if __name__ == "__main__":
    main()
