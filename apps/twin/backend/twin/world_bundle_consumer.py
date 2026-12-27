"""Check a WorldExportBundle v2 and apply its reading rules, with nothing but the Python standard library (ADR-0097).

Property ID: ``WM2-PROJ-01``. A consuming repository copies this one file. It imports nothing from PPC
and needs no credential.

A consumer names the SHA-256 of the manifest that it expects. That digest comes from its own lockfile
and never from the bundle. ``open_bundle`` then refuses a bundle with a missing, an added, a linked or a
changed file, with a forbidden token, or with the holdout split when the caller did not ask for it. It
returns the bytes that it checked, so nothing can change between the check and the use.

A bundle does not hold the large Delta tables. It names each of those drops by a location and by the
SHA-256 of the drop's own manifest, and ``check_drop`` checks a downloaded copy.

``conformance/parity_vectors.json`` in the bundle holds cases with their expected answers.
``vector_problems`` asks an adapter for its answer to every case. An adapter may bump its lockfile only
when the list that comes back is empty. ``answer`` is the reference adapter.

What the token scan does not see: text inside a compressed file, such as a Parquet page. The producer
scans that content before it publishes, and the digest shows that nothing changed since.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Mapping, NamedTuple, Optional, Sequence

MANIFEST = "observable_projection_manifest.json"
MANIFEST_VERSION = "ppc-observable-projection/2"
VECTORS = "conformance/parity_vectors.json"
VECTORS_VERSION = "ppc-parity-vectors/1"
HOLDOUT = "r25_holdout"
OPEN_SPLITS = ("development", "validation")
HEADER = (
    "schema_version", "bundle_id", "bundle_version", "world_id", "world_version", "branch_id", "parent_branch_id", "model_release_id",
    "configuration_revision", "seed_policy", "observable_cutoff", "principal_scope", "source_event_range", "semantic_release",
    "upstream_adapter_pins", "created_at", "provenance_class", "qualification_verdict",
)
SLICES = (
    "delta", "documents", "ice_ot_l0", "edi_topology", "epm_kpi_fixtures", "ece_evidence_dossiers", "workforce_v2", "unit5a", "backcasting",
    "relate", "rdf", "crosswalks", "conformance", "validation_receipts",
)
INCLUDED, EXTERNAL, NOT_ESTABLISHED = "INCLUDED", "EXTERNAL", "NOT_ESTABLISHED"
SLICE_KEYS = {INCLUDED: {"state", "files"}, EXTERNAL: {"state", "drops"}, NOT_ESTABLISHED: {"state", "reason"}}
DROP_KEYS = {"location", "manifest", "manifest_sha256", "split"}
FILE_KEYS = {"path", "bytes", "sha256"}
OBSERVABLE_ONLY_FORBIDDEN_TOKENS = (
    "pearland-petroleum-hidden", "r2-hidden", "evaluation/hidden", "hidden_evaluation_ledger", "hidden_truth", "secret_vp_counterparty",
)

ALLOW, DENY, UNRESOLVED, REFUSED = "ALLOW", "DENY", "UNRESOLVED", "REFUSED"
VISIBLE, DELIVERED_NOT_INGESTED, NOT_DELIVERED = "VISIBLE", "DELIVERED_NOT_INGESTED", "NOT_DELIVERED"
CASE_KINDS = ("visibility", "access", "tag", "split", "cents", "chicago")

_SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z", re.ASCII)
_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_GRANT_KEYS = {"record_kind", "grant_id", "principal", "action", "resource", "channel", "effect", "valid_from_utc", "valid_until_utc",
               "recorded_at_utc", "revocation", "issuer_role", "provenance_class"}


class BundleRefused(ValueError):
    """The bundle may not be used. The text says why."""


class Bundle(NamedTuple):
    """A checked bundle. ``files`` holds the checked bytes of every file but the manifest."""

    manifest: dict[str, Any]
    files: dict[str, bytes]


# -- the files --------------------------------------------------------------------------


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(data: bytes) -> Any:
    """Read JSON, and refuse a repeated key or a number that is not finite."""
    def once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        found = dict(pairs)
        if len(found) != len(pairs):
            raise BundleRefused("a JSON object names a key twice")
        return found

    def no_number(text: str) -> None:
        raise BundleRefused(f"{text} is no JSON number")

    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=once, parse_constant=no_number)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BundleRefused(f"not a JSON file: {error}") from None


def forbidden_tokens(data: bytes) -> list[str]:
    """Return the forbidden tokens in some bytes, in any letter case and also behind JSON escapes."""
    text = data.decode("utf-8", "replace")
    plain = _ESCAPE.sub(lambda found: chr(int(found[1], 16)), text)
    shown = (text.lower(), plain.lower(), plain.replace("\\/", "/").lower())
    return [token for token in OBSERVABLE_ONLY_FORBIDDEN_TOKENS if any(token in one for one in shown)]


def splits_allowed(splits: Sequence[str], evaluation: bool) -> bool:
    """True when a reader may open these splits. The holdout needs the flag, and only ``True`` is the flag."""
    if not splits or len(set(splits)) != len(splits):
        return False
    return all(split in OPEN_SPLITS or (split == HOLDOUT and evaluation is True) for split in splits)


def _safe(path: Any) -> bool:
    return isinstance(path, str) and path not in ("", MANIFEST) and "\\" not in path and ":" not in path and path == PurePosixPath(path).as_posix() \
        and not path.startswith("/") and not {"..", "."} & set(path.split("/"))


def _entries(listed: Any) -> dict[str, dict[str, Any]]:
    """Return the file list as ``{path: entry}``."""
    if not isinstance(listed, list) or not all(isinstance(entry, dict) and FILE_KEYS <= set(entry) and _safe(entry["path"]) for entry in listed):
        raise BundleRefused("the file list has an entry without its keys or with an unsafe path")
    entries = {entry["path"]: entry for entry in listed}
    # Two names that differ by letter case only are one file on Windows and on a Mac.
    if len({path.casefold() for path in entries}) != len(listed):
        raise BundleRefused("the file list names a file twice")
    return entries


def _on_disk(root: Path) -> set[str]:
    """Return the name of each file below a folder. A link is refused, because its content lies elsewhere."""
    names = set()
    for path in root.rglob("*"):
        if path.is_symlink():
            raise BundleRefused(f"{path.relative_to(root).as_posix()} is a link")
        if not path.is_dir():
            names.add(path.relative_to(root).as_posix())
    return names


def _complete(root: Path, wanted: Iterable[str]) -> None:
    found, names = _on_disk(root), set(wanted)
    if found != names:
        raise BundleRefused(f"missing files: {sorted(names - found)[:3]}, files that no list names: {sorted(found - names)[:3]}")


def _pinned(root: Path, name: str, expected: Any) -> Any:
    """Read a manifest whose digest the caller knows."""
    if not isinstance(expected, str) or not _SHA256.fullmatch(expected):
        raise BundleRefused("the expected SHA-256 of the manifest is needed, as 64 small hexadecimal digits")
    if (root / name).is_symlink() or not (root / name).is_file():
        raise BundleRefused(f"there is no {name}")
    data = (root / name).read_bytes()
    if _sha256(data) != expected:
        raise BundleRefused(f"{name} has the SHA-256 {_sha256(data)}, and {expected} is expected")
    found = forbidden_tokens(data)
    if found:
        raise BundleRefused(f"{name} holds {found}")
    return read_json(data)


def manifest_problems(manifest: Any, evaluation: bool = False) -> list[str]:
    """Return what is wrong with the content of a manifest. An empty list means that nothing is."""
    if not isinstance(manifest, dict):
        return ["the manifest is no JSON object"]
    wanted = {*HEADER, "splits", "slices", "files"}
    if set(manifest) != wanted:
        return [f"missing keys: {sorted(wanted - set(manifest))}, unknown keys: {sorted(set(manifest) - wanted)}"]
    if manifest["schema_version"] != MANIFEST_VERSION:
        return [f"the format is {manifest['schema_version']!r}, and this file reads {MANIFEST_VERSION!r}"]
    problems = []
    if micros(manifest["observable_cutoff"]) is None:
        problems.append("observable_cutoff is no UTC instant with six decimals")
    splits = manifest["splits"]
    if not isinstance(splits, list) or not splits_allowed(splits, evaluation):
        problems.append(f"the splits {splits!r} need the evaluation flag or are unknown")
    slices = manifest["slices"]
    if not isinstance(slices, dict) or set(slices) != set(SLICES):
        return [*problems, "the manifest does not name each slice once"]
    held: list[str] = []
    for name, part in slices.items():
        state = part.get("state") if isinstance(part, dict) else None
        if not isinstance(state, str) or set(part) != SLICE_KEYS.get(state):
            problems.append(f"{name}: unknown state or keys")
        elif state == INCLUDED:
            files = part["files"]
            if not isinstance(files, list) or not files or not all(isinstance(path, str) for path in files):
                problems.append(f"{name}: no list of files")
            else:
                held += files
        elif state == EXTERNAL:
            drops = part["drops"]
            if not isinstance(drops, list) or not drops:
                problems.append(f"{name}: no list of drops")
                continue
            for drop in drops:
                if not isinstance(drop, dict) or set(drop) != DROP_KEYS or not isinstance(drop["manifest_sha256"], str) or not _SHA256.fullmatch(drop["manifest_sha256"]):
                    problems.append(f"{name}: a drop without its location, its split or the SHA-256 of its manifest")
                elif drop["split"] not in (splits if isinstance(splits, list) else ()):
                    problems.append(f"{name}: a drop of the split {drop['split']!r}, which the manifest does not name")
    listed = [entry.get("path") for entry in manifest["files"] if isinstance(entry, dict)] if isinstance(manifest["files"], list) else []
    if sorted(held) != sorted(map(str, listed)):
        problems.append("the slices and the file list name different files, or a file belongs to two slices")
    return problems


def open_bundle(folder: Path | str, expected_manifest_sha256: str, *, evaluation: bool = False) -> Bundle:
    """Check a bundle and return its manifest and its files, or raise ``BundleRefused``."""
    root = Path(folder)
    manifest = _pinned(root, MANIFEST, expected_manifest_sha256)
    problems = manifest_problems(manifest, evaluation)
    if problems:
        raise BundleRefused("; ".join(problems))
    entries = _entries(manifest["files"])
    _complete(root, {*entries, MANIFEST})
    files = {}
    for path, entry in entries.items():
        data = (root / path).read_bytes()
        if len(data) != entry["bytes"] or _sha256(data) != entry["sha256"]:
            raise BundleRefused(f"{path} has changed")
        found = [*forbidden_tokens(path.encode("utf-8")), *forbidden_tokens(data)]
        if found:
            raise BundleRefused(f"{path} holds {found}")
        if HOLDOUT in path and evaluation is not True:
            raise BundleRefused(f"{path} belongs to {HOLDOUT}")
        files[path] = data
    return Bundle(manifest, files)


def check_drop(folder: Path | str, drop: Mapping[str, Any], *, evaluation: bool = False) -> list[Path]:
    """Check a downloaded drop that a bundle names and return its files, or raise ``BundleRefused``."""
    if not splits_allowed([drop["split"]], evaluation):
        raise BundleRefused(f"the split {drop['split']!r} needs the evaluation flag or is unknown")
    root = Path(folder)
    manifest = _pinned(root, drop["manifest"], drop["manifest_sha256"])
    if manifest.get("split") != drop["split"]:
        raise BundleRefused(f"the drop is of the split {manifest.get('split')!r}, and the bundle names {drop['split']!r}")
    entries = _entries(manifest["files"])
    _complete(root, {*entries, drop["manifest"]})
    for path, entry in entries.items():
        with (root / path).open("rb") as file:
            digest = hashlib.sha256()
            while piece := file.read(1 << 20):
                digest.update(piece)
        if (root / path).stat().st_size != entry["bytes"] or digest.hexdigest() != entry["sha256"]:
            raise BundleRefused(f"{path} has changed")
    return [root / path for path in entries]


# -- the reading rules --------------------------------------------------------------------


def micros(text: Any) -> Optional[int]:
    """Return a UTC instant such as ``2026-11-01T07:30:00.000000Z`` in microseconds, or None for anything else."""
    if not isinstance(text, str) or not _UTC.fullmatch(text):
        return None
    try:
        since = datetime.fromisoformat(text[:-1]).replace(tzinfo=timezone.utc) - _EPOCH
    except ValueError:
        return None
    return (since.days * 86_400 + since.seconds) * 1_000_000 + since.microseconds


def visibility(delivered: Optional[int], ingested: Optional[int], cutoff: int) -> str:
    """Return what a reader sees of a record at the cutoff. Only a record that was ingested by then is ``VISIBLE``."""
    if delivered is not None and ingested is not None and delivered <= ingested <= cutoff:
        return VISIBLE
    if delivered is None or delivered > cutoff:
        return NOT_DELIVERED
    return DELIVERED_NOT_INGESTED


def grant_in_force(recorded: int, start: int, end: Optional[int], revoked: Optional[int], cutoff: int) -> bool:
    """True when a grant counts at the cutoff. A grant never counts before the instant at which it was recorded."""
    return recorded <= cutoff and start <= cutoff and (end is None or cutoff < end) and (revoked is None or cutoff < revoked)


def _same(pattern: str, value: str) -> bool:
    return pattern.strip().casefold() in ("*", value.strip().casefold())


def access(grants: Any, person: Any, roles: Any, action: Any, resource: Any, channel: Any, cutoff: Any) -> str:
    """Answer ``ALLOW`` or ``DENY``. Nothing allows by itself, a ``DENY`` wins, and a grant that cannot be read denies everything."""
    at = micros(cutoff)
    asked = (person, action, resource, channel)
    if at is None or not isinstance(grants, list) or not isinstance(roles, list) or not all(isinstance(text, str) and text.strip() == text and text not in ("", "*", UNRESOLVED) for text in (*asked, *roles)):
        return DENY
    allowed = False
    for grant in grants:
        if not isinstance(grant, dict) or grant.get("record_kind") != "ACCESS_GRANT":
            continue  # A Release Authorization and an Operational Permit give no access.
        principal, revocation = grant.get("principal"), grant.get("revocation")
        if set(grant) != _GRANT_KEYS or not isinstance(principal, dict) or not all(isinstance(grant[key], str) for key in ("action", "resource", "channel")) or not isinstance(principal.get("id"), str):
            return DENY
        clocks = [micros(grant["recorded_at_utc"]), micros(grant["valid_from_utc"])]
        end = None if grant["valid_until_utc"] is None else micros(grant["valid_until_utc"])
        revoked = None
        if revocation is not None:
            stops = [micros(revocation.get(key)) for key in ("recorded_at_utc", "effective_at_utc")] if isinstance(revocation, dict) else [None]
            if None in stops:
                return DENY
            revoked = max(stops)  # A revocation counts from the later of the two, so nobody loses access in the past.
        if None in clocks or (end is None and grant["valid_until_utc"] is not None):
            return DENY
        names = [person] if principal.get("kind") == "PERSON" else roles if principal.get("kind") == "ROLE" else None
        if names is None:
            return DENY
        named = principal["id"].strip().casefold() in {name.casefold() for name in names}
        covers = all(_same(grant[key], value) for key, value in (("action", action), ("resource", resource), ("channel", channel)))
        if not named or not covers or not grant_in_force(clocks[0], clocks[1], end, revoked, at):
            continue
        if grant["effect"] != ALLOW:
            return DENY
        allowed = True
    return ALLOW if allowed else DENY


def resolve_tag(assertions: Any, source_system: Any, source_namespace: Any, native_id: Any, at: Any) -> str:
    """Return the canonical name of a native one, or ``UNRESOLVED``. Two meanings, a retired name and a near name give no answer."""
    when = micros(at)
    if when is None or not isinstance(assertions, list):
        return UNRESOLVED
    meanings = set()
    for assertion in assertions:
        if (assertion.get("source_system"), assertion.get("source_namespace"), assertion.get("native_id")) != (source_system, source_namespace, native_id):
            continue
        if assertion.get("status") not in ("ACCEPTED", "CONFLICT"):
            continue
        start, until = micros(assertion.get("valid_from_utc")), assertion.get("valid_to_utc", "")
        end = None if until is None else micros(until)
        if start is None or (end is None and until is not None):
            return UNRESOLVED
        if when < start or (end is not None and when >= end):
            continue
        meaning = assertion.get("canonical_ref")
        if assertion["status"] == "CONFLICT" or not isinstance(meaning, str) or not meaning.strip():
            return UNRESOLVED
        if assertion.get("mapping_relation") in ("ppcb:identifies", "skos:exactMatch"):
            meanings.add(meaning)
    return meanings.pop() if len(meanings) == 1 else UNRESOLVED


def cents(millibbl: Any, cents_per_bbl: Any) -> int | str:
    """Return the price of an exact quantity in whole cents, half to even. A number with a decimal point is ``REFUSED``."""
    if type(millibbl) is not int or type(cents_per_bbl) is not int:
        return REFUSED
    return round(Fraction(millibbl * cents_per_bbl, 1000))


def _sunday(year: int, month: int, number: int) -> int:
    return 1 + (6 - datetime(year, month, 1).weekday()) % 7 + 7 * (number - 1)


def chicago(text: Any) -> list[Any] | str:
    """Return ``[wall time with its offset, fold]`` for a UTC instant from 2007 on. The second 01:00 hour of a November Sunday has fold 1."""
    if micros(text) is None or int(text[:4]) < 2007:
        return REFUSED
    instant = datetime.fromisoformat(text[:-1])
    year = instant.year
    start, end = datetime(year, 3, _sunday(year, 3, 2), 8), datetime(year, 11, _sunday(year, 11, 1), 7)
    hours = 5 if start <= instant < end else 6
    wall = instant - timedelta(hours=hours)
    return [f"{wall.isoformat(timespec='microseconds')}-0{hours}:00", int(end <= instant < end + timedelta(hours=1))]


# -- the shared cases ---------------------------------------------------------------------


def answer(case: Mapping[str, Any]) -> Any:
    """Answer one case of the vectors with the rules above."""
    given = case["given"]
    if case["kind"] == "visibility":
        clocks = [given[name] if given[name] is None else micros(given[name]) for name in ("delivered_at_utc", "ingested_at_utc")]
        cutoff = micros(given["cutoff_utc"])
        if cutoff is None or any(clock is None and given[name] is not None for clock, name in zip(clocks, ("delivered_at_utc", "ingested_at_utc"))):
            return REFUSED
        return visibility(clocks[0], clocks[1], cutoff)
    if case["kind"] == "access":
        return access(given["grants"], given["person"], given["roles"], given["action"], given["resource"], given["channel"], given["cutoff_utc"])
    if case["kind"] == "tag":
        return resolve_tag(given["assertions"], given["source_system"], given["source_namespace"], given["native_id"], given["at_utc"])
    if case["kind"] == "split":
        return ALLOW if splits_allowed(given["splits"], given.get("evaluation", False)) else REFUSED
    if case["kind"] == "cents":
        return cents(given["millibbl"], given["cents_per_bbl"])
    if case["kind"] == "chicago":
        return chicago(given["utc"])
    raise BundleRefused(f"unknown kind of case: {case['kind']!r}")


def vector_problems(vectors: Any, adapter: Callable[[Mapping[str, Any]], Any] = answer) -> list[str]:
    """Ask an adapter every case and return each one that it answers in another way than expected."""
    if not isinstance(vectors, dict) or set(vectors) != {"schema_version", "about", "provenance_class", "cases"} or vectors["schema_version"] != VECTORS_VERSION:
        return ["the vectors have another format"]
    cases = vectors["cases"]
    if not isinstance(cases, list) or not all(isinstance(case, dict) and set(case) == {"id", "kind", "why", "given", "expected"} for case in cases):
        return ["a case lacks one of its keys"]
    problems = [f"no case of the kind {kind}" for kind in CASE_KINDS if kind not in {case["kind"] for case in cases}]
    if len({case["id"] for case in cases}) != len(cases):
        problems.append("two cases have the same id")
    for case in cases:
        try:
            got = adapter(case)
        except Exception as error:  # An adapter that breaks has not answered.
            problems.append(f"{case['id']}: {type(error).__name__}: {error}")
            continue
        if type(got) is not type(case["expected"]) or got != case["expected"]:
            problems.append(f"{case['id']}: {got!r}, and {case['expected']!r} is expected")
    return problems
