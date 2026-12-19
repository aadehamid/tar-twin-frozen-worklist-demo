"""Use one interpretation of area and criticality in lists, paths and crew assignments."""
from __future__ import annotations

from dataclasses import dataclass
import re

from twin.analyst_query import InvalidRead
from twin.planning_quantities import SHIFT_POINT, bounds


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
    flags = list(re.finditer(_PREFIX + r"critical(?:\s+path)?\b", text))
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


# These are counts of people. “Which inspectors …” and “how many
# inspector crews …” still go to the roster, which identifies teams.
_TRADE_COUNT = re.compile(r"\b(?:how many|count|number of) (?:assigned |planned )?(?:"
                          + "|".join(_SCHEDULE_TRADES.values()) + r")\b(?! (?:crews?|teams?|assignments?|hours?)\b)")
_SHIFT_WORDS = frozenset("""
    a an the is are do does has have can could will would me you we our
    many much how which what show list count number tell please give find
    total all any there for by per each of from to with as at on in within this during
    need needs needed require requires required planned plan assigned allocated scheduled schedule published issued estimated
    work working works activities activity task tasks shift shifts day night days nights
    area zone equipment asset tag trade craft sum hour hours labor labour effort
    most fewest largest least smallest biggest lowest highest minimum maximum
    people workers worker persons personnel headcount staff crew
""".split())


def shift_staff(text):
    return bool(re.search(r"\b(?:people|persons|workers|headcount|staff|personnel|how many are working)\b", text)
                or _TRADE_COUNT.search(text))


def validate_shift_demand(text, tag):
    """After resolving the grouping, every other qualifier must identify crew rows."""
    if tag:
        text = text.replace(tag.lower(), " ")
    tasks = re.findall(r"\bact-5a-\d+\b", text)
    # The only free singulars left after consuming the grouping are
    # unit modifiers (“activity hours”) and labels on an issued ID.
    if len(tasks) > 1 or not tasks and re.search(r"\b(?:activity|task|crew)\b(?![ -]hours?\b)", text):
        raise InvalidRead
    text = SHIFT_POINT.sub(" ", re.sub(r"\bact-5a-\d+\b", " ", text))
    _, text = separate_selection(text)
    if trade := schedule_trade(text):
        text = re.sub(rf"\b(?:{_SCHEDULE_TRADES[trade]})\b", " ", text)
    if re.search(r"[\d$%<>]", text) or set(re.findall(r"[a-z_]+", text)) - _SHIFT_WORDS:
        raise InvalidRead


_PLAN_WORDS = frozenset("""
    a an the is are do does did has have was were can could will would it me you we our
    many much how which what who show list count number tell please give find get still
    total all any only just and but they there for by per each of from that to about
    with as at on in within this those these their them ones instead use uses using
    need needs require requires planned plan scheduled schedule published sequence issued
    turnaround work working activities activity task tasks shift shifts day night days nights
    area areas zone zones equipment asset assets tag tags trade trades craft crafts average
    mean avg sum estimated effort hour hours h hrs labor labour most fewest largest least
    smallest first top bottom biggest lowest highest rank group split break down more less
    than under over above below exceed exceeding across selected current listed float zero
    late behind slipped slipping during assigned due finish finishes finishing start starts starting begin begins beginning end ends ending path also
""".split())


_LINK_WORDS = frozenset("""
    a an the what which where when how who is are do does show list give me us tell get find please all any
    just only tasks task activity activities direct directly depend depends on dependency dependencies
    predecessors successors successor predecessor and with for of it its that this to in area zone equipment
    tags tag at from by during within works working work shift shifts day night days nights non planned scheduled
    start starts starting begin begins beginning finish finishes finishing end ends ending
""".split())


def planned_activity(text, tag, *, link=False):
    """Once filters are parsed, the remaining words must describe a planning record."""
    if tag:
        text = text.replace(tag.lower(), "")
    text = re.sub(r"\b(?:act-5a-\d+|5a|t-\d+)\b", " ", text)
    if trade := schedule_trade(text):
        text = re.sub(rf"\b(?:{_SCHEDULE_TRADES[trade]})\b", " ", text)
    if link:
        text = re.sub(r"\bshift\s*#?\s*\d+\b", " ", text)
        if re.search(r"\d", text):
            raise InvalidRead
    if set(re.findall(r"[a-z_]+", text)) - (_LINK_WORDS if link else _PLAN_WORDS):
        raise InvalidRead


def _shift_anchor(text):
    points = list(SHIFT_POINT.finditer(text))
    if len(points) > 1:
        # Even the same number can bind to two different actions.
        raise InvalidRead
    return points[0] if points else None


def finish_comparison(text):
    """Published slip compares finishes. A late start is a different measure."""
    outcome = r"(?:late|behind(?: (?:the )?(?:schedule|plan|baseline))?|later than (?:planned|scheduled))"
    start = r"(?:start(?:s|ing)?|begin(?:s|ning)?)"
    finish = r"(?:finish(?:es|ing)?|end(?:s|ing)?)"
    late = rf"\b(?:{finish} {outcome}|late[ -]finish(?:es|ing)?)\b"

    # Resolve an activity description before assigning the date. In
    # "tasks with late finishes are on shift N", the tasks are on shift.
    # In "have late finishes that are on shift N", it is the finishes.
    # A finite verb directly after the description starts the activity
    # predicate. A relative clause ("finishes that are ...") stays attached
    # to the finish. A separating comma does not change the subject.
    predicate = rf"(?:is|are|works?|working|{start}|{finish})"
    text = re.sub(rf"\b(?:recorded|shown|expected) (?={late})", "", text)
    # In "tasks' late finishes are on ..." the finishes own the
    # date. In "tasks with late finishes are on ..." the finish
    # only describes the working tasks.
    def description(match):
        if re.search(r"(?:['’]s?|\bwhose)(?: (?:planned|scheduled|current|own))*\s+$", text[:match.start()]):
            return match[0]
        return "slipped"

    # A fresh predicate after a description belongs to the task.
    # Do not try to enumerate the words that can qualify a task, path
    # or location. Their own readers still validate those filters.
    def bind_action(match):
        tail = text[match.end():]
        action = re.search(rf"\b(?:{predicate}|shift|that|which|whose|and|but|or)\b", tail)
        if action and re.fullmatch(predicate, action[0]):
            return description(match)
        return match[0]

    text = re.sub(late, bind_action, text)
    if re.search(rf"\b(?:{start} {outcome}|late[ -]{start})\b", text):
        raise InvalidRead
    point = _shift_anchor(text)

    def comparison(match):
        if not point or point.start() < match.end():
            return "slipped"
        between = text[match.end():point.start()]
        if re.search(r"\b(?:or|by|before|after|through|until|up to)\b", between):
            raise InvalidRead
        if re.search(rf"\b(?:works?|working|{start}|{finish})\b", between):
            return "slipped"
        if re.search(r"\b(?:and|but)\b", between):
            raise InvalidRead
        return "slipped finish"

    clause = re.sub(late, comparison, text)
    return re.sub(r"\bslipped finish (?:as )?(?:set|shown|recorded|expected)\b", "slipped finish", clause)


def schedule_point(text, current):
    """The point qualifies work, its first shift or its last shift on every schedule reader."""
    point = _shift_anchor(text)
    number = (int(point["number"]) if point["number"] else current) if point else None
    # The verb governing the numbered shift selects membership or a
    # boundary. Never attach a boundary elsewhere to a work date.
    clause = finish_comparison(text)
    edges = re.findall(r"\b(start\w*|begin\w*|finish\w*|ends?|ending)\b", clause)
    if edges and re.search(r"\b(?:works?|working) (?:(?:on|during|in|at) )?(?:the )?"
                           r"(?:(?:day|night) )?(?:this shift|shift\s*#?\s*\d+)\b", clause):
        raise InvalidRead
    if not edges:
        return "shift", number
    if len(edges) != 1 or not number:
        raise InvalidRead
    return ("start" if edges[0].startswith(("start", "begin")) else "finish"), number


def schedule_rotation(text):
    # A point on the calendar and an elapsed delay are not rotations.
    rest = re.sub(r"\b(?:day\s*#?\s*\d+|\d+\s+days?)\b", " ", text.lower())
    requested = set()
    # Read both orders of the relationship. "Night work" and "work
    # nights" describe the same rotation. Calendar ranges were handled
    # on the original question, before splitting any dependency clauses.
    for word in re.finditer(r"\b(day|night)s?\b", rest):
        modifier = re.match(r"[ -](?:shifts?|rotation|crews?|roster|work|assignments?|tasks?|activities)\b",
                            rest[word.end():])
        complement = re.search(r"\b(?:work|works|working|on|at|during|for|in|every|each|only) (?:the )?$",
                               rest[:word.start()])
        if not modifier and not complement:
            raise InvalidRead
        requested.add(word[1])
    if len(requested) > 1:
        raise InvalidRead
    return next(iter(requested), None)


def excluded_rotation(text, requested):
    """Working nights may include days. Working nights only excludes them."""
    if requested and re.search(
            r"\b(?:only (?:work(?:s|ing)? )?(?:on )?(?:day|night)s?|"
            r"(?:day|night)s?(?:[ -]shifts?)? only)\b", text):
        return "day" if requested == "night" else "night"
    return None


def schedule_selection(text):
    if re.search(r"\bday\s*#?\s*\d+\b", text.lower()):
        raise InvalidRead
    selection, rest = separate_selection(text)
    require_resolved(rest)
    return selection


_MATCH_NOUN = r"(?:(?:equipment|ai|tag) )?match(?:es)?"
REJECTED_MATCH = rf"(?:rejected {_MATCH_NOUN}(?! proposals?\b)|{_MATCH_NOUN} (?:status |was |were )?rejected)"
MISSING_STATUS = re.compile(r"\b(?:expired|overdue|approved|approval|rejected|denied|cancelled|canceled|pending|waived)\b")


_INTAKE_WORDS = frozenset("""
    a an the is are do does did has have was were can could will would it me you we our
    where many much how which what who show list count number tell please give find get still
    belong may total all any only just and but they there for by per each of from that to about
    with as at on in within this those these their them ones instead use uses using need needs
    needed require requires required apply applies cover covering associated linked come comes came through
    submitted incoming turnaround work request requests item items job jobs tickets ticket issue issues
    notifications notification submission submissions backlog pile intake active exercise scope
    area areas zone zones equipment assets asset tag tags average mean avg sum direct estimated
    effort cost costs costing dollar dollars value price prices spend expensive hour hours h hrs labor labour usd score
    scores ript most fewest largest least smallest first top bottom biggest lowest highest rank
    group split break down more less than under over above below exceed exceeding across shared
    scaffolds scaffold scaffolding depend depends consume every
""".split())


def _originator(text, fields):
    # Resolve the owner before allowing either a model or the local reader
    # to count an intake. A familiar noun alone does not prove the subject.
    group = r"(fixed equipment|inspection|operations|rotating|projects|instrumentation)"
    text = " ".join(text.split())
    matches = re.findall(rf"\b{group}\b", text)
    if not matches:
        return text, []
    if "group" not in fields or len(matches) != 1:
        raise InvalidRead
    noun = r"(?:(?:work )?requests?|jobs?|tickets?|submissions?|notifications?|backlog|intake|work)"
    pattern = rf"\b(?:{group}(?= {noun}\b)|(?:from|through|submitted by) {group}\b)"
    without, count = re.subn(pattern, " ", text)
    if count != 1:
        raise InvalidRead
    return without, ["group=" + matches[0].replace(" ", "_")]


def intake_filters(text, fields):
    selection, text = separate_selection(text)
    text = re.sub(r"\bwhat['’]s\b", "what is", text)
    text = re.sub(r"\bat the moment\b", " ", text)
    text = re.sub(r"\bhave yet to be matched\b", "unmatched", text)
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
    if re.search(rf"\brejected {_MATCH_NOUN} proposals?\b", text):
        raise InvalidRead
    text = apply("proposed match(?:es)?|(?:pending )?proposals?", "proposed", "yes", "no")
    def match_filter(pattern, value, *, negative=False):
        def add(found):
            if "match" not in fields:
                raise InvalidRead
            operator = "!=" if bool(found[1]) != negative else "="
            clauses.append(f"match{operator}{value}")
            return " "
        return re.sub(_PREFIX + rf"(?:{pattern})\b", add, text)

    text = match_filter(REJECTED_MATCH, "rejected")
    text = match_filter("needs? review|needing review|pending review|(?:awaiting|waiting for) review", "needs_review")
    text = match_filter("unresolved|unconfirmed|unmatched|(?:needs?|awaiting|waiting for) (?:an? )?(?:equipment |tag )?match",
                        "accepted", negative=True)
    text = match_filter("confirmed (?:equipment|tags?|match(?:es)?)|matched", "accepted")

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
    text, groups = _originator(text, fields)
    clauses.extend(groups)
    rest = re.sub(r"\b(?:wr-5a-\d+|[a-z]{1,2}-\d{4}[a-z]?|5a|t-\d+|\d{4}-\d{2}-\d{2})\b", "", text)
    rest = re.sub(r"\bhours? to complete\b", "hours", rest)
    # The table read already validated the comparisons. Ignore their
    # operators here without making "no" a neutral word in other clauses.
    for match, amount, _ in bounds(rest):
        if amount:
            rest = rest[:match.start()] + " " * len(match[0]) + rest[match.end():]
    if set(re.findall(r"[a-z_]+", rest)) - _INTAKE_WORDS:
        raise InvalidRead
    return clauses
