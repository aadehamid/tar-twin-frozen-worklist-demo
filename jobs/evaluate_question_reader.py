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
from fractions import Fraction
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


def _strip_cypher_comments(text: str, *, strip_strings: bool = False) -> str:
    """Remove Cypher // line and /* */ block comments outside quotes; optionally replace string contents with ''."""
    out: list[str] = []
    i = 0
    n = len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                if not strip_strings:
                    out.append(text[i : i + 2])
                i += 2
                continue
            if ch == quote:
                quote = None
                out.append("'" if strip_strings else ch)
            elif not strip_strings:
                out.append(ch)
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            out.append("'" if strip_strings else ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            out.append(" ")
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = i + 2 if i + 1 < n else n
            out.append(" ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _mask_cypher_strings(text: str) -> tuple[str, list[bool]]:
    """Replace characters strictly inside quoted strings with spaces, preserving indices and returning an in-string mask."""
    chars = list(text)
    in_str = [False] * len(text)
    i = 0
    n = len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                chars[i] = " "
                chars[i + 1] = " "
                in_str[i] = True
                in_str[i + 1] = True
                i += 2
                continue
            if ch == quote:
                quote = None
            else:
                chars[i] = " "
                in_str[i] = True
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
        i += 1
    return "".join(chars), in_str


def _plan_matches_case(
    plan_meta: Any,
    case: dict[str, Any],
    *,
    require_expectations: bool = True,
    prior_labels: set[str] | None = None,
    prior_plans: list[dict[str, Any]] | None = None,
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
        cypher_code = _strip_cypher_comments(cypher_text, strip_strings=False)
        cypher_nostr = _strip_cypher_comments(cypher_text, strip_strings=True)

        def _unwrap_parens(s: str) -> str:
            s = s.strip()
            while s.startswith("(") and s.endswith(")"):
                d = 0
                quote: str | None = None
                balanced = True
                idx = 0
                n_s = len(s)
                while idx < n_s:
                    c = s[idx]
                    if quote is not None:
                        if c == "\\" and idx + 1 < n_s:
                            idx += 2
                            continue
                        if c == quote:
                            quote = None
                        idx += 1
                        continue
                    if c in {"'", '"'}:
                        quote = c
                    elif c == "(":
                        d += 1
                    elif c == ")":
                        d -= 1
                        if d == 0 and idx < n_s - 1:
                            balanced = False
                            break
                    idx += 1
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

        def _is_single_bracketed(s: str, open_ch: str, close_ch: str) -> bool:
            if len(s) < 2 or s[0] != open_ch or s[-1] != close_ch:
                return False
            depth = 0
            quote: str | None = None
            i = 0
            n = len(s)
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
                elif ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth -= 1
                    if depth == 0 and i < n - 1:
                        return False
                i += 1
            return depth == 0 and quote is None

        def _extract_clauses_ordered(raw_q: str, kws: str) -> list[tuple[str, str]]:
            """Extract (keyword_lower, body) pairs in query order using quote-, bracket-, and boundary-aware scanning."""
            out: list[tuple[str, str]] = []
            depth = 0
            quote: str | None = None
            cur_kw: str | None = None
            body_start: int | None = None
            i = 0
            n = len(raw_q)
            kw_re = re.compile(rf"({kws})\b", re.I)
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
                    prev_ok = i == 0 or not (raw_q[i - 1].isalnum() or raw_q[i - 1] in "_.")
                    if prev_ok and (mk := kw_re.match(raw_q, i)):
                        matched_kw = " ".join(mk.group(1).lower().split())
                        if matched_kw == "with" and re.search(r"(?<![A-Za-z0-9_.])(?:starts|ends)\s+$", raw_q[:i], re.I):
                            i += 1
                            continue
                        if cur_kw is not None and body_start is not None:
                            out.append((cur_kw, raw_q[body_start:i].strip()))
                        cur_kw = matched_kw
                        body_start = mk.end()
                        i = mk.end()
                        continue
                    i += 1
                else:
                    i += 1
            if cur_kw is not None and body_start is not None:
                out.append((cur_kw, raw_q[body_start:].strip()))
            return out

        _CLAUSE_KWS = r"optional\s+match|match|where|with|return|order\s+by|skip|limit"
        clauses_nostr = _extract_clauses_ordered(cypher_nostr, _CLAUSE_KWS)
        clauses_code = _extract_clauses_ordered(cypher_code, _CLAUSE_KWS)

        # 1. Strict allowlist on EVERY WITH and RETURN projection item: ONLY bare identifier, bare property, or bare aggregate
        _ALLOWED_RET_RE = re.compile(
            r"^(?:[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?|"
            r"(?:count|sum|avg|min|max|collect)\s*\(\s*(?:distinct\s+)?(?:[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?|\*)\s*\))$",
            re.I,
        )
        with_bodies = [body for kw, body in clauses_nostr if kw == "with"]
        ret_bodies = [body for kw, body in clauses_nostr if kw == "return"]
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

        # 2. Require every MATCH pattern component to be connected via in-scope shared vars, in-scope positive WHERE joins,
        #    or a scalar-collapsing WITH aggregate alias compared in a later WHERE (e.g. `WITH avg(w.hours) AS av MATCH (w2:Work) WHERE w2.hours > av`).
        #    Tracks live variable bindings across WITH scope boundaries so out-of-scope joins/reused names never merge disconnected patterns.
        _AGG_ITEM_RE = re.compile(
            r"^(count|sum|avg|min|max|collect)\s*\(\s*(?:distinct\s+)?(\*|[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)\s*\)\s+as\s+([A-Za-z_][A-Za-z0-9_]*)$",
            re.I,
        )
        _PROP_ALIAS_RE = re.compile(
            r"^([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*\s+as\s+([A-Za-z_][A-Za-z0-9_]*)$",
            re.I,
        )
        _PASS_ALIAS_RE = re.compile(
            r"^([A-Za-z_][A-Za-z0-9_]*)(?:\s+as\s+([A-Za-z_][A-Za-z0-9_]*))?$",
            re.I,
        )
        def _extract_depth0_path_vars(text: str) -> set[str]:
            """Extract every depth-0 `ident =` path binding from a MATCH body (including ANY/ALL SHORTEST, REPEATABLE ELEMENTS)."""
            out_chars: list[str] = []
            depth = 0
            quote: str | None = None
            i = 0
            n = len(text)
            while i < n:
                ch = text[i]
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
                    out_chars.append(" ")
                elif ch in "([{":
                    depth += 1
                    out_chars.append(" ")
                elif ch in ")]}" and depth > 0:
                    depth -= 1
                    out_chars.append(" ")
                elif depth == 0:
                    out_chars.append(ch)
                i += 1
            return {m.group(1) for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=", "".join(out_chars))}

        pat_stages: list[int] = []
        direct_edges: list[tuple[int, int]] = []
        agg_bridge_uses: list[tuple[frozenset[int], frozenset[int], int]] = []
        live_vars: dict[str, set[int]] = {}
        live_prop_aliases: dict[str, set[int]] = {}
        active_scalar_aggs: dict[str, tuple[frozenset[int], int, bool]] = {}  # alias -> (src_idxs, def_stage, is_collect)
        stage = 0
        for (kw, body_nostr), (_kw_c, body_code) in zip(clauses_nostr, clauses_code):
            if kw in {"match", "optional match"}:
                for comp in _split_top_level(body_nostr, r","):
                    comp_vars = {
                        nm.group(1)
                        for nm in re.finditer(r"\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?::|\)|\{|where\b)", comp, re.I)
                    }
                    rel_vars = {
                        nm.group(1)
                        for nm in re.finditer(r"\[\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?::|\]|\{|\*|where\b)", comp, re.I)
                    }
                    path_vars = _extract_depth0_path_vars(comp)
                    for sv in comp_vars | rel_vars | path_vars:
                        live_prop_aliases.pop(sv, None)
                    if comp_vars or ":" in comp:
                        idx = len(pat_stages)
                        pat_stages.append(stage)
                        for v in comp_vars:
                            for prev_idx in live_vars.get(v, ()):
                                direct_edges.append((prev_idx, idx))
                            live_vars.setdefault(v, set()).add(idx)
            elif kw == "with":
                next_aggs: dict[str, tuple[frozenset[int], int, bool]] = {}
                next_live: dict[str, set[int]] = {}
                next_prop_aliases: dict[str, set[int]] = {}
                has_agg = False
                all_scalar_items = True
                for item in _split_top_level(body_nostr, r","):
                    it_c = re.sub(r"^distinct\s+", "", item, flags=re.I).strip()
                    if am := _AGG_ITEM_RE.fullmatch(it_c):
                        has_agg = True
                        agg_fn = am.group(1).lower()
                        raw_arg = am.group(2)
                        if raw_arg == "*":
                            if agg_fn == "count" and live_vars:
                                all_live_idxs = frozenset().union(*live_vars.values())
                                next_aggs[am.group(3)] = (all_live_idxs, stage, False)
                            else:
                                all_scalar_items = False
                        else:
                            src_v = raw_arg.split(".", 1)[0]
                            if src_v in live_vars:
                                next_aggs[am.group(3)] = (frozenset(live_vars[src_v]), stage, agg_fn == "collect")
                            else:
                                all_scalar_items = False
                    elif prm := _PROP_ALIAS_RE.fullmatch(it_c):
                        all_scalar_items = False
                        src_v, dst_name = prm.group(1), prm.group(2)
                        if src_v in live_vars:
                            next_prop_aliases.setdefault(dst_name, set()).update(live_vars[src_v])
                    elif pm := _PASS_ALIAS_RE.fullmatch(it_c):
                        src_name, dst_name = pm.group(1), pm.group(2) or pm.group(1)
                        if src_name in active_scalar_aggs:
                            next_aggs[dst_name] = active_scalar_aggs[src_name]
                        else:
                            all_scalar_items = False
                            if src_name in live_vars:
                                next_live.setdefault(dst_name, set()).update(live_vars[src_name])
                            elif src_name in live_prop_aliases:
                                next_prop_aliases.setdefault(dst_name, set()).update(live_prop_aliases[src_name])
                    else:
                        all_scalar_items = False
                if has_agg and all_scalar_items:
                    active_scalar_aggs = next_aggs
                    live_vars = {}
                    live_prop_aliases = {}
                    stage += 1
                elif all_scalar_items and next_aggs:
                    active_scalar_aggs = next_aggs
                    live_vars = {}
                    live_prop_aliases = {}
                else:
                    active_scalar_aggs = {}
                    live_vars = next_live
                    live_prop_aliases = next_prop_aliases
            elif kw == "where":
                wb_nostr = _strip_cypher_comments(body_code, strip_strings=True)
                if re.search(r"\b(?:or|xor)\b", wb_nostr, re.I):
                    continue
                for conj in _split_top_level(body_code, r"\band\b"):
                    c_un = _unwrap_parens(conj)
                    # Accept ONLY a whole-conjunct positive equijoin `a.prop = b.prop` or `a.prop IN b.prop` on in-scope vars
                    if jm := re.fullmatch(
                        r"([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*\s*(?:=|[Ii][Nn])\s*(?!\1\b)([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*",
                        c_un,
                    ):
                        va, vb = jm.group(1), jm.group(2)
                        if va in live_vars and vb in live_vars:
                            for x in live_vars[va]:
                                for y in live_vars[vb]:
                                    direct_edges.append((x, y))
                    elif live_prop_aliases and (
                        (pm1 := re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*\s*=\s*([A-Za-z_][A-Za-z0-9_]*)", c_un))
                        or (pm2 := re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*", c_un))
                    ):
                        if pm1:
                            lv, pal = pm1.group(1), pm1.group(2)
                        else:
                            pal, lv = pm2.group(1), pm2.group(2)
                        if lv in live_vars and pal in live_prop_aliases:
                            for x in live_vars[lv]:
                                for y in live_prop_aliases[pal]:
                                    direct_edges.append((x, y))
                    elif active_scalar_aggs:
                        if bm := re.fullmatch(
                            r"([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*\s*(=|<=|>=|<|>|[Ii][Nn])\s*([A-Za-z_][A-Za-z0-9_]*)",
                            c_un,
                        ):
                            tgt_v, op_tok, alias_tok = bm.group(1), bm.group(2), bm.group(3)
                            if tgt_v in live_vars and alias_tok in active_scalar_aggs:
                                src_idxs, def_st, is_coll = active_scalar_aggs[alias_tok]
                                if (op_tok.lower() == "in") == is_coll:
                                    agg_bridge_uses.append((src_idxs, frozenset(live_vars[tgt_v]), def_st))
                        elif bm2 := re.fullmatch(
                            r"([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|<=|>=|<|>)\s*([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*",
                            c_un,
                        ):
                            alias_tok, tgt_v = bm2.group(1), bm2.group(2)
                            if tgt_v in live_vars and alias_tok in active_scalar_aggs:
                                src_idxs, def_st, is_coll = active_scalar_aggs[alias_tok]
                                if not is_coll:
                                    agg_bridge_uses.append((src_idxs, frozenset(live_vars[tgt_v]), def_st))
            elif kw == "return" and active_scalar_aggs and live_vars:
                ret_aggs: list[tuple[frozenset[int], int]] = []
                ret_live: set[int] = set()
                for item in _split_top_level(body_nostr, r","):
                    it_c = re.sub(r"^distinct\s+", "", item, flags=re.I).strip()
                    it_c = re.sub(r"\s+as\s+[a-z_][a-z0-9_]*$", "", it_c, flags=re.I).strip()
                    it_c = _unwrap_parens(it_c)
                    if it_c in active_scalar_aggs:
                        s_idxs, d_st, _ = active_scalar_aggs[it_c]
                        ret_aggs.append((s_idxs, d_st))
                    else:
                        if vm := re.fullmatch(r"(?:(?:count|sum|avg|min|max|collect)\s*\(\s*(?:distinct\s+)?)?([A-Za-z_][A-Za-z0-9_]*)(?:\.[A-Za-z_][A-Za-z0-9_]*)?\)?", it_c, re.I):
                            if vm.group(1) in live_vars:
                                ret_live.update(live_vars[vm.group(1)])
                if ret_aggs and ret_live:
                    tgt_f = frozenset(ret_live)
                    for s_idxs, d_st in ret_aggs:
                        agg_bridge_uses.append((s_idxs, tgt_f, d_st))

        if len(pat_stages) >= 2:
            parent = list(range(len(pat_stages)))
            def _find(x: int) -> int:
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x
            def _union(x: int, y: int) -> None:
                rx, ry = _find(x), _find(y)
                if rx != ry:
                    parent[rx] = ry
            for x, y in direct_edges:
                _union(x, y)
            if len({_find(i) for i in range(len(pat_stages))}) > 1 and agg_bridge_uses:
                # Within any pipeline stage (separated only by scalar-collapsing WITH clauses), every
                # pattern component must already share one real union-find root; otherwise an
                # unjoined Cartesian product exists in that stage.
                stage_roots: dict[int, set[int]] = {}
                root_stages: dict[int, set[int]] = {}
                for idx, st in enumerate(pat_stages):
                    r_idx = _find(idx)
                    stage_roots.setdefault(st, set()).add(r_idx)
                    root_stages.setdefault(r_idx, set()).add(st)
                if any(len(rs) > 1 for rs in stage_roots.values()):
                    return False, "degenerate_cypher_unjoined"
                bridge_targets: dict[int, set[int]] = {}
                for src_idxs, tgt_idxs, def_st in agg_bridge_uses:
                    src_roots = {_find(idx) for idx in src_idxs}
                    tgt_roots = {_find(idx) for idx in tgt_idxs}
                    for sr in src_roots:
                        if max(root_stages[sr]) > def_st:
                            continue
                        for tr in tgt_roots:
                            if tr != sr and min(root_stages[tr]) > def_st:
                                bridge_targets.setdefault(sr, set()).add(tr)
                for sr, targets in bridge_targets.items():
                    if len(targets) == 1:
                        _union(sr, next(iter(targets)))
            if len({_find(i) for i in range(len(pat_stages))}) > 1:
                return False, "degenerate_cypher_unjoined"

        # 3. Strict WHERE grammar allowlist (matching analyst_cypher.py: no OR/XOR/CASE/arithmetic/constant-folds)
        #    plus finite per-property and equivalence-class domain contradiction checking.
        if re.search(r"\b(?:or|xor|case)\b", cypher_nostr, re.I):
            return False, "degenerate_cypher_where_false"

        _WHERE_RESERVED = frozenset({
            "true", "false", "null", "and", "or", "xor", "not", "in", "is",
            "case", "when", "then", "else", "end", "starts", "ends", "contains", "with",
        })
        _IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?$")
        _NUM_LIT_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
        _PARAM_RE = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_]*$")
        _REL_PRED_RE = re.compile(
            r"^\(\s*(?:[A-Za-z_][A-Za-z0-9_]*)?(?:\s*:[A-Za-z_][A-Za-z0-9_]*)?\s*\)\s*"
            r"<?-\[\s*(?:[A-Za-z_][A-Za-z0-9_]*)?\s*:[A-Za-z_][A-Za-z0-9_]*\s*\]->?\s*"
            r"\(\s*(?:[A-Za-z_][A-Za-z0-9_]*)?(?:\s*:[A-Za-z_][A-Za-z0-9_]*)?\s*\)$"
        )
        _NEG_OP = {"=": "!=", "!=": "=", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}
        _FLIP_OP = {"=": "=", "!=": "!=", "<": ">", ">": "<", "<=": ">=", ">=": "<="}

        def _parse_ident(raw: str) -> str | None:
            s = _unwrap_parens(raw)
            if not _IDENT_RE.fullmatch(s):
                return None
            root = s.split(".", 1)[0].lower()
            if s.lower() in _WHERE_RESERVED or root in _WHERE_RESERVED:
                return None
            return s

        def _parse_scalar(raw: str) -> tuple[str, Any] | None:
            s = _unwrap_parens(raw)
            sl = s.lower()
            if sl in {"true", "false"}:
                return ("bool", sl == "true")
            if _NUM_LIT_RE.fullmatch(s):
                return ("num", Fraction(s))
            if _PARAM_RE.fullmatch(s):
                return ("param", s[1:])
            if len(s) >= 2 and s[0] == s[-1] and s[0] in {"'", '"'}:
                q = s[0]
                unesc: list[str] = []
                esc = False
                for ch in s[1:-1]:
                    if esc:
                        unesc.append(ch if ch in {"'", '"', "\\"} else "\\" + ch)
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == q:
                        return None
                    else:
                        unesc.append(ch)
                if esc:
                    return None
                return ("str", "".join(unesc))
            return None

        def _flatten_and(raw: str) -> list[str]:
            e = _unwrap_parens(raw)
            parts = _split_top_level(e, r"\band\b")
            if len(parts) > 1:
                out: list[str] = []
                for p in parts:
                    out.extend(_flatten_and(p))
                return out
            return [e]

        def _tighten_interval(
            lo: tuple[Any, bool] | None,
            hi: tuple[Any, bool] | None,
            op: str,
            val: Any,
        ) -> tuple[tuple[Any, bool] | None, tuple[Any, bool] | None]:
            if op in {">", ">=", "="}:
                st = op == ">"
                if lo is None or val > lo[0] or (val == lo[0] and st):
                    lo = (val, st)
            if op in {"<", "<=", "="}:
                st = op == "<"
                if hi is None or val < hi[0] or (val == hi[0] and st):
                    hi = (val, st)
            return lo, hi

        def _new_domain() -> dict[str, Any]:
            return {
                "must_null": set(),
                "must_nonnull": set(),
                "req_types": {},
                "eq_vals": {},
                "ne_vals": {},
                "in_sets": {},
                "not_in_vals": {},
                "num_iv": {},
                "str_iv": {},
                "elem_in": [],
                "elem_not_in": [],
                "ident_in": [],
                "ident_not_in": [],
                "str_pred_pos": [],
                "str_pred_neg": [],
                "pair_rels": [],
                "eq_parent": {},
                "bare_bool_props": set(),
            }

        def _clone_domain(dom: dict[str, Any]) -> dict[str, Any]:
            return {
                "must_null": set(dom["must_null"]),
                "must_nonnull": set(dom["must_nonnull"]),
                "req_types": {k: set(v) for k, v in dom["req_types"].items()},
                "eq_vals": {k: set(v) for k, v in dom["eq_vals"].items()},
                "ne_vals": {k: set(v) for k, v in dom["ne_vals"].items()},
                "in_sets": {k: [set(s) for s in v] for k, v in dom["in_sets"].items()},
                "not_in_vals": {k: set(v) for k, v in dom["not_in_vals"].items()},
                "num_iv": dict(dom["num_iv"]),
                "str_iv": dict(dom["str_iv"]),
                "elem_in": list(dom["elem_in"]),
                "elem_not_in": list(dom["elem_not_in"]),
                "ident_in": list(dom["ident_in"]),
                "ident_not_in": list(dom["ident_not_in"]),
                "str_pred_pos": list(dom["str_pred_pos"]),
                "str_pred_neg": list(dom["str_pred_neg"]),
                "pair_rels": list(dom["pair_rels"]),
                "eq_parent": dict(dom["eq_parent"]),
                "bare_bool_props": set(dom["bare_bool_props"]),
            }

        def _canon_ident(raw_id: str, scope_map: dict[str, str]) -> str:
            if raw_id in scope_map:
                return scope_map[raw_id]
            if "." in raw_id:
                base, prop = raw_id.split(".", 1)
                if base in scope_map:
                    return f"{scope_map[base]}.{prop}"
            return raw_id

        def _apply_and_check_where(wb: str, dom: dict[str, Any], scope_map: dict[str, str]) -> bool:
            atoms = _flatten_and(wb)
            if not atoms or any(not a for a in atoms):
                return False
            must_null: set[str] = dom["must_null"]
            must_nonnull: set[str] = dom["must_nonnull"]
            req_types: dict[str, set[str]] = dom["req_types"]
            eq_vals: dict[str, set[tuple[str, Any]]] = dom["eq_vals"]
            ne_vals: dict[str, set[tuple[str, Any]]] = dom["ne_vals"]
            in_sets: dict[str, list[set[tuple[str, Any]]]] = dom["in_sets"]
            not_in_vals: dict[str, set[tuple[str, Any]]] = dom["not_in_vals"]
            num_iv: dict[str, tuple[tuple[Fraction, bool] | None, tuple[Fraction, bool] | None]] = dom["num_iv"]
            str_iv: dict[str, tuple[tuple[str, bool] | None, tuple[str, bool] | None]] = dom["str_iv"]
            elem_in: list[tuple[str, tuple[str, Any]]] = dom["elem_in"]
            elem_not_in: list[tuple[str, tuple[str, Any]]] = dom["elem_not_in"]
            ident_in: list[tuple[str, str]] = dom["ident_in"]
            ident_not_in: list[tuple[str, str]] = dom["ident_not_in"]
            str_pred_pos: list[tuple[str, str, tuple[str, Any]]] = dom["str_pred_pos"]
            str_pred_neg: list[tuple[str, str, tuple[str, Any]]] = dom["str_pred_neg"]
            pair_rels: list[tuple[str, str, str]] = dom["pair_rels"]
            eq_parent: dict[str, str] = dom["eq_parent"]

            def _uf_find(x: str) -> str:
                eq_parent.setdefault(x, x)
                while eq_parent[x] != x:
                    eq_parent[x] = eq_parent[eq_parent[x]]
                    x = eq_parent[x]
                return x

            def _uf_union(x: str, y: str) -> None:
                rx, ry = _uf_find(x), _uf_find(y)
                if rx != ry:
                    eq_parent[rx] = ry

            def _c_ident(raw: str) -> str | None:
                parsed = _parse_ident(raw)
                return None if parsed is None else _canon_ident(parsed, scope_map)

            for raw_atom in atoms:
                a = _unwrap_parens(raw_atom)
                neg = False
                while m_not := re.fullmatch(r"not(?:\s+|(?=\())(.*)", a, re.I | re.S):
                    neg = not neg
                    a = _unwrap_parens(m_not.group(1))
                if not a:
                    return False

                # Form 7: negated single-hop relationship pattern (NOT (a)-[:REL]-(b))
                if neg and _REL_PRED_RE.fullmatch(a):
                    continue

                # Form 4: IDENT IS [NOT] NULL
                if m_null := re.fullmatch(r"(.+?)\s+is\s+(not\s+)?null", a, re.I | re.S):
                    ident = _c_ident(m_null.group(1))
                    if ident is None:
                        return False
                    is_not_null = bool(m_null.group(2)) ^ neg
                    if is_not_null:
                        must_nonnull.add(ident)
                    else:
                        must_null.add(ident)
                    continue

                # Form 6: IDENT (STARTS WITH | ENDS WITH | CONTAINS) ('str' | $param)
                if m_str := re.fullmatch(r"(.+?)\s+(starts\s+with|ends\s+with|contains)\s+(.+)", a, re.I | re.S):
                    ident = _c_ident(m_str.group(1))
                    sc = _parse_scalar(m_str.group(3))
                    if ident is None or sc is None or sc[0] not in {"str", "param"}:
                        return False
                    must_nonnull.add(ident)
                    req_types.setdefault(ident, set()).add("str")
                    if sc[0] == "param":
                        p_node = "$" + sc[1]
                        must_nonnull.add(p_node)
                        req_types.setdefault(p_node, set()).add("str")
                    op_k = " ".join(m_str.group(2).lower().split())
                    (str_pred_neg if neg else str_pred_pos).append((ident, op_k, sc))
                    continue

                # Form 3: membership (IDENT [NOT] IN [...]/$param, SCALAR [NOT] IN IDENT, IDENT1 [NOT] IN IDENT2)
                in_m = _split_top_level(a, r"(?:\bnot\s+)?\bin\b")
                if len(in_m) == 2:
                    mid = a[len(in_m[0]): len(a) - len(in_m[1])]
                    eff_neg = neg ^ bool(re.search(r"\bnot\b", mid, re.I))
                    lhs_raw_id = _parse_ident(in_m[0])
                    rhs_raw = _unwrap_parens(in_m[1])
                    if lhs_raw_id is not None:
                        lhs_id = _canon_ident(lhs_raw_id, scope_map)
                        must_nonnull.add(lhs_id)
                        if _PARAM_RE.fullmatch(rhs_raw):
                            must_nonnull.add(rhs_raw)
                            req_types.setdefault(rhs_raw, set()).add("list")
                            (ident_not_in if eff_neg else ident_in).append((lhs_id, rhs_raw))
                            continue
                        if _is_single_bracketed(rhs_raw, "[", "]"):
                            inner_l = rhs_raw[1:-1].strip()
                            if not inner_l:
                                return False
                            # Bracketed IN lists require concrete scalar literals (list parameters use `IDENT IN $param`)
                            parsed_lits: list[tuple[str, Any]] = []
                            for it_raw in _split_top_level(inner_l, r","):
                                sc = _parse_scalar(it_raw)
                                if sc is None or sc[0] == "param":
                                    return False
                                parsed_lits.append(sc)
                            if eff_neg:
                                not_in_vals.setdefault(lhs_id, set()).update(parsed_lits)
                            else:
                                in_sets.setdefault(lhs_id, []).append(set(parsed_lits))
                            continue
                        rhs_raw_id = _parse_ident(rhs_raw)
                        if rhs_raw_id is not None and rhs_raw_id != lhs_raw_id:
                            rhs_id = _canon_ident(rhs_raw_id, scope_map)
                            must_nonnull.add(rhs_id)
                            req_types.setdefault(rhs_id, set()).add("list")
                            (ident_not_in if eff_neg else ident_in).append((lhs_id, rhs_id))
                            continue
                        return False
                    lhs_sc = _parse_scalar(in_m[0])
                    rhs_id = _c_ident(rhs_raw)
                    if lhs_sc is not None and rhs_id is not None:
                        must_nonnull.add(rhs_id)
                        req_types.setdefault(rhs_id, set()).add("list")
                        if lhs_sc[0] == "param":
                            must_nonnull.add("$" + lhs_sc[1])
                        (elem_not_in if eff_neg else elem_in).append((rhs_id, lhs_sc))
                        continue
                    return False

                # Form 1 & Form 2: binary comparison (IDENT op SCALAR, SCALAR op IDENT, or IDENT1 op IDENT2 with IDENT1 != IDENT2)
                cmp_sides = _split_top_level(a, r"<>|!=|<=|>=|=|<|>")
                if len(cmp_sides) == 2:
                    op_m = re.search(r"<>|!=|<=|>=|=|<|>", a[len(cmp_sides[0]):])
                    if not op_m:
                        return False
                    op_c = "!=" if op_m.group(0) in {"<>", "!="} else op_m.group(0)
                    lhs_raw_id = _parse_ident(cmp_sides[0])
                    rhs_raw_id = _parse_ident(cmp_sides[1])
                    if lhs_raw_id is not None and rhs_raw_id is not None:
                        if lhs_raw_id == rhs_raw_id:
                            return False
                        lhs_id = _canon_ident(lhs_raw_id, scope_map)
                        rhs_id = _canon_ident(rhs_raw_id, scope_map)
                        eff_op = _NEG_OP[op_c] if neg else op_c
                        must_nonnull.add(lhs_id)
                        must_nonnull.add(rhs_id)
                        pair_rels.append((lhs_id, rhs_id, eff_op))
                        if eff_op == "=":
                            _uf_union(lhs_id, rhs_id)
                        continue
                    lhs_sc = _parse_scalar(cmp_sides[0]) if lhs_raw_id is None else None
                    rhs_sc = _parse_scalar(cmp_sides[1]) if rhs_raw_id is None else None
                    if lhs_raw_id is not None and rhs_sc is not None:
                        ident, sc, norm_op = _canon_ident(lhs_raw_id, scope_map), rhs_sc, op_c
                    elif rhs_raw_id is not None and lhs_sc is not None:
                        ident, sc, norm_op = _canon_ident(rhs_raw_id, scope_map), lhs_sc, _FLIP_OP[op_c]
                    else:
                        return False
                    if sc[0] == "bool" and norm_op not in {"=", "!="}:
                        return False
                    eff_op = _NEG_OP[norm_op] if neg else norm_op
                    must_nonnull.add(ident)
                    if sc[0] == "param":
                        p_node = "$" + sc[1]
                        must_nonnull.add(p_node)
                        pair_rels.append((ident, p_node, eff_op))
                        if eff_op == "=":
                            _uf_union(ident, p_node)
                        continue
                    if eff_op == "=":
                        eq_vals.setdefault(ident, set()).add(sc)
                        req_types.setdefault(ident, set()).add(sc[0])
                        if sc[0] == "num":
                            lo0, hi0 = num_iv.get(ident, (None, None))
                            num_iv[ident] = _tighten_interval(lo0, hi0, "=", sc[1])
                        elif sc[0] == "str":
                            lo0, hi0 = str_iv.get(ident, (None, None))
                            str_iv[ident] = _tighten_interval(lo0, hi0, "=", sc[1])
                    elif eff_op == "!=":
                        ne_vals.setdefault(ident, set()).add(sc)
                    else:
                        req_types.setdefault(ident, set()).add(sc[0])
                        if sc[0] == "num":
                            lo0, hi0 = num_iv.get(ident, (None, None))
                            num_iv[ident] = _tighten_interval(lo0, hi0, eff_op, sc[1])
                        elif sc[0] == "str":
                            lo0, hi0 = str_iv.get(ident, (None, None))
                            str_iv[ident] = _tighten_interval(lo0, hi0, eff_op, sc[1])
                    continue

                # Form 5: bare boolean property `var.prop` (must contain `.` so bare true/false/null/var fails)
                bare_raw_id = _parse_ident(a)
                if bare_raw_id is not None and "." in bare_raw_id:
                    bare_id = _canon_ident(bare_raw_id, scope_map)
                    val_b = ("bool", not neg)
                    must_nonnull.add(bare_id)
                    eq_vals.setdefault(bare_id, set()).add(val_b)
                    req_types.setdefault(bare_id, set()).add("bool")
                    dom["bare_bool_props"].add((bare_raw_id.split(".", 1)[1].lower(), not neg))
                    continue

                return False

            # Merge per-identifier domain constraints across equality equivalence classes (`p1 = p2` and WITH aliases)
            all_ids = (
                must_null | must_nonnull | set(req_types) | set(eq_vals) | set(ne_vals)
                | set(in_sets) | set(not_in_vals) | set(num_iv) | set(str_iv) | set(eq_parent)
            )
            groups: dict[str, set[str]] = {}
            for ident in all_ids:
                groups.setdefault(_uf_find(ident), set()).add(ident)

            grp_types: dict[str, set[str]] = {}
            grp_eq: dict[str, set[tuple[str, Any]]] = {}
            grp_ne: dict[str, set[tuple[str, Any]]] = {}
            grp_in: dict[str, list[set[tuple[str, Any]]]] = {}
            grp_num_lo: dict[str, tuple[Fraction, bool] | None] = {}
            grp_num_hi: dict[str, tuple[Fraction, bool] | None] = {}
            grp_str_lo: dict[str, tuple[str, bool] | None] = {}
            grp_str_hi: dict[str, tuple[str, bool] | None] = {}

            # In Cypher, `node IS NULL` forces every `node.prop` to NULL, contradicting `node.prop` in must_nonnull
            null_roots = {_uf_find(m) for m in must_null}
            for nn_id in must_nonnull:
                if "." in nn_id and _uf_find(nn_id.split(".", 1)[0]) in null_roots:
                    return False

            for root, members in groups.items():
                if any(m in must_null for m in members) and any(m in must_nonnull for m in members):
                    return False
                g_types: set[str] = set()
                g_eq: set[tuple[str, Any]] = set()
                g_ne: set[tuple[str, Any]] = set()
                g_in: list[set[tuple[str, Any]]] = []
                g_num_lo: tuple[Fraction, bool] | None = None
                g_num_hi: tuple[Fraction, bool] | None = None
                g_str_lo: tuple[str, bool] | None = None
                g_str_hi: tuple[str, bool] | None = None
                for m in members:
                    g_types.update(req_types.get(m, set()))
                    g_eq.update(eq_vals.get(m, set()))
                    g_ne.update(ne_vals.get(m, set()))
                    g_ne.update(not_in_vals.get(m, set()))
                    g_in.extend(in_sets.get(m, []))
                    if m in num_iv:
                        lo_m, hi_m = num_iv[m]
                        if lo_m is not None:
                            g_num_lo, g_num_hi = _tighten_interval(g_num_lo, g_num_hi, ">" if lo_m[1] else ">=", lo_m[0])
                        if hi_m is not None:
                            g_num_lo, g_num_hi = _tighten_interval(g_num_lo, g_num_hi, "<" if hi_m[1] else "<=", hi_m[0])
                    if m in str_iv:
                        lo_m, hi_m = str_iv[m]
                        if lo_m is not None:
                            g_str_lo, g_str_hi = _tighten_interval(g_str_lo, g_str_hi, ">" if lo_m[1] else ">=", lo_m[0])
                        if hi_m is not None:
                            g_str_lo, g_str_hi = _tighten_interval(g_str_lo, g_str_hi, "<" if hi_m[1] else "<=", hi_m[0])
                # Tighten pure-literal singleton IN sets so bounds & types propagate identically to `=`
                if g_in:
                    inter0 = set(g_in[0])
                    for nxt in g_in[1:]:
                        inter0 &= nxt
                    inter0 -= g_ne
                    if not inter0:
                        return False
                    if len(inter0) == 1:
                        only_v = next(iter(inter0))
                        g_eq.add(only_v)
                        g_types.add(only_v[0])
                        if only_v[0] == "num":
                            g_num_lo, g_num_hi = _tighten_interval(g_num_lo, g_num_hi, "=", only_v[1])
                        elif only_v[0] == "str":
                            g_str_lo, g_str_hi = _tighten_interval(g_str_lo, g_str_hi, "=", only_v[1])
                grp_types[root] = g_types
                grp_eq[root] = g_eq
                grp_ne[root] = g_ne
                grp_in[root] = g_in
                grp_num_lo[root] = g_num_lo
                grp_num_hi[root] = g_num_hi
                grp_str_lo[root] = g_str_lo
                grp_str_hi[root] = g_str_hi

            # Build ordering edges across equivalence-class roots and propagate lower/upper bounds & types transitively
            edges: dict[str, list[tuple[str, bool]]] = {}  # src -> [(dst, is_strict)]
            neq_pairs: set[frozenset[str]] = set()
            for id1, id2, op in pair_rels:
                r1, r2 = _uf_find(id1), _uf_find(id2)
                if r1 == r2:
                    if op in {"!=", "<", ">"}:
                        return False
                    continue
                if op == "!=":
                    neq_pairs.add(frozenset({r1, r2}))
                elif op == "<":
                    edges.setdefault(r1, []).append((r2, True))
                elif op == "<=":
                    edges.setdefault(r1, []).append((r2, False))
                elif op == ">":
                    edges.setdefault(r2, []).append((r1, True))
                elif op == ">=":
                    edges.setdefault(r2, []).append((r1, False))

            # Precompute reachability for strict `<` cycles and mutually `<=` roots that are also `!=`
            reach_any: dict[str, set[str]] = {}
            for start in list(edges):
                seen_state: set[tuple[str, bool]] = set()
                queue: list[tuple[str, bool]] = [(start, False)]
                r_any: set[str] = set()
                while queue:
                    cur, strict_so_far = queue.pop()
                    for nxt, is_strict in edges.get(cur, []):
                        ns = strict_so_far or is_strict
                        if nxt == start and ns:
                            return False
                        r_any.add(nxt)
                        if (nxt, ns) not in seen_state:
                            seen_state.add((nxt, ns))
                            queue.append((nxt, ns))
                reach_any[start] = r_any
            for pair in neq_pairs:
                ra, rb = tuple(pair)
                if rb in reach_any.get(ra, set()) and ra in reach_any.get(rb, set()):
                    return False

            def _cand_ok_domain(
                c: tuple[str, Any],
                d_types: set[str],
                d_eq: set[tuple[str, Any]],
                d_ne: set[tuple[str, Any]],
                d_num_lo: tuple[Fraction, bool] | None,
                d_num_hi: tuple[Fraction, bool] | None,
                d_str_lo: tuple[str, bool] | None,
                d_str_hi: tuple[str, bool] | None,
            ) -> bool:
                if c in d_ne:
                    return False
                if d_eq and c not in d_eq:
                    return False
                if d_types and c[0] not in d_types:
                    return False
                if c[0] == "num":
                    if d_num_lo is not None and (c[1] < d_num_lo[0] or (c[1] == d_num_lo[0] and d_num_lo[1])):
                        return False
                    if d_num_hi is not None and (c[1] > d_num_hi[0] or (c[1] == d_num_hi[0] and d_num_hi[1])):
                        return False
                if c[0] == "str":
                    if d_str_lo is not None and (c[1] < d_str_lo[0] or (c[1] == d_str_lo[0] and d_str_lo[1])):
                        return False
                    if d_str_hi is not None and (c[1] > d_str_hi[0] or (c[1] == d_str_hi[0] and d_str_hi[1])):
                        return False
                return True

            def _domain_nonempty(
                d_types: set[str],
                d_eq: set[tuple[str, Any]],
                d_ne: set[tuple[str, Any]],
                d_in: list[set[tuple[str, Any]]],
                d_num_lo: tuple[Fraction, bool] | None,
                d_num_hi: tuple[Fraction, bool] | None,
                d_str_lo: tuple[str, bool] | None,
                d_str_hi: tuple[str, bool] | None,
            ) -> bool:
                if len(d_types) > 1 or len(d_eq) > 1 or (d_eq & d_ne):
                    return False
                if d_num_lo is not None and d_num_hi is not None:
                    if d_num_lo[0] > d_num_hi[0] or (
                        d_num_lo[0] == d_num_hi[0]
                        and (d_num_lo[1] or d_num_hi[1] or ("num", d_num_lo[0]) in d_ne)
                    ):
                        return False
                if d_str_lo is not None and d_str_hi is not None:
                    if d_str_lo[0] > d_str_hi[0] or (
                        d_str_lo[0] == d_str_hi[0]
                        and (d_str_lo[1] or d_str_hi[1] or ("str", d_str_lo[0]) in d_ne)
                    ):
                        return False
                if d_types == {"bool"} and ("bool", True) in d_ne and ("bool", False) in d_ne:
                    return False
                if d_in:
                    cands = set(d_in[0])
                    for nxt in d_in[1:]:
                        cands &= nxt
                    if not any(_cand_ok_domain(c, d_types, d_eq, d_ne, d_num_lo, d_num_hi, d_str_lo, d_str_hi) for c in cands):
                        return False
                return True

            def _singleton_value(root: str) -> tuple[str, Any] | None:
                g_eq = grp_eq.get(root, set())
                if len(g_eq) == 1:
                    return next(iter(g_eq))
                nlo, nhi = grp_num_lo.get(root), grp_num_hi.get(root)
                if nlo is not None and nhi is not None and nlo[0] == nhi[0] and not nlo[1] and not nhi[1]:
                    return ("num", nlo[0])
                slo, shi = grp_str_lo.get(root), grp_str_hi.get(root)
                if slo is not None and shi is not None and slo[0] == shi[0] and not slo[1] and not shi[1]:
                    return ("str", slo[0])
                g_types = grp_types.get(root, set())
                g_ne = grp_ne.get(root, set())
                if g_types == {"bool"}:
                    if ("bool", False) in g_ne:
                        return ("bool", True)
                    if ("bool", True) in g_ne:
                        return ("bool", False)
                return None

            def _str_matches(s_val: str, op_k: str, sub: str) -> bool:
                if op_k == "starts with":
                    return s_val.startswith(sub)
                if op_k == "ends with":
                    return s_val.endswith(sub)
                return sub in s_val

            def _next_prefix(p: str) -> str | None:
                base = p.rstrip("\U0010ffff")
                if not base:
                    return None
                return base[:-1] + chr(ord(base[-1]) + 1)

            # Initialize singletons and finite candidate sets per equivalence class
            root_singletons: dict[str, tuple[str, Any] | None] = {}
            feasible_vals: dict[str, set[tuple[str, Any]] | None] = {}
            for root in groups:
                g_types = grp_types.get(root, set())
                g_eq = grp_eq.get(root, set())
                g_ne = grp_ne.get(root, set())
                g_in = grp_in.get(root, [])
                g_num_lo, g_num_hi = grp_num_lo.get(root), grp_num_hi.get(root)
                g_str_lo, g_str_hi = grp_str_lo.get(root), grp_str_hi.get(root)
                if not _domain_nonempty(g_types, g_eq, g_ne, g_in, g_num_lo, g_num_hi, g_str_lo, g_str_hi):
                    return False
                sv = _singleton_value(root)
                root_singletons[root] = sv
                if sv is not None:
                    feasible_vals[root] = {sv}
                elif g_in:
                    cands = set(g_in[0])
                    for nxt in g_in[1:]:
                        cands &= nxt
                    feasible_vals[root] = {
                        c for c in cands
                        if _cand_ok_domain(c, g_types, g_eq, g_ne, g_num_lo, g_num_hi, g_str_lo, g_str_hi)
                    }
                    if not feasible_vals[root]:
                        return False
                elif g_types == {"bool"}:
                    feasible_vals[root] = {("bool", True), ("bool", False)} - g_ne
                    if not feasible_vals[root]:
                        return False
                else:
                    feasible_vals[root] = None

            def _resolve_sc(sc: tuple[str, Any]) -> tuple[str, Any]:
                if sc[0] == "param":
                    pr = _uf_find("$" + sc[1])
                    sv = root_singletons.get(pr)
                    return sv if sv is not None else ("param", pr)
                return sc

            # Unified monotone fixed-point propagation over intervals, STARTS WITH bounds, types,
            # finite IN candidate sets, membership P/N sets, <> singletons, and string predicates
            fp_changed = True
            while fp_changed:
                fp_changed = False

                # 1. Project finite candidate sets (single-type min/max) and STARTS WITH prefixes into continuous bounds
                for root, fv in feasible_vals.items():
                    if fv is not None:
                        if not fv:
                            return False
                        types_in_fv = {c[0] for c in fv}
                        if len(types_in_fv) == 1:
                            t_only = next(iter(types_in_fv))
                            if t_only not in grp_types.setdefault(root, set()):
                                grp_types[root].add(t_only)
                                fp_changed = True
                            if t_only == "num":
                                mn = min(c[1] for c in fv)
                                mx = max(c[1] for c in fv)
                                nlo, nhi = _tighten_interval(grp_num_lo.get(root), grp_num_hi.get(root), ">=", mn)
                                nlo, nhi = _tighten_interval(nlo, nhi, "<=", mx)
                                if nlo != grp_num_lo.get(root) or nhi != grp_num_hi.get(root):
                                    grp_num_lo[root], grp_num_hi[root] = nlo, nhi
                                    fp_changed = True
                            elif t_only == "str":
                                mn_s = min(c[1] for c in fv)
                                mx_s = max(c[1] for c in fv)
                                slo, shi = _tighten_interval(grp_str_lo.get(root), grp_str_hi.get(root), ">=", mn_s)
                                slo, shi = _tighten_interval(slo, shi, "<=", mx_s)
                                if slo != grp_str_lo.get(root) or shi != grp_str_hi.get(root):
                                    grp_str_lo[root], grp_str_hi[root] = slo, shi
                                    fp_changed = True

                for k, op_k, sc in str_pred_pos:
                    if op_k == "starts with":
                        rk = _uf_find(k)
                        r_sc = _resolve_sc(sc)
                        if r_sc[0] == "str":
                            p = r_sc[1]
                            slo, shi = _tighten_interval(grp_str_lo.get(rk), grp_str_hi.get(rk), ">=", p)
                            if (p_hi := _next_prefix(p)) is not None:
                                slo, shi = _tighten_interval(slo, shi, "<", p_hi)
                            if slo != grp_str_lo.get(rk) or shi != grp_str_hi.get(rk):
                                grp_str_lo[rk], grp_str_hi[rk] = slo, shi
                                fp_changed = True

                # 2. Propagate types and numeric/string bounds transitively along `<` / `<=` edges
                for r1, out_edges in edges.items():
                    for r2, is_strict in out_edges:
                        for t in list(grp_types.get(r1, set())):
                            if t in {"num", "str"} and t not in grp_types.setdefault(r2, set()):
                                grp_types[r2].add(t)
                                fp_changed = True
                        for t in list(grp_types.get(r2, set())):
                            if t in {"num", "str"} and t not in grp_types.setdefault(r1, set()):
                                grp_types[r1].add(t)
                                fp_changed = True
                        if (lo1 := grp_num_lo.get(r1)) is not None:
                            new_lo, _ = _tighten_interval(grp_num_lo.get(r2), grp_num_hi.get(r2), ">" if (lo1[1] or is_strict) else ">=", lo1[0])
                            if new_lo != grp_num_lo.get(r2):
                                grp_num_lo[r2] = new_lo
                                fp_changed = True
                        if (hi2 := grp_num_hi.get(r2)) is not None:
                            _, new_hi = _tighten_interval(grp_num_lo.get(r1), grp_num_hi.get(r1), "<" if (hi2[1] or is_strict) else "<=", hi2[0])
                            if new_hi != grp_num_hi.get(r1):
                                grp_num_hi[r1] = new_hi
                                fp_changed = True
                        if (lo1s := grp_str_lo.get(r1)) is not None:
                            new_lo_s, _ = _tighten_interval(grp_str_lo.get(r2), grp_str_hi.get(r2), ">" if (lo1s[1] or is_strict) else ">=", lo1s[0])
                            if new_lo_s != grp_str_lo.get(r2):
                                grp_str_lo[r2] = new_lo_s
                                fp_changed = True
                        if (hi2s := grp_str_hi.get(r2)) is not None:
                            _, new_hi_s = _tighten_interval(grp_str_lo.get(r1), grp_str_hi.get(r1), "<" if (hi2s[1] or is_strict) else "<=", hi2s[0])
                            if new_hi_s != grp_str_hi.get(r1):
                                grp_str_hi[r1] = new_hi_s
                                fp_changed = True

                # 3. Validate non-emptiness and filter finite candidate sets against propagated bounds/types
                for root in groups:
                    g_types = grp_types.get(root, set())
                    g_eq = grp_eq.get(root, set())
                    g_ne = grp_ne.get(root, set())
                    g_in = grp_in.get(root, [])
                    g_num_lo, g_num_hi = grp_num_lo.get(root), grp_num_hi.get(root)
                    g_str_lo, g_str_hi = grp_str_lo.get(root), grp_str_hi.get(root)
                    if not _domain_nonempty(g_types, g_eq, g_ne, g_in, g_num_lo, g_num_hi, g_str_lo, g_str_hi):
                        return False
                    if (fv := feasible_vals.get(root)) is not None:
                        before = len(fv)
                        fv.intersection_update({
                            c for c in fv
                            if _cand_ok_domain(c, g_types, g_eq, g_ne, g_num_lo, g_num_hi, g_str_lo, g_str_hi)
                        })
                        if not fv:
                            return False
                        if len(fv) < before:
                            fp_changed = True
                    sv = _singleton_value(root)
                    if sv is not None and root_singletons.get(root) is None:
                        root_singletons[root] = sv
                        feasible_vals[root] = {sv}
                        fp_changed = True
                    elif (fv := feasible_vals.get(root)) is not None and len(fv) == 1 and root_singletons.get(root) is None:
                        root_singletons[root] = next(iter(fv))
                        fp_changed = True

                # 4. Prune finite candidate sets using list P/N membership, <> singletons, and string predicates
                list_P: dict[str, set[tuple[str, Any]]] = {}
                list_N: dict[str, set[tuple[str, Any]]] = {}
                for l_k, sc in elem_in:
                    lr = _uf_find(l_k)
                    r_sc = _resolve_sc(sc)
                    if r_sc[0] != "param":
                        list_P.setdefault(lr, set()).add(r_sc)
                for l_k, sc in elem_not_in:
                    lr = _uf_find(l_k)
                    r_sc = _resolve_sc(sc)
                    if r_sc[0] != "param":
                        list_N.setdefault(lr, set()).add(r_sc)
                for a_k, b_k in ident_in:
                    er, lr = _uf_find(a_k), _uf_find(b_k)
                    if (sv := root_singletons.get(er)) is not None:
                        list_P.setdefault(lr, set()).add(sv)
                for a_k, b_k in ident_not_in:
                    er, lr = _uf_find(a_k), _uf_find(b_k)
                    if (sv := root_singletons.get(er)) is not None:
                        list_N.setdefault(lr, set()).add(sv)
                for lr in set(list_P) & set(list_N):
                    if list_P[lr] & list_N[lr]:
                        return False

                for a_k, b_k in ident_in:
                    er, lr = _uf_find(a_k), _uf_find(b_k)
                    if (fv := feasible_vals.get(er)) is not None and (bad := list_N.get(lr)):
                        before = len(fv)
                        fv -= bad
                        if not fv:
                            return False
                        if len(fv) < before:
                            fp_changed = True
                for a_k, b_k in ident_not_in:
                    er, lr = _uf_find(a_k), _uf_find(b_k)
                    if (fv := feasible_vals.get(er)) is not None and (bad := list_P.get(lr)):
                        before = len(fv)
                        fv -= bad
                        if not fv:
                            return False
                        if len(fv) < before:
                            fp_changed = True
                for pair in neq_pairs:
                    ra, rb = tuple(pair)
                    sa, sb = root_singletons.get(ra), root_singletons.get(rb)
                    if sa is not None and sb is not None and sa == sb:
                        return False
                    if sb is not None and (fva := feasible_vals.get(ra)) is not None and sb in fva:
                        fva.discard(sb)
                        if not fva:
                            return False
                        fp_changed = True
                    if sa is not None and (fvb := feasible_vals.get(rb)) is not None and sa in fvb:
                        fvb.discard(sa)
                        if not fvb:
                            return False
                        fp_changed = True
                for k, op_k, sc in str_pred_pos:
                    rk = _uf_find(k)
                    r_sc = _resolve_sc(sc)
                    if r_sc[0] == "str" and (fv := feasible_vals.get(rk)) is not None:
                        before = len(fv)
                        fv.intersection_update({c for c in fv if c[0] == "str" and _str_matches(c[1], op_k, r_sc[1])})
                        if not fv:
                            return False
                        if len(fv) < before:
                            fp_changed = True
                for k, op_k, sc in str_pred_neg:
                    rk = _uf_find(k)
                    r_sc = _resolve_sc(sc)
                    if r_sc[0] == "str" and (fv := feasible_vals.get(rk)) is not None:
                        before = len(fv)
                        fv.intersection_update({c for c in fv if c[0] == "str" and not _str_matches(c[1], op_k, r_sc[1])})
                        if not fv:
                            return False
                        if len(fv) < before:
                            fp_changed = True
                for root, fv in feasible_vals.items():
                    if fv is not None and len(fv) == 1 and root_singletons.get(root) is None:
                        root_singletons[root] = next(iter(fv))
                        fp_changed = True

            # Unify root-level membership (ident IN list and $param IN list)
            def _mem_keys(is_ident_pair: bool, a_item: Any, b_item: Any) -> set[tuple[str, Any, str]]:
                out_m: set[tuple[str, Any, str]] = set()
                if is_ident_pair:
                    er, lr = _uf_find(a_item), _uf_find(b_item)
                    out_m.add(("root", er, lr))
                    if (sv := root_singletons.get(er)) is not None:
                        out_m.add(("val", sv, lr))
                else:
                    lr = _uf_find(a_item)
                    if b_item[0] == "param":
                        pr = _uf_find("$" + b_item[1])
                        out_m.add(("root", pr, lr))
                        if (sv := root_singletons.get(pr)) is not None:
                            out_m.add(("val", sv, lr))
                    else:
                        out_m.add(("val", b_item, lr))
                return out_m

            mem_pos: set[tuple[str, Any, str]] = set()
            mem_neg: set[tuple[str, Any, str]] = set()
            for a_k, b_k in ident_in:
                mem_pos.update(_mem_keys(True, a_k, b_k))
            for a_k, b_k in ident_not_in:
                mem_neg.update(_mem_keys(True, a_k, b_k))
            for l_k, sc in elem_in:
                mem_pos.update(_mem_keys(False, l_k, sc))
            for l_k, sc in elem_not_in:
                mem_neg.update(_mem_keys(False, l_k, sc))
            if mem_pos & mem_neg:
                return False

            # Check STARTS WITH / ENDS WITH / CONTAINS contradictions, empty/self negations, implications, and bounds
            str_pos_r = {(_uf_find(k), op_k, _resolve_sc(sc)) for k, op_k, sc in str_pred_pos}
            str_neg_r = {(_uf_find(k), op_k, _resolve_sc(sc)) for k, op_k, sc in str_pred_neg}
            if str_pos_r & str_neg_r:
                return False

            pos_by_root: dict[str, list[tuple[str, tuple[str, Any]]]] = {}
            for r_k, op_k, sc in str_pos_r:
                pos_by_root.setdefault(r_k, []).append((op_k, sc))
                sv = root_singletons.get(r_k)
                if sv is not None and sv[0] == "str" and sc[0] == "str" and not _str_matches(sv[1], op_k, sc[1]):
                    return False
                if op_k == "starts with" and sc[0] == "str":
                    p = sc[1]
                    if (shi := grp_str_hi.get(r_k)) is not None and (shi[0] < p or (shi[0] == p and shi[1])):
                        return False
                    if p and (slo := grp_str_lo.get(r_k)) is not None and p < slo[0][: len(p)]:
                        return False

            # Two positive prefixes (or two positive suffixes) on the same root must have one extend the other
            for r_k, preds in pos_by_root.items():
                prefixes = [sc[1] for op_k, sc in preds if op_k == "starts with" and sc[0] == "str"]
                for i_p in range(len(prefixes)):
                    for j_p in range(i_p + 1, len(prefixes)):
                        if not (prefixes[i_p].startswith(prefixes[j_p]) or prefixes[j_p].startswith(prefixes[i_p])):
                            return False
                suffixes = [sc[1] for op_k, sc in preds if op_k == "ends with" and sc[0] == "str"]
                for i_s in range(len(suffixes)):
                    for j_s in range(i_s + 1, len(suffixes)):
                        if not (suffixes[i_s].endswith(suffixes[j_s]) or suffixes[j_s].endswith(suffixes[i_s])):
                            return False

            def _str_pred_implies(pos_op: str, pos_sc: tuple[str, Any], neg_op: str, neg_sc: tuple[str, Any]) -> bool:
                if pos_sc == neg_sc:
                    return pos_op == neg_op or (pos_op in {"starts with", "ends with"} and neg_op == "contains")
                if pos_sc[0] == "str" and neg_sc[0] == "str":
                    p, q = pos_sc[1], neg_sc[1]
                    if neg_op == "contains":
                        return q in p
                    if pos_op == "starts with" and neg_op == "starts with":
                        return p.startswith(q)
                    if pos_op == "ends with" and neg_op == "ends with":
                        return p.endswith(q)
                return False

            for r_k, neg_op, neg_sc in str_neg_r:
                if neg_sc == ("str", ""):
                    return False
                if neg_sc[0] == "param" and neg_sc[1] == r_k:
                    return False
                sv = root_singletons.get(r_k)
                if sv is not None and sv[0] == "str" and neg_sc[0] == "str" and _str_matches(sv[1], neg_op, neg_sc[1]):
                    return False
                for pos_op, pos_sc in pos_by_root.get(r_k, []):
                    if _str_pred_implies(pos_op, pos_sc, neg_op, neg_sc):
                        return False
            return True

        def _iter_top_level_maps(text: str) -> list[tuple[int, str]]:
            """Return (open_brace_index, inner_body) for each brace map outside strings."""
            maps: list[tuple[int, str]] = []
            depth = 0
            quote: str | None = None
            start_idx: int | None = None
            i = 0
            n = len(text)
            while i < n:
                ch = text[i]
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
                elif ch == "{":
                    if depth == 0:
                        start_idx = i
                    depth += 1
                elif ch == "}" and depth > 0:
                    depth -= 1
                    if depth == 0 and start_idx is not None:
                        maps.append((start_idx, text[start_idx + 1 : i]))
                        start_idx = None
                i += 1
            return maps

        def _find_enclosing_pattern_open(text: str, pos: int) -> int | None:
            """Return the index of the enclosing `(` or `[` immediately containing `pos` outside strings."""
            depth = 0
            quote: str | None = None
            open_stack: list[int] = []
            i = 0
            while i < pos:
                ch = text[i]
                if quote is not None:
                    if ch == "\\" and i + 1 < pos:
                        i += 2
                        continue
                    if ch == quote:
                        quote = None
                    i += 1
                    continue
                if ch in {"'", '"'}:
                    quote = ch
                elif ch in "([":
                    open_stack.append(i)
                    depth += 1
                elif ch in ")]" and depth > 0:
                    open_stack.pop()
                    depth -= 1
                i += 1
            return open_stack[-1] if open_stack else None

        def _extract_pattern_wheres(text: str) -> list[str]:
            """Extract inline `WHERE <pred>` predicates inside `(...)` or `[...]` in MATCH patterns."""
            out_w: list[str] = []
            depth = 0
            quote: str | None = None
            i = 0
            n = len(text)
            where_re = re.compile(r"where\b", re.I)
            while i < n:
                ch = text[i]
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
                elif depth >= 1:
                    prev_ok = i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "_.")
                    if prev_ok and (mw := where_re.match(text, i)):
                        start_w = mw.end()
                        target_depth = depth - 1
                        j = start_w
                        q2: str | None = None
                        d2 = depth
                        while j < n:
                            c2 = text[j]
                            if q2 is not None:
                                if c2 == "\\" and j + 1 < n:
                                    j += 2
                                    continue
                                if c2 == q2:
                                    q2 = None
                                j += 1
                                continue
                            if c2 in {"'", '"'}:
                                q2 = c2
                            elif c2 in "([{":
                                d2 += 1
                            elif c2 in ")]}":
                                d2 -= 1
                                if d2 == target_depth:
                                    break
                            j += 1
                        out_w.append(text[start_w:j].strip())
                        i = j
                        continue
                    i += 1
                else:
                    i += 1
            return out_w

        # Walk MATCH, OPTIONAL MATCH, WITH, and WHERE clauses in query order, carrying surviving domain across WITH
        shared_domain = _new_domain()
        opt_domain: dict[str, Any] | None = None
        opt_new_vars: set[str] = set()
        opt_failed = False
        opt_side_eqs: list[tuple[str, str]] = []  # (canon_prop, raw_scalar_expr) for vars introduced by OPTIONAL MATCH
        bound_vars: set[str] = set()
        signal_vars: set[str] = set()
        excursion_vars: set[str] = set()
        scope_map: dict[str, str] = {}
        has_seen_with = False
        last_match_optional = False

        def _check_opt_side_domain() -> bool:
            if not opt_side_eqs:
                return True
            forced: list[str] = []
            nn = shared_domain["must_nonnull"]
            eq_p = shared_domain["eq_parent"]
            def _root_of(k: str) -> str:
                while eq_p.get(k, k) != k:
                    k = eq_p[k]
                return k
            nn_roots = {_root_of(x) for x in nn}
            for canon_prop, raw_val in opt_side_eqs:
                base_node = canon_prop.split(".", 1)[0]
                if (
                    canon_prop in nn
                    or base_node in nn
                    or _root_of(canon_prop) in nn_roots
                    or _root_of(base_node) in nn_roots
                ):
                    forced.append(f"{canon_prop} = {raw_val}")
            if not forced:
                return True
            return _apply_and_check_where(" AND ".join(forced), shared_domain, {})

        for clause_idx, (kw, body) in enumerate(clauses_code):
            if kw in {"match", "optional match"}:
                last_match_optional = kw == "optional match"
                body_nostr = _strip_cypher_comments(body, strip_strings=True)
                pat_var_names = [
                    nm.group(1)
                    for nm in re.finditer(
                        r"[\(\[]\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?::|[\)\]]|\{|\*|\bwhere\b)",
                        body_nostr,
                        re.I,
                    )
                ]
                if has_seen_with:
                    for var_name in pat_var_names:
                        if var_name not in scope_map:
                            scope_map[var_name] = f"__m{clause_idx}_{var_name}"
                canon_pat_vars = [_canon_ident(v, scope_map) for v in pat_var_names]
                if not last_match_optional:
                    opt_domain = None
                    opt_new_vars = set()
                    opt_failed = False
                    for cv in canon_pat_vars:
                        bound_vars.add(cv)
                        shared_domain["must_nonnull"].add(cv)
                    for sm in re.finditer(
                        r"\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*(:[^(){}\[\]]+?)(?=\s*(?:\{|\)|\bwhere\b))",
                        body_nostr,
                        re.I,
                    ):
                        lbl_expr = sm.group(2)
                        if "|" in lbl_expr or "!" in lbl_expr:
                            continue
                        cv_lbl = _canon_ident(sm.group(1), scope_map)
                        if re.search(r":\s*Signal\b", lbl_expr):
                            signal_vars.add(cv_lbl)
                            excursion_vars.add(cv_lbl)
                        if re.search(r":\s*Risk\b", lbl_expr):
                            excursion_vars.add(cv_lbl)
                    if shared_domain["must_null"] & shared_domain["must_nonnull"]:
                        return False, "degenerate_cypher_where_false"
                    target_dom = shared_domain
                else:
                    opt_new_vars = {cv for cv in canon_pat_vars if cv not in bound_vars}
                    opt_domain = _clone_domain(shared_domain)
                    opt_domain["must_nonnull"].update(opt_new_vars)
                    opt_failed = False
                    target_dom = opt_domain
                # Fold named node/relationship property maps (any label expression including `&`, `|`, `!`, ranges) into domain
                for m_pos, m_body in _iter_top_level_maps(body):
                    open_pos = _find_enclosing_pattern_open(body, m_pos)
                    if open_pos is None:
                        continue
                    inner_pre = body[open_pos + 1 : m_pos].strip()
                    m_var = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?=\s*(?:$|:|\*))", inner_pre)
                    if not m_var:
                        continue
                    pat_var = m_var.group(1)
                    canon_pat = _canon_ident(pat_var, scope_map)
                    map_eqs: list[str] = []
                    for entry in _split_top_level(m_body, r","):
                        kv = _split_top_level(entry, r":")
                        if len(kv) != 2:
                            continue
                        k_id, v_expr = kv[0].strip(), kv[1].strip()
                        if _IDENT_RE.fullmatch(k_id) and "." not in k_id and _parse_scalar(v_expr) is not None:
                            map_eqs.append(f"{pat_var}.{k_id} = {v_expr}")
                            if last_match_optional and canon_pat in opt_new_vars:
                                opt_side_eqs.append((_canon_ident(f"{pat_var}.{k_id}", scope_map), v_expr))
                    if map_eqs:
                        if last_match_optional:
                            if not opt_failed and not _apply_and_check_where(" AND ".join(map_eqs), target_dom, scope_map):
                                opt_failed = True
                        elif not _apply_and_check_where(" AND ".join(map_eqs), target_dom, scope_map):
                            return False, "degenerate_cypher_where_false"
                # Validate inline pattern-scoped WHERE predicates (e.g. `(v:Review {...} WHERE ...)`) in the same domain
                for p_where in _extract_pattern_wheres(body):
                    if last_match_optional:
                        if not opt_failed and not _apply_and_check_where(p_where, target_dom, scope_map):
                            opt_failed = True
                    elif not _apply_and_check_where(p_where, target_dom, scope_map):
                        return False, "degenerate_cypher_where_false"
                if last_match_optional:
                    if opt_failed:
                        shared_domain["must_null"].update(opt_new_vars)
                elif not _check_opt_side_domain():
                    return False, "degenerate_cypher_where_false"
            elif kw == "with":
                last_match_optional = False
                opt_domain = None
                opt_new_vars = set()
                opt_failed = False
                next_scope: dict[str, str] = {}
                for item in _split_top_level(body, r","):
                    it_clean = re.sub(r"^distinct\s+", "", item, flags=re.I).strip()
                    if m_as := re.fullmatch(r"(.+?)\s+as\s+([A-Za-z_][A-Za-z0-9_]*)", it_clean, re.I):
                        src_id = _parse_ident(m_as.group(1))
                        dst_id = _parse_ident(m_as.group(2))
                        if dst_id is not None:
                            next_scope[dst_id] = (
                                _canon_ident(src_id, scope_map)
                                if src_id is not None
                                else f"__w{clause_idx}_{dst_id}"
                            )
                    else:
                        bare_id = _parse_ident(it_clean)
                        if bare_id is not None:
                            next_scope[bare_id] = _canon_ident(bare_id, scope_map)
                scope_map = next_scope
                has_seen_with = True
            elif kw == "where":
                if last_match_optional:
                    if opt_domain is not None and not opt_failed:
                        if not _apply_and_check_where(body, opt_domain, scope_map):
                            opt_failed = True
                            shared_domain["must_null"].update(opt_new_vars)
                else:
                    if not _apply_and_check_where(body, shared_domain, scope_map):
                        return False, "degenerate_cypher_where_false"
                    if not _check_opt_side_domain():
                        return False, "degenerate_cypher_where_false"
        uses_prior_param = bool(plan_meta.get("params")) and bool(re.search(r"\$prior_[a-z_]+\b", cypher_nostr))
        if case.get("expected_where_must_include"):
            cypher_low = cypher_code.lower()
            if isinstance(plan_meta.get("params"), dict):
                param_lits: dict[str, str] = {}
                for pk, pv in plan_meta["params"].items():
                    if isinstance(pv, bool):
                        param_lits[pk.lower()] = "true" if pv else "false"
                    elif isinstance(pv, str):
                        param_lits[pk.lower()] = repr(pv.lower())
                    elif isinstance(pv, (int, float)):
                        param_lits[pk.lower()] = str(pv)
                    elif isinstance(pv, list):
                        param_lits[pk.lower()] = "[" + ", ".join(repr(str(x).lower()) for x in pv) + "]"
                if param_lits:
                    _, _pre_in_str = _mask_cypher_strings(cypher_low)
                    cypher_low = re.sub(
                        r"\$([a-z_][a-z0-9_]*)\b",
                        lambda m: m.group(0) if _pre_in_str[m.start()] else param_lits.get(m.group(1), m.group(0)),
                        cypher_low,
                    )
            clauses_low = _extract_clauses_ordered(cypher_low, _CLAUSE_KWS)
            # Identify anti-join OPTIONAL MATCH clauses: single-component OPTIONAL MATCH introducing
            # new variable(s) where a later mandatory WHERE asserts `v IS NULL` on an in-scope optional var.
            # Only maps/predicates constraining those optional anti-join vars (not outer bound vars) count as mandatory pins.
            antijoin_opt_vars: dict[int, set[str]] = {}
            bound_low: set[str] = set()
            opt_origin_low: dict[str, tuple[int, str]] = {}
            armed_opt_origin_low: dict[str, tuple[int, str]] = {}
            in_opt_clause = False

            def _scan_clause_vars(c_text: str) -> tuple[set[str], set[str]]:
                n_vars = {nm.group(1) for nm in re.finditer(r"\(\s*([a-z_][a-z0-9_]*)\s*(?::|\)|\{|where\b)", c_text)}
                r_vars = {nm.group(1) for nm in re.finditer(r"\[\s*([a-z_][a-z0-9_]*)\s*(?::|\]|\{|\*|where\b)", c_text)}
                p_vars = {pv.lower() for pv in _extract_depth0_path_vars(c_text)}
                return n_vars | r_vars | p_vars, p_vars

            for ci, (c_kw, c_body) in enumerate(clauses_low):
                if c_kw == "match":
                    in_opt_clause = False
                    c_nostr = _strip_cypher_comments(c_body, strip_strings=True)
                    m_vars, _ = _scan_clause_vars(c_nostr)
                    bound_low.update(m_vars)
                    for mv in m_vars:
                        opt_origin_low.pop(mv, None)
                        armed_opt_origin_low.pop(mv, None)
                elif c_kw == "optional match":
                    in_opt_clause = True
                    c_nostr = _strip_cypher_comments(c_body, strip_strings=True)
                    o_vars, o_pvars = _scan_clause_vars(c_nostr)
                    new_o_vars = o_vars - bound_low
                    bound_low.update(o_vars)
                    for pv in o_pvars:
                        opt_origin_low.pop(pv, None)
                        armed_opt_origin_low.pop(pv, None)
                    if len(_split_top_level(c_nostr, r",")) == 1:
                        for ov in new_o_vars - o_pvars:
                            opt_origin_low[ov] = (ci, ov)
                elif c_kw == "with":
                    in_opt_clause = False
                    next_bound: set[str] = set()
                    next_opt_origin: dict[str, tuple[int, str]] = {}
                    next_armed: dict[str, tuple[int, str]] = {}
                    for it in _split_top_level(_strip_cypher_comments(c_body, strip_strings=True), r","):
                        it_c = re.sub(r"^distinct\s+", "", it, flags=re.I).strip()
                        if pm_l := re.fullmatch(r"([a-z_][a-z0-9_]*)(?:\s+as\s+([a-z_][a-z0-9_]*))?", it_c):
                            s_n, d_n = pm_l.group(1), pm_l.group(2) or pm_l.group(1)
                            if s_n in bound_low:
                                next_bound.add(d_n)
                            if s_n in opt_origin_low:
                                next_opt_origin[d_n] = opt_origin_low[s_n]
                                next_armed[d_n] = opt_origin_low[s_n]
                            elif s_n in armed_opt_origin_low:
                                next_armed[d_n] = armed_opt_origin_low[s_n]
                        elif am_l := re.search(r"\bas\s+([a-z_][a-z0-9_]*)$", it_c):
                            next_bound.add(am_l.group(1))
                    bound_low = next_bound
                    opt_origin_low = next_opt_origin
                    armed_opt_origin_low = next_armed
                elif c_kw == "where":
                    if not in_opt_clause and armed_opt_origin_low:
                        wb_ns = _strip_cypher_comments(c_body, strip_strings=True)
                        if not re.search(r"\b(?:or|xor)\b", wb_ns):
                            for conj in _split_top_level(wb_ns, r"\band\b"):
                                c_un = _unwrap_parens(conj)
                                if nm_null := re.fullmatch(r"([a-z_][a-z0-9_]*)\s+is\s+null", c_un):
                                    if nm_null.group(1) in armed_opt_origin_low:
                                        o_ci, orig_ov = armed_opt_origin_low[nm_null.group(1)]
                                        antijoin_opt_vars.setdefault(o_ci, set()).add(orig_ov)

            def _filter_antijoin_where(w_text: str, aj_vars: set[str]) -> list[str]:
                kept: list[str] = []
                for conj in _split_top_level(w_text, r"\band\b"):
                    c_ns = _strip_cypher_comments(conj, strip_strings=True)
                    ref_vars = set(re.findall(r"\b([a-z_][a-z0-9_]*)\.[a-z_][a-z0-9_]*", c_ns))
                    if ref_vars and ref_vars <= aj_vars:
                        kept.append(conj)
                return kept

            match_map_bodies: list[str] = []
            mand_where_chunks: list[str] = []
            prev_was_opt_low = False
            prev_opt_aj_vars: set[str] = set()
            for ci, (c_kw, c_body) in enumerate(clauses_low):
                if c_kw == "match":
                    prev_was_opt_low = False
                    prev_opt_aj_vars = set()
                    match_map_bodies.extend(m_body for _, m_body in _iter_top_level_maps(c_body))
                    mand_where_chunks.extend(_extract_pattern_wheres(c_body))
                elif c_kw == "optional match":
                    prev_was_opt_low = True
                    prev_opt_aj_vars = antijoin_opt_vars.get(ci, set())
                    if prev_opt_aj_vars:
                        for m_pos, m_body in _iter_top_level_maps(c_body):
                            open_i = _find_enclosing_pattern_open(c_body, m_pos)
                            if open_i is not None:
                                vm = re.match(r"[\(\[]\s*([a-z_][a-z0-9_]*)\b", c_body[open_i:m_pos])
                                if vm and vm.group(1) in prev_opt_aj_vars:
                                    match_map_bodies.append(m_body)
                        for pw in _extract_pattern_wheres(c_body):
                            mand_where_chunks.extend(_filter_antijoin_where(pw, prev_opt_aj_vars))
                elif c_kw == "with":
                    prev_was_opt_low = False
                    prev_opt_aj_vars = set()
                elif c_kw == "where":
                    if not prev_was_opt_low:
                        mand_where_chunks.append(c_body)
                    elif prev_opt_aj_vars:
                        mand_where_chunks.extend(_filter_antijoin_where(c_body, prev_opt_aj_vars))
            mand_where_low = " and ".join(mand_where_chunks)
            cypher_masked, in_str = _mask_cypher_strings(mand_where_low)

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
                if map_pat and not want_odd:
                    for m_body in match_map_bodies:
                        for entry in _split_top_level(m_body, r","):
                            kv = _split_top_level(entry, r":")
                            if len(kv) != 2:
                                continue
                            k_raw, v_raw = kv[0].strip(), kv[1].strip()
                            if (
                                re.fullmatch(fld_pat, k_raw)
                                and _parse_scalar(v_raw) is not None
                                and re.fullmatch(map_pat, v_raw)
                            ):
                                return True
                for pm in re.finditer(rf"\b[a-z_][a-z0-9_]*\.{fld_pat}\b\s*{rest_pat}", mand_where_low):
                    if in_str[pm.start()]:
                        continue
                    if (_preceding_not_count(cypher_masked, pm.start()) % 2 == 1) == want_odd:
                        return True
                return False

            for clause in case["expected_where_must_include"]:
                cm = re.match(r"^\s*([a-z_][a-z0-9_]*)\s*(!=|>=|<=|=|>|<|\bin\b)\s*(.+?)\s*$", clause, re.I)
                if not cm:
                    return False, f"missing_cypher_where_{clause}"
                fld, op_s, rhs_raw = cm.group(1).lower(), cm.group(2).lower(), cm.group(3).strip().lower()
                _YES_PAT = r"(?:'yes'(?!')|\"yes\"(?!\")|(?<![a-z0-9_.'\"-])true(?![a-z0-9_.'\"-]))"
                _NO_PAT = r"(?:'no'(?!')|\"no\"(?!\")|(?<![a-z0-9_.'\"-])false(?![a-z0-9_.'\"-]))"
                _FALSE_PAT = r"(?<![a-z0-9_.'\"-])false(?![a-z0-9_.'\"-])"
                fld_esc = re.escape(fld)
                def _exact_lit_pat(val_raw: str) -> str:
                    val_esc = re.escape(val_raw)
                    if re.fullmatch(r"(?:true|false|[+-]?\d+(?:\.\d+)?)", val_raw):
                        return rf"(?:'{val_esc}'(?!')|\"{val_esc}\"(?!\")|(?<![a-z0-9_.'\"-]){val_esc}(?![a-z0-9_.'\"-]))"
                    return rf"(?:'{val_esc}'(?!')|\"{val_esc}\"(?!\"))"

                if fld == "open_repair" and op_s == "=" and rhs_raw == "yes":
                    ok_c = (
                        _has_pred_with_parity("open_repair", rf"=\s*{_YES_PAT}", want_odd=False, map_pat=_YES_PAT)
                        or (
                            bool(re.search(r":repair\b", cypher_nostr.lower()))
                            and (
                                _has_pred_with_parity("closed", rf"=\s*{_FALSE_PAT}", want_odd=False, map_pat=_FALSE_PAT)
                                or ("closed", False) in shared_domain["bare_bool_props"]
                            )
                        )
                    )
                elif fld == "excursion_hours" and op_s == ">" and rhs_raw in {"0", "0.0"}:
                    exc_ok = False
                    for ev_v in excursion_vars:
                        lo_iv = shared_domain["num_iv"].get(f"{ev_v}.excursion_hours", (None, None))[0]
                        if lo_iv is not None and (lo_iv[0] > 0 or (lo_iv[0] == 0 and lo_iv[1])):
                            exc_ok = True
                            break
                    if not exc_ok:
                        for sv in signal_vars:
                            st_k = f"{sv}.status"
                            ne_st = shared_domain["ne_vals"].get(st_k, set()) | shared_domain["not_in_vals"].get(st_k, set())
                            if any(v[0] == "str" and str(v[1]).lower() == "normal" for v in ne_st):
                                exc_ok = True
                                break
                            for s_set in shared_domain["in_sets"].get(st_k, []):
                                if len(s_set) == 2 and {
                                    str(v[1]).lower() for v in s_set if v[0] == "str"
                                } == {"standard_exceedance", "critical_exceedance"}:
                                    exc_ok = True
                                    break
                            if exc_ok:
                                break
                    ok_c = exc_ok
                elif op_s == "=":
                    if rhs_raw == "yes":
                        ok_c = _has_pred_with_parity(fld_esc, rf"=\s*{_YES_PAT}", want_odd=False, map_pat=_YES_PAT)
                    elif rhs_raw == "no":
                        ok_c = (
                            _has_pred_with_parity(fld_esc, rf"=\s*{_NO_PAT}", want_odd=False, map_pat=_NO_PAT)
                            or (fld, False) in shared_domain["bare_bool_props"]
                        )
                    else:
                        lit_pat = _exact_lit_pat(rhs_raw)
                        ok_c = (
                            _has_pred_with_parity(
                                fld_esc,
                                rf"=\s*{lit_pat}",
                                want_odd=False,
                                map_pat=lit_pat,
                            )
                            or any(
                                not in_str[pm.start()]
                                and not in_str[pm.end() - 1]
                                and _preceding_not_count(cypher_masked, pm.start()) % 2 == 0
                                for pm in re.finditer(
                                    rf"{lit_pat}\s+in\s+[a-z_][a-z0-9_]*\.{fld_esc}\b",
                                    mand_where_low,
                                )
                            )
                        )
                elif op_s == "!=":
                    lit_pat = _exact_lit_pat(rhs_raw)
                    ok_c = (
                        _has_pred_with_parity(fld_esc, rf"(?:<>|!=)\s*{lit_pat}", want_odd=False)
                        or _has_pred_with_parity(fld_esc, rf"=\s*{lit_pat}", want_odd=True)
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
                        mand_where_low,
                    ):
                        if not in_str[pm.start()] and _preceding_not_count(cypher_masked, pm.start()) % 2 == 0:
                            raw_items = [it.strip() for it in _split_top_level(pm.group("items"), r",") if it.strip()]
                            parsed_items: set[str] = set()
                            for it in raw_items:
                                if len(it) >= 2 and it[0] == it[-1] and it[0] in {"'", '"'}:
                                    parsed_items.add(it[1:-1])
                                else:
                                    parsed_items.add(it)
                            if parsed_items == set(parts):
                                ok_c = True
                                break
                if not ok_c and uses_prior_param and prior_plans:
                    for pp in prior_plans:
                        pp_route = pp.get("route") or ("table" if pp.get("reads") else None)
                        if pp_route not in {"cypher", "table"}:
                            continue
                        pp_ok, _ = _plan_matches_case(
                            pp,
                            {"expected_route": pp_route, "expected_where_must_include": [clause]},
                            require_expectations=False,
                        )
                        if pp_ok:
                            ok_c = True
                            break
                if not ok_c:
                    return False, f"missing_cypher_where_{clause}"
        cypher_nostr_low = cypher_nostr.lower()
        exp_op = case.get("expected_op")
        if exp_op in {"count", "sum", "avg", "min", "max"} and f"{exp_op}(" not in cypher_nostr_low:
            return False, f"missing_cypher_op_{exp_op}"
        exp_meas = case.get("expected_measure")
        if exp_meas and not re.search(rf"\b{re.escape(exp_meas.lower())}\b", cypher_nostr_low):
            return False, f"missing_cypher_measure_{exp_meas}"
        exp_by = case.get("expected_by")
        if exp_by and not re.search(rf"\b{re.escape(exp_by.lower())}\b", cypher_nostr_low):
            return False, f"missing_cypher_by_{exp_by}"
        req_labels = list(case.get("expected_cypher_labels") or [])
        if not req_labels and (exp_src := case.get("expected_source")) in _TABLE_TO_LABEL:
            req_labels = [_TABLE_TO_LABEL[exp_src]]
        _label_edge_equivalents = {
            "Connection": r":CONNECTED_TO\b",
            "Relief": r":PROTECTS\b",
        }
        inherited_labels = prior_labels if (uses_prior_param and prior_labels) else set()
        for lbl in req_labels:
            if re.search(rf":{re.escape(lbl)}\b", cypher_nostr) or lbl in inherited_labels:
                continue
            alt_pat = _label_edge_equivalents.get(lbl)
            if alt_pat and re.search(alt_pat, cypher_nostr):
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

    def _tool_args_match_where(
        raw_args: dict[str, Any], must_where: list[str], exp_src: str | None, tool_name: str = ""
    ) -> bool:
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
        if tool_name == "timing":
            sh_start = raw_args.get("shift_start")
            sh_end = raw_args.get("shift_end")
            if (
                isinstance(sh_start, int)
                and not isinstance(sh_start, bool)
                and isinstance(sh_end, int)
                and not isinstance(sh_end, bool)
                and sh_start == sh_end
            ):
                arg_where.add(f"shift={sh_start}")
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
            if not _tool_args_match_where(raw_args, must_where, exp_src, str(got_source or "")):
                return False, f"missing_where_{must_where}"
        return True, "ok"

    if isinstance(plan_meta.get("args"), dict) and (must_where := case.get("expected_where_must_include")):
        tool_src = str(plan_meta.get("tool") or plan_meta.get("source") or (reads[0].get("source") if len(reads) == 1 else "") or "")
        if not _tool_args_match_where(plan_meta["args"], must_where, case.get("expected_source"), tool_src):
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


def _prior_context(turn_answers):
    prior_lbls: set[str] = set()
    for prev in turn_answers[:-1]:
        vp = prev.get("validated_plan")
        if isinstance(vp, dict):
            for r in vp.get("reads") or []:
                if isinstance(r, dict) and (lbl := _TABLE_TO_LABEL.get(str(r.get("source") or ""))):
                    prior_lbls.add(lbl)
            if vp.get("route") == "cypher" and vp.get("cypher"):
                prior_cypher_clean = _strip_cypher_comments(str(vp["cypher"]), strip_strings=True)
                for lbl in _TABLE_TO_LABEL.values():
                    if re.search(rf":{re.escape(lbl)}\b", prior_cypher_clean):
                        prior_lbls.add(lbl)
    prior_plan_list = [
        vp for prev in turn_answers[:-1]
        if isinstance((vp := prev.get("validated_plan")), dict)
    ]
    return prior_lbls or None, prior_plan_list or None


def _clarification_contains_true_reading(
    clarifications: list[dict[str, Any]], case: dict[str, Any], turn_answers: list[dict[str, Any]]
) -> bool:
    """Verify at least one clarification option encodes the expected reading."""
    labels, plans = _prior_context(turn_answers)
    for opt in clarifications:
        if not isinstance(opt, dict):
            continue
        label = str(opt.get("label") or "").strip()
        if not label:
            continue
        opt_plan = opt.get("plan")
        if not isinstance(opt_plan, dict):
            continue
        ok, _ = _plan_matches_case(opt_plan, case, prior_labels=labels, prior_plans=plans)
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

    # Check intermediate turns on multi-turn chains first (none may silently fail).
    turn_vals = case.get("expected_turn_values") or []
    withheld_turn = None
    if turn_vals:
        for idx, want in enumerate(turn_vals[:-1]):
            if idx >= len(turn_answers):
                return "wrong", f"missing_turn_{idx}"
            ans = turn_answers[idx]
            if _withheld(ans):
                withheld_turn = ("refused", f"withheld_turn_{idx}")
                continue
            if ans.get("clarifications"):
                return "wrong", "clarification_with_answer"
            if want and not _token_matches(want, ans):
                return "wrong", f"turn_{idx}_missing_{want!r}"

    if clarifications:
        if not _withheld(final):
            return "wrong", "clarification_with_answer"
        if _clarification_contains_true_reading(clarifications, case, turn_answers):
            return withheld_turn or ("clarified", "valid_clarification")
        return "wrong", "clarification_missing_true_reading"

    if _withheld(final):
        return "refused", "withheld_answer"

    # Plan-level semantic check runs BEFORE zero-count/value acceptance so wrong plans never pass.
    if require_plan:
        prior_lbls, prior_plan_list = _prior_context(turn_answers)
        ok, detail = _plan_matches_case(
            final.get("validated_plan"),
            case,
            prior_labels=prior_lbls or None,
            prior_plans=prior_plan_list or None,
        )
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

    return withheld_turn or ("correct", "ok")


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
            if k.startswith(("PPC_", "TWIN_", "WORLD_BUNDLE_")) or k in {"IMPACTWEB_URL", "NEO4J_URI"}:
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
        from twin.matcher import clear_ai_cache

        # D25 exercises public planning oracles, including the issued LP margin.
        # Never load an operator's folder or service session into an evaluation.
        if use_live:
            from twin.app import create_app
        else:
            before = sys.path[:]
            try:
                sys.path.insert(0, str(REPO_ROOT / "tests"))
                from world_bundle_example import planning_app as create_app
            finally:
                sys.path[:] = before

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
        "operating_source": "unconfigured" if use_live else "invented planning fixture",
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
