"""Scoped native Relate graph over all 21 Unit 5A tables and validated read-only Cypher route (D25 PR 5)."""
from __future__ import annotations

import atexit
from collections import OrderedDict
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from threading import Lock
from typing import Any

from twin.analyst_query import InvalidRead, Result, name as display_name, show as format_value
from twin.analyst_sources import FIELDS
from twin.explorer import validate_readonly_cypher
from twin.observable import EvidenceUnavailable

TABLE_TO_LABEL: dict[str, str] = {
    "work": "Work",
    "activities": "Activity",
    "labor": "Labor",
    "trades": "Trade",
    "equipment": "Equipment",
    "connections": "Connection",
    "relief": "Relief",
    "setups": "Setup",
    "repairs": "Repair",
    "orders": "Order",
    "history": "History",
    "signals": "Signal",
    "risk": "Risk",
    "permits": "Permit",
    "logistics": "Logistics",
    "conflicts": "Conflict",
    "reviews": "Review",
    "loading": "Loading",
    "coverage": "Coverage",
    "overload": "Overload",
    "handback": "Handback",
}

CYPHER_NODE_LABELS: frozenset[str] = frozenset(TABLE_TO_LABEL.values())

# Note: intentionally NO (:Permit)-[:FOR_WORK]->(:Work) edge. Permits link to activities, not work requests.
CYPHER_REL_TYPES: frozenset[str] = frozenset({
    "ON_EQUIPMENT",
    "HAS_REPAIR",
    "FOR_EQUIPMENT",
    "FOR_ACTIVITY",
    "FOR_PERMIT",
    "FOR_REQUEST",
    "OF_TRADE",
    "PROTECTS",
    "CONNECTED_TO",
    "COVERS",
})

CYPHER_ALL_PROPS: frozenset[str] = frozenset(
    col for cols in FIELDS.values() for col in cols.split()
) | frozenset({"direction", "line", "sheet"})

_STRING_LIT_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_SUBQUERY_RE = re.compile(r"\b(?:EXISTS|COUNT|COLLECT)\s*\{", re.I)
_NODE_PATTERN_RE = re.compile(r"\([^()]*\)")
_REL_PATTERN_RE = re.compile(r"\[[^\[\]]*\]")
_LABEL_TOKEN_RE = re.compile(r":([A-Za-z_][A-Za-z0-9_]*)")
_PROP_ACCESS_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\.([A-Za-z_][A-Za-z0-9_]*)\b")
_MAP_KEY_RE = re.compile(r"\{[^{}]*\}")
_MAP_PAIR_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*:")
_VARLEN_RE = re.compile(r"\*(?:(\d+)?(?:\.\.(\d+)?)?)?")

MAX_VARLEN_HOPS = 3

_LOAD_STATEMENTS: list[str] = [
    f"UNWIND $payload.{tbl} AS row CREATE (n:{lbl}) SET n = row;"
    for tbl, lbl in TABLE_TO_LABEL.items()
] + [
    "UNWIND $payload.work_on_eq AS e MATCH (w:Work {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (w)-[:ON_EQUIPMENT]->(eq);",
    "UNWIND $payload.work_has_repair AS e MATCH (w:Work {id: e.src}), (r:Repair {id: e.dst}) MERGE (w)-[:HAS_REPAIR]->(r);",
    "UNWIND $payload.repair_on_eq AS e MATCH (r:Repair {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (r)-[:ON_EQUIPMENT]->(eq);",
    "UNWIND $payload.order_for_eq AS e MATCH (o:Order {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (o)-[:FOR_EQUIPMENT]->(eq);",
    "UNWIND $payload.act_on_eq AS e MATCH (a:Activity {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (a)-[:ON_EQUIPMENT]->(eq);",
    "UNWIND $payload.permit_for_act AS e MATCH (p:Permit {id: e.src}), (a:Activity {id: e.dst}) MERGE (p)-[:FOR_ACTIVITY]->(a);",
    "UNWIND $payload.permit_on_eq AS e MATCH (p:Permit {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (p)-[:ON_EQUIPMENT]->(eq);",
    "UNWIND $payload.rev_for_act AS e MATCH (rv:Review {id: e.src}), (a:Activity {id: e.dst}) MERGE (rv)-[:FOR_ACTIVITY]->(a);",
    "UNWIND $payload.rev_for_permit AS e MATCH (rv:Review {id: e.src}), (p:Permit {id: e.dst}) MERGE (rv)-[:FOR_PERMIT]->(p);",
    "UNWIND $payload.sig_on_eq AS e MATCH (s:Signal {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (s)-[:ON_EQUIPMENT]->(eq);",
    "UNWIND $payload.risk_on_eq AS e MATCH (rk:Risk {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (rk)-[:ON_EQUIPMENT]->(eq);",
    "UNWIND $payload.hist_on_eq AS e MATCH (h:History {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (h)-[:ON_EQUIPMENT]->(eq);",
    "UNWIND $payload.relief_protects AS e MATCH (rl:Relief {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (rl)-[:PROTECTS]->(eq);",
    "UNWIND $payload.eq_connected AS e MATCH (a:Equipment {tag: e.src}), (b:Equipment {tag: e.dst}) MERGE (a)-[:CONNECTED_TO {direction: e.direction, line: e.line, sheet: e.sheet}]->(b);",
    "UNWIND $payload.setup_for_eq AS e MATCH (st:Setup {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (st)-[:FOR_EQUIPMENT]->(eq);",
    "UNWIND $payload.setup_for_req AS e MATCH (st:Setup {id: e.src}), (w:Work {id: e.dst}) MERGE (st)-[:FOR_REQUEST]->(w);",
    "UNWIND $payload.labor_for_req AS e MATCH (lb:Labor {id: e.src}), (w:Work {id: e.dst}) MERGE (lb)-[:FOR_REQUEST]->(w);",
    "UNWIND $payload.labor_of_trade AS e MATCH (lb:Labor {id: e.src}), (t:Trade {trade: e.dst}) MERGE (lb)-[:OF_TRADE]->(t);",
    "UNWIND $payload.cov_for_act AS e MATCH (c:Coverage {id: e.src}), (a:Activity {id: e.dst}) MERGE (c)-[:FOR_ACTIVITY]->(a);",
    "UNWIND $payload.hb_covers AS e MATCH (hb:Handback {id: e.src}), (eq:Equipment {tag: e.dst}) MERGE (hb)-[:COVERS]->(eq);",
]
LOAD_ALL_CYPHER = "\n".join(_LOAD_STATEMENTS)


def _relate_bin() -> str:
    found = shutil.which("relate")
    if not found:
        raise RuntimeError("relate CLI is not installed on PATH")
    return found


def validate_turnaround_cypher(raw: str) -> str:
    """Validate a read-only openCypher query against explorer rules and fixed Unit 5A schema."""
    try:
        normalized = validate_readonly_cypher(raw)
    except ValueError as exc:
        raise InvalidRead(str(exc)) from exc

    skeleton = _STRING_LIT_RE.sub(" '' ", normalized)

    if _SUBQUERY_RE.search(skeleton):
        raise InvalidRead("Subquery expressions (EXISTS/COUNT/COLLECT {}) are not allowed.")

    # Validate node labels inside (...)
    for node_chunk in _NODE_PATTERN_RE.findall(skeleton):
        # Strip inline map literals before checking labels so {:} inside maps never confuses label scan
        no_maps = _MAP_KEY_RE.sub(" ", node_chunk)
        for lbl in _LABEL_TOKEN_RE.findall(no_maps):
            if lbl not in CYPHER_NODE_LABELS:
                raise InvalidRead(f"Unknown Cypher node label: {lbl}")

    # Validate relationship types and variable-length bounds inside [...]
    for rel_chunk in _REL_PATTERN_RE.findall(skeleton):
        no_maps = _MAP_KEY_RE.sub(" ", rel_chunk)
        for rel_spec in re.findall(r":([A-Za-z_][A-Za-z0-9_|]*)", no_maps):
            for rtype in rel_spec.split("|"):
                if rtype not in CYPHER_REL_TYPES:
                    raise InvalidRead(f"Unknown Cypher relationship type: {rtype}")
        if "*" in no_maps:
            m = _VARLEN_RE.search(no_maps)
            if not m:
                raise InvalidRead("Invalid variable-length relationship pattern.")
            low_s, high_s = m.group(1), m.group(2)
            if ".." in no_maps:
                if not high_s:
                    raise InvalidRead("Unbounded variable-length paths are not allowed.")
                low = int(low_s) if low_s else 1
                high = int(high_s)
                if low < 1 or high > MAX_VARLEN_HOPS or low > high:
                    raise InvalidRead(f"Variable-length path hops must be between 1 and {MAX_VARLEN_HOPS}.")
            else:
                if not low_s or int(low_s) < 1 or int(low_s) > MAX_VARLEN_HOPS:
                    raise InvalidRead(f"Variable-length path hops must be between 1 and {MAX_VARLEN_HOPS}.")

    # Validate property accesses (var.prop) and inline map property keys ({prop: ...})
    for prop in _PROP_ACCESS_RE.findall(skeleton):
        if prop not in CYPHER_ALL_PROPS:
            raise InvalidRead(f"Unknown Cypher property: {prop}")
    for m_chunk in _MAP_KEY_RE.findall(skeleton):
        for prop in _MAP_PAIR_RE.findall(m_chunk):
            if prop not in CYPHER_ALL_PROPS:
                raise InvalidRead(f"Unknown Cypher filter property: {prop}")

    return normalized


def _safe_rows(evidence: Any, table: str) -> list[dict[str, Any]]:
    try:
        ds = evidence.dataset(table)
        if table == "work":
            evidence.attach_repairs(ds)
        return [dict(r) for r in ds.rows]
    except EvidenceUnavailable:
        return []


def _sanitize_row(row: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for k, v in row.items():
        if v is None:
            continue
        if isinstance(v, (bool, int, float, str)):
            clean[k] = v
        elif isinstance(v, list):
            clean[k] = [x for x in v if isinstance(x, (bool, int, float, str))]
        else:
            clean[k] = str(v)
    return clean


def build_graph_payload(evidence: Any) -> dict[str, list[dict[str, Any]]]:
    """Extract all 21 authorized, date/role-scoped tables and typed relationships."""
    payload: dict[str, list[dict[str, Any]]] = {}
    raw_tables: dict[str, list[dict[str, Any]]] = {}
    for tbl in TABLE_TO_LABEL:
        rows = _safe_rows(evidence, tbl)
        raw_tables[tbl] = rows
        payload[tbl] = [_sanitize_row(r) for r in rows]

    eq_tags = {r["tag"] for r in raw_tables["equipment"] if r.get("tag")}
    work_ids = {r["id"] for r in raw_tables["work"] if r.get("id")}
    act_ids = {r["id"] for r in raw_tables["activities"] if r.get("id")}
    permit_ids = {r["id"] for r in raw_tables["permits"] if r.get("id")}
    trade_names = {r["trade"] for r in raw_tables["trades"] if r.get("trade")}

    def _as_list(val: Any) -> list[str]:
        if isinstance(val, list):
            return [str(x) for x in val if x]
        return [str(val)] if val else []

    payload["work_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]}
        for r in raw_tables["work"]
        if r.get("tag") in eq_tags
    ]
    payload["work_has_repair"] = [
        {"src": r["request"], "dst": r["id"]}
        for r in raw_tables["repairs"]
        if r.get("request") in work_ids
    ]
    payload["repair_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]}
        for r in raw_tables["repairs"]
        if r.get("tag") in eq_tags
    ]
    payload["order_for_eq"] = [
        {"src": r["id"], "dst": r["tag"]}
        for r in raw_tables["orders"]
        if r.get("tag") in eq_tags
    ]
    payload["act_on_eq"] = [
        {"src": r["id"], "dst": t}
        for r in raw_tables["activities"]
        for t in _as_list(r.get("tag"))
        if t in eq_tags
    ]
    payload["permit_for_act"] = [
        {"src": r["id"], "dst": a}
        for r in raw_tables["permits"]
        for a in _as_list(r.get("activity"))
        if a in act_ids
    ]
    payload["permit_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]}
        for r in raw_tables["permits"]
        if r.get("tag") in eq_tags
    ]
    payload["rev_for_act"] = [
        {"src": r["id"], "dst": r["activity"]}
        for r in raw_tables["reviews"]
        if r.get("activity") in act_ids
    ]
    payload["rev_for_permit"] = [
        {"src": r["id"], "dst": r["permit"]}
        for r in raw_tables["reviews"]
        if r.get("permit") in permit_ids
    ]
    payload["sig_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]}
        for r in raw_tables["signals"]
        if r.get("tag") in eq_tags
    ]
    payload["risk_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]}
        for r in raw_tables["risk"]
        if r.get("tag") in eq_tags
    ]
    payload["hist_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]}
        for r in raw_tables["history"]
        if r.get("tag") in eq_tags
    ]
    payload["relief_protects"] = [
        {"src": r["id"], "dst": r["tag"]}
        for r in raw_tables["relief"]
        if r.get("tag") in eq_tags
    ]
    payload["eq_connected"] = [
        {
            "src": r["origin"],
            "dst": r["tag"],
            "direction": r.get("direction", ""),
            "line": r.get("line", ""),
            "sheet": r.get("sheet", ""),
        }
        for r in raw_tables["connections"]
        if r.get("origin") in eq_tags and r.get("tag") in eq_tags
    ]
    payload["setup_for_eq"] = [
        {"src": r["id"], "dst": t}
        for r in raw_tables["setups"]
        for t in _as_list(r.get("tag"))
        if t in eq_tags
    ]
    payload["setup_for_req"] = [
        {"src": r["id"], "dst": req}
        for r in raw_tables["setups"]
        for req in _as_list(r.get("request"))
        if req in work_ids
    ]
    payload["labor_for_req"] = [
        {"src": r["id"], "dst": r["request"]}
        for r in raw_tables["labor"]
        if r.get("request") in work_ids
    ]
    payload["labor_of_trade"] = [
        {"src": r["id"], "dst": r["trade"]}
        for r in raw_tables["labor"]
        if r.get("trade") in trade_names
    ]
    payload["cov_for_act"] = [
        {"src": r["id"], "dst": r["activity"]}
        for r in raw_tables["coverage"]
        if r.get("activity") in act_ids
    ]
    payload["hb_covers"] = [
        {"src": r["id"], "dst": t}
        for r in raw_tables["handback"]
        for t in _as_list(r.get("tag"))
        if t in eq_tags
    ]
    return payload


def _relate_env() -> dict[str, str]:
    env = dict(os.environ)
    env["RELATE_TELEMETRY"] = "0"
    return env


def _parse_jsonl(stdout: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if isinstance(obj, dict) and not ("rows" in obj and "elapsedMs" in obj and len(obj) <= 3):
            rows.append(obj)
    return rows


class CypherGraphCache:
    """Private LRU cache of role/date/epoch-scoped native Relate directories."""

    def __init__(self, max_entries: int = 8) -> None:
        self._lock = Lock()
        self._max_entries = max(1, max_entries)
        self._root = Path(tempfile.mkdtemp(prefix="twin-cypher-"))
        self._entries: OrderedDict[tuple[Any, ...], Path] = OrderedDict()
        self._counter = 0

    def get_or_build(self, evidence: Any, *, cache_key: tuple[Any, ...]) -> Path:
        with self._lock:
            existing = self._entries.get(cache_key)
            if existing is not None and existing.exists():
                self._entries.move_to_end(cache_key)
                return existing
            self._counter += 1
            slot = self._root / f"g{self._counter}"
            slot.mkdir(parents=True, exist_ok=True)

        # Build outside the lock to keep concurrent reads non-blocking, then register.
        payload = build_graph_payload(evidence)
        payload_file = slot / "payload.json"
        payload_file.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        db_path = slot / "turnaround.relate"
        cmd = [
            _relate_bin(), "query",
            "--database", str(db_path),
            "--mode", "jsonl",
            "--max-rows", "0",
            "--no-agent-mode",
            "--fetch-params", f"payload={payload_file}",
        ]
        res = subprocess.run(
            cmd, input=LOAD_ALL_CYPHER, capture_output=True, text=True,
            check=False, timeout=20, env=_relate_env(),
        )
        payload_file.unlink(missing_ok=True)
        if res.returncode != 0:
            shutil.rmtree(slot, ignore_errors=True)
            raise RuntimeError(f"Relate seed failed (exit {res.returncode}): {res.stderr.strip()}")

        with self._lock:
            self._entries[cache_key] = db_path
            while len(self._entries) > self._max_entries:
                _, evicted = self._entries.popitem(last=False)
                shutil.rmtree(evicted.parent, ignore_errors=True)
        return db_path

    def execute_raw_readonly(self, db_path: Path, cypher: str) -> list[dict[str, Any]]:
        """Execute a Cypher string against a seeded Relate DB in strict --read-only mode."""
        cmd = [
            _relate_bin(), "query",
            "--database", str(db_path),
            "--read-only",
            "--timeout", "5s",
            "--max-rows", "100",
            "--logical-graph-size-limit", "64mb",
            "--mode", "jsonl",
            "--no-agent-mode",
        ]
        res = subprocess.run(
            cmd, input=cypher, capture_output=True, text=True,
            check=False, timeout=8, env=_relate_env(),
        )
        if res.returncode != 0:
            raise RuntimeError(f"Relate read-only query failed (exit {res.returncode}): {res.stderr.strip()}")
        return _parse_jsonl(res.stdout)

    def close(self) -> None:
        with self._lock:
            self._entries.clear()
        shutil.rmtree(self._root, ignore_errors=True)


_DEFAULT_CACHE: CypherGraphCache | None = None
_CACHE_LOCK = Lock()


def default_cypher_cache() -> CypherGraphCache:
    global _DEFAULT_CACHE
    with _CACHE_LOCK:
        if _DEFAULT_CACHE is None:
            _DEFAULT_CACHE = CypherGraphCache(max_entries=8)
            atexit.register(_DEFAULT_CACHE.close)
        return _DEFAULT_CACHE


def render_cypher_reading(validated_cypher: str, row_count: int) -> str:
    """Produce a short, deterministic plain-language description of a validated Cypher query."""
    labels = sorted(set(
        lbl
        for chunk in _NODE_PATTERN_RE.findall(_STRING_LIT_RE.sub(" '' ", validated_cypher))
        for lbl in _LABEL_TOKEN_RE.findall(_MAP_KEY_RE.sub(" ", chunk))
        if lbl in CYPHER_NODE_LABELS
    ))
    scope = ", ".join(labels) if labels else "turnaround graph"
    return f"Read-only cross-table graph query over {scope} ({row_count} returned rows)."


def run_cypher(
    evidence: Any,
    raw_cypher: str,
    *,
    cache: CypherGraphCache | None = None,
    cache_key: tuple[Any, ...] | None = None,
) -> tuple[str, list[dict[str, Any]], str]:
    """Validate and run a read-only Cypher query against the scoped Relate graph."""
    validated = validate_turnaround_cypher(raw_cypher)
    mgr = cache or default_cypher_cache()
    key = cache_key or (
        evidence.q.exercise_id,
        evidence.q.as_of_month,
        evidence.state.erp_client.ppc_role,
        evidence.state.schedule_client.ppc_role,
        evidence.state.ot_client.ppc_role,
        evidence.snapshot.get("epoch", 0),
    )
    db_path = mgr.get_or_build(evidence, cache_key=key)
    rows = mgr.execute_raw_readonly(db_path, validated)
    reading = render_cypher_reading(validated, len(rows))
    return validated, rows, reading


def _format_cell(key: str, val: Any) -> str:
    if val is None:
        return "None"
    low = key.lower()
    if isinstance(val, bool):
        return "yes" if val else "no"
    if isinstance(val, (int, float)):
        if "cost" in low or "usd" in low or "spend" in low or "savings" in low:
            return format_value(val, "cost")
        if abs(val - round(val)) < 1e-6:
            return f"{int(round(val)):,}"
        return f"{val:,.2f}"
    if isinstance(val, list):
        return ", ".join(str(x) for x in val)
    return str(val)


def render_cypher_result(result: Result, validated_cypher: str, rows: list[dict[str, Any]]) -> None:
    """Populate a Result object with formatted table rows, record IDs, and a summary fact."""
    source_tag = "Unit 5A Turnaround Graph (read-only)"
    if not rows:
        result.fact("No matching records in the issued turnaround graph.", source_tag)
        result.tables.append({
            "title": "Cross-table graph query",
            "basis": "0 matching rows",
            "source": source_tag,
            "columns": [],
            "rows": [],
            "records": [],
        })
        result.warn("Planning evidence only. Read-only graph query over authorized issued tables.")
        return

    keys = list(rows[0].keys())
    columns = [display_name(k) for k in keys]
    formatted_rows = [[_format_cell(k, row.get(k)) for k in keys] for row in rows]
    id_col = next(
        (k for k in keys if any(tok in k.lower() for tok in ("id", "tag", "request", "activity", "order", "permit", "repair", "envelope"))),
        keys[0],
    )
    records = [str(row.get(id_col, "")) for row in rows if row.get(id_col) is not None]
    preview = " · ".join(formatted_rows[0][:4])
    result.fact(f"{len(rows)} matching rows. {preview}.", source_tag)
    result.tables.append({
        "title": "Cross-table graph query",
        "basis": render_cypher_reading(validated_cypher, len(rows)),
        "source": source_tag,
        "columns": columns,
        "rows": formatted_rows,
        "records": records,
    })
    result.warn("Planning evidence only. Read-only graph query over authorized issued tables.")


def cypher_schema_prompt() -> str:
    """Compact static openCypher graph schema for the live planner prompt (zero row data)."""
    lines = ["Unit 5A Read-Only openCypher Graph Schema (21 node labels):"]
    for tbl, lbl in sorted(TABLE_TO_LABEL.items()):
        lines.append(f"- :{lbl} ({FIELDS[tbl]})")
    lines.append(
        "Relationships: (:Work)-[:ON_EQUIPMENT]->(:Equipment), (:Work)-[:HAS_REPAIR]->(:Repair), "
        "(:Repair)-[:ON_EQUIPMENT]->(:Equipment), (:Order)-[:FOR_EQUIPMENT]->(:Equipment), "
        "(:Activity)-[:ON_EQUIPMENT]->(:Equipment), (:Permit)-[:FOR_ACTIVITY]->(:Activity), "
        "(:Permit)-[:ON_EQUIPMENT]->(:Equipment), (:Review)-[:FOR_ACTIVITY]->(:Activity), "
        "(:Review)-[:FOR_PERMIT]->(:Permit), (:Signal)-[:ON_EQUIPMENT]->(:Equipment), "
        "(:Risk)-[:ON_EQUIPMENT]->(:Equipment), (:History)-[:ON_EQUIPMENT]->(:Equipment), "
        "(:Relief)-[:PROTECTS]->(:Equipment), (:Equipment)-[:CONNECTED_TO {direction, line, sheet}]->(:Equipment), "
        "(:Setup)-[:FOR_EQUIPMENT]->(:Equipment), (:Setup)-[:FOR_REQUEST]->(:Work), "
        "(:Labor)-[:FOR_REQUEST]->(:Work), (:Labor)-[:OF_TRADE]->(:Trade), "
        "(:Coverage)-[:FOR_ACTIVITY]->(:Activity), (:Handback)-[:COVERS]->(:Equipment)."
    )
    lines.append(
        "Cypher rules: MATCH/OPTIONAL MATCH ... RETURN only; native booleans (true/false); "
        "always include LIMIT <= 100; no EXISTS/COUNT/COLLECT subqueries; max 3 hops on variable-length paths; "
        "never join Permit directly to Work (permits link to activities)."
    )
    return "\n".join(lines)
