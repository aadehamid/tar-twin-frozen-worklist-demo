"""Regression guardrails preventing personal links, Dropbox paths, or AI model/vendor names across the repository.

Covered scope:
- Root docs & config: README.md, AGENTS.md, CONTRIBUTING.md, REVIEW_STANDARDS.md, .gitignore, .env*.example, .agents/
- All docs/ (.md and .html) and deploy/caddy/index.html
- All backend Python (apps/impactweb/backend/impactweb/, apps/twin/backend/twin/), jobs/, scripts/ (except deploy.sh
  GitHub/GHCR carve-out), and spikes/
- All frontend sources (apps/*/frontend/src/) and built JS bundles (when present on disk)
- All scenario data under data/scenario/ (.json, .eml, .csv, .svg, and extracted .pdf text)
- All tests/ Python files (except test_hygiene_scrub.py and test_walkthrough_and_workbook.py which define forbidden regexes)

Intentional functional carve-outs (not scanned for GitHub/tool names):
- compose.yml & scripts/deploy.sh: ghcr.io container image paths and deploy clone URL
- .claude/ & .gemini/: tool-specific workspace hook/settings files
"""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_PERSONAL_AND_SYNC: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal GitHub URL", re.compile(r"github\.com/aadehamid", re.IGNORECASE)),
    ("personal email", re.compile(r"aadehamid@gmail\.com", re.IGNORECASE)),
    ("personal home path", re.compile(r"hamidadesokan", re.IGNORECASE)),
    ("Dropbox mention", re.compile(r"\bdropbox\b", re.IGNORECASE)),
)

FORBIDDEN_MODEL_AND_VENDOR: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Kimi", re.compile(r"\bkimi\b|k3\.1-pro|moonshot", re.IGNORECASE)),
    ("OpenRouter", re.compile(r"\bopenrouter\b", re.IGNORECASE)),
    ("Perplexity / Jev", re.compile(r"\bperplexity\b|\bpplx\b|\bjev decider\b|\bjev\s+1\.\d+", re.IGNORECASE)),
    ("Inkling / Thinking Machines", re.compile(r"\binkling\b|thinkingmachines", re.IGNORECASE)),
    ("Anthropic / Claude", re.compile(r"\banthropic\b|\bclaude\b", re.IGNORECASE)),
    ("OpenAI / ChatGPT / GPT", re.compile(r"\bopenai\b|\bchatgpt\b|\bgpt-[0-9a-z]", re.IGNORECASE)),
    ("Google Gemini", re.compile(r"gemini|x-goog|generativelanguage\.googleapis\.com", re.IGNORECASE)),
    ("Codex / Ollama / other model brands", re.compile(r"\bcodex\b|\bollama\b|\bdeepseek\b|\bqwen\b|\bllama\b|\bmistral\b", re.IGNORECASE)),
)

SKIP_TEST_FILES = {"test_hygiene_scrub.py", "test_walkthrough_and_workbook.py"}


def _iter_checked_text_files() -> list[Path]:
    files: list[Path] = []
    for rel in (
        "README.md",
        "GLOSSARY.md",
        "AGENTS.md",
        "CONTRIBUTING.md",
        "REVIEW_STANDARDS.md",
        ".gitignore",
        ".env.example",
        ".env.local.example",
        "deploy/caddy/index.html",
    ):
        p = REPO_ROOT / rel
        if p.is_file():
            files.append(p)

    for folder, patterns in (
        (REPO_ROOT / ".agents", ("*.md",)),
        (REPO_ROOT / "docs", ("*.md", "*.html")),
        (REPO_ROOT / "apps" / "impactweb" / "backend" / "impactweb", ("*.py",)),
        (REPO_ROOT / "apps" / "twin" / "backend" / "twin", ("*.py",)),
        (REPO_ROOT / "apps" / "impactweb" / "frontend" / "src", ("*.ts", "*.tsx", "*.html")),
        (REPO_ROOT / "apps" / "twin" / "frontend" / "src", ("*.ts", "*.tsx", "*.html")),
        (REPO_ROOT / "data" / "scenario", ("*.json", "*.eml", "*.csv", "*.svg")),
        (REPO_ROOT / "data" / "upstream" / "unit5a-v1", ("*.json", "*.yaml", "*.xml", "*.eml", "*.csv", "*.vtt", "*.html")),
        (REPO_ROOT / "jobs", ("*.py",)),
        (REPO_ROOT / "spikes", ("*.py", "*.json", "*.md", "*.mjs", "*.js", "*.cypher", "*.ttl", "*.xml", "*.txt")),
        (REPO_ROOT / "scripts", ("*.py", "*.sh")),
        (REPO_ROOT / "tests", ("*.py",)),
        (REPO_ROOT / "tests" / "fixtures", ("*.json", "*.sha256")),
    ):
        if not folder.is_dir():
            continue
        for pat in patterns:
            for p in sorted(folder.rglob(pat)):
                if "__pycache__" in p.parts:
                    continue
                if folder == REPO_ROOT / "scripts" and p.name == "deploy.sh":
                    continue
                if folder == REPO_ROOT / "tests" and p.name in SKIP_TEST_FILES:
                    continue
                files.append(p)
    return sorted(set(files))


FORBIDDEN_VISITOR_COPY: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bare branded Decider name", re.compile(r"\bDecider\b")),
)


def _iter_visitor_copy_files() -> list[Path]:
    files: list[Path] = []
    for rel in ("README.md", "GLOSSARY.md", "deploy/caddy/index.html"):
        p = REPO_ROOT / rel
        if p.is_file():
            files.append(p)
    for folder, patterns in (
        (REPO_ROOT / "docs", ("*.md", "*.html")),
        (REPO_ROOT / "apps" / "impactweb" / "frontend" / "src", ("*.ts", "*.tsx", "*.html")),
        (REPO_ROOT / "apps" / "twin" / "frontend" / "src", ("*.ts", "*.tsx", "*.html")),
    ):
        for pat in patterns:
            files.extend(sorted(folder.rglob(pat)))
    return sorted(set(files))


def _scan_text(text: str, *, rules: tuple[tuple[str, re.Pattern[str]], ...]) -> list[str]:
    hits: list[str] = []
    for label, regex in rules:
        m = regex.search(text)
        if m:
            hits.append(f"{label} ({m.group(0)!r})")
    return hits


def test_no_personal_links_dropbox_or_ai_model_names_across_repo() -> None:
    failures: list[str] = []
    all_rules = FORBIDDEN_PERSONAL_AND_SYNC + FORBIDDEN_MODEL_AND_VENDOR

    for path in _iter_checked_text_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits = _scan_text(text, rules=all_rules)
        if hits:
            failures.append(f"{path.relative_to(REPO_ROOT)}: {', '.join(hits)}")

    for path in _iter_visitor_copy_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits = _scan_text(text, rules=FORBIDDEN_VISITOR_COPY)
        if hits:
            failures.append(f"{path.relative_to(REPO_ROOT)} (visitor copy): {', '.join(hits)}")

    # Also verify extracted PDF and OOXML (.docx/.xlsx/.pptx) text in vendored data/upstream/unit5a-v1/context/documents/
    for doc_dir in (
        REPO_ROOT / "data" / "scenario" / "documents",
        REPO_ROOT / "data" / "upstream" / "unit5a-v1" / "context" / "documents",
    ):
        if not doc_dir.is_dir():
            continue
        for pdf_path in sorted(doc_dir.glob("*.pdf")):
            reader = PdfReader(str(pdf_path))
            extracted = "\n".join((page.extract_text() or "") for page in reader.pages)
            hits = _scan_text(extracted, rules=all_rules)
            if hits:
                failures.append(f"{pdf_path.relative_to(REPO_ROOT)} (PDF text): {', '.join(hits)}")
        for ooxml_path in sorted(
            p for p in doc_dir.iterdir() if p.is_file() and p.suffix.lower() in {".docx", ".xlsx", ".pptx"}
        ):
            with zipfile.ZipFile(ooxml_path) as zf:
                xml_chunks = []
                for member in sorted(zf.namelist()):
                    if member.endswith(".xml"):
                        root = ET.fromstring(zf.read(member))
                        xml_chunks.append(" ".join(t.strip() for t in root.itertext() if t and t.strip()))
            extracted = "\n".join(xml_chunks)
            hits = _scan_text(extracted, rules=all_rules)
            if hits:
                failures.append(f"{ooxml_path.relative_to(REPO_ROOT)} (OOXML text): {', '.join(hits)}")

    # Verify compiled frontend bundles have no leaked UI model/vendor strings (when built on disk)
    for dist_dir in (
        REPO_ROOT / "apps" / "impactweb" / "backend" / "impactweb" / "frontend",
        REPO_ROOT / "apps" / "twin" / "backend" / "twin" / "frontend",
        REPO_ROOT / "apps" / "impactweb" / "frontend" / "dist",
        REPO_ROOT / "apps" / "twin" / "frontend" / "dist",
    ):
        if not dist_dir.is_dir():
            continue
        for asset in sorted(dist_dir.rglob("*.js")):
            text = asset.read_text(encoding="utf-8", errors="ignore")
            hits = _scan_text(
                text,
                rules=FORBIDDEN_PERSONAL_AND_SYNC
                + (
                    ("Kimi", re.compile(r"\bkimi\b|k3\.1-pro|moonshot", re.IGNORECASE)),
                    ("OpenRouter", re.compile(r"\bopenrouter\b", re.IGNORECASE)),
                    ("Perplexity / Jev", re.compile(r"\bperplexity\b|\bpplx\b|\bjev decider\b", re.IGNORECASE)),
                    ("Inkling / Thinking Machines", re.compile(r"\binkling\b|thinkingmachines", re.IGNORECASE)),
                ),
            )
            if hits:
                failures.append(f"{asset.relative_to(REPO_ROOT)}: {', '.join(hits)}")

    assert not failures, "Found forbidden personal, sync, or AI model/vendor references:\n" + "\n".join(failures)


def test_unstructured_manifest_renamed_hashed_and_runbook_covers_zip_archive() -> None:
    scen = REPO_ROOT / "data" / "scenario"
    assert not (scen / "kimi-manifest.json").exists(), "Legacy kimi-manifest.json must be removed"
    um_path = scen / "unstructured-manifest.json"
    assert um_path.is_file(), "unstructured-manifest.json is missing"

    for manifest_name in ("manifest.json", "unstructured-manifest.json"):
        manifest = json.loads((scen / manifest_name).read_text(encoding="utf-8"))
        for rel, expected_sha in manifest["files"].items():
            fpath = scen / rel
            assert fpath.is_file(), f"Missing file in {manifest_name}: {rel}"
            got_sha = hashlib.sha256(fpath.read_bytes()).hexdigest()
            assert got_sha == expected_sha, f"SHA-256 mismatch in {manifest_name} for {rel}"

    for runbook_name in ("runbook.md", "runbook.html"):
        body = (REPO_ROOT / "docs" / runbook_name).read_text(encoding="utf-8")
        assert "git archive" in body, f"{runbook_name} must document the git archive ZIP workflow"
        assert "Expand-Archive" in body, f"{runbook_name} must include Windows PowerShell Expand-Archive steps"


def test_evaluate_matcher_fails_closed_on_incomplete_live_config(monkeypatch) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("evaluate_matcher", REPO_ROOT / "jobs" / "evaluate_matcher.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    monkeypatch.setattr(mod, "_load_dotenv_if_needed", lambda _root: None)
    for name in ("DECISION_API_KEY", "DECISION_MODEL", "DECISION_ENV_FILE", "DECISION_ENDPOINT", "DECISION_KEY_HEADER", "DECISION_KEY_FIELD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DECIDER_API_KEY", "test-key-only")
    monkeypatch.setenv("DECIDER_URL", "")
    monkeypatch.setenv("DECIDER_MODEL", "")
    monkeypatch.setenv("DECIDER_CHAT_URL", "")
    monkeypatch.setenv("REASON_MODEL", "")
    assert mod.main([]) == 1


def test_spike_run_live_fails_closed_when_env_unset() -> None:
    import os
    import subprocess
    import sys

    base_env = {k: v for k, v in os.environ.items() if not k.startswith("DECIDER_")}
    cases = [
        {"DECIDER_MODEL": "m", "DECIDER_API_KEY": "k"},  # missing DECIDER_URL
        {"DECIDER_URL": "https://ai.example.invalid/decisions", "DECIDER_API_KEY": "k"},  # missing DECIDER_MODEL
        {"DECIDER_URL": "https://ai.example.invalid/decisions", "DECIDER_MODEL": "m"},  # missing DECIDER_API_KEY
    ]
    for extra in cases:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "spikes" / "decider-matcher" / "run_live.py")],
            env={**base_env, **extra},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0, f"run_live.py must fail closed when env is {extra}"
        assert "DECIDER_URL" in proc.stderr and "DECIDER_MODEL" in proc.stderr
