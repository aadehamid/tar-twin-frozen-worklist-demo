#!/usr/bin/env python3
"""Deterministic single-command experiment evaluation harness (pi-autoresearch 2.0 pattern, D22).

Measures a single deterministic primary metric plus secondary diagnostics for an offline
TAR Twin algorithmic target (currently `matcher`; extendable to `cutline` in Wave C),
optionally gates keeping the candidate on `scripts/check.sh`, and appends a structured
JSONL experiment record for reproducible keep/discard tracking.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def _git_short_head(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def evaluate_matcher(repo_root: Path) -> dict[str, Any]:
    twin_backend = repo_root / "apps" / "twin" / "backend"
    if str(twin_backend) not in sys.path:
        sys.path.insert(0, str(twin_backend))

    from twin.graph_store import MemoryPlantStore
    from twin.matcher import MatchingPipeline
    from twin.plant_loader import build_plant_graph
    from twin.sync import SyncEngine

    scenario_dir = repo_root / "data" / "scenario"
    shapes_path = repo_root / "specs" / "shapes.ttl"

    t0 = time.perf_counter()
    store = MemoryPlantStore(shapes_path=shapes_path)
    store.load_plant_graph(build_plant_graph(scenario_dir))
    eng = SyncEngine(plant_store=store, scenario_dir=scenario_dir)
    cmms_rows = eng._fallback_cmms_from_scenario()
    pipeline = MatchingPipeline(
        cmms_rows=cmms_rows,
        plant_equipment=store.list_equipment(),
        envelopes=store.list_envelopes(),
    )

    work_requests = json.loads((scenario_dir / "work-requests.json").read_text(encoding="utf-8"))["work_requests"]
    answer_rows = json.loads((scenario_dir / "answer-key.json").read_text(encoding="utf-8"))["rows"]
    truth_by_id = {r["request_id"]: r["true_tag"] for r in answer_rows}

    tp = fp = fn = tn = 0
    for wr in work_requests:
        rid = wr["request_id"]
        true_tag = truth_by_id.get(rid)
        res = pipeline.match_work_request({**wr, "id": rid}, use_ai=False)
        pred_tag = res.get("resolved_tag") if res.get("match_status") == "accepted" else None

        if true_tag:
            if pred_tag == true_tag:
                tp += 1
            elif pred_tag is None:
                fn += 1
            else:
                fp += 1
                fn += 1
        else:
            if pred_tag is None:
                tn += 1
            else:
                fp += 1

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    return {
        "target": "matcher",
        "metric_name": "exact_match_f1",
        "metric_value": round(f1, 6),
        "direction": "higher",
        "secondary_metrics": {
            "total_requests": len(work_requests),
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "true_negatives": tn,
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "elapsed_ms": elapsed_ms,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run deterministic TAR Twin experiment evaluation.")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--target", choices=("matcher",), default="matcher")
    parser.add_argument("--log-jsonl", type=Path, default=None, help="Optional JSONL file to append experiment record")
    parser.add_argument("--description", type=str, default="baseline evaluation")
    parser.add_argument(
        "--skip-checks",
        action="store_true",
        help="Skip running scripts/check.sh gate (for fast unit tests or dry runs; default runs check.sh)",
    )
    args = parser.parse_args(argv)

    result = evaluate_matcher(args.repo)
    checks_passed: bool | None = None
    if not args.skip_checks:
        check_proc = subprocess.run(
            ["bash", str(args.repo / "scripts" / "check.sh")],
            cwd=args.repo,
            capture_output=True,
            text=True,
            check=False,
        )
        checks_passed = check_proc.returncode == 0

    record: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "commit": _git_short_head(args.repo),
        "description": args.description,
        **result,
        "checks_passed": checks_passed,
        "status": "keep" if (checks_passed is not False) else "checks_failed",
    }

    if args.log_jsonl is not None:
        args.log_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with args.log_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")

    print(json.dumps(record, indent=2, sort_keys=True))
    return 0 if checks_passed is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
