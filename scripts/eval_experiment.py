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

PINNED_WORK_REQUESTS_SHA256 = "23ee611bc10bfca7bed38876d3260b5af0a93788a9aee8529076963b775aaf6c"
PINNED_ANSWER_KEY_SHA256 = "fffbc92ff39040d2a0c8ff400fec40921174562943e834759f8db371098b9bbc"
PINNED_V2_MANIFEST_SHA256 = "d70af85c778bf8abba2f51b7c24142bec1425535a77472338b44dcda52d8ae51"
BASELINE_MATCHER_F1 = 0.861357
BASELINE_CUTLINE_OBJECTIVE = 0.450000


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
    """Replay the pinned planning benchmark with a made-up bundle, independent of runtime settings."""
    twin_backend = repo_root / "apps" / "twin" / "backend"
    if str(twin_backend) not in sys.path:
        sys.path.insert(0, str(twin_backend))

    from twin.contracts import UpstreamV2BundleLoader
    from twin.schedule_simops import P6ScheduleClient, optimize_schedule_cutline

    v2_dir = repo_root / "data" / "upstream" / "unit5a-v2"
    manifest_path = v2_dir / "bundle_manifest.json"
    manifest_sha = _sha256_file(manifest_path)
    if manifest_sha != PINNED_V2_MANIFEST_SHA256:
        raise ValueError(f"Pinned unit5a-v2 bundle_manifest.json SHA-256 mismatch: {manifest_sha}")

    loader = UpstreamV2BundleLoader(v2_dir)
    sched_doc = loader.schedule
    people_doc = loader.people
    craft_caps = {k: int(v) for k, v in people_doc.get("craft_daily_caps", {}).items()}
    acts_by_id = {str(a["activity_id"]): a for a in sched_doc["activities"]}
    mandatory_ids = {aid for aid, a in acts_by_id.items() if bool(a.get("is_critical"))}
    rate_usd_hr = float(sched_doc["economics"].get("blended_craft_rate_usd_per_hr", 145.0))
    lp_daily = float(sched_doc["economics"]["lp_daily_outage_margin_usd"])
    planned_days = int(sched_doc["economics"].get("planned_duration_days", 28))

    t0 = time.perf_counter()
    sys.path.insert(0, str(repo_root / "tests"))
    from world_bundle_example import example_world, planning_files

    fixture = example_world(planning_files())
    cli = P6ScheduleClient(data_dir=repo_root / "data", world=fixture, world_mode="pinned")
    budget_cap = 3_500_000.0
    duration_cap = 28
    opt = optimize_schedule_cutline(
        schedule_client=cli,
        max_direct_budget_usd=budget_cap,
        max_duration_days=duration_cap,
        as_of_month="T-0",
    )
    probe_infeasible = optimize_schedule_cutline(
        schedule_client=cli,
        max_direct_budget_usd=budget_cap,
        max_duration_days=14,
        as_of_month="T-0",
    )
    probe_unpublished = optimize_schedule_cutline(
        schedule_client=cli,
        max_direct_budget_usd=budget_cap,
        max_duration_days=duration_cap,
        as_of_month="T-1",
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # Independent verification against pinned fixtures (prevents self-reported objective gaming)
    selected_ids = [str(a["activity_id"]) for a in opt.get("selected_activities", [])]
    if len(selected_ids) != len(set(selected_ids)):
        raise ValueError("Cutline optimizer returned duplicate selected activity IDs")
    unknown_ids = [aid for aid in selected_ids if aid not in acts_by_id]
    if unknown_ids:
        raise ValueError(f"Cutline optimizer returned unknown activity IDs: {unknown_ids}")

    critical_covered = mandatory_ids.issubset(set(selected_ids))
    recomputed_cost = 0.0
    max_finish_shift = 0
    mandatory_daily: dict[tuple[int, str], int] = {}
    selected_daily: dict[tuple[int, str], int] = {}
    calendars = {r["activity_id"]: r["active_shifts"] for r in sched_doc["shift_reviews"]}
    for aid in selected_ids:
        raw = acts_by_id[aid]
        shifts = calendars.get(aid, range(raw["current_start_shift"], raw["current_finish_shift"] + 1))
        hc = raw["headcount_per_shift"]
        recomputed_cost += float(len(shifts) * sched_doc["shift_hours"] * hc * rate_usd_hr)
        max_finish_shift = max(max_finish_shift, int(raw["current_finish_shift"]))
        craft = str(raw.get("primary_craft", "boilermaker"))
        for sh in shifts:
            day = (sh - 1) // 2 + 1
            selected_daily[(day, craft)] = selected_daily.get((day, craft), 0) + hc
            if aid in mandatory_ids:
                mandatory_daily[(day, craft)] = mandatory_daily.get((day, craft), 0) + hc

    recomputed_days = round(max_finish_shift / 2.0, 1)
    recomputed_budget_ok = recomputed_cost <= budget_cap
    recomputed_duration_ok = recomputed_days <= float(duration_cap)
    # Any optional-activity addition that causes or worsens a craft cap breach fails verification
    optional_craft_breaches = sum(
        1
        for (day, craft), total_hc in selected_daily.items()
        if total_hc > craft_caps[craft] and total_hc > mandatory_daily.get((day, craft), 0)
    )
    total_craft_breaches = sum(
        1
        for (day, craft), total_hc in selected_daily.items()
        if total_hc > craft_caps[craft]
    )
    infeasible_probe_ok = (not probe_infeasible.get("duration_feasible")) and float(probe_infeasible.get("objective_score", -1)) == 0.0
    unpublished_probe_ok = (not probe_unpublished.get("schedule_available")) and float(probe_unpublished.get("objective_score", -1)) == 0.0

    # Independently verify API's reported feasibility flags, totals, and craft-violation count agree with ground truth
    recomputed_craft_ok = total_craft_breaches == 0
    recomputed_all_ok = recomputed_budget_ok and recomputed_duration_ok and recomputed_craft_ok and critical_covered
    api_reports_consistent = (
        bool(opt.get("budget_feasible")) == recomputed_budget_ok
        and bool(opt.get("duration_feasible")) == recomputed_duration_ok
        and bool(opt.get("craft_feasible")) == recomputed_craft_ok
        and bool(opt.get("all_constraints_feasible")) == recomputed_all_ok
        and bool(opt.get("critical_path_protected")) == critical_covered
        and round(float(opt.get("selected_total_direct_cost_usd", -1.0)), 2) == round(recomputed_cost, 2)
        and round(float(opt.get("projected_duration_days") or -1.0), 1) == recomputed_days
        and opt.get("lp_daily_outage_margin_usd") == lp_daily
        and opt.get("projected_lpo_usd") == round(recomputed_days * lp_daily, 2)
        and len(opt.get("craft_violation_days") or []) == total_craft_breaches
    )

    invariants_ok = (
        critical_covered
        and recomputed_budget_ok
        and recomputed_duration_ok
        and optional_craft_breaches == 0
        and infeasible_probe_ok
        and unpublished_probe_ok
        and api_reports_consistent
    )
    if not invariants_ok:
        verified_score = 0.0
    else:
        coverage_ratio = len(selected_ids) / max(len(acts_by_id), 1)
        lpo_penalty = max(0.0, (recomputed_days - planned_days) * 0.15)
        craft_penalty = min(0.30, total_craft_breaches * 0.05)
        verified_score = round(
            max(
                0.0,
                (0.65 * coverage_ratio)
                + (0.20 if critical_covered else 0.0)
                + (0.15 if total_craft_breaches == 0 else 0.0)
                - lpo_penalty
                - craft_penalty,
            ),
            6,
        )

    return {
        "target": "cutline",
        "metric_name": "cutline_lpo_objective",
        "metric_value": verified_score,
        "direction": "higher",
        "fixtures_sha256": {
            "unit5a_v2_manifest": manifest_sha,
            "example_world_manifest": fixture.manifest_sha256,
        },
        "secondary_metrics": {
            "selected_count": len(selected_ids),
            "deferred_count": len(acts_by_id) - len(selected_ids),
            "selected_total_direct_cost_usd": round(recomputed_cost, 2),
            "projected_duration_days": recomputed_days,
            "projected_lpo_usd": round(recomputed_days * lp_daily, 2),
            "critical_path_protected": critical_covered,
            "optional_craft_breaches": optional_craft_breaches,
            "mandatory_craft_breach_days": total_craft_breaches,
            "infeasible_probe_ok": infeasible_probe_ok,
            "unpublished_probe_ok": unpublished_probe_ok,
            "invariants_ok": invariants_ok,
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
