#!/usr/bin/env python3
"""Generate all Pearland Refinery A Unit 5A (510-series) deterministic structured scenario artifacts.

Usage:
    python3 jobs/generate_scenario.py --seed 20280510 --out data/scenario

Note on hybrid data split (docs/decisions.md D18):
- This deterministic Python generator owns ALL structured JSONs, pyDEXPI 2.0.1 XML sheets,
  exercise fixtures, Master Blinds List CSV, and manifest.json.
- Kimi K3.1 Pro (kimi-code/k3.1-pro) owns the non-deterministic visual and unstructured
  artifacts (5 interactive ISA 5.1 P&ID SVGs, Outlook .eml emails, and engineering/inspection/
  lookback PDFs), tracked separately in data/scenario/kimi-manifest.json so re-running this
  script never clobbers Kimi-authored assets.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import defaultdict
from pathlib import Path

JOBS_DIR = Path(__file__).resolve().parent
if str(JOBS_DIR) not in sys.path:
    sys.path.insert(0, str(JOBS_DIR))

from scenario.dexpi_builder import generate_all_dexpi_sheets  # noqa: E402
from scenario.physics import build_process_basis  # noqa: E402
from scenario.plant_spec import (  # noqa: E402
    build_equipment_master_and_envelopes,
    build_plot_plan,
    build_scenario_config,
)
from scenario.schemas import ManifestDoc  # noqa: E402
from scenario.worklist import build_worklist_and_related  # noqa: E402


def _write_json_obj(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def _write_json(path: Path, model) -> None:
    _write_json_obj(path, model.model_dump(mode="json"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_exercise_fixtures(out_dir: Path, work_requests_doc, clusters_dups_doc) -> list[Path]:
    fix_dir = out_dir / "fixtures"
    fix_dir.mkdir(parents=True, exist_ok=True)
    wrs = work_requests_doc.work_requests
    all_cluster_ids = (
        [c.id for c in clusters_dups_doc.isolation_clusters]
        + [c.id for c in clusters_dups_doc.scaffold_clusters]
        + [c.id for c in clusters_dups_doc.access_clusters]
    )

    by_group: dict[str, list] = defaultdict(list)
    for wr in wrs:
        by_group[wr.source_group].append(wr)

    def _briefings(subset_ids: set[str]) -> dict[str, dict]:
        packs: dict[str, dict] = {}
        for grp in ("fixed_equipment", "rotating", "inspection", "operations", "projects", "instrumentation"):
            unsubmitted = [w for w in by_group.get(grp, []) if w.request_id not in subset_ids]
            packs[grp] = {
                "source_group": grp,
                "unsubmitted_need_count": len(unsubmitted),
                "mandatory_need_count": sum(1 for w in unsubmitted if w.mandatory),
                "areas": sorted({w.area for w in unsubmitted}),
                "total_estimated_hours": sum(w.estimate_hours for w in unsubmitted),
                "sample_needs": [
                    {
                        "reference_id": w.request_id,
                        "title": w.title,
                        "area": w.area,
                        "driver": w.driver,
                        "mandatory": w.mandatory,
                        "estimate_hours": w.estimate_hours,
                    }
                    for w in unsubmitted[:8]
                ],
            }
        return packs

    written: list[Path] = []
    specs = [
        ("seeded", [w.request_id for w in wrs], True, all_cluster_ids),
        ("partial", [w.request_id for w in wrs[:100]], True, all_cluster_ids),
        ("blank", [], False, []),
    ]
    for kind, rids, uses_key, cl_ids in specs:
        p = fix_dir / f"{kind}.json"
        _write_json_obj(
            p,
            {
                "fixture_version": 1,
                "kind": kind,
                "event_id": work_requests_doc.event_id,
                "site": work_requests_doc.site,
                "unit": work_requests_doc.unit,
                "budget_target_usd": work_requests_doc.budget_target_usd,
                "expected_request_count": len(rids),
                "request_ids": rids,
                "uses_planted_answer_key": uses_key,
                "planted_cluster_ids": cl_ids,
                "briefing_packs": _briefings(set(rids)),
            },
        )
        written.append(p)
    return written


def _write_master_blinds_list(out_dir: Path, master, envelopes) -> Path:
    docs_dir = out_dir / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)
    csv_path = docs_dir / "unit-5a-master-blinds-list.csv"
    valve_by_tag = {v.tag: v for v in master.valves}
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "blind_tag",
            "envelope_id",
            "envelope_name",
            "boundary_valve_tag",
            "valve_type",
            "parent_equipment",
            "area",
            "pid_sheet",
            "functional_location",
            "service_description",
            "provenance",
        ]
    )
    seq = 1
    for env in envelopes.envelopes:
        for vtag in env.boundary_valves:
            v = valve_by_tag[vtag]
            writer.writerow(
                [
                    f"BL-510-{seq:03d}",
                    env.id,
                    env.name,
                    v.tag,
                    v.valve_type,
                    v.parent_equipment,
                    v.area,
                    v.sheet,
                    v.functional_location,
                    v.description,
                    "SYNTHETIC",
                ]
            )
            seq += 1
    csv_path.write_text(buf.getvalue(), encoding="utf-8")
    return csv_path


def generate(seed: int, out_dir: Path) -> Path:
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    scenario_config = build_scenario_config()
    process_basis = build_process_basis()
    master, envelopes = build_equipment_master_and_envelopes()
    plot_plan = build_plot_plan()
    work_requests, answer_key, clusters_dups, late_scope = build_worklist_and_related(
        master, envelopes, seed=seed
    )

    json_artifacts = {
        "scenario-config.json": scenario_config,
        "process-basis.json": process_basis,
        "equipment-master.json": master,
        "plot-plan.json": plot_plan,
        "isolation-envelopes.json": envelopes,
        "work-requests.json": work_requests,
        "answer-key.json": answer_key,
        "clusters-and-duplicates.json": clusters_dups,
        "late-scope.json": late_scope,
    }
    for rel, model in json_artifacts.items():
        _write_json(out_dir / rel, model)

    dexpi_paths = generate_all_dexpi_sheets(out_dir / "dexpi")
    fixture_paths = _write_exercise_fixtures(out_dir, work_requests, clusters_dups)
    blinds_csv = _write_master_blinds_list(out_dir, master, envelopes)

    file_hashes: dict[str, str] = {}
    for rel in sorted(json_artifacts):
        file_hashes[rel] = _sha256(out_dir / rel)
    for p in sorted([*dexpi_paths, *fixture_paths, blinds_csv]):
        rel = p.relative_to(out_dir).as_posix()
        file_hashes[rel] = _sha256(p)

    manifest = ManifestDoc(
        seed=seed,
        event_id=scenario_config.event_id,
        unit=scenario_config.unit,
        files=file_hashes,
    )
    manifest_path = out_dir / "manifest.json"
    _write_json(manifest_path, manifest)
    return manifest_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic Unit 5A (510-series) scenario artifacts.")
    parser.add_argument("--seed", type=int, default=20280510)
    parser.add_argument("--out", type=Path, default=Path("data/scenario"))
    args = parser.parse_args(argv)
    manifest_path = generate(args.seed, args.out)
    print(f"Generated Pearland Refinery A Unit 5A scenario artifacts and manifest at {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
