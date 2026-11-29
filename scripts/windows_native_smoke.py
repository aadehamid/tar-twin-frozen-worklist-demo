#!/usr/bin/env python3
"""Cross-platform offline native smoke test for the local laptop profile (Windows, macOS, Linux).

Boots IMPACT Web (SQLite) and the Digital Twin (in-memory plant store + built SPAs) on loopback
with AUTH_MODE=local, DEMO_OPEN_ACCESS=true, and DECIDER_API_KEY="" (strictly offline rules-only),
verifies frictionless guest exploration, protected TAR Controls, read-only write-through default,
bundle validation, synthetic P6/EPCC asset context, and scripts/warmup_ai_cache.py.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _http(url: str, *, method: str = "GET", payload: dict | None = None, headers: dict[str, str] | None = None) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _wait_health(url: str, proc: subprocess.Popen[str], label: str, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=5)
            raise RuntimeError(f"{label} exited early ({proc.returncode}):\nSTDOUT:\n{out}\nSTDERR:\n{err}")
        try:
            code, _ = _http(url)
            if code == 200:
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"{label} did not become healthy at {url} within {timeout_s}s")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="tar_win_smoke_") as tmp_dir:
        db_path = Path(tmp_dir) / "impactweb_smoke.db"
        # Use forward slashes in SQLite URI for Windows drive paths (e.g. sqlite:///C:/...)
        db_uri = f"sqlite:///{db_path.as_posix()}"

        base_env = os.environ.copy()
        base_env.update(
            {
                "AUTH_MODE": "local",
                "DEMO_OPEN_ACCESS": "true",
                "DISABLE_DEMO_LOGINS": "false",
                "JWT_SECRET": "smoke-local-jwt-secret",
                "EDGE_AUTH_SECRET": "smoke-local-edge-secret",
                "TWIN_SYNC_TOKEN": "smoke-local-sync-token",
                "TWIN_RAISE_TOKEN": "smoke-local-raise-token",
                "FACILITATOR_EMAILS": "facilitator@demo.local",
                "SCENARIO_DIR": str(REPO_ROOT / "data" / "scenario"),
                "SHAPES_PATH": str(REPO_ROOT / "specs" / "shapes.ttl"),
                "DECIDER_API_KEY": "",  # Strictly offline / rules-only
            }
        )

        iw_env = dict(base_env)
        iw_env["PYTHONPATH"] = str(REPO_ROOT / "apps" / "impactweb" / "backend")
        iw_env["DATABASE_URL"] = db_uri

        tw_env = dict(base_env)
        tw_env["PYTHONPATH"] = str(REPO_ROOT / "apps" / "twin" / "backend")
        tw_env["IMPACTWEB_URL"] = "http://127.0.0.1:18001"
        tw_env["NEO4J_URI"] = ""  # In-memory plant store when testing natively without Linux Docker

        iw_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "impactweb.asgi:app", "--host", "127.0.0.1", "--port", "18001"],
            cwd=str(REPO_ROOT),
            env=iw_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        tw_proc: subprocess.Popen[str] | None = None
        try:
            _wait_health("http://127.0.0.1:18001/api/v1/utils/health-check/", iw_proc, "impactweb")
            print("[ok] IMPACT Web healthy on 127.0.0.1:18001")

            tw_proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "twin.asgi:app", "--host", "127.0.0.1", "--port", "18002"],
                cwd=str(REPO_ROOT),
                env=tw_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            _wait_health("http://127.0.0.1:18002/api/v1/utils/health-check/", tw_proc, "twin")
            print("[ok] Digital Twin healthy on 127.0.0.1:18002")

            # 1. Built SPA HTML served cleanly
            s_iw_html, iw_html = _http("http://127.0.0.1:18001/")
            s_tw_html, tw_html = _http("http://127.0.0.1:18002/")
            assert s_iw_html == 200 and "<html" in iw_html.lower(), f"IMPACT Web SPA check failed: {s_iw_html}"
            assert s_tw_html == 200 and "<html" in tw_html.lower(), f"Twin SPA check failed: {s_tw_html}"

            # 2. Frictionless local open access resolves to non-admin planner guest; TAR Controls stay 403
            s_mode, mode_raw = _http("http://127.0.0.1:18001/api/v1/auth/mode")
            mode_json = json.loads(mode_raw)
            assert s_mode == 200 and mode_json["auth_mode"] == "local" and mode_json["demo_open_access"] is True

            s_me, me_raw = _http("http://127.0.0.1:18001/api/v1/auth/me")
            me_json = json.loads(me_raw)
            assert s_me == 200 and me_json["email"] == "j.planner@demo.local" and me_json["is_admin"] is False

            s_adm, _ = _http("http://127.0.0.1:18001/api/v1/admin/activity")
            assert s_adm == 403, f"Expected 403 on anonymous admin activity, got {s_adm}"

            s_ex, ex_raw = _http("http://127.0.0.1:18001/api/v1/exercises/EX-DEMO")
            assert s_ex == 200 and json.loads(ex_raw)["twin_write_through"] is False

            # 3. Twin offline sync, clusters, bundle validation, KPIs, and synthetic P6/EPCC context
            s_sync, _ = _http("http://127.0.0.1:18002/api/v1/sync?exercise_id=EX-DEMO", method="POST")
            assert s_sync == 200, f"Twin sync failed: {s_sync}"

            s_cl, cl_raw = _http("http://127.0.0.1:18002/api/v1/clusters?exercise_id=EX-DEMO")
            cl_json = json.loads(cl_raw)
            first_cl = (cl_json["isolation_clusters"] + cl_json["scaffold_clusters"] + cl_json["access_clusters"])[0]
            assert s_cl == 200 and first_cl["validation_status"] == "pending"

            s_val, val_raw = _http(
                f"http://127.0.0.1:18002/api/v1/clusters/{first_cl['id']}/validate?exercise_id=EX-DEMO",
                method="POST",
                payload={"decision": "confirm", "note": "Windows native smoke check"},
            )
            assert s_val == 200 and json.loads(val_raw)["validation_status"] == "confirmed"

            s_kpi, kpi_raw = _http("http://127.0.0.1:18002/api/v1/kpis?exercise_id=EX-DEMO")
            kpi_json = json.loads(kpi_raw)
            assert s_kpi == 200 and kpi_json["twin_write_through"] is False
            assert kpi_json["confirmed_shared_hours_saved"] == int(first_cl["shared_hours"])

            s_ctx, ctx_raw = _http("http://127.0.0.1:18002/api/v1/plant/equipment/E-201B/context?exercise_id=EX-DEMO")
            ctx_json = json.loads(ctx_raw)
            assert s_ctx == 200 and ctx_json["p6_schedule_history"]["provenance"] == "SYNTHETIC"
            assert ctx_json["epcc_cost_history"]["provenance"] == "SYNTHETIC"

            # 4. Run warmup_ai_cache.py natively on this platform against Twin
            warm = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "warmup_ai_cache.py"),
                    "--base-url",
                    "http://127.0.0.1:18002",
                    "--exercise-id",
                    "EX-DEMO",
                ],
                cwd=str(REPO_ROOT),
                check=False,
            )
            assert warm.returncode == 0, f"warmup_ai_cache.py exited with {warm.returncode}"
            print("[ok] All Windows/native offline smoke checks passed.")
            return 0
        finally:
            for p in (tw_proc, iw_proc):
                if p is not None and p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        p.kill()


if __name__ == "__main__":
    raise SystemExit(main())
