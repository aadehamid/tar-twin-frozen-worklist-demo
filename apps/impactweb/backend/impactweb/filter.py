"""Fail-closed synthetic-data filter (docs/interactive-planning.md section 4)."""

from __future__ import annotations

import re

BLOCKED_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "real company name",
        re.compile(
            r"\b(exxon(?:[\s_-]*mobil)?|chevron|royal[\s_-]+dutch[\s_-]+shell|shell[\s_-]+(?:oil|energy|chemical\w*|refin\w*|deer[\s_-]+park|pernis)|bp\b|valero|marathon(?:[\s_-]+petroleum)?|phillips[\s_-]*66|citgo|lyondellbasell|motiva|aramco|totalenergies|conocophillips|slb|schlumberger|halliburton|fluor|bechtel|wood[\s_-]+group|kbr|mckinsey|bcg|bain|deloitte|accenture|pwc|ey\b|kpmg)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "real refinery site",
        re.compile(
            r"\b(baytown|beaumont|baton[\s_-]+rouge|port[\s_-]+arthur|galveston[\s_-]+bay|texas[\s_-]+city|el[\s_-]+segundo|richmond[\s_-]+refinery|deer[\s_-]+park|lake[\s_-]+charles|garyville|whiting[\s_-]+refinery|pern[ií]s)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "personal identifier",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    ),
]

# Non-synthetic plant equipment / unit / piping tag shapes (real refinery tags outside synthetic Unit 5A)
NON_SYNTHETIC_TAG_PATTERN = re.compile(
    r"\b(?:(?:CDU|FCC|FCCU|VDU|HCU|CCR|SRU|ALK|NHT|DCU|HDS)-\d{2,5}[A-Z]?|"
    r"(?:[A-Z]{1,3})-\d{4,6}[A-Z]?|"
    r"\d{3,4}-[A-Z]{1,3}-\d{4,6})\b"
)

# Synthetic Pearland Refinery A Unit 5A (510-series) allowlist shapes plus planted neighbor traps (4A/4B/5C)
SYNTHETIC_TAG_ALLOWLIST = re.compile(
    r"^(?:"
    r"(?:FL|D|P|R|E|H|A|C|K|KT|G|W|S)-51\d{2}[A-Z]?|"
    r"(?:PSV|HV|XV|FV|LV|PV|PT|TT|FT|LT|AT|AI|AIC|BV|CV|TV|PI|TI|FI|LI|AIT|PDT)-5[1-5]\d{2}[A-Z]?|"
    r"510-[A-Z]{1,3}-5[1-5]\d{2}[A-Z]?|"
    r"E-4101B|P-5301A|PSV-5099|E-5099|K-201|"
    r"510-P-\d{4}|510-PID-\d{3}|TAR-5A-202[58]|ENV-510-\d{2}|"
    r"WR-5A-\d{4}|CR-5A-[A-Z0-9-]+|TR-510-\d{2}|BL-510-\d{3}|"
    r"REFA-U5A-[A-Z0-9-]+|EX-[A-Z0-9-]+|P6-5A-[A-Z0-9-]+|EPCC-5A-[A-Z0-9-]+|"
    r"ADR-\d{4}|PPC-\d{3}|ART-U5A-\d{2}-[A-Z0-9]+|DEC-PPC-M\d+|ISO-\d{4,5}"
    r")$"
)


# Synthetic Pearland Refinery A Unit 5A sized piping line numbers (all 63 sized lines in equipment-master.json)
UNIT5A_SIZED_PIPING_LINE_RE = re.compile(
    r'(?<!\w)(?:3|4|6|8|10)(?:\\"|&quot;|")-[PGWS]-'
    r"(?:100[1-8]|30(?:0[1-9]|1[0-2])|40(?:0[1-9]|1[0-2])|50(?:0[1-9]|1[0-8])|51(?:0[1-9]|1[0-4]))"
    r"-(?:1A1|3A1|6A1|15A1)(?!\w)"
)


def assert_synthetic_text(*texts: str | None) -> None:
    """Raise ValueError if any supplied text violates synthetic-only rules. Fails closed on error."""
    try:
        for raw in texts:
            if not raw:
                continue
            for label, pat in BLOCKED_PATTERNS:
                if pat.search(raw):
                    raise ValueError(
                        f"Synthetic-data filter blocked input matching {label}. "
                        "Use only synthetic Pearland Refinery A Unit 5A names and tags."
                    )
            piping_spans = [m.span() for m in UNIT5A_SIZED_PIPING_LINE_RE.finditer(raw)]
            for match in NON_SYNTHETIC_TAG_PATTERN.finditer(raw):
                token = match.group(0)
                if SYNTHETIC_TAG_ALLOWLIST.match(token):
                    continue
                if any(start <= match.start() and match.end() <= end for start, end in piping_spans):
                    continue
                raise ValueError(
                    f"Synthetic-data filter blocked non-synthetic plant tag pattern '{token}'. "
                    "Use only synthetic Unit 5A (510-series) tags."
                )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Synthetic-data filter failed closed: {exc}") from exc
