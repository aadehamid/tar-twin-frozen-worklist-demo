#!/usr/bin/env python3
"""Offline discovery-risk modeling harness with explicit local-checkpoint TabPFN support and deterministic Python fallback.

Runs completely offline with zero paid API keys required:
- `--backend fallback` (or `--backend auto` when no local checkpoint is supplied): uses a deterministic,
  transparent Empirical-Bayes logistic + log-ratio tabular model calibrated from PPC `unit5a-v2/`
  (`TAR-5A-2025` 31-n6 actuals + Unit 5A IOW streams) and labels output `deterministic_local_fallback`.
- `--backend tabpfn --model-checkpoint /path/to/checkpoint.ckpt`: disables telemetry/downloads, trains
  strictly via Leave-One-Out cross-validation on cutoff-valid structural features for the Discovery-only
  target (`scope_bucket == "Discovery"`), and labels output honestly as `tabpfn_local_checkpoint`.

All outputs carry explicit `provenance: "SYNTHETIC"` and `model_backend` provenance so the Twin UI
never presents synthetic demonstration priors as live plant failure forecasts.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z))))


def _build_feature_rows(data_dir: Path) -> tuple[list[dict[str, Any]], str]:
    v2_dir = data_dir / "upstream" / "unit5a-v2"
    manifest_bytes = (v2_dir / "bundle_manifest.json").read_bytes()
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()

    ot_doc = json.loads((v2_dir / "ot" / "unit5a-iow-telemetry-t12-t0.json").read_text(encoding="utf-8"))
    erp_doc = json.loads((v2_dir / "erp" / "unit5a-erpnext-projection.json").read_text(encoding="utf-8"))

    ot_by_eq = {s["equipment_tag"]: s for s in ot_doc["asset_streams"]}
    actuals_by_eq = {a["equipment_tag"]: a for a in erp_doc["historical_actuals_2025"]}

    all_tags = sorted(set(ot_by_eq.keys()) | set(actuals_by_eq.keys()))
    rows: list[dict[str, Any]] = []
    for tag in all_tags:
        ot = ot_by_eq.get(tag)
        act = actuals_by_eq.get(tag)
        cum_iow_h = 0
        latest_status = "no_iow_stream"
        iow_tier = "informational"
        damage_mech = "General mechanical integrity"
        if ot:
            cum_iow_h = sum(int(pt["monthly_excursion_hours"]) for pt in ot["points"])
            latest_status = str(ot["points"][-1]["iow_status"])
            iow_tier = str(ot["iow_tier"])
            damage_mech = str(ot["damage_mechanism"])

        planned_h = float(act["planned_hours"]) if act else 180.0
        actual_h = float(act["actual_hours"]) if act else planned_h
        planned_usd = float(act["planned_cost_usd"]) if act else planned_h * 290.0
        actual_usd = float(act["actual_cost_usd"]) if act else planned_usd
        hist_growth_ratio = max(0.0, (actual_h - planned_h) / max(planned_h, 1.0))
        hist_bucket = str(act["scope_bucket"]) if act else "Base"
        no_defect = bool(act["no_defect_found"]) if act else False
        eq_class = str(act["equipment_class"]) if act else "vessel"
        iso_mode = str(act["iso14224_failure_mode"]) if act else "UNK"

        rows.append(
            {
                "equipment_tag": tag,
                "equipment_class": eq_class,
                "damage_mechanism": damage_mech,
                "iso14224_failure_mode": iso_mode,
                "iow_tier": iow_tier,
                "latest_iow_status": latest_status,
                "cumulative_iow_excursion_hours": cum_iow_h,
                "hist_planned_hours_2025": planned_h,
                "hist_actual_hours_2025": actual_h,
                "hist_planned_cost_usd_2025": planned_usd,
                "hist_actual_cost_usd_2025": actual_usd,
                "hist_growth_ratio_2025": round(hist_growth_ratio, 4),
                "hist_scope_bucket_2025": hist_bucket,
                "hist_no_defect_found_2025": no_defect,
            }
        )
    return rows, manifest_sha


def _score_deterministic_fallback(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Transparent Empirical-Bayes tabular scorer grounded in TAR-5A-2025 actuals and API RP 584 IOW severity."""
    status_weight = {
        "critical_exceedance": 1.65,
        "standard_exceedance": 0.95,
        "informational_alert": 0.25,
        "normal": -0.75,
        "no_iow_stream": -0.20,
    }
    bucket_weight = {
        "Discovery": 1.25,
        "Emergent": 0.40,
        "Base": -0.45,
    }
    scored: list[dict[str, Any]] = []
    for row in rows:
        iow_term = status_weight.get(row["latest_iow_status"], 0.0)
        excursion_term = min(1.5, math.log1p(row["cumulative_iow_excursion_hours"]) * 0.22)
        hist_term = bucket_weight.get(row["hist_scope_bucket_2025"], 0.0) + min(1.2, row["hist_growth_ratio_2025"] * 1.4)
        nof_penalty = -1.10 if row["hist_no_defect_found_2025"] else 0.0
        logit = -0.85 + iow_term + excursion_term + hist_term + nof_penalty
        prob = round(_sigmoid(logit), 4)

        base_growth = max(0.08, row["hist_growth_ratio_2025"]) if not row["hist_no_defect_found_2025"] else 0.04
        iow_uplift = 0.28 if row["latest_iow_status"] == "critical_exceedance" else (
            0.14 if row["latest_iow_status"] == "standard_exceedance" else 0.02
        )
        expected_growth_ratio = round(min(1.15, base_growth * 0.75 + iow_uplift), 4)
        expected_disc_hours = round(row["hist_planned_hours_2025"] * prob * expected_growth_ratio, 1)
        expected_disc_cost = round(row["hist_planned_cost_usd_2025"] * prob * expected_growth_ratio, 2)

        scored.append(
            {
                "equipment_tag": row["equipment_tag"],
                "equipment_class": row["equipment_class"],
                "damage_mechanism": row["damage_mechanism"],
                "iso14224_failure_mode": row["iso14224_failure_mode"],
                "latest_iow_status": row["latest_iow_status"],
                "cumulative_iow_excursion_hours": row["cumulative_iow_excursion_hours"],
                "hist_scope_bucket_2025": row["hist_scope_bucket_2025"],
                "hist_no_defect_found_2025": row["hist_no_defect_found_2025"],
                "discovery_probability": prob,
                "expected_growth_ratio_if_found": expected_growth_ratio,
                "expected_discovery_hours": expected_disc_hours,
                "expected_discovery_cost_usd": expected_disc_cost,
                "rbws_repeat_no_defect_flag": bool(
                    row["hist_no_defect_found_2025"] and row["cumulative_iow_excursion_hours"] == 0
                ),
            }
        )
    scored.sort(key=lambda r: (-r["discovery_probability"], r["equipment_tag"]))
    return scored


def _try_score_tabpfn_local_checkpoint(
    rows: list[dict[str, Any]],
    *,
    checkpoint_path: Path | None,
) -> list[dict[str, Any]] | None:
    """Run strictly offline Leave-One-Out TabPFN scoring ONLY with a pinned local checkpoint and cutoff-valid features."""
    if checkpoint_path is None or not checkpoint_path.is_file():
        return None
    os.environ["TABPFN_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        import numpy as np  # type: ignore[import-not-found]
        from tabpfn import TabPFNClassifier  # type: ignore[import-not-found]
    except Exception:
        return None

    # Strictly cutoff-valid pre-turnaround structural features (NO future 2028 telemetry mixed into 2025 target!)
    eq_classes = sorted({r["equipment_class"] for r in rows})
    iso_modes = sorted({r["iso14224_failure_mode"] for r in rows})
    X = np.array(
        [
            [
                float(eq_classes.index(r["equipment_class"])),
                float(iso_modes.index(r["iso14224_failure_mode"])),
                r["hist_planned_hours_2025"],
                r["hist_planned_cost_usd_2025"],
                1.0 if r["hist_no_defect_found_2025"] else 0.0,
            ]
            for r in rows
        ],
        dtype=float,
    )
    # Discovery-only binary target (excludes Emergent so probability strictly represents Discovery risk)
    y = np.array([1 if r["hist_scope_bucket_2025"] == "Discovery" else 0 for r in rows], dtype=int)
    if len(set(y.tolist())) < 2 or len(rows) < 4:
        return None

    try:
        loo_probs: list[float] = []
        for idx in range(len(rows)):
            mask = np.ones(len(rows), dtype=bool)
            mask[idx] = False
            if len(set(y[mask].tolist())) < 2:
                return None
            clf = TabPFNClassifier(device="cpu", model_path=str(checkpoint_path))
            clf.fit(X[mask], y[mask])
            loo_probs.append(float(clf.predict_proba(X[idx : idx + 1])[0, 1]))
    except Exception:
        return None

    fallback = _score_deterministic_fallback(rows)
    by_tag = {r["equipment_tag"]: r for r in fallback}
    for row, p in zip(rows, loo_probs):
        rec = by_tag[row["equipment_tag"]]
        prob = round(p, 4)
        rec["discovery_probability"] = prob
        rec["expected_discovery_hours"] = round(
            row["hist_planned_hours_2025"] * prob * rec["expected_growth_ratio_if_found"], 1
        )
        rec["expected_discovery_cost_usd"] = round(
            row["hist_planned_cost_usd_2025"] * prob * rec["expected_growth_ratio_if_found"], 2
        )
    out = list(by_tag.values())
    out.sort(key=lambda r: (-r["discovery_probability"], r["equipment_tag"]))
    return out


def generate_discovery_predictions(
    *,
    data_dir: Path,
    backend: str = "auto",
    model_checkpoint: Path | None = None,
) -> dict[str, Any]:
    rows, manifest_sha = _build_feature_rows(data_dir)
    if backend == "tabpfn":
        scored = _try_score_tabpfn_local_checkpoint(rows, checkpoint_path=model_checkpoint)
        if scored is None:
            raise RuntimeError(
                "Offline TabPFN backend requested (`--backend tabpfn`), but `--model-checkpoint` local file "
                "or offline `tabpfn` package is unavailable. Supply a local checkpoint or run `--backend fallback`."
            )
        chosen_backend = "tabpfn_local_checkpoint"
        eval_scheme = "leave_one_out_cv_discovery_only"
    elif backend == "auto":
        scored = _try_score_tabpfn_local_checkpoint(rows, checkpoint_path=model_checkpoint)
        if scored is not None:
            chosen_backend = "tabpfn_local_checkpoint"
            eval_scheme = "leave_one_out_cv_discovery_only"
        else:
            scored = _score_deterministic_fallback(rows)
            chosen_backend = "deterministic_local_fallback"
            eval_scheme = "deterministic_empirical_bayes_prior"
    elif backend == "fallback":
        scored = _score_deterministic_fallback(rows)
        chosen_backend = "deterministic_local_fallback"
        eval_scheme = "deterministic_empirical_bayes_prior"
    else:
        raise ValueError(f"Unsupported backend {backend!r}; choose 'auto', 'fallback', or 'tabpfn'")

    return {
        "schema_version": "1.1.0",
        "provenance": "SYNTHETIC",
        "unit_id": "5A",
        "site_code": "SITE-REF-A",
        "snapshot_as_of_month": "T-0",
        "upstream_bundle_manifest_sha256": manifest_sha,
        "generated_at_utc": datetime(2028, 4, 1, 0, 0, 0, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model_backend": chosen_backend,
        "evaluation_scheme": eval_scheme,
        "target_definition": "Discovery scope bucket risk prior (API 571/581 & TAR-5A-2025 31-n6 actuals)",
        "model_note": (
            "Synthetic demonstration discovery-risk priors calibrated from PPC Unit 5A TAR-5A-2025 actuals (31-n6) "
            "and WM-3 API RP 584 IOW excursion history. Default 4 GB VM execution uses the deterministic local "
            "fallback with zero external API keys; optional TabPFN runs strictly from a pinned local checkpoint "
            "using Leave-One-Out CV on cutoff-valid features."
        ),
        "asset_predictions": scored,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate offline Unit 5A discovery-risk predictions.")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parents[1] / "data")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "data" / "scenario" / "discovery-predictions.json",
    )
    parser.add_argument("--backend", choices=["auto", "fallback", "tabpfn"], default="auto")
    parser.add_argument("--model-checkpoint", type=Path, default=None)
    args = parser.parse_args()

    payload = generate_discovery_predictions(
        data_dir=args.data_dir,
        backend=args.backend,
        model_checkpoint=args.model_checkpoint,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"train_discovery_tabpfn: wrote {len(payload['asset_predictions'])} Unit 5A predictions "
        f"using backend={payload['model_backend']} to {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
