"""Use one interpretation of area and criticality in lists, paths and crew assignments."""
from __future__ import annotations

from dataclasses import dataclass
import re

from twin.analyst_query import InvalidRead


# A negative word belongs to one qualifier. "Not mandatory but needs downtime"
# must not reverse both predicates. Reject any remaining unparsed exclusion.
_NEGATIVE = r"(?:not|no|without|outside|off|lacks?|lacking|don['’]t|doesn['’]t|isn['’]t|aren['’]t|except|exclud(?:e|es|ed|ing))"
_PREFIX = rf"\b({_NEGATIVE} (?:(?:have|been|need|require|in|on|the|a|an|area|of|from) )*|non[- ]?)?"


def require_resolved(text):
    if re.search(rf"\b(?:{_NEGATIVE}|or)\b", re.sub(r"\bno (?:more|less) than\b", "", text)):
        raise InvalidRead


@dataclass(frozen=True)
class Selection:
    area: str = ""
    outside: bool = False
    critical: bool | None = None

    @property
    def location(self):
        if not self.area:
            return ""
        return ("outside " if self.outside else "in ") + self.area

    def matches(self, activity, critical):
        if self.area and (activity["area"] == self.area) == self.outside:
            return False
        return self.critical is None or critical == self.critical

    def clauses(self, fields):
        result = []
        if self.area:
            if "area" not in fields:
                raise InvalidRead
            result.append("area" + ("!=" if self.outside else "=") + self.area)
        if self.critical is not None:
            if "critical" not in fields:
                raise InvalidRead
            result.append("critical=yes" if self.critical else "critical=no")
        return result


def separate_selection(text):
    """Return the conditions and the text still to interpret. Reject competing readings."""
    text = text.lower()
    areas = list(re.finditer(_PREFIX + r"(510-[a-z])\b", text))
    flags = list(re.finditer(_PREFIX + r"critical\b", text))
    if len(areas) > 1 or len(flags) > 1:
        raise InvalidRead
    selection = Selection(areas[0][2].upper() if areas else "", bool(areas and areas[0][1]),
                          not flags[0][1] if flags else None)
    for match in sorted(areas + flags, key=lambda m: m.start(), reverse=True):
        text = text[:match.start()] + " " + text[match.end():]
    return selection, text


# These are the primary trades in the shift schedule. The work estimate uses
# separate craft categories, e.g. inspector_nde rather than inspector.
_SCHEDULE_TRADES = {
    "boilermaker": r"boiler\s?makers?", "inspector": r"inspectors?|nde",
    "millwright": r"millwrights?", "operator": r"operators?", "pipefitter": r"pipe\s?fitters?",
    "scaffolder": r"scaffold(?:ing|ers?)?", "welder": r"weld(?:ing|ers?)",
}


def schedule_trade(text):
    trades = [name for name, pattern in _SCHEDULE_TRADES.items() if re.search(rf"\b(?:{pattern})\b", text)]
    if len(trades) > 1 or re.search(
        r"\b(?:electricians?|electrical|e\s*(?:&|and)\s*i|instrument(?:ation)?|riggers?|rigging|crane crews?|catalyst crews?)\b", text
    ):
        raise InvalidRead
    return trades[0] if trades else None


def schedule_rotation(text):
    requested = set(re.findall(r"\b(day|night)[ -]shifts?\b", text))
    requested.update(re.findall(r"\b(?:at|on|during) (?:the )?(day|night)s?\b(?!\s*#?\s*\d)", text))
    if len(requested) > 1:
        raise InvalidRead
    return next(iter(requested), None)


def schedule_selection(text):
    if re.search(r"\bday\s*#?\s*\d+\b", text.lower()):
        raise InvalidRead
    selection, rest = separate_selection(text)
    require_resolved(rest)
    return selection


MISSING_STATUS = re.compile(r"\b(?:expired|overdue|approved|approval|rejected|denied|cancelled|canceled|pending|waived)\b")


def intake_filters(text, fields):
    selection, text = separate_selection(text)
    clauses = selection.clauses(fields)

    def apply(pattern, key, yes, no):
        def add(match):
            if key not in fields:
                raise InvalidRead
            clauses.append(f"{key}={no if match[1] else yes}")
            return " "
        return re.sub(_PREFIX + rf"(?:{pattern})\b", add, text)

    text = apply("mandatory", "mandatory", "yes", "no")
    text = apply("discretionary|optional", "mandatory", "no", "yes")
    text = apply("downtime|shutdown", "downtime", "yes", "no")
    text = apply("proposed match(?:es)?|(?:pending )?proposals?", "proposed", "yes", "no")
    text = apply("unresolved|needs? review|pending review|unconfirmed|unmatched", "match", "needs_review", "accepted")
    text = apply("confirmed (?:equipment|tags?|match(?:es)?)|matched", "match", "accepted", "needs_review")

    def risk(match):
        if "risk" not in fields:
            raise InvalidRead
        tier = (match[2] or match[3]).replace(" ", "-").title()
        clauses.append("risk" + ("!=" if match[1] else "=") + tier)
        return " "

    tier = r"(medium[- ]high|high|medium|low)"
    text = re.sub(_PREFIX + rf"(?:{tier}[- ]risk|risk (?:of )?{tier})\b", risk, text)
    # "Pending proposal" and "pending review" refer to distinct recorded
    # states. An unqualified status cannot be inferred from either one.
    if MISSING_STATUS.search(text) or re.search(r"\b(?:open|closed|outstanding|resolved)\b", text):
        raise InvalidRead
    require_resolved(text)
    group = r"(fixed equipment|inspection|operations|rotating|projects|instrumentation)"
    found = re.search(rf"\b{group} (?:work )?requests?\b|\b(?:from|through|submitted by) {group}\b", text)
    if found:
        if "group" not in fields:
            raise InvalidRead
        clauses.append("group=" + (found[1] or found[2]).replace(" ", "_"))
    if re.search(r"\bwhich (?:equipment|tags?|assets?) (?:has|have) the (?:most|largest|biggest)\b", text):
        if "match" in fields:
            clauses.append("match=accepted")
    return clauses
