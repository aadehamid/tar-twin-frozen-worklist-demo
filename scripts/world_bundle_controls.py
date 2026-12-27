#!/usr/bin/env python3
"""Take one guard of the world-bundle reader away at a time and show that a named test notices.

Each control changes one text in a copy of the files, never in the repository. The named test must
fail there by assertion and print the expected words. The change is then undone in the copy, and
the same test must pass.

Usage: world_bundle_controls.py [--logs FOLDER]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
COPIED = ("apps/twin/backend", "apps/impactweb/backend", "data", "jobs", "scripts", "specs", "tests")
PACKAGE = "apps/twin/backend/twin"
CONSUMER, READER = f"{PACKAGE}/world_bundle_consumer.py", f"{PACKAGE}/world_bundle.py"
TESTS = "test_world_bundle"
NOT_REFUSED = "BundleRefused not raised"


class Control(NamedTuple):
    name: str
    file: str
    old: str
    new: str
    test: str
    words: str


CONTROLS = (
    Control("changed-byte-accepted", CONSUMER,
            'if len(data) != entry["bytes"] or _sha256(data) != entry["sha256"]:', 'if len(data) != entry["bytes"]:',
            "BothWaysTest.test_one_changed_byte_is_refused", "the bundle was opened"),
    Control("forbidden-word-accepted", CONSUMER,
            '        found = [*forbidden_tokens(path.encode("utf-8")), *forbidden_tokens(data)]\n', "        found = []\n",
            "BothWaysTest.test_a_forbidden_word_is_refused", "the bundle was opened"),
    Control("kept-back-months-opened", CONSUMER,
            "split in OPEN_SPLITS or (split == HOLDOUT and evaluation is True) for split",
            "split in (*OPEN_SPLITS, HOLDOUT) for split",
            "BothWaysTest.test_the_months_that_are_kept_back_are_refused", "Expected refusal for evaluation flag"),
    Control("shared-cases-not-asked", READER,
            "    wrong = consumer.vector_problems(consumer.read_json(files[consumer.VECTORS]))\n", "    wrong: list[str] = []\n",
            "BothWaysTest.test_a_bundle_with_a_case_that_this_reader_fails_is_refused", "the bundle was opened"),
    Control("label-not-asked", READER,
            "    if label != SCENARIO_ASSUMPTION:\n", "    if False:\n",
            "LabelTest.test_a_value_without_its_label_is_not_shown", "ValueError not raised"),
    Control("other-unit-accepted", READER,
            'name != WORKFORCE and doc.get("unit_id") != "5A"', "False",
            "OneUnit5ATest.test_another_unit_is_refused", NOT_REFUSED),
    Control("other-resource-grants-access", f"{PACKAGE}/unit5a_history.py",
            'if set(scope).intersection(row["canonical_roles"]):', "if True:",
            "OneUnit5ATest.test_publisher_scope_can_remove_access", "another resource granted a TAR role"),
    Control("early-cutoff-ignored", f"{PACKAGE}/observable.py",
            "if bound < instant:", "if False:",
            "OneUnit5ATest.test_earlier_bundle_cutoff_wins", "reading after the export cutoff"),
    Control("other-reactor-accepted", f"{PACKAGE}/unit5a_history.py",
            'model.get("controlling_equipment_tag") == "R-5102"', "True",
            "OneUnit5ATest.test_invalid_catalyst_link_is_refused", NOT_REFUSED),
    Control("duplicate-month-accepted", f"{PACKAGE}/unit5a_history.py",
            ' and label not in seen, f"{field} month"', ', f"{field} month"',
            "OneUnit5ATest.test_invalid_estimate_is_refused", NOT_REFUSED),
    Control("other-lost-margin-accepted", READER,
            'if (not isinstance(plan, dict)', 'if False and (not isinstance(plan, dict)',
            "OneUnit5ATest.test_an_economics_file_that_disagrees_is_refused", NOT_REFUSED),
    Control("other-label-for-ppc-accepted", READER,
            'if costs.get("provenance_class") != DERIVED or', "if",
            "OneUnit5ATest.test_an_economics_file_that_disagrees_is_refused", NOT_REFUSED),
    Control("redirect-followed", READER,
            "follow_redirects=False", "follow_redirects=True",
            "LiveTest.test_a_redirect_is_refused_and_the_session_goes_nowhere_else", "the session was sent to another place"),
    Control("another-manifest-believed", READER,
            "    if hashlib.sha256(data).hexdigest() != expected_manifest_sha256:\n", "    if False:\n",
            "LiveTest.test_nothing_is_fetched_on_the_word_of_another_manifest", "a file was fetched on the word of another manifest"),
    Control("endless-file-read", READER,
            "                    if len(found) > most:\n", "                    if False:\n",
            "LiveTest.test_a_file_that_does_not_end_is_cut_off", "longer than its 2 bytes"),
    Control("session-shown-to-any-address", READER,
            'if parts.scheme != "https" and (parts.scheme, parts.hostname) != ("http", "127.0.0.1"):', "if False:",
            "LiveTest.test_an_address_that_would_show_the_session_is_refused", "AssertionError: HTTP attempted before address validation"),
    Control("edited-reader-accepted", READER,
            '!= lock["consumer_sha256"]:', '== "":',
            "LockTest.test_a_copy_of_the_reader_that_was_edited_is_refused", "not the copy"),
    Control("batch-key-normalized", f"{PACKAGE}/unit5a_history.py",
            'published.isoformat(timespec="seconds").replace("+00:00", "Z") == value', "True",
            "BothWaysTest.test_receipt_keys_are_exact_in_both_modes", "the bundle was opened"),
    Control("denial-ignored", f"{PACKAGE}/unit5a_access.py",
            'if grant["effect"] != "allow":', 'if False:',
            "BoundaryTest.test_a_recorded_denial_beats_a_concurrent_grant", "EvidenceUnavailable not raised"),
    Control("estimate-without-a-receipt", f"{PACKAGE}/telemetry_iow.py",
            ' and p["published_at_utc"] in issued', '',
            "BoundaryTest.test_a_temperature_receipt_cannot_deliver_a_later_estimate", "estimate shown without receipt"),
    Control("external-model-enabled", f"{PACKAGE}/app.py",
            "return None if has_world else AiClientConfig.from_env()", "return AiClientConfig.from_env()",
            "BoundaryTest.test_model_settings_are_never_requested_with_a_bundle", "external model settings requested"),
    Control("visitor-without-membership", f"{PACKAGE}/app.py",
            'bool(live_url or world_mode == "live")', 'bool(live_url)',
            "StartTest.test_live_start_does_not_authenticate_a_visitor_with_the_service_token", "anonymous live access"),
    Control("baseline-without-membership", f"{PACKAGE}/app.py",
            '@exercise_reads.get("/api/v1/baseline")', '@api.get("/api/v1/baseline")',
            "StartTest.test_live_start_does_not_authenticate_a_visitor_with_the_service_token", "200 != 401 : baseline"),
    Control("trial-unchecked-consumer", READER,
            'if hashlib.sha256(Path(consumer.__file__)', 'if candidate is None and hashlib.sha256(Path(consumer.__file__)',
            "LockTest.test_a_trial_digest_cannot_replace_the_consumer_check", NOT_REFUSED),
    Control("shared-application-cache", f"{PACKAGE}/analyst_cypher.py",
            "evidence.state.evidence_namespace,", "None,",
            "BoundaryTest.test_cache_keys_depend_on_the_originating_application", "shared analytical graph"),
    Control("unreviewed-schedule-graph", f"{PACKAGE}/schedule_simops.py",
            "if not header:\n            return None", "if not header:\n            return self._v2_loader.schedule",
            "BoundaryTest.test_graph_needs_the_schedule_review", "graph used an unreviewed plan"),
    Control("partial-schedule-bay", f"{PACKAGE}/schedule_simops.py",
            "if not matches_issue(self._v2_loader.schedule, header, rows):", "if False:",
            "BoundaryTest.test_restricted_schedule_has_no_drawing", "drawing used a partial issue"),
    Control("partial-local-schedule-bay", f"{PACKAGE}/schedule_simops.py",
            "if not matches_issue(self._v2_loader.schedule, header, rows):",
            "if self.world and not matches_issue(self._v2_loader.schedule, header, rows):",
            "BoundaryTest.test_restricted_local_schedule_has_no_drawing", "drawing used a partial local issue"),
    Control("role-dependent-plant-summary", f"{PACKAGE}/app.py",
            "return plant_counts", "return store.summary()",
            "BoundaryTest.test_public_summary_counts_plant_topology_before_any_schedule_is_added",
            "role-dependent topology"),
    Control("live-workshop-default", f"{PACKAGE}/app.py",
            "if requires_membership and sync_tok in", "if False and sync_tok in",
            "BoundaryTest.test_live_clients_require_a_configured_service_identity", "wrong service configuration"),
    Control("persistent-schedule", f"{PACKAGE}/app.py",
            "schedule_store.project_schedule_4_2(schedule)", "store.project_schedule_4_2(schedule)",
            "BoundaryTest.test_an_external_store_does_not_receive_the_schedule", "external schedule write"),
    Control("inline-twin-archive", f"{PACKAGE}/app.py",
            "if archived and not archive:", "if False:",
            "BoundaryTest.test_both_servers_require_an_explicit_archive_request", "inline archive in Twin"),
    Control("inline-impact-archive", "apps/impactweb/backend/impactweb/app.py",
            "if archived and not archive:", "if False:",
            "BoundaryTest.test_both_servers_require_an_explicit_archive_request", "inline archive in IMPACT"),
    Control("start-without-a-check", f"{PACKAGE}/app.py",
            "world_mode, world = from_environment(os.environ)", 'world_mode, world = "not_established", None',
            "StartTest.test_the_service_says_which_bundle_it_checked_and_labels_both_values", NOT_REFUSED),
)


def run_test(folder: Path, test: str) -> tuple[int, str]:
    environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-m", "unittest", f"{TESTS}.{test}"], cwd=folder / "tests", env=environment,
                          capture_output=True, text=True, encoding="utf-8")
    return done.returncode, done.stdout + done.stderr


def run_control(control: Control, logs: Path | None = None) -> str:
    """Return what went wrong with one control, or an empty text."""
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        for item in COPIED:
            shutil.copytree(ROOT / item, folder / item, ignore=shutil.ignore_patterns("__pycache__", "node_modules", "frontend"))
        path = folder / control.file
        original = path.read_bytes()
        sound = path.read_text(encoding="utf-8")
        if sound.count(control.old) != 1:
            return "the text to change is not there exactly once"
        path.write_text(sound.replace(control.old, control.new), encoding="utf-8")
        # Only a disposable test copy may pin a changed consumer. Otherwise
        # the reader digest, rather than the guard under test, stops the run.
        lock = folder / "data/upstream/world-bundle/lock.json"
        prior = lock.read_bytes()
        if control.file == CONSUMER:
            binding = json.loads(prior)
            if hashlib.sha256(original).hexdigest() != binding["consumer_sha256"]:
                return "the original consumer does not match the lock"
            binding["consumer_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            lock.write_text(json.dumps(binding), encoding="utf-8")
        changed = run_test(folder, control.test)
        path.write_bytes(original)
        if control.file == CONSUMER:
            lock.write_bytes(prior)
        restored = run_test(folder, control.test)
    if logs is not None:
        for stage, (code, text) in (("changed", changed), ("restored", restored)):
            shown = text.replace(os.path.realpath(name), "<copy>").replace(name, "<copy>").replace(str(Path.home()), "<home>")
            head = f"control: {control.name}\nstage: {stage}\ntest: {control.test}\nexit: {code}\n"
            (logs / f"{control.name}.{stage}.log").write_text(head + shown, encoding="utf-8")
    return diagnose(control, changed, restored)


def diagnose(control: Control, changed: tuple[int, str], restored: tuple[int, str]) -> str:
    """A traceback can quote the expected words without the assertion ever firing."""
    messages = [line for line in changed[1].splitlines() if line.startswith("AssertionError: ")]
    if (changed[0] != 1 or not messages or f"FAILED (failures={len(messages)})" not in changed[1].splitlines()
            or any(control.words not in line for line in messages)):
        return f"the test did not notice the change (exit {changed[0]})"
    if restored[0] != 0 or "OK" not in restored[1].splitlines() or "Ran 1 test in " not in restored[1]:
        return f"the test did not pass after the change was undone (exit {restored[0]})"
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Show that each guard of the world-bundle reader is needed.")
    parser.add_argument("--logs", type=Path, help="write the output of each run to this folder")
    logs = parser.parse_args().logs
    if logs is not None:
        logs.mkdir(parents=True, exist_ok=True)
    problems = {control.name: run_control(control, logs) for control in CONTROLS}
    for name, problem in problems.items():
        print(f"{name}: {problem or 'noticed, and passes again'}")
    print(f"{sum(not problem for problem in problems.values())} of {len(problems)} noticed")
    return int(any(problems.values()))


if __name__ == "__main__":
    raise SystemExit(main())
