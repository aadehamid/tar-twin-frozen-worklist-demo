"""Tests for the Unit 5A slice of a pinned PPC world bundle (property WM2-PROJ-03).

There is one Unit 5A, each figure keeps its label, and a bundle that is not byte for byte the pinned
one is never read, from a folder or from a live address. The bundle here is put together in this file
from the frozen copies. The shared cases are PPC's own, copied without a change.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import http.server
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
for place in (REPO_ROOT / "apps" / "twin" / "backend", REPO_ROOT / "scripts", REPO_ROOT / "jobs"):
    if str(place) not in sys.path:
        sys.path.insert(0, str(place))

import generate_scenario  # noqa: E402
import open_world_bundle  # noqa: E402
from twin import world_bundle, world_bundle_consumer as consumer  # noqa: E402
from twin.world_bundle import ECONOMICS, FROZEN, SCHEDULE, UPSTREAM, WORKFORCE, open_live_unit5a, open_unit5a, workshop_value  # noqa: E402

Refused = consumer.BundleRefused
LOCK = UPSTREAM / "world-bundle"
SCENARIO = REPO_ROOT / "data" / "scenario"
EQUIPMENT = "projections/unit5a/equipment_master.json"
OTHER = "projections/ice_ot_l0/not_read_here.json"
TOKEN = "a-made-up-session"
FROZEN_DIGESTS = {
    "unit5a-network.json": "aa78c2508db1545fe00763a0f69abe2e3cfee2bcbf0ae0126e993930b11fbd0f",
    "unit5a-v1/bundle_manifest.json": "8a96fb3283365074705a5535b4f174f650c73998105243cc4847eed5e64bb5fe",
    "unit5a-v2/bundle_manifest.json": "d70af85c778bf8abba2f51b7c24142bec1425535a77472338b44dcda52d8ae51",
}


def unit5a() -> dict[str, Any]:
    """Return the files of a sound bundle. What the workshop runs on comes from the frozen copies."""
    held = {name: json.loads((UPSTREAM / copy_).read_bytes()) for name, copy_ in FROZEN.items()}
    people = json.loads((UPSTREAM / world_bundle.PEOPLE).read_bytes())
    held[ECONOMICS] = {
        "unit_id": "5A", "currency": "USD", "lost_margin_cents_per_day": 197_905_940, "planned_duration_days": 28,
        "planned_lost_margin_cents": 28 * 197_905_940, "provenance_class": "DERIVED", "source": "The linear program of ADR-0079",
    }
    held[WORKFORCE] = {"view": "unit5a_tar", "read_only": True, "craft_daily_caps": people["craft_daily_caps"],
                       "allowed_roles": [{"role": role, "person_ids": []} for role in people["allowed_roles"]]}
    held[OTHER] = []
    held[consumer.VECTORS] = json.loads((LOCK / "parity_vectors.json").read_bytes())
    return held


def write_bundle(folder: Path, files: dict[str, Any], **header: Any) -> str:
    """Write a complete bundle the way the publisher does, and return the digest of its manifest."""
    shutil.rmtree(folder, ignore_errors=True)
    entries = []
    for path, value in files.items():
        data = json.dumps(value).encode()
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_bytes(data)
        entries.append({"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})

    def part(name: str) -> dict[str, Any]:
        held = [path for path in files if name in path.split("/")]
        return {"state": "INCLUDED", "files": held} if held else {"state": "NOT_ESTABLISHED", "reason": "The example has none."}

    manifest = {
        **dict.fromkeys(consumer.HEADER, "example"), "schema_version": consumer.MANIFEST_VERSION,
        "observable_cutoff": "2028-04-01T07:45:21.981714Z", "splits": ["development"],
        "slices": {name: part(name) for name in consumer.SLICES}, "files": entries, **header,
    }
    data = json.dumps(manifest).encode()
    (folder / consumer.MANIFEST).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


class Server:
    """A small PPC that serves one folder to a caller with the session, and notes what it was asked."""

    def __init__(self, folder: Path, moved: bool = False) -> None:
        asked = self.asked = []

        class Handler(http.server.SimpleHTTPRequestHandler):
            def send_head(self):
                asked.append((self.command, self.path, self.headers.get("Authorization")))
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    self.send_error(401)
                    return None
                if moved and "/elsewhere/" not in self.path:
                    self.send_response(302)
                    self.send_header("Location", "/elsewhere" + self.path)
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
                self.assertIsInstance(found, str, "the bundle was opened")
                self.assertRegex(found, words)


class BothWaysTest(BundleCase):
    def test_a_sound_bundle_is_the_same_both_ways(self) -> None:
        folder, live = self.both_ways(self.publish())
        self.assertEqual(folder, live)
        self.assertEqual(folder.outage, (197_905_940, "DERIVED"))
        self.assertEqual(set(folder.slices), {*FROZEN, ECONOMICS, WORKFORCE})

    def test_one_changed_byte_is_refused(self) -> None:
        for name in (ECONOMICS, OTHER, consumer.VECTORS):
            digest = self.publish()
            data = (self.folder / name).read_bytes()
            (self.folder / name).write_bytes(data[:-1] + b" ")
            with self.subTest(name):
                self.refuse_both(digest, f"{name} has changed")

    def test_a_manifest_that_is_not_the_pinned_one_is_refused(self) -> None:
        digest = self.publish()
        self.publish(world_version="another")
        self.refuse_both(digest, "has the SHA-256|another bundle than the pinned one")

    def test_a_missing_file_is_refused(self) -> None:
        digest = self.publish()
        (self.folder / OTHER).unlink()
        self.refuse_both(digest, "not_read_here")

    def test_a_forbidden_word_is_refused(self) -> None:
        for word in consumer.OBSERVABLE_ONLY_FORBIDDEN_TOKENS:
            self.files[OTHER] = [f"see {word} here"]
            with self.subTest(word):
                self.refuse_both(self.publish(), "not_read_here.json holds")

    def test_the_months_that_are_kept_back_are_refused(self) -> None:
        self.refuse_both(self.publish(splits=["development", consumer.HOLDOUT]), "evaluation flag")

    def test_a_bundle_without_a_slice_is_refused(self) -> None:
        del self.files[ECONOMICS]
        self.refuse_both(self.publish(), "the bundle has no")

    def test_a_bundle_with_a_case_that_this_reader_fails_is_refused(self) -> None:
        self.files[consumer.VECTORS]["cases"][0]["expected"] = "ANOTHER"
        self.refuse_both(self.publish(), "answers a shared case wrongly")


class LiveTest(BundleCase):
    def test_the_live_way_only_reads_and_always_shows_its_session(self) -> None:
        digest = self.publish()
        with Server(self.folder) as server:
            open_live_unit5a(server.address, TOKEN, digest)
        self.assertEqual({(verb, sign) for verb, _path, sign in server.asked}, {("GET", f"Bearer {TOKEN}")})
        self.assertEqual(len(server.asked), len(self.files) + 1)

    def test_a_refused_session_is_not_a_bundle(self) -> None:
        digest = self.publish()
        with Server(self.folder) as server, self.assertRaisesRegex(Refused, "PPC answers 401"):
            open_live_unit5a(server.address, "another-session", digest)

    def test_a_redirect_is_refused_and_the_session_goes_nowhere_else(self) -> None:
        digest = self.publish()
        with Server(self.folder, moved=True) as server, self.assertRaisesRegex(Refused, "PPC answers 302"):
            open_live_unit5a(server.address, TOKEN, digest)
        self.assertEqual([path for _verb, path, _sign in server.asked], [f"/{consumer.MANIFEST}"], "the session was sent to another place")

    def test_nothing_is_fetched_on_the_word_of_another_manifest(self) -> None:
        self.publish()
        with Server(self.folder) as server, self.assertRaises(Refused):
            open_live_unit5a(server.address, TOKEN, "0" * 64)
        self.assertEqual(len(server.asked), 1, "a file was fetched on the word of another manifest")

    def test_a_file_that_does_not_end_is_cut_off(self) -> None:
        digest = self.publish()
        (self.folder / OTHER).write_bytes(b"[" + b" " * 100_000)
        with Server(self.folder) as server, self.assertRaisesRegex(Refused, "longer than its 2 bytes"):
            open_live_unit5a(server.address, TOKEN, digest)

    def test_an_address_that_would_show_the_session_is_refused(self) -> None:
        for address, words in (("http://ppc.example/v2", "https"), ("ftp://127.0.0.1/v2", "https"), ("https://me:word@ppc.example/v2", "more than a place"), ("https://ppc.example/v2?a=1", "more than a place")):
            with self.subTest(address), self.assertRaisesRegex(Refused, words):
                world_bundle.http_reader(address, TOKEN)
        with self.assertRaisesRegex(Refused, "needs a PPC session"):
            world_bundle.http_reader("https://ppc.example/v2", " ")

    def test_an_address_where_nobody_answers_is_refused(self) -> None:
        with Server(self.folder.parent) as server:
            address = server.address
        with self.assertRaisesRegex(Refused, "does not answer"):
            open_live_unit5a(address, TOKEN, "0" * 64)


class OneUnit5ATest(BundleCase):
    def refuse(self, words: str) -> None:
        with self.assertRaisesRegex(Refused, words):
            open_unit5a(self.folder, self.publish())

    def test_a_second_unit_5a_is_refused(self) -> None:
        for name in FROZEN:
            self.files = unit5a()
            self.files[name]["a_later_change"] = True
            with self.subTest(name):
                self.refuse(f"{name} differs from the frozen")

    def test_other_people_are_refused(self) -> None:
        changes = (("craft_daily_caps", {"welder": 41}, "other trade limits"), ("allowed_roles", [{"role": "Planner"}], "other roles"), ("read_only", False, "read only"))
        for key, value, words in changes:
            self.files = unit5a()
            self.files[WORKFORCE][key] = value
            with self.subTest(key):
                self.refuse(words)

    def test_an_economics_file_that_disagrees_is_refused(self) -> None:
        rounded = {"lost_margin_cents_per_day": 200_000_000, "planned_lost_margin_cents": 28 * 200_000_000}
        changes = (
            (rounded, "disagree about the lost margin"), ({"provenance_class": "SCENARIO_ASSUMPTION"}, "is a DERIVED figure"), ({"currency": "EUR"}, "in USD"),
            ({"planned_lost_margin_cents": 1}, "times the planned days"), ({"lost_margin_cents_per_day": 1_979_059.40}, "no whole cents"),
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
        basis = json.loads((UPSTREAM / world_bundle.PROCESS_BASIS).read_bytes())
        self.assertEqual(self.scenario()["ppc_lp_lpo_usd_per_day"], basis["lpo_economics"]["ppc_lp_lpo_usd_per_day"])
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
        self.assertEqual(world_bundle.pinned_digest(self.lock(expected_manifest_sha256="a" * 64)), "a" * 64)

    def test_a_copy_of_the_reader_that_was_edited_is_refused(self) -> None:
        with self.assertRaisesRegex(Refused, "not the copy"):
            world_bundle.pinned_digest(self.lock(consumer_sha256="0" * 64))
        with self.assertRaisesRegex(Refused, "lockfile is no"):
            world_bundle.pinned_digest(self.lock(note="drop"))

    def test_the_repository_holds_a_sound_lock_and_no_bundle(self) -> None:
        lock = json.loads((LOCK / "lock.json").read_bytes())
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
        (upstream / "world-bundle" / "lock.json").write_text(json.dumps({**lock, "expected_manifest_sha256": digest}))
        return world_bundle.from_environment(settings, upstream=upstream)

    def test_each_setting_gives_its_way(self) -> None:
        digest = self.publish()
        self.assertEqual(self.settings(digest), ("frozen", None))
        mode, folder = self.settings(digest, WORLD_BUNDLE_DIR=str(self.folder))
        self.assertEqual((mode, folder.outage.cents_per_day), ("pinned", 197_905_940))
        with Server(self.folder) as server:
            self.assertEqual(self.settings(digest, WORLD_BUNDLE_URL=server.address, PPC_SESSION_TOKEN=TOKEN), ("live", folder))
        with self.assertRaisesRegex(Refused, "not both"):
            self.settings(digest, WORLD_BUNDLE_DIR="a", WORLD_BUNDLE_URL="b")

    def test_a_bundle_that_is_not_pinned_stops_the_start(self) -> None:
        self.publish()
        with self.assertRaisesRegex(Refused, "no bundle is pinned"):
            world_bundle.from_environment({"WORLD_BUNDLE_DIR": str(self.folder)})

    def test_the_service_says_which_bundle_it_checked_and_labels_both_values(self) -> None:
        from fastapi.testclient import TestClient
        from unittest import mock
        from twin.app import create_app

        with mock.patch.dict("os.environ", {"WORLD_BUNDLE_DIR": str(self.folder)}), self.assertRaises(Refused):
            create_app()
        client = TestClient(create_app())
        self.assertEqual(client.get("/api/v1/world-bundle").json(), {"mode": "frozen", "bundle_version": None, "world_version": None})
        self.assertEqual(client.get("/api/v1/scenario/config").json()["workshop_default_lpo_provenance"], "SCENARIO_ASSUMPTION")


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
        self.assertEqual(shown["outage_cents_per_day"], {"cents_per_day": 197_905_940, "provenance": "DERIVED"})
        self.assertEqual(shown["workshop_cents_per_day"], {"cents_per_day": 200_000_000, "provenance": "SCENARIO_ASSUMPTION"})

    def test_the_command_refuses_without_a_traceback(self) -> None:
        self.publish()
        code, out, err = self.run_command()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no bundle is pinned", err)


if __name__ == "__main__":
    unittest.main()
