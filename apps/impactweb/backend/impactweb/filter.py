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
# Match known plant prefixes in either case. Generic capitalized tags stay
# case-sensitive so ordinary phrases such as "mid-2028" do not become tags.
_EQUIPMENT = r"(?:FL|D|P|R|E|H|A|C|K|KT|G|W|S)"
_INSTRUMENT = r"(?:PSV|HV|XV|FV|LV|PV|PT|TT|FT|LT|AT|AI|AIC|BV|CV|TV|PI|TI|FI|LI|AIT|PDT)"
NON_SYNTHETIC_TAG_PATTERN = re.compile(
    r"\b(?:(?i:(?:CDU|FCC|FCCU|VDU|HCU|CCR|SRU|ALK|NHT|DCU|HDS)-\d{2,5}[A-Z]?)|"
    rf"(?i:(?:{_EQUIPMENT}|{_INSTRUMENT}|ACT|WO)-\d{{4,6}}[A-Z]?)|"
    r"(?:[A-Z]{1,3})-\d{4,6}[A-Z]?|"
    r"\d{3,4}-[A-Za-z]{1,3}-\d{4,6})\b"
)

# Synthetic Pearland Refinery A Unit 5A (510-series) allowlist shapes plus planted neighbor traps (4A/4B/5C)
SYNTHETIC_TAG_ALLOWLIST = re.compile(
    r"^(?:"
    rf"{_EQUIPMENT}-51\d{{2}}[A-Z]?|"
    rf"{_INSTRUMENT}-5[1-5]\d{{2}}[A-Z]?|"
    r"510-[A-Z]{1,3}-5[1-5]\d{2}[A-Z]?|"
    r"E-4101B|P-5301A|PSV-5099|E-5099|K-201|"
    r"510-P-\d{4}|510-PID-\d{3}|TAR-5A-202[58]|TAR-5A-2032|ENV-510-\d{2}|"
    r"WR-5A-\d{4}|CR-5A-[A-Z0-9-]+|TR-510-\d{2}|BL-510-\d{3}|"
    r"REFA-U5A-[A-Z0-9-]+|EX-[A-Z0-9-]+|P6-5A-[A-Z0-9-]+|EPCC-5A-[A-Z0-9-]+|"
    r"ADR-\d{4}|PPC-\d{3}|ART-U5A-\d{2}-[A-Z0-9]+|DEC-PPC-M\d+|ISO-\d{4,5}"
    r")$"
)


# Exact 63 sized piping line numbers from data/upstream/unit5a-v1/plant/equipment-master.json
UNIT5A_SIZED_PIPING_LINES: frozenset[str] = frozenset(
    (
        '10"-P-3001-15A1', '10"-P-3002-15A1', '10"-P-3003-15A1', '10"-P-5109-15A1',
        '10"-P-5111-15A1', '10"-P-5112-15A1', '10"-P-5113-15A1', '10"-P-5114-15A1',
        '3"-G-4012-15A1', '3"-G-5110-15A1', '3"-W-3007-15A1', '3"-W-3008-15A1',
        '3"-W-3009-15A1', '3"-W-3010-15A1', '4"-G-4009-15A1', '4"-G-4011-15A1',
        '4"-P-5005-3A1', '4"-P-5006-3A1', '4"-P-5013-3A1', '4"-P-5014-3A1',
        '6"-G-4007-6A1', '6"-G-4008-6A1', '6"-G-4010-6A1', '6"-G-5102-15A1',
        '6"-P-5004-3A1', '6"-P-5106-15A1', '6"-P-5108-15A1', '6"-S-4005-6A1',
        '6"-W-3011-1A1', '6"-W-3012-1A1', '6"-W-5015-1A1', '6"-W-5016-1A1',
        '6"-W-5017-1A1', '6"-W-5018-1A1', '8"-G-3004-15A1', '8"-G-4001-15A1',
        '8"-G-4002-15A1', '8"-G-4003-15A1', '8"-G-4004-15A1', '8"-P-1001-3A1',
        '8"-P-1002-3A1', '8"-P-1003-3A1', '8"-P-1004-3A1', '8"-P-1005-3A1',
        '8"-P-1006-15A1', '8"-P-1007-3A1', '8"-P-1008-15A1', '8"-P-3005-3A1',
        '8"-P-3006-3A1', '8"-P-5001-3A1', '8"-P-5002-3A1', '8"-P-5003-3A1',
        '8"-P-5008-3A1', '8"-P-5009-3A1', '8"-P-5010-3A1', '8"-P-5011-3A1',
        '8"-P-5012-3A1', '8"-P-5101-15A1', '8"-P-5103-15A1', '8"-P-5104-15A1',
        '8"-P-5105-15A1', '8"-P-5107-15A1', '8"-S-4006-3A1',
    )
)

UNIT5A_SIZED_PIPING_LINE_RE = re.compile(
    r"(?<!\w)(?:"
    + "|".join(
        re.escape(line).replace('"', r'(?:\\"|&quot;|")')
        for line in sorted(UNIT5A_SIZED_PIPING_LINES, key=len, reverse=True)
    )
    + r")(?!\w)",
    re.IGNORECASE,
)


# Exact 34 vendored PPC unit5a-v2/ record IDs (10 POs, 4 shadow WOs, 20 TAR-5A-2025 actuals)
UNIT5A_V2_RECORD_IDS: frozenset[str] = frozenset(
    (
        "PO-REF-A-2027-0101", "PO-REF-A-2027-0104", "PO-REF-A-2027-0108", "PO-REF-A-2027-0115",
        "PO-REF-A-2027-0122", "PO-REF-A-2027-0129", "PO-REF-A-2027-0133",
        "PO-REF-A-2028-0141", "PO-REF-A-2028-0145", "PO-REF-A-2028-0149",
        "MFG-WO-2028-5101", "MFG-WO-2028-5104", "MFG-WO-2028-5109", "MFG-WO-2028-5112",
        *(f"ACT-2025-{idx:02d}" for idx in range(1, 21)),
    )
)

UNIT5A_V2_RECORD_ID_RE = re.compile(
    r"(?<!\w)(?:"
    + "|".join(re.escape(rid) for rid in sorted(UNIT5A_V2_RECORD_IDS, key=len, reverse=True))
    + r")(?!\w)",
    re.IGNORECASE,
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
            record_spans = [m.span() for m in UNIT5A_V2_RECORD_ID_RE.finditer(raw)]
            allowed_spans = piping_spans + record_spans
            for match in NON_SYNTHETIC_TAG_PATTERN.finditer(raw):
                token = match.group(0)
                if SYNTHETIC_TAG_ALLOWLIST.match(token.upper()):
                    continue
                if any(start <= match.start() and match.end() <= end for start, end in allowed_spans):
                    continue
                raise ValueError(
                    f"Synthetic-data filter blocked non-synthetic plant tag pattern '{token}'. "
                    "Use only synthetic Unit 5A (510-series) tags."
                )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Synthetic-data filter failed closed: {exc}") from exc
