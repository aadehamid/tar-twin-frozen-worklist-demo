#!/usr/bin/env python3
"""Cross-platform offline native smoke test for the local laptop profile (Windows, macOS, Linux).

Boots IMPACT Web (SQLite) and the Digital Twin (in-memory plant store + built SPAs) on loopback
with AUTH_MODE=local, DEMO_OPEN_ACCESS=true, and DECIDER_API_KEY="" (strictly offline rules-only),
verifies frictionless guest exploration, protected TAR Controls, read-only write-through default,
bundle validation, synthetic P6/EPCC asset context, scripts/warmup_ai_cache.py, and (optionally)
an ephemeral Cloudflare Quick Tunnel via --cloudflared-bin.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _http(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _tail_file(path: Path, max_chars: int = 3000) -> str:
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    return text[-max_chars:]


def _wait_health(url: str, proc: subprocess.Popen[bytes], log_path: Path, label: str, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{label} exited early ({proc.returncode}):\n{_tail_file(log_path)}")
        try:
            code, _ = _http(url)
            if code == 200:
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"{label} did not become healthy at {url} within {timeout_s}s:\n{_tail_file(log_path)}")


def _verify_cloudflared_quick_tunnel(cloudflared_bin: str, target_url: str, tmp_dir: Path) -> None:
    """Start an ephemeral Cloudflare Quick Tunnel to target_url, verify remote HTTPS access, then close it."""
    cf_log = tmp_dir / "cloudflared.log"
    with cf_log.open("wb") as cf_fh:
        cf_proc = subprocess.Popen(
            [
                cloudflared_bin,
                "tunnel",
                "--no-autoupdate",
                "--protocol",
                "http2",
                "--url",
                target_url,
            ],
            stdout=cf_fh,
            stderr=subprocess.STDOUT,
        )
        try:
            tunnel_url: str | None = None
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                if cf_proc.poll() is not None:
                    raise RuntimeError(f"cloudflared exited early ({cf_proc.returncode}):\n{_tail_file(cf_log)}")
                m = TRYCLOUDFLARE_RE.search(_tail_file(cf_log, 16000))
                if m:
                    tunnel_url = m.group(0)
                    break
                time.sleep(0.5)
            if not tunnel_url:
                raise TimeoutError(f"cloudflared did not publish a trycloudflare.com URL:\n{_tail_file(cf_log)}")
            print(f"[ok] Ephemeral Cloudflare Quick Tunnel assigned: {tunnel_url}")

            # Wait for DNS propagation and edge route readiness
            ready_deadline = time.monotonic() + 45.0
            last_err = ""
            while time.monotonic() < ready_deadline:
                try:
                    code, raw = _http(f"{tunnel_url}/api/v1/auth/mode", timeout=10.0)
                    if code == 200 and json.loads(raw).get("demo_open_access") is True:
                        break
                    last_err = f"HTTP {code}: {raw[:160]}"
                except Exception as exc:
                    last_err = str(exc)
                time.sleep(2.0)
            else:
                raise TimeoutError(f"Cloudflare Quick Tunnel {tunnel_url} did not serve HTTP 200: {last_err}")

            s_me, me_raw = _http(f"{tunnel_url}/api/v1/auth/me", timeout=15.0)
            me = json.loads(me_raw)
            assert s_me == 200 and me["email"] == "j.planner@demo.local" and me["is_admin"] is False
            s_adm, _ = _http(f"{tunnel_url}/api/v1/admin/activity", timeout=15.0)
            assert s_adm == 403, f"Expected 403 over Cloudflare tunnel on admin endpoint, got {s_adm}"
            print("[ok] Cloudflare Quick Tunnel remote HTTPS verification passed (open guest 200, admin 403).")
        finally:
            if cf_proc.poll() is None:
                cf_proc.terminate()
                try:
                    cf_proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    cf_proc.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description="Cross-platform offline native smoke test for local laptop mode.")
    parser.add_argument(
        "--cloudflared-bin",
        default="",
        help="Optional path to cloudflared binary to verify an ephemeral Cloudflare Quick Tunnel end-to-end.",
    )
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="tar_win_smoke_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        db_path = tmp_dir / "impactweb_smoke.db"
        iw_log = tmp_dir / "impactweb.log"
        tw_log = tmp_dir / "twin.log"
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

        with iw_log.open("wb") as iw_fh, tw_log.open("wb") as tw_fh:
            iw_proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "impactweb.asgi:app", "--host", "127.0.0.1", "--port", "18001"],
                cwd=str(REPO_ROOT),
                env=iw_env,
                stdout=iw_fh,
                stderr=subprocess.STDOUT,
            )
            tw_proc: subprocess.Popen[bytes] | None = None
            try:
                _wait_health("http://127.0.0.1:18001/api/v1/utils/health-check/", iw_proc, iw_log, "impactweb")
                print("[ok] IMPACT Web healthy on 127.0.0.1:18001")

                tw_proc = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "twin.asgi:app", "--host", "127.0.0.1", "--port", "18002"],
                    cwd=str(REPO_ROOT),
                    env=tw_env,
                    stdout=tw_fh,
                    stderr=subprocess.STDOUT,
                )
                _wait_health("http://127.0.0.1:18002/api/v1/utils/health-check/", tw_proc, tw_log, "twin")
                print("[ok] Digital Twin healthy on 127.0.0.1:18002")

                # 1. Built SPA HTML and companion guides served cleanly on both direct origins
                s_iw_html, iw_html = _http("http://127.0.0.1:18001/")
                s_tw_html, tw_html = _http("http://127.0.0.1:18002/")
                assert s_iw_html == 200 and "<html" in iw_html.lower(), f"IMPACT Web SPA check failed: {s_iw_html}"
                assert s_tw_html == 200 and "<html" in tw_html.lower(), f"Twin SPA check failed: {s_tw_html}"
                for port in (18001, 18002):
                    s_wt, wt_html = _http(f"http://127.0.0.1:{port}/walkthrough.html")
                    s_wb, wb_html = _http(f"http://127.0.0.1:{port}/workbook.html")
                    assert s_wt == 200 and "System Walkthrough Guide" in wt_html, f"walkthrough.html failed on :{port}: {s_wt}"
                    assert s_wb == 200 and "Day-in-the-Life Interactive Workbook" in wb_html, f"workbook.html failed on :{port}: {s_wb}"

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

                s_ctx, ctx_raw = _http("http://127.0.0.1:18002/api/v1/plant/equipment/E-5101B/context?exercise_id=EX-DEMO")
                ctx_json = json.loads(ctx_raw)
                assert s_ctx == 200 and ctx_json["p6_schedule_history"]["provenance"] == "SYNTHETIC"
                assert ctx_json["epcc_cost_history"]["provenance"] == "SYNTHETIC"

                # 3b. Verify Supporting Documents, P&ID SVG, and Unit 5A 6-enhancement KPI fields
                s_docs, docs_raw = _http("http://127.0.0.1:18002/api/v1/documents")
                docs_json = json.loads(docs_raw)
                assert s_docs == 200 and len(docs_json) >= 10
                s_svg, svg_raw = _http("http://127.0.0.1:18002/api/v1/plant/sheets/510-PID-002.svg")
                assert s_svg == 200 and 'id="E_5101B"' in svg_raw
                assert kpi_json["scope_growth_benchmark"]["ppc_lp_lpo_usd_per_day"] == 1979059
                assert kpi_json["cold_eyes_checklist"]["total_gates"] == 5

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

                # 5. Optional live Cloudflare Quick Tunnel verification
                if args.cloudflared_bin:
                    _verify_cloudflared_quick_tunnel(args.cloudflared_bin, "http://127.0.0.1:18001", tmp_dir)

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
