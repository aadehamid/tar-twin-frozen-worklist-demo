#!/usr/bin/env python3
"""Pre-warm the Twin's bounded external AI response cache before a workshop or shared demo.

Sync the Twin and warm the walkthrough, graph, and Explore views. Only --live-decisions
requests live matching and Explore decisions. Live graph explanations require --token with
an admin JWT in open-demo mode (DEMO_OPEN_ACCESS=true) or a signed-in Issued Account token
in private exercises; without authorization, live_access="sign_in" exits 1. Offline stacks
without external AI return live_access="off" and exit 0.

Usage:
    python3 scripts/warmup_ai_cache.py --base-url http://127.0.0.1:8000 --exercise-id EX-DEMO [--token <JWT>]
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


STARTER_EXPLORE_QUERIES = [
    "What shares isolation envelope ENV-510-02 with E-5101B?",
    "Show all duplicate work requests and overlap hours",
    "What drops below a $20M budget cut line?",
    "Show unmatched work requests and wrong-unit findings",
]

STARTER_GRAPH_TARGETS = [
    ("equipment_neighborhood", "E-5101B", "plot"),
    ("envelope_subgraph", "ENV-510-02", "pid"),
    ("equipment_neighborhood", "C-5101", "plot"),
]


def _req(url: str, *, method: str = "GET", payload: dict | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        return exc.code, {"error": exc.reason}


def main() -> int:
    parser = argparse.ArgumentParser(description="Pre-warm Twin external AI cache before a shared demo.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Edge base URL (default http://127.0.0.1:8000)")
    parser.add_argument("--exercise-id", default="EX-DEMO", help="Exercise ID to warm up (default EX-DEMO)")
    parser.add_argument("--token", default="", help="Optional Bearer JWT for authenticated local mode")
    parser.add_argument("--live-decisions", action="store_true", help="Request live decisions instead of workshop recordings")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    ex_id = args.exercise_id
    hdrs: dict[str, str] = {}
    if args.token:
        hdrs["Authorization"] = f"Bearer {args.token}"

    steps = 0
    ok = 0

    print(f"Warming Twin AI cache at {base} for {ex_id}...")

    # 1. Keep workshop decisions offline unless explicitly requested.
    steps += 1
    live = "true" if args.live_decisions else "false"
    code, body = _req(f"{base}/twin/api/v1/sync?exercise_id={ex_id}&use_ai=true&live_ai={live}", method="POST", headers=hdrs)
    print(f"  [sync] HTTP {code}")
    if args.live_decisions and (code != 200 or body.get("live_decisions_ready") is not True):
        print("Live decision warmup unavailable. Check the exercise grant, configuration and sync results.")
        return 1
    if code == 200:
        ok += 1

    # 2. Featured deterministic vs AI decision walkthrough
    steps += 1
    code, _ = _req(f"{base}/twin/api/v1/matching/featured-walkthrough?exercise_id={ex_id}", headers=hdrs)
    print(f"  [featured-walkthrough] HTTP {code}")
    if code == 200:
        ok += 1

    # 3. Starter Explore queries
    for q in STARTER_EXPLORE_QUERIES:
        steps += 1
        code, _ = _req(
            f"{base}/twin/api/v1/explore/query",
            method="POST",
            payload={"exercise_id": ex_id, "query": q, "allow_external_ai": args.live_decisions},
            headers=hdrs,
        )
        print(f"  [explore] HTTP {code}: {q[:52]}")
        if code == 200:
            ok += 1

    # 4. Graph narrative explanations (external AI when configured and authorized)
    live_skipped = False
    live_off = False
    for mode, target, origin in STARTER_GRAPH_TARGETS:
        steps += 1
        code, body = _req(
            f"{base}/twin/api/v1/graph/explain",
            method="POST",
            payload={
                "exercise_id": ex_id,
                "mode": mode,
                "target_id": target,
                "origin_view": origin,
                "node_count": 14,
                "edge_count": 18,
                "use_ai": True,
            },
            headers=hdrs,
        )
        live_access = body.get("live_access") if isinstance(body, dict) else None
        if code == 200 and live_access == "sign_in":
            live_skipped = True
            print(f"  [graph/explain] HTTP {code} (live_access=sign_in, skipped live warming): {mode} ({target})")
        elif code == 200 and live_access == "off":
            live_off = True
            ok += 1
            print(f"  [graph/explain] HTTP {code} (live_access=off, external AI unconfigured or off; offline mode): {mode} ({target})")
        else:
            print(f"  [graph/explain] HTTP {code}: {mode} ({target})")
            if code == 200:
                ok += 1

    print(f"Cache warm-up complete: {ok}/{steps} calls succeeded.")
    if live_off:
        print("Note: External AI is unconfigured or off (live_access=off). Completed in offline mode.")
    if live_skipped:
        print(
            "Warning: Graph explanation live warming was skipped because live_access was 'sign_in'. "
            "Pass --token <ADMIN_JWT> in open-demo mode, or verify external AI configuration and exercise policy."
        )
        return 1
    return 0 if ok == steps else 1


if __name__ == "__main__":
    sys.exit(main())
