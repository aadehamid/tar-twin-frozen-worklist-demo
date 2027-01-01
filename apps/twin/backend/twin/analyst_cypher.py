"""Scoped native Relate graph over all 21 Unit 5A tables and validated read-only Cypher route (D25 PR 5)."""
from __future__ import annotations

import atexit
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from threading import Event, Lock
from typing import Any

from twin.analyst_guards import HardGuardError, domain_impossibility_guard
from twin.analyst_query import InvalidRead, Result, name as display_name, show as format_value
from twin.analyst_sources import FIELDS
from twin.explorer import validate_readonly_cypher
from twin.observable import EvidenceUnavailable
from twin.planning_subject import (
    INSTRUMENT, SELECTED_ENVELOPE, SELECTED_SHEET, enforce_cypher_plant_context,
)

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

# Intentionally NO (:Permit)-[:FOR_WORK]->(:Work) edge: permits link to activities, not work requests.
REL_IMPLIES_LABELS: dict[str, frozenset[str]] = {
    "ON_EQUIPMENT": frozenset({"Equipment", "Work", "Repair", "Activity", "Permit", "Signal", "Risk", "History"}),
    "HAS_REPAIR": frozenset({"Work", "Repair"}),
    "FOR_EQUIPMENT": frozenset({"Equipment", "Order", "Setup"}),
    "FOR_ACTIVITY": frozenset({"Activity", "Permit", "Review", "Coverage"}),
    "FOR_PERMIT": frozenset({"Review", "Permit"}),
    "FOR_REQUEST": frozenset({"Work", "Setup", "Labor"}),
    "OF_TRADE": frozenset({"Labor", "Trade"}),
    "PROTECTS": frozenset({"Relief", "Equipment"}),
    "CONNECTED_TO": frozenset({"Equipment"}),
    "COVERS": frozenset({"Handback", "Equipment"}),
}
CYPHER_REL_TYPES: frozenset[str] = frozenset(REL_IMPLIES_LABELS)

CYPHER_ALL_PROPS: frozenset[str] = frozenset(
    col for cols in FIELDS.values() for col in cols.split()
) | frozenset({"direction", "line", "sheet"})

_REPAIR_PROPS: frozenset[str] = frozenset({"has_repair", "open_repair", "closed_repair"})

_STRING_LIT_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_SUBQUERY_OR_CASE_RE = re.compile(r"\b(?:EXISTS|COUNT|COLLECT)\s*\{|\bCASE\b", re.I)
_REL_PATTERN_RE = re.compile(r"<?-\[([^\[\]]*)\]->?")
_UNLABELED_REL_RE = re.compile(r"<--|-->|\)\s*--\s*\(")
_COLON_TOKEN_RE = re.compile(r":([A-Za-z_][A-Za-z0-9_]*)")
_PROP_ACCESS_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\.([A-Za-z_][A-Za-z0-9_]*)\b")
_MAP_PAIR_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*:")
_VARLEN_RE = re.compile(r"\*(?:(\d+)?(?:\.\.(\d+)?)?)?")
_PARAM_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,31}$")
_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|\[|\]|\(|\)|\{|\}|<->|-->|<--|--|->|<-|[:.,|+*=/<>!-]")

_ENTITY_ID_LIT_RE = re.compile(
    r"\b(?:WR-5A-\d+|ACT-5A-\d+|ACT-2025-\d+|PO-REF-A-[\d-]+|PTW-5A-\d+|"
    r"LOTO-5A-\w+|TR-510-\d+|ENV-510-\d+|510-PID-\d+|SIMOPS-(?:5A-)?\d+|IOW-5A-[\w-]+|"
    r"PSV-\d+[A-Z]?|[A-Z]{1,2}-\d{4}[A-Z]?)\b",
    re.I,
)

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


def _strip_brace_maps(skeleton: str) -> tuple[str, list[str]]:
    """Extract balanced {...} map literals and return (text_without_maps, map_bodies)."""
    out: list[str] = []
    maps: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in skeleton:
        if ch == "{":
            if depth == 0:
                buf = []
                out.append(" ")
            else:
                buf.append(ch)
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0:
                    maps.append("".join(buf))
                else:
                    buf.append(ch)
            else:
                out.append(ch)
        else:
            if depth > 0:
                buf.append(ch)
            else:
                out.append(ch)
    return "".join(out), maps


def _check_tokens_and_brackets(skeleton: str) -> None:
    """Reject bracket property lookups (e['x'], (e)['x'], properties(e)['x']) and list/pattern comprehensions,
    while permitting standard list literals such as `WHERE w.area IN ['510-C', '510-D']` and `-[:REL]->`.
    """
    tokens = _TOKEN_RE.findall(skeleton)
    for i, tok in enumerate(tokens):
        if tok == "[":
            prev = tokens[i - 1] if i > 0 else ""
            # Relationship brackets follow '-' or '<-'
            if prev in {"-", "<-"}:
                continue
            # List literal after IN, =, !=, (, , is allowed (unless it contains '|' comprehension!)
            if prev.upper() == "IN" or prev in {"=", "!=", "(", ",", "["}:
                # Scan to matching ']' and reject '|' (list/pattern comprehension)
                depth = 1
                j = i + 1
                while j < len(tokens) and depth > 0:
                    if tokens[j] == "[":
                        depth += 1
                    elif tokens[j] == "]":
                        depth -= 1
                    elif tokens[j] == "|" and depth == 1:
                        raise InvalidRead("List or pattern comprehensions ([... | ...]) are not allowed.")
                    j += 1
                continue
            # Anything else before '[' (identifier, ')', ']') is a dynamic bracket lookup
            raise InvalidRead("Dynamic bracket property lookup (var[...]) is not allowed.")


_MATCH_CLAUSE_RE = re.compile(
    r"\b(?:OPTIONAL\s+)?MATCH\s+(.*?)(?=\b(?:WHERE|WITH|RETURN|OPTIONAL\s+MATCH|MATCH|ORDER\s+BY|SKIP|LIMIT)\b|$)",
    re.I,
)


def _check_match_node_labels(no_maps: str) -> tuple[set[str], dict[str, set[str]]]:
    """Require every node pattern in MATCH / OPTIONAL MATCH clauses to carry an explicit allowed label
    (no GQL label expressions |/&/!), and return (found_labels, var_to_labels).
    """
    found_labels: set[str] = set()
    var_labels: dict[str, set[str]] = {}
    for m in _MATCH_CLAUSE_RE.finditer(no_maps):
        body = m.group(1)
        if _UNLABELED_REL_RE.search(body):
            raise InvalidRead("Unlabeled relationship patterns (-->, <--, --) are not allowed.")
        depth = 0
        start = -1
        for idx, ch in enumerate(body):
            if ch == "(":
                if depth == 0:
                    start = idx + 1
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and start >= 0:
                    node_inner = body[start:idx].strip()
                    if any(op in node_inner for op in ("|", "&", "!")):
                        raise InvalidRead("Label expressions (|, &, !) inside node patterns are not allowed.")
                    labels = _COLON_TOKEN_RE.findall(node_inner)
                    if not labels:
                        bare_var = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)", node_inner)
                        if bare_var and bare_var.group(1) in var_labels:
                            start = -1
                            continue
                        raise InvalidRead("Every node in MATCH must declare an explicit Unit 5A label.")
                    for lbl in labels:
                        if lbl not in CYPHER_NODE_LABELS:
                            raise InvalidRead(f"Unknown Cypher node label: {lbl}")
                        found_labels.add(lbl)
                    var_m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:", node_inner)
                    if var_m:
                        var_labels.setdefault(var_m.group(1), set()).update(labels)
                    start = -1
        if depth != 0:
            raise InvalidRead("Unbalanced parentheses in MATCH clause.")
    return found_labels, var_labels


def extract_rel_types(rel_inner: str) -> list[str]:
    """Extract all relationship types from a -[...]- body (after map stripping), supporting spaced '|' alternation."""
    head = rel_inner.split("*", 1)[0].strip()
    if ":" not in head:
        return []
    spec = head.split(":", 1)[1].strip()
    if not spec:
        raise InvalidRead(f"Empty Cypher relationship type specification: {rel_inner!r}")
    parts = [p.strip() for p in re.split(r"\s*\|\s*:?", spec)]
    if not parts or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", p) for p in parts):
        raise InvalidRead(f"Invalid Cypher relationship type specification: {rel_inner!r}")
    return parts


def extract_referenced_labels(validated_cypher: str) -> set[str]:
    """Extract all valid Unit 5A node labels referenced directly, via unlabeled endpoints, or via varlen paths."""
    skeleton = _STRING_LIT_RE.sub(" '' ", validated_cypher)
    no_maps, _ = _strip_brace_maps(skeleton)
    _, var_labels = _check_match_node_labels(no_maps)
    labels: set[str] = set()

    def _known_labels(node_txt: str) -> set[str]:
        txt = node_txt.strip()
        ls = set(_COLON_TOKEN_RE.findall(txt))
        vm = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\b", txt)
        if vm and vm.group(1) in var_labels:
            ls |= var_labels[vm.group(1)]
        return ls

    # Use overlapping lookahead so middle hops of multi-hop chains are always inspected.
    for m in re.finditer(r"(?=\(([^()]*)\)\s*<?-\[([^\[\]]*)\]->?\s*\(([^()]*)\))", no_maps):
        lhs, rel_inner, rhs = m.group(1).strip(), m.group(2), m.group(3).strip()
        lhs_unknown = not _known_labels(lhs)
        rhs_unknown = not _known_labels(rhs)
        is_varlen = "*" in rel_inner
        for rtype in extract_rel_types(rel_inner):
            if is_varlen or lhs_unknown or rhs_unknown:
                labels.update(REL_IMPLIES_LABELS.get(rtype, ()))
    no_rels = _REL_PATTERN_RE.sub(" ", no_maps)
    labels.update(lbl for lbl in _COLON_TOKEN_RE.findall(no_rels) if lbl in CYPHER_NODE_LABELS)
    return labels


def extract_referenced_props(validated_cypher: str) -> set[str]:
    """Extract all property names referenced via var.prop or inline map literals."""
    skeleton = _STRING_LIT_RE.sub(" '' ", validated_cypher)
    _, map_bodies = _strip_brace_maps(skeleton)
    props = set(_PROP_ACCESS_RE.findall(skeleton))
    for body in map_bodies:
        props.update(_MAP_PAIR_RE.findall(body))
    return props


def validate_turnaround_cypher(raw: str) -> str:
    """Validate a read-only openCypher query against explorer rules and fixed Unit 5A schema."""
    try:
        normalized = validate_readonly_cypher(raw)
    except ValueError as exc:
        raise InvalidRead(str(exc)) from exc

    skeleton = _STRING_LIT_RE.sub(" '' ", normalized)

    if _SUBQUERY_OR_CASE_RE.search(skeleton):
        raise InvalidRead("Subquery expressions (EXISTS/COUNT/COLLECT {}) and CASE are not allowed.")
    if re.search(r"\b(?:OR|XOR)\b", skeleton, re.I):
        raise InvalidRead("Boolean OR/XOR operators are not allowed in Cypher; use IN [...] for same-field sets.")
    if re.search(r"\b(?:nodes|relationships)\s*\(", skeleton, re.I):
        raise InvalidRead("Path inspection functions (nodes()/relationships()) are not allowed.")

    _check_tokens_and_brackets(skeleton)

    no_maps, map_bodies = _strip_brace_maps(skeleton)

    # Refuse whitespace inside relationship arrow tokens (including split dash pairs after `)` or `<`)
    # while preserving arithmetic like `w.hours - -1` and `o.slack_days < -1`.
    if re.search(r"-\s+\[|\]\s+-|-\s+>|<\s+-\s*(?:\[|\()|\)\s*-\s+-|\)\s*<\s+-|\)\s*<-\s+-|<\s+--", no_maps):
        raise InvalidRead("Whitespace inside relationship arrow tokens is not allowed.")

    # Refuse path variable assignments inside MATCH clauses (e.g. `MATCH p = (...)`, `MATCH (a), p = (...)`)
    # without interfering with parenthesized comparisons in WHERE like `w.cost = (w.hours * 2)`.
    for clause_m in _MATCH_CLAUSE_RE.finditer(no_maps):
        if re.search(r"(?:^|,)\s*[A-Za-z_][A-Za-z0-9_]*\s*=\s*\(", clause_m.group(1)):
            raise InvalidRead("Path variable assignments (p = (...)) are not allowed.")

    # Disallow unlabeled relationships (-->, <--, --) ANYWHERE in the query (including WHERE)
    if _UNLABELED_REL_RE.search(no_maps):
        raise InvalidRead("Unlabeled relationship patterns (-->, <--, --) are not allowed.")

    # Require explicit labels on every MATCH node and disallow unlabeled relationships
    match_labels, var_labels = _check_match_node_labels(no_maps)

    # Disallow anonymous empty nodes () anywhere in relationship patterns (e.g. WHERE (e)<-[:ON_EQUIPMENT]-())
    if re.search(r"\(\s*\)\s*<?-\[|\]->?\s*\(\s*\)", no_maps):
        raise InvalidRead("Anonymous unlabeled nodes () in relationship patterns are not allowed.")

    # Validate relationship types and variable-length bounds inside -[...]-
    rel_types_seen: set[str] = set()
    varlen_implied_labels: set[str] = set()
    for rel_inner in _REL_PATTERN_RE.findall(no_maps):
        rtypes_here = extract_rel_types(rel_inner)
        if not rtypes_here:
            raise InvalidRead("Every relationship pattern must declare an explicit allowed relationship type.")
        for rtype in rtypes_here:
            if rtype not in CYPHER_REL_TYPES:
                raise InvalidRead(f"Unknown Cypher relationship type: {rtype}")
            rel_types_seen.add(rtype)
        if "*" in rel_inner:
            m = _VARLEN_RE.search(rel_inner)
            if not m:
                raise InvalidRead("Invalid variable-length relationship pattern.")
            low_s, high_s = m.group(1), m.group(2)
            if ".." in rel_inner:
                if not high_s:
                    raise InvalidRead("Unbounded variable-length paths are not allowed.")
                low = int(low_s) if low_s else 1
                high = int(high_s)
                if low < 1 or high > MAX_VARLEN_HOPS or low > high:
                    raise InvalidRead(f"Variable-length path hops must be between 1 and {MAX_VARLEN_HOPS}.")
            else:
                if not low_s or int(low_s) < 1 or int(low_s) > MAX_VARLEN_HOPS:
                    raise InvalidRead(f"Variable-length path hops must be between 1 and {MAX_VARLEN_HOPS}.")
            for rtype in rtypes_here:
                varlen_implied_labels.update(REL_IMPLIES_LABELS.get(rtype, ()))

    # Validate EVERY node label anywhere outside map literals and relationship brackets (e.g. WHERE n:Nope)
    no_maps_or_rels = _REL_PATTERN_RE.sub(" ", no_maps)
    all_labels = set(match_labels)
    for lbl in _COLON_TOKEN_RE.findall(no_maps_or_rels):
        if lbl not in CYPHER_NODE_LABELS:
            raise InvalidRead(f"Unknown Cypher node label: {lbl}")
        all_labels.add(lbl)

    # Structural domain boundary (variable-aware across MATCH and WHERE, including varlen-implied labels):
    # Permits link to Activity via :FOR_ACTIVITY, never directly to Work (nor via Permit-[:ON_EQUIPMENT],
    # varlen hops traversing Permit, WITH aliasing, or property joins).
    effective_labels = all_labels | varlen_implied_labels
    if "Permit" in effective_labels and "Work" in effective_labels:
        if "Permit" in varlen_implied_labels:
            raise InvalidRead(
                "Variable-length paths traversing Permit and Work nodes are not allowed; join Permit via Activity."
            )
        before_return = re.split(r"\bRETURN\b", skeleton, maxsplit=1, flags=re.I)[0]
        if any(v.lower() in {"starts", "ends"} for v in var_labels):
            raise InvalidRead("Reserved words 'starts' and 'ends' cannot be used as node variable names.")
        for wm in re.finditer(r"\bWITH\b", before_return, re.I):
            if not re.search(r"(?:\.[A-Za-z_][A-Za-z0-9_]*|'')\s+(?:STARTS|ENDS)\s+$", before_return[:wm.start()], re.I):
                raise InvalidRead("WITH clauses are not allowed when querying both Permit and Work.")
        permit_vars = {v for v, ls in var_labels.items() if "Permit" in ls}

        def _node_labels(node_txt: str) -> set[str]:
            txt = node_txt.strip()
            ls = set(_COLON_TOKEN_RE.findall(txt))
            vm = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\b", txt)
            if vm and vm.group(1) in var_labels:
                ls |= var_labels[vm.group(1)]
            return ls

        def _node_var(node_txt: str) -> str:
            vm = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\b", node_txt.strip())
            return vm.group(1) if vm else ""

        permits_with_act: set[str] = set()
        # Use overlapping lookahead so middle hops of multi-hop chains are NEVER skipped.
        for m in re.finditer(r"(?=\(([^()]*)\)\s*<?-\[([^\[\]]*)\]->?\s*\(([^()]*)\))", no_maps):
            l_txt, r_txt, rhs_txt = m.group(1), m.group(2), m.group(3)
            l_ls, rhs_ls = _node_labels(l_txt), _node_labels(rhs_txt)
            if not l_ls or not rhs_ls:
                raise InvalidRead("Every node in a Permit and Work query must carry a declared label.")
            rtypes = set(extract_rel_types(r_txt))
            if "Permit" in l_ls or "Permit" in rhs_ls:
                if "ON_EQUIPMENT" in rtypes or "Work" in l_ls or "Work" in rhs_ls:
                    raise InvalidRead(
                        "Permits link to scheduled activities via :FOR_ACTIVITY, not directly to work requests or via Permit-[:ON_EQUIPMENT] in Work queries; join (p:Permit)-[:FOR_ACTIVITY]->(a:Activity)-[:ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work)."
                    )
                if "FOR_ACTIVITY" in rtypes and ("Activity" in l_ls or "Activity" in rhs_ls):
                    pv = _node_var(l_txt) if "Permit" in l_ls else _node_var(rhs_txt)
                    permits_with_act.add(pv or ":Permit")

        # Every bound Permit variable must connect through :FOR_ACTIVITY to an Activity
        if permit_vars and not (permit_vars <= permits_with_act):
            raise InvalidRead("Every Permit in a Work query must join through an Activity via :FOR_ACTIVITY.")
        if not permit_vars and not permits_with_act:
            raise InvalidRead("Permits link to scheduled activities via :FOR_ACTIVITY, not directly to work requests.")

        # Structural fail-closed allowlist on Permit variables before RETURN/ORDER BY:
        # Outside :Permit/:FOR_ACTIVITY node patterns, a Permit variable may appear ONLY as a bare
        # `var.prop` literal comparison (never Permit.tag, never wrapped in lists/functions/parens).
        if permit_vars:
            pv_pat = "|".join(re.escape(v) for v in sorted(permit_vars, key=len, reverse=True))
            for body in map_bodies:
                if re.search(rf"\b(?:{pv_pat})\b", body):
                    raise InvalidRead("Permit references inside map literals are not allowed in Work queries.")
            for pm in re.finditer(rf"\b(?:{pv_pat})\.([A-Za-z_][A-Za-z0-9_]*)\b", before_return):
                if pm.group(1) == "tag":
                    raise InvalidRead(
                        "Permit.tag cannot be referenced outside RETURN in Work queries; join via Activity."
                    )
            for vm in re.finditer(rf"(?<![.:])\b(?:{pv_pat})\b", before_return):
                pre = before_return[:vm.start()].rstrip()
                post = before_return[vm.end():]
                # 1. Node declaration `(p:Permit ...)`
                if pre.endswith("(") and re.match(r"^\s*:Permit\b", post):
                    continue
                # 2. Graph edge endpoint `(p)-[:FOR_ACTIVITY...` or `...FOR_ACTIVITY]->(p)` (never `(p).prop`)
                if (
                    pre.endswith("(")
                    and re.match(r"^\s*\)\s*(?:<-\[|-\[)", post)
                ) or (
                    re.search(r"(?:\]->|\]-)\s*\($", pre)
                    and re.match(r"^\s*\)(?!\s*\.)", post)
                ):
                    continue
                # 3. Bare `p.prop` literal filter directly after WHERE / AND / NOT
                pm = re.match(r"^\.([A-Za-z_][A-Za-z0-9_]*)\b", post)
                if pm:
                    if pre.endswith("(") or pre.endswith("["):
                        raise InvalidRead(
                            "Permit property expressions outside literal filters are not allowed in Work queries."
                        )
                    if not re.search(r"(?:^|\b(?:WHERE|AND|NOT))\s*$", pre, re.I):
                        raise InvalidRead(
                            "Permit properties outside RETURN in Work queries only allow literal comparisons."
                        )
                    tail = post[pm.end():].lstrip()
                    lit_cmp = re.match(
                        r"(?:(?:=|!=|<>|<=|>=|<|>|IN)\s*(?:''|-?\d+(?:\.\d+)?|true|false|"
                        r"\[\s*(?:''|-?\d+(?:\.\d+)?)(?:\s*,\s*(?:''|-?\d+(?:\.\d+)?))*\s*\])|"
                        r"IS\s+(?:NOT\s+)?NULL)"
                        r"(?:\s*(?:\)|$|\b(?:AND|OR|XOR|RETURN|ORDER|SKIP|LIMIT|WITH|MATCH|OPTIONAL)\b))",
                        tail,
                        re.I,
                    )
                    if not lit_cmp:
                        raise InvalidRead(
                            "Permit properties outside RETURN in Work queries only allow literal comparisons."
                        )
                    continue
                raise InvalidRead(
                    "Permit variables before RETURN in Work queries may only appear in :Permit/:FOR_ACTIVITY "
                    "patterns or bare literal property filters."
                )

    # Validate property accesses (var.prop) and inline map property keys ({prop: ...})
    for prop in _PROP_ACCESS_RE.findall(skeleton):
        if prop not in CYPHER_ALL_PROPS:
            raise InvalidRead(f"Unknown Cypher property: {prop}")
    for body in map_bodies:
        for prop in _MAP_PAIR_RE.findall(body):
            if prop not in CYPHER_ALL_PROPS:
                raise InvalidRead(f"Unknown Cypher filter property: {prop}")

    return normalized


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


def build_graph_payload(
    evidence: Any,
) -> tuple[dict[str, list[dict[str, Any]]], frozenset[str], frozenset[str], frozenset[str]]:
    """Extract all 21 authorized, date/role-scoped tables, unavailable labels, unavailable props, and known IDs."""
    payload: dict[str, list[dict[str, Any]]] = {}
    raw_tables: dict[str, list[dict[str, Any]]] = {}
    unavailable_labels: set[str] = set()
    unavailable_props: set[str] = set()
    known_ids: set[str] = set()

    for tbl, lbl in TABLE_TO_LABEL.items():
        try:
            ds = evidence.dataset(tbl)
        except EvidenceUnavailable:
            raw_tables[tbl] = []
            payload[tbl] = []
            unavailable_labels.add(lbl)
            continue
        if tbl == "work":
            try:
                evidence.attach_repairs(ds)
            except EvidenceUnavailable:
                unavailable_labels.add("Repair")
                unavailable_props.update(_REPAIR_PROPS)
        rows = [dict(r) for r in ds.rows]
        raw_tables[tbl] = rows
        payload[tbl] = [_sanitize_row(r) for r in rows]
        for r in rows:
            for key in ("id", "tag", "request", "activity", "origin", "instrument", "permit", "envelope", "sheet"):
                val = r.get(key)
                if isinstance(val, str):
                    known_ids.add(val.upper())
                elif isinstance(val, list):
                    for item in val:
                        if isinstance(item, str):
                            known_ids.add(item.upper())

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
        {"src": r["id"], "dst": r["tag"]} for r in raw_tables["work"] if r.get("tag") in eq_tags
    ]
    payload["work_has_repair"] = [
        {"src": r["request"], "dst": r["id"]} for r in raw_tables["repairs"] if r.get("request") in work_ids
    ]
    payload["repair_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]} for r in raw_tables["repairs"] if r.get("tag") in eq_tags
    ]
    payload["order_for_eq"] = [
        {"src": r["id"], "dst": r["tag"]} for r in raw_tables["orders"] if r.get("tag") in eq_tags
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
        {"src": r["id"], "dst": r["tag"]} for r in raw_tables["permits"] if r.get("tag") in eq_tags
    ]
    payload["rev_for_act"] = [
        {"src": r["id"], "dst": r["activity"]} for r in raw_tables["reviews"] if r.get("activity") in act_ids
    ]
    payload["rev_for_permit"] = [
        {"src": r["id"], "dst": r["permit"]} for r in raw_tables["reviews"] if r.get("permit") in permit_ids
    ]
    payload["sig_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]} for r in raw_tables["signals"] if r.get("tag") in eq_tags
    ]
    payload["risk_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]} for r in raw_tables["risk"] if r.get("tag") in eq_tags
    ]
    payload["hist_on_eq"] = [
        {"src": r["id"], "dst": r["tag"]} for r in raw_tables["history"] if r.get("tag") in eq_tags
    ]
    payload["relief_protects"] = [
        {"src": r["id"], "dst": r["tag"]} for r in raw_tables["relief"] if r.get("tag") in eq_tags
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
        {"src": r["id"], "dst": r["request"]} for r in raw_tables["labor"] if r.get("request") in work_ids
    ]
    payload["labor_of_trade"] = [
        {"src": r["id"], "dst": r["trade"]} for r in raw_tables["labor"] if r.get("trade") in trade_names
    ]
    payload["cov_for_act"] = [
        {"src": r["id"], "dst": r["activity"]} for r in raw_tables["coverage"] if r.get("activity") in act_ids
    ]
    payload["hb_covers"] = [
        {"src": r["id"], "dst": t}
        for r in raw_tables["handback"]
        for t in _as_list(r.get("tag"))
        if t in eq_tags
    ]
    return payload, frozenset(unavailable_labels), frozenset(unavailable_props), frozenset(known_ids)


def default_cache_key(evidence: Any) -> tuple[Any, ...]:
    """Scope graph and conversation reads to the same evidence revision."""
    q = evidence.q
    snap = evidence.snapshot or {}
    versions = [
        (r.get("request_id"), r.get("version"), r.get("match_status"), r.get("resolved_tag"), r.get("status"),
         r.get("proposal") is not None, (r.get("proposal") or {}).get("tag"))
        for r in snap.get("items", [])
    ]
    # The Operations ledger changes independently of work request versions.
    handback = evidence.handback if q.as_of_month == "T-0" else None
    revision = hashlib.sha256(json.dumps((versions, handback), separators=(",", ":")).encode()).hexdigest()
    return (
        evidence.state.evidence_namespace,
        q.exercise_id,
        q.as_of_month,
        evidence.state.erp_client.ppc_role,
        evidence.state.schedule_client.ppc_role,
        evidence.state.ot_client.ppc_role,
        q.scenario,
        q.preset,
        q.budget_usd,
        tuple(q.remove_ids or ()),
        q.remove_ids is None,
        snap.get("epoch", 0),
        snap.get("frozen", False),
        revision,
    )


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


class _GraphEntry:
    def __init__(
        self,
        db_path: Path,
        unavailable: frozenset[str],
        unavailable_props: frozenset[str],
        known_ids: frozenset[str],
    ) -> None:
        self.db_path = db_path
        self.unavailable = unavailable
        self.unavailable_props = unavailable_props
        self.known_ids = known_ids
        self.refcount = 0
        self.evicted = False


class CypherGraphCache:
    """Thread-safe, reference-counted LRU cache of scoped native Relate directories."""

    def __init__(self, max_entries: int = 8) -> None:
        self._lock = Lock()
        self._max_entries = max(1, max_entries)
        self._root = Path(tempfile.mkdtemp(prefix="twin-cypher-"))
        self._entries: OrderedDict[tuple[Any, ...], _GraphEntry] = OrderedDict()
        self._building: dict[tuple[Any, ...], Event] = {}
        self._counter = 0
        self.build_count = 0

    def acquire(self, evidence: Any, *, cache_key: tuple[Any, ...]) -> _GraphEntry:
        """Return a refcounted _GraphEntry, serializing concurrent builds of the same key."""
        while True:
            with self._lock:
                entry = self._entries.get(cache_key)
                if entry is not None and entry.db_path.exists():
                    self._entries.move_to_end(cache_key)
                    entry.refcount += 1
                    return entry
                wait_ev = self._building.get(cache_key)
                if wait_ev is None:
                    wait_ev = Event()
                    self._building[cache_key] = wait_ev
                    self._counter += 1
                    slot = self._root / f"g{self._counter}"
                    break
            wait_ev.wait(timeout=25.0)

        try:
            slot.mkdir(parents=True, exist_ok=True)
            payload, unavailable, unavailable_props, known_ids = build_graph_payload(evidence)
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
            try:
                res = subprocess.run(
                    cmd, input=LOAD_ALL_CYPHER, capture_output=True, text=True,
                    check=False, timeout=20, env=_relate_env(),
                )
            except subprocess.TimeoutExpired as exc:
                shutil.rmtree(slot, ignore_errors=True)
                raise RuntimeError("Relate graph seed timed out") from exc
            finally:
                payload_file.unlink(missing_ok=True)
            if res.returncode != 0:
                shutil.rmtree(slot, ignore_errors=True)
                raise RuntimeError(f"Relate seed failed (exit {res.returncode}): {res.stderr.strip()}")

            entry = _GraphEntry(db_path, unavailable, unavailable_props, known_ids)
            entry.refcount = 1
            to_delete: list[Path] = []
            with self._lock:
                self.build_count += 1
                self._entries[cache_key] = entry
                while len(self._entries) > self._max_entries:
                    _, old = self._entries.popitem(last=False)
                    old.evicted = True
                    if old.refcount == 0:
                        to_delete.append(old.db_path.parent)
                ev = self._building.pop(cache_key, None)
                if ev:
                    ev.set()
            for path in to_delete:
                shutil.rmtree(path, ignore_errors=True)
            return entry
        except BaseException:
            with self._lock:
                ev = self._building.pop(cache_key, None)
                if ev:
                    ev.set()
            raise

    def release(self, entry: _GraphEntry) -> None:
        delete_dir: Path | None = None
        with self._lock:
            entry.refcount = max(0, entry.refcount - 1)
            if entry.evicted and entry.refcount == 0:
                delete_dir = entry.db_path.parent
        if delete_dir is not None:
            shutil.rmtree(delete_dir, ignore_errors=True)

    def get_or_build(self, evidence: Any, *, cache_key: tuple[Any, ...]) -> Path:
        entry = self.acquire(evidence, cache_key=cache_key)
        path = entry.db_path
        self.release(entry)
        return path

    def execute_raw_readonly(
        self,
        db_path: Path,
        cypher: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a Cypher string against a seeded Relate DB in strict --read-only mode."""
        param_files: list[Path] = []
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
        try:
            if params:
                for pname, pval in params.items():
                    if not _PARAM_NAME_RE.fullmatch(pname):
                        raise InvalidRead(f"Invalid Cypher parameter name: {pname!r}")
                    tf = Path(tempfile.NamedTemporaryFile(
                        mode="w", suffix=".json", prefix="twin-p-", delete=False, encoding="utf-8"
                    ).name)
                    tf.write_text(json.dumps(pval), encoding="utf-8")
                    param_files.append(tf)
                    cmd.extend(["--fetch-params", f"{pname}={tf}"])
            try:
                res = subprocess.run(
                    cmd, input=cypher, capture_output=True, text=True,
                    check=False, timeout=8, env=_relate_env(),
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Relate read-only query timed out") from exc
            if res.returncode != 0:
                raise RuntimeError(f"Relate read-only query failed (exit {res.returncode}): {res.stderr.strip()}")
            return _parse_jsonl(res.stdout)
        finally:
            for pf in param_files:
                pf.unlink(missing_ok=True)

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


def _validate_entity_ids_in_cypher(
    validated_cypher: str,
    params: dict[str, Any] | None,
    known_ids: frozenset[str],
) -> None:
    """Refuse unknown Unit 5A entity IDs in literals or params instead of returning a false empty table."""
    candidates: set[str] = set()
    for lit in _STRING_LIT_RE.findall(validated_cypher):
        for m in _ENTITY_ID_LIT_RE.findall(lit):
            candidates.add(m.upper())
    if params:
        for val in params.values():
            if isinstance(val, str):
                for m in _ENTITY_ID_LIT_RE.findall(val):
                    candidates.add(m.upper())
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        for m in _ENTITY_ID_LIT_RE.findall(item):
                            candidates.add(m.upper())
    for cid in sorted(candidates):
        if cid not in known_ids:
            raise InvalidRead(f"Unknown or unauthorized entity identifier in Cypher query: {cid}")


def _cypher_filter_summary(validated_cypher: str) -> str:
    """Extract concise filter literals from MATCH/WHERE (excluding LIMIT), preserving NOT and IN lists."""
    body = re.sub(r"\bLIMIT\s+\d+\s*$", "", validated_cypher, flags=re.I)
    bits: list[str] = []
    # Keep the order and polarity of a comparison. Never substitute prior data into the query.
    skeleton = _STRING_LIT_RE.sub("''", body)
    # Do not flatten a negated group into positive predicates or a negated first term.
    if re.search(r"\bNOT\s*\(", skeleton, re.I) and re.search(r"\bAND\b|\)\s*(?:<-|-)", skeleton, re.I):
        names = sorted({name.replace("_", " ") for name in re.findall(r"\$(prior_\w+)", skeleton)})
        scope = "linked pattern" if re.search(r"\)\s*(?:<-|-)", skeleton) else "combined conditions"
        return f"NOT ({scope})" + (" using " + ", ".join(names) if names else "")
    operand = r"(?:\$prior_\w+|\b\w+(?:\.\w+)?)"
    comparison = rf"(?i)(\bNOT\s*\(*\s*)?({operand})\s*(<>|!=|>=|<=|=|>|<|\bIN\b)\s*({operand})"

    def describe(token):
        return token[1:].replace("_", " ") if token.startswith("$") else token.split(".")[-1]

    for m in re.finditer(comparison, skeleton):
        if "$" in m[0]:
            bits.append(f"{'NOT ' if m[1] else ''}{describe(m[2])} {m[3].upper()} {describe(m[4])}")
    for field, param in re.findall(r"(\w+)\s*:\s*(\$(?:prior|selected)_\w+)", skeleton):
        bits.append(f"{field} = {describe(param)}")
    # Inline map literals like {tag: 'E-5101B'} or {area: '510-B'}
    for m in re.finditer(r"(\w+)\s*:\s*'([^']{1,40})'", body):
        bits.append(f"{m.group(1)} = {m.group(2)}")
    # WHERE comparisons, preserving optional leading NOT (e.g. NOT w.area = '510-B', w.area <> '510-C', w.hours > 500)
    for m in re.finditer(
        r"(\bNOT\s+(?:\(\s*)?)?\b\w+\.(\w+)\s*(>=|<=|<>|!=|=|>|<)\s*(?:'([^']{1,40})'|(-?\d+(?:\.\d+)?)|(true|false))",
        body,
        re.I,
    ):
        neg = "NOT " if m.group(1) else ""
        val = (
            m.group(4)
            if m.group(4) is not None
            else (m.group(5) if m.group(5) is not None else m.group(6))
        )
        bits.append(f"{neg}{m.group(2)} {m.group(3)} {val}")
    # WHERE IN lists, preserving optional leading NOT (e.g. w.area IN ['510-A', '510-B'])
    for m in re.finditer(
        r"(\bNOT\s+(?:\(\s*)?)?\b\w+\.(\w+)\s+IN\s+\[([^\]]{1,80})\]",
        body,
        re.I,
    ):
        neg = "NOT " if m.group(1) else ""
        bits.append(f"{neg}{m.group(2)} IN [{m.group(3).strip()}]")
    dedup = list(dict.fromkeys(bits))[:4]
    return "; ".join(dedup)


def render_cypher_reading(validated_cypher: str, row_count: int | None = None) -> str:
    """Produce a short, deterministic plain-language description of a validated Cypher query."""
    labels = sorted(extract_referenced_labels(validated_cypher))
    scope = ", ".join(labels) if labels else "turnaround graph"
    filters = _cypher_filter_summary(validated_cypher)
    detail = f" where {filters}" if filters else ""
    if row_count is None:
        return f"Read-only cross-table graph query over {scope}{detail}."
    return f"Read-only cross-table graph query over {scope}{detail} ({row_count} returned rows)."


def record_prior_tags(out: Result, selected: list[dict[str, Any]] | None) -> None:
    """Save up to 40 distinct equipment tags from a read onto server-side Result.assumptions for $prior_tags."""
    if not selected:
        return
    tags: set[str] = set()
    for row in selected:
        raw = row.get("tag")
        if isinstance(raw, list):
            tags.update(t for t in raw if isinstance(t, str) and t)
        elif isinstance(raw, str) and raw:
            tags.add(raw)
    if 1 <= len(tags) <= 40:
        out.assumptions["tags"] = sorted(tags)


def extract_prior_cypher_params(last: Any, q: Any = None, q_text: str | None = None) -> dict[str, Any]:
    """Build server-side Cypher $prior_* and $selected_* parameters (values never sent to the model)."""
    params: dict[str, Any] = {}
    if q is not None:
        if getattr(q, "sheet", None) and (q_text is None or SELECTED_SHEET.search(q_text)):
            params["selected_sheet"] = q.sheet
        if getattr(q, "envelope", None) and (q_text is None or SELECTED_ENVELOPE.search(q_text)):
            params["selected_envelope"] = q.envelope
    if not last:
        return params
    focus = getattr(last, "focus", "") or ""
    if "=" in focus:
        fk, _, fv = focus.partition("=")
        if fv:
            if fk == "tag":
                params["prior_tag"] = fv
            elif fk == "area":
                params["prior_area"] = fv
            elif fk == "activity":
                params["prior_activity"] = fv
            elif fk == "trade":
                params["prior_trade"] = fv
    assumptions = getattr(last, "assumptions", None)
    if isinstance(assumptions, dict):
        for ak, pk in (
            ("activity", "prior_activity"),
            ("order_id", "prior_order_id"),
            ("setup_id", "prior_setup_id"),
            ("tag", "prior_tag"),
            ("trade", "prior_trade"),
        ):
            if assumptions.get(ak) and pk not in params:
                params[pk] = assumptions[ak]
        if isinstance(assumptions.get("tags"), list) and assumptions["tags"]:
            params["prior_tags"] = list(assumptions["tags"])
    plan = getattr(last, "plan", None)
    if plan and getattr(plan, "reads", None):
        subj = plan.subject
        for clause in getattr(subj, "where", ()):
            if "=" not in clause or any(op in clause for op in ("!=", ">=", "<=", " in ")):
                continue
            ck, _, cv = clause.partition("=")
            ck, cv = ck.strip(), cv.strip()
            if not cv:
                continue
            if ck == "origin" and subj.source == "connections":
                params.setdefault("prior_tag", cv)
            elif ck == "tag":
                params.setdefault("prior_tag", cv)
            elif ck == "area":
                params.setdefault("prior_area", cv)
            elif ck == "activity":
                params.setdefault("prior_activity", cv)
            elif ck == "trade":
                params.setdefault("prior_trade", cv)
            elif ck == "request":
                params.setdefault("prior_request", cv)
            elif ck == "id" and subj.source == "setups":
                params.setdefault("prior_setup_id", cv)
            elif ck == "id" and subj.source == "orders":
                params.setdefault("prior_order_id", cv)
    return params


def _check_cypher_param_refs(validated_cypher: str, params: dict[str, Any] | None) -> None:
    """Reject Cypher queries that reference $param names not bound by the server."""
    skeleton = _STRING_LIT_RE.sub(" '' ", validated_cypher)
    if re.search(r"\$(?![A-Za-z_])", skeleton):
        raise InvalidRead("Unbound or malformed Cypher parameter")
    referenced = set(re.findall(r"\$([A-Za-z_][A-Za-z0-9_]*)", skeleton))
    bound = set(params or ())
    missing = sorted(referenced - bound)
    if missing:
        avail = sorted(bound)
        raise InvalidRead(
            f"Unbound Cypher parameter(s): {', '.join('$' + m for m in missing)}. "
            f"Available server parameters: {avail}."
        )


@contextmanager
def scoped_cypher(evidence, validated, params, cache=None, cache_key=None):
    """Check role, date, identifiers and bindings before offering or executing a read."""
    _check_cypher_param_refs(validated, params)
    referenced = extract_referenced_labels(validated)
    referenced_props = extract_referenced_props(validated)
    mgr = cache or default_cypher_cache()
    key = cache_key if cache_key is not None else default_cache_key(evidence)
    entry = mgr.acquire(evidence, cache_key=key)
    try:
        missing_labels = sorted(referenced & entry.unavailable)
        if missing_labels:
            raise EvidenceUnavailable(
                f"Required {', '.join(missing_labels)} evidence is unavailable for this role or date cutoff."
            )
        missing_props = sorted(referenced_props & entry.unavailable_props)
        if missing_props:
            raise EvidenceUnavailable(
                f"Required {', '.join(missing_props)} repair indicators are unavailable for this role or date cutoff."
            )
        _validate_entity_ids_in_cypher(validated, params, entry.known_ids)
        yield mgr, entry
    finally:
        mgr.release(entry)


def run_cypher(
    evidence: Any,
    raw_cypher: str,
    *,
    question: str,
    params: dict[str, Any] | None = None,
    cache: CypherGraphCache | None = None,
    cache_key: tuple[Any, ...] | None = None,
) -> tuple[str, list[dict[str, Any]], str]:
    """Validate and run a read-only Cypher query against the scoped Relate graph."""
    if not question or not question.strip():
        raise InvalidRead("A non-empty user question is required for domain-guard verification.")

    if refusal := domain_impossibility_guard(question, source=None, allow_or_clarify=True):
        if refusal.code != "disjunction":
            raise HardGuardError(refusal)

    validated = validate_turnaround_cypher(raw_cypher)
    enforce_cypher_plant_context(question, validated, params, error_cls=InvalidRead)
    with scoped_cypher(evidence, validated, params, cache, cache_key) as (mgr, entry):
        rows = mgr.execute_raw_readonly(entry.db_path, validated, params=params)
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


def _record_cypher_focus(out: Result, rows: list[dict[str, Any]]) -> None:
    vals = [s for r in rows for v in r.values() for s in (v if isinstance(v, list) else [v]) if isinstance(s, str)]
    area_vals = {v for v in vals if re.fullmatch(r"\d{3}-[A-Z]", v)}
    tag_vals = {v for v in vals if re.fullmatch(r"[A-Z]{1,2}-\d{4}[A-Z]?", v) and not re.fullmatch(INSTRUMENT, v)}
    act_vals = {v for v in vals if re.fullmatch(r"ACT-5A-\d+", v)}
    setup_vals = {v for v in vals if v.startswith(("CL-", "ENV-510-"))}
    if len(act_vals) == 1:
        out.assumptions.setdefault("activity", next(iter(act_vals)))
    if len(setup_vals) == 1:
        out.assumptions.setdefault("setup_id", next(iter(setup_vals)))
    if 1 <= len(tag_vals) <= 40:
        out.assumptions["tags"] = sorted(tag_vals)
    if len(tag_vals) == 1:
        out.focus = f"tag={next(iter(tag_vals))}"
    elif len(area_vals) == 1:
        out.focus = f"area={next(iter(area_vals))}"
    elif len(act_vals) == 1:
        out.focus = f"activity={next(iter(act_vals))}"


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

    _record_cypher_focus(result, rows)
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
        "Cypher rules: MATCH/OPTIONAL MATCH ... RETURN only; NEVER use OR or XOR in WHERE (ALWAYS use IN [...], e.g. WHERE o.status IN ['Ordered', 'In Transit']); "
        "NEVER use EXISTS { ... } subqueries or CASE; for NOT-EXISTS checks ALWAYS use WHERE NOT (a)-[:REL]->(:Label) or OPTIONAL MATCH (a)-[:REL]->(b:Label) WITH a, b WHERE b IS NULL (NEVER put WHERE b IS NULL directly after OPTIONAL MATCH without WITH); "
        "every node in every MATCH clause MUST declare its explicit :Label (even when reusing a variable across MATCH clauses, e.g. (e:Equipment), never bare (n)) and every relationship must declare a type; prefer undirected -[:REL]- on all relationships except :CONNECTED_TO (where c.direction matters) so reversed arrows never return 0 rows; "
        "List properties (ALWAYS use 'val' IN node.prop or traverse the relationship edge, NEVER node.prop = 'val'): Activity.shift (integers, e.g. 24 IN a.shift), Activity.tag, Activity.rotation, Permit.shift (integers, e.g. 24 IN p.shift), Permit.activity, Review.shift, Review.reviewers, Conflict.shift, Conflict.involves, Conflict.owner, Logistics.area, Logistics.shift, Setup.tag, Setup.request, Equipment.envelope, Handback.tag, Overload.shift, Coverage.tag; "
        "Conflict.involves holds Activity, Permit, and Logistics IDs — NEVER Work IDs (join Conflict with Activity/Logistics/Permit via a.id IN c.involves, l.id IN c.involves, or p.id IN c.involves); "
        "Work has NO shift property: whenever joining Work with Conflict, Logistics, or shifts, ALWAYS bridge through (:Activity) via (w:Work)-[:ON_EQUIPMENT]-(e:Equipment)-[:ON_EQUIPMENT]-(a:Activity) and/or a.id IN c.involves; "
        "Overload has no graph edges — ALWAYS join Overload to Coverage on c.day = o.day AND c.trade = o.trade, then (c:Coverage)-[:FOR_ACTIVITY]-(a:Activity); "
        "PSV/relief-valve identifiers are :Relief nodes (rl.id), NEVER :Equipment tags — ALWAYS start relief-valve traversals at (rl:Relief)-[:PROTECTS]-(e:Equipment); "
        "each Coverage node is ONE crew assignment on ONE shift (c.people is that single crew's size; an activity can have multiple crews on the same shift, so ALWAYS aggregate sum(c.people) per (a, c.shift) before comparing against a.people); "
        "on (a:Equipment)-[c:CONNECTED_TO]->(b:Equipment), BOTH directions are stored as outgoing edges with a direction property, "
        "so ALWAYS filter c.direction = 'downstream' (b is downstream of a) or c.direction = 'upstream' (b is upstream of a) "
        "when asked for upstream/downstream equipment (never rely on arrow direction alone; use undirected -[:CONNECTED_TO]- only for general connectivity); "
        "Repair nodes are already temporary repairs (use r.closed = false for open repairs, NEVER filter r.condition = 'temporary'); in factual cross-table Cypher mentioning repairs (area, hours, cost, risk, tag, closed), ALWAYS traverse (:Work)-[:HAS_REPAIR]-(r:Repair) or (r:Repair)-[:ON_EQUIPMENT]-(:Equipment) — but NEVER run Cypher over Repair+Work when asked whether repairs are closed, fixed, resolved, safe, compliant, approved, prioritized, urgent, in-scope/covered without a named scope option, or recommended for action (return action='unsupported' or 'clarify' instead); "
        "native booleans (true/false); string enums use exact casing from Table Schema (e.g. Order.status='At Risk'/'In Transit'/'On Hand'/'Ordered', Permit.status='draft_planned'/'issued', Work.risk='High', Signal.status='critical_exceedance', Handback.status='evidence_incomplete'; NEVER filter Work.status='active'); "
        "list membership via IN ['a', 'b'] is allowed; for entity-listing Cypher queries include identifying fields (s.id for Setup, w.id for Work, e.tag for Equipment, r.id for Repair, a.id for Activity, p.id for Permit, and area on Work/Setup/Equipment/Permit/Activity; keep s.id and s.area/w.area on Setup-to-Work row listings, while counts, totals, or averages by area still omit s.id) with RETURN DISTINCT and LIMIT 100; for grouped totals/counts/averages by area/trade/kind, OMIT per-row IDs like s.id so Cypher actually aggregates per group (e.g. WITH DISTINCT s RETURN s.area, sum(s.cost) AS total_cost, sum(s.hours) AS total_hours); "
        "when summing or averaging across a multi-table join, ALWAYS deduplicate the summed node first (e.g. WITH DISTINCT w RETURN sum(w.cost) AS total_cost) so joins never double-count, and alias USD totals with 'cost' in the name so currency formatting applies; "
        "no UNWIND, EXISTS/COUNT/COLLECT subqueries, CASE, or comprehensions; every WITH and RETURN projection item MUST be only a bare variable, a property (e.g. w.id), or count/sum/avg/min/max/collect(...) — NEVER literals, arithmetic, size(), coalesce(), CASE, or any other function or expression; NEVER alias RETURN columns as 'start' or 'finish' or use inline {start: ...} (use a.start AS start_shift, a.finish AS finish_shift); max 3 hops on variable-length paths; "
        "for Setup joins ALWAYS traverse (s:Setup)-[:FOR_REQUEST]-(w:Work) and (s:Setup)-[:FOR_EQUIPMENT]-(e:Equipment) with lowercase s.kind in {'scaffold','isolation','access'} (NEVER compare w.id = s.request or e.tag = s.tag; when aggregating Setup cost/hours by area alongside linked Work counts in Cypher, ALWAYS use two-stage aggregation: WITH s, count(DISTINCT w) AS work_count RETURN s.area AS area, sum(s.cost) AS total_cost, sum(s.hours) AS total_hours, sum(work_count) AS linked_work — NEVER return un-summed per-Setup rows with s.id); "
        "never join Permit directly to Work or use Permit-[:ON_EQUIPMENT] in a Work query: ALWAYS join Permit to Work through Activity and Equipment via (p:Permit)-[:FOR_ACTIVITY]-(a:Activity)-[:ON_EQUIPMENT]-(e:Equipment)-[:ON_EQUIPMENT]-(w:Work); "
        "on multi-turn cross-table follow-ups, you MAY reference ONLY the server-bound parameter names listed in prior_params (scalar: $prior_tag, $prior_area, $prior_activity, $prior_setup_id, $prior_order_id, $selected_sheet, $selected_envelope; list: $prior_tags via e.tag IN $prior_tags) — never invent unbound $params."
    )
    return "\n".join(lines)
