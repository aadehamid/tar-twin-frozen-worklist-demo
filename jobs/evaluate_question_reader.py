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

        _ARITH_TOK_RE = re.compile(
            r"\s*(?:(?P<num>\d+(?:\.\d+)?)|(?P<ident>[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?)|(?P<op>[+\-*/%()]))",
            re.I,
        )
        _ARITH_RESERVED = frozenset({"and", "or", "xor", "not", "in", "is", "true", "false"})
        _NONLINEAR = object()
        _NULL_VAL = object()

        def _eval_linear_arith(side: str) -> Any:
            """Parse and fold linear arithmetic (+,-,*,/,%) over numbers, null, and identifiers using exact Fraction."""
            s = side.strip()
            if not s:
                return None
            tokens: list[tuple[str, str]] = []
            pos = 0
            while pos < len(s):
                m = _ARITH_TOK_RE.match(s, pos)
                if not m:
                    return None
                pos = m.end()
                if m.group("num") is not None:
                    tokens.append(("num", m.group("num")))
                elif m.group("ident") is not None:
                    ident = m.group("ident")
                    ident_low = ident.lower()
                    if ident_low == "null":
                        tokens.append(("null", "null"))
                    elif ident_low in _ARITH_RESERVED:
                        return None
                    else:
                        tokens.append(("ident", ident))
                else:
                    tokens.append(("op", m.group("op")))
            if not tokens:
                return None

            idx = 0

            def _is_zero(val: Any) -> bool:
                return val is not _NONLINEAR and val is not _NULL_VAL and val[0] == 0 and not val[1]

            def _parse_expr() -> Any:
                nonlocal idx
                left = _parse_term()
                while idx < len(tokens) and tokens[idx] in {("op", "+"), ("op", "-")}:
                    op = tokens[idx][1]
                    idx += 1
                    right = _parse_term()
                    if left is _NULL_VAL or right is _NULL_VAL:
                        left = _NULL_VAL
                    elif left is _NONLINEAR or right is _NONLINEAR:
                        left = _NONLINEAR
                    else:
                        sign = 1 if op == "+" else -1
                        const = left[0] + sign * right[0]
                        coeffs = dict(left[1])
                        for k, v in right[1].items():
                            nv = coeffs.get(k, Fraction(0)) + sign * v
                            if nv == 0:
                                coeffs.pop(k, None)
                            else:
                                coeffs[k] = nv
                        left = (const, coeffs)
                return left

            def _parse_term() -> Any:
                nonlocal idx
                left = _parse_unary()
                while idx < len(tokens) and tokens[idx] in {("op", "*"), ("op", "/"), ("op", "%")}:
                    op = tokens[idx][1]
                    idx += 1
                    right = _parse_unary()
                    if left is _NULL_VAL or right is _NULL_VAL:
                        left = _NULL_VAL
                    elif op == "*":
                        if _is_zero(left) or _is_zero(right):
                            left = (Fraction(0), {})
                        elif left is _NONLINEAR or right is _NONLINEAR:
                            left = _NONLINEAR
                        elif not left[1]:
                            c = left[0]
                            left = (c * right[0], {k: c * v for k, v in right[1].items()})
                        elif not right[1]:
                            c = right[0]
                            left = (c * left[0], {k: c * v for k, v in left[1].items()})
                        else:
                            left = _NONLINEAR
                    elif op == "/":
                        if _is_zero(right):
                            left = _NULL_VAL
                        elif left is _NONLINEAR or right is _NONLINEAR or right[1]:
                            left = _NONLINEAR
                        else:
                            c = right[0]
                            left = (left[0] / c, {k: v / c for k, v in left[1].items()})
                    else:
                        if _is_zero(right):
                            left = _NULL_VAL
                        elif left is _NONLINEAR or right is _NONLINEAR or left[1] or right[1]:
                            left = _NONLINEAR
                        else:
                            # Cypher remainder truncates toward zero (sign follows dividend, not divisor).
                            a_v, b_v = left[0], right[0]
                            left = (a_v - b_v * int(a_v / b_v), {})
                return left

            def _parse_unary() -> Any:
                nonlocal idx
                if idx < len(tokens) and tokens[idx] in {("op", "+"), ("op", "-")}:
                    op = tokens[idx][1]
                    idx += 1
                    val = _parse_unary()
                    if val is _NONLINEAR or val is _NULL_VAL or op == "+":
                        return val
                    return (-val[0], {k: -v for k, v in val[1].items()})
                return _parse_primary()

            def _parse_primary() -> Any:
                nonlocal idx
                if idx >= len(tokens):
                    raise ValueError("eof")
                kind, val = tokens[idx]
                if kind == "num":
                    idx += 1
                    return (Fraction(val), {})
                if kind == "null":
                    idx += 1
                    return _NULL_VAL
                if kind == "ident":
                    idx += 1
                    return (Fraction(0), {val: Fraction(1)})
                if kind == "op" and val == "(":
                    idx += 1
                    inner = _parse_expr()
                    if idx >= len(tokens) or tokens[idx] != ("op", ")"):
                        raise ValueError("unclosed")
                    idx += 1
                    return inner
                raise ValueError("unexpected")

            try:
                res = _parse_expr()
            except ValueError:
                return None
            if idx != len(tokens):
                return None
            if res is _NULL_VAL:
                return _NULL_VAL
            touched = frozenset(val for kind, val in tokens if kind == "ident")
            # -, *, /, %, or any numeric literal combined with an identifier requires numeric operands (bare a + b can concat strings).
            has_arith = bool(touched) and any(
                (kind == "op" and val in {"-", "*", "/", "%"}) or kind == "num" for kind, val in tokens
            )
            if res is _NONLINEAR:
                return ("__num_expr__", touched) if has_arith else None
            return (res[0], tuple(sorted(res[1].items())), touched, has_arith)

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

        def _is_const_val(op_val: tuple[str, Any]) -> bool:
            if op_val[0] in {"bool", "str"}:
                return True
            if op_val[0] == "lin":
                return not op_val[1][1] and not op_val[1][2]
            if op_val[0] == "list":
                return all(it[0] == "null" or _is_const_val(it) for it in op_val[1])
            if op_val[0] == "map":
                return all(v[0] == "null" or _is_const_val(v) for _, v in op_val[1])
            return False

        def _norm_cmp_operand(side: str) -> tuple[str, Any]:
            s = _unwrap_parens(side)
            sl = s.lower()
            if sl == "null":
                return ("null", None)
            if sl in {"true", "false"}:
                return ("bool", sl == "true")
            if len(s) >= 2 and s[0] == s[-1] and s[0] in {"'", '"'}:
                q = s[0]
                inner = s[1:-1]
                # Ensure this is one single quoted literal and unescape \', \", \\
                unesc: list[str] = []
                esc = False
                single_lit = True
                for ch in inner:
                    if esc:
                        if ch in {"'", '"', "\\"}:
                            unesc.append(ch)
                        else:
                            unesc.append("\\" + ch)
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == q:
                        single_lit = False
                        break
                    else:
                        unesc.append(ch)
                if esc:
                    unesc.append("\\")
                if single_lit:
                    return ("str", "".join(unesc))
            if _is_single_bracketed(s, "[", "]"):
                inner_l = s[1:-1].strip()
                if not inner_l:
                    return ("list", ())
                return ("list", tuple(_norm_cmp_operand(it) for it in _split_top_level(inner_l, r",")))
            if _is_single_bracketed(s, "{", "}"):
                inner_m = s[1:-1].strip()
                if not inner_m:
                    return ("map", ())
                pairs: list[tuple[str, tuple[str, Any]]] = []
                ok_map = True
                for entry in _split_top_level(inner_m, r","):
                    kv = _split_top_level(entry, r":")
                    if len(kv) != 2:
                        ok_map = False
                        break
                    k_raw = kv[0].strip()
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k_raw):
                        k_name = k_raw
                    else:
                        k_op = _norm_cmp_operand(k_raw)
                        if k_op[0] != "str":
                            ok_map = False
                            break
                        k_name = k_op[1]
                    pairs.append((k_name, _norm_cmp_operand(kv[1])))
                if ok_map:
                    return ("map", tuple(sorted(pairs, key=lambda kv_p: kv_p[0])))
            lin = _eval_linear_arith(s)
            if lin is _NULL_VAL:
                return ("null", None)
            if isinstance(lin, tuple) and len(lin) == 2 and lin[0] == "__num_expr__":
                return ("num_expr", lin[1])
            if lin is not None:
                return ("lin", lin)
            return ("raw", re.sub(r"\s+", " ", s))

        def _canon_bool_key(expr: str) -> tuple[bool, Any]:
            """Return (is_negated, canonical_positive_atom_key) so complementary/equivalent linear arms share one atom."""
            e = _unwrap_parens(expr)
            if m_not := re.fullmatch(r"not(?:\s+|(?=\())(.*)", e, re.I | re.S):
                neg, atom = _canon_bool_key(m_not.group(1))
                return (not neg, atom)
            if m_null := re.fullmatch(r"(.+?)\s+is\s+(not\s+)?null", e, re.I | re.S):
                return (bool(m_null.group(2)), ("is_null", _norm_cmp_operand(m_null.group(1))))
            cmp_sides = _split_top_level(e, r"<>|!=|<=|>=|=|<|>")
            if len(cmp_sides) == 2:
                op_m = re.search(r"<>|!=|<=|>=|=|<|>", e[len(cmp_sides[0]):])
                op_c = op_m.group(0) if op_m else ""
                op_norm = "!=" if op_c in {"<>", "!="} else op_c
                lhs = _norm_cmp_operand(cmp_sides[0])
                rhs = _norm_cmp_operand(cmp_sides[1])
                if lhs[0] == "lin" and rhs[0] == "lin":
                    lc, lvars = lhs[1][0], lhs[1][1]
                    rc, rvars = rhs[1][0], rhs[1][1]
                    d_const = lc - rc
                    d_coeffs = dict(lvars)
                    for k, v in rvars:
                        nv = d_coeffs.get(k, Fraction(0)) - v
                        if nv == 0:
                            d_coeffs.pop(k, None)
                        else:
                            d_coeffs[k] = nv
                    if d_coeffs:
                        items = sorted(d_coeffs.items())
                        lead = items[0][1]
                        if op_norm in {"=", "!="}:
                            norm_c = d_const / lead
                            norm_v = tuple((k, v / lead) for k, v in items)
                            return (op_norm == "!=", ("cmp_lin", "=", norm_c, norm_v))
                        # Normalize linear ordering to `norm_v · x + norm_c < 0` with |lead| = 1.
                        if op_norm in {"<", ">="}:
                            scale = abs(lead)
                            norm_c = d_const / scale
                            norm_v = tuple((k, v / scale) for k, v in items)
                            return (op_norm == ">=", ("cmp_lin", "<", norm_c, norm_v))
                        if op_norm in {">", "<="}:
                            scale = abs(lead)
                            norm_c = -d_const / scale
                            norm_v = tuple((k, -v / scale) for k, v in items)
                            return (op_norm == "<=", ("cmp_lin", "<", norm_c, norm_v))
                if op_norm in {"=", "!="}:
                    pair = tuple(sorted((lhs, rhs), key=repr))
                    return (op_norm == "!=", ("cmp", "=", pair[0], pair[1]))
                if op_norm == "<":
                    return (False, ("cmp", "<", lhs, rhs))
                if op_norm == ">=":
                    return (True, ("cmp", "<", lhs, rhs))
                if op_norm == ">":
                    return (False, ("cmp", "<", rhs, lhs))
                if op_norm == "<=":
                    return (True, ("cmp", "<", rhs, lhs))
            return (False, ("expr", re.sub(r"\s+", " ", e)))

        _ALL_3V = frozenset({"T", "F", "N"})

        def _3v_not(vals: frozenset[str]) -> frozenset[str]:
            return frozenset({"T": "F", "F": "T", "N": "N"}[v] for v in vals)

        def _3v_or(a: frozenset[str], b: frozenset[str]) -> frozenset[str]:
            return frozenset("T" if ("T" in (x, y)) else ("N" if "N" in (x, y) else "F") for x in a for y in b)

        def _3v_and(a: frozenset[str], b: frozenset[str]) -> frozenset[str]:
            return frozenset("F" if ("F" in (x, y)) else ("N" if "N" in (x, y) else "T") for x in a for y in b)

        def _3v_xor(a: frozenset[str], b: frozenset[str]) -> frozenset[str]:
            return frozenset("N" if ("N" in (x, y)) else ("F" if x == y else "T") for x in a for y in b)

        def _known_type(op_val: tuple[str, Any]) -> str | None:
            if op_val[0] in {"bool", "str", "list", "map"}:
                return op_val[0]
            if op_val[0] == "lin" and not op_val[1][1] and not op_val[1][2]:
                return "lin"
            return None

        def _is_numeric_lin(op_val: tuple[str, Any], numeric_vars: set[str]) -> bool:
            """Return True when a 'lin' or 'num_expr' operand's non-null runtime value must be numeric."""
            if op_val[0] == "num_expr":
                return True
            if op_val[0] != "lin":
                return False
            _, lvars, ltouched, l_arith = op_val[1]
            if not lvars or l_arith:
                return True
            return bool(ltouched) and all(k in numeric_vars for k in ltouched)

        def _lin_forced_null(op_val: tuple[str, Any], nonnumeric_vars: set[str]) -> bool:
            """Return True when strict numeric arithmetic touches a variable already proven non-numeric."""
            if not nonnumeric_vars:
                return False
            if op_val[0] == "num_expr":
                return bool(op_val[1] & nonnumeric_vars)
            if op_val[0] == "lin":
                _, _, ltouched, l_arith = op_val[1]
                return bool(l_arith and (ltouched & nonnumeric_vars))
            return False

        def _lin_maybe_null(op_val: tuple[str, Any], nonnull_vars: set[str], numeric_vars: set[str]) -> bool:
            """A cancelled, non-linear, or arithmetic term can still be null until every touched variable is proven numeric."""
            if op_val[0] == "num_expr":
                return True
            if op_val[0] != "lin" or not op_val[1][2]:
                return False
            _, lvars, ltouched, l_arith = op_val[1]
            if l_arith or not lvars:
                return not all(k in numeric_vars for k in ltouched)
            return not all(k in nonnull_vars for k in ltouched)

        def _eq_3v(
            a: tuple[str, Any],
            b: tuple[str, Any],
            numeric_vars: set[str] | None = None,
            nonnull_vars: set[str] | None = None,
            nonnumeric_vars: set[str] | None = None,
        ) -> frozenset[str]:
            """Return the set of possible Cypher 3-valued equality outcomes (a = b) over constants and structures."""
            num_v = numeric_vars or set()
            nn_v = nonnull_vars or set()
            nonnum_v = nonnumeric_vars or set()
            if a[0] == "null" or b[0] == "null" or _lin_forced_null(a, nonnum_v) or _lin_forced_null(b, nonnum_v):
                return frozenset({"N"})
            if a[0] == "list" and b[0] == "list":
                if len(a[1]) != len(b[1]):
                    return frozenset({"F"})
                acc = frozenset({"T"})
                for x, y in zip(a[1], b[1]):
                    acc = _3v_and(acc, _eq_3v(x, y, num_v, nn_v, nonnum_v))
                return acc
            if a[0] == "map" and b[0] == "map":
                da, db = dict(a[1]), dict(b[1])
                if set(da.keys()) != set(db.keys()):
                    return frozenset({"F"})
                acc = frozenset({"T"})
                for k in da:
                    acc = _3v_and(acc, _eq_3v(da[k], db[k], num_v, nn_v, nonnum_v))
                return acc
            if a[0] == "lin" and b[0] == "lin":
                lc, lvars, ltouched, _ = a[1]
                rc, rvars, rtouched, _ = b[1]
                if lvars == rvars:
                    res = "T" if lc == rc else "F"
                    maybe_n = _lin_maybe_null(a, nn_v, num_v) or _lin_maybe_null(b, nn_v, num_v)
                    return frozenset({res, "N"}) if maybe_n else frozenset({res})
                return _ALL_3V
            ta, tb = _known_type(a), _known_type(b)
            if ta is not None and tb is not None:
                if ta != tb:
                    return frozenset({"F"})
                return frozenset({"T" if a == b else "F"})
            if (_is_numeric_lin(a, num_v) and tb not in {None, "lin"}) or (
                _is_numeric_lin(b, num_v) and ta not in {None, "lin"}
            ):
                maybe_n = _lin_maybe_null(a, nn_v, num_v) or _lin_maybe_null(b, nn_v, num_v)
                return frozenset({"F", "N"}) if maybe_n else frozenset({"F"})
            return _ALL_3V

        def _cmp_order_3v(
            a: tuple[str, Any],
            b: tuple[str, Any],
            op_c: str,
            numeric_vars: set[str] | None = None,
            nonnull_vars: set[str] | None = None,
            nonnumeric_vars: set[str] | None = None,
        ) -> frozenset[str]:
            """Cypher 3-valued ordering (<, <=, >, >=) including lexicographic list ordering."""
            num_v = numeric_vars or set()
            nn_v = nonnull_vars or set()
            nonnum_v = nonnumeric_vars or set()
            if a[0] == "null" or b[0] == "null" or _lin_forced_null(a, nonnum_v) or _lin_forced_null(b, nonnum_v):
                return frozenset({"N"})
            if a[0] == "list" and b[0] == "list":
                carry_n = False
                for x, y in zip(a[1], b[1]):
                    eq = _eq_3v(x, y, num_v, nn_v, nonnum_v)
                    if eq == frozenset({"N"}):
                        return frozenset({"N"})
                    if "T" not in eq:
                        res_el = _cmp_order_3v(x, y, op_c, num_v, nn_v, nonnum_v)
                        return res_el | (frozenset({"N"}) if (carry_n or "N" in eq) else frozenset())
                    if "F" not in eq:
                        if "N" in eq:
                            carry_n = True
                        continue
                    return _ALL_3V
                la, lb = len(a[1]), len(b[1])
                res = {"<": la < lb, ">": la > lb, "<=": la <= lb, ">=": la >= lb}[op_c]
                return frozenset({"T" if res else "F"} | ({"N"} if carry_n else set()))
            if a[0] == "lin" and b[0] == "lin":
                lc, lvars, ltouched, _ = a[1]
                rc, rvars, rtouched, _ = b[1]
                if lvars == rvars:
                    d = lc - rc
                    res = {"<": d < 0, ">": d > 0, "<=": d <= 0, ">=": d >= 0}[op_c]
                    maybe_n = _lin_maybe_null(a, nn_v, num_v) or _lin_maybe_null(b, nn_v, num_v)
                    return frozenset({"T" if res else "F", "N"}) if maybe_n else frozenset({"T" if res else "F"})
                return _ALL_3V
            if a[0] == "bool" and b[0] == "bool":
                res = {"<": a[1] < b[1], ">": a[1] > b[1], "<=": a[1] <= b[1], ">=": a[1] >= b[1]}[op_c]
                return frozenset({"T" if res else "F"})
            if a[0] == "str" and b[0] == "str":
                res = {"<": a[1] < b[1], ">": a[1] > b[1], "<=": a[1] <= b[1], ">=": a[1] >= b[1]}[op_c]
                return frozenset({"T" if res else "F"})
            ta, tb = _known_type(a), _known_type(b)
            if ta is not None and tb is not None and (ta != tb or ta == "map"):
                return frozenset({"N"})
            if (_is_numeric_lin(a, num_v) and tb not in {None, "lin"}) or (
                _is_numeric_lin(b, num_v) and ta not in {None, "lin"}
            ):
                return frozenset({"N"})
            return _ALL_3V

        def _lin_bound_from_expr(expr: str) -> tuple[tuple[tuple[str, Fraction], ...], str, Fraction] | None:
            """Extract canonical `(base_v, op, rhs_val)` with positive leading coeff from a single linear comparison."""
            neg, atom = _canon_bool_key(expr)
            if not (isinstance(atom, tuple) and len(atom) == 4 and atom[0] == "cmp_lin"):
                return None
            kind_l, norm_c, norm_v = atom[1], atom[2], atom[3]
            if norm_v[0][1] > 0:
                base_v = norm_v
                rhs_val = -norm_c
                flipped = False
            else:
                base_v = tuple((k, -v) for k, v in norm_v)
                rhs_val = norm_c
                flipped = True
            if kind_l == "=":
                return (base_v, "!=" if neg else "=", rhs_val)
            if kind_l == "<":
                op_b = ("<=" if flipped else ">=") if neg else (">" if flipped else "<")
                return (base_v, op_b, rhs_val)
            return None

        def _simplify_bool_expr(expr: str) -> str:
            """Peel constant OR/XOR/AND identities and double NOT (all exact in Cypher 3-valued logic)."""
            e = _unwrap_parens(expr)
            or_p = _split_top_level(e, r"\bor\b")
            if len(or_p) > 1:
                live = [sub for sub in or_p if _const_bool_set(sub) != frozenset({"F"})]
                if not live:
                    return "false"
                if len(live) == 1:
                    return _simplify_bool_expr(live[0])
                return e
            xor_p = _split_top_level(e, r"\bxor\b")
            if len(xor_p) > 1:
                live_x: list[str] = []
                flips = 0
                for sub in xor_p:
                    sv = _const_bool_set(sub)
                    if sv == frozenset({"F"}):
                        continue
                    if sv == frozenset({"T"}):
                        flips += 1
                    else:
                        live_x.append(sub)
                if not live_x:
                    return "true" if flips % 2 == 1 else "false"
                if len(live_x) == 1:
                    inner = _simplify_bool_expr(live_x[0])
                    return _simplify_bool_expr(f"NOT ({inner})") if flips % 2 == 1 else inner
                return e
            and_p = _split_top_level(e, r"\band\b")
            if len(and_p) > 1:
                live_a = [sub for sub in and_p if _const_bool_set(sub) != frozenset({"T"})]
                if not live_a:
                    return "true"
                if len(live_a) == 1:
                    return _simplify_bool_expr(live_a[0])
                return e
            if m_not := re.fullmatch(r"not(?:\s+|(?=\())(.*)", e, re.I | re.S):
                inner = _simplify_bool_expr(m_not.group(1))
                if m_inner_not := re.fullmatch(r"not(?:\s+|(?=\())(.*)", inner, re.I | re.S):
                    return _simplify_bool_expr(m_inner_not.group(1))
                return f"NOT ({inner})"
            return e

        def _flatten_and_conjuncts(expr: str) -> list[str]:
            """Flatten nested ANDs following Cypher precedence (OR < XOR < AND) after peeling identity constants."""
            e = _simplify_bool_expr(expr)
            if len(_split_top_level(e, r"\bor\b")) > 1 or len(_split_top_level(e, r"\bxor\b")) > 1:
                return [e]
            and_p = _split_top_level(e, r"\band\b")
            if len(and_p) > 1:
                out: list[str] = []
                for sub in and_p:
                    if _const_bool_set(sub) == frozenset({"T"}):
                        continue
                    out.extend(_flatten_and_conjuncts(sub))
                return out or ["true"]
            return [e]

        def _apply_lin_bounds(
            lo: tuple[Fraction, bool] | None,
            hi: tuple[Fraction, bool] | None,
            ne_vals: set[Fraction],
            bounds: list[tuple[str, Fraction]],
        ) -> tuple[tuple[Fraction, bool] | None, tuple[Fraction, bool] | None, set[Fraction]]:
            ne_out = set(ne_vals)
            for b_op, b_val in bounds:
                if b_op == "!=":
                    ne_out.add(b_val)
                    continue
                if b_op in {">", ">=", "="}:
                    st = b_op == ">"
                    if lo is None or b_val > lo[0] or (b_val == lo[0] and st):
                        lo = (b_val, st)
                if b_op in {"<", "<=", "="}:
                    st = b_op == "<"
                    if hi is None or b_val < hi[0] or (b_val == hi[0] and st):
                        hi = (b_val, st)
            return lo, hi, ne_out

        def _interval_nonempty(
            lo: tuple[Fraction, bool] | None,
            hi: tuple[Fraction, bool] | None,
            ne_vals: set[Fraction],
        ) -> bool:
            if lo is None or hi is None:
                return True
            if lo[0] > hi[0]:
                return False
            if lo[0] == hi[0] and (lo[1] or hi[1] or lo[0] in ne_vals):
                return False
            return True

        _NEG_OP_MAP = {"=": "!=", "!=": "=", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}

        def _collect_arith_vars(op_val: tuple[str, Any]) -> set[str]:
            """Collect variables appearing inside strict numeric arithmetic, recursing into list/map literals."""
            if op_val[0] == "num_expr":
                return set(op_val[1])
            if op_val[0] == "lin" and op_val[1][3]:
                return set(op_val[1][2])
            if op_val[0] == "list":
                out: set[str] = set()
                for el in op_val[1]:
                    out.update(_collect_arith_vars(el))
                return out
            if op_val[0] == "map":
                out = set()
                for _, v in op_val[1]:
                    out.update(_collect_arith_vars(v))
                return out
            return set()

        def _vars_proven_by_conjunct(expr: str) -> tuple[set[str], set[str], set[str]]:
            """Return (nonnull_vars, numeric_vars, nonnumeric_vars) guaranteed by a single top-level conjunct holding true."""
            nn: set[str] = set()
            num: set[str] = set()
            nonnum: set[str] = set()
            s = _simplify_bool_expr(expr)
            is_not = False
            if m_not := re.fullmatch(r"not(?:\s+|(?=\())(.*)", s, re.I | re.S):
                is_not = True
                s = _unwrap_parens(m_not.group(1))
            in_parts = _split_top_level(s, r"\bin\b")
            if len(in_parts) == 2:
                lhs = _norm_cmp_operand(in_parts[0])
                rhs_s = _unwrap_parens(in_parts[1])
                if not is_not and _is_single_bracketed(rhs_s, "[", "]") and rhs_s[1:-1].strip():
                    a_vars = _collect_arith_vars(lhs)
                    nn.update(a_vars)
                    num.update(a_vars)
                    if lhs[0] == "lin" and lhs[1][2]:
                        nn.update(lhs[1][2])
                return nn, num, nonnum
            cmp_sides = _split_top_level(s, r"<>|!=|<=|>=|=|<|>")
            if len(cmp_sides) == 2:
                op_m = re.search(r"<>|!=|<=|>=|=|<|>", s[len(cmp_sides[0]):])
                op_c = op_m.group(0) if op_m else ""
                eff_op = "!=" if op_c in {"<>", "!="} else op_c
                if is_not and eff_op in _NEG_OP_MAP:
                    eff_op = _NEG_OP_MAP[eff_op]
                lhs = _norm_cmp_operand(cmp_sides[0])
                rhs = _norm_cmp_operand(cmp_sides[1])
                for side, other in ((lhs, rhs), (rhs, lhs)):
                    if eff_op == "=" or side[0] in {"lin", "num_expr"}:
                        a_vars = _collect_arith_vars(side)
                        nn.update(a_vars)
                        num.update(a_vars)
                    if side[0] == "lin" and side[1][2]:
                        sc, svars, touched, has_arith = side[1]
                        nn.update(touched)
                        other_is_num = (other[0] == "num_expr") or (
                            other[0] == "lin" and ((not other[1][1] and not other[1][2]) or other[1][3])
                        )
                        if has_arith or (eff_op in {"=", "<", "<=", ">", ">="} and other_is_num):
                            num.update(touched)
                        elif (
                            not has_arith
                            and sc == 0
                            and len(svars) == 1
                            and svars[0][1] == 1
                            and (
                                (eff_op == "=" and _known_type(other) in {"str", "bool", "list", "map"})
                                or (eff_op in {"<", "<=", ">", ">="} and _known_type(other) in {"str", "bool", "list"})
                            )
                        ):
                            nonnum.add(svars[0][0])
            return nn, num, nonnum

        def _const_bool_set(
            expr: str,
            env: tuple[
                dict[
                    tuple[tuple[str, Fraction], ...],
                    tuple[tuple[Fraction, bool] | None, tuple[Fraction, bool] | None, set[Fraction]],
                ],
                set[str],
                set[str],
                set[str],
            ]
            | None = None,
        ) -> frozenset[str]:
            """Return the set of possible Cypher 3-valued outcomes (subset of {'T', 'F', 'N'})."""
            intervals = env[0] if env is not None else None
            nonnull_vars = env[1] if env is not None else set()
            numeric_vars = env[2] if env is not None else set()
            nonnumeric_vars = env[3] if env is not None else set()
            e = _unwrap_parens(expr)
            if re.fullmatch(r"true", e, re.I):
                return frozenset({"T"})
            if re.fullmatch(r"false", e, re.I):
                return frozenset({"F"})
            if re.fullmatch(r"null", e, re.I):
                return frozenset({"N"})
            or_parts = _split_top_level(e, r"\bor\b")
            if len(or_parts) > 1:
                acc = frozenset({"F"})
                seen_or: dict[Any, tuple[set[bool], frozenset[str]]] = {}
                for p in or_parts:
                    ps = _const_bool_set(p, env)
                    acc = _3v_or(acc, ps)
                    if len(ps) > 1:
                        neg, atom = _canon_bool_key(p)
                        signs, base_ps = seen_or.setdefault(atom, (set(), ps))
                        signs.add(neg)
                        if len(signs) == 2:
                            acc = _3v_or(acc, frozenset({"T", "N"}) if "N" in base_ps else frozenset({"T"}))
                return acc
            xor_parts = _split_top_level(e, r"\bxor\b")
            if len(xor_parts) > 1:
                # In Cypher 3-valued logic, NOT P === P XOR true, and P XOR P is {'F', 'N'} (or {'F'} if non-null).
                acc = frozenset({"F"})
                unknown_atoms: dict[Any, list[frozenset[str]]] = {}
                for p in xor_parts:
                    ps = _const_bool_set(p, env)
                    if len(ps) == 1:
                        acc = _3v_xor(acc, ps)
                    else:
                        neg, atom = _canon_bool_key(p)
                        if neg:
                            acc = _3v_xor(acc, frozenset({"T"}))
                            ps = _3v_not(ps)
                        unknown_atoms.setdefault(atom, []).append(ps)
                for ps_list in unknown_atoms.values():
                    if len(ps_list) >= 2:
                        pair_set = frozenset({"F", "N"}) if "N" in ps_list[0] else frozenset({"F"})
                        acc = _3v_xor(acc, pair_set)
                    if len(ps_list) % 2 == 1:
                        acc = _3v_xor(acc, ps_list[0])
                return acc
            and_parts = _split_top_level(e, r"\band\b")
            if len(and_parts) > 1:
                flat_parts = _flatten_and_conjuncts(e)
                if len(flat_parts) == 1 and flat_parts[0] != e:
                    return _const_bool_set(flat_parts[0], env)
                acc = frozenset({"T"})
                seen_and: dict[Any, tuple[set[bool], frozenset[str]]] = {}
                pos_lt_pairs: set[tuple[Any, Any]] = set()
                pos_eq_pairs: set[frozenset[Any]] = set()
                lin_bounds: dict[tuple[tuple[str, Fraction], ...], list[tuple[str, Fraction]]] = {}
                non_lin_parts: list[str] = []
                merged_nn = set(nonnull_vars)
                merged_num = set(numeric_vars)
                merged_nonnum = set(nonnumeric_vars)
                for p in flat_parts:
                    ps = _const_bool_set(p, env)
                    acc = _3v_and(acc, ps)
                    p_nn, p_num, p_nonnum = _vars_proven_by_conjunct(p)
                    merged_nn.update(p_nn)
                    merged_num.update(p_num)
                    merged_nonnum.update(p_nonnum)
                    if len(ps) > 1:
                        neg, atom = _canon_bool_key(p)
                        signs, base_ps = seen_and.setdefault(atom, (set(), ps))
                        signs.add(neg)
                        if len(signs) == 2:
                            acc = _3v_and(acc, frozenset({"F", "N"}) if "N" in base_ps else frozenset({"F"}))
                        if not neg and isinstance(atom, tuple) and len(atom) == 4 and atom[0] == "cmp":
                            if atom[1] == "<":
                                pos_lt_pairs.add((atom[2], atom[3]))
                            elif atom[1] == "=":
                                pos_eq_pairs.add(frozenset({atom[2], atom[3]}))
                        if lb := _lin_bound_from_expr(p):
                            lin_bounds.setdefault(lb[0], []).append((lb[1], lb[2]))
                        else:
                            non_lin_parts.append(p)
                if merged_num & merged_nonnum:
                    acc = _3v_and(acc, frozenset({"F", "N"}))
                for x, y in pos_lt_pairs:
                    if (y, x) in pos_lt_pairs or frozenset({x, y}) in pos_eq_pairs:
                        acc = _3v_and(acc, frozenset({"F", "N"}))
                merged_iv: dict[
                    tuple[tuple[str, Fraction], ...],
                    tuple[tuple[Fraction, bool] | None, tuple[Fraction, bool] | None, set[Fraction]],
                ] = {k: (v[0], v[1], set(v[2])) for k, v in (intervals or {}).items()}
                for base_v, b_list in lin_bounds.items():
                    lo0, hi0, ne0 = merged_iv.get(base_v, (None, None, set()))
                    lo, hi, ne_vals = _apply_lin_bounds(lo0, hi0, ne0, b_list)
                    if not _interval_nonempty(lo, hi, ne_vals):
                        acc = _3v_and(acc, frozenset({"F", "N"}))
                    merged_iv[base_v] = (lo, hi, ne_vals)
                if "T" in acc and (merged_iv or merged_nn or merged_num or merged_nonnum):
                    merged_env = (merged_iv, merged_nn, merged_num, merged_nonnum)
                    for rem_p in non_lin_parts:
                        rem_s = _const_bool_set(rem_p, merged_env)
                        if "T" not in rem_s:
                            acc = _3v_and(acc, frozenset({"F", "N"}))
                            break
                return acc
            if m_not := re.fullmatch(r"not(?:\s+|(?=\())(.*)", e, re.I | re.S):
                return _3v_not(_const_bool_set(m_not.group(1), env))
            if m_null := re.fullmatch(r"(.+?)\s+is\s+(not\s+)?null", e, re.I | re.S):
                op_val = _norm_cmp_operand(m_null.group(1))
                neg = bool(m_null.group(2))
                if op_val[0] == "null":
                    return frozenset({"F" if neg else "T"})
                if op_val[0] in {"list", "map"} or _is_const_val(op_val):
                    return frozenset({"T" if neg else "F"})
                if nonnull_vars and op_val[0] == "lin" and op_val[1][2]:
                    if all(k in nonnull_vars for k in op_val[1][2]):
                        return frozenset({"T" if neg else "F"})
                return frozenset({"T", "F"})
            in_parts = _split_top_level(e, r"\bin\b")
            if len(in_parts) == 2:
                lhs = _norm_cmp_operand(in_parts[0])
                rhs_s = _unwrap_parens(in_parts[1])
                if rhs_s.lower() == "null":
                    return frozenset({"N"})
                if _is_single_bracketed(rhs_s, "[", "]"):
                    inner_s = rhs_s[1:-1].strip()
                    if not inner_s:
                        return frozenset({"F"})
                    if lhs[0] == "null" or _lin_forced_null(lhs, nonnumeric_vars):
                        return frozenset({"N"})
                    lhs_iv_info: tuple[
                        tuple[tuple[Fraction, bool] | None, tuple[Fraction, bool] | None, set[Fraction]],
                        Fraction,
                        Fraction,
                    ] | None = None
                    if intervals and lhs[0] == "lin" and lhs[1][1]:
                        lc, lvars = lhs[1][0], lhs[1][1]
                        lead = lvars[0][1]
                        base_v = tuple((k, v / lead) for k, v in lvars)
                        if base_v in intervals:
                            lhs_iv_info = (intervals[base_v], lead, lc)
                    lhs_is_numeric = _is_numeric_lin(lhs, numeric_vars)
                    lhs_maybe_null = _lin_maybe_null(lhs, nonnull_vars, numeric_vars)
                    acc = frozenset({"F"})
                    for it_raw in _split_top_level(inner_s, r","):
                        it = _norm_cmp_operand(it_raw)
                        if lhs_iv_info is not None and it[0] == "lin" and not it[1][1] and not it[1][2]:
                            iv_b, lead, lc = lhs_iv_info
                            lo, hi, ne_vals = iv_b
                            target = (it[1][0] - lc) / lead
                            can_t = _interval_nonempty(*_apply_lin_bounds(lo, hi, ne_vals, [("=", target)]))
                            can_f = _interval_nonempty(*_apply_lin_bounds(lo, hi, ne_vals, [("!=", target)]))
                            el_eq = frozenset({"F"}) if not can_t else (frozenset({"T"}) if not can_f else frozenset({"T", "F"}))
                        elif lhs_is_numeric and _known_type(it) not in {None, "lin"}:
                            el_eq = frozenset({"F", "N"}) if lhs_maybe_null else frozenset({"F"})
                        elif (lhs_iv_info is not None or lhs_is_numeric) and it[0] == "null":
                            el_eq = frozenset({"N"})
                        else:
                            el_eq = _eq_3v(lhs, it, numeric_vars, nonnull_vars, nonnumeric_vars)
                        acc = _3v_or(acc, el_eq)
                    return acc
                return _ALL_3V
            # Split top-level binary comparison and evaluate normalized linear/decimal/bool/string/list/map operands
            cmp_sides = _split_top_level(e, r"<>|!=|<=|>=|=|<|>")
            if len(cmp_sides) == 2:
                op_m = re.search(r"<>|!=|<=|>=|=|<|>", e[len(cmp_sides[0]):])
                op_c = op_m.group(0) if op_m else ""
                lhs = _norm_cmp_operand(cmp_sides[0])
                rhs = _norm_cmp_operand(cmp_sides[1])
                if lhs[0] == "null" or rhs[0] == "null":
                    return frozenset({"N"})
                base_res = (
                    _eq_3v(lhs, rhs, numeric_vars, nonnull_vars, nonnumeric_vars)
                    if op_c == "="
                    else (
                        _3v_not(_eq_3v(lhs, rhs, numeric_vars, nonnull_vars, nonnumeric_vars))
                        if op_c in {"<>", "!="}
                        else _cmp_order_3v(lhs, rhs, op_c, numeric_vars, nonnull_vars, nonnumeric_vars)
                    )
                )
                if len(base_res) > 1:
                    if intervals and (lb := _lin_bound_from_expr(e)):
                        vec, op_b, val_b = lb
                        if vec in intervals:
                            lo, hi, ne_vals = intervals[vec]
                            can_t = _interval_nonempty(*_apply_lin_bounds(lo, hi, ne_vals, [(op_b, val_b)]))
                            can_f = _interval_nonempty(*_apply_lin_bounds(lo, hi, ne_vals, [(_NEG_OP_MAP[op_b], val_b)]))
                            if not can_t:
                                return frozenset({"F"})
                            if not can_f:
                                return frozenset({"T"})
                            return frozenset({"T", "F"})
                return base_res
            return _ALL_3V

        def _extract_clause_bodies(raw_q: str, start_kw: str, end_kws: str) -> list[str]:
            """Extract raw clause bodies using quote-, bracket-, and token-boundary-aware scanning."""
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
                    prev_ok = i == 0 or not (raw_q[i - 1].isalnum() or raw_q[i - 1] in "_.")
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

        # 1. Reject WHERE clauses with any top-level constant-false conjunct (comment-, quote-, and boundary-aware)
        where_bodies_raw = _extract_clause_bodies(
            cypher_code, r"where", r"with|return|order\s+by|skip|limit|optional\s+match|match"
        )
        where_join_pairs: list[tuple[str, str]] = []
        for wb in where_bodies_raw:
            if "T" not in _const_bool_set(wb):
                return False, "degenerate_cypher_where_false"
            for conj in _split_top_level(wb, r"\band\b"):
                c_un = _unwrap_parens(conj)
                # Accept ONLY a whole-conjunct positive equijoin `a.prop = b.prop` (case-sensitive a != b)
                if jm := re.fullmatch(
                    r"([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*\s*=\s*(?!\1\b)([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*",
                    c_un,
                ):
                    where_join_pairs.append((jm.group(1), jm.group(2)))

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
        match_bodies = _extract_clause_bodies(
            cypher_nostr, r"(?:optional\s+)?match", r"where|with|return|order\s+by|skip|limit|optional\s+match|match"
        )
        pat_var_sets: list[set[str]] = []
        for mb in match_bodies:
            for comp in _split_top_level(mb, r","):
                comp_vars = {
                    nm.group(1)
                    for nm in re.finditer(r"\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?::|\)|\{)", comp)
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
            cypher_low = cypher_code.lower()
            if isinstance(plan_meta.get("params"), dict):
                param_lits: dict[str, str] = {}
                for pk, pv in plan_meta["params"].items():
                    if isinstance(pv, str):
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
            cypher_masked, in_str = _mask_cypher_strings(cypher_low)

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
                    for mm in re.finditer(rf"\{{[^}}]*\b(?P<fld>{fld_pat})\s*:\s*{map_pat}", cypher_low):
                        if in_str[mm.start()] or in_str[mm.start("fld")]:
                            continue
                        if (_preceding_not_count(cypher_masked, mm.start()) % 2 == 1) == want_odd:
                            return True
                for pm in re.finditer(rf"\b[a-z_][a-z0-9_]*\.{fld_pat}\b\s*{rest_pat}", cypher_low):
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
                if fld == "open_repair" and op_s == "=" and rhs_raw == "yes":
                    has_open_rep = (
                        _has_pred_with_parity("open_repair", r"=\s*(?:true|'yes')\b", want_odd=False, map_pat=r"(?:true|'yes')\b")
                        or (
                            bool(re.search(r":repair\b", cypher_nostr.lower()))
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
                                not in_str[pm.start()]
                                and not in_str[pm.end() - 1]
                                and _preceding_not_count(cypher_masked, pm.start()) % 2 == 0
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
                        if not in_str[pm.start()] and _preceding_not_count(cypher_masked, pm.start()) % 2 == 0:
                            items_str = pm.group("items")
                            if all(re.search(rf"'{re.escape(p)}'|\b{re.escape(p)}\b", items_str) for p in parts):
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
        uses_prior_param = bool(plan_meta.get("params")) and bool(re.search(r"\$prior_[a-z_]+\b", cypher_nostr))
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
                    prior_cypher_clean = _strip_cypher_comments(str(vp["cypher"]), strip_strings=True)
                    for lbl in _TABLE_TO_LABEL.values():
                        if re.search(rf":{re.escape(lbl)}\b", prior_cypher_clean):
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
