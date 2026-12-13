"""Interpret labor and money on the one prior event without borrowing a current scope estimate."""
from __future__ import annotations

import re

from twin.analyst_network import delay_premise
from twin.planning_answers import PRIOR_EVENT
from twin.planning_subject import activity_argument, CURRENT_RECORD, PAST_JOB, implicit_estimate, scope_cost_case
from twin.analyst_query import InvalidRead, Plan, Read

# Treat only a short restatement of a measure as an implicit follow-up.
# A named work list, new event or proposed budget gets its own reading.
_TERMS = frozenset("""
    how what which much many far total sum more less over under above below than by
    were was is are did do had they we our it that them those their these for on
    of in from at to and the a an about instead vs versus against compared with
    relative between minus original initial previous planned plan plans estimate
    estimates estimated expected actual actually actuals cost costs dollars money
    spend spending spent overspent overspend overspending overrun overruns overage
    extra additional difference gap variance exceed exceeded hours hour hrs labor
    labour effort person use used need needed record recorded budget budgeted
    take took long duration last elapsed save saved lose lost time its
    largest smallest highest lowest least most minimum maximum min max average mean avg
""".split())
_LABOR_UNIT = re.compile(r"\b(?:person|man|work(?:er|ing)?|labou?r|craft)[\s‐‑–-]?(?:hours?|hrs?)\b", re.I)


def standard_units(text: str) -> str:
    """Identify the unit before a pronoun can be interpreted as the counted noun."""
    return _LABOR_UNIT.sub("hours", text)


_HOURS = re.compile(r"\b(?:hours?|hrs?|labou?r|effort)\b")
_COST = re.compile(r"\b(?:costs?|dollars?|money|oversp(?:end(?:ing)?|ent))\b")
_SPEND = re.compile(r"\b(?:spend(?:ing)?|spent)\b")
_PLAN = re.compile(r"\b(?:plan(?:ned)?|estimates?|estimated|expected)\b")
_ACTUAL = re.compile(r"\b(?:actuals?|actually|recorded|used)\b")
_OVER = re.compile(r"\b(?:overran|overruns?|oversp(?:ent|end(?:ing)?))\b")
_DELTA = re.compile(r"\b(?:variance|difference|gap|overran|overruns?|oversp(?:end(?:ing)?|ent)|extra|additional|overages?)\b")
_COMPARE = re.compile(
    r"\b(?:relative to|compared (?:to|with)|against|minus|less|more than|less than|above|below|"
    r"over|under|exceed(?:ed)?|than) (?:the |our )?(?:original |initial )?"
    r"(?:plan(?:ned)?|estimate[ds]?|expected)\b")
_PAIR = re.compile(r"\b(?:vs\.?|versus|and|compared (?:to|with)|against|minus|less)\b")


_ROW_WORDS = _TERMS | frozenset("""
    job jobs task tasks activity activities work items rows records actuals
    turnaround outage event opening overhaul prior previous cycle
    are have has was does that these i can see me show find list give count
    all any total average mean avg top highest biggest largest lowest most
    group grouped split each by tag tags equipment asset assets class classes
    kind kinds type types cause causes please during us number same this among
    per across every break down primary there
""".split())


def single_reference(text: str) -> bool:
    # "The job cost" can refer to one record. "The job list" names a population.
    return not PAST_JOB.search(text) and bool(re.search(
        r"\b(?:that|the|this|same) (?:same )?(?:job|activity|task)"
        r"(?=[?.!,]|$| (?:in|at|for|on|costs?|take|use|need|spend|overrun|run|finish|start|was|did|is)\b)",
        text, re.I))


DIMENSIONS = {"kind": r"types?|class(?:es)?|kinds?", "tag": r"equipment|tags?|assets?", "cause": r"causes?"}
_GROUP = r"\b(?:by|per|across|each|every) (?:primary )?(?:" + "|".join(DIMENSIONS.values()) + r")\b"
_GROUP_END = re.compile(_GROUP + r"(?: instead)?,?(?: please)?[?.!]*$", re.I)
# A change to presentation cannot clear the prior selection or its measures.
_TABLE_FORM = re.compile(
    r",?\s*\b(?:as|in) (?:a |the )?(?:simple )?(?:table(?: format)?|tabular (?:form|format))\b,?", re.I)


def without_table_form(text: str) -> str:
    return re.sub(r" +(?=[?.!])", "", " ".join(_TABLE_FORM.sub(" ", text).split()))

# These words describe the operation or point to the previous result.
# A new amount, filter, rank or unit has to go through the full reader.
_GROUP_WORDS = frozenset("""
    and what how about can could would you please now instead just is are do look like
    group grouped grouping split show give me us break broken breaking down out breakdown
    it them those that this these same the a for
    job jobs task tasks activities records rows results comparison amounts totals
    i see use return display provide present repeat previous prior original again
    numbers figures values data stats statistics result calculation calculations
""".split())


def regroup(text: str) -> bool:
    """A dimension alone changes neither the calculation nor its population."""
    text = text.strip()
    group = _GROUP_END.search(text)
    if not group:
        return False
    subject = text[:group.start()].lower().replace(",", " ")
    subject = re.sub(r"\bwhat['’]s\b", "what is", subject)
    return set(subject.split()) <= _GROUP_WORDS


def regroup_history(plan: Plan, dimension: str) -> Plan:
    """Reapply every side of the same comparison to the new groups."""
    subject = plan.subject
    reads = []
    for prior in plan.reads:
        if (prior.source != "history" or prior.where != subject.where or prior._within != subject._within
                or prior.by != subject.by or prior.op != subject.op or prior.link
                or len(plan.reads) > 1 and (prior.op == "list" or prior._explicit_rank)):
            raise InvalidRead
        op = prior.op if prior.op != "list" else "sum" if prior.measure else "count"
        read = Read(source="history", op=op, by=dimension, measure=prior.measure, where=prior.where,
                    order=prior.order, limit=prior.limit)
        read.follow(prior)
        reads.append(read)
    return Plan(reads=reads)


def refers_to_history(text: str, previous: Read | None) -> bool:
    """Resolve the earlier population before choosing a topical tool."""
    if not previous or previous.source != "history":
        return False
    if CURRENT_RECORD.search(text) or PAST_JOB.search(text) or scope_cost_case(text):
        return False
    text = without_table_form(text)
    # The cause may precede or follow the question about its consequences.
    # An explicit activity in that clause supplies a new subject in either order.
    premise = delay_premise(text.lower())
    if (re.search(r"\b(?:start\w*|slip\w*|delay\w*|arriv\w*|postpone\w*|move|push)\b", premise)
            and not activity_argument(premise)
            and not re.search(r"\b(?:they|them|their|that|those|these)\b", premise)):
        return False
    if continues(text, previous) or single_reference(text) or regroup(text):
        return True
    # Resolve the subject before the grouping dimension. A new qualifier
    # may fail validation, but cannot start an unrelated equipment count.
    grouping = re.search(_GROUP, text, re.I)
    if grouping and re.search(r"\b(?:same|those|these|their|previous results?)\b", text[:grouping.start()], re.I):
        return True
    pointer = re.search(r"\b(?:those|them|their|they|these|of that|that (?:job|task|activity)|that(?= (?:in 2025|cost|take))|it|its)\b", text, re.I)
    if not pointer:
        return False
    # "If ACT-5A-100 starts late, does it ..." and "which tasks use
    # E-5101B and what permits do they ..." supply their own subject.
    before = text[:pointer.start()]
    return not re.search(
        r"\b(?:tasks?|activities|jobs?|crews?|permits?|requests?|[a-z]{1,2}-\d{4}[a-z]?)\b.*(?:\band\b|,)",
        before, re.I)


def require_selection(text: str, tag: str | None) -> None:
    """Only a known measure, operation, event and record can describe an earlier job."""
    # The caller already recognizes the ranking. Consume record identifiers
    # only when the same issued selection can apply them to every measure.
    text = re.sub(r"\b(?:act-2025-\d+|2025)\b", " ", text)
    if tag:
        text = re.sub(rf"\b{re.escape(tag.lower())}\b", " ", text)
    if set(re.findall(r"[\w$]+", text)) - _ROW_WORDS:
        raise InvalidRead


_PRESENT = {"do", "does", "is", "are", "will", "would", "should", "must", "needs", "require", "required"}
_PAST = {"did", "was", "were", "had", "has", "have"}
_POINTERS = {"those", "these", "that", "their", "them", "they", "it", "its"}


def _event_words(text: str) -> set[str]:
    text = standard_units(text)
    text = re.sub(r"\b(what|how|which)['’]s\b", r"\1 is", text.lower())
    return set(re.findall(r"[\w$]+", text))


def unclear_event(text: str, previous: Read | None) -> bool:
    """A request for current needs must name its event after a lookback."""
    if not previous or previous.source != "history":
        return False
    # "That turnaround" points back. "This turnaround" could be the
    # current selection or the event just discussed. Ask before pricing it.
    if (re.search(r"\bthis (?:turnaround|outage|event|shutdown|tar)\b", text, re.I)
            and not PRIOR_EVENT.search(text) and not CURRENT_RECORD.search(text)
            and _event_words(text) & _PAST and asks_for_amount(text.lower())):
        return True
    if implicit_estimate(text):
        return not CURRENT_RECORD.search(text)
    if case := scope_cost_case(text):
        # A job may have its own original plan. Only the current list
        # offers a budget comparison for an option called Original.
        words = _event_words(text)
        if case == "original" and "budget" in words and not words & {"plan", "scope", "list"}:
            return False
        return case in {"original", "this", "that"} and not words & {"option", "scenario"}
    words = _event_words(text)
    if words - _ROW_WORDS - _PRESENT - {"going", "forecast", "expect", "now", "expensive"}:
        return False
    if not words & _PRESENT or words & _PAST or PRIOR_EVENT.search(text):
        return False
    # "What is the planned cost for those jobs?" still names the old jobs.
    # "How much do we need for those?" asks for a new quantity.
    if (words & _POINTERS
            and not words & {"need", "needs", "require", "required", "will", "should", "would", "must"}):
        return False
    return bool(asks_for_amount(text.lower()) or words & {
        "many", "much", "plan", "estimate", "estimated", "planned", "expensive"})


def continues(text: str, previous: Read | None) -> bool:
    if not previous or previous.source != "history":
        return False
    words = _event_words(text)
    if words - _ROW_WORDS or unclear_event(text, previous):
        return False
    if (words & {"outage", "turnaround", "event"} and words & _PRESENT
            and not words & (_POINTERS | _PAST) and not PRIOR_EVENT.search(text)):
        return False
    if counts_records(text.lower()):
        return True
    # The same vocabulary qualifies a prior calculation with or without
    # the year. Keep a job noun or a grouping from changing its event.
    return bool(words & {
        "plan", "planned", "estimate", "estimated", "expected", "actual", "actuals", "actually",
        "cost", "costs", "hours", "hour", "hrs", "effort", "spend", "spent", "overspend", "overspent",
        "difference", "gap", "variance", "budget", "budgeted", "duration", "long", "overrun",
        "lowest", "highest", "largest", "smallest", "minimum", "maximum", "average", "mean",
    })


def asks_for_amount(text: str) -> bool:
    return bool(_COST.search(text) or _SPEND.search(text) or _HOURS.search(text))


def asks_labor_cost(text: str) -> bool:
    """Actuals include whole-job cost and labor hours. Labor charges are unavailable."""
    text = text.lower()
    if not re.search(r"\b(?:labou?r|effort|craft|personnel|staffing|manpower|wages?|payroll)\b", text):
        return False
    return bool(_COST.search(text) or _SPEND.search(text) and (
        not re.search(r"\b(?:hours?|hrs?)\b", text) or re.search(r"\bhow much\b", text)))


def asks_equipment_cost(text: str) -> bool:
    """Equipment identifies a tag or a grouping, never a charge code."""
    text = text.lower()
    if not (_COST.search(text) or _SPEND.search(text) or "how much" in text):
        return False
    text = re.sub(r"\bequipment (?=(?:[a-z]{1,2}-\d{4}[a-z]?|tags?|class(?:es)?|types?|jobs?)\b)", "", text)
    return bool(re.search(r"\bequipment\b", text))


def count_unit(text: str) -> str:
    """Identify the head noun of the quantity, before reading any predicates."""
    qty = re.search(r"\b(?:how many|number of|count)\s+", text)
    if not qty:
        return ""
    phrase = standard_units(text[qty.end():])
    # In "those hours" the demonstrative qualifies the unit. In
    # "those with extra hours" it stands for the selected records.
    unit = re.match(
        r"(?:of )?(?:(?:the|those|these|their|our) )?"
        r"(?:(?:total|actual|planned|estimated|labor|labour|craft|variance|extra|more|additional) )*"
        r"(hours?|hrs?|dollars?)\b", phrase)
    if unit:
        return "cost" if unit[1].startswith("dollar") else "hours"
    noun = re.search(r"\b(?:jobs?|tasks?|activities|rows?|records?|items?|them|those|these|overruns?|"
                     r"hours?|hrs?|costs?|dollars?|causes?|tags?|assets?|classes|kinds?|types?)\b", phrase)
    if noun and re.fullmatch(r"jobs?|tasks?|activities|rows?|records?|items?|them|those|these|overruns?", noun[0]):
        return "records"
    return ""


def counts_records(text: str) -> bool:
    return count_unit(text) == "records"


def extreme(text: str, rank: bool) -> str:
    """A named ranking selects records. A scalar extreme summarizes the selection."""
    low = re.search(r"\b(?:min(?:imum)?|lowest|smallest|least)\b", text)
    high = re.search(r"\b(?:max(?:imum)?|highest|largest|biggest|most)\b", text)
    if not low and not high:
        return ""
    if low and high or re.search(r"\b(?:average|avg|mean)\b", text):
        raise InvalidRead
    if not rank and re.search(
            r"\b(?:what|which|show|find|list) (?:me )?(?:the )?(?:2025 )?(?:job|task|activity)\b|"
            r"\b(?:job|task|activity) (?:had|has|with)\b", text):
        return "row"
    if rank or re.search(r"\b(?:which|list|rank)\b", text):
        return ""
    return "min" if low else "max"


def quantities(text: str, prior: Plan | None) -> tuple[str, list[str]]:
    """Return selection wording and the issued columns to compare, keeping units separate."""
    if re.search(r"\b(?:2028|current|wr-5a-|act-5a-|requests?|tickets?|notifications?|work ?list|"
                 r"contractors?|mandatory|crews?|overtime|"
                 r"invoices?|gross|weekly|billed|forecast|percentage|percent|rate)\b|%", text):
        raise InvalidRead
    previous = prior.subject if prior else None
    prior_unit = previous.measure.partition("_")[2] if previous else ""
    hours = _HOURS.search(text)
    money = _COST.search(text)
    spending = _SPEND.search(text)
    if hours and money or asks_labor_cost(text):
        raise InvalidRead
    # "Hours spent" is labor. A bare "how many did we spend?" needs its antecedent.
    unit = "hours" if hours else "cost" if money else prior_unit
    if spending and not hours and not (prior_unit and "how many" in text):
        unit = "cost"
    planned, actual = _PLAN.search(text), _ACTUAL.search(text)
    comparison = _COMPARE.search(text)
    delta = _DELTA.search(text)
    pair = planned and actual and _PAIR.search(text)
    if prior and re.fullmatch(r"(?:and )?(?:(?:what|how) about )?(?:costs?|hours?)(?: instead)?[.?!]?", text):
        # When just the unit changes, preserve all sides of a comparison.
        bases = [r.measure.partition("_")[0] for r in prior.reads]
        if (len(set(bases)) == len(bases) and all(b in {"planned", "actual", "variance", "balance"} for b in bases)
                and all(r.source == "history" and r.where == previous.where for r in prior.reads)):
            return text, [f"{b}_{unit}" for b in bases]
    # Subtraction is directional. Both operands must specify a basis.
    # Preserve the shared unit and use a single signed statistic.
    if minus := re.search(r"\b(?:minus|less(?= (?:the |our )?(?:plan(?:ned)?|estimate[ds]?|actuals?)\b))\b", text):
        if not unit or not planned or not actual or delta or len(re.findall(
                r"\b(?:minus|less)\b", text)) != 1:
            raise InvalidRead
        if planned.start() < minus.start() < actual.start():
            basis = "balance"
        elif actual.start() < minus.start() < planned.start():
            basis = "variance"
        else:
            raise InvalidRead
        return text[:minus.start()] + "difference" + text[minus.end():], [f"{basis}_{unit}"]
    if not unit:
        if any((planned, actual, comparison, delta)) or "how much" in text:
            raise InvalidRead
        return text, [""]
    if comparison and re.search(r"\b(?:which|list|how many (?!hours?|more hours?|extra hours?))\b", text):
        # "Which of them were below plan?" requires a row predicate, not
        # the signed sum of every row. Only overrun membership is issued here.
        raise InvalidRead
    if comparison or pair:
        # Remove the verbal comparison before checking for numerical bounds.
        # Leave all numbers and unrelated predicates intact.
        bases = ["planned", "actual"]
        if comparison:
            bases.insert(0, "variance")
        elif delta:
            bases.append("variance")
        return _COMPARE.sub("variance", text), [f"{b}_{unit}" for b in bases]
    if planned and actual:
        raise InvalidRead
    if delta:
        basis = "variance"
    elif planned:
        basis = "planned"
    else:
        basis = "actual"
    return text, [f"{basis}_{unit}"]


def overrun_filter(text: str, measure: str) -> str:
    """A job with an overrun is a subset. A net event variance includes all jobs."""
    if not _OVER.search(text):
        return ""
    if not (extreme(text, False) or re.search(
            r"\b(?:jobs?|tasks?|activities|which|list|show|how many (?!hours?))\b", text)):
        return ""
    unit = measure.partition("_")[2]
    if not unit:
        raise InvalidRead
    return f"variance_{unit}>0"


def totals(text: str, prior: Read | None) -> bool:
    """A request for labor or cost can use a noun or a verb. Counts still count rows."""
    unit = count_unit(text)
    if unit:
        return unit != "records"
    return bool(
        re.search(r"^what (?:was|were|is|are|did)\b|^how (?:much|far)\b|^did we\b", text)
        or (prior and refers_to_history(text, prior)
            and (prior.op == "sum" or prior._explicit_rank)
            and not re.search(r"\b(?:which|list|show|how many (?:of|jobs|tasks|activities|rows)|count)\b", text))
    )
