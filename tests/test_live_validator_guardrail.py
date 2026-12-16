"""CI guardrail preventing English keyword-cue regex NLP bloat from creeping back into D25 live validators.

See docs/answers/2026-12-14-simplify-live-validators.md and REVIEW_STANDARDS.md check #5.
"""
from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TWIN_DIR = REPO_ROOT / "apps" / "twin" / "backend" / "twin"

# Tight line-count and total re.* call ceilings for the three live-route modules.
_MODULE_CEILINGS: dict[str, tuple[int, int]] = {
    # filename: (max_lines, max_total_re_calls)
    "analyst_schema.py": (900, 10),
    "analyst_tools.py": (1080, 10),
    "analyst.py": (1380, 32),
}

# Banned English keyword-cue / NLP-reparser symbols removed by the 2026-12-14 owner decision.
_BANNED_SYMBOLS = frozenset({
    "_TABLE_SOURCE_CUES",
    "_CATEGORICAL_VALUE_CUES",
    "_is_categorical_grounded",
    "_validate_grounded_numbers",
    "_validate_read_semantics",
    "_validate_plan_completeness",
    "_CYPHER_LABEL_CUES",
    "_CYPHER_REL_CUES",
    "_CYPHER_NULL_PROP_CUES",
    "_verify_cypher_grounding",
    "_check_unknown_qualifiers",
    "_verify_tool_grounding",
    "disjunction_covered_by_in",
    "_local_passes_d25_grounding",
})


def _count_re_calls(tree: ast.AST) -> int:
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "re":
                count += 1
    return count


def _defined_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def test_live_route_validators_stay_below_regex_and_line_ceilings() -> None:
    for filename, (max_lines, max_regexes) in _MODULE_CEILINGS.items():
        src_path = TWIN_DIR / filename
        source = src_path.read_text(encoding="utf-8")
        line_count = len(source.splitlines())
        tree = ast.parse(source, filename=str(src_path))
        re_count = _count_re_calls(tree)
        defined = _defined_names(tree)
        banned_found = sorted(defined & _BANNED_SYMBOLS)
        assert not banned_found, (
            f"{filename} reintroduced banned English-regex validator symbol(s): {banned_found}. "
            "See docs/answers/2026-12-14-simplify-live-validators.md."
        )
        assert line_count <= max_lines, (
            f"{filename} grew to {line_count} lines (ceiling {max_lines}). "
            "Do not add English regex NLP validators to the live D25 route."
        )
        assert re_count <= max_regexes, (
            f"{filename} has {re_count} re.* calls (ceiling {max_regexes}). "
            "Do not add English keyword-cue regexes to the live D25 route."
        )
