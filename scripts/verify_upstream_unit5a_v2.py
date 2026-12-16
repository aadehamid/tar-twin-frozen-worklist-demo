#!/usr/bin/env python3
"""Fail-closed offline CLI verifier for the vendored PPC `data/upstream/unit5a-v2/` snapshot (D22 / ADR-0083).

Delegates directly to `twin.contracts.verify_unit5a_v2_bundle` so the CLI and runtime loader
enforce the exact same pinned manifest digest, symlink ban, inventory completeness,
synthetic-text filter, and cross-layer Unit 5A tag/instrument checks.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify vendored PPC unit5a-v2/ snapshot offline.")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args(argv)
    repo_root = args.repo.resolve()

    twin_backend = repo_root / "apps" / "twin" / "backend"
    if str(twin_backend) not in sys.path:
        sys.path.insert(0, str(twin_backend))
    from twin.planning_network import verified_network
    from twin.v2_bundle_verify import verify_unit5a_v2_bundle

    summary = verify_unit5a_v2_bundle(
        repo_root / "data" / "upstream" / "unit5a-v2",
        repo_root / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json",
        repo_root=repo_root,
        run_synthetic_filter=True,
    )
    plan = summary["verified_docs"]["schedule/unit5a-p6-baseline.json"]
    network = verified_network(repo_root / "data/upstream", "Planner",
                               datetime.fromisoformat(plan["published_at_utc"].replace("Z", "+00:00")))
    print(f"PPC {network['id']} verified. {len(network['tasks'])} activities and {len(network['links'])} links.")
    print(
        f"verify_upstream_unit5a_v2: {summary['verified_files']}/4 manifest SHA-256 digests, "
        f"{summary['ot_streams']} OT streams, {summary['erp_pos']} ERP POs, "
        f"{summary['schedule_activities']} P6 activities, synthetic-text, and offline checks passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
