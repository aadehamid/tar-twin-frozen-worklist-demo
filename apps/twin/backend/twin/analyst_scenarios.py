"""Reversible comparisons using explicit assumptions, issued calendars and existing cost rules."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
import re
from unicodedata import category

from twin import analyst_network as network
from twin.analyst_query import Result
from twin.analyst_selection import separate_selection
from twin.analyst_sources import Evidence, SCOPE_NOTE
from twin.clusters import prepare_cut_line
from twin.planning_answers import DELIVERY_DATE
from twin.planning_subject import (
    ACTIVITY_NOUN, OPTIONS, budget_statement, implicit_budget, implicit_estimate, prior_price, scope_cost_case,
    scope_cut_case, scope_repair_case,
)
from twin.planning_quantities import DURATION
from twin.observable import EvidenceUnavailable, _parse_aware_utc

WORDS = {s: str(i) for i, s in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
TRADE = {
    "scaffolder": r"scaffold\w*", "boilermaker": r"boiler\s?makers?", "pipefitter": r"pipe\s?fitters?",
    "millwright": r"millwrights?", "inspector_nde": r"inspectors?|nde", "instrument_tech": r"instrument\w*",
    "crane_rigging": r"riggers?|crane", "catalyst_specialist": r"catalyst",
}


def normalized(text):
    text = re.sub(r"\bteam(s?)\b", r"crew\1", text.lower())
    return re.sub(r"\b(?:" + "|".join(WORDS) + r")\b", lambda m: WORDS[m[0]], text)


def _quantity(text, pattern, ceiling):
    matches = re.findall(pattern, text)
    if not matches:
        return None
    if len(set(matches)) != 1 or not matches[0].isdigit() or not 0 < int(matches[0]) <= ceiling:
        raise EvidenceUnavailable("Specify one positive whole number within the planning window for each assumption.")
    return int(matches[0])


def _one_change(text, *amounts):
    """Each stated number must identify exactly one input to the trial."""
    description = re.sub(
        r"\b(?:act-5a-\d+|po-ref-a-\d+-\d+|[a-z]{1,2}-\d{4}[a-z]?|510-[a-z]|5a|t-\d+|\d{4}-\d{2}-\d{2})\b",
        "", text)
    values = sorted(int(n) for n in re.findall(r"\d+", description))
    if (values != sorted(n for n in amounts if n is not None)
            or re.search(r"\b(?:or|either|between|not|never|no|except|unless|minus|plus|maybe|"
                         r"more than|less than|up to|at least|at most|around|about to)\b|n['’]t\b|[±+<>%]", description)):
        raise EvidenceUnavailable("Give one change with a single value for each assumption. Test alternatives separately.")


def _later(text, previous, supplier=False):
    """A duration alone supplies no sign. Only a bare correction may inherit one."""
    if re.search(r"\b(?:earl\w*|soon\w*|short\w*|less|fewer|ahead|advance\w*|before|save\w*|bring forward|"
                 r"accelerat\w*|recover\w*|avoid\w*|prevent\w*|cut\w*|reduc\w*|instead of|rather than)\b", text):
        raise EvidenceUnavailable("This trial measures a delay. It cannot infer an earlier date or time recovered.")
    if previous and network.DELAY_CORRECTION.fullmatch(text):
        return
    direction = r"late|later|delay\w*|slip\w*|postpone\w*|push(?:ed)? back"
    direction += (rf"|after (?:the )?{DELIVERY_DATE}" if supplier else r"|extra|additional|longer")
    if not re.search(rf"\b(?:{direction})\b", text):
        raise EvidenceUnavailable("Specify one later start, supplier delay or extension of the whole outage.")


def _price(value):
    return f"${value:,.0f}"


def _scope_source(e):
    return f"{e.comparison['basis']['record_id']} · {e.comparison['snapshot'][:10]}"


def _scope_warning(e, out):
    out.warn(SCOPE_NOTE)
    if e.comparison["inactive_mandatory"]:
        out.warn("Reconcile mandatory requests outside active scope with the board.")
    if e.snapshot["frozen"]:
        out.warn("The frozen list stays unchanged.")


def _omitted_repairs(e, out, label, outside, removed):
    """Show every uncovered repair. Cutting a job is a separate change against Original."""
    rows = []
    source = _scope_source(e)
    missing = [r for r in e.comparison["repairs"] if r["repair_id"] in outside]
    if len(missing) != len(outside):
        raise EvidenceUnavailable("Check the repair register against the scope issue.")
    noun = "repair" if len(missing) == 1 else "repairs"
    out.fact(f"“{label}” omits work to close {len(missing)} open temporary {noun}.", source)
    if removed:
        mandatory = sum(1 for r in e.active if r["mandatory"] and r["request_id"] in removed)
        out.fact(f"Compared with Original, this option removes {len(removed)} requests. "
                 f"{mandatory} are mandatory.", source)
    for r in missing:
        key, request = r["repair_id"], r["request_id"]
        why = "Removed from Original" if request in removed else "Already outside Original"
        rows.append([key, request, why])
        out.fact(f"{key} needs {request}. {why}.", key, document=r["source_document"], pages=[r["page"]])
    if rows:
        out.table("Omitted repairs", ["Open repair", "Closing request", "Scope change"], rows, source,
                  f"Open repairs whose closing requests fall outside “{label}”.", outside)
    _scope_warning(e, out)


def _cuts(e, out: Result, label, outside, removed):
    """Cuts use Original as the reference. Open obligations can predate it."""
    repairs = [r for r in e.comparison["repairs"] if not r["closed"] and r["request_id"] in removed]
    mandatory = [r["request_id"] for r in e.active if r["mandatory"] and r["request_id"] in removed]
    out.fact(f"{label} removes {len(removed)} requests from the original option. "
             f"{len(mandatory)} are mandatory. {len(repairs)} cover open temporary repairs.", _scope_source(e))
    for r in e.comparison["repairs"]:
        if r["repair_id"] not in outside:
            continue
        why = ("The option removes" if r["request_id"] in removed else "The original option already omitted")
        out.fact(f"Review {r['repair_id']} with the board. {why} {r['request_id']}.",
                 r["source_document"], document=r["source_document"], pages=[r["page"]])
    out.warn("These are scope options. A cut cannot close a repair.")
    _scope_warning(e, out)


def compare(e: Evidence, out: Result, previous: dict | None, *, cuts=False):
    e.has_scope()
    doc = e.comparison
    repairs = scope_repair_case(e.q.question)
    report = _cuts if cuts else _omitted_repairs if repairs else None
    requested = scope_cut_case(e.q.question) if cuts else repairs or scope_cost_case(e.q.question)
    if cuts and not requested:
        raise EvidenceUnavailable("Name one scope option for cuts against Original.")
    if not requested and prior_price(e.q.question):
        requested = "that"
    if requested:
        if requested in {"this", "that"} or implicit_budget(e.q.question) or implicit_estimate(e.q.question):
            prior = previous or {}
            if trial := prior.get("scope_trial"):
                reprice(e, out, trial, report=report)
                return
            if re.search(r"\btrial\b", e.q.question, re.I):
                raise EvidenceUnavailable("State the budget or request to test first.")
            if prior.get("scope_option"):
                requested = prior["scope_option"]
            elif requested == "that" or previous is not None:
                raise EvidenceUnavailable("Name the scope option or restate the trial budget.")
            else:
                requested = "selected"
        key = e.q.scenario if requested == "selected" else requested
        case = doc["cases"][key]
        out.assumptions = {"scope_option": key}
        if report:
            report(e, out, OPTIONS[key], case["outside_repairs"], case["removed_ids"])
            return
        source = _scope_source(e)
        out.fact(budget_statement(key, doc), source)
        for repair in doc["repairs"]:
            if repair["repair_id"] in case["outside_repairs"]:
                out.fact(f"This option omits {repair['request_id']}, the job that closes open repair "
                         f"{repair['repair_id']}.", repair["repair_id"],
                         document=repair["source_document"], pages=[repair["page"]])
        out.table("Scope estimate", ["Option", "Hours", "Estimate", "Budget", "Trades over", "Repairs omitted"],
                  [[OPTIONS[key], f"{case['hours']:,}", _price(case["cost_usd"]), _price(doc["budget_usd"]),
                    str(case["over_capacity_count"]), ", ".join(case["outside_repairs"]) or "None"]], source,
                  "Includes shared setups once. A budget margin does not establish available crews.",
                  case["included_ids"])
        _scope_warning(e, out)
        return
    rows = []
    for key, case in doc["cases"].items():
        rows.append([OPTIONS[key], f"{case['hours']:,}", _price(case["cost_usd"]),
                     f"{case['over_capacity_count']}", ", ".join(case["outside_repairs"]) or "None"])
    source = _scope_source(e)
    out.table("Scope options", ["Option", "Hours", "Estimate", "Trades over", "Repairs omitted"], rows, source,
              f"Each option starts from the same list. Shared setups count once. Budget {_price(doc['budget_usd'])}.",
              doc["selected_ids"])
    held, filled = doc["cases"]["hold"], doc["cases"]["refill"]
    out.fact(f"Refilling after {len(doc['selected_ids'])} cuts adds {len(filled['added_ids'])} jobs. "
             f"Compared with leaving space open, the change is {filled['hours'] - held['hours']:+,} hours "
             f"and {filled['cost_usd'] - held['cost_usd']:+,} USD.", source)
    viable = [OPTIONS[k] for k, c in doc["cases"].items()
              if not c["outside_repairs"] and c["within_budget"] and not c["over_capacity_count"]]
    if not viable:
        out.fact("No listed option fits every trade limit, stays within budget and includes every open repair job.", source)
    else:
        out.fact(f"Options with all repair jobs within budget and trade limits include {', '.join(viable)}.", source)
    _scope_warning(e, out)
    out.follow = ["Which trades exceed capacity?", "Which repairs are still open?"]


def _budget(text):
    amount = re.search(r"(?<![\d.])\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(million|m|k|usd|dollars?)\b", text)
    if not amount:
        amount = re.search(r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*(k|m)?\b", text)
    if (not amount or not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", amount[1])
            or re.search(r"\b(by|increase|reduce|lower|decrease|less|more|billions?|trillions?|thousand)\b|"
                         r"%|-\s*(?:\$|\d)|[$]\s*-", text)):
        raise EvidenceUnavailable("Give one absolute budget in USD. For example, try $20 million.")
    # Only price a complete target. "A reduction of $2M" and "a budget
    # of $2M" have identical amounts and different meanings.
    target = (text[:amount.start()].strip() + " AMOUNT " + text[amount.end():].strip()).strip(" .?!")
    target = re.sub(r"^what changes if ", "what if ", target)
    if re.match(r"^(?:what(?: happens)? if|if|suppose|assume) ", target):
        target = re.sub(r"\b(?:prior|previous|old) (?=budget (?:drops|falls|rises|changes) to AMOUNT)", "", target)
    if (any(category(c) == "Sc" and c != "$" for c in text)
            or not re.fullmatch(
                r"(?:(?:what(?: happens)? if|if|suppose|assume|set|test|try|use|with) )?"
                r"(?:(?:the|our|a|an) )?(?:total |new |proposed )?(?:budget|cap|investment|spend)"
                r"(?: (?:is|was|were|of|to|at|is set to|is capped at|drops to|falls to|rises to|changes to))?"
                r"(?: only)?(?: usd)? AMOUNT(?: (?:usd|dollars?))?"
                r"(?: ?[,?]? ?(?:what fits|what changes|where does that leave mandatory work))?", target)):
        raise EvidenceUnavailable("Give one absolute budget in USD. Test other scope conditions separately.")
    multiplier = {"m": 10**6, "million": 10**6, "k": 1000}.get(amount[2], 1)
    proposed = Decimal(amount[1].replace(",", "")) * multiplier
    if not 1 <= proposed <= 10**10 or proposed != int(proposed):
        raise EvidenceUnavailable("Enter the target budget in whole dollars.")
    return int(proposed)


@dataclass(frozen=True)
class ScopeTrial:
    budget: int
    removed: tuple[str, ...]


def reprice(e: Evidence, out: Result, trial: ScopeTrial | None = None, *, report=None):
    e.has_scope()
    doc = e.comparison
    question = normalized(e.q.question)
    ids = trial.removed if trial else tuple(sorted(set(re.findall(r"\bWR-5A-\d+\b", e.q.question.upper()))))
    original = doc["cases"]["original"]
    active = {i["request_id"]: i for i in e.active}
    budget = doc["budget_usd"]
    keep = None
    if ids:
        if len(ids) > 12 or any(k not in active for k in ids):
            raise EvidenceUnavailable("Select up to twelve active requests to test together.")
        mandatory = [k for k in ids if active[k]["mandatory"]]
        if mandatory:
            raise EvidenceUnavailable("Keep mandatory work in scope. Check " + ", ".join(mandatory) + " with the board.")
        if any(k not in original["included_ids"] for k in ids):
            raise EvidenceUnavailable("At least one named job is already outside the original option. Check the selection.")
        if not trial and re.search(r"\$|million", question):
            raise EvidenceUnavailable("Test the new budget and the fixed job removal separately.")
        # Each ID must be an explicit object of the removal. A request to
        # retain one job and remove another must never remove both.
        if not trial and not re.fullmatch(
                r"(?:(?:what(?: happens)? if|if|suppose|assume|compare|test|simulate) )?(?:(?:we|i) )?"
                r"(?:defer|drop|cut|remove|exclude) (?:the )?(?:jobs? |(?:work )?requests? )?wr-5a-\d+"
                r"(?:(?:,? and |, )wr-5a-\d+)*(?: alone| only| together| without refilling)?[?.!]*", question):
            raise EvidenceUnavailable("Specify only the requests to remove. Other jobs stay in the original option.")
        keep = set(original["included_ids"]) - set(ids)
        basis = f"Remove {', '.join(ids)} from the original option without refilling."
    else:
        budget = trial.budget if trial else _budget(question)
        basis = f"Re-rank all active requests at {_price(budget)}. Mandatory work stays in."
    evaluate = prepare_cut_line(scope_items=e.active, clusters_payload=e.groups, budget_usd=budget)
    case = evaluate(keep, set(active) - keep if keep is not None else set(), compact=True)
    out.assumptions = {"scope_trial": ScopeTrial(budget, ids)}
    if report:
        outside = [r["repair_id"] for r in doc["repairs"] if not r["closed"] and r["request_id"] not in case["above_ids"]]
        removed = set(original["included_ids"]) - set(case["above_ids"])
        label = f"Remove {', '.join(ids)}" if ids else f"{_price(budget)} trial"
        report(e, out, label, outside, removed)
        return
    source = _scope_source(e)
    floor = doc["cases"]["mandatory"]["cost_usd"]
    if budget < floor:
        out.fact(f"Mandatory work costs {_price(floor)}. The {_price(budget)} budget is {_price(floor - budget)} short "
                 "before any discretionary work.", source)
    else:
        out.fact(f"{basis} {case['above_count']} jobs cost an estimated {_price(case['above_cost_usd'])} "
                 f"and require {case['above_total_hours']:,} h.", source)
        margin = budget - case["above_cost_usd"]
        relation = "on" if not margin else f"{_price(abs(margin))} {'under' if margin > 0 else 'over'}"
        out.fact(f"The estimate is {relation} the {_price(budget)} budget.", source)
    rows = [[n, f"{original[a]:,}", f"{case[b]:,}", f"{case[b] - original[a]:+,}"]
            for n, a, b in [("Jobs", "count", "above_count"), ("Hours", "hours", "above_total_hours"),
                            ("Shared hours", "shared_hours", "shared_setup_hours_clustered"),
                            ("Cost (USD)", "cost_usd", "above_cost_usd")]]
    out.table("Repriced scope", ["Measure", "Original", "Trial", "Change"], rows, source, basis, case["above_ids"])
    for r in doc["repairs"]:
        if not r["closed"] and r["request_id"] not in case["above_ids"]:
            out.fact(f"{r['request_id']} for open repair {r['repair_id']} is outside this option.", r["source_document"],
                     document=r["source_document"], pages=[r["page"]])
    if doc["challenge"] and doc["challenge"]["request_id"] not in case["above_ids"]:
        issue = doc["challenge"]
        out.fact(f"Escalate {issue['request_id']} to the {issue['owner_role']} for board review.", issue["record_id"],
                 document=issue["source_id"], pages=[issue["page"]])
    _scope_warning(e, out)


def _loss_rotation(text):
    """Accept a complete sustained-loss request. Never guess the duration from an unmatched phrase."""
    _, text = separate_selection(text)
    # Scope qualifiers are checked against the named task before any trial.
    text = re.sub(r"\b(?:in |for |on )?(?:area )?(?:act-5a-\d+|[a-z]{1,2}-\d{4}[a-z]?)\b", " ", text)
    text = re.sub(r"\b(?:in|for|on)\s+(?:area\s+)?(?=\s|[.?!,]|$)", "", text)
    text = " ".join(text.strip(" .?!,").split())
    request = re.fullmatch(
        r"(?:(?:what(?: happens)?|which (?:planned )?handoff changes|what would happen) if |if )?"
        r"(?:we |i )?(?:(?:lose|lost|losing|remove|without|are short|have) )?"
        r"(?:\d+ (?:fewer )?)?(?:(?:scaffold(?:ing|ers?)? )?crews?(?: of scaffolders)?|scaffolders?)"
        r"(?: (?:are|is) lost)?"
        r"(?: (?:on |for |during )?(?:(?:every|each) (day|night)(?: shift)?|"
        r"(day|night)s(?: only)?|(?:the )?(day|night) rotation|both rotations|every shift|all shifts))?"
        r"(?: (?:until|through) completion)?", text)
    if not request:
        raise EvidenceUnavailable("The PPC trial assumes a reduction until completion. Specify all shifts or a recurring rotation.")
    return next((part for part in request.groups() if part), "both")


def _capacity_basis(text, previous, size, shifts, trade):
    """Bind each amount to people per crew, total people, or total crew shifts."""
    message = "Give people per crew and shifts per crew, or mark one amount as a total across the crews."
    people = r"\d+\s*(?:people|persons?|workers?|members?|scaffolders?)"
    shared = r"(?:(?:in )?total(?: across (?:both |all )?crews)?|across (?:both |all )?crews|between them|combined)"
    personal = r"(?:per crew|each)"
    # A bare correction keeps the basis of the amount it replaces.
    basis = previous.get("basis", "per crew")
    if (re.fullmatch(r"(?:(?:what|how) about |make it )?\d+ (?:shifts?|people|persons?|workers?)(?: instead)?[.!?]*", text)
            and (shifts and previous.get("shifts") or size and previous.get("size"))):
        return basis
    if size:
        if re.search(rf"\b(?:{people} {shared}|(?:a )?(?:total of|combined) {people})\b", text):
            people_basis = "total people"
        elif re.search(rf"\b(?:crews? of \d+|crew size \d+|each with \d+|{people} {personal})\b", text):
            people_basis = "per crew"
        else:
            raise EvidenceUnavailable(message)
    else:
        people_basis = "total people" if basis == "total people" else "per crew"
    total_shifts = (bool(re.search(rf"\b(?:\d+ shifts? {shared}|(?:total of|combined) \d+ shifts?)\b", text))
                    if shifts else basis == "total shifts")
    if total_shifts and people_basis == "total people":
        raise EvidenceUnavailable(message)
    # Consume the full quantity expressions. A stray "shared", "each",
    # second rotation or other qualifier cannot silently change the units.
    rest = re.sub(rf"\b(?:{people}|\d+ shifts?) (?:{shared}|{personal})\b", " ", text)
    rest = re.sub(rf"\b(?:total of|combined) (?:{people}|\d+ shifts?)\b", " ", rest)
    if trade:
        rest = re.sub(rf"\b(?:{TRADE[trade]})\b", " ", rest)
    words = set("""what if happens when will would happen suppose assume we i are is the a an
        lose lost losing remove fewer cut without short add gain extra additional hire bring in more adding
        crew crews of each with for over shifts shift people persons person members workers size
        make it about how instead change to now and""".split())
    rest = re.sub(r"\beach with\b", "with", rest)
    if "each" in rest or set(re.findall(r"[a-z_]+", rest)) - words:
        raise EvidenceUnavailable(message)
    return "total shifts" if total_shifts else people_basis


def staffing(e: Evidence, out: Result, previous, tag):
    text = normalized(e.q.question)
    if re.search(r"\b(?:this shift|shift\s*#?\s*\d+)\b", text):
        raise EvidenceUnavailable("A single shift needs its own productivity evidence. The PPC trial covers "
                                  "a recurring rotation or both rotations until completion.")
    supplied = [k for k, v in TRADE.items() if re.search(rf"\b(?:{v})\b", text)]
    if len(supplied) > 1:
        raise EvidenceUnavailable("Test one trade at a time.")
    trade = supplied[0] if supplied else previous.get("trade")
    crews = _quantity(text, r"([\d.]+)\s+(?:(?!(?:people|per|workers?|persons?|members?|shifts?)\b)[a-z]+ ){0,2}crews?\b", 200)
    size = _quantity(text, r"([\d.]+)\s*(?:people|persons?|workers?|members?|scaffolders?)\b", 200)
    if not size:
        size = _quantity(text, r"(?:crews? of|crew size|each with) ([\d.]+)\b", 200)
    shifts = _quantity(text, r"([\d.]+)\s+shifts?\b", 56)
    basis = _capacity_basis(text, previous, size, shifts, trade) if size or shifts else previous.get("basis", "per crew")
    _one_change(text.replace("between them", ""), crews, size, shifts)
    crews = crews or previous.get("crews")
    size = size or previous.get("size")
    shifts = shifts or previous.get("shifts")
    if "%" in text:
        raise EvidenceUnavailable("Specify a whole crew count. A percentage cannot identify the affected rotations.")
    if re.search(r"\d+\s*(?:days?(?!\s+crews?)|weeks?|hours?)\b", text):
        raise EvidenceUnavailable("Give the number of affected shifts and the crew size to test event capacity.")
    add = bool(re.search(r"\b(add|gain|extra|additional|hire|bring in|more|adding)\b", text))
    loss = bool(re.search(r"\b(lose|lost|losing|remove|fewer|cut|without|short)\b", text))
    if (add and loss or re.search(r"\b(?:keep\w*|retain\w*|replac\w*|instead of|rather than|"
                                  r"avoid\w*|prevent\w*|restore\w*|cancel\w*|reassign\w*)\b", text)):
        raise EvidenceUnavailable("Choose either a crew addition or a loss for this trial.")
    if not add and not loss:
        if "add" not in previous:
            raise EvidenceUnavailable("Specify whether the change adds crews or reduces the number available.")
        add = previous["add"]
    assumptions = {"crews": crews, "size": size, "shifts": shifts, "trade": trade, "add": add, "basis": basis}
    if not add and not shifts and not size:
        # Only a validated rotation can survive a partial question, whether
        # the user supplies the trade or the crew count on the next turn.
        trade_only = trade and re.fullmatch(rf"(?:{TRADE[trade]})(?: crews?)?[.!?]?", text)
        count_only = re.fullmatch(r"\d+ crews?[.!?]?", text)
        pattern = previous.get("rotation") if trade_only or count_only else _loss_rotation(text)
        assumptions["rotation"] = pattern
        if crews and trade and pattern and network.crew_loss(e.schedule, out, trade, crews, text, tag, pattern):
            out.assumptions = assumptions
            return
    if tag or re.search(r"\b(?:510-[a-z]|act-5a-\d+|critical)\b", text):
        raise EvidenceUnavailable("Trade capacity is issued for the event. It cannot price a change to this selection.")
    out.assumptions = assumptions
    if not all([trade, crews, size, shifts]):
        out.warn("I need the trade, crew count, people per crew and number of affected shifts. "
                 "Use the same crew size on each shift. No delay can be inferred from crew count alone.")
        return
    e.has_scope()
    case = e.comparison["cases"][e.q.scenario]
    rec = case["crafts"].get(trade)
    schedule = e.schedule
    if not rec or not schedule["shift_hours"] or not schedule["schedule_available"]:
        raise EvidenceUnavailable("The selected trade needs issued capacity and shift length.")
    if basis == "total people":
        expression = f"{size} people across {crews} crews × {shifts} shifts"
    elif basis == "total shifts":
        expression = f"{size} people per crew × {shifts} crew shifts across {crews} crews"
    else:
        expression = f"{crews} crews × {size} people per crew × {shifts} shifts"
    hours = (crews if basis == "per crew" else 1) * size * shifts * schedule["shift_hours"]
    capacity = rec["capacity"] + (hours if add else -hours)
    if capacity < 0:
        raise EvidenceUnavailable("The assumed loss exceeds all available hours for this trade. Check crew size and shifts.")
    gap = max(0, rec["hours"] - capacity)
    source = f"{_scope_source(e)} · {schedule['baseline_id']}"
    out.fact(f"{OPTIONS[e.q.scenario]} · {trade.replace('_', ' ')}. The gap changes from {rec['excess_hours']:,} "
             f"to {gap:,} hours. {'Adding' if add else 'Losing'} {expression} × "
             f"{schedule['shift_hours']} h changes capacity by {hours:,} h.", source)
    out.table("Staffing test", ["Event hours", "Plan", "Trial"], [
        ["Required", f"{rec['hours']:,}", f"{rec['hours']:,}"],
        ["Available", f"{rec['capacity']:,}", f"{capacity:,}"],
        ["Shortfall", f"{rec['excess_hours']:,}", f"{gap:,}"]], source,
        "The assumed hours change event capacity only. Scope and shift assignments stay fixed.")
    mapping = next(c["daily_trade"] for c in e.comparison["basis"]["crafts"] if c["craft"] == trade)
    tasks = [a for a in schedule["activities"] if a["primary_craft"] == mapping]
    critical = [a["activity_id"] for a in tasks if a["is_critical"]]
    if tasks:
        out.fact(f"Check {len(tasks)} scheduled activities for this primary trade. "
                 + ("Critical activities include " + ", ".join(critical) + "." if critical else "None is marked critical."), source)
    out.warn("The assumed crew mix changes event capacity. It gives no specific activity delay or lost margin.")


EVENT_DURATION = re.compile(
    r"\b(?:outage|turnaround|shutdown) (?:runs?|takes?) (?:an?|\d+) "
    r"(?:(?:days?|shifts?|hours?) longer|(?:extra|additional) (?:days?|shifts?|hours?))[.!?]?$"
)


def assumed_start_delay(question):
    """A conditional impact question can supply its own cause.

    The word "delayed" in the requested outcome supplies neither a
    direction nor an amount for the activity. Require both in the premise.
    """
    amount = r"\d+ (?:days?|hours?|shifts?)"
    return bool(re.search(
        rf"\b(?:if|suppose|assume|assuming) (?:activity )?act-5a-\d+ "
        rf"(?:(?:slips?|(?:is )?delayed|starts? (?:late|later))(?: by)? {amount}|"
        rf"starts? {amount} (?:late|later))\b", normalized(question)))


def changes_finish(text):
    """The delay model moves starts. Extending the task requires a duration assumption."""
    # A late activity could have started on time. Ask for the premise before
    # considering whether a phrase like "before handback" requests progress.
    if re.search(r"\bact-5a-\d+\b", text) and re.search(
            r"\b(?:is|was|runs?) (?:\d+ (?:shifts?|days?|hours?) late|late (?:by )?\d+ (?:shifts?|days?|hours?))\b", text):
        return True
    return (re.search(r"\b(?:finish(?:es|ed|ing)?|end(?:s|ed|ing)?|complet(?:e[ds]?|ing|ion)|duration|"
                      r"done|clos(?:es?|ed|ing) out|wrap(?:s|ping|ped)? up|tak(?:es?|ing) longer)\b", text)
            and re.search(r"\b(?:late[rs]?|behind|slip\w*|delay\w*|move\w*|push\w*|extended|extra|more|longer)\b", text)
            and re.search(r"\b(?:if|suppose|assume|act-5a-\d+|\d+ (?:shifts?|days?|hours?) (?:late|later|longer)|"
                          r"\d+ (?:extra|more|additional) (?:shifts?|days?|hours?))\b", text))


def delay_correction(text: str) -> bool:
    return bool(network.DELAY_CORRECTION.fullmatch(normalized(text)))


def _start_premise(text, task, previous):
    """Only a delay to the activity itself or its start can move the network."""
    if previous.get("delay_hours") and network.DELAY_CORRECTION.fullmatch(text):
        return True
    # Bind the amount to the stated cause. A question about startup, signoff
    # or another consequence cannot supply the start date of the activity.
    premise = network.delay_premise(text)
    key = task["activity_id"].lower()
    if key not in premise:
        # delayed_task already resolved exactly one activity from the issued
        # name or the earlier question. Verify the words of the premise too.
        names = set(re.findall(r"[\w-]+", task["name"].lower()))

        def resolve_name(match):
            if set(match["name"].split()) <= names:
                return match["prefix"] + key
            return match[0]

        # Preserve the command and any start qualifier. Only the noun
        # between the command and its offset can identify the activity.
        premise = re.sub(
            r"^(?P<prefix>(?:(?:we )?(?:delay|postpone|push back) )?(?:(?:the )?start of )?"
            r"(?:the )?(?:(?:activity|task) )?)(?P<name>[\w-]+(?: [\w-]+)*?)"
            r"(?= (?:is|starts?|slips?|by|for)\b)", resolve_name, premise)
    subject = rf"(?:(?:the |that |same )?(?:(?:activity|task) )?{key}|it|{ACTIVITY_NOUN})"
    target = rf"(?:{subject}|(?:the )?start of {subject}|{subject}(?:['’]s)? start|its start)"
    amount = r"\d+ (?:days?|hours?|shifts?)"
    moved = rf"(?:slips?|(?:is |was )?(?:delayed|postponed|pushed back))(?: by| for)? {amount}"
    start = rf"starts? (?:{amount} (?:late|later)|(?:late|later)(?: by)? {amount})"
    command = rf"(?:we )?(?:delay|postpone|push back) {target}(?: by| for)? {amount}"
    return bool(re.fullmatch(rf"(?:{target} {moved}|{subject} {start}|{command})", premise))


def delay(e: Evidence, out: Result, previous, tag=None):
    text = normalized(e.q.question)
    schedule = e.schedule
    if not schedule["schedule_available"]:
        raise EvidenceUnavailable("No schedule is available at this date and access.")
    aid = None if EVENT_DURATION.search(text) else network.delayed_task(schedule, text, previous, tag)
    text = re.sub(r"\ban? ((?:extra |additional )?(?:day|hour|shift))\b", r"1 \1", text)
    units = DURATION.findall(text)
    if len(units) != 1 or not units[0][0].isdigit() or not 0 < int(units[0][0]) <= 672:
        raise EvidenceUnavailable("Give one positive delay in hours, shifts or days.")
    n, unit = units[0]
    _one_change(text, int(n))
    _later(text, previous.get("delay_hours"))
    step = schedule.get("shift_hours")
    if unit == "shift" and not step:
        raise EvidenceUnavailable("No issued shift length is available.")
    hours = int(n) * {"hour": 1, "day": 24, "shift": step}[unit]
    if hours > 672:
        raise EvidenceUnavailable("Test a delay of up to 28 days.")
    if not aid:
        if not re.search(r"\b(outage|turnaround|restart|shutdown|downtime|lpo|slippage)\b", text):
            raise EvidenceUnavailable("Name a schedule activity or specify that the entire outage moves.")
        network.exposure(out, schedule, hours, "the change")
        return
    task = next(t for t in schedule["activities"] if t["activity_id"] == aid)
    if not _start_premise(text, task, previous):
        raise EvidenceUnavailable("Give a later start for the activity. A missed milestone alone cannot establish one.")
    network.delay_activity(schedule, out, aid, hours, text)


def _supply_basis(text, item, tag, previous):
    """Resolve both the required part and the dated milestone before applying the offset."""
    if previous and re.fullmatch(
            r"(?:(?:and|now|make it|how about|what if|what about) )?\d+ days?(?: instead)?[.!?]*", text):
        return previous["basis"]
    anchor = re.compile(
        r"\b(?:after|relative to|from|against|past|beyond) (?:the )?"
        rf"{DELIVERY_DATE}\b")
    matches = list(anchor.finditer(text))
    if len(matches) > 1:
        raise EvidenceUnavailable("Use one reference date, either the supplier promise or the step need date.")
    if previous and not matches and re.search(r"\b(?:later|more|another|additional|extra|further)\b", text):
        raise EvidenceUnavailable("Give the total delay from the supplier promise or the step need date. "
                                  "A further delay could start from the previous trial arrival.")
    # A correction to the same order retains its milestone. A new,
    # explicit date basis always takes precedence.
    if matches:
        basis = "need" if "need date" in matches[0]["when"] else "promise"
    elif previous.get("tag") == tag and re.search(r"\b(?:it|that|this|instead|same|now)\b", text):
        basis = previous["basis"]
    else:
        basis = "promise"
    rest = anchor.sub(" ", text)
    # A name may omit leading qualifiers such as the grade, but the
    # supplied words must identify this issued item, in order.
    description = item["name"].lower().removeprefix(tag.lower() + " ").split()
    names = [" ".join(description[i:]) for i in range(len(description))]
    names.extend([tag.lower(), item["po_number"].lower(), item["item_code"].lower()])
    rest = re.sub(r"\b(?:" + "|".join(map(re.escape, names)) + r")\b", " ", rest)
    rest = re.sub(r"\b\d+\s*days?\b", " ", rest)
    neutral = set("""what if happens suppose when would happen how about the is was does will our
        this selected required item spare part delivery material supplier purchase order for of on
        shipment arrives arrive arrived arriving slips slip slipped late later delayed delay by it that instead same now""".split())
    if set(re.findall(r"[\w-]+", rest)) - neutral:
        raise EvidenceUnavailable("Use the required item from this pack. Measure its delay from the supplier promise "
                                  "or the step need date.")
    return basis


def supplier(e: Evidence, out: Result, previous):
    text = normalized(e.q.question)
    days = _quantity(text, r"([\d.]+)\s*days?\b", 365)
    if not days:
        raise EvidenceUnavailable("Give a delay in whole days against the supplier promise.")
    _later(text, previous.get("tag"), supplier=True)
    kit, order = e.record("materials"), e.record("work_order")
    choices = [r for r in kit["lines"] if r["required"]]
    if len(choices) != 1 or kit["order_id"] != order["record_id"] or kit["revision_id"] != order["revision_id"]:
        raise EvidenceUnavailable("Select one issued requirement with a matching order and step need date.")
    r = choices[0]
    orders = set(re.findall(r"\bPO-REF-A-\d+-\d+\b", text.upper()))
    if orders and orders != {r["po_number"]}:
        raise EvidenceUnavailable("No dated step requirement is available for that purchase order.")
    tag = order["equipment_tag"]
    if (tag != previous.get("tag", e.q.tag) and tag not in text.upper()
            and r["po_number"] not in text.upper() and r["item_code"] not in text.upper()):
        raise EvidenceUnavailable("Name the purchase order or select the equipment with the issued step requirement.")
    basis = _supply_basis(text, r, tag, previous)
    _one_change(text.replace(r["name"].lower().removeprefix(tag.lower() + " "), "")
                    .replace(r["item_code"].lower(), ""), days)
    promised, need = _parse_aware_utc(r["promise_at_utc"]), _parse_aware_utc(r["need_at_utc"])
    if not promised or not need:
        raise EvidenceUnavailable("The promise and need timestamps must both be available.")
    out.assumptions = {"tag": tag, "basis": basis}
    label = "step need date" if basis == "need" else "supplier promise"
    arrival = (need if basis == "need" else promised) + timedelta(days=days)
    slack = (need - arrival).total_seconds() / 3600
    original = (need - promised).total_seconds() / 3600
    source = f"{kit['record_id']} · {r['po_number']} · {r['step_id']}"
    out.fact(f"{order['equipment_tag']} · {r['name']}. The promise has {original:g} h before the need date. "
             f"At {days} days after the {label}, the trial arrival is {abs(slack):g} h {'late' if slack < 0 else 'ahead of need'}.",
             source)
    out.table("Supply timing", ["Milestone", "UTC"], [
        ["Promise", promised.strftime("%b %d, %H:%M")], ["Trial arrival", arrival.strftime("%b %d, %H:%M")],
        ["Step needs it", need.strftime("%b %d, %H:%M")]], source,
        f"Trial arrival equals the {label} plus the assumed delay.")
    out.warn("Materials must confirm physical receipt and staging. A late step does not prove a later restart.")
