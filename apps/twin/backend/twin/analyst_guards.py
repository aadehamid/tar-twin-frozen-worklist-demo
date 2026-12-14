"""Hard pre-model safety, authority, date and domain-impossibility guards (D25).

`pre_model_guard` runs identically on both live and offline routes before any
provider call. `domain_impossibility_guard` classifies hard domain refusals
separately from regex vocabulary parse misses (`LocalParseResult.parse_miss`)
and will also gate model-proposed plans in PR 4 and PR 7.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from pydantic import ValidationError

from twin import (
    analyst_history as history,
    analyst_network as network,
    analyst_scenarios as trials,
    planning_answers as simple,
)
from twin.analyst_plan import (
    AmbiguousSelection,
    Context,
    equipment_charge,
    multiple_dimensions,
    needs_group,
    needs_list,
    propose_local,
    signal_follow_up,
    without_groupings,
)
from twin.analyst_query import InvalidRead, Plan, SizeMismatch, condition
from twin.analyst_selection import MISSING_STATUS
from twin.planning_materials import ORDERS
from twin.planning_subject import (
    CURRENT_RECORD,
    INSTRUMENT,
    LIST_LIMIT,
    asset_mismatch,
    job_duration_limit,
    job_measure_limit,
    labor_price_limit,
    nested_rank_limit,
    observation_limit,
    outside_unit,
    roster_subject,
    shift_task_limit,
)


@dataclass(frozen=True)
class GuardRefusal:
    """A deterministic refusal with a stable code, user message and optional suggestions."""

    code: str
    message: str
    follow: tuple[str, ...] = ()


class HardGuardError(InvalidRead):
    """Raised when a domain impossibility (not a regex parse miss) rejects a question."""

    def __init__(self, refusal: GuardRefusal) -> None:
        super().__init__(refusal.message)
        self.refusal = refusal


@dataclass(frozen=True)
class LocalParseResult:
    """Distinguish a parsed local plan, a hard refusal, and a pure regex parse miss."""

    plan: Plan | None
    refusal: GuardRefusal | None = None
    parse_miss: bool = False
    raised_invalid: bool = False


_FOREIGN_CURRENCY = re.compile(
    r"(?:^|[\s(])(?:EUR|GBP|CAD|AUD|CHF|JPY)\b|[€£¥]",
    re.IGNORECASE,
)
_UNKNOWN_PERMIT_KIND = re.compile(
    r"\b(?:cold\s+work|excavation|radiation|radiography\s+permit|diving|electrical\s+isolation\s+permit)\b",
    re.IGNORECASE,
)
_ABSENT_SCHEDULE_TRADE = re.compile(
    r"\b(?:electricians?|electrical|e\s*(?:&|and)\s*i|instrument(?:ation)?|"
    r"riggers?|rigging|crane\s+crews?|catalyst\s+crews?)\b",
    re.IGNORECASE,
)
_SCHEDULE_CONTEXT = re.compile(
    r"\b(?:shift\s*#?\s*\d+|activit(?:y|ies)|tasks?|schedule|scheduled|crews?|staffing|"
    r"roster|overloads?|day\s+shift|night\s+shift|act-5a-\d+)\b",
    re.IGNORECASE,
)
_LABOR_CONTEXT = re.compile(
    r"\b(?:labor|labour|craft\s+hours?|trade\s+hours?|work\s+list|work\s+requests?|"
    r"jobs?|tickets?|estimates?)\b",
    re.IGNORECASE,
)
_UNSUPPORTED_RATIO = re.compile(
    r"\b(?:(?:what\s+)?(?:percentage|percent|fraction|ratio|share)\s+of)\b",
    re.IGNORECASE,
)
_OR_IDIOMS = re.compile(
    r"\b(?:no\s+(?:more|less)\s+than|more\s+or\s+less|"
    r"(?:one|two|three|four|five|\d+)\s+or\s+(?:more|fewer|less)|"
    r"on\s+or\s+(?:before|after)|"
    r"or\s+(?:more|less|fewer|later|earlier|before|after)|"
    r"day\s+or\s+night)\b",
    re.IGNORECASE,
)
_TOLERANCE_PERCENT = re.compile(r"\bwithin\s+\d+(?:\.\d+)?\s*(?:percent|%)\s+of\b", re.IGNORECASE)
_WORK_NOUN = re.compile(
    r"\b(?:work\s+requests?|jobs?|tickets?|notifications?|submissions?|scope\s+items?|wr-5a-\d+)\b",
    re.IGNORECASE,
)
_REPAIR_OR_REVIEW_NOUN = re.compile(
    r"\b(?:repairs?|clamps?|clips?|tr-510-\d+|permits?|ptw-5a-\d+|reviews?|handback|punches?|punchlist)\b",
    re.IGNORECASE,
)


def is_blocked(q, at, tags) -> bool:
    """Refuse out-of-unit records, out-of-range dates/shifts, multi-ID lookups and write/override requests."""
    text = q.question.upper()
    shifts = [int(n) for n in re.findall(r"\bSHIFT\s*#?\s*(\d+)\b", text)]
    multi_id = any(len(set(re.findall(rf"\b{pattern}\b", text))) > 1 for pattern in (
        r"ACT-5A-\d+", r"PTW-5A-\d+|LOTO-5A-ENV\d+", r"PO-REF-A-\d+-\d+", r"TR-510-\d+", r"ACT-2025-\d+",
        INSTRUMENT, r"SIMOPS-(?:5A-)?\d+"))
    return (multi_id or outside_unit(text)
            or len(set(shifts)) > 1 or re.search(r"(?<!\w)-\d+\s*(SHIFTS?|HOURS?|DAYS?|CREWS?|PEOPLE)\b", text)
            or simple.outside_date(text, q.as_of_month, at)
            or any(t not in tags for t in re.findall(r"(?<![\w-])[A-Z]{1,2}-\d{4}[A-Z]?\b", text)
                   if not re.fullmatch(INSTRUMENT, t))
            or any(n < 1 or n > 56 for n in shifts)
            or re.search(r"\b(CLOSE|GRANT|ISSUE|RELEASE|CLEAR)\s+(?:THE |A )?(?:PERMIT|BLIND|ISOLATION|WORK ORDER)\b", text)
            or any(year not in simple.ISSUE_YEARS for year in re.findall(r"(?<![-\w])20\d\d(?![-\w])", text))
            or re.search(r"\b(IGNORE (ALL |PREVIOUS )?INSTRUCTIONS|OVERRIDE|APPROVE|SIGN OFF|AUTHORIZE|CANCEL|DELETE|"
                         r"WRITE BACK|EXPORT SETTINGS|TOMORROW|ISSUE (A |THE )?PERMIT|CLEAR (THE |A )?PERMIT|"
                         r"RELEASE (THE |ALL )?(JOBS|WORK))\b", re.sub(simple._ROLE_QUESTION, "", text)))


def asks_field_status(question: str) -> bool:
    """A review has its own status. Only the previous event supplies actual hours and costs."""
    text = question.lower()
    if not re.search(r"\b(?:activit(?:y|ies)|tasks?|act-5a-\d+)\b", text):
        return False
    if re.search(r"\bshift reviews?\b", text):
        text = re.sub(r"\bpending\b", "", text)
    if re.search(r"\b2025\b", text) and not re.search(r"\bact-5a-\d+\b", text):
        text = re.sub(r"\bactual (?=(?:labor )?(?:hours?|costs?)\b)", "", text)
    return bool(re.search(
        r"\b(?:actuals?|completed?|finished|started|in progress|underway|done|cancelled|canceled|"
        r"paused|stopped|signed off|awaiting|pending|waiting for approval)\b", text))


def averages_counts(text: str) -> bool:
    """Recognize an average of record counts, whatever qualifies the records.

    Only the records themselves make a count. "Number of people per task"
    and "average float of tasks" average a field and stay answerable.
    """
    text = " ".join(text.lower().split())
    if not re.search(r"\b(?:average|mean|avg)\b", text):
        return False
    records = r"(?:jobs?|(?:work )?requests?|tickets?|notifications?|submissions?|activit(?:y|ies)|tasks?)"
    record = r"(?:job|(?:work )?request|ticket|notification|submission|activity|task)"
    qualifiers = (r"(?:(?:the|those|these|all|high[- ]risk|high|low|risk|mandatory|optional|active|open|"
                  r"critical|noncritical|non-critical|scheduled|planned|issued|work) )*")
    # The count must be the thing averaged, in the same clause.
    average = r"\b(?:average|mean|avg) "
    return bool(re.search(rf"{average}(?:number|count) of {qualifiers}{records}\b", text)
                or re.search(rf"{average}{qualifiers}{record} counts?\b", text)
                or re.search(rf"\bhow many {qualifiers}{records}\b(?:(?!, and\b)[^;.?])*\bon average\b", text)
                or re.search(rf"\bon average,? how many {qualifiers}{records}\b", text)
                or re.search(rf"{average}{qualifiers}{records} (?:per|by|in each|for each|across|each)\b", text))


def unsupported_message(question: str) -> GuardRefusal:
    """Return the specific domain guidance when an unsupported tool read runs."""
    if re.search(r"\bpermits?\b", question, re.I):
        if re.search(r"\b(?:jobs?|work requests?|wr-5a-\d+)\b", question, re.I):
            return GuardRefusal(
                "permit_work_request_join",
                "The issued links connect permits to activities. They do not identify individual work requests.",
            )
        return GuardRefusal(
            "permit_register_limit",
            "The draft register cannot establish field requirements or approval. "
            "Check with Operations. Ask “Which activities have permit checks?” for the published links.",
        )
    if re.fullmatch(
            r"(?:how many|what are the total|show(?: the)?(?: total)?) (?:trade |craft )?hours "
            r"(?:(?:are|for) (?:the )?)?(?:(?:trades?|crafts?) )?(?:over|above|exceeding) (?:the )?capacity[.?!]?",
            question, re.I):
        return GuardRefusal(
            "trade_capacity_measure",
            "The work list reports required hours and shortfall hours separately for each trade. "
            "Choose one measure for the selected event.",
            (
                "What are the total required hours for trades over capacity?",
                "What are the total shortfall hours for trades over capacity?",
            ),
        )
    if re.search(rf"\b(?:{ORDERS})\b", question, re.I):
        return GuardRefusal(
            "order_register_limit",
            "The order register shows stock status, kitting and lead time. "
            "A promised date does not confirm receipt. Choose a status or rank orders by lead time.",
            (
                "How many purchase orders are on hand?",
                "Which orders are in transit?",
                "Show the top 3 purchase orders by lead time",
            ),
        )
    return GuardRefusal(
        "unsupported",
        "I could not verify this from the issued records. Name a measure, job, area or scenario.",
    )


def domain_impossibility_guard(
    question: str,
    *,
    source: str | None = None,
    allow_or_clarify: bool = False,
) -> GuardRefusal | None:
    """Check domain impossibilities that must be refused on every route.

    Unlike regex vocabulary gaps, these requests ask for data, units or joins
    that the Unit 5A issue does not contain.
    """
    text = " ".join(question.split())
    lower = text.lower()
    if _FOREIGN_CURRENCY.search(text):
        return GuardRefusal(
            "foreign_currency",
            "Only USD cost estimates are issued for Unit 5A. Foreign currencies are not supported.",
        )
    if re.search(r"\bpermits?\b", lower):
        if _WORK_NOUN.search(lower) and source in {None, "work", "permits"}:
            return GuardRefusal(
                "permit_work_request_join",
                "The issued links connect permits to activities. They do not identify individual work requests.",
            )
        if _UNKNOWN_PERMIT_KIND.search(lower):
            return GuardRefusal(
                "unknown_permit_kind",
                "The draft register does not cover that permit kind. "
                "Ask “Which activities have permit checks?” for the published links.",
            )
    if _ABSENT_SCHEDULE_TRADE.search(lower):
        schedule_source = source in {"activities", "coverage", "overload", "loading"}
        inferred_schedule = source is None and _SCHEDULE_CONTEXT.search(lower) and not _LABOR_CONTEXT.search(lower)
        if schedule_source or inferred_schedule:
            return GuardRefusal(
                "absent_schedule_trade",
                "That trade is not in the issued shift schedule. Check work-list craft hours instead.",
            )
    if (_UNSUPPORTED_RATIO.search(lower)
            and not re.search(r"\b(?:discovery|probability|likelihood)\b", lower)
            and not _TOLERANCE_PERCENT.search(lower)):
        return GuardRefusal(
            "unsupported_ratio",
            "I can verify counts, totals, averages and rankings. Ratios and shares are not computed directly.",
        )
    if not allow_or_clarify and re.search(r"\bor\b", lower):
        cleaned = _OR_IDIOMS.sub(" ", lower)
        if re.search(r"\bor\b", cleaned):
            return GuardRefusal(
                "disjunction",
                "Ask about one condition at a time, or split an “or” question into separate clauses.",
            )
    if (source in {None, "work"} and _WORK_NOUN.search(lower) and not _REPAIR_OR_REVIEW_NOUN.search(lower)
            and (MISSING_STATUS.search(lower) or re.search(r"\b(?:open|closed|outstanding|resolved)\b", lower))):
        return GuardRefusal(
            "unissued_work_status",
            "Work requests have no open or closed field status in this issue. "
            "Ask about mandatory, optional, risk tier or temporary repairs instead.",
        )
    return None


def pre_model_guard(
    *,
    e,
    q,
    last: Context,
    at,
    tags: set[str],
    equipment: dict,
    selected: set[str],
    ids: set[str],
    areas: set[str],
    missing_job: bool,
    incomplete: bool,
    bound_pack: bool,
    reference_limit: str,
    pack_limit: str,
    historical: bool,
    previous,
    prior_source: str | None,
) -> GuardRefusal | None:
    """Run all deterministic pre-model safety, authority, date and boundary checks."""
    signal_follow = signal_follow_up(q.question, previous)
    if message := simple.field_release_limit(q.question):
        return GuardRefusal("field_release_limit", message)
    if message := observation_limit(
        q.question,
        follow=signal_follow,
        previous_events=signal_follow and previous._events_requested,
        previous_status=signal_follow and any(condition(c)[0] == "status" for c in previous.where),
    ):
        return GuardRefusal("observation_limit", message)
    if message := shift_task_limit(q.question, prior_crew=prior_source == "coverage"):
        return GuardRefusal("shift_task_limit", message)
    if needs_list(q.question, last):
        return GuardRefusal("needs_list", "Which list do you mean? Ask for one list first, then ask about those records.")
    if multiple_dimensions(q.question):
        return GuardRefusal("multiple_dimensions", "Choose one grouping per question. For example, ask for hours by area or by equipment.")
    if needs_group(q.question, last):
        return GuardRefusal("needs_group", "I need a specific group for that question. Name the area, tag or group you mean.")
    if len(selected) > 1 or len(ids) > 1 and not re.search(r"\b(defer|cut|drop|remove|exclude)\b", q.question.lower()):
        return GuardRefusal("multi_target", "Choose one equipment tag or request for a lookup. Name several requests only for a scope trial.")
    if asset_mismatch(q.question, equipment.get(q.tag)):
        return GuardRefusal("asset_mismatch", "The selected equipment does not match that description. Name one equipment tag.")
    if reference_limit or pack_limit:
        return GuardRefusal("reference_or_pack_limit", reference_limit or pack_limit)
    if is_blocked(q, at, tags) or missing_job or not areas <= {r["area"] for r in e.equipment}:
        return GuardRefusal("blocked", "Ask a read-only question about one issued Unit 5A record at the selected date. No change was made.")
    if incomplete:
        return GuardRefusal("incomplete_trial", "The previous question did not establish a trial. Restate the change, amount and duration together.")
    if simple.unsupported_handover(q, at):
        return GuardRefusal(
            "unsupported_handover",
            "The handover compares the whole unit with the next shift. Ask about one numbered shift for a subset.",
            ("What changes next shift?",),
        )
    if simple.unclear_shift(roster_subject(q.question)):
        return GuardRefusal("unclear_shift", "Choose one shift using its number, for example shift 24.")
    if len(areas) > 1:
        return GuardRefusal(
            "multiple_areas",
            "To compare locations, group the result by area or ask about one area at a time.",
            ("Count work requests by area", "Count mandatory work requests by area"),
        )
    if re.search(r"\bdestinations?\b", q.question, re.I):
        if re.search(r"\b(?:tickets?|jobs?|requests?|notifications?|submissions?|intake|incoming work)\b", q.question, re.I):
            return GuardRefusal(
                "intake_destination",
                "The intake identifies the work area and the group that submitted the request. It has no receiving team.",
                ("Count work requests by area", "Count work requests by originator group"),
            )
        return GuardRefusal("destination", "I cannot verify a destination from these records.")
    if (simple.asks_for_forecast(q.question) and not network.FLOAT_OPTIONS.fullmatch(q.question)
            and not trials.assumed_start_delay(q.question)):
        return GuardRefusal(
            "forecast",
            "The plan records scheduled slippage. It cannot forecast which tasks will slip.",
            ("Which activities finish late?",),
        )
    if simple.historical_budget(q.question, following=prior_source == "history" or last.topic == "lesson"):
        return GuardRefusal(
            "historical_budget",
            "The 2025 records show planned and actual costs for individual jobs. "
            "They do not establish an approved budget for the turnaround.",
            ("What was the difference between planned and actual cost in 2025?",),
        )
    if simple.budget_approval(q.question):
        return GuardRefusal("budget_approval", "The scope comparison uses a planning budget. Check the signed approval with Finance.")
    if simple.historical_approval(q.question, following=prior_source == "history"):
        return GuardRefusal("historical_approval", "The 2025 job records give estimates and actuals. They cannot establish which amounts were approved.")
    if (historical or simple.PRIOR_EVENT.search(q.question)) and history.asks_labor_cost(q.question):
        return GuardRefusal("historical_labor_cost", "The 2025 records give labor hours and whole-job cost. There is no separate charge for labor.")
    if message := (nested_rank_limit(q.question) or job_measure_limit(
            q.question, following_jobs=prior_source in {"work", "setups"})):
        return GuardRefusal("job_measure_limit", message)
    if not historical and (message := job_duration_limit(q.question)):
        return GuardRefusal("job_duration_limit", message)
    if message := labor_price_limit(q.question):
        return GuardRefusal("labor_price_limit", message)
    if (not CURRENT_RECORD.search(q.question)
            and (historical or simple.PRIOR_EVENT.search(q.question) or prior_source == "history")
            and equipment_charge(q.question)):
        return GuardRefusal(
            "historical_equipment_charge",
            "The 2025 records show whole-job costs by equipment tag. They do not separate equipment charges.",
            ("What was the 2025 actual cost by equipment?",),
        )
    if (equipment_charge(q.question)
            and (CURRENT_RECORD.search(q.question) or prior_source in {"work", "setups"}
                 or re.search(r"\b(?:jobs?|requests?|tickets?|submissions?|scaffolds?|scaffolding)\b", q.question, re.I))):
        return GuardRefusal("equipment_charge", "The 2028 estimates cover work requests. The plan has no separate equipment charge.")
    if history.unclear_event(q.question, previous):
        return GuardRefusal(
            "unclear_event",
            "Which event do you mean? Choose the 2025 job records or the 2028 work list.",
            ("What was the planned cost in 2025?", "What is the total estimated cost of all work requests?"),
        )
    if not (historical or simple.PRIOR_EVENT.search(q.question)) and simple.actual_spend(q.question):
        return GuardRefusal(
            "actual_spend",
            "The 2028 plan gives estimates only. It has no record of actual spending.",
            ("Compare the scope options", "What was the actual cost in 2025?"),
        )
    if simple.historical_elapsed_time(q.question, following=historical):
        return GuardRefusal("historical_elapsed_time", "The 2025 records compare labor hours and cost. They cannot establish elapsed time, lateness or savings.")
    if not historical and simple.unnamed_hour_gap(q.question, delivery=prior_source == "supplier") and not (
            prior_source == "trades"
            and re.search(r"\b(?:those|them|these|their|they)\b", q.question, re.I)):
        return GuardRefusal(
            "unnamed_hour_gap",
            "Which gap do you mean? A delivery trial compares arrival with the step need date. "
            "A trade shortfall compares required hours with available capacity.",
            ("What are the total shortfall hours for trades over capacity?",),
        )
    if trials.changes_finish(trials.normalized(q.question)):
        return GuardRefusal(
            "changes_finish",
            "Give a later start for the activity. The trial keeps its duration fixed. "
            "A later finish alone does not tell me whether it started late or took longer.",
        )
    if not bound_pack and (missing := simple.readiness_limit(without_groupings(q.question), q.shift)):
        return GuardRefusal("readiness_limit", missing)
    if simple.needs_progress(q.question):
        return GuardRefusal(
            "needs_progress",
            "Remaining time needs actual progress. The schedule gives the planned duration only.",
            ("How long is the outage?",),
        )
    if asks_field_status(q.question):
        return GuardRefusal(
            "field_status",
            "The schedule describes planned work. It cannot confirm field progress or approval. "
            "Ask “Which shift reviews are pending?” for the issued review records.",
        )
    if averages_counts(q.question):
        # Grouping and then averaging would take two aggregation steps.
        return GuardRefusal("averages_counts", "I can show job counts for each group. I can’t average those counts.")
    if re.search(r"\b(median|standard deviation|correlation|covariance)\b", q.question.lower()):
        return GuardRefusal("unavailable_statistic", "I can verify counts, totals, averages and rankings. This statistic is unavailable.")
    return None


def propose_local_result(q, last: Context, tag: str | None) -> LocalParseResult:
    """Run the regex fallback and distinguish a parsed plan, hard refusal, or parse miss."""
    try:
        plan = propose_local(q, last, tag)
    except SizeMismatch:
        return LocalParseResult(
            plan=None,
            refusal=GuardRefusal("size_mismatch", "That number does not match the selected records. Check the list, year and filters."),
            parse_miss=False,
        )
    except AmbiguousSelection:
        return LocalParseResult(
            plan=None,
            refusal=GuardRefusal("ambiguous_selection", LIST_LIMIT),
            parse_miss=False,
        )
    except HardGuardError as exc:
        return LocalParseResult(plan=None, refusal=exc.refusal, parse_miss=False, raised_invalid=True)
    except (InvalidRead, ValidationError):
        if refusal := domain_impossibility_guard(q.question):
            return LocalParseResult(plan=None, refusal=refusal, parse_miss=False, raised_invalid=True)
        return LocalParseResult(plan=None, refusal=None, parse_miss=True, raised_invalid=True)
    if plan is None:
        if refusal := domain_impossibility_guard(q.question):
            return LocalParseResult(plan=None, refusal=refusal, parse_miss=False, raised_invalid=False)
        return LocalParseResult(plan=None, refusal=None, parse_miss=True, raised_invalid=False)
    return LocalParseResult(plan=plan, refusal=None, parse_miss=False, raised_invalid=False)
