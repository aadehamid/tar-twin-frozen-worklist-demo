"""Resolve a named record or a priced scope option before applying conversation context."""
from __future__ import annotations

import re

from twin.planning_quantities import SHIFT_POINT

CURRENT_RECORD = re.compile(r"\b(?:act-5a-\d+|wr-5a-\d+|2028|current)\b", re.I)
PAST_JOB = re.compile(r"\bact-2025-\d+\b", re.I)

# Match the whole equipment reference, including the two-word names people
# use for an issued class. "This shift" and "this job" are different subjects.
_ASSET_KINDS = {
    "exchanger": r"(?:heat[\s-]+)?exchanger|hx",
    "vessel": r"(?:pressure[\s-]+)?vessel",
    "air_cooler": r"air[\s-]+cooler|fin[\s-]+fan",
    "heater": r"(?:(?:charge|fired)[\s-]+)?heater",
    "pump": r"pump", "reactor": r"reactor", "compressor": r"compressor",
    "column": r"column", "filter": r"filter", "turbine": r"turbine",
}
# Several vessels share a class. Their descriptions distinguish a drum
# from a separator. Check these words against the issued row as well.
_DESCRIPTION = r"(?:(?:knockout|surge|overhead)\s+)?drum|separator|scrubber|stripper|condenser|cooler"
_CLASS_NAMES = "|".join(_ASSET_KINDS.values())
_ASSET = rf"(?:(?:piece\s+of\s+)?equipment|asset|unit\s+tag|tag|{_CLASS_NAMES}|{_DESCRIPTION})"
SELECTED_TAG = re.compile(
    rf"\b(?:the\s+)?(?:(?:this(?:\s+selected)?|current|selected|displayed|on[\s-]+screen)\s+({_ASSET})"
    rf"(?:\s+on\s+(?:the\s+)?screen|\s+shown\s+here)?|({_ASSET})\s+(?:on\s+(?:the\s+)?screen|shown\s+here|displayed))\b", re.I)

TABLE_LIMIT = "Name the table field or repeat the condition to apply. For equipment, use its tag."
EQUIPMENT_LIMIT = "A planning record cannot confirm equipment readiness. Ask about the work pack or its blockers."


INSTRUMENT = r"(?:TT|PT|FT|FI|AT|AI)-\d{4}[A-Z]?"
_OBSERVATION = re.compile(
    rf"\b(?:{INSTRUMENT}|iow|excursions?|telemetry|signals?|instruments?|streams?|operating (?:conditions?|limits?|windows?))\b", re.I)
_EVENT = re.compile(r"\b(?:excursions?|events?|exceedances?|breaches?|violations?|incidents?)\b", re.I)
_OBSERVATION_LIMIT = ("PPC gives cumulative hours per signal and its latest status. "
                      "It cannot count separate excursions, time one event or assign hours to a severity.")


_SIZE = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"
_DIRECTION = r"(?:top|bottom|first|highest|lowest|largest|smallest|most|fewest|least|biggest|maximum|minimum)"
_ORDERED_SET = re.compile(rf"(?<!at )\b(?:{_DIRECTION} {_SIZE}|{_SIZE} {_DIRECTION}\b)")
_EXTREMA = re.compile(rf"(?<!at )\b{_DIRECTION}\b")
_PART_OF = re.compile(
    r"(?:^|\b(?:which|what|how many|any|each|one|1) "
    r"(?:(?:(?:work )?requests?|jobs?|tasks?|activit(?:y|ies)|one|1) )?)"
    r"(?:of|out of|among|from|in|within) (?:the |those |these )?$")
_MEMBERS = re.compile(
    rf"\b{_SIZE} (?:(?:work )?requests?|jobs?|tasks?|activit(?:y|ies)|tickets?|notifications?|submissions?|areas?|zones?)\b")


def _nested_order(clause: str) -> bool:
    # A measure before an ordered list can be a display value, but an
    # independent extreme on either side needs another selection.
    if rank := _ORDERED_SET.search(clause):
        before, after = clause[:rank.start()], clause[rank.end():]
        if _PART_OF.search(before) or _EXTREMA.search(before):
            return True
        if other := _EXTREMA.search(after):
            # A repeated direction can name the one sorting field in
            # “top three most expensive jobs” or “top three jobs with
            # the most hours”. Once a field is named it cannot change.
            same = ((rank[0].startswith("top ") and other[0] in {"most", "highest", "largest", "biggest"})
                    or (rank[0].startswith("bottom ") and other[0] in {"fewest", "lowest", "least", "smallest"}))
            return not same or bool(re.search(
                r"\b(?:by|hours?|costs?|prices?|float|effort|score|dollars?|expensive)\b", after[:other.start()])
                or _EXTREMA.search(after, other.end()))
        return False
    ref = _MEMBERS.search(clause)
    if not ref:
        return False
    before, after = clause[:ref.start()], clause[ref.end():].strip()
    if len(_EXTREMA.findall(clause)) > 1:
        return True
    if not (_PART_OF.search(before) or re.search(r"\b(?:those|these) $", before)):
        return False
    # A previous result is the subject only when the predicate follows
    # directly. A modifier can be separated from the noun by any number
    # of words. Do not match the previous selection just by its size.
    if not (_EXTREMA.search(after) or re.search(r"\bby\b", after)):
        return False
    return not re.match(r"^(?:,|(?:(?:in|outside) (?:area )?510-[a-z] )?"
                        r"(?:costs?|needs?|requires?|have|has|are|is|do|does)\b)", after)


# Identify new commands before punctuation can be discarded as filler.
# A comma after a leading area or filter is still part of that command.
_COMMAND = r"(?:how many|how much|what|which|count|sum|list|show|rank|group|give|find|break|split|compare)"
_INTRO = re.compile(rf"\b(?:(?:please|also|now|(?:can|could|would) you|tell me|show me|give me)[, ]+)+(?={_COMMAND}\b)")
_NEXT_COMMAND = re.compile(rf"(?:[;:.!?；\r\n\u2028\u2029]+|\s+[–—/]\s+)\s*(?:(?:and(?: then)?|then)\s+)?(?={_COMMAND}\b)")
_COMMAND_BREAK = re.compile(rf"(?:,?\s+(?:and(?: then)?|then)|,)\s+(?={_COMMAND}\b)")


SCOPE_START = r"(?:in|for|on|within|outside|during|among|from|of|at) "
_CAPTION_END = re.compile(rf"(?:,\s*(?={_COMMAND}\b)|{_NEXT_COMMAND.pattern})")
_AREA_CAPTION = re.compile(r"(?:(?:area|zone) )?510-[a-z]")
_WORK_CAPTION = re.compile(r"\b(?:jobs?|requests?|tickets?|notifications?|work list)\b")


def question_boundaries(text: str) -> str:
    """Separate a leading scope before looking for commands in the remaining text."""
    # Resolve line breaks before normalizing spaces. "Please" and
    # "could you" introduce commands, not extra selection criteria.
    # A noun can introduce a second command, e.g. “tell me the
    # number that are mandatory”. Recognize it before stripping the
    # introduction so it cannot become a filter on the first request.
    text = re.sub(r"[ \t]+", " ", text)
    count = r"\b(?:what(?: is|['’]s) )?(?:the )?(?:number|count) "
    text = re.sub(count + r"(?:that|which|who) (?=(?:are|is|were|was|have|has|had|need|needs|require|requires|"
                  r"cost|costs|exceed|exceeds|use|uses)\b)", "how many ", text)
    text = re.sub(count + r"of (?=(?:(?:those|these|them)\b|"
                  r"(?:(?:mandatory|optional|high[- ]risk|active|critical) )*"
                  r"(?:jobs|(?:work )?(?:requests|notifications)|tickets|submissions|activities|tasks)\b))",
                  "count ", text)
    text = _INTRO.sub("", text)
    text = re.sub(r"\bcount (?=how many\b)", "", text)
    boundary = _CAPTION_END.search(text)
    if not boundary:
        return " ".join(text.split())
    # "Which" in a relative clause and "list" in "work list" do
    # not turn a leading qualifier into an independent question.
    prefix = text[:boundary.start()].strip()
    clause = re.sub(r"\bwhich (?=(?:are|have|require|need|do)\b)|\bwork list\b", "", prefix)
    caption = ""
    if not re.search(rf"\b{_COMMAND}\b|[,;:.!?；–—/]", clause):
        if _AREA_CAPTION.fullmatch(prefix):
            prefix = "in " + prefix
        elif _WORK_CAPTION.search(prefix) and not re.match(SCOPE_START, prefix):
            prefix = "for " + prefix
        if SHIFT_POINT.match(prefix) or re.match(SCOPE_START, prefix):
            caption = prefix + ", "
            text = text[boundary.end():]
    # A comma here follows a command, not its heading.
    text = re.sub(rf",\s*(?={_COMMAND}\b)", " and ", text)
    return caption + " ".join(_NEXT_COMMAND.sub(" then ", text).split())


LIST_LIMIT = ("Ask the first question on its own. Then use “of those” to narrow that result "
              "or name the original list to use it again.")


def nested_rank_limit(text: str) -> str:
    """Disambiguate nested selections before either route chooses any rows."""
    text = question_boundaries(text.lower())
    # A second “those” can refer to the original selection or the
    # result of the preceding question. Only parallel totals and
    # extremes can be compared after proving they use the same rows.
    command = _COMMAND
    reference = re.compile(r"\b(?:those|these|them|their|they|the " + _SIZE + r" (?:jobs|requests|activities|tasks))\b")
    first = ""
    for boundary in _COMMAND_BREAK.finditer(text):
        left, right = text[:boundary.start()], text[boundary.end():]
        if not re.search(rf"\b{command}\b", left):
            continue
        first = first or left
        pair = _COMMAND_BREAK.split(right, maxsplit=1)[0]
        # Both routes can recognize an explicit rank or a choice
        # between rows before reading the data. A measure word in an
        # ordering, such as "highest total cost", says nothing about
        # membership. Leave other implicit references to the read plan.
        selects = (_ORDERED_SET.search(first) or _EXTREMA.search(first)
                   or re.search(r"\b(?:which|rank|list)\b", first))
        if not (selects and reference.search(first) or reference.search(left) and reference.search(pair)):
            continue
        if "then" not in boundary[0] and (
                _EXTREMA.search(left) and _EXTREMA.search(pair)
                or all(re.search(r"\btotal\b", part) and not re.search(r"\b(?:how many|count)\b", part)
                       for part in (left, pair))):
            continue
        return LIST_LIMIT
    for clause in re.split(r"\s+(?:and|then) (?=which |what |how many |show |list |rank )", text):
        if _nested_order(clause):
            noun = "activities" if re.search(r"\b(?:activit(?:y|ies)|tasks?)\b", clause) else "jobs"
            if noun == "activities" and re.search(r"\btop \w+ (?:activities|tasks) with the (?:least|lowest) float\b", clause):
                return ("Choose the direction first. For the least float, ask for the bottom activities by float "
                        "and specify how many you want. Then ask about those activities.")
            return (f"Ask for the ranked list first. Then use “those {noun}” to ask about that list. "
                    "This keeps the comparison within the rows you chose.")
    return ""


SCAFFOLD_USE = re.compile(
    r"\b(?:that )?(?:use|uses|using|need|needs|needing|require|requires|requiring|with) (?:a |the )?(?:shared )?"
    r"scaffold(?:s|ing)?\b(?! (?:setup )?(?:costs?|prices?|charges?|hours?)\b)", re.I)


def scaffold_job_cost(text: str) -> str:
    """In 'what do jobs needing scaffolding cost?', cost is the verb, not a setup charge."""
    if re.fullmatch(r"(?:what|how much) do (?:the )?(?:jobs|(?:work )?requests) "
                    r"(?:(?:that )?(?:use|require|need)|using|requiring|needing|with) (?:a )?(?:shared )?scaffold(?:s|ing)? cost[?.!]*",
                    text, re.I):
        return "what is the total direct cost of jobs that require scaffolding?"
    return text


def job_measure_limit(text: str, *, following_jobs=False) -> str:
    """Do not substitute direct estimates for components, craft hours or setup charges."""
    text = scaffold_job_cost(text).lower()
    jobs = re.search(r"\b(?:jobs?|requests?|tickets?|notifications?|submissions?|mandatory|optional)\b", text)
    if not (jobs or following_jobs and re.search(r"\b(?:these|their|those|them|they|that|it|its)\b", text)):
        return ""
    price = re.search(r"\b(?:costs?|prices?|dollars?|spend|how much|charges?|fees?)\b", text)
    if price and re.search(r"\b(?:costs?|hours?) and (?:direct |estimated |labor )?(?:costs?|hours?)\b", text):
        return ("Ask for job hours and direct cost separately. Use “those jobs” to keep the same selection.")
    if price and re.search(r"\b(?:materials?|parts?|rental|tools?|freight)\b", text):
        return ("PPC gives the direct estimate for each job. There is no separate charge for that component.")
    # Strip the membership relation only. A remaining reference to a
    # scaffold names a second measure, independent of the job total.
    remainder = SCAFFOLD_USE.sub(" ", text)
    setup = re.search(r"\bscaffold(?:s|ing)?\b", remainder)
    shared = re.search(r"\bshared (?:setup )?(?:costs?|prices?|charges?|fees?|hours?)\b", remainder)
    if not (setup or shared and "scaffold" in text):
        return ""
    if price:
        return ("PPC prices each scaffold once. It gives no share of that charge for individual jobs. "
                "Ask for scaffold cost by area or the direct cost of jobs that need scaffolding.")
    if re.search(r"\b(?:hours?|hrs?|effort)\b", text):
        return ("Which hours do you mean? Ask for shared scaffold hours by area, "
                "scaffolder hours on those jobs or direct hours across all crafts.")
    return ""


def job_duration_limit(text: str) -> str:
    """The work list gives effort. Only scheduled activities carry execution dates."""
    if (re.search(r"\b(?:jobs?|(?:work )?requests?|tickets?|notifications?|submissions?)\b", text, re.I)
            and re.search(r"\b(?:longest|shortest|elapsed duration)\b", text, re.I)):
        return ("Work requests give estimated labor hours. Elapsed duration depends on the schedule and crew size. "
                "Ask which jobs need the most or fewest hours.")
    return ""


def labor_price_limit(text: str) -> str:
    """Whole-job prices cannot be allocated to labor without a separate estimate."""
    # In “cost of the jobs with the most labor hours” the word labor
    # specifies a measure of effort. It does not qualify the price.
    request = re.sub(r"\b(?:labou?r|craft|personnel|manpower)[ -](?:hours?|hrs?|effort)\b", "hours", text.lower())
    if (re.search(r"\b(?:labou?r|craft|personnel|manpower|wages?|payroll)\b", request)
            and re.search(r"\b(?:costs?|prices?|dollars?|spend|spent|charges?)\b", request)):
        return ("This view gives labor hours and direct estimates without a separate labor charge. "
                "Ask for direct cost or labor hours by area.")
    return ""


def event_subject(text: str) -> bool:
    return bool(_EVENT.search(text) and not re.search(r"\b(?:signals?|instruments?|hours?|hrs?)\b", text, re.I))


def excursion_presence(text: str) -> str:
    """Existence follows from positive time. The number of separate events does not."""
    return re.sub(r"\b(?:at least (?:one|1)|(?:one|1) or more) (?=(?:recorded )?(?:iow )?excursions?\b(?! (?:hours?|hrs?)\b))",
                  "any ", text, flags=re.I)


def repeats_signal_count(text: str) -> bool:
    """Allow a plain recount only. The answer must repeat the event limitation."""
    return bool(re.fullmatch(r"(?:how many (?:of )?|count )(?:those|these|them)[?.!]*", text.strip(), re.I))


def observation_limit(text: str, *, follow=False, previous_events=False, previous_status=False) -> str:
    """Check what the issued observations can establish before either answer route."""
    if _OBSERVATION.search(text) or follow:
        text = excursion_presence(text)
        if (follow or re.search(r"\b(?:signals?|streams?|instruments?)\b", text, re.I)) and re.search(
                r"\bevents?\b", text, re.I):
            return (_OBSERVATION_LIMIT + " Ask how many signals recorded an excursion.")
        if previous_events and not repeats_signal_count(text):
            return _OBSERVATION_LIMIT
        tier = re.search(r"\b(?:critical|standard|informational|severity|tier)\b", text, re.I)
        time = re.search(r"\b(?:hours?|hrs?|duration|time|long|longest|shortest|minutes?|days?)\b", text, re.I)
        events = _EVENT.search(text)
        count = re.search(r"\b(?:how many|number of|counts?|frequency|how often|times)\b", text, re.I)
        rank = re.search(r"\b(?:most|fewest|least|highest|lowest|largest|smallest|more|fewer|top|bottom)\b", text, re.I)
        individual = re.search(
            r"\b(?:longest|shortest|average|single|individual|duration of (?:an?|the)) "
            r"(?:(?:iow|recorded|continuous|single) )*(?:excursions?|events?)\b(?! (?:hours?|hrs?)\b)", text, re.I)
        if (re.search(r"\b(?:readings?|values?)\b", text, re.I)
                and (rank or re.search(r"\b(?:minimum|maximum|average|mean|avg|total|sum|min|max)\b", text, re.I))):
            return ("PPC gives the latest reading and its unit for each signal. "
                    "It cannot establish a past extreme or compare readings in different units.")
        # Authorize a count at a severity only for identified streams.
        # An unknown counted noun must not silently become a stream count.
        streams = re.search(
            r"\b(?:how many|number of|counts?|most|fewest|least) (?:of )?"
            r"(?:(?:the|those|all|these|current|critical|standard|informational|iow|operating) )*"
            r"(?:signals?|instruments?|streams?)\b", text, re.I)
        if events and not time:
            # Even if "per signal" is specified, the quantity being
            # counted may be events. A status is a property of a signal.
            stream_subject = re.search(r"\b(?:signals?|instruments?|streams?)\b", text[:events.start()], re.I)
            if (not stream_subject and re.search(r"\b(?:by|per|across|each|every|grouped|breakdown)\b", text, re.I)
                    or re.search(r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|multiple|several) "
                                 r"(?:(?:recorded|iow|critical|standard) )*(?:excursions?|events?)\b", text, re.I)):
                return _OBSERVATION_LIMIT
        counted_streams = streams or follow and re.search(
            r"\bhow many (?:of )?(?:critical )?(?:ones|them|those|these)\b", text, re.I)
        if (individual or re.search(r"\b(?:how often|how many times|frequency|times critical)\b", text, re.I)
                or previous_status and time
                or tier and (time or re.search(r"\bhow much\b", text, re.I)
                             or (count or rank) and (events or not counted_streams))
                or events and rank and not time):
            return _OBSERVATION_LIMIT

    if (re.search(rf"\b(?:{_CLASS_NAMES}|{_DESCRIPTION})s\b", text, re.I)
            and re.search(r"\b(?:iow|excursions?|discovery|signals?|operating (?:conditions?|limits?|windows?))\b",
                          text, re.I)):
        return "Name one equipment tag to check its records. This view cannot filter the unit by equipment class."
    if re.search(r"\bactive (?:filter|column)\b", text, re.I):
        return TABLE_LIMIT
    norm = re.sub(r"\s+", " ", text)
    for ref in SELECTED_TAG.finditer(norm):
        left, right = norm[:ref.start()], norm[ref.end():]
        if re.match(r" (?:ready|blocked|safe|cleared)\b", right, re.I):
            return EQUIPMENT_LIMIT
        if (ref[1] or ref[2]).lower() not in {"column", "filter"}:
            continue
        if (re.search(r"\bcurrent\b", ref[0], re.I)
                or re.search(r"\b(?:in|keep|apply|retain|using|group by|sort by|what does) $", left, re.I)
                or re.match(r" (?:in (?:the|this) table|show|mean|represent)\b", right, re.I)):
            return TABLE_LIMIT
        # Only a clear asset reference can select a filter or column.
        if not (re.search(r"\b(?:for|on|about|of|to|at) $", left, re.I)
                or re.match(r"['’]s\b", right)
                or re.search(r"\b(?:equipment|asset|tag|on[\s-]+(?:the )?screen|shown here)\b", norm, re.I)):
            return TABLE_LIMIT
    return ""


SELECTED_REQUEST = re.compile(
    r"\b(?:this|(?:the )?(?:selected|displayed|current)) (?:job(?! pack)|(?:work )?request)\b", re.I)


def request_lookup(text: str) -> bool:
    """Only a direct record question can borrow the displayed work request."""
    generic, count = SELECTED_REQUEST.subn("@", text)
    return count == 1 and bool(re.fullmatch(
        r"(?:please )?(?:(?:show(?: me)?|tell me about|what is) @|is @ mandatory|what does @ cost|"
        r"(?:show(?: me)?|what is) (?:the )?(?:direct )?(?:cost|hours) (?:of|for) @)[?.!]*", generic, re.I))


def outside_unit(text: str) -> bool:
    """Only Unit 5A is issued. A second unit cannot share its totals."""
    return bool(re.search(
        r"\b(?:other|another|different|both|all|across) units?\b|\bunit[ -]*#?\s*(?!5a\b)\d+\w*\b", text, re.I))


def asset_mismatch(text: str, selected: dict | None) -> bool:
    """A recognized equipment noun must agree with the same PPC record as its tag."""
    norm_text = re.sub(r"\s+", " ", text).strip()
    norm_desc = re.sub(r"\s+", " ", selected.get("description", "")).strip() if selected else ""
    for match in SELECTED_TAG.finditer(norm_text):
        name = re.sub(r"\s+", " ", match[1] or match[2]).strip()
        if not selected or any(
                k != selected["equipment_class"] and re.fullmatch(pattern, name, re.I)
                for k, pattern in _ASSET_KINDS.items()):
            return True
        if re.fullmatch(_DESCRIPTION, name, re.I) and not re.search(
                rf"\b{re.escape(name)}\b", norm_desc, re.I):
            return True
    return False


def unresolved_asset(text: str, *, tag: str | None = None, selected_tag: str | None = None) -> bool:
    """Only asset readers require an equipment pointer to be resolved."""
    text = re.sub(r"\s+", " ", text)
    if SELECTED_TAG.search(text):
        if not tag or tag != selected_tag:
            return True
    rest = SELECTED_TAG.sub(" ", text)
    rest = SELECTED_SHEET.sub(" ", rest)
    rest = SELECTED_ENVELOPE.sub(" ", rest)
    if re.search(rf"\b(?:{_DESCRIPTION}|{_CLASS_NAMES})s?\b", rest, re.I):
        return True
    return bool(re.search(
        r"\b(?:for|of|on|about|with|at|in|and)\s+(?:the\s+)?current\s+"
        r"(?!(?:operating|signals?|discovery|risk|iow|readings?|conditions?|status|value|shift|unit|year)\b)\w+"
        r"|\b(?:this|selected|displayed|on[\s-]+screen)\s+"
        r"(?!(?:shift|turnaround|event|year|month|week|cycle|outage|plan|option|unit)\b)\w+"
        r"|\b(?:shown\s+here|in\s+view|on\s+(?:the\s+)?screen|i\s+selected|selected|displayed)\b", rest, re.I))


# "That task" carries the subject into another shift. "The task on
# shift 24" supplies a selection. Leave verbs and elapsed amounts for
# the timing and delay readers to interpret in their own clauses.
_ACTIVITY = r"(?:activity|task|job)\b(?! (?:act-|wr-))"
ACTIVITY_NOUN = (rf"(?:(?:(?:this|that)(?: same)?|(?:the )?same) {_ACTIVITY}|the {_ACTIVITY}"
                 r"(?! (?:on|in|at|with|that|which|where|for shift|scheduled (?:on|for) shift)\b))")
ACTIVITY_SUBJECT = rf"(?:(?:the )?(?:(?:task|activity|job) )?act-5a-\d+|it|{ACTIVITY_NOUN})"
_ARGUMENT = re.compile(rf"\b(?:{ACTIVITY_NOUN}|it|its)\b")


def shift_task_limit(text: str, *, prior_crew=False) -> str:
    """A named shift alone cannot identify the task or crew within it."""
    words = text.lower()
    if (prior_crew or SHIFT_POINT.search(words)) and re.search(
            r"\bboth\s+(?:of\s+)?(?:the\s+)?(?:trades?|crafts?|areas?|zones?)\b", words):
        return ("Which two do you mean? Ask about one named trade or area at a time, "
                "or say “all trades” or “all areas” for the full selection.")
    if ((prior_crew or SHIFT_POINT.search(words)) and not re.search(r"\bact-5a-\d+\b", words)
            and re.search(r"\b(?:hours?|hrs?|people|workers?|persons?|staff|headcount|how many)\b", words)
            and re.search(r"\b(?:this|that|the|a|an|same|selected) (?:same |selected )?(?:task|activity|crew)\b"
                          r"(?! (?:hours?|hrs?)\b)", words)):
        return ("Which task do you mean? Include its activity ID, "
                "or ask for the total across all activities on the shift.")
    return ""


def activity_argument(text: str) -> re.Match | None:
    """Only a schedule verb or noun can make a pronoun the activity in this clause."""
    for ref in _ARGUMENT.finditer(text):
        if ref[0] not in {"it", "its"}:
            # A reduced relative describes a population ("the task
            # working on shift 26"). A verb such as "need" or "have"
            # instead joins the known subject to the numbered shift.
            if (ref[0].startswith("the ") and "same" not in ref[0]
                    and re.match(r" (?:working|scheduled|active|running|planned|assigned|underway)\b", text[ref.end():])):
                continue
            return ref
        if (re.search(r"\bcrews? (?:does|will) $", text[:ref.start()]) and re.match(r" have\b", text[ref.end():])):
            return ref
        if (re.search(r"\b(?:for|to|of|on|cover(?:s|ing)?|delay|postpone|push back|move|after|before) $",
                      text[:ref.start()])
                or re.match(r" (?:start\w*|finish\w*|slips?|move\w*|run\w*|is delayed|depends?|needs?|"
                            r"requires?|crews?|assignments?|permits?|dependenc(?:y|ies)|predecessors?|successors?|float)\b", text[ref.end():])):
            return ref
    return None


def roster_subject(text: str) -> str:
    """A question about the named shift's rotation is a request for an output field."""
    if re.search(r"\b(?:crews?|teams?|roster|who)\b.*\bshift\s*#?\s*\d+", text, re.I):
        return re.sub(r",? and is (?:it|that) (?:a |the )?(?:day|night) shift[?.!]*$", "", text, flags=re.I)
    return text


OPTIONS = {"original": "Original", "hold": "Leave space open", "refill": "Refill to budget",
           "protect": "Keep review items", "mandatory": "Mandatory only"}
_ALIASES = {label.lower(): key for key, label in OPTIONS.items()} | {
    "hold": "hold", "refill": "refill", "protect": "protect", "mandatory": "mandatory",
    "selected": "selected", "current": "selected", "this": "this", "that": "that",
}
_CASE = re.compile(r"\b(?:the )?(" + "|".join(_ALIASES) + r")(?: (?:scope )?(?:option|plan|scenario|trial|list)| scope)?\b")
_RELATION = r"(?:over|under|above|below|within|on) (?:the |our |its )?budget"
_QUESTION = re.compile(
    rf"(?:(?:how (?:much|far) )?{_RELATION} (?:is|was) @|"
    rf"(?:is|was) @ {_RELATION}(?: and (?:if so )?by how much)?|"
    rf"(?:how (?:much|far) )?(?:are we {_RELATION}|{_RELATION} are we) (?:for|with|in|on) @|"
    r"(?:how much|what) (?:does|did|would) @ cost|how much is @|"
    r"(?:does|did|would|will) @ exceed (?:the |our |its )?budget(?: and (?:if so )?by how much)?|"
    r"how much (?:of )?(?:the |its )?budget (?:does|did|will) @ have left|"
    r"what (?:is|was) (?:the )?(?:total )?(?:estimate|estimated cost|cost|price|budget headroom) (?:for|of) @|"
    r"how much (?:budget|headroom) (?:is left|remains|is available) (?:for|with|in) @)")


_MARGIN = re.compile(
    rf"(?:how (?:much|far) {_RELATION} are we|are we {_RELATION}|how far off budget are we|"
    r"what does (?:it|that|this) leave in (?:the|our) budget|"
    r"how much remains (?:in|of|from) (?:the|our) budget|"
    r"(?:how much (?:of )?(?:(?:the|our) )?budget|how much (?:budget )?headroom) "
    r"(?:(?:is )?(?:left|available|remaining)|remains|do we have(?: left)?)|"
    r"(?:how much is|what is) (?:left|available|remaining) (?:in|of|from) (?:the|our) budget|"
    r"(?:what is|show(?: me)?|give me) (?:(?:the|our) )?"
    r"(?:(?:remaining|available|unused) )?(?:budget(?: (?:gap|headroom|balance|remaining|left))?|"
    r"(?:gap|balance|margin) (?:to|against|of|in) (?:(?:the|our) )?budget))")


def implicit_budget(text: str) -> bool:
    """An unqualified budget question uses one prior case or the selected plan."""
    request = re.sub(r"^(?:(?:can|could|would) you )?(?:please )?", "", _clean(text))
    request = re.sub(r"\bnew budget\b", "budget", request)
    return bool(_MARGIN.fullmatch(re.sub(r"^what['’]s\b", "what is", request)))


def unknown_margin(text: str) -> bool:
    """Do not price an unrecognized subset using the whole panel's margin."""
    return bool(re.search(r"\b(?:budget|money|dollars?)\b", text, re.I)
                and re.search(r"\b(?:remaining|left|remains|balance|gap|headroom|available|unused)\b", text, re.I)
                and not (scope_cost_case(text) or prior_price(text)))


_REPAIRS = r"(?:which|what|how many|list|show|count) (?:of )?(?:the )?(?:open )?(?:temporary )?repairs?(?: jobs?)?"
_OMITTED = re.compile(
    rf"(?:{_REPAIRS} (?:does|did|will|would) @ (?:omit|miss|exclude|leave out|leave open|leave uncovered|skip)|"
    rf"{_REPAIRS} (?:are |were |remain |would be )?(?:omitted|excluded|missing|left out|uncovered|outside)"
    r"(?: by| from| of| under| in| for)? @|"
    r"what (?:open )?(?:temporary )?repairs? (?:does|would) @ fail to cover)")


def _clean(text: str) -> str:
    text = " ".join(text.lower().split()).rstrip(".?!").replace("mandatory-only", "mandatory only")
    return re.sub(r",(?= (?:and|if so|by how much)\b)", "", text)


_CUT_SUBJECT = re.compile(
    rf"(?:{_REPAIRS}|(?:which|what|how many|list|show|count) (?:of )?(?:the )?mandatory "
    r"(?:jobs?|(?:work )?requests?|items?|work)) ")
_CUT = re.compile(
    r"(?:(?:did|does|would|will) (?:we|@) (?:remove|drop|cut|exclude)|"
    r"(?:(?:are|were|did we|have we|will be) )?(?:removed?|dropped|drop|cut|excluded)"
    r"(?: (?:by|under|from|in|for) @)?)")


def scope_cut_case(text: str) -> str | None:
    """A cut needs a complete comparison against Original, including any named option."""
    text = _clean(text)
    if not (subject := _CUT_SUBJECT.match(text)):
        return None
    clause = text[subject.end():]
    if _CUT.fullmatch(clause):
        return "this"
    if _CUT.fullmatch(re.sub(r"\bit\b", "@", clause)):
        return "that"
    case = _CASE.search(clause)
    if case and _CUT.fullmatch(clause[:case.start()] + "@" + clause[case.end():]):
        return _ALIASES[case[1]]
    return None


def scope_repair_case(text: str) -> str | None:
    """Omissions from an option include open repairs missing from Original itself."""
    text = _clean(text)
    text = re.sub(r"\bout of (?:the )?scope\b", "outside the scope", text)
    # With no case name, the most recently priced list is the scope.
    # Keep explicit “selected” and “current” references on the panel.
    subject = re.sub(r"\b(?:the )?(?:scope|plan|option|scenario|list)$", "@", text)
    if _OMITTED.fullmatch(subject):
        return "this"
    if _OMITTED.fullmatch(text + " @"):
        return "this"
    if _OMITTED.fullmatch(re.sub(r"\bit\b", "@", text)):
        return "that"
    match = _CASE.search(text)
    if match and _OMITTED.fullmatch(text[:match.start()] + "@" + text[match.end():]):
        return _ALIASES[match[1]]
    return None


def targeted_repairs(text: str) -> bool:
    """Unsupported option filters cannot fall through to the whole repair register."""
    text = _clean(text)
    return bool(re.search(r"\brepairs?\b", text) and (
        scope_repair_case(text) or re.search(
            r"\b(?:option|scenario|plan|scope(?! options\b)|keep review items|leave space open|refill to budget|mandatory only|"
            r"omits?|omitted|uncovered|miss(?:ed|es)?|missing from|left out|leave out)\b", text)))


def actual_spend(text: str) -> bool:
    """An estimate cannot answer an actual payment or expense question."""
    text = _clean(text)
    if (re.search(r"\b(?:time|longest|hours?|minutes?|days?|shifts?)\b", text)
            and not re.search(r"\b(?:costs?|dollars?|money|budget|option|scenario|plan|how much)\b|\$", text)):
        return False
    # In “What has this event cost?” cost is a verb. Present and
    # future estimates cannot establish an incurred charge.
    if re.search(r"\b(?:what|how much) (?:has|have|had) (?:it|this|that|these|they|we|"
                 r"(?:the |this |our |that )?(?:(?:current|selected|2028) )?(?:turnaround|outage|event|shutdown|tar)) "
                 r"(?:actually )?cost\b(?! estimate)|\bcosts? (?:to date|so far)\b", text):
        return True
    if re.search(r"\b(?:cash out(?:lay|flow)s?|outlays?|bills?|billed|billing|invoic(?:es?|ed|ing)|"
                 r"disburs(?:e[ds]?|ements?)|paid|payments?|incurred)\b", text):
        return True
    if re.search(r"\b(?:spend(?:ing)?|spent|expenditures?|expenses?|pay)\b", text):
        return not re.search(r"(?:\$|\d\s*m(?:illion)?\b)", text) or bool(
            re.search(r"\b(?:did|actual|spent|paid|incurred|option|scenario|plan)\b", text))
    return bool(re.search(r"\bactual(?:s|ly)?\b", text) and re.search(
        r"\b(?:costs?|money|budget|dollars?|expenses?|charges?|amounts?|how much)\b", text))


def implicit_estimate(text: str) -> bool:
    """Use one priced case, or the panel's selection when no case preceded it."""
    return bool(re.fullmatch(r"what(?: is|['’]s) (?:the|our) (?:(?:new|current|revised|total|estimated) )*"
                             r"(?:cost|cost estimate|estimate|price)(?: now)?", _clean(text)))


def prior_price(text: str) -> bool:
    """A pronoun needs a single previously priced case."""
    text = _clean(text)
    if "its" in text.split() and implicit_budget(re.sub(r"\bits\b", "the", text)):
        return True
    if re.fullmatch(r"(?:what (?:is|was|would be) its (?:total )?(?:estimated )?(?:cost|estimate|budget headroom)|"
                    r"how much (?:of )?its budget (?:is left|remains|is available)|"
                    r"what is (?:our |the )?budget headroom|"
                    r"how much (?:budget )?headroom (?:is left|remains|is available))", text):
        return True
    return bool(_QUESTION.fullmatch(re.sub(r"\b(?:it|that|this)\b", "@", text)))


def scope_cost_case(text: str) -> str | None:
    """Accept one complete question. A trial or a comparison needs its own calculation."""
    text = _clean(text)
    if implicit_budget(text) or implicit_estimate(text):
        return "selected"
    # An explicit event names the issued scenario. A pronoun without
    # the noun may refer to a different budget in the prior answer.
    event = re.sub(r"\b(?:this|the(?: current| selected| 2028)?) (?:turnaround|outage|event)\b", "@", text)
    if (event != text and "budget" in text and not re.search(r"\b(?:did|was)\b", text)
            and (_QUESTION.fullmatch(event) or re.fullmatch(r"what is (?:the budget for @|@['’]s budget)", event))):
        return "selected"
    match = _CASE.search(text)
    if not match or not _QUESTION.fullmatch(text[:match.start()] + "@" + text[match.end():]):
        return None
    key = _ALIASES[match[1]]
    # A bare "this" can refer to equipment, a job or the prior answer.
    if key in {"selected", "this", "that"} and match[0].endswith(match[1]):
        return None
    # After a lookback, "what did the original plan cost?" asks for
    # that event's estimate. "The Original option" selects the scope case.
    if (match[1] in {"original", "current", "this"} and re.search(r"\b(?:did|was)\b", text)
            and not match[0].endswith(("option", "scenario"))):
        return None
    return key


def work_added(text: str) -> bool:
    return bool(re.fullmatch(
        r"how much work (?:was|has been) added (?:for|to) (?:this|the current) (?:turnaround|event|outage)[.?!]*",
        text.strip(), re.I))


def past_event(text: str) -> bool:
    words = set(re.findall(r"\w+", text.lower()))
    # Only a complete estimate question can use the planning brief.
    # A comparison with that estimate would still need an actual.
    if re.fullmatch(r"what was (?:the )?(?:total )?(?:estimate|(?:estimated|planned) cost) (?:for|of) "
                    r"(?:this|the(?: current| selected| 2028)?) (?:turnaround|outage|event)", _clean(text)):
        return False
    return bool(words & {"did", "was", "were", "has", "have", "had"} and words & {"turnaround", "outage", "event", "shutdown", "tar"}
                and words & {"cost", "costs", "price", "spend", "spent", "budget", "estimate"})


def unresolved_cost(text: str, *, after_scope=False) -> bool:
    """A generic selection brief cannot stand in for an unrecognized price request."""
    if scope_cost_case(text):
        return False
    words = set(re.findall(r"\w+", text.lower()))
    # A topical summary only knows the panel price. If a request
    # could refer to a trial or named comparison, require a priced
    # read or a new calculation before presenting any figures.
    if after_scope and words & {"budget", "gap", "balance", "cost", "costs", "price", "estimate", "headroom"}:
        return True
    # A limit, named comparison or unidentified option cannot borrow
    # the cost of the open list from the value brief.
    scope = words & {"option", "options", "scenario", "scenarios", "plan", "plans", "scope"}
    price = words & {"cost", "costs", "estimate", "price", "budget", "much", "cheaper", "expensive", "costlier"}
    # Even without a named case, a comparison needs a population or a baseline.
    if price - {"much"} and (words & {"biggest", "largest", "smallest", "highest", "lowest", "greatest", "least",
                                      "maximum", "minimum", "changed", "difference", "delta"}
                             or re.search(r"\b(?:what|how much) (?:has|have|had)\b", text, re.I)):
        return True
    # Once a case or earlier price is requested, the generic value
    # brief cannot answer it. Only the full price or trial reader can.
    named = re.search(r"\b(?:keep review items|leave space open|mandatory[- ]only|original (?:scope|plan))\b", text, re.I)
    pointer = words & {"it", "its", "that"} or re.search(
        r"\bthis (?:(?:go|goes) )?(?:above|below|over|under|within|exceed|budget|trial)\b", text, re.I)
    pointed = pointer and words & {"budget", "price", "headroom"}
    # Without a dated history read, a past event cannot take the
    # current estimate. The history reader handles the known 2025 jobs.
    return bool((scope or named or past_event(text)) and price or pointed or prior_price(text) or unknown_margin(text)
                or (words & {"did", "actual", "spent", "spend"} and "2028" in words
                    and words & {"cost", "spend", "spent"}))


def budget_statement(key: str, comparison: dict) -> str:
    """Price the requested case and identify the reference list when showing a trial."""
    budget = comparison["budget_usd"]

    def amount(case: str) -> str:
        estimate = comparison["cases"][case]["cost_usd"]
        remaining = budget - estimate
        relation = "on" if not remaining else f"${abs(remaining):,} {'under' if remaining > 0 else 'over'}"
        label = "Original" if case == "original" else f"The “{OPTIONS[case]}” scenario"
        return f"{label} is estimated at ${estimate:,}, {relation} the ${budget:,} budget."

    return amount(key) if key == "original" else f"{amount(key)} {amount('original')}"


VALID_SHEET_RE = re.compile(r"\b510-PID-00[1-5]\b", re.I)
ANY_SHEET_RE = re.compile(r"\b\d{3}-PID-\d+\b", re.I)
VALID_ENVELOPE_RE = re.compile(r"\bENV-510-0[1-6]\b", re.I)
ANY_ENVELOPE_RE = re.compile(r"\bENV-\d{3}-\d+\b", re.I)
SELECTED_SHEET = re.compile(
    r"\b(?:(?:the\s+)?(?:selected|current|active|displayed)|this)(?:\s+p&id)?\s+sheet\b", re.I
)
SELECTED_ENVELOPE = re.compile(
    r"\b(?:(?:the\s+)?(?:selected|current|active|displayed)|this)(?:\s+isolation)?\s+envelope\b", re.I
)
NO_SHEET_MSG = "No P&ID sheet is selected. Select a sheet or name one in the question."
NO_ENVELOPE_MSG = "No isolation envelope is selected. Select an envelope or name one in the question."


def invalid_sheet_or_envelope(text: str) -> bool:
    """Return True if the question names a P&ID sheet or isolation envelope outside Unit 5A."""
    if any(not VALID_SHEET_RE.fullmatch(m) for m in ANY_SHEET_RE.findall(text)):
        return True
    if any(not VALID_ENVELOPE_RE.fullmatch(m) for m in ANY_ENVELOPE_RE.findall(text)):
        return True
    return False


def _clause_field_and_val(clause: str, condition_fn=None) -> tuple[str, str, str]:
    if condition_fn is not None:
        return condition_fn(clause)
    if "=" in clause:
        k, _, v = clause.partition("=")
        return k.strip().rstrip("!"), "!=" if k.rstrip().endswith("!") else "=", v.strip()
    return clause.split(" ", 1)[0].strip(), "", ""


def bind_plant_context_clauses(
    source: str,
    q_low: str,
    allowed,
    clauses: list[str],
    q,
    *,
    error_cls=ValueError,
    is_linked: bool = False,
    group_by: str = "",
    condition_fn=None,
) -> None:
    """Bind explicit or server-selected sheet/envelope filters deterministically without leaking values."""
    if invalid_sheet_or_envelope(q_low):
        raise error_cls("Select a P&ID sheet (510-PID-001 to 005) or isolation envelope (ENV-510-01 to 06) in Unit 5A.")

    # Sheet binding.
    explicit_sheets = sorted({m.upper() for m in VALID_SHEET_RE.findall(q_low)})
    has_sel_sheet = bool(SELECTED_SHEET.search(q_low))
    if len(explicit_sheets) > 1 or (explicit_sheets and has_sel_sheet):
        raise error_cls("Choose one P&ID sheet per question.")
    target_sheet = explicit_sheets[0] if explicit_sheets else (getattr(q, "sheet", None) if has_sel_sheet else None)
    if has_sel_sheet and not target_sheet:
        raise error_cls(NO_SHEET_MSG)
    if target_sheet:
        if "sheet" in allowed:
            if group_by != "sheet":
                existing = [_clause_field_and_val(c, condition_fn) for c in clauses]
                sheet_clauses = [e for e in existing if e[0] == "sheet"]
                if sheet_clauses:
                    if any(op != "=" or val.upper() != target_sheet for _, op, val in sheet_clauses):
                        raise error_cls("The sheet filter does not match the requested P&ID sheet.")
                else:
                    clauses.append(f"sheet={target_sheet}")
        elif not is_linked:
            raise error_cls("Filter equipment or connections by P&ID sheet, or ask a cross-table question.")

    # Envelope binding (handback.id holds ENV-510-0x).
    explicit_envs = sorted({m.upper() for m in VALID_ENVELOPE_RE.findall(q_low)})
    has_sel_env = bool(SELECTED_ENVELOPE.search(q_low))
    if len(explicit_envs) > 1 or (explicit_envs and has_sel_env):
        raise error_cls("Choose one isolation envelope per question.")
    target_env = explicit_envs[0] if explicit_envs else (getattr(q, "envelope", None) if has_sel_env else None)
    if has_sel_env and not target_env:
        raise error_cls(NO_ENVELOPE_MSG)
    if target_env:
        env_field = "envelope" if "envelope" in allowed else ("id" if source == "handback" and "id" in allowed else None)
        if env_field:
            if group_by != env_field:
                existing = [_clause_field_and_val(c, condition_fn) for c in clauses]
                env_clauses = [e for e in existing if e[0] == env_field]
                if env_clauses:
                    if any(op != "=" or val.upper() != target_env for _, op, val in env_clauses):
                        raise error_cls("The envelope filter does not match the requested isolation envelope.")
                else:
                    clauses.append(f"{env_field}={target_env}")
        elif not is_linked:
            raise error_cls("Filter equipment or handback by isolation envelope, or ask a cross-table question.")


def enforce_cypher_plant_context(q_text: str, validated_cypher: str, params: dict | None, *, error_cls=ValueError) -> None:
    """Reject live Cypher queries that omit $selected_sheet/$selected_envelope when requested."""
    if not q_text:
        return
    if SELECTED_SHEET.search(q_text) and not VALID_SHEET_RE.search(q_text):
        if "$selected_sheet" not in validated_cypher or not (params and params.get("selected_sheet")):
            raise error_cls("Filter the query with $selected_sheet to stay scoped to the selected P&ID sheet.")
    if SELECTED_ENVELOPE.search(q_text) and not VALID_ENVELOPE_RE.search(q_text):
        if "$selected_envelope" not in validated_cypher or not (params and params.get("selected_envelope")):
            raise error_cls("Filter the query with $selected_envelope to stay scoped to the selected isolation envelope.")
