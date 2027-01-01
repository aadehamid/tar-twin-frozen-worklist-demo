"""Read Unit 5A from a pinned bundle of the PPC world.

PPC can publish a bundle: one folder with a manifest that names every file and its SHA-256. This
module opens it from a local folder, or fetches it from a read-only PPC address with a session token.
Both ways end in the same checks against the digest in data/upstream/world-bundle/lock.json.

Check the publisher's projections against each other. The old workshop archives have no
authority over the values in a newly issued history.

world_bundle_consumer.py is a verbatim copy of the file that PPC gives to its readers. Do not edit
it locally. Use the exact publisher file and its corresponding shared cases.
"""
from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote, urlsplit

from twin import world_bundle_consumer as consumer
from twin.unit5a_history import check_history, check_publications, scoped_roles

UPSTREAM = Path(__file__).resolve().parents[4] / "data" / "upstream"
LOCK_VERSION = "world-bundle-lock/1"
LOCK_KEYS = {"schema_version", "bundle_version", "expected_manifest_sha256", "consumer_sha256", "note"}
DERIVED, SCENARIO_ASSUMPTION = "DERIVED", "SCENARIO_ASSUMPTION"

ECONOMICS = "projections/unit5a/outage_economics.json"
SCHEDULE = "projections/unit5a/schedule.json"
WORKFORCE = "projections/workforce_v2/view_unit5a_tar.json"
EQUIPMENT = "projections/unit5a/equipment_master.json"
OT = "projections/unit5a/ot_operating_windows.json"
ERP = "projections/unit5a/erp.json"
PROJECTIONS = (EQUIPMENT, SCHEDULE, ERP, OT, ECONOMICS, WORKFORCE)
LARGEST_MANIFEST = 16_000_000


class OutageValue(NamedTuple):
    """What one day of Unit 5A outage costs, in whole US cents, and where the figure comes from."""

    cents_per_day: int
    provenance: str


class Unit5A(NamedTuple):
    """The checked Unit 5A slice of one bundle."""

    bundle_version: str
    world_version: str
    outage: OutageValue
    slices: dict[str, Any]
    observable_cutoff: str
    roles: frozenset[str]
    manifest_sha256: str


def _binding(folder: Path, candidate: str | None = None) -> tuple[str, str | None]:
    """Bind the consumer first. Only a local trial can supply its own manifest digest."""
    lock = consumer.read_json((folder / "lock.json").read_bytes())
    if not isinstance(lock, dict) or set(lock) != LOCK_KEYS or lock["schema_version"] != LOCK_VERSION:
        raise consumer.BundleRefused(f"the lockfile is no {LOCK_VERSION}")
    if hashlib.sha256(Path(consumer.__file__).read_bytes()).hexdigest() != lock["consumer_sha256"]:
        raise consumer.BundleRefused("world_bundle_consumer.py is not the copy that the lockfile names")
    if candidate is not None:
        if not isinstance(candidate, str) or not consumer._SHA256.fullmatch(candidate):
            raise consumer.BundleRefused("the candidate needs a manifest SHA-256")
        return candidate, None
    if lock["expected_manifest_sha256"] is None:
        raise consumer.BundleRefused(f"no bundle is pinned: {lock['note']}")
    version = lock["bundle_version"]
    if not isinstance(version, str) or not version.strip():
        raise consumer.BundleRefused("the lockfile needs a bundle version")
    digest = lock["expected_manifest_sha256"]
    if not isinstance(digest, str) or not consumer._SHA256.fullmatch(digest):
        raise consumer.BundleRefused("the lockfile needs a manifest SHA-256")
    return digest, version


def pinned_digest(folder: Path = UPSTREAM / "world-bundle") -> str:
    return _binding(folder)[0]


def workshop_value(scenario: Mapping[str, Any]) -> OutageValue:
    """Return the rounded value that the workshop uses. Without its label nobody may show it."""
    dollars, label = (scenario.get(f"workshop_default_lpo_{key}") for key in ("usd_per_day", "provenance"))
    if type(dollars) is not int or dollars <= 0:
        raise ValueError("the workshop's outage value is no whole number of dollars")
    if label != SCENARIO_ASSUMPTION:
        raise ValueError(f"the workshop's outage value needs the label {SCENARIO_ASSUMPTION}, and it has {label!r}")
    return OutageValue(100 * dollars, label)


def duration_example(cents_per_day: int | None) -> float | None:
    """Return dollars for the workshop's 0.3 day illustration, rounded once to cents."""
    if cents_per_day is None:
        return None
    cents = (abs(cents_per_day) * 3 + 5) // 10
    return (-cents if cents_per_day < 0 else cents) / 100


def _matches_cents(value: Any, cents: int) -> bool:
    return type(value) in (int, float) and Decimal(str(value)) * 100 == cents


def _check_projections(held: dict) -> OutageValue:
    for name, doc in held.items():
        if not isinstance(doc, dict) or (name != WORKFORCE and doc.get("unit_id") != "5A"):
            raise consumer.BundleRefused(f"Expected Unit 5A in {name}")
    if (held[EQUIPMENT].get("facility_id") != "SITE-REF-A"
            or any(held[k].get("site_code") != "SITE-REF-A" for k in (SCHEDULE, ERP, OT))
            or held[SCHEDULE].get("event_id") != "TAR-5A-2028"
            or held[ECONOMICS].get("event_id", "TAR-5A-2028") != "TAR-5A-2028"):
        raise consumer.BundleRefused("Expected the Unit 5A site and turnaround")
    check_history(held[OT], held[EQUIPMENT])
    # Include any extra publication keys outside the required series and points.
    for name, doc in held.items():
        check_publications(doc, name)
    costs = held[ECONOMICS]
    per_day, days = costs.get("lost_margin_cents_per_day"), costs.get("planned_duration_days")
    if type(per_day) is not int or type(days) is not int or days <= 0:
        raise consumer.BundleRefused(f"{ECONOMICS} has no whole cents and days")
    if costs.get("provenance_class") != DERIVED or costs.get("currency") != "USD":
        raise consumer.BundleRefused(f"the lost margin of PPC is a {DERIVED} figure in USD")
    shifts, hours = (held[SCHEDULE].get(key) for key in ("total_shifts", "shift_hours"))
    if shifts is not None or hours is not None:
        if type(shifts) is not int or type(hours) is not int or shifts <= 0 or hours <= 0 or shifts * hours != days * 24:
            raise consumer.BundleRefused("the scheduled shifts disagree with the planned outage duration")
    total = costs.get("planned_lost_margin_cents")
    if type(total) is not int or total != per_day * days:
        raise consumer.BundleRefused("the planned lost margin is not the daily one times the planned days")
    plan = held[SCHEDULE].get("economics")
    if (not isinstance(plan, dict) or type(plan.get("planned_duration_days")) is not int
            or plan["planned_duration_days"] != days or not _matches_cents(plan.get("lp_daily_outage_margin_usd"), per_day)
            or not _matches_cents(plan.get("planned_total_lpo_usd"), total)):
        raise consumer.BundleRefused("the schedule and the economics of the bundle disagree about the lost margin")
    return OutageValue(per_day, DERIVED)


def _observable_entries(manifest: dict) -> dict:
    """Refuse restricted paths before opening a payload locally or asking PPC for it."""
    splits = manifest.get("splits") if isinstance(manifest, dict) else None
    if isinstance(splits, list) and not all(isinstance(split, str) for split in splits):
        raise consumer.BundleRefused("Each split must be a name")
    problems = consumer.manifest_problems(manifest)
    if problems:
        raise consumer.BundleRefused("; ".join(problems))
    entries = consumer._entries(manifest["files"])
    for name in entries:
        if consumer.HOLDOUT in name.casefold() or consumer.forbidden_tokens(name.encode("utf-8")):
            raise consumer.BundleRefused("A restricted file is outside the observable bundle")
    return entries


def open_unit5a(folder: Path, expected_manifest_sha256: str | None = None, *, upstream: Path = UPSTREAM) -> Unit5A:
    """Check a bundle and PPC's shared cases, and return its Unit 5A."""
    return _read_unit5a(folder, *_binding(upstream / "world-bundle", expected_manifest_sha256))


def _read_unit5a(folder: Path, digest: str, version: str | None) -> Unit5A:
    _observable_entries(consumer._pinned(folder, consumer.MANIFEST, digest))
    manifest, files = consumer.open_bundle(folder, digest)
    if version is not None and manifest["bundle_version"] != version:
        raise consumer.BundleRefused("the bundle version disagrees with the lockfile")
    wanted = (*PROJECTIONS, consumer.VECTORS)
    missing = [name for name in wanted if name not in files]
    if missing:
        raise consumer.BundleRefused(f"the bundle has no {missing}")
    vectors = consumer.read_json(files[consumer.VECTORS])
    cases = vectors.get("cases") if isinstance(vectors, dict) else None
    if isinstance(cases, list) and any(not isinstance(case, dict) or not isinstance(case.get("id"), str)
                                       or not isinstance(case.get("kind"), str) for case in cases):
        raise consumer.BundleRefused("Each shared case needs a text ID and kind")
    wrong = consumer.vector_problems(vectors)
    if wrong:
        raise consumer.BundleRefused(f"this reader answers a shared case wrongly: {wrong[:3]}")
    held = {name: consumer.read_json(files[name]) for name in PROJECTIONS}
    outage = _check_projections(held)
    roles = scoped_roles(held[WORKFORCE], manifest["principal_scope"])
    return Unit5A(manifest["bundle_version"], manifest["world_version"], outage, held,
                  manifest["observable_cutoff"], roles, digest)


# -- the live way ---------------------------------------------------------------------------


@contextmanager
def http_reader(address: str, token: str) -> Iterator[Callable[[str, int], bytes]]:
    """Return a function that reads one file of the bundle from PPC. It only ever sends GET."""
    import os
    import ssl
    import httpx  # The offline way needs the standard library alone.

    parts = urlsplit(address)
    if parts.scheme != "https" and (parts.scheme, parts.hostname) != ("http", "127.0.0.1"):
        raise consumer.BundleRefused("the address of a live bundle has to start with https")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise consumer.BundleRefused("the address of a live bundle holds more than a place")
    if not token.strip():
        raise consumer.BundleRefused("a live bundle needs a PPC session")

    def read(name: str, most: int) -> bytes:
        # A redirect is refused, because the token would go to another place.
        found = bytearray()
        try:
            # Share the connection but send only the configured bearer token.
            client.cookies.clear()
            with client.stream("GET", f"{address.rstrip('/')}/{quote(name)}") as response:
                if response.status_code != 200:
                    raise consumer.BundleRefused(f"PPC answers {response.status_code} for {name}")
                for piece in response.iter_bytes():
                    found += piece
                    if len(found) > most:
                        raise consumer.BundleRefused(f"{name} is longer than its {most} bytes")
        except httpx.HTTPError as error:
            raise consumer.BundleRefused(f"PPC does not answer for {name}: {type(error).__name__}") from None
        return bytes(found)

    cafile = os.environ.get("SSL_CERT_FILE") or None
    capath = os.environ.get("SSL_CERT_DIR") or None
    try:
        verify: bool | ssl.SSLContext = (
            ssl.create_default_context(cafile=cafile, capath=capath) if (cafile or capath) else True
        )
    except (OSError, ssl.SSLError):
        raise consumer.BundleRefused("the TLS certificate bundle could not be loaded") from None

    with httpx.Client(headers={"Authorization": f"Bearer {token.strip()}"},
                      follow_redirects=False, timeout=20.0, trust_env=False, verify=verify) as client:
        yield read


def fetch_bundle(read: Callable[[str, int], bytes], expected_manifest_sha256: str, folder: Path) -> None:
    """Fetch every file of the pinned bundle into an empty folder. Nothing is fetched on the word of another manifest."""
    data = read(consumer.MANIFEST, LARGEST_MANIFEST)
    if hashlib.sha256(data).hexdigest() != expected_manifest_sha256:
        raise consumer.BundleRefused("PPC serves another bundle than the pinned one")
    if consumer.forbidden_tokens(data):
        raise consumer.BundleRefused("the manifest holds a forbidden token")
    entries = _observable_entries(consumer.read_json(data))
    (folder / consumer.MANIFEST).write_bytes(data)
    for name, entry in entries.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(read(name, entry["bytes"]))


def open_live_unit5a(address: str, token: str, expected_manifest_sha256: str | None = None, *, upstream: Path = UPSTREAM) -> Unit5A:
    """Fetch the pinned bundle from PPC and open it with the checks of a local one. Nothing stays on this machine."""
    digest, version = _binding(upstream / "world-bundle", expected_manifest_sha256)
    with tempfile.TemporaryDirectory() as folder:
        with http_reader(address, token) as read:
            fetch_bundle(read, digest, Path(folder))
        return _read_unit5a(Path(folder), digest, version)


def from_environment(environment: Mapping[str, str], *, upstream: Path = UPSTREAM) -> tuple[str, Unit5A | None]:
    """Open the bundle that the settings name. A missing source leaves the operating history unknown."""
    folder, address = (environment.get(name, "").strip() for name in ("WORLD_BUNDLE_DIR", "WORLD_BUNDLE_URL"))
    if folder and address:
        raise consumer.BundleRefused("name a folder or an address for the world bundle, not both")
    if (folder or address) and environment.get("PPC_OBSERVABLE_API_URL", "").strip():
        raise consumer.BundleRefused("use a single PPC source for this instance")
    if folder:
        return "pinned", open_unit5a(Path(folder), upstream=upstream)
    if address:
        return "live", open_live_unit5a(address, environment.get("PPC_SESSION_TOKEN", ""), upstream=upstream)
    return "not_established", None
