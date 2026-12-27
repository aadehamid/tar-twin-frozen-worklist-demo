"""Read Unit 5A from a pinned bundle of the PPC world.

PPC can publish a bundle: one folder with a manifest that names every file and its SHA-256. This
module opens it from a local folder, or fetches it from a read-only PPC address with a session token.
Both ways end in the same checks against the digest in data/upstream/world-bundle/lock.json.

There is one Unit 5A. The workshop runs on the frozen copies in unit5a-v1/ and unit5a-v2/, so a
bundle whose equipment, schedule, orders, readings or trade limits differ from them is refused.

world_bundle_consumer.py is a verbatim copy of the file that PPC gives to its readers. Do not edit
it: take a new copy with a new bundle.
"""
from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote, urlsplit

from twin import world_bundle_consumer as consumer

UPSTREAM = Path(__file__).resolve().parents[4] / "data" / "upstream"
LOCK_VERSION = "world-bundle-lock/1"
LOCK_KEYS = {"schema_version", "bundle_version", "expected_manifest_sha256", "consumer_sha256", "note"}
DERIVED, SCENARIO_ASSUMPTION = "DERIVED", "SCENARIO_ASSUMPTION"

ECONOMICS = "projections/unit5a/outage_economics.json"
SCHEDULE = "projections/unit5a/schedule.json"
WORKFORCE = "projections/workforce_v2/view_unit5a_tar.json"
# Each slice of the bundle and the frozen copy that it has to equal.
FROZEN = {
    "projections/unit5a/equipment_master.json": "unit5a-v1/plant/equipment-master.json",
    SCHEDULE: "unit5a-v2/schedule/unit5a-p6-baseline.json",
    "projections/unit5a/erp.json": "unit5a-v2/erp/unit5a-erpnext-projection.json",
    "projections/unit5a/ot_operating_windows.json": "unit5a-v2/ot/unit5a-iow-telemetry-t12-t0.json",
}
PEOPLE, PROCESS_BASIS = "unit5a-v2/people/unit5a-epg-roles.json", "unit5a-v1/plant/process-basis.json"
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


def pinned_digest(folder: Path = UPSTREAM / "world-bundle") -> str:
    """Return the manifest digest of the bundle that this repository has accepted."""
    lock = consumer.read_json((folder / "lock.json").read_bytes())
    if not isinstance(lock, dict) or set(lock) != LOCK_KEYS or lock["schema_version"] != LOCK_VERSION:
        raise consumer.BundleRefused(f"the lockfile is no {LOCK_VERSION}")
    if hashlib.sha256(Path(consumer.__file__).read_bytes()).hexdigest() != lock["consumer_sha256"]:
        raise consumer.BundleRefused("world_bundle_consumer.py is not the copy that the lockfile names")
    if lock["expected_manifest_sha256"] is None:
        raise consumer.BundleRefused(f"no bundle is pinned: {lock['note']}")
    return lock["expected_manifest_sha256"]


def workshop_value(scenario: Mapping[str, Any]) -> OutageValue:
    """Return the rounded value that the workshop uses. Without its label nobody may show it."""
    dollars, label = (scenario.get(f"workshop_default_lpo_{key}") for key in ("usd_per_day", "provenance"))
    if type(dollars) is not int or dollars <= 0:
        raise ValueError("the workshop's outage value is no whole number of dollars")
    if label != SCENARIO_ASSUMPTION:
        raise ValueError(f"the workshop's outage value needs the label {SCENARIO_ASSUMPTION}, and it has {label!r}")
    return OutageValue(100 * dollars, label)


def _frozen(upstream: Path, name: str) -> Any:
    return consumer.read_json((upstream / name).read_bytes())


def unit5a_problems(held: Mapping[str, Any], upstream: Path = UPSTREAM) -> list[str]:
    """Say where the bundle's Unit 5A differs from the frozen one or from itself. An empty list means nowhere."""
    problems = [f"{name} differs from the frozen {copy}" for name, copy in FROZEN.items() if held[name] != _frozen(upstream, copy)]
    people, view = _frozen(upstream, PEOPLE), held[WORKFORCE]
    if not isinstance(view, dict) or view.get("read_only") is not True:
        return [*problems, f"{WORKFORCE} is not marked as read only"]
    if view.get("craft_daily_caps") != people["craft_daily_caps"]:
        problems.append(f"{WORKFORCE} has other trade limits than the frozen {PEOPLE}")
    if [row.get("role") for row in view.get("allowed_roles", [])] != people["allowed_roles"]:
        problems.append(f"{WORKFORCE} has other roles than the frozen {PEOPLE}")
    costs = held[ECONOMICS]
    per_day, days = (costs.get(key) for key in ("lost_margin_cents_per_day", "planned_duration_days")) if isinstance(costs, dict) else (None, None)
    if type(per_day) is not int or type(days) is not int:
        return [*problems, f"{ECONOMICS} has no whole cents and days"]
    if costs.get("provenance_class") != DERIVED or costs.get("currency") != "USD":
        problems.append(f"the lost margin of PPC is a {DERIVED} figure in USD, and {ECONOMICS} says otherwise")
    if costs.get("planned_lost_margin_cents") != per_day * days:
        problems.append("the planned lost margin is not the daily one times the planned days")
    plan = held[SCHEDULE].get("economics", {}) if isinstance(held[SCHEDULE], dict) else {}
    basis = _frozen(upstream, PROCESS_BASIS)["lpo_economics"]
    if round(100 * plan.get("lp_daily_outage_margin_usd", 0)) != per_day or plan.get("planned_duration_days") != days:
        problems.append("the schedule and the economics of the bundle disagree about the lost margin")
    if per_day // 100 != basis["ppc_lp_lpo_usd_per_day"]:
        problems.append(f"the lost margin differs from the frozen {PROCESS_BASIS}")
    return problems


def open_unit5a(folder: Path, expected_manifest_sha256: str | None = None, *, upstream: Path = UPSTREAM) -> Unit5A:
    """Check a bundle and PPC's shared cases, and return its Unit 5A."""
    digest = pinned_digest(upstream / "world-bundle") if expected_manifest_sha256 is None else expected_manifest_sha256
    manifest, files = consumer.open_bundle(folder, digest)
    wanted = (*FROZEN, ECONOMICS, WORKFORCE, consumer.VECTORS)
    missing = [name for name in wanted if name not in files]
    if missing:
        raise consumer.BundleRefused(f"the bundle has no {missing}")
    wrong = consumer.vector_problems(consumer.read_json(files[consumer.VECTORS]))
    if wrong:
        raise consumer.BundleRefused(f"this reader answers a shared case wrongly: {wrong[:3]}")
    held = {name: consumer.read_json(files[name]) for name in wanted[:-1]}
    problems = unit5a_problems(held, upstream)
    if problems:
        raise consumer.BundleRefused(f"the bundle tells of another Unit 5A: {problems[:3]}")
    outage = OutageValue(held[ECONOMICS]["lost_margin_cents_per_day"], DERIVED)
    return Unit5A(manifest["bundle_version"], manifest["world_version"], outage, held)


# -- the live way ---------------------------------------------------------------------------


def http_reader(address: str, token: str) -> Callable[[str, int], bytes]:
    """Return a function that reads one file of the bundle from PPC. It only ever sends GET."""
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
            with httpx.stream("GET", f"{address.rstrip('/')}/{quote(name)}", headers={"Authorization": f"Bearer {token.strip()}"},
                              follow_redirects=False, timeout=20.0) as response:
                if response.status_code != 200:
                    raise consumer.BundleRefused(f"PPC answers {response.status_code} for {name}")
                for piece in response.iter_bytes():
                    found += piece
                    if len(found) > most:
                        raise consumer.BundleRefused(f"{name} is longer than its {most} bytes")
        except httpx.HTTPError as error:
            raise consumer.BundleRefused(f"PPC does not answer for {name}: {type(error).__name__}") from None
        return bytes(found)

    return read


def fetch_bundle(read: Callable[[str, int], bytes], expected_manifest_sha256: str, folder: Path) -> None:
    """Fetch every file of the pinned bundle into an empty folder. Nothing is fetched on the word of another manifest."""
    data = read(consumer.MANIFEST, LARGEST_MANIFEST)
    if hashlib.sha256(data).hexdigest() != expected_manifest_sha256:
        raise consumer.BundleRefused("PPC serves another bundle than the pinned one")
    manifest = consumer.read_json(data)
    problems = consumer.manifest_problems(manifest)
    if problems:
        raise consumer.BundleRefused("; ".join(problems))
    (folder / consumer.MANIFEST).write_bytes(data)
    for name, entry in consumer._entries(manifest["files"]).items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(read(name, entry["bytes"]))


def open_live_unit5a(address: str, token: str, expected_manifest_sha256: str | None = None, *, upstream: Path = UPSTREAM) -> Unit5A:
    """Fetch the pinned bundle from PPC and open it with the checks of a local one. Nothing stays on this machine."""
    digest = pinned_digest(upstream / "world-bundle") if expected_manifest_sha256 is None else expected_manifest_sha256
    with tempfile.TemporaryDirectory() as folder:
        fetch_bundle(http_reader(address, token), digest, Path(folder))
        return open_unit5a(Path(folder), digest, upstream=upstream)


def from_environment(environment: Mapping[str, str], *, upstream: Path = UPSTREAM) -> tuple[str, Unit5A | None]:
    """Open the bundle that the settings name. Without one the Twin runs on the frozen copies alone."""
    folder, address = (environment.get(name, "").strip() for name in ("WORLD_BUNDLE_DIR", "WORLD_BUNDLE_URL"))
    if folder and address:
        raise consumer.BundleRefused("name a folder or an address for the world bundle, not both")
    if folder:
        return "pinned", open_unit5a(Path(folder), upstream=upstream)
    if address:
        return "live", open_live_unit5a(address, environment.get("PPC_SESSION_TOKEN", ""), upstream=upstream)
    return "frozen", None
