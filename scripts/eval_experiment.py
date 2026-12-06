#!/usr/bin/env python3
"""Deterministic single-command experiment evaluation harness (pi-autoresearch 2.0 pattern, D22).

Measures a single deterministic primary metric against pinned Unit 5A fixtures and a
pinned baseline reference score, gates `keep` strictly on BOTH a non-regressing score
(`metric_value >= baseline_score`) AND a passing `scripts/check.sh` run, and appends a
structured JSONL experiment record.

Statuses emitted:
  - `keep`: `checks_passed is True` and `metric_value >= baseline_score` (exit 0)
  - `discard`: `metric_value < baseline_score` (exit 1)
  - `checks_failed`: `checks_passed is False` (exit 1)
  - `unevaluated`: `--skip-checks` was requested; metric computed against pinned fixtures
    but never promoted to `keep` (exit 0 if `metric_value >= baseline_score`, else exit 1)
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PINNED_WORK_REQUESTS_SHA256 = "434acf7a739ac5aa5f4e960ee5a9dd350070324b289e73869bf9e289fa985a4e"
PINNED_ANSWER_KEY_SHA256 = "fffbc92ff39040d2a0c8ff400fec40921174562943e834759f8db371098b9bbc"
PINNED_V2_MANIFEST_SHA256 = "a58b63c9e0a8b6cc836d9f5032b16379c1ea04129691c5bb748c4b239d48df4c"
BASELINE_MATCHER_F1 = 0.861357
BASELINE_CUTLINE_OBJECTIVE = 0.550000


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_short_head(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def _normalize_true_tag(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() == "none":
        return None
    return s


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
    wr_path = scenario_dir / "work-requests.json"
    ak_path = scenario_dir / "answer-key.json"

    wr_sha = _sha256_file(wr_path)
    ak_sha = _sha256_file(ak_path)
    if wr_sha != PINNED_WORK_REQUESTS_SHA256:
        raise ValueError(f"Pinned work-requests.json SHA-256 mismatch: {wr_sha}")
    if ak_sha != PINNED_ANSWER_KEY_SHA256:
        raise ValueError(f"Pinned answer-key.json SHA-256 mismatch: {ak_sha}")

    work_requests = json.loads(wr_path.read_text(encoding="utf-8"))["work_requests"]
    answer_rows = json.loads(ak_path.read_text(encoding="utf-8"))["rows"]

    # Reject missing or duplicate answer-key IDs fail-closed
    truth_by_id: dict[str, str | None] = {}
    for row in answer_rows:
        rid = str(row["request_id"])
        if rid in truth_by_id:
            raise ValueError(f"Duplicate answer-key request_id: {rid}")
        truth_by_id[rid] = _normalize_true_tag(row.get("true_tag"))

    wr_ids = [str(wr["request_id"]) for wr in work_requests]
    if len(set(wr_ids)) != len(wr_ids):
        raise ValueError("Duplicate request_id in work-requests.json")
    if set(wr_ids) != set(truth_by_id.keys()):
        raise ValueError("work-requests.json and answer-key.json request_id sets do not match")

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

    tp = fp = fn = tn = 0
    for wr in work_requests:
        rid = wr["request_id"]
        true_tag = truth_by_id[rid]
        res = pipeline.match_work_request({**wr, "id": rid}, use_ai=False)
        pred_tag = res.get("resolved_tag") if res.get("match_status") == "accepted" else None

        if true_tag is not None:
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
        "fixtures_sha256": {
            "work_requests": wr_sha,
            "answer_key": ak_sha,
        },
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


def evaluate_cutline(repo_root: Path) -> dict[str, Any]:
    """Deterministic benchmark for Wave C schedule/craft/LPO cut-line optimization against pinned unit5a-v2/."""
    twin_backend = repo_root / "apps" / "twin" / "backend"
    if str(twin_backend) not in sys.path:
        sys.path.insert(0, str(twin_backend))

    from twin.schedule_simops import P6ScheduleClient, optimize_schedule_cutline

    manifest_path = repo_root / "data" / "upstream" / "unit5a-v2" / "bundle_manifest.json"
    manifest_sha = _sha256_file(manifest_path)
    if manifest_sha != PINNED_V2_MANIFEST_SHA256:
        raise ValueError(f"Pinned unit5a-v2 bundle_manifest.json SHA-256 mismatch: {manifest_sha}")

    t0 = time.perf_counter()
    cli = P6ScheduleClient(data_dir=repo_root / "data")
    opt = optimize_schedule_cutline(
        schedule_client=cli,
        max_direct_budget_usd=3_500_000.0,
        max_duration_days=28,
        as_of_month="T-0",
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "target": "cutline",
        "metric_name": "cutline_lpo_objective",
        "metric_value": float(opt["objective_score"]),
        "direction": "higher",
        "fixtures_sha256": {
            "unit5a_v2_manifest": manifest_sha,
        },
        "secondary_metrics": {
            "selected_count": opt["selected_count"],
            "deferred_count": opt["deferred_count"],
            "selected_total_direct_cost_usd": opt["selected_total_direct_cost_usd"],
            "projected_duration_days": opt["projected_duration_days"],
            "projected_lpo_usd": opt["projected_lpo_usd"],
            "critical_path_protected": opt["critical_path_protected"],
            "elapsed_ms": elapsed_ms,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run deterministic TAR Twin experiment evaluation.")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--target", choices=("matcher", "cutline"), default="matcher")
    parser.add_argument("--baseline-score", type=float, default=None)
    parser.add_argument(
        "--log-jsonl",
        "--log",
        dest="log_jsonl",
        type=Path,
        default=None,
        help="Optional JSONL file to append experiment record",
    )
    parser.add_argument(
        "--description",
        "--note",
        dest="description",
        type=str,
        default="baseline evaluation",
    )
    parser.add_argument(
        "--skip-checks",
        action="store_true",
        help="Skip running scripts/check.sh gate; emits status 'unevaluated' instead of 'keep'",
    )
    args = parser.parse_args(argv)
    repo_root = args.repo.resolve()

    if args.target == "cutline":
        result = evaluate_cutline(repo_root)
        baseline_score = BASELINE_CUTLINE_OBJECTIVE if args.baseline_score is None else float(args.baseline_score)
    else:
        result = evaluate_matcher(repo_root)
        baseline_score = BASELINE_MATCHER_F1 if args.baseline_score is None else float(args.baseline_score)
    meets_baseline = float(result["metric_value"]) >= baseline_score

    checks_passed: bool | None = None
    checks_stderr_tail: str | None = None
    if not args.skip_checks:
        check_proc = subprocess.run(
            ["bash", str(repo_root / "scripts" / "check.sh")],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        checks_passed = check_proc.returncode == 0
        if not checks_passed:
            combined = ((check_proc.stderr or "") + "\n" + (check_proc.stdout or "")).strip()
            checks_stderr_tail = combined[-600:] if combined else f"exit code {check_proc.returncode}"

    if not meets_baseline:
        status = "discard"
        exit_code = 1
    elif checks_passed is False:
        status = "checks_failed"
        exit_code = 1
    elif checks_passed is None:
        status = "unevaluated"
        exit_code = 0
    else:
        status = "keep"
        exit_code = 0

    record: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "commit": _git_short_head(repo_root),
        "description": args.description,
        "baseline_score": baseline_score,
        "delta_vs_baseline": round(float(result["metric_value"]) - baseline_score, 6),
        **result,
        "checks_passed": checks_passed,
        "checks_stderr_tail": checks_stderr_tail,
        "status": status,
    }

    if args.log_jsonl is not None:
        args.log_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with args.log_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")

    print(json.dumps(record, indent=2, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
