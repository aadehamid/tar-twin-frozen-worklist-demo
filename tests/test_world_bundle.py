"""Tests for the Unit 5A slice of a pinned PPC world bundle (property WM2-PROJ-03).

Tests construct a small example independent of the archives. Shared cases come from PPC.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
for place in (REPO_ROOT / "apps" / "twin" / "backend", REPO_ROOT / "apps" / "impactweb" / "backend",
              REPO_ROOT / "scripts", REPO_ROOT / "jobs"):
    if str(place) not in sys.path:
        sys.path.insert(0, str(place))

import generate_scenario  # noqa: E402
import open_world_bundle  # noqa: E402
from twin import world_bundle, world_bundle_consumer as consumer  # noqa: E402
from twin.world_bundle import UPSTREAM, open_live_unit5a, open_unit5a, workshop_value  # noqa: E402
from world_bundle_example import (  # noqa: E402
    ECONOMICS, EQUIPMENT, ERP, LOCK, OT, OTHER, SCHEDULE, WORKFORCE, TOKEN, Server, unit5a, write_bundle,
)

Refused = consumer.BundleRefused
SCENARIO = REPO_ROOT / "data" / "scenario"
FROZEN_DIGESTS = {
    "unit5a-network.json": "aa78c2508db1545fe00763a0f69abe2e3cfee2bcbf0ae0126e993930b11fbd0f",
    "unit5a-v1/bundle_manifest.json": "8a96fb3283365074705a5535b4f174f650c73998105243cc4847eed5e64bb5fe",
    "unit5a-v2/bundle_manifest.json": "d70af85c778bf8abba2f51b7c24142bec1425535a77472338b44dcda52d8ae51",
}


class BundleCase(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.folder = Path(holder.name) / "bundle"
        self.files = unit5a()

    def publish(self, **header: Any) -> str:
        return write_bundle(self.folder, self.files, **header)

    def both_ways(self, digest: str) -> list[Any]:
        """Open the bundle from its folder and from a live address. Return what each way gives, or why it refuses."""
        def outcome(way) -> Any:
            try:
                return way()
            except Refused as error:
                return str(error)

        with Server(self.folder) as server:
            return [outcome(lambda: open_unit5a(self.folder, digest)), outcome(lambda: open_live_unit5a(server.address, TOKEN, digest))]

    def refuse_both(self, digest: str, words: str) -> None:
        for way, found in zip(("folder", "live"), self.both_ways(digest)):
            with self.subTest(way):
                self.assertTrue(isinstance(found, str), "the bundle was opened")
                self.assertRegex(found, words, f"Expected refusal for {words}")


class BothWaysTest(BundleCase):
    def test_text_does_not_grant_a_role(self) -> None:
        self.refuse_both(self.publish(principal_scope={"tar_p6": "Test engineer"}), "Invalid Unit 5A tar_p6 scope")
        self.files[WORKFORCE]["allowed_roles"][0]["canonical_roles"] = "Test engineer"
        self.refuse_both(self.publish(), "Invalid Unit 5A workforce role")
        self.files = unit5a()
        self.files[OT]["catalyst"]["allowed_roles"] = "Planner"
        self.refuse_both(self.publish(), "Invalid Unit 5A catalyst roles")

    def test_the_earlier_clock_limits_planning_staffing_and_operating_records(self) -> None:
        from twin.telemetry_iow import OtHistorianClient
        from world_bundle_example import planning_files

        self.files = planning_files()
        # Publish economics with the schedule so a late issue is distinguishable from the static LP document.
        plan = self.files[SCHEDULE]
        plan["economics"]["published_at_utc"] = plan["published_at_utc"]
        for world in self.both_ways(self.publish(observable_cutoff="2028-03-14T23:59:59.999999Z")):
            client = OtHistorianClient(data_dir=REPO_ROOT / "data", world=world)
            self.assertFalse(client.rows("schedule", "T-0"))
            self.assertIsNone(client.economics()["ppc_lp_lpo_cents_per_day"])
            self.assertTrue(client.people("T-0"))
            self.assertFalse(client.people("T-3"))
            age = client.process_basis("T-0")["catalyst_aging"]
            self.assertIsNone(age["current_wabt_c"])
            self.assertIsNone(age["remaining_run_hours"])
            self.assertIsNotNone(client.process_basis("T-1")["catalyst_aging"]["remaining_run_hours"])
        # A receipt at the exact cutoff counts. An earlier request still excludes it.
        world = open_unit5a(self.folder, self.publish(observable_cutoff="2028-03-15T00:00:00.000000Z"))
        client = OtHistorianClient(data_dir=REPO_ROOT / "data", world=world)
        self.assertTrue(client.sections("schedule", "T-0")["activities"])
        self.assertEqual(client.economics("T-0")["planned_duration_days"], 28)
        self.assertIsNone(client.economics("T-1")["planned_duration_days"])

    def test_the_cutoff_applies_to_the_order_and_each_event(self) -> None:
        from twin.job_packs_erp import ErpClient
        from world_bundle_example import planning_files

        self.files = planning_files()
        late, early = self.files[ERP]["purchase_orders"][:2]
        # A receipt for an earlier event cannot publish its parent order.
        late["published_at_utc"] = "2028-03-28T00:00:00Z"
        ceiling = "2028-01-31T23:59:59.999999Z"
        for world in self.both_ways(self.publish(observable_cutoff=ceiling)):
            erp = ErpClient(data_dir=REPO_ROOT / "data", world=world)
            orders = {p["po_number"]: p for p in erp.get_materials_readiness()["purchase_orders"]}
            self.assertNotIn(late["po_number"], orders, "order published after the export cutoff")
            self.assertEqual(orders[early["po_number"]]["status_as_of_utc"],
                             early["lifecycle_events"][0]["published_at_utc"])
            row = next(p for p in erp.sections("erp", "T-0")["purchase_orders"]
                       if p["po_number"] == early["po_number"])
            self.assertEqual(row["lifecycle_events"], early["lifecycle_events"][:1])
            for field in ("status", "kitting_status", "status_published_at_utc"):
                self.assertNotIn(field, row, "snapshot exposed an unavailable order status")

    def test_late_order_or_unreceipted_header_is_unavailable(self) -> None:
        from twin.job_packs_erp import ErpClient
        from world_bundle_example import planning_files

        self.files = planning_files()
        late, missing, early = self.files[ERP]["purchase_orders"][:3]
        late["ordered_at_utc"] = "2028-04-01T00:00:00Z"
        missing["published_at_utc"] = "2027-04-01T00:00:01Z"
        for world in self.both_ways(self.publish(observable_cutoff="2028-03-31T23:59:59.999999Z")):
            erp = ErpClient(data_dir=REPO_ROOT / "data", world=world)
            orders = {p["po_number"] for p in erp.get_materials_readiness()["purchase_orders"]}
            self.assertIn(early["po_number"], orders)
            self.assertNotIn(late["po_number"], orders, "order placed after the export cutoff")
            self.assertNotIn(missing["po_number"], orders, "order header has no receipt")

    def test_receipt_cannot_advance_the_observation_date(self) -> None:
        from twin.telemetry_iow import OtHistorianClient

        stream = self.files[OT]["asset_streams"][0]
        stream["points"][-1]["published_at_utc"] = stream["published_at_utc"]
        for world in self.both_ways(self.publish(observable_cutoff="2028-03-31T23:59:59.999999Z")):
            client = OtHistorianClient(data_dir=REPO_ROOT / "data", world=world)
            for month, last in (("T-0", "T-1"), ("T-3", "T-3")):
                with self.subTest(month=month):
                    rows = client.rows("ot", month)
                    self.assertEqual(rows[0]["points"][-1]["month_label"], last, "future observation returned")

    def test_a_sound_bundle_is_the_same_both_ways(self) -> None:
        folder, live = self.both_ways(self.publish())
        self.assertEqual(folder, live)
        self.assertEqual(folder.outage, (123_456, "DERIVED"))
        self.assertEqual(set(folder.slices), {EQUIPMENT, OT, ERP, SCHEDULE, ECONOMICS, WORKFORCE})

    def test_receipt_keys_are_exact_in_both_modes(self) -> None:
        self.files[OT]["asset_streams"][0]["points"][-1]["published_at_utc"] = "2028-04-01T00:00:00.000000Z"
        self.refuse_both(self.publish(), "stream publication key")

    def test_order_status_publication_key_is_exact_in_both_modes(self) -> None:
        from world_bundle_example import planning_files

        self.files = planning_files()
        order = self.files[ERP]["purchase_orders"][0]
        issued = order["status_published_at_utc"]
        self.assertTrue(issued.endswith("Z"))
        order["status_published_at_utc"] = issued[:-1] + ".000000Z"
        self.refuse_both(self.publish(), "erp.json.*publication key")

    def test_one_changed_byte_is_refused(self) -> None:
        self.files[OTHER] = ["one", "two"]
        for name in (ECONOMICS, OTHER, consumer.VECTORS):
            digest = self.publish()
            data = (self.folder / name).read_bytes()
            # Keep the JSON meaning, byte count and every other check intact.
            changed = data.replace(b" ", b"\t", 1)
            self.assertNotEqual(changed, data)
            self.assertEqual(json.loads(changed), json.loads(data))
            (self.folder / name).write_bytes(changed)
            with self.subTest(name):
                self.refuse_both(digest, f"{name} has changed")

    def test_a_manifest_that_is_not_the_pinned_one_is_refused(self) -> None:
        digest = self.publish()
        self.publish(world_version="another")
        self.refuse_both(digest, "has the SHA-256|another bundle than the pinned one")

    def test_restricted_file_is_refused_before_any_payload_read(self) -> None:
        name = OTHER.replace("not_read_here", consumer.HOLDOUT.upper())
        self.files[name] = self.files.pop(OTHER)
        digest = self.publish()
        with self.assertRaisesRegex(Refused, "A restricted file is outside the observable bundle"):
            open_unit5a(self.folder, digest)
        with Server(self.folder) as server:
            with self.assertRaisesRegex(Refused, "A restricted file is outside the observable bundle"):
                open_live_unit5a(server.address, TOKEN, digest)
        self.assertEqual([path for _, path, _ in server.asked], ["/" + consumer.MANIFEST])

    def test_a_missing_file_is_refused(self) -> None:
        digest = self.publish()
        (self.folder / OTHER).unlink()
        self.refuse_both(digest, r"(missing files: .*|PPC answers 404 for )projections/ice_ot_l0/not_read_here\.json")

    def test_a_forbidden_word_is_refused(self) -> None:
        for word in consumer.OBSERVABLE_ONLY_FORBIDDEN_TOKENS:
            self.files[OTHER] = [f"see {word} here"]
            with self.subTest(word):
                self.refuse_both(self.publish(), "not_read_here.json holds")

    def test_the_months_that_are_kept_back_are_refused(self) -> None:
        self.refuse_both(self.publish(splits=["development", consumer.HOLDOUT]), "evaluation flag")

    def test_invalid_split_and_case_keys_are_refused_by_the_named_guard(self) -> None:
        self.refuse_both(self.publish(splits=[{}]), "Each split must be a name")
        for field in ("id", "kind"):
            self.files = unit5a()
            self.files[consumer.VECTORS]["cases"][0][field] = []
            with self.subTest(field=field):
                self.refuse_both(self.publish(), "Each shared case needs a text ID and kind")

    def test_a_bundle_without_a_slice_is_refused(self) -> None:
        del self.files[ECONOMICS]
        self.refuse_both(self.publish(), r"the bundle has no .*outage_economics\.json")

    def test_a_bundle_with_a_case_that_this_reader_fails_is_refused(self) -> None:
        self.files[consumer.VECTORS]["cases"][0]["expected"] = "ANOTHER"
        self.refuse_both(self.publish(), "answers a shared case wrongly.*VIS-01")


class LiveTest(BundleCase):
    def test_the_live_way_only_reads_and_always_shows_its_session(self) -> None:
        digest = self.publish()
        with Server(self.folder) as server:
            open_live_unit5a(server.address, TOKEN, digest)
        self.assertEqual({(verb, sign) for verb, _path, sign in server.asked}, {("GET", f"Bearer {TOKEN}")})
        self.assertEqual(len(server.asked), len(self.files) + 1)
        self.assertEqual(len(server.clients), 1, "each GET opened another connection")
        self.assertEqual(set(server.cookies), {None}, "the reader retained a cookie across files")

    def test_a_refused_session_is_not_a_bundle(self) -> None:
        digest = self.publish()
        with Server(self.folder) as server, self.assertRaisesRegex(Refused, "PPC answers 401"):
            open_live_unit5a(server.address, "another-session", digest)

    def test_a_redirect_is_refused_and_the_session_goes_nowhere_else(self) -> None:
        digest = self.publish()
        with Server(self.folder, moved=True) as server, self.assertRaises(Refused) as refusal:
            open_live_unit5a(server.address, TOKEN, digest)
        self.assertEqual(len(server.asked), 1, "the session was sent to another place")
        self.assertEqual(server.asked[0][1], f"/{consumer.MANIFEST}")
        self.assertIn("PPC answers 302", str(refusal.exception))

    def test_nothing_is_fetched_on_the_word_of_another_manifest(self) -> None:
        self.publish()
        with Server(self.folder) as server, self.assertRaises(Refused) as refusal:
            open_live_unit5a(server.address, TOKEN, "0" * 64)
        self.assertEqual(len(server.asked), 1, "a file was fetched on the word of another manifest")
        self.assertEqual(str(refusal.exception), "PPC serves another bundle than the pinned one")

    def test_a_file_that_does_not_end_is_cut_off(self) -> None:
        digest = self.publish()
        (self.folder / OTHER).write_bytes(b"[" + b" " * 100_000)
        with Server(self.folder) as server, self.assertRaisesRegex(Refused, "longer than its 2 bytes"):
            open_live_unit5a(server.address, TOKEN, digest)

    def test_an_address_that_would_show_the_session_is_refused(self) -> None:
        # Even a deliberately broken reader must not issue a request outside the test.
        with mock.patch("httpx.Client.send", side_effect=AssertionError("HTTP attempted before address validation")):
            for address, words in (
                ("http://ppc.example/v2", "https"),
                ("ftp://127.0.0.1/v2", "https"),
                ("https://me:word@ppc.example/v2", "more than a place"),
                ("https://ppc.example/v2?a=1", "more than a place"),
            ):
                with self.subTest(address), self.assertRaisesRegex(Refused, words):
                    open_live_unit5a(address, TOKEN, "0" * 64)
            with self.assertRaisesRegex(Refused, "needs a PPC session"):
                open_live_unit5a("https://ppc.example/v2", " ", "0" * 64)

    def test_an_address_where_nobody_answers_is_refused(self) -> None:
        with Server(self.folder.parent) as server:
            address = server.address
        with self.assertRaisesRegex(Refused, "does not answer"):
            open_live_unit5a(address, TOKEN, "0" * 64)

    def test_environment_proxies_do_not_receive_the_session_token(self) -> None:
        import http.server
        import threading

        seen_by_proxy: list[tuple[str, str, str | None]] = []

        class SpyProxy(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                seen_by_proxy.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(403)
                self.end_headers()

            def do_CONNECT(self) -> None:
                seen_by_proxy.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(403)
                self.end_headers()

            def log_message(self, *_: Any) -> None:
                return

        digest = self.publish()
        proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SpyProxy)
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        proxy_url = f"http://127.0.0.1:{proxy.server_port}"
        proxy_env = {
            "HTTP_PROXY": proxy_url,
            "HTTPS_PROXY": proxy_url,
            "ALL_PROXY": proxy_url,
            "http_proxy": proxy_url,
            "https_proxy": proxy_url,
            "all_proxy": proxy_url,
            "NO_PROXY": "",
            "no_proxy": "",
        }
        try:
            with Server(self.folder) as server, mock.patch.dict("os.environ", proxy_env, clear=False):
                world = open_live_unit5a(server.address, TOKEN, digest)
            self.assertEqual(world.outage, (123_456, "DERIVED"))
            self.assertEqual(seen_by_proxy, [], "environment proxy intercepted the PPC session token")
        finally:
            proxy.shutdown()
            proxy.server_close()
            thread.join(timeout=5)

    def test_https_honors_ssl_cert_file_and_refuses_untrusted_certificates(self) -> None:
        import os
        import ssl
        import subprocess

        digest = self.publish()
        cert_dir = self.folder.parent / "tls"
        cert_dir.mkdir()
        cert_path = cert_dir / "loopback.crt"
        key_path = cert_dir / "loopback.key"
        cfg_path = cert_dir / "openssl.cnf"
        cfg_path.write_text(
            "[req]\ndistinguished_name = dn\nx509_extensions = v3_ext\nprompt = no\n"
            "[dn]\nCN = 127.0.0.1\n"
            "[v3_ext]\nbasicConstraints = critical, CA:TRUE, pathlen:0\n"
            "keyUsage = critical, digitalSignature, keyEncipherment, keyCertSign\n"
            "extendedKeyUsage = serverAuth\nsubjectAltName = IP:127.0.0.1\n",
            encoding="utf-8",
        )
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", str(key_path), "-out", str(cert_path), "-days", "1", "-config", str(cfg_path)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        with Server(self.folder) as server:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
            server.http.socket = ctx.wrap_socket(server.http.socket, server_side=True)
            https_address = server.address.replace("http://", "https://", 1)

            without_cert = {k: v for k, v in os.environ.items() if k not in ("SSL_CERT_FILE", "SSL_CERT_DIR")}
            with mock.patch.dict("os.environ", without_cert, clear=True):
                with self.assertRaisesRegex(Refused, "does not answer"):
                    open_live_unit5a(https_address, TOKEN, digest)

            with mock.patch.dict("os.environ", {**without_cert, "SSL_CERT_FILE": str(cert_path)}, clear=True):
                world = open_live_unit5a(https_address, TOKEN, digest)
            self.assertEqual(world.outage, (123_456, "DERIVED"))


class OneUnit5ATest(BundleCase):
    def refuse(self, words: str) -> None:
        with self.assertRaisesRegex(Refused, words):
            open_unit5a(self.folder, self.publish())

    def test_publisher_scope_can_remove_access(self) -> None:
        digest = self.publish(principal_scope={"ot_history": ["Test engineer"]})
        world = open_unit5a(self.folder, digest)
        self.assertFalse(world.roles, "another resource granted a TAR role")

    def test_earlier_bundle_cutoff_wins(self) -> None:
        from twin.telemetry_iow import OtHistorianClient

        digest = self.publish(observable_cutoff="2028-03-31T23:59:59.999999Z")
        world = open_unit5a(self.folder, digest)
        ot = OtHistorianClient(data_dir=REPO_ROOT / "data", world=world, world_mode="pinned")
        self.assertIsNotNone(ot.process_basis("T-1")["catalyst_aging"]["remaining_run_hours"])
        age = ot.process_basis("T-0")["catalyst_aging"]
        self.assertIsNone(age["current_wabt_c"], "reading after the export cutoff")
        self.assertIsNone(age["remaining_run_hours"])

    def test_the_reader_needs_no_frozen_copy(self) -> None:
        empty = self.folder.parent / "no-archives"
        shutil.copytree(LOCK, empty / "world-bundle")
        world = open_unit5a(self.folder, self.publish(), upstream=empty)
        self.assertEqual(world.slices[OT]["asset_streams"][0]["points"][0]["value"], 301.25)
        self.assertEqual(world.slices[WORKFORCE]["craft_daily_caps"], {"welder": 4})

    def test_a_publication_key_must_be_whole_seconds_with_z(self) -> None:
        for stamp in ("2028-04-01T00:00:00+00:00", "2028-04-01T00:00:00.0Z",
                      "2028-04-01T00:00Z", "2028-04-01T00:00:00Z ", "2028-02-31T00:00:00Z"):
            with self.subTest(stamp):
                self.files[OT]["catalyst"]["published_at_utc"] = stamp
                self.refuse("catalyst publication key")

        invalid = "2027-04-01T00:00:00.000000Z"
        for kind, field in (("stream", "stream"), ("assessment", "stream assessment"), ("estimate", "catalyst"),
                            ("schedule", SCHEDULE), ("economics", SCHEDULE), ("erp", ERP),
                            ("history", OT), ("nested", OT)):
            self.files = unit5a()
            stream = self.files[OT]["asset_streams"][0]
            if kind == "stream":
                stream["published_at_utc"] = invalid
            elif kind == "assessment":
                stream["assessment_published_at_utc"] = invalid
            elif kind == "estimate":
                self.files[OT]["catalyst"]["points"][0]["published_at_utc"] = invalid
            elif kind == "schedule":
                self.files[SCHEDULE]["published_at_utc"] = invalid
            elif kind == "economics":
                self.files[SCHEDULE]["economics"]["published_at_utc"] = invalid
            elif kind == "history":
                self.files[OT]["published_at_utc"] = invalid
            elif kind == "nested":
                self.files[OT]["annotations"] = [{"published_at_utc": invalid}]
            else:
                self.files[ERP]["purchase_orders"] = [{"lifecycle_events": [{"published_at_utc": invalid}]}]
            with self.subTest(kind):
                self.refuse(f"{field} publication key")

    def test_observations_and_the_bundle_cutoff_are_instants(self) -> None:
        self.files[OT]["catalyst"]["points"][0]["timestamp_utc"] = "2027-04-01T00:00:00.000000Z"
        digest = self.publish(observable_cutoff="2028-04-02T00:00:00.123456Z")
        self.assertEqual(open_unit5a(self.folder, digest).observable_cutoff, "2028-04-02T00:00:00.123456Z")

    def test_another_unit_is_refused(self) -> None:
        for name in (OT, ERP, SCHEDULE, EQUIPMENT, ECONOMICS):
            self.files = unit5a()
            self.files[name]["unit_id"] = "5B"
            with self.subTest(name):
                self.refuse(f"Expected Unit 5A in {name}")

    def test_workforce_requires_a_read_only_unambiguous_mapping(self) -> None:
        for key, value, guard in (
            ("craft_daily_caps", {"welder": True}, "workforce limits"),
            ("allowed_roles", [{"role": "Planner"}], "workforce role"),
            ("allowed_roles", self.files[WORKFORCE]["allowed_roles"] * 2, "workforce role"),
            ("read_only", False, "workforce view"),
        ):
            self.files = unit5a()
            self.files[WORKFORCE][key] = value
            with self.subTest(key):
                self.refuse(guard)

    def test_invalid_catalyst_link_is_refused(self) -> None:
        for key, value in (("temperature_stream_id", "missing"), ("temperature_stream_id", "IOW-5A-R5101-WABT"),
                           ("unit_id", "4A"), ("event_id", "TAR-5A-2025"), ("controlling_equipment_tag", "R-5101"),
                           ("provenance_class", "DERIVED"), ("published_at_utc", "invalid")):
            self.files = unit5a()
            self.files[OT]["catalyst"][key] = value
            with self.subTest(key, value=value):
                self.refuse("catalyst publication key" if key == "published_at_utc" else "catalyst identity")

    def test_invalid_estimate_is_refused(self) -> None:
        for key, value, guard in (
            ("remaining_run_hours", -1, "remaining_run_hours"), ("remaining_run_hours", True, "remaining_run_hours"),
            ("elapsed_run_hours", -5, "elapsed_run_hours"), ("month_label", "T-13", "month"),
            ("timestamp_utc", "2028-04-02T00:00:00Z", "observation"),
            ("published_at_utc", "2028-04-01T00:00:00", "publication key"),
        ):
            self.files = unit5a()
            self.files[OT]["catalyst"]["points"][-1][key] = value
            with self.subTest(key):
                self.refuse(f"catalyst {guard}")
        self.files = unit5a()
        # Duplicate only the month, keeping its timestamp valid so the observation guard cannot mask it.
        points = self.files[OT]["catalyst"]["points"]
        points.append(points[-1].copy())
        self.refuse("catalyst month")

    def test_ambiguous_or_inconsistent_readings_are_refused(self) -> None:
        for key, value, guard in (
            ("equipment_tag", "R-5101", "identity"), ("instrument_tag", "TT-5221", "identity"),
            ("unit", "ppmw", "identity"), ("opc_ua_tag", "REFA.DHT.TT_5221.PV", "tag"),
            ("stream_id", "IOW-5A-R5101-WABT", "identity"), ("value_basis", "OBSERVED", "basis"),
            ("allowed_roles", "Planner", "roles"),
        ):
            self.files = unit5a()
            self.files[OT]["asset_streams"][0][key] = value
            with self.subTest(key):
                self.refuse(f"stream {guard}")
        self.files = unit5a()
        self.files[OT]["asset_streams"] *= 2
        self.refuse("stream identifier")

    def test_stream_evidence_has_the_right_basis_status_and_reason(self) -> None:
        for index, basis in ((0, "DERIVED_FROM_WORLD_MODEL"), (1, "WORLD_MODEL"), (2, "DERIVED_FROM_WORLD_MODEL")):
            self.files = unit5a()
            self.files[OT]["asset_streams"][index]["value_basis"] = basis
            with self.subTest(index=index):
                self.refuse("stream basis")
        for key, value, guard in (
            ("value", True, "reading"), ("value", 9999, "reading"), ("published_at_utc", "bad", "publication key"),
            ("month_label", "T-13", "month"), ("monthly_excursion_hours", -1, "hours"),
            ("iow_status", "unknown", "status"), ("iow_status", True, "status"),
            ("not_established_reason", [1], "reason"), ("monthly_excursion_hours", 10**500, "hours"),
        ):
            self.files = unit5a()
            self.files[OT]["asset_streams"][0]["points"][-1][key] = value
            with self.subTest(key=key):
                self.refuse(f"stream {guard}")

    def test_wrong_event_or_inconsistent_planned_window_is_refused(self) -> None:
        self.files[ECONOMICS]["event_id"] = "TAR-5A-2025"
        self.refuse("Expected the Unit 5A site and turnaround")
        self.files = unit5a()
        self.files[SCHEDULE].update(total_shifts=5, shift_hours=12)
        self.refuse("scheduled shifts disagree with the planned outage duration")
        self.files = unit5a()
        self.files[WORKFORCE]["view"] = "other-plant"
        self.refuse("workforce view")

    def test_no_estimate_is_a_valid_gap(self) -> None:
        del self.files[OT]["catalyst"]
        self.assertNotIn("catalyst", open_unit5a(self.folder, self.publish()).slices[OT])

    def test_an_economics_file_that_disagrees_is_refused(self) -> None:
        rounded = {"lost_margin_cents_per_day": 200_000_000, "planned_lost_margin_cents": 10 * 200_000_000}
        changes = (
            (rounded, "disagree about the lost margin"), ({"provenance_class": "SCENARIO_ASSUMPTION"}, "is a DERIVED figure"), ({"currency": "EUR"}, "in USD"),
            ({"planned_lost_margin_cents": 1}, "times the planned days"), ({"lost_margin_cents_per_day": 1234.56}, "no whole cents"),
        )
        for change, words in changes:
            self.files = unit5a()
            self.files[ECONOMICS].update(change)
            with self.subTest(words):
                self.refuse(words)

    def test_the_frozen_copies_have_not_changed(self) -> None:
        found = {name: hashlib.sha256((UPSTREAM / name).read_bytes()).hexdigest() for name in FROZEN_DIGESTS}
        self.assertEqual(found, FROZEN_DIGESTS)


class LabelTest(unittest.TestCase):
    def scenario(self) -> dict[str, Any]:
        return json.loads((SCENARIO / "scenario-config.json").read_bytes())

    def test_the_rounded_value_has_its_label(self) -> None:
        self.assertEqual(workshop_value(self.scenario()), (200_000_000, "SCENARIO_ASSUMPTION"))

    def test_a_value_without_its_label_is_not_shown(self) -> None:
        for change in ({"workshop_default_lpo_provenance": None}, {"workshop_default_lpo_provenance": "DERIVED"}):
            with self.subTest(change), self.assertRaisesRegex(ValueError, "needs the label SCENARIO_ASSUMPTION"):
                workshop_value({**self.scenario(), **change})
        for change in ({}, {"workshop_default_lpo_usd_per_day": 2e6}, {"workshop_default_lpo_usd_per_day": 0}):
            with self.subTest(change), self.assertRaisesRegex(ValueError, "no whole number"):
                workshop_value(change)

    def test_the_generator_packages_the_workshop_and_authors_no_ppc_data(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            manifest = json.loads(generate_scenario.generate(20280510, Path(folder)).read_bytes())
        names = {"scenario-config", "plot-plan", "isolation-envelopes", "work-requests", "answer-key", "clusters-and-duplicates", "late-scope",
                 "fixtures/seeded", "fixtures/partial", "fixtures/blank"}
        self.assertEqual(set(manifest["files"]), {f"{name}.json" for name in names})
        self.assertNotIn("ppc_lp_lpo_usd_per_day", self.scenario())
        code = "".join(path.read_text(encoding="utf-8") for path in (REPO_ROOT / "jobs" / "scenario").glob("*.py"))
        for figure in ("1979059", "1_979_059", "2_386_300"):
            self.assertNotIn(figure, code)


class LockTest(BundleCase):
    def lock(self, **change: Any) -> Path:
        folder = self.folder.parent / "lock"
        folder.mkdir(exist_ok=True)
        lock = {**json.loads((LOCK / "lock.json").read_bytes()), **change}
        (folder / "lock.json").write_text(json.dumps({key: value for key, value in lock.items() if value != "drop"}))
        return folder

    def test_nothing_opens_while_no_bundle_is_pinned(self) -> None:
        with self.assertRaisesRegex(Refused, "no bundle is pinned"):
            world_bundle.pinned_digest(self.lock(expected_manifest_sha256=None))

    def test_the_pinned_digest_counts(self) -> None:
        self.assertEqual(world_bundle.pinned_digest(self.lock(expected_manifest_sha256="a" * 64, bundle_version="example")), "a" * 64)

    def test_a_copy_of_the_reader_that_was_edited_is_refused(self) -> None:
        with self.assertRaisesRegex(Refused, "not the copy"):
            world_bundle.pinned_digest(self.lock(consumer_sha256="0" * 64))
        with self.assertRaisesRegex(Refused, "lockfile is no"):
            world_bundle.pinned_digest(self.lock(note="drop"))

    def test_a_trial_digest_cannot_replace_the_consumer_check(self) -> None:
        digest = self.publish()
        root = self.folder.parent
        self.lock(consumer_sha256="0" * 64).rename(root / "world-bundle")
        with self.assertRaisesRegex(Refused, "not the copy"):
            open_unit5a(self.folder, digest, upstream=root)
        with mock.patch("httpx.Client.send", side_effect=AssertionError("unexpected request")):
            with self.assertRaisesRegex(Refused, "not the copy"):
                open_live_unit5a("https://ppc.example", TOKEN, digest, upstream=root)

    def test_reader_and_cases_match_ppc_merge_3cb74276(self) -> None:
        # Bind the publisher's files independently of the mutable application lock and each other.
        cases = (LOCK / "parity_vectors.json").read_bytes()
        self.assertEqual(hashlib.sha256(cases).hexdigest(),
                         "811a825e54186529f67d073eed6aa3a5e82998e3410890f6843e7e91995cd003")
        self.assertEqual(hashlib.sha256(Path(consumer.__file__).read_bytes()).hexdigest(),
                         "88990244a5b2c39d52fbd6496fc64c213fbe23bd48b837074893d0be13c2b26b")
        self.assertEqual(len(json.loads(cases)["cases"]), 95)

    def test_ill_typed_inputs_keep_the_publisher_answers(self) -> None:
        cases = {c["id"]: c for c in self.files[consumer.VECTORS]["cases"]}
        for name, key, value, expected in (
            ("ACC-01", "roles", cases["ACC-01"]["given"]["roles"][0], "DENY"),
            ("ACC-01", "person", 3, "DENY"),
            ("ACC-01", "grants", [False], "DENY"),
            ("TAG-01", "assertions", [False], "UNRESOLVED"),
            ("VIS-01", "ingested_at_utc", True, "REFUSED"),
            ("CTS-01", "millibbl", False, "REFUSED"),
            ("CHI-01", "utc", [], "REFUSED"),
            ("SPL-01", "evaluation", "true", "REFUSED"),
        ):
            case = cases[name]
            given = {**case["given"], key: value}
            if name == "SPL-01":
                given["splits"] = ["r25_holdout"]
            with self.subTest(name=name, key=key):
                self.assertEqual(consumer.answer({**case, "given": given}), expected)

    def test_the_repository_holds_a_sound_lock_and_no_bundle(self) -> None:
        lock = json.loads((LOCK / "lock.json").read_bytes())
        self.assertEqual(lock["bundle_version"], "2.0.0")
        self.assertEqual(
            lock["expected_manifest_sha256"],
            "9b1ea83ca636430a08fa2451ecdf0db64dc6ca98ac67d9f3001a51b2e7039a9a",
        )
        self.assertEqual(hashlib.sha256(Path(consumer.__file__).read_bytes()).hexdigest(), lock["consumer_sha256"])
        self.assertEqual(consumer.vector_problems(json.loads((LOCK / "parity_vectors.json").read_bytes())), [])
        self.assertEqual({path.name for path in LOCK.iterdir()}, {"README.md", "lock.json", "parity_vectors.json"})


class StartTest(BundleCase):
    """The settings of the service choose the way. A bundle that is refused stops the start."""

    def settings(self, digest: str, **settings: str) -> tuple[str, Any]:
        upstream = self.folder.parent / "upstream"
        if not upstream.exists():
            shutil.copytree(UPSTREAM, upstream)
        lock = json.loads((LOCK / "lock.json").read_bytes())
        (upstream / "world-bundle" / "lock.json").write_text(json.dumps({**lock, "expected_manifest_sha256": digest, "bundle_version": "example"}))
        return world_bundle.from_environment(settings, upstream=upstream)

    def test_each_setting_gives_its_way(self) -> None:
        digest = self.publish()
        self.assertEqual(self.settings(digest), ("not_established", None))
        mode, folder = self.settings(digest, WORLD_BUNDLE_DIR=str(self.folder))
        self.assertEqual((mode, folder.outage.cents_per_day), ("pinned", 123_456))
        with Server(self.folder) as server:
            self.assertEqual(self.settings(digest, WORLD_BUNDLE_URL=server.address, PPC_SESSION_TOKEN=TOKEN), ("live", folder))
        with self.assertRaisesRegex(Refused, "not both"):
            self.settings(digest, WORLD_BUNDLE_DIR="a", WORLD_BUNDLE_URL="b")

    def test_live_start_does_not_authenticate_a_visitor_with_the_service_token(self) -> None:
        from fastapi.testclient import TestClient
        from twin import app

        class Identity:
            def verify_user_token(self, token):
                if token == "example-visitor":
                    return dict(id="usr-planner", memberships=[dict(role="planner", exercise_id="EX-DEMO")])

        digest = self.publish()
        self.settings(digest, WORLD_BUNDLE_DIR=str(self.folder))
        start = functools.partial(world_bundle.from_environment, upstream=self.folder.parent / "upstream")
        with Server(self.folder) as server, mock.patch.object(app, "from_environment", start), mock.patch.dict(
            "os.environ", dict(WORLD_BUNDLE_URL=server.address, PPC_SESSION_TOKEN=TOKEN, PPC_ROLE="Planner",
                               DEMO_OPEN_ACCESS="true", WORLD_BUNDLE_DIR="", PPC_OBSERVABLE_API_URL="")
        ):
            application = app.create_app(impactweb_client=Identity(), auth_mode="local", jwt_secret="")
        with TestClient(application) as client:
            self.assertFalse(client.get("/api/v1/auth/mode").json()["demo_open_access"], "anonymous live access")
            visitor = {"Authorization": "Bearer example-visitor"}
            for route in ("value", "process-basis", "telemetry/iow", "kpis", "debrief", "plant/snapshot",
                          "graph/export.cypher", "change-requests/prefill?tag=R-5102", "plant/equipment/R-5102/context",
                          "plant/equipment/R-5102/impact", "isolation/verify/R-5102", "baseline", "scope-items",
                          "scope-items/WR-5A-0147", "matching/summary", "matching/review-queue", "clusters",
                          "matching/featured-walkthrough", "matching/lab/step/WR-5A-0147", "matching/lab/compare",
                          "matching/side-questions", "cut-line/runs"):
                with self.subTest(route=route):
                    path = "/api/v1/" + route
                    self.assertEqual(client.get(path).status_code, 401, route)
                    other = "&" if "?" in route else "?"
                    self.assertEqual(client.get(path + other + "exercise_id=EX-OTHER", headers=visitor).status_code, 403, route)
            for route, body in (
                ("sync", None), ("graph/explain", {"target_id": "R-5102"}),
                ("matching/side-questions/evaluate", {"state": "example"}),
                ("explore/adhoc-cypher", {"question": "Show the equipment"}),
                ("explore/query", {"query": "Show the equipment"}), ("cut-line/evaluate", {"budget_usd": 1}),
            ):
                with self.subTest(post=route):
                    path = "/api/v1/" + route
                    self.assertEqual(client.post(path, json=body).status_code, 401, route)
                    if body is None:
                        other = client.post(path, params={"exercise_id": "EX-OTHER"}, headers=visitor)
                    else:
                        other = client.post(path, json=dict(body, exercise_id="EX-OTHER"), headers=visitor)
                    self.assertEqual(other.status_code, 403, route)
            self.assertEqual(client.get("/api/v1/baseline", headers=visitor).status_code, 200)
            self.assertEqual(client.get("/api/v1/scope-items", headers=visitor).status_code, 200)
            url = "/api/v1/process-basis?as_of_month=T-7"
            self.assertEqual(client.get(url, headers={"Authorization": f"Bearer {TOKEN}"}).status_code, 401)
            answer = client.get(url, headers={"Authorization": "Bearer example-visitor"})
            self.assertEqual(answer.status_code, 200)
            self.assertIn("no-store", answer.headers.get("Cache-Control", ""))
            self.assertEqual(answer.json()["mode"], "live")
            self.assertEqual(answer.json()["catalyst_aging"]["current_wabt_c"], 306.25)
            self.assertEqual(answer.json()["catalyst_aging"]["remaining_run_hours"], 600)

            # The same exercise membership must gate the chart and its engineering assessment.
            for exercise, status in (("EX-DEMO", 200), ("EX-OTHER", 403)):
                opts = dict(headers={"Authorization": "Bearer example-visitor"}, params={"exercise_id": exercise})
                with self.subTest(exercise=exercise):
                    self.assertEqual(client.get("/api/v1/telemetry/iow", **opts).status_code, status)
                    response = client.post("/api/v1/engineering/assess", json={"equipment_tag": "R-5102"}, **opts)
                    # The small fixture has no repair register. Only members reach that check.
                    if status == 200:
                        self.assertEqual(response.status_code, 503)
                        self.assertIn("Repair register unavailable", response.json()["detail"])
                    else:
                        self.assertEqual(response.status_code, status)

    def test_start_refuses_a_second_source_or_different_version(self) -> None:
        digest = self.publish(bundle_version="second")
        with self.assertRaisesRegex(Refused, "version disagrees"):
            self.settings(digest, WORLD_BUNDLE_DIR=str(self.folder))
        for key in ("WORLD_BUNDLE_DIR", "WORLD_BUNDLE_URL"):
            with self.subTest(key=key), self.assertRaisesRegex(Refused, "single PPC source"):
                self.settings(digest, **{key: str(self.folder), "PPC_OBSERVABLE_API_URL": "https://example.invalid"})

    def test_a_bundle_that_is_not_pinned_stops_the_start(self) -> None:
        self.publish()
        with self.assertRaisesRegex(Refused, "has the SHA-256"):
            world_bundle.from_environment({"WORLD_BUNDLE_DIR": str(self.folder)})
        unpinned = self.folder.parent / "unpinned-upstream"
        (unpinned / "world-bundle").mkdir(parents=True)
        lock = {**json.loads((LOCK / "lock.json").read_bytes()), "bundle_version": None, "expected_manifest_sha256": None}
        (unpinned / "world-bundle" / "lock.json").write_text(json.dumps(lock))
        with self.assertRaisesRegex(Refused, "no bundle is pinned"):
            world_bundle.from_environment({"WORLD_BUNDLE_DIR": str(self.folder)}, upstream=unpinned)

    def test_the_service_says_which_bundle_it_checked_and_labels_both_values(self) -> None:
        from fastapi.testclient import TestClient
        from twin.app import create_app

        self.publish()
        with mock.patch.dict("os.environ", {"WORLD_BUNDLE_DIR": str(self.folder)}):
            with self.assertRaisesRegex(Refused, "has the SHA-256"):
                create_app()
        client = TestClient(create_app())
        self.assertEqual(client.get("/api/v1/world-bundle").json(), {"mode": "not_established", "bundle_version": None, "world_version": None})
        self.assertEqual(client.get("/api/v1/scenario/config").json()["workshop_default_lpo_provenance"], "SCENARIO_ASSUMPTION")


class BoundaryTest(BundleCase):
    """Individual observable effects for the disposable-copy controls."""

    def test_a_recorded_denial_beats_a_concurrent_grant(self) -> None:
        from twin.observable import EvidenceUnavailable
        from twin.telemetry_iow import OtHistorianClient

        source = open_unit5a(self.folder, self.publish())
        client = OtHistorianClient(data_dir=REPO_ROOT / "data", world=source, world_mode="pinned")
        history = client._v2_loader.manifest["access_history"]
        grants = history["grants"][history["offline_principals"]["Planner"]]
        grants.append({**grants[0], "effect": "deny", "recorded_at_utc": "2028-03-31T00:00:00Z"})
        self.assertTrue(client.rows("ot", "T-1"))
        with self.assertRaisesRegex(EvidenceUnavailable, "access unavailable"):
            client.rows("ot", "T-0")

    def test_a_temperature_receipt_cannot_deliver_a_later_estimate(self) -> None:
        from twin.telemetry_iow import OtHistorianClient

        # Move only the estimate to a different, valid, unreceipted batch.
        self.files[OT]["catalyst"]["points"][-1]["published_at_utc"] = "2028-03-31T23:59:59Z"
        source = open_unit5a(self.folder, self.publish())
        client = OtHistorianClient(data_dir=REPO_ROOT / "data", world=source, world_mode="pinned")
        age = client.process_basis()["catalyst_aging"]
        self.assertIsNotNone(age["current_wabt_c"])
        self.assertIsNone(age["remaining_run_hours"], "estimate shown without receipt")

    def test_model_settings_are_never_requested_with_a_bundle(self) -> None:
        from twin import app
        from world_bundle_example import example_app

        with mock.patch.object(app.AiClientConfig, "from_env", return_value=None) as settings:
            example_app()
        self.assertFalse(settings.called, "external model settings requested")

    def test_live_clients_require_a_configured_service_identity(self) -> None:
        from twin.app import create_app

        # Inspect constructor arguments on local doubles, without a sync or an export.
        for setting in (None, "", "demo-twin-sync-token", "local-dev-twin-sync-token",
                        "change-me-local-sync-token", "test-sync-service"):
            env = {"PPC_OBSERVABLE_API_URL": "https://observable.invalid"}
            if setting is not None:
                env["TWIN_SYNC_TOKEN"] = setting
            with (
                self.subTest(setting=setting),
                mock.patch.dict("os.environ", env, clear=True),
                mock.patch("twin.app.ImpactWebClient") as impact,
                mock.patch("twin.app.CmmsClient") as cmms,
            ):
                if setting == "test-sync-service":
                    create_app(impactweb_url="https://impact.invalid")
                    for client in (impact, cmms):
                        self.assertEqual(client.call_args.kwargs["sync_token"], setting)
                else:
                    with self.assertRaisesRegex(ValueError, "TWIN_SYNC_TOKEN", msg="wrong service configuration"):
                        create_app(impactweb_url="https://impact.invalid")
                    impact.assert_not_called()
                    cmms.assert_not_called()

    def test_public_summary_counts_plant_topology_before_any_schedule_is_added(self) -> None:
        from fastapi.testclient import TestClient
        from world_bundle_example import example_app, planning_files

        base = example_app(files=planning_files(), header={"principal_scope": {"tar_p6": []}})
        issued = example_app(files=planning_files(), role="Planner")
        self.assertFalse(base.state.schedule_client.graph_schedule())
        self.assertTrue(issued.state.schedule_client.graph_schedule())
        with TestClient(issued) as first, TestClient(base) as second:
            path = "/api/v1/plant/summary"
            counts = first.get(path).raise_for_status().json()
            self.assertTrue(counts and counts == second.get(path).raise_for_status().json(), "role-dependent topology")

    def test_an_external_store_does_not_receive_the_schedule(self) -> None:
        from twin import neo4j_store
        from world_bundle_example import planning_app

        with mock.patch.object(neo4j_store, "Neo4jPlantStore") as store:
            application = planning_app(neo4j_uri="bolt://example.invalid")
        self.assertIsNone(application.state.schedule_4_2_error)
        self.assertTrue(application.state.schedule_client.get_schedule_and_simops()["schedule_available"])
        self.assertFalse(store.return_value.project_schedule_4_2.called, "external schedule write")

    def test_cache_keys_depend_on_the_originating_application(self) -> None:
        from twin.analyst_cypher import default_cache_key
        from twin.analyst_sources import Evidence
        from twin.planning_evidence import PlanningQuestion
        from world_bundle_example import example_app

        question = PlanningQuestion(panel="scope", as_of_month="T-7")

        def key():
            return default_cache_key(Evidence(example_app().state, question, [], {}))

        self.assertTrue(key() != key(), "shared analytical graph")

    def test_graph_needs_the_schedule_review(self) -> None:
        from world_bundle_example import example_app, planning_files

        files = planning_files()
        files[SCHEDULE]["shift_reviews"] = []
        schedule = example_app(files=files).state.schedule_client
        self.assertFalse(schedule.get_schedule_and_simops()["schedule_available"])
        self.assertTrue(schedule.graph_schedule() is None, "graph used an unreviewed plan")

    def test_restricted_schedule_has_no_drawing(self) -> None:
        from world_bundle_example import example_app, planning_files

        files = planning_files()
        files[SCHEDULE]["activities"][0]["allowed_roles"] = ["Unassigned"]
        schedule = example_app(files=files).state.schedule_client
        self.assertTrue(schedule.bay_asset("bay.svg", "T-0") is None, "drawing used a partial issue")

    def test_restricted_local_schedule_has_no_drawing(self) -> None:
        from twin.app import create_app

        with mock.patch.dict("os.environ", {"PPC_ROLE": "Contractor Reviewer"}, clear=True):
            schedule = create_app().state.schedule_client
        self.assertIsNone(schedule.world)
        self.assertIsNotNone(schedule.bay_asset("bay.svg", "T-0"))
        activity = schedule._v2_loader.schedule["activities"][0]
        with mock.patch.dict(activity, {"allowed_roles": ["Planner"]}):
            self.assertTrue(schedule.bay_asset("bay.svg", "T-0") is None, "drawing used a partial local issue")

    def test_both_servers_require_an_explicit_archive_request(self) -> None:
        from fastapi.testclient import TestClient
        from impactweb.app import create_app as impact_app
        from twin.app import create_app

        database = self.folder.parent / "example.db"
        impact = impact_app(database_url=f"sqlite:///{database}", scenario_dir=SCENARIO, auth_mode="local")
        url = "/api/v1/documents/minutes-drb-scope-challenge-tar5a.pdf"
        for name, application in (("Twin", create_app()), ("IMPACT", impact)):
            with self.subTest(name), TestClient(application) as client:
                self.assertEqual(client.get(url).status_code, 410, f"inline archive in {name}")
                self.assertEqual(client.get(url + "?archive=true").status_code, 200)


class ControlDiagnosticTest(unittest.TestCase):
    def test_an_unrelated_failure_cannot_count_as_detecting_the_fault(self) -> None:
        import world_bundle_controls as controls

        for case in controls.CONTROLS:
            # A name or guard can also appear in a traceback. Only the final
            # assertion message is evidence that the intended check failed.
            wrong = (1, f'FAIL: {case.test}\nsource: {case.words}\n'
                        'AssertionError: unrelated problem\nFAILED (failures=1)\n')
            with self.subTest(case=case.name):
                self.assertIn("did not notice", controls.diagnose(case, wrong, (0, "OK")))

    def test_a_skipped_restoration_does_not_prove_the_original_works(self) -> None:
        import world_bundle_controls as controls

        guard = controls.CONTROLS[0]
        changed = (1, f"AssertionError: {guard.words}\nFAILED (failures=1)\n")
        skipped = (0, "Ran 1 test in 0.01s\nOK (skipped=1)\n")
        self.assertIn("undone", controls.diagnose(guard, changed, skipped))


class CommandTest(BundleCase):
    def run_command(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = open_world_bundle.main([str(self.folder), *arguments])
        return code, out.getvalue(), err.getvalue()

    def test_the_command_shows_both_values_with_their_labels(self) -> None:
        code, out, _err = self.run_command("--sha256", self.publish())
        shown = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(shown["outage_cents_per_day"], {"cents_per_day": 123_456, "provenance": "DERIVED"})
        self.assertEqual(shown["workshop_cents_per_day"], {"cents_per_day": 200_000_000, "provenance": "SCENARIO_ASSUMPTION"})

    def test_a_private_check_prints_no_values_or_versions(self) -> None:
        code, out, err = self.run_command("--sha256", self.publish(), "--check-only")
        self.assertEqual((code, out.strip(), err), (0, "Unit 5A bundle verified.", ""))
        code, out, err = self.run_command("--sha256", "0" * 64, "--check-only")
        self.assertEqual((code, out, err.strip()), (1, "", "Unit 5A bundle refused."))

    def test_check_only_handles_invalid_case_keys_and_splits_without_a_traceback(self) -> None:
        expected = (1, "", "Unit 5A bundle refused.\n")
        self.assertEqual(self.run_command("--sha256", self.publish(splits=[{}]), "--check-only"), expected)
        self.files[consumer.VECTORS]["cases"][0]["id"] = ["invalid"]
        self.assertEqual(self.run_command("--sha256", self.publish(), "--check-only"), expected)

    def test_an_unexpected_check_only_failure_is_private_and_distinct(self) -> None:
        with mock.patch.object(world_bundle, "open_unit5a", side_effect=RuntimeError("private detail")):
            self.assertEqual(self.run_command("--check-only"), (2, "", "Unit 5A bundle check failed.\n"))
            with self.assertRaisesRegex(RuntimeError, "private detail"):
                self.run_command()

    def test_the_command_refuses_without_a_traceback(self) -> None:
        self.publish()
        code, out, err = self.run_command()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("has the SHA-256", err)
        self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()
