"""Small invented operating history. No published world data or credentials."""

from __future__ import annotations

import functools
import hashlib
import http.server
import threading
from contextlib import nullcontext
import json
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from twin import world_bundle_consumer as consumer

LOCK = ROOT / "data/upstream/world-bundle"
EQUIPMENT = "projections/unit5a/equipment_master.json"
OT = "projections/unit5a/ot_operating_windows.json"
ERP = "projections/unit5a/erp.json"
SCHEDULE = "projections/unit5a/schedule.json"
ECONOMICS = "projections/unit5a/outage_economics.json"
WORKFORCE = "projections/workforce_v2/view_unit5a_tar.json"
OTHER = "projections/ice_ot_l0/not_read_here.json"
DATES = [f"2027-{month:02}-01T00:00:00Z" for month in range(4, 13)] + [
    f"2028-{month:02}-01T00:00:00Z" for month in range(1, 5)
]
SITE = dict(unit_id="5A", site_code="SITE-REF-A", provenance="SYNTHETIC", timestamp_basis="logical")
GRANT = dict(allowed_roles=["Planner"], published_at_utc=DATES[0])


TOKEN = "a-made-up-session"


class Server:
    """A small PPC that serves one folder to a caller with the session, and notes what it was asked."""

    def __init__(self, folder: Path, moved: bool = False) -> None:
        asked = self.asked = []
        clients = self.clients = set()
        cookies = self.cookies = []

        class Handler(http.server.SimpleHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def end_headers(self):
                self.send_header("Set-Cookie", "example=unexpected; Path=/")
                super().end_headers()

            def send_head(self):
                clients.add(self.client_address)
                cookies.append(self.headers.get("Cookie"))
                asked.append((self.command, self.path, self.headers.get("Authorization")))
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    self.send_error(401)
                    return None
                if moved and "/elsewhere/" not in self.path:
                    self.send_response(302)
                    self.send_header("Location", "/elsewhere" + self.path)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                return super().send_head()

            def log_message(self, *_: Any) -> None:
                return

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(folder)))
        self.address = f"http://127.0.0.1:{self.http.server_port}"

    def __enter__(self) -> Server:
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.http.shutdown()
        self.http.server_close()


def points():
    return [dict(month_label=f"T-{12-i}", timestamp_utc=date, published_at_utc=date)
            for i, date in enumerate(DATES)]


def unit5a() -> dict[str, Any]:
    """Three distinct instruments. Only the main reactor drives the life estimate."""
    streams, equipment, instruments = [], [], []
    for tag, instrument, metric, unit, start, limit, basis in (
        ("R-5102", "TT-5202", "Main Reactor WABT", "degC", 301.25, 450, "WORLD_MODEL"),
        ("R-5101", "TT-5221", "Guard Reactor WABT", "degC", 294.25, 450, "DERIVED_FROM_WORLD_MODEL"),
        ("E-5104", "AI-5102", "ULSD Product Sulfur Slip", "ppmw", 1.25, 30, "WORLD_MODEL"),
    ):
        opc = f"REFA.DHT.{instrument.replace('-', '_')}.PV"
        equipment.append(dict(tag=tag, functional_location=f"EXAMPLE-{tag}", design_temp_c=455))
        instruments.append(dict(tag=instrument, parent_tag=tag, unit=unit, range=[0, limit],
                                functional_location=f"EXAMPLE-{instrument}", ot_tags=[opc]))
        name = "SULFUR" if unit == "ppmw" else "WABT"
        streams.append(dict(
            **GRANT, equipment_tag=tag, instrument_tag=instrument, metric_name=metric, unit=unit,
            opc_ua_tag=opc, instrument_range=[0, limit], value_basis=basis,
            stream_id=f"IOW-5A-{tag.replace('-', '')}-{name}", iow_tier="standard",
            limits=dict(informational=limit-10, standard=limit-5, critical=limit-1),
            damage_mechanism="Example mechanism", physics_source="Example history",
            intrusive_required_regardless_of_iow=True,
            points=[dict(p, value=start+i, monthly_excursion_hours=0, cumulative_excursion_hours=0,
                         iow_status="normal") for i, p in enumerate(points())],
        ))
    catalyst = dict(
        **GRANT, unit_id="5A", event_id="TAR-5A-2028", controlling_equipment_tag="R-5102",
        temperature_stream_id="IOW-5A-R5102-WABT", end_of_run_limit_degc=347.5,
        model="Example run", provenance_class="ESTIMATED",
        points=[dict(p, elapsed_run_hours=1000+i*600, aging_rate_degc_per_1000h=1.1,
                     remaining_run_hours=900-i*60) for i, p in enumerate(points())],
    )
    timeline = [dict(index=str(i), label=f"T-{12-i}", timestamp_utc=stamp) for i, stamp in enumerate(DATES)]
    return {
        EQUIPMENT: dict(unit_id="5A", facility_id="SITE-REF-A", provenance="SYNTHETIC",
                        major_equipment=equipment, instruments=instruments),
        OT: dict(**SITE, timeline_months=timeline, asset_streams=streams, catalyst=catalyst,
                 advisory_role="operating_context_only", safety_boundary_note="Example for planning only."),
        SCHEDULE: dict(**SITE, **GRANT, event_id="TAR-5A-2028", activities=[], permits=[],
                       economics=dict(allowed_roles=["Planner"], published_at_utc="2026-06-05T00:00:00Z",
                                      lp_daily_outage_margin_usd=1234.56, planned_duration_days=10,
                                      planned_total_lpo_usd=12345.60)),
        ERP: dict(**SITE, items=[], purchase_orders=[], review_records=[], erp_system="Example"),
        ECONOMICS: dict(unit_id="5A", currency="USD", lost_margin_cents_per_day=123456, planned_duration_days=10,
                        planned_lost_margin_cents=1234560, provenance_class="DERIVED", source="Example LP"),
        WORKFORCE: dict(view="unit5a_tar", read_only=True, craft_daily_caps={"welder": 4},
                        allowed_roles=[dict(role="Planner", canonical_roles=["Test engineer"], person_ids=[])]),
        OTHER: [],
        consumer.VECTORS: json.loads((LOCK / "parity_vectors.json").read_bytes()),
    }


def write_bundle(folder: Path, files: dict[str, Any], **header: Any) -> str:
    """Write a fresh example in a test directory and return the manifest digest."""
    if folder.exists():
        shutil.rmtree(folder)
    entries = []
    for path, value in files.items():
        data = json.dumps(value).encode()
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_bytes(data)
        entries.append({"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})

    def part(name: str) -> dict[str, Any]:
        held = [path for path in files if name in path.split("/")]
        return {"state": "INCLUDED", "files": held} if held else {"state": "NOT_ESTABLISHED", "reason": "Example."}

    manifest = {
        **dict.fromkeys(consumer.HEADER, "example"), "schema_version": consumer.MANIFEST_VERSION,
        "observable_cutoff": "2028-04-02T00:00:00.000000Z", "splits": ["development"],
        "principal_scope": {"tar_p6": ["Test engineer"]},
        "slices": {name: part(name) for name in consumer.SLICES}, "files": entries, **header,
    }
    data = json.dumps(manifest).encode()
    (folder / consumer.MANIFEST).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def example_world(files=None, **header):
    """Check actual manifest and file bytes, then discard the directory."""
    import tempfile
    from twin.world_bundle import open_unit5a
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "example"
        digest = write_bundle(folder, unit5a() if files is None else files, **header)
        return open_unit5a(folder, digest)


def example_app(*, files=None, header=None, role="Planner", live=False, **kwargs):
    """Exercise normal startup with a temporary lock that binds only this test."""
    import os
    import tempfile
    from unittest.mock import patch
    from twin import app, world_bundle

    with tempfile.TemporaryDirectory() as tmp:
        upstream = Path(tmp)
        folder = upstream / "example"
        digest = write_bundle(folder, unit5a() if files is None else files, **(header or {}))
        lock = json.loads((LOCK / "lock.json").read_bytes())
        lock.update(expected_manifest_sha256=digest, bundle_version="example")
        (upstream / "world-bundle").mkdir()
        (upstream / "world-bundle/lock.json").write_text(json.dumps(lock))
        reader = functools.partial(world_bundle.from_environment, upstream=upstream)
        with Server(folder) if live else nullcontext() as server:
            settings = dict(WORLD_BUNDLE_DIR="" if live else str(folder),
                            WORLD_BUNDLE_URL=server.address if live else "",
                            PPC_SESSION_TOKEN=TOKEN if live else "", PPC_OBSERVABLE_API_URL="", PPC_ROLE=role)
            with patch.object(app, "from_environment", reader), patch.dict(os.environ, settings):
                return app.create_app(**kwargs)


def planning_files():
    """Bind invented signals to the public D23 planning register and instrument catalogue.

    The larger question and lifecycle fixtures need the issued purchase orders, schedule,
    craft limits and tag identities. No point, assessment or limit comes from the archives.
    """
    files = unit5a()
    upstream = ROOT / "data/upstream"
    files[EQUIPMENT] = json.loads((upstream / "unit5a-v1/plant/equipment-master.json").read_bytes())
    files[ERP] = json.loads((upstream / "unit5a-v2/erp/unit5a-erpnext-projection.json").read_bytes())
    files[SCHEDULE] = json.loads((upstream / "unit5a-v2/schedule/unit5a-p6-baseline.json").read_bytes())
    people = json.loads((upstream / "unit5a-v2/people/unit5a-epg-roles.json").read_bytes())
    files[WORKFORCE].update(
        craft_daily_caps=people["craft_daily_caps"],
        allowed_roles=[dict(role=role, canonical_roles=["Test engineer"], person_ids=[])
                       for role in people["allowed_roles"]],
    )
    issued = files[SCHEDULE]["economics"]
    daily = round(100 * issued["lp_daily_outage_margin_usd"])
    days = issued["planned_duration_days"]
    files[ECONOMICS].update(lost_margin_cents_per_day=daily, planned_duration_days=days,
                            planned_lost_margin_cents=daily * days)
    instruments = {row["tag"]: row for row in files[EQUIPMENT]["instruments"]}
    streams = []
    for tag, sensor, suffix, metric, tier, bands, last, hours in (
        ("R-5102", "TT-5202", "WABT", "Main reactor WABT", "critical", (305, 310, 320), 313.25, 492),
        ("R-5101", "TT-5221", "WABT", "Guard reactor WABT", "standard", (298, 303, 313), 306.25, 320),
        ("H-5101", "TT-5216", "COT", "Heater outlet", "critical", (314, 320, 325), 328.25, 654),
        ("E-5101B", "PT-5109", "PRESS", "Exchanger shell inlet pressure", "critical", (97, 102, 108), 110.5, 728),
        ("E-5101A", "TT-5215", "OUT", "Exchanger approach", "standard", (232, 238, 251), 242, 306),
        ("C-5101", "AT-5518", "CL", "Stripper chloride", "standard", (15, 19, 23), 24.5, 389),
        ("E-5104", "AI-5102", "SULFUR", "ULSD product sulfur", "informational", (9, 12, 15), 13.25, 212),
        ("K-5101", "TT-5224", "TEMP", "Bearing temperature", "standard", (71, 80, 91), 84, 371),
        ("D-5104", "PT-5111", "CLEAN", "Drum pressure", "informational", (81, 85, 90), 56, 0),
        ("D-5105", "TT-5219", "CLEAN", "Overhead drum temperature", "informational", (62, 74, 84), 38, 0),
        ("D-5106", "TT-5218", "CLEAN", "Makeup drum temperature", "informational", (54, 63, 73), 39, 0),
    ):
        basis = "INHERITED_ASSUMPTION"
        if tag in ("R-5102", "E-5104"):
            basis = "WORLD_MODEL"
        if tag in ("R-5101", "H-5101"):
            basis = "DERIVED_FROM_WORLD_MODEL"
        readings = []
        for i, point in enumerate(points()):
            value = last - 12 + i
            status = ("critical_exceedance" if value > bands[2] else
                      "standard_exceedance" if value > bands[1] else "normal")
            total = hours if i == 12 else hours // 2 if i == 11 else 0
            readings.append(dict(point, value=value, iow_status=status, cumulative_excursion_hours=total,
                                 monthly_excursion_hours=total - (hours // 2 if i == 12 else 0)))
        streams.append(dict(
            **GRANT, equipment_tag=tag, instrument_tag=sensor, metric_name=metric, unit=instruments[sensor]["unit"],
            instrument_range=instruments[sensor]["range"], opc_ua_tag=f"REFA.DHT.{sensor.replace('-', '_')}.PV",
            value_basis=basis, iow_tier=tier, stream_id=f"IOW-5A-{tag.replace('-', '')}-{suffix}",
            limits=dict(zip(("informational", "standard", "critical"), bands, strict=True)),
            damage_mechanism="Example mechanism", physics_source="Illustrative signal",
            intrusive_required_regardless_of_iow=not tag.startswith("D-"),
            assessment_published_at_utc=DATES[-1], nii_rationale="Example assessment",
            recommended_scope_action="Review with inspection", points=readings,
        ))
    files[OT]["asset_streams"] = streams
    return files


def planning_app(**kwargs):
    return example_app(files=planning_files(), **kwargs)
