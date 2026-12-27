"""Replay the PPC planning supplement only against its complete, authorized issue."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from twin.unit5a_cpm import projection, solve
from twin.unit5a_network_access import read_offline_network

NETWORK_SHA256 = "aa78c2508db1545fe00763a0f69abe2e3cfee2bcbf0ae0126e993930b11fbd0f"


def verified_network(upstream: Path, role: str, cutoff: datetime) -> dict:
    path = upstream / "unit5a-network.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular PPC network file")
    return read_offline_network(path, source=upstream / "unit5a-v2", expected_sha256=NETWORK_SHA256,
                                role=role, cutoff=cutoff)


def matches_issue(schedule: dict, header: dict, rows: dict) -> bool:
    """Both the network and the drawing illustrate one complete dated schedule."""
    # The standalone archive verifier imports verified_network without the HTTP client.
    from twin.observable import HEADER_FIELDS

    if not header or header != {k: schedule[k] for k in HEADER_FIELDS if k in schedule}:
        return False
    if any(rows[k] != schedule[k] for k in ("permits", "logistics_objects", "shift_reviews")):
        return False
    activities = rows["activities"]
    originals = schedule["activities"]
    return len(activities) == len(originals) and all(
        all(k in row and row[k] == v for k, v in original.items())
        for row, original in zip(activities, originals, strict=True)
    )


def project_network(client, month, header, rows, people):
    """An unavailable supplement must never hide an otherwise valid schedule."""
    loader = client._v2_loader
    try:
        if not people or people != loader.people or not matches_issue(loader.schedule, header, rows):
            return None
        activities = rows["activities"]
        upstream = loader.bundle_dir.parent
        stamp, cutoff = client.cutoff(month)
        if client.live:
            # The existing HTTP reader has no network capability. Never use local grants instead.
            read = getattr(client._observable_reader, "read_network", None)
            if not read or not client.ppc_session_token:
                return None
            network = projection(read(path=upstream / "unit5a-network.json", expected_sha256=NETWORK_SHA256,
                                      session_token=client.ppc_session_token, requested_role=client.ppc_role,
                                      as_of_utc=stamp))
        else:
            network = verified_network(upstream, client.ppc_role, cutoff)
        plan = solve(network, loader.schedule)
        if any(a["scheduled_shifts"] != list(plan[a["activity_id"]].load) for a in activities):
            return None
        return network
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
