"""Optional offline integration test against the PPC checkout that published the pinned delivery."""
from __future__ import annotations

import argparse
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

    count = 0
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
        for role, principal in ROLES.items():
            token = issue_principal_session_token(f"principal-{principal}", secret=secret)
            channels = [{}, {"observable_reader": reader, "ppc_session_token": token},
                        {"live_ppc_url": "https://ppc.invalid", "http_client": transport, "ppc_session_token": token}]
            for cls, method in [(ErpClient, "get_materials_readiness"), (P6ScheduleClient, "get_schedule_and_simops"),
                                (OtHistorianClient, "get_iow_drift"), (ErpClient, "people")]:
                clients = [cls(data_dir=ROOT / "data", ppc_role=role, **channel) for channel in channels]
                for month in VALID_MONTH_LABELS:
                    def response(client):
                        if method == "people":
                            return client.people(month)
                        result = getattr(client, method)(as_of_month=month)
                        return {key: value for key, value in result.items()
                                if key not in {"envelope", "live_source_status", "erp_system"}}
                    local, direct, http = map(response, clients)
                    if local != direct or direct != http:
                        raise SystemExit(f"Reader discrepancy in {method} for {role} at {month}")
                    count += 1
    print(f"{count} dated views matched across the file, PPC reader and simulated HTTP path.")


if __name__ == "__main__":
    main()
