#!/usr/bin/env python3
"""Check a bundle of the PPC world and print what the Twin reads from it.

Usage: open_world_bundle.py FOLDER [--sha256 DIGEST] [--check-only]
The digest comes from data/upstream/world-bundle/lock.json. Pass one only to try a new bundle
before it is pinned.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "twin" / "backend"))

from twin import world_bundle  # noqa: E402


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a world bundle and print its Unit 5A.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--sha256", help="the digest of the manifest, to try a bundle that is not pinned")
    parser.add_argument("--check-only", action="store_true", help="Print only whether a private candidate verifies")
    given = parser.parse_args(arguments)
    try:
        found = world_bundle.open_unit5a(given.folder, given.sha256)
    except (world_bundle.consumer.BundleRefused, OSError) as error:
        print("Unit 5A bundle refused." if given.check_only else f"refused: {error}", file=sys.stderr)
        return 1
    except Exception:
        # A traceback can include private data. Keep a broken check distinct from a normal refusal.
        if not given.check_only:
            raise
        print("Unit 5A bundle check failed.", file=sys.stderr)
        return 2
    if given.check_only:
        print("Unit 5A bundle verified.")
        return 0
    scenario = json.loads((world_bundle.UPSTREAM.parent / "scenario" / "scenario-config.json").read_text(encoding="utf-8"))
    print(json.dumps({
        "bundle_version": found.bundle_version, "world_version": found.world_version,
        "outage_cents_per_day": found.outage._asdict(), "workshop_cents_per_day": world_bundle.workshop_value(scenario)._asdict(),
        "slices": {name: len(json.dumps(held)) for name, held in found.slices.items()},
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
