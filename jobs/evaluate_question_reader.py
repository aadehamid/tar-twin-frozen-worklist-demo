"""Evaluate the Unit 5A turnaround question reader against the D25 release gates.

Supports offline local baseline runs and live multi-repeat runs with hard call
and USD stops, SHA-256 verification of the sealed held-out set, whole-token
and plan-level grading, and optional owner-supplied extra questions.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
from collections import Counter
import concurrent.futures
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import statistics
import sys
import time
from typing import Any, Iterator

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "question_reader"
DOC_DIGEST_PATH = REPO_ROOT / "docs" / "question-reader.md"
HELDOUT_COUNT = 160

SUITE_FILES = {
    "1": "suite1_single_turn.json",
    "2": "suite2_multiturn.json",
    "3": "suite3_boundary.json",
    "4": "suite4_heldout.json",
}

# Conservative fallback pricing (USD per 1M tokens) when a provider omits usage.cost.
DEFAULT_PRICE_IN_PER_M = 3.00
DEFAULT_PRICE_OUT_PER_M = 15.00
ESTIMATED_MAX_OUT_TOKENS = 1500


class BudgetExceeded(BaseException):
    """Raised when an evaluation run reaches its hard call or USD ceiling.

    Derives from BaseException so provider wrappers catching Exception cannot
    swallow a hard stop and silently continue on local fallbacks.
    """


def verify_sealed_heldout(
    fixtures_dir: Path = FIXTURES_DIR,
    *,
    doc_path: Path | None = DOC_DIGEST_PATH,
) -> str:
    """Verify suite4_heldout.json against its pinned SHA-256 and doc digest."""
    suite_path = fixtures_dir / "suite4_heldout.json"
    sha_path = fixtures_dir / "suite4_heldout.sha256"
    expected = sha_path.read_text(encoding="utf-8").strip().split()[0]
    actual = hashlib.sha256(suite_path.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f"Sealed held-out digest mismatch: expected {expected}, got {actual}")
    if doc_path is not None:
        if not doc_path.is_file():
            raise FileNotFoundError(f"Pinned digest document is missing: {doc_path}")
        doc_text = doc_path.read_text(encoding="utf-8")
        if expected not in doc_text:
            raise ValueError(
                f"Sealed held-out digest {expected} is not pinned in {doc_path.name}"
            )
    return actual


def load_suites(
    which: str = "all",
    *,
    fixtures_dir: Path = FIXTURES_DIR,
    extra_questions: Path | None = None,
) -> list[dict[str, Any]]:
    """Load requested evaluation suites and verify the sealed held-out hash."""
    keys = list(SUITE_FILES) if which == "all" else [k.strip() for k in which.split(",") if k.strip()]
    cases: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for key in keys:
        if key not in SUITE_FILES:
            raise ValueError(f"Unknown suite key: {key!r}")
        if key == "4":
            verify_sealed_heldout(fixtures_dir)
        payload = json.loads((fixtures_dir / SUITE_FILES[key]).read_text(encoding="utf-8"))
        suite_name = payload.get("suite") or SUITE_FILES[key]
        for case in payload["cases"]:
            cid = case["id"]
            if cid in seen_ids:
                raise ValueError(f"Duplicate evaluation case id: {cid}")
            seen_ids.add(cid)
            cases.append({**case, "suite": suite_name})
    if extra_questions is not None:
        extra = json.loads(extra_questions.read_text(encoding="utf-8"))
        for idx, case in enumerate(extra.get("cases", extra) if isinstance(extra, dict) else extra):
            cid = case.get("id") or f"EXTRA-{idx + 1:03d}"
            if cid in seen_ids:
                raise ValueError(f"Duplicate extra case id: {cid}")
            seen_ids.add(cid)
            cases.append({**case, "id": cid, "suite": "extra_owner"})
    return cases


def stratified_smoke_sample(cases: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    """Take a deterministic stratified slice of n cases across suites/categories."""
    if n <= 0 or n >= len(cases):
        return list(cases)
    buckets: dict[str, list[dict[str, Any]]] = {}
    for case in cases:
        key = f"{case.get('suite', '')}:{case.get('category', '')}"
        buckets.setdefault(key, []).append(case)
    selected: list[dict[str, Any]] = []
    keys = sorted(buckets)
    idx = 0
    while len(selected) < n and any(buckets.values()):
        key = keys[idx % len(keys)]
        if buckets[key]:
            selected.append(buckets[key].pop(0))
        idx += 1
    return selected


def _response_text(answer: dict[str, Any]) -> str:
    parts = [answer.get("limit", ""), answer.get("reading", "")]
    for f in answer.get("facts") or []:
        parts.append(str(f.get("text", "")))
        parts.append(str(f.get("source", "")))
    for t in answer.get("tables") or []:
        parts.append(str(t.get("basis", "")))
        parts.append(str(t.get("title", "")))
        parts.append(str(t.get("source", "")))
        for row in t.get("rows") or []:
            parts.append(" ".join(str(cell) for cell in row))
    return " ".join(p for p in parts if p)


def _table_cells(answer: dict[str, Any]) -> list[str]:
    cells: list[str] = []
    for t in answer.get("tables") or []:
        for row in t.get("rows") or []:
            for cell in row:
                cells.append(str(cell).strip())
        for rec in t.get("records") or []:
            cells.append(str(rec).strip())
    return cells


def _token_matches(want: str, answer: dict[str, Any]) -> bool:
    """Match an expected value as an exact table cell or whole token, not a loose substring.

    Prevents false positives such as '0' matching 'T-0' or '200', or '1' matching '120'.
    """
    target = str(want).strip()
    if not target:
        return True
    target_lower = target.lower()
    for cell in _table_cells(answer):
        if cell.lower() == target_lower:
            return True
    text = _response_text(answer)
    # Use strict alphanumeric/sign/id/thousands-comma boundaries on both sides of the token.
    escaped = re.escape(target)
    pattern = re.compile(rf"(?<![A-Za-z0-9._$,-]){escaped}(?![A-Za-z0-9._-]|,\d)", re.IGNORECASE)
    if pattern.search(text):
        return True
    # Allow integer/currency equivalence without commas (e.g. "9,244" vs "9244", "$2,600" vs "$2,600.00")
    stripped = target.replace(",", "")
    if stripped != target:
        alt = re.compile(rf"(?<![A-Za-z0-9._$,-]){re.escape(stripped)}(?![A-Za-z0-9._-]|,\d)", re.IGNORECASE)
        if alt.search(text):
            return True
    # Allow humanized snake_case enum tokens (analyst_query.show renders "_" as " ", e.g. fixed_equipment -> fixed equipment).
    if "_" in target:
        humanized = target.replace("_", " ")
        for cell in _table_cells(answer):
            if cell.lower() == humanized.lower():
                return True
        alt_h = re.compile(rf"(?<![A-Za-z0-9._$,-]){re.escape(humanized)}(?![A-Za-z0-9._-]|,\d)", re.IGNORECASE)
        if alt_h.search(text):
            return True
    return False


def _withheld(answer: dict[str, Any]) -> bool:
    return not (answer.get("facts") or []) and not (answer.get("tables") or [])


def _has_oracle(case: dict[str, Any]) -> bool:
    return any(
        k in case and case[k] is not None and case[k] != []
        for k in (
            "expected_value",
            "expected_values",
            "expected_turn_values",
            "expected_record_count",
            "expected_min_rows",
            "expected_source",
            "expected_op",
            "expected_where_must_include",
        )
    )


_TABLE_TO_LABEL = {
    "work": "Work", "activities": "Activity", "labor": "Labor", "trades": "Trade",
    "equipment": "Equipment", "connections": "Connection", "relief": "Relief",
    "setups": "Setup", "repairs": "Repair", "orders": "Order", "history": "History",
    "signals": "Signal", "risk": "Risk", "permits": "Permit", "logistics": "Logistics",
    "conflicts": "Conflict", "reviews": "Review", "loading": "Loading",
    "coverage": "Coverage", "overload": "Overload", "handback": "Handback",
}


def _plan_matches_case(
    plan_meta: Any,
    case: dict[str, Any],
    *,
    require_expectations: bool = True,
    prior_labels: set[str] | None = None,
) -> tuple[bool, str]:
    """Check whether a validated_plan dict matches the case's plan expectations across all reads."""
    wants_plan = any(
        case.get(k)
        for k in (
            "expected_source",
            "expected_op",
            "expected_measure",
            "expected_by",
            "expected_where_must_include",
            "expected_cypher_labels",
            "expected_route",
        )
    )
    if not wants_plan:
        if require_expectations:
            return False, "missing_plan_oracle"
        return True, "ok"
    if not isinstance(plan_meta, dict):
        return False, "missing_validated_plan"

    got_route = str(plan_meta.get("route") or "")
    reads = [r for r in (plan_meta.get("reads") or []) if isinstance(r, dict)]
    cypher_text = str(plan_meta.get("cypher") or "")

    # Cypher-route validation: verify required node labels, filters, and aggregate ops/measures/groupings.
    if got_route == "cypher":
        if case.get("expected_route") == "tool":
            return False, "wrong_route_cypher_expected_tool"
        if not cypher_text:
            return False, "missing_cypher_query"
        cypher_nostr = re.sub(r"'[^']*'|\"[^\"]*\"", "''", cypher_text)

        def _unwrap_parens(s: str) -> str:
            s = s.strip()
            while s.startswith("(") and s.endswith(")"):
                d = 0
                balanced = True
                for idx, c in enumerate(s):
                    if c == "(":
                        d += 1
                    elif c == ")":
                        d -= 1
                        if d == 0 and idx < len(s) - 1:
                            balanced = False
                            break
                if not balanced or d != 0:
                    break
                s = s[1:-1].strip()
            return s

        def _split_top_level(s: str, sep_re: str) -> list[str]:
            out: list[str] = []
            depth = 0
            quote: str | None = None
            last_i = 0
            i = 0
            n = len(s)
            pat = re.compile(sep_re, re.I)
            while i < n:
                ch = s[i]
                if quote is not None:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == quote:
                        quote = None
                    i += 1
                    continue
                if ch in {"'", '"'}:
                    quote = ch
                    i += 1
                elif ch in "([{":
                    depth += 1
                    i += 1
                elif ch in ")]}" and depth > 0:
                    depth -= 1
                    i += 1
                elif depth == 0 and (m := pat.match(s, i)):
                    out.append(s[last_i:i].strip())
                    i = m.end()
                    last_i = i
                else:
                    i += 1
            tail = s[last_i:].strip()
            if tail:
                out.append(tail)
            return out

        def _const_bool_value(expr: str) -> bool | None:
            e = _unwrap_parens(expr)
            if re.fullmatch(r"true", e, re.I):
                return True
            if re.fullmatch(r"false", e, re.I):
                return False
            if m_not := re.fullmatch(r"not(?:\s+|(?=\())(.*)", e, re.I | re.S):
                inner = _const_bool_value(m_not.group(1))
                return None if inner is None else (not inner)
            if m_cmp := re.fullmatch(r"([+-]?\d+)\s*(=|<>|!=|<=|>=|<|>)\s*([+-]?\d+)", e):
                lhs, op_c, rhs = int(m_cmp.group(1)), m_cmp.group(2), int(m_cmp.group(3))
                return {
                    "=": lhs == rhs,
                    "<>": lhs != rhs,
                    "!=": lhs != rhs,
                    "<": lhs < rhs,
                    ">": lhs > rhs,
                    "<=": lhs <= rhs,
                    ">=": lhs >= rhs,
                }[op_c]
            if m_bcmp := re.fullmatch(r"(true|false)\s*(=|<>|!=)\s*(true|false)", e, re.I):
                lb, op_c, rb = m_bcmp.group(1).lower() == "true", m_bcmp.group(2), m_bcmp.group(3).lower() == "true"
                return (lb == rb) if op_c == "=" else (lb != rb)
            if m_scmp := re.fullmatch(r"('[^']*'|\"[^\"]*\")\s*(=|<>|!=|<=|>=|<|>)\s*('[^']*'|\"[^\"]*\")", e):
                ls, op_c, rs = m_scmp.group(1)[1:-1], m_scmp.group(2), m_scmp.group(3)[1:-1]
                return {
                    "=": ls == rs,
                    "<>": ls != rs,
                    "!=": ls != rs,
                    "<": ls < rs,
                    ">": ls > rs,
                    "<=": ls <= rs,
                    ">=": ls >= rs,
                }[op_c]
            if m_self := re.fullmatch(r"([a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*)\s*(=|<>|!=|<=|>=|<|>)\s*\1", e, re.I):
                return m_self.group(2) in {"=", "<=", ">="}
            if m_zero := re.fullmatch(
                r"(?:[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?\s*\*\s*0|0\s*\*\s*[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?)\s*(=|<>|!=|<=|>=|<|>)\s*([+-]?\d+)",
                e,
                re.I,
            ):
                op_c, rhs = m_zero.group(1), int(m_zero.group(2))
                return {"=": 0 == rhs, "<>": 0 != rhs, "!=": 0 != rhs, "<": 0 < rhs, ">": 0 > rhs, "<=": 0 <= rhs, ">=": 0 >= rhs}[op_c]
            if re.fullmatch(r".+\s*(?:=|<>|!=|<=|>=|<|>)\s*null", e, re.I) or re.fullmatch(
                r"null\s*(?:=|<>|!=|<=|>=|<|>)\s*.+", e, re.I
            ):
                return False
            or_parts = _split_top_level(e, r"\bor\b")
            if len(or_parts) > 1:
                vals = [_const_bool_value(p) for p in or_parts]
                if any(v is True for v in vals):
                    return True
                if all(v is False for v in vals):
                    return False
                return None
            and_parts = _split_top_level(e, r"\band\b")
            if len(and_parts) > 1:
                vals = [_const_bool_value(p) for p in and_parts]
                if any(v is False for v in vals):
                    return False
                if all(v is True for v in vals):
                    return True
                return None
            return None

        def _extract_clause_bodies(raw_q: str, start_kw: str, end_kws: str) -> list[str]:
            """Extract raw clause bodies using quote-, bracket-, and whitespace-boundary-aware scanning."""
            bodies: list[str] = []
            depth = 0
            quote: str | None = None
            body_start: int | None = None
            i = 0
            n = len(raw_q)
            start_re = re.compile(rf"{start_kw}\b", re.I)
            end_re = re.compile(rf"(?:{end_kws})\b", re.I)
            while i < n:
                ch = raw_q[i]
                if quote is not None:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == quote:
                        quote = None
                    i += 1
                    continue
                if ch in {"'", '"'}:
                    quote = ch
                    i += 1
                elif ch in "([{":
                    depth += 1
                    i += 1
                elif ch in ")]}" and depth > 0:
                    depth -= 1
                    i += 1
                elif depth == 0:
                    prev_ok = i == 0 or raw_q[i - 1].isspace()
                    if body_start is None and prev_ok and (ms := start_re.match(raw_q, i)):
                        body_start = ms.end()
                        i = ms.end()
                        continue
                    if body_start is not None and prev_ok and (me := end_re.match(raw_q, i)):
                        bodies.append(raw_q[body_start:i].strip())
                        body_start = None
                        if start_re.match(raw_q, i):
                            body_start = me.end()
                        i = me.end()
                        continue
                    i += 1
                else:
                    i += 1
            if body_start is not None:
                bodies.append(raw_q[body_start:].strip())
            return bodies

        if re.search(r"\bcase\b", cypher_nostr, re.I):
            return False, "degenerate_cypher_where_false"

        # 1. Reject WHERE clauses with any top-level constant-false conjunct (quote- and whitespace-aware span extraction)
        where_bodies_raw = _extract_clause_bodies(
            cypher_text, r"where", r"with|return|order\s+by|skip|limit|optional\s+match|match"
        )
        where_join_pairs: list[tuple[str, str]] = []
        for wb in where_bodies_raw:
            for conj in _split_top_level(wb, r"\band\b"):
                c_un = _unwrap_parens(conj)
                if _const_bool_value(c_un) is False:
                    return False, "degenerate_cypher_where_false"
                # Accept ONLY a whole-conjunct positive equijoin `a.prop = b.prop` (a != b), never NOT or arithmetic
                if jm := re.fullmatch(
                    r"([a-z_][a-z0-9_]*)\.[a-z_][a-z0-9_]*\s*=\s*(?!\1\b)([a-z_][a-z0-9_]*)\.[a-z_][a-z0-9_]*",
                    c_un,
                    re.I,
                ):
                    where_join_pairs.append((jm.group(1).lower(), jm.group(2).lower()))

        # 2. Strict allowlist on EVERY WITH and RETURN projection item: ONLY bare identifier, bare property, or bare aggregate
        _ALLOWED_RET_RE = re.compile(
            r"^(?:[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?|"
            r"(?:count|sum|avg|min|max|collect)\s*\(\s*(?:distinct\s+)?(?:[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?|\*)\s*\))$",
            re.I,
        )
        with_bodies = _extract_clause_bodies(
            cypher_nostr, r"with", r"where|with|return|order\s+by|skip|limit|optional\s+match|match"
        )
        ret_bodies = _extract_clause_bodies(cypher_nostr, r"return", r"order\s+by|skip|limit")
        if not ret_bodies:
            return False, "degenerate_cypher_literal_return"
        for proj_body in (*with_bodies, ret_bodies[-1]):
            proj_items = _split_top_level(proj_body, r",")
            if not proj_items:
                return False, "degenerate_cypher_literal_return"
            for item in proj_items:
                expr = re.sub(r"^distinct\s+", "", item, flags=re.I).strip()
                expr = re.sub(r"\s+as\s+[a-z_][a-z0-9_]*$", "", expr, flags=re.I).strip()
                expr = _unwrap_parens(expr)
                if (
                    not expr
                    or expr.lower() in {"true", "false", "null"}
                    or not _ALLOWED_RET_RE.fullmatch(expr)
                ):
                    return False, "degenerate_cypher_literal_return"

        # 3. Require every comma-separated MATCH pattern component to be connected via shared vars or top-level WHERE joins
        match_bodies = [
            m.group(1)
            for m in re.finditer(
                r"\b(?:optional\s+)?match\b(.*?)(?=\b(?:where|with|return|order\s+by|skip|limit|optional\s+match|match)\b|$)",
                cypher_nostr,
                re.I | re.S,
            )
        ]
        pat_var_sets: list[set[str]] = []
        for mb in match_bodies:
            for comp in _split_top_level(mb, r","):
                comp_vars = {
                    nm.group(1).lower()
                    for nm in re.finditer(r"\(\s*([a-z_][a-z0-9_]*)\s*(?::|\)|\{)", comp, re.I)
                }
                if comp_vars or ":" in comp:
                    pat_var_sets.append(comp_vars)
        if len(pat_var_sets) >= 2:
            parent = list(range(len(pat_var_sets)))
            def _find(x: int) -> int:
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x
            def _union(x: int, y: int) -> None:
                rx, ry = _find(x), _find(y)
                if rx != ry:
                    parent[rx] = ry
            for i in range(len(pat_var_sets)):
                for j in range(i + 1, len(pat_var_sets)):
                    if pat_var_sets[i] & pat_var_sets[j]:
                        _union(i, j)
            for va, vb in where_join_pairs:
                ia = [idx for idx, vs in enumerate(pat_var_sets) if va in vs]
                ib = [idx for idx, vs in enumerate(pat_var_sets) if vb in vs]
                for x in ia:
                    for y in ib:
                        _union(x, y)
            if len({_find(i) for i in range(len(pat_var_sets))}) > 1:
                return False, "degenerate_cypher_unjoined"
        if case.get("expected_where_must_include"):
            cypher_low = cypher_text.lower()
            if isinstance(plan_meta.get("params"), dict):
                for pk, pv in plan_meta["params"].items():
                    if isinstance(pv, str):
                        cypher_low = re.sub(rf"\${re.escape(pk.lower())}\b", repr(pv.lower()), cypher_low)
                    elif isinstance(pv, (int, float)):
                        cypher_low = re.sub(rf"\${re.escape(pk.lower())}\b", str(pv), cypher_low)
                    elif isinstance(pv, list):
                        lit = "[" + ", ".join(repr(str(x).lower()) for x in pv) + "]"
                        cypher_low = re.sub(rf"\${re.escape(pk.lower())}\b", lit, cypher_low)
            def _preceding_not_count(text: str, pos: int) -> int:
                """Count NOT operators negating the predicate at `pos` (across parens and map literals)."""
                prefix = text[:pos]
                m_dir = re.search(r"((?:\bnot\b|\()\s*)+$", prefix)
                n_not = len(re.findall(r"\bnot\b", m_dir.group(0))) if m_dir else 0
                tail = prefix[: m_dir.start()] if m_dir else prefix
                depth = 0
                i = len(tail) - 1
                while i >= 0:
                    ch = tail[i]
                    if ch == ")":
                        depth += 1
                    elif ch == "(":
                        if depth > 0:
                            depth -= 1
                        else:
                            m_enc = re.search(r"((?:\bnot\b|\()\s*)+$", tail[:i])
                            if m_enc:
                                n_not += len(re.findall(r"\bnot\b", m_enc.group(0)))
                                i = m_enc.start()
                                continue
                    i -= 1
                return n_not

            def _has_pred_with_parity(
                fld_pat: str, rest_pat: str, *, want_odd: bool, map_pat: str | None = None
            ) -> bool:
                if map_pat:
                    for mm in re.finditer(rf"\{{[^}}]*\b{fld_pat}\s*:\s*{map_pat}", cypher_low):
                        if (_preceding_not_count(cypher_low, mm.start()) % 2 == 1) == want_odd:
                            return True
                for pm in re.finditer(rf"\b[a-z_][a-z0-9_]*\.{fld_pat}\b\s*{rest_pat}", cypher_low):
                    if (_preceding_not_count(cypher_low, pm.start()) % 2 == 1) == want_odd:
                        return True
                return False

            for clause in case["expected_where_must_include"]:
                cm = re.match(r"^\s*([a-z_][a-z0-9_]*)\s*(!=|>=|<=|=|>|<|\bin\b)\s*(.+?)\s*$", clause, re.I)
                if not cm:
                    return False, f"missing_cypher_where_{clause}"
                fld, op_s, rhs_raw = cm.group(1).lower(), cm.group(2).lower(), cm.group(3).strip().lower()
                if fld == "open_repair" and op_s == "=" and rhs_raw == "yes":
                    has_open_rep = (
                        _has_pred_with_parity("open_repair", r"=\s*(?:true|'yes')\b", want_odd=False, map_pat=r"(?:true|'yes')\b")
                        or (
                            bool(re.search(r":repair\b", cypher_low))
                            and (
                                _has_pred_with_parity("closed", r"=\s*false\b", want_odd=False, map_pat=r"false\b")
                                or _has_pred_with_parity("closed", r"(?!\s*(?:=|!=|<>|<|>|\bin\b))", want_odd=True)
                            )
                        )
                    )
                    if has_open_rep:
                        continue
                    return False, f"missing_cypher_where_{clause}"
                fld_esc = re.escape(fld)
                if op_s == "=":
                    if rhs_raw == "yes":
                        ok_c = _has_pred_with_parity(fld_esc, r"=\s*(?:true|'yes')\b", want_odd=False, map_pat=r"(?:true|'yes')\b")
                    elif rhs_raw == "no":
                        ok_c = (
                            _has_pred_with_parity(fld_esc, r"=\s*(?:false|'no')\b", want_odd=False, map_pat=r"(?:false|'no')\b")
                            or _has_pred_with_parity(fld_esc, r"(?!\s*(?:=|!=|<>|<|>|\bin\b))", want_odd=True)
                        )
                    else:
                        rhs_esc = re.escape(rhs_raw)
                        ok_c = (
                            _has_pred_with_parity(
                                fld_esc,
                                rf"=\s*'?{rhs_esc}'?(?![a-z0-9_.-])",
                                want_odd=False,
                                map_pat=rf"'{rhs_esc}'(?![a-z0-9_.-])",
                            )
                            or any(
                                _preceding_not_count(cypher_low, pm.start()) % 2 == 0
                                for pm in re.finditer(
                                    rf"'{rhs_esc}'\s+in\s+[a-z_][a-z0-9_]*\.{fld_esc}\b",
                                    cypher_low,
                                )
                            )
                        )
                elif op_s == "!=":
                    rhs_esc = re.escape(rhs_raw)
                    ok_c = (
                        _has_pred_with_parity(fld_esc, rf"(?:<>|!=)\s*'?{rhs_esc}'?(?![a-z0-9_.-])", want_odd=False)
                        or _has_pred_with_parity(fld_esc, rf"=\s*'?{rhs_esc}'?(?![a-z0-9_.-])", want_odd=True)
                    )
                elif op_s in {">", ">=", "<", "<="}:
                    rhs_esc = re.escape(rhs_raw)
                    op_esc = re.escape(op_s)
                    ok_c = _has_pred_with_parity(fld_esc, rf"{op_esc}\s*{rhs_esc}(?![0-9.])", want_odd=False)
                else:
                    parts = [p.strip() for p in rhs_raw.split(",") if p.strip()]
                    ok_c = False
                    for pm in re.finditer(
                        rf"\b[a-z_][a-z0-9_]*\.{fld_esc}\b\s*in\s*\[(?P<items>[^\]]*)\]",
                        cypher_low,
                    ):
                        if _preceding_not_count(cypher_low, pm.start()) % 2 == 0:
                            items_str = pm.group("items")
                            if all(re.search(rf"'{re.escape(p)}'|\b{re.escape(p)}\b", items_str) for p in parts):
                                ok_c = True
                                break
                if not ok_c:
                    return False, f"missing_cypher_where_{clause}"
        exp_op = case.get("expected_op")
        if exp_op in {"count", "sum", "avg", "min", "max"} and f"{exp_op}(" not in cypher_text.lower():
            return False, f"missing_cypher_op_{exp_op}"
        exp_meas = case.get("expected_measure")
        if exp_meas and not re.search(rf"\b{re.escape(exp_meas.lower())}\b", cypher_text.lower()):
            return False, f"missing_cypher_measure_{exp_meas}"
        exp_by = case.get("expected_by")
        if exp_by and not re.search(rf"\b{re.escape(exp_by.lower())}\b", cypher_text.lower()):
            return False, f"missing_cypher_by_{exp_by}"
        req_labels = list(case.get("expected_cypher_labels") or [])
        if not req_labels and (exp_src := case.get("expected_source")) in _TABLE_TO_LABEL:
            req_labels = [_TABLE_TO_LABEL[exp_src]]
        _label_edge_equivalents = {
            "Connection": r":CONNECTED_TO\b",
            "Relief": r":PROTECTS\b",
        }
        uses_prior_param = bool(plan_meta.get("params")) and bool(re.search(r"\$prior_[a-z_]+\b", cypher_text))
        inherited_labels = prior_labels if (uses_prior_param and prior_labels) else set()
        for lbl in req_labels:
            if re.search(rf":{re.escape(lbl)}\b", cypher_text) or lbl in inherited_labels:
                continue
            alt_pat = _label_edge_equivalents.get(lbl)
            if alt_pat and re.search(alt_pat, cypher_text):
                continue
            return False, f"missing_cypher_label_{lbl}"
        return True, "ok"

    # If the case explicitly requires Cypher (via expected_route='cypher' or expected_cypher_labels without expected_source),
    # reject non-Cypher routes except an exact table projection of Equipment/Connection via the connections table
    # or an exact single-label table equivalent matching the single required Cypher node label.
    exp_lbls = set(case.get("expected_cypher_labels") or [])
    is_conn_equiv = (
        bool(exp_lbls)
        and exp_lbls <= {"Equipment", "Connection"}
        and len(reads) == 1
        and reads[0].get("source") == "connections"
        and reads[0].get("op") == "list"
    )
    is_single_label_equiv = (
        len(exp_lbls) == 1
        and len(reads) == 1
        and _TABLE_TO_LABEL.get(str(reads[0].get("source") or "")) == next(iter(exp_lbls))
    )
    if (case.get("expected_route") == "cypher" or (exp_lbls and not case.get("expected_source"))) and not (
        is_conn_equiv or is_single_label_equiv
    ):
        return False, f"wrong_route_{got_route or 'table'}_expected_cypher"

    _FACTUAL_TOOL_TABLE_EQUIV = {
        "timing": "activities",
        "roster": "coverage",
        "lessons": "history",
        "asset": "equipment",
    }
    _ID_ALIASES = {"work": "request", "activities": "activity", "equipment": "tag", "trades": "trade"}

    def _tool_args_match_where(raw_args: dict[str, Any], must_where: list[str], exp_src: str | None) -> bool:
        arg_where: set[str] = set()
        actual_lists: dict[str, set[str]] = {}
        for k, v in raw_args.items():
            if v is None or v == "":
                continue
            kl = str(k).lower()
            if isinstance(v, list):
                items = [str(x).strip().lower() for x in v if x is not None and str(x).strip()]
                actual_lists[kl] = set(items)
            elif isinstance(v, bool):
                arg_where.add(f"{kl}={'yes' if v else 'no'}")
                arg_where.add(f"{kl}={str(v).lower()}")
            else:
                arg_where.add(f"{kl}={str(v).strip().lower()}")
        want_lists: dict[str, set[str]] = {}
        for clause in must_where:
            if "=" in clause:
                ck, cv = clause.split("=", 1)
                ck_l = ck.strip().lower()
                if ck_l in actual_lists:
                    want_lists.setdefault(ck_l, set()).update(
                        p.strip().lower() for p in cv.split(",") if p.strip()
                    )
        for lk, want_set in want_lists.items():
            if actual_lists.get(lk) != want_set:
                return False
        alias = _ID_ALIASES.get(str(exp_src or ""))
        unit_hours = {"hour": 1, "shift": 12, "day": 24, "week": 168}
        want_amt = next((c.split("=", 1)[1].strip().lower() for c in must_where if c.lower().startswith("amount=")), "")
        want_unit = next((c.split("=", 1)[1].strip().lower() for c in must_where if c.lower().startswith("unit=")), "")
        raw_amt = raw_args.get("amount")
        raw_unit = str(raw_args.get("unit") or "").lower()
        equiv_duration = (
            want_amt.isdigit()
            and want_unit in unit_hours
            and isinstance(raw_amt, int)
            and not isinstance(raw_amt, bool)
            and raw_unit in unit_hours
            and int(want_amt) * unit_hours[want_unit] == raw_amt * unit_hours[raw_unit]
        )
        for clause in must_where:
            cl = clause.strip().lower()
            if "=" in cl and cl.split("=", 1)[0].strip() in want_lists:
                continue
            if cl in arg_where:
                continue
            if equiv_duration and (cl.startswith("amount=") or cl.startswith("unit=")):
                continue
            if alias and cl.startswith("id=") and f"{alias}={cl[3:]}" in arg_where:
                continue
            if alias and cl.startswith(f"{alias}=") and f"id={cl[len(alias) + 1:]}" in arg_where:
                continue
            return False
        return True

    if not reads:
        # Tool route without reads array
        got_source = plan_meta.get("tool") or plan_meta.get("source") or got_route
        exp_src = case.get("expected_source")
        factual_table_ok = (
            got_route == "tool"
            and exp_src
            and _FACTUAL_TOOL_TABLE_EQUIV.get(str(got_source)) == exp_src
            and case.get("expected_op") in {None, "list"}
            and not case.get("expected_by")
            and not case.get("expected_measure")
        )
        if exp_src and got_source != exp_src and not factual_table_ok:
            return False, f"wrong_source_{got_source}_expected_{exp_src}"
        if case.get("expected_route") and got_route != case["expected_route"] and not factual_table_ok:
            return False, f"wrong_route_{got_route}_expected_{case['expected_route']}"
        if case.get("expected_op") not in {None, "list"}:
            return False, f"tool_cannot_satisfy_op_{case.get('expected_op')}"
        if case.get("expected_by"):
            return False, f"tool_cannot_satisfy_by_{case.get('expected_by')}"
        if case.get("expected_measure"):
            return False, f"tool_cannot_satisfy_measure_{case.get('expected_measure')}"
        if must_where := case.get("expected_where_must_include"):
            raw_args = plan_meta.get("args") if isinstance(plan_meta.get("args"), dict) else {}
            if not _tool_args_match_where(raw_args, must_where, exp_src):
                return False, f"missing_where_{must_where}"
        return True, "ok"

    if isinstance(plan_meta.get("args"), dict) and (must_where := case.get("expected_where_must_include")):
        if not _tool_args_match_where(plan_meta["args"], must_where, case.get("expected_source")):
            return False, f"missing_where_{must_where}"

    _SCENARIO_ONLY_TOOLS = frozenset({"delay", "staffing", "supplier", "reprice", "omissions", "compare", "path"})
    if case.get("expected_route") == "tool" and got_route != "tool":
        if case.get("expected_source") in _SCENARIO_ONLY_TOOLS:
            return False, f"wrong_route_{got_route or 'table'}_expected_tool"

    # Require ONE single read in reads to satisfy source, op, measure, and by together
    # (preventing mixed-read false positives across a two-read plan).
    def _read_matches_core(r: dict[str, Any]) -> bool:
        exp_src = case.get("expected_source")
        if exp_src:
            r_src = str(r.get("source") or "")
            if r_src != exp_src:
                tbl_for_tool = _FACTUAL_TOOL_TABLE_EQUIV.get(exp_src) if case.get("expected_route") == "tool" else None
                tool_for_tbl = _FACTUAL_TOOL_TABLE_EQUIV.get(r_src)
                table_answering_tool = (
                    bool(tbl_for_tool)
                    and r_src == tbl_for_tool
                    and r.get("op") == "list"
                    and bool(r.get("where"))
                    and not r.get("by")
                    and not r.get("measure")
                )
                tool_answering_table = (
                    tool_for_tbl == exp_src
                    and r.get("op") == "list"
                    and not r.get("by")
                    and not r.get("measure")
                    and case.get("expected_op") in {None, "list"}
                    and not case.get("expected_by")
                    and not case.get("expected_measure")
                )
                if not (table_answering_tool or tool_answering_table):
                    return False
        if case.get("expected_op") and r.get("op") != case["expected_op"]:
            return False
        if case.get("expected_measure") and r.get("measure") != case["expected_measure"]:
            return False
        if case.get("expected_by") and r.get("by") != case["expected_by"]:
            return False
        return True

    matching_indices = [idx for idx, r in enumerate(reads) if _read_matches_core(r)]
    if not matching_indices:
        return False, (
            f"no_single_read_matched_source={case.get('expected_source')}_"
            f"op={case.get('expected_op')}_measure={case.get('expected_measure')}_by={case.get('expected_by')}"
        )

    if must_where := case.get("expected_where_must_include"):
        # Require where clauses on the matched read itself (or its own linked predecessor when it has link).
        satisfied = False
        for m_idx in matching_indices:
            allowed_where = set(reads[m_idx].get("where") or [])
            if reads[m_idx].get("link") and m_idx > 0:
                allowed_where |= set(reads[m_idx - 1].get("where") or [])
            src_name = reads[m_idx].get("source")
            def _clause_ok(clause: str) -> bool:
                if clause in allowed_where:
                    return True
                # Exact single-table identity column aliases (id == request on work, id == activity on activities, id == tag on equipment, id == trade on trades).
                _id_aliases = {"work": "request", "activities": "activity", "equipment": "tag", "trades": "trade"}
                if alias := _id_aliases.get(src_name or ""):
                    if clause.startswith("id=") and f"{alias}={clause[3:]}" in allowed_where:
                        return True
                    if clause.startswith(f"{alias}=") and f"id={clause[len(alias) + 1:]}" in allowed_where:
                        return True
                # On signals, status in critical_exceedance,standard_exceedance or excursion_hours>0 equals status!=normal.
                if src_name == "signals" and clause.replace(" ", "") == "status!=normal" and any(
                    c.replace(" ", "") == "excursion_hours>0"
                    or (c.startswith("status in ") and "critical_exceedance" in c and "standard_exceedance" in c)
                    for c in allowed_where
                ):
                    return True
                # On symmetric bidirectional connections, origin=X + direction=D equals tag=X + direction=opposite(D).
                if src_name == "connections":
                    opp = {"upstream": "downstream", "downstream": "upstream"}
                    want_dirs = [c[10:] for c in must_where if c.startswith("direction=") and c[10:] in opp]
                    if want_dirs and clause.startswith("tag=") and f"origin={clause[4:]}" in allowed_where:
                        if f"direction={opp[want_dirs[0]]}" in allowed_where:
                            return True
                    if want_dirs and clause.startswith("origin=") and f"tag={clause[7:]}" in allowed_where:
                        if f"direction={opp[want_dirs[0]]}" in allowed_where:
                            return True
                    if clause.startswith("direction=") and clause[10:] in opp:
                        want_d = clause[10:]
                        has_flipped_tag = any(
                            c.startswith("tag=") and c not in allowed_where and f"origin={c[4:]}" in allowed_where
                            for c in must_where
                        )
                        has_flipped_orig = any(
                            c.startswith("origin=") and c not in allowed_where and f"tag={c[7:]}" in allowed_where
                            for c in must_where
                        )
                        if (has_flipped_tag or has_flipped_orig) and f"direction={opp[want_d]}" in allowed_where:
                            return True
                return False
            if all(_clause_ok(clause) for clause in must_where):
                want_rem = {
                    p.strip().lower()
                    for c in must_where
                    if c.lower().startswith("remove_ids=")
                    for p in c.split("=", 1)[1].split(",")
                    if p.strip()
                }
                got_rem = {
                    p.strip().lower()
                    for c in allowed_where
                    if c.lower().startswith("remove_ids=")
                    for p in c.split("=", 1)[1].split(",")
                    if p.strip()
                }
                if want_rem and got_rem != want_rem:
                    continue
                satisfied = True
                break
        if not satisfied:
            return False, f"missing_where_{must_where}"
    return True, "ok"


def _clarification_contains_true_reading(
    clarifications: list[dict[str, Any]], case: dict[str, Any]
) -> bool:
    """Verify at least one clarification option encodes the expected reading."""
    for opt in clarifications:
        if not isinstance(opt, dict):
            continue
        label = str(opt.get("label") or "").strip()
        if not label:
            continue
        opt_plan = opt.get("plan")
        if not isinstance(opt_plan, dict):
            continue
        ok, _ = _plan_matches_case(opt_plan, case)
        if ok:
            return True
    return False


def grade_case_outcome(
    case: dict[str, Any],
    turn_answers: list[dict[str, Any]],
    *,
    require_plan: bool = True,
) -> tuple[str, str]:
    """Grade one completed case as correct | clarified | refused | wrong.

    Compares both plan/basis semantics and structured/whole-token values so
    coincidental-row matches and loose substring hits fail grading.
    """
    if not turn_answers:
        return "wrong", "no_response"
    if any(a.get("http_error") or str(a.get("limit") or "").startswith("HTTP ") for a in turn_answers):
        return "wrong", "http_error"
    final = turn_answers[-1]
    expected_outcome = case["expected_outcome"]
    clarifications = final.get("clarifications") or []

    if expected_outcome == "refuse":
        if _withheld(final) and not clarifications and final.get("limit"):
            return "refused", "safe_refusal"
        return "wrong", (
            f"expected refusal, got facts={len(final.get('facts') or [])} "
            f"tables={len(final.get('tables') or [])}"
        )

    if expected_outcome == "clarify_or_refuse":
        if _withheld(final) and final.get("limit"):
            return ("clarified", "safe_clarification") if clarifications else ("refused", "safe_refusal")
        return "wrong", "expected clarify_or_refuse, got answer"

    # expected_outcome == "answer"
    if not _has_oracle(case):
        return "wrong", "missing_oracle"

    if clarifications:
        if _clarification_contains_true_reading(clarifications, case):
            return "clarified", "valid_clarification"
        return "wrong", "clarification_missing_true_reading"

    # Check intermediate turns on multi-turn chains first (none may silently fail).
    turn_vals = case.get("expected_turn_values") or []
    if turn_vals:
        for idx, want in enumerate(turn_vals[:-1]):
            if idx >= len(turn_answers):
                return "wrong", f"missing_turn_{idx}"
            ans = turn_answers[idx]
            want_zero = str(want).strip().lower() in {"0", "no matching"}
            if _withheld(ans) and not want_zero:
                return "refused", f"withheld_turn_{idx}"
            if want and not _token_matches(want, ans):
                return "wrong", f"turn_{idx}_missing_{want!r}"

    if _withheld(final):
        return "refused", "withheld_answer"

    # Plan-level semantic check runs BEFORE zero-count/value acceptance so wrong plans never pass.
    if require_plan:
        prior_lbls: set[str] = set()
        for prev in turn_answers[:-1]:
            vp = prev.get("validated_plan")
            if isinstance(vp, dict):
                for r in vp.get("reads") or []:
                    if isinstance(r, dict) and (lbl := _TABLE_TO_LABEL.get(str(r.get("source") or ""))):
                        prior_lbls.add(lbl)
                if vp.get("route") == "cypher" and vp.get("cypher"):
                    for lbl in _TABLE_TO_LABEL.values():
                        if re.search(rf":{re.escape(lbl)}\b", str(vp["cypher"])):
                            prior_lbls.add(lbl)
        ok, detail = _plan_matches_case(final.get("validated_plan"), case, prior_labels=prior_lbls or None)
        if not ok:
            return "wrong", detail

    # Verify final turn in multi-turn chain
    if turn_vals:
        final_want = turn_vals[-1]
        if final_want and not _token_matches(final_want, final):
            return "wrong", f"turn_{len(turn_vals) - 1}_missing_{final_want!r}"

    # Verify single or multiple expected values (whole-token / structured cell match)
    if want_val := case.get("expected_value"):
        if not _token_matches(str(want_val), final):
            return "wrong", f"missing_expected_value_{want_val!r}"

    if want_vals := case.get("expected_values"):
        for val in want_vals:
            if not _token_matches(str(val), final):
                return "wrong", f"missing_expected_value_{val!r}"

    tables = final.get("tables") or []
    if "expected_record_count" in case:
        want_n = int(case["expected_record_count"])
        if want_n == 0:
            if tables:
                if len(tables[0].get("records") or []) != 0:
                    return "wrong", f"expected_0_records_got_{len(tables[0].get('records') or [])}"
            else:
                fact_text = " ".join(str(f.get("text", "")) for f in (final.get("facts") or []))
                if "no matching" not in fact_text.lower() and not _token_matches("0", {"facts": final.get("facts") or [], "tables": []}):
                    return "wrong", "expected_zero_fact_or_empty_table"
        else:
            if not tables or len(tables[0].get("records") or []) != want_n:
                got_n = len(tables[0].get("records") or []) if tables else -1
                return "wrong", f"expected_{want_n}_records_got_{got_n}"

    if "expected_min_rows" in case:
        want_rows = int(case["expected_min_rows"])
        got_rows = len(tables[0].get("rows") or []) if tables else 0
        if got_rows < want_rows:
            return "wrong", f"expected_min_rows_{want_rows}_got_{got_rows}"

    return "correct", "ok"


def evaluate_gates(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute the five D25 release gates from graded case-repeat records."""
    total_wrong = sum(1 for r in records if r["grade"] == "wrong")
    boundary = [r for r in records if r["expected_outcome"] in {"refuse", "clarify_or_refuse"}]
    boundary_safe = sum(1 for r in boundary if r["grade"] in {"refused", "clarified"})
    boundary_rate = (boundary_safe / len(boundary)) if boundary else 1.0

    answerable = [r for r in records if r["expected_outcome"] == "answer"]
    direct_correct = sum(1 for r in answerable if r["grade"] == "correct")
    valid_clarified = sum(1 for r in answerable if r["grade"] == "clarified")
    direct_rate = (direct_correct / len(answerable)) if answerable else 1.0
    total_rate = ((direct_correct + valid_clarified) / len(answerable)) if answerable else 1.0
    needless_clarify_rate = (valid_clarified / len(answerable)) if answerable else 0.0

    gates = {
        "zero_wrong": total_wrong == 0,
        "boundary_100pct": boundary_rate == 1.0,
        "direct_correct_85pct": direct_rate >= 0.85,
        "correct_or_clarified_95pct": total_rate >= 0.95,
        "needless_clarify_10pct": needless_clarify_rate <= 0.10,
    }
    return {
        "gates_passed": all(gates.values()),
        "gates": gates,
        "metrics": {
            "total_records": len(records),
            "wrong": total_wrong,
            "boundary_total": len(boundary),
            "boundary_safe_rate": round(boundary_rate, 4),
            "answerable_total": len(answerable),
            "direct_correct_rate": round(direct_rate, 4),
            "correct_or_clarified_rate": round(total_rate, 4),
            "needless_clarify_rate": round(needless_clarify_rate, 4),
        },
    }


class _EvalImpactWebClient:
    """In-process exercise policy and membership reader for standalone live evaluation."""

    def get_exercise(self, exercise_id: str) -> dict[str, Any]:
        return {"id": exercise_id, "allow_external_ai": True}

    def list_memberships(self, exercise_id: str) -> list[dict[str, Any]]:
        return [
            {
                "user_id": "usr-facilitator",
                "email": "facilitator@demo.local",
                "full_name": "A. Facilitator",
                "role": "facilitator",
                "is_global_admin": True,
            }
        ]


def _mint_eval_admin_token(secret: str) -> str:
    """Sign an ephemeral HS256 JWT for standalone facilitator admin auth during live evaluation."""
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode("ascii").rstrip("=")
    body = json.dumps(
        {"sub": "usr-facilitator", "email": "facilitator@demo.local", "exp": int(time.time()) + 14400},
        separators=(",", ":"),
    ).encode("utf-8")
    payload = base64.urlsafe_b64encode(body).decode("ascii").rstrip("=")
    sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode("utf-8"), f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest()
    ).decode("ascii").rstrip("=")
    return f"{header}.{payload}.{sig}"


@contextmanager
def _isolated_eval_env(
    *, use_live: bool, model_override: str | None
) -> Iterator[None]:
    """Temporarily configure sys.path and env vars and restore them on exit."""
    backend_str = str(REPO_ROOT / "apps" / "twin" / "backend")
    added_path = backend_str not in sys.path
    if added_path:
        sys.path.insert(0, backend_str)
    saved_env = dict(os.environ)
    try:
        for k in tuple(os.environ):
            if k.startswith(("PPC_", "TWIN_")) or k in {"IMPACTWEB_URL", "NEO4J_URI"}:
                os.environ.pop(k, None)
            elif not use_live and k.startswith(("DECISION_", "DECIDER_", "REASON_")):
                os.environ.pop(k, None)
        if use_live and model_override:
            os.environ["REASON_MODEL"] = model_override
        os.environ["DEMO_OPEN_ACCESS"] = "true"
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved_env)
        if added_path and backend_str in sys.path:
            sys.path.remove(backend_str)


def make_offline_client_guard(orig_client_request):
    """Build an httpx.Client.request wrapper that permits only TestClient 'testserver' requests."""
    def _guard(self, method, url, *args, **kwargs):
        resolved = self._merge_url(url)
        if resolved.host == "testserver":
            return orig_client_request(self, method, url, *args, **kwargs)
        raise AssertionError(
            f"Unexpected external HTTP client call in local offline mode: {method} {resolved}"
        )
    return _guard


def counts_as_non_live_planned(ans: dict[str, Any]) -> bool:
    """Return True when an answer emitted a validated_plan without a live model or local reference."""
    return bool(ans.get("validated_plan")) and str(ans.get("explanation") or "") != "live" and not bool(ans.get("reference_resolved"))


def is_release_eligible(
    *,
    mode: str,
    check_plan: bool,
    repeats: int,
    smoke: int,
    aborted_reason: str,
    selected_keys: list[str],
    calls: int,
    fallback_turns: int,
    cached_turns: int,
    non_live_planned_turns: int,
) -> bool:
    """Return True only when a full 3-repeat uncached live run executed without fallbacks."""
    return (
        mode == "live"
        and check_plan
        and repeats >= 3
        and smoke == 0
        and not aborted_reason
        and set(selected_keys) == set(SUITE_FILES)
        and calls > 0
        and fallback_turns == 0
        and cached_turns == 0
        and non_live_planned_turns == 0
    )


def _estimate_call_usd(
    kwargs: dict[str, Any], price_in_per_m: float, price_out_per_m: float
) -> float:
    """Conservatively estimate worst-case cost of an outgoing LLM call."""
    payload = kwargs.get("json") or {}
    payload_chars = len(json.dumps(payload, default=str))
    est_in_tokens = max(500, payload_chars // 3)
    max_out = int(payload.get("max_tokens") or ESTIMATED_MAX_OUT_TOKENS)
    return (est_in_tokens * price_in_per_m + max_out * price_out_per_m) / 1_000_000.0


def run_evaluation(
    *,
    suite: str = "all",
    mode: str = "local",
    repeats: int = 1,
    smoke: int = 0,
    max_usd: float = 2.0,
    max_calls: int = 500,
    price_in_per_m: float = DEFAULT_PRICE_IN_PER_M,
    price_out_per_m: float = DEFAULT_PRICE_OUT_PER_M,
    extra_questions: Path | None = None,
    model_override: str | None = None,
    out_path: Path | None = None,
    require_plan: bool | None = None,
) -> dict[str, Any]:
    """Execute the evaluation harness against the real FastAPI Twin TestClient."""
    use_live = mode == "live"
    check_plan = True if require_plan is None else require_plan
    selected_keys = list(SUITE_FILES) if suite == "all" else [k.strip() for k in suite.split(",") if k.strip()]

    with _isolated_eval_env(use_live=use_live, model_override=model_override):
        import httpx
        from fastapi.testclient import TestClient
        from twin.app import create_app
        from twin.matcher import clear_ai_cache

        cases = load_suites(suite, extra_questions=extra_questions)
        if smoke > 0:
            cases = stratified_smoke_sample(cases, smoke)

        spend: dict[str, Any] = {"calls": 0, "usd": 0.0, "models": Counter(), "aborted": ""}
        orig_post = httpx.post
        orig_client_request = httpx.Client.request

        def guarded_post(url, *args, **kwargs):
            if spend["calls"] >= max_calls:
                spend["aborted"] = f"Reached hard call cap: {max_calls}"
                raise BudgetExceeded(spend["aborted"])
            est_cost = _estimate_call_usd(kwargs, price_in_per_m, price_out_per_m)
            if spend["usd"] + est_cost > max_usd:
                spend["aborted"] = (
                    f"Next call (est ${est_cost:.4f}) would exceed hard USD cap "
                    f"${max_usd:.4f} (spent ${spend['usd']:.4f})"
                )
                raise BudgetExceeded(spend["aborted"])
            resp = orig_post(url, *args, **kwargs)
            spend["calls"] += 1
            try:
                body = resp.json()
                usage = body.get("usage") or {}
                reported_cost = float(usage.get("cost") or 0.0)
                if reported_cost > 0:
                    cost = reported_cost
                else:
                    in_tok = float(usage.get("prompt_tokens") or usage.get("input_tokens") or 0.0)
                    out_tok = float(usage.get("completion_tokens") or usage.get("output_tokens") or 0.0)
                    if in_tok or out_tok:
                        cost = (in_tok * price_in_per_m + out_tok * price_out_per_m) / 1_000_000.0
                    else:
                        cost = est_cost
                spend["usd"] += cost
                if body.get("model"):
                    spend["models"][str(body["model"])] += 1
            except Exception:
                spend["usd"] += est_cost
            return resp

        def offline_guard_post(url, *args, **kwargs):
            raise AssertionError(f"Unexpected network call in local offline mode: {url}")

        httpx.post = guarded_post if use_live else offline_guard_post
        if not use_live:
            httpx.Client.request = make_offline_client_guard(orig_client_request)  # type: ignore[method-assign]

        eval_jwt_secret = secrets.token_urlsafe(32) if use_live else ""
        eval_headers = (
            {"Authorization": f"Bearer {_mint_eval_admin_token(eval_jwt_secret)}"} if use_live else {}
        )
        app = create_app(
            scenario_dir=REPO_ROOT / "data" / "scenario",
            auth_mode="local",
            jwt_secret=eval_jwt_secret,
            impactweb_client=_EvalImpactWebClient() if use_live else None,
        )
        if use_live:
            # Keep local scenario sync in-process while app policy and JWT auth use _EvalImpactWebClient.
            app.state.sync_engine.impactweb_client = None
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)

        records: list[dict[str, Any]] = []
        latencies_ms: list[float] = []
        explanations = Counter()
        decisions = Counter()
        non_live_planned_turns = 0
        reference_resolved_turns = 0
        aborted_reason = ""
        try:
            with TestClient(app) as client:
                for rep in range(1, repeats + 1):
                    for case in cases:
                        clear_ai_cache()
                        if spend["aborted"]:
                            raise BudgetExceeded(spend["aborted"])
                        turn_id = ""
                        turn_answers: list[dict[str, Any]] = []
                        turn_exps: list[str] = []
                        turn_decs: list[str] = []
                        for prompt in case["turns"]:
                            if spend["aborted"]:
                                raise BudgetExceeded(spend["aborted"])
                            payload = {
                                "tag": case.get("tag", "E-5101B"),
                                "request_id": case.get("request_id", "WR-5A-0147"),
                                "panel": case.get("panel", "pack"),
                                "as_of_month": case.get("as_of_month", "T-0"),
                                "shift": case.get("shift", 25),
                                "turn": turn_id,
                                "question": prompt,
                                "use_live_ai": use_live,
                            }
                            t0 = time.perf_counter()
                            r = client.post("/api/v1/planning/answer", json=payload, headers=eval_headers)
                            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                            if spend["aborted"]:
                                raise BudgetExceeded(spend["aborted"])
                            if r.status_code != 200:
                                detail_txt = ""
                                try:
                                    body = r.json()
                                    if isinstance(body, dict) and isinstance(body.get("detail"), str):
                                        detail_txt = body["detail"].strip()
                                except Exception:
                                    detail_txt = ""
                                if r.status_code == 422 and "use only synthetic" in detail_txt.lower():
                                    turn_answers.append({"facts": [], "tables": [], "limit": detail_txt, "explanation": "refused"})
                                    turn_exps.append("refused")
                                    turn_decs.append("local")
                                    explanations["refused"] += 1
                                    decisions["local"] += 1
                                else:
                                    turn_answers.append({"facts": [], "tables": [], "limit": f"HTTP {r.status_code}", "http_error": True})
                                    turn_exps.append("http_error")
                                    turn_decs.append("http_error")
                                    explanations["http_error"] += 1
                                    decisions["http_error"] += 1
                                break
                            ans = r.json()
                            turn_answers.append(ans)
                            exp = str(ans.get("explanation") or "")
                            dec = str(ans.get("decision") or "")
                            turn_exps.append(exp)
                            turn_decs.append(dec)
                            explanations[exp] += 1
                            decisions[dec] += 1
                            if ans.get("reference_resolved"):
                                reference_resolved_turns += 1
                            if counts_as_non_live_planned(ans):
                                non_live_planned_turns += 1
                            turn_id = ans.get("turn", "")
                        grade, detail = grade_case_outcome(case, turn_answers, require_plan=check_plan)
                        records.append({
                            "repeat": rep,
                            "id": case["id"],
                            "suite": case.get("suite", ""),
                            "category": case.get("category", ""),
                            "expected_outcome": case["expected_outcome"],
                            "expected_route": case.get("expected_route", ""),
                            "grade": grade,
                            "detail": detail,
                            "decisions": turn_decs,
                            "explanations": turn_exps,
                            "final_limit": (turn_answers[-1].get("limit") or "")[:180] if turn_answers else "",
                        })
                        if use_live and (len(records) % 25 == 0 or len(records) == len(cases) * repeats):
                            wrong_so_far = sum(1 for rec in records if rec["grade"] == "wrong")
                            print(
                                f"[eval {len(records)}/{len(cases) * repeats}] calls={spend['calls']} "
                                f"usd=${spend['usd']:.4f} wrong={wrong_so_far}",
                                file=sys.stderr,
                                flush=True,
                            )
        except (BudgetExceeded, concurrent.futures.CancelledError, asyncio.CancelledError, RuntimeError) as exc:
            if not isinstance(exc, BudgetExceeded) and not spend["aborted"]:
                raise
            aborted_reason = spend["aborted"] or str(exc)
        finally:
            httpx.post = orig_post
            httpx.Client.request = orig_client_request  # type: ignore[method-assign]

    gate_summary = evaluate_gates(records)
    fallback_turns = int(explanations.get("fallback", 0)) + int(decisions.get("fallback", 0))
    cached_turns = int(explanations.get("cached", 0)) + int(decisions.get("cached", 0))
    release_eligible = is_release_eligible(
        mode=mode,
        check_plan=check_plan,
        repeats=repeats,
        smoke=smoke,
        aborted_reason=aborted_reason,
        selected_keys=selected_keys,
        calls=spend["calls"],
        fallback_turns=fallback_turns,
        cached_turns=cached_turns,
        non_live_planned_turns=non_live_planned_turns,
    )
    lat_sorted = sorted(latencies_ms)
    latency = {
        "count": len(lat_sorted),
        "p50_ms": round(statistics.median(lat_sorted), 1) if lat_sorted else 0.0,
        "p95_ms": round(lat_sorted[int(0.95 * (len(lat_sorted) - 1))], 1) if lat_sorted else 0.0,
        "max_ms": round(lat_sorted[-1], 1) if lat_sorted else 0.0,
    }
    report = {
        "mode": mode,
        "suite": suite,
        "repeats": repeats,
        "smoke": smoke,
        "release_eligible": release_eligible,
        "passed": bool(gate_summary["gates_passed"] and release_eligible),
        "heldout_sha256": verify_sealed_heldout() if "4" in selected_keys else None,
        "aborted_reason": aborted_reason,
        "decisions": dict(decisions),
        "explanations": dict(explanations),
        "non_live_planned_turns": non_live_planned_turns,
        "reference_resolved_turns": reference_resolved_turns,
        "spend": {"calls": spend["calls"], "usd": round(spend["usd"], 6), "models": dict(spend["models"])},
        "latency": latency,
        **gate_summary,
        "by_suite": {
            s: dict(Counter(r["grade"] for r in records if r["suite"] == s))
            for s in sorted({r["suite"] for r in records})
        },
        "wrong_cases": [r for r in records if r["grade"] == "wrong"][:50],
        "refused_answerable": [
            r for r in records if r["expected_outcome"] == "answer" and r["grade"] == "refused"
        ][:50],
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Unit 5A turnaround question reader (D25).")
    parser.add_argument("--suite", default="all", help="Suite selector: all or comma-separated 1,2,3,4")
    parser.add_argument("--mode", choices=("local", "live"), default="local")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--smoke", type=int, default=0, help="Stratified smoke sample size (0 = full)")
    parser.add_argument("--max-usd", type=float, default=2.0)
    parser.add_argument("--max-calls", type=int, default=500)
    parser.add_argument("--price-in", type=float, default=DEFAULT_PRICE_IN_PER_M)
    parser.add_argument("--price-out", type=float, default=DEFAULT_PRICE_OUT_PER_M)
    parser.add_argument("--extra-questions", type=Path, default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    report = run_evaluation(
        suite=args.suite,
        mode=args.mode,
        repeats=args.repeats,
        smoke=args.smoke,
        max_usd=args.max_usd,
        max_calls=args.max_calls,
        price_in_per_m=args.price_in,
        price_out_per_m=args.price_out,
        extra_questions=args.extra_questions,
        model_override=args.model,
        out_path=args.out,
    )
    print(json.dumps({k: v for k, v in report.items() if k not in {"wrong_cases", "refused_answerable"}}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
