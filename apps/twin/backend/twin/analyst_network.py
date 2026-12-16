"""Answer planning questions from the dated PPC network without changing a single activity."""
from __future__ import annotations

from decimal import Decimal
import re

from twin.analyst_query import Result
from twin.analyst_selection import (
    excluded_rotation, planned_activity, schedule_point, schedule_rotation, schedule_selection, schedule_trade,
    separate_selection,
)
from twin.observable import EvidenceUnavailable
from twin.planning_quantities import SHIFT_POINT
from twin.planning_subject import ACTIVITY_NOUN, ACTIVITY_SUBJECT, activity_argument, roster_subject
from twin.unit5a_cpm import rotation, simulate, solve

LIMIT = ("PPC planning assumptions. The Lead Scheduler must confirm dates and crews. "
         "Operations must review handoffs and boundaries before work.")


def _issue(schedule):
    network = schedule.get("network")
    if not network:
        raise EvidenceUnavailable("I need matching PPC schedule, crew and dependency records for this date and role.")
    return network, f"{network['id']} · {schedule['baseline_id']}"


def _activity(text, prior):
    ids = set(re.findall(r"\bACT-5A-\d+\b", text.upper()))
    if len(ids) > 1:
        raise EvidenceUnavailable("Choose one scheduled activity to trace.")
    follow = activity_argument(text.lower()) or re.search(r"\bsame one\b", text, re.I)
    return next(iter(ids), prior.get("activity") if follow else None)


def delay_premise(text):
    """Name the affected activity from the cause, separately from its consequences."""
    # A conditional before the start change introduces its premise.
    # After a delay amount it introduces a consequence (“check if ...”).
    # Keep the original text for negation and multiple-change checks.
    parts = re.split(r"\b(?:if|suppose|assume|assuming)\b", text, maxsplit=1)
    offset = re.search(r"\b(?:\d+|\w+) (?:shifts?|hours?|days?)\b", parts[0])
    if offset and re.search(r"\b(?:delay\w*|slip\w*|postpone\w*|push back|starts?)\b", parts[0][:offset.start()]):
        premise = re.split(r",?\s+(?:and |then |and then )?(?:check|see|tell me|show me|find out|verify|"
                           r"determine|assess|confirm|report|evaluate)\b", text, maxsplit=1)[0]
    else:
        premise = parts[-1]
    premise = re.split(r",?\s+(?:(?:and|then) )?(?:what|which|would|will|how|does|can)\b", premise, maxsplit=1)[0]
    # Remove only a polite introduction. Keep qualifications, negations
    # and additional actions for the single-change check.
    return re.sub(r"^(?:(?:please|let['’]s|let us)[, ]+)+", "", premise.strip(" ,.!?"))


# Only a new amount may inherit the earlier direction and target.
DELAY_CORRECTION = re.compile(
    r"(?:(?:and|now|make (?:it|that)|how about|what if|what about) )?\d+ (?:days?|hours?|shifts?)(?: instead)?[.!?]*")


def delayed_task(schedule, text, prior, tag):
    """Require the named work to identify one issued activity before moving dates."""
    key = _activity(delay_premise(text), prior)
    if key:
        return _select(schedule, key, tag)[0]["activity_id"]
    if not tag and DELAY_CORRECTION.fullmatch(text):
        return prior.get("activity")
    rows = _select(schedule, None, tag)
    # Match terms actually used in names. Never manufacture a dependency from a tag.
    def words(s):
        return set(re.findall(r"[a-z]{3,}", s.lower())) - {
            "unit", "area", "critical", "path", "night", "shift", "the", "and", "via", "for",
        }
    terms = words(delay_premise(text)) & set().union(*(words(row["name"]) for row in schedule["activities"]))
    if terms:
        rows = [row for row in rows if terms <= words(row["name"])]
    if len(rows) == 1 and (terms or tag):
        return rows[0]["activity_id"]
    if tag or terms:
        choices = ", ".join(row["activity_id"] for row in rows)
        raise EvidenceUnavailable("Choose one scheduled activity." + (f" Matches include {choices}." if choices else ""))
    return None


def _select(schedule, key, tag):
    rows = schedule["activities"]
    if key:
        rows = [a for a in rows if a["activity_id"] == key]
    if tag:
        rows = [a for a in rows if tag in a["equipment_tags"]]
    if not rows:
        raise EvidenceUnavailable("No activity matches that selection in the issued schedule.")
    return rows


def _matches_work(task, text, current=None):
    """A dependency trace must respect the same assignment and calendar as the roster."""
    text = text.lower()
    trade = schedule_trade(text)
    turn = schedule_rotation(text)
    if "this shift" in text and current is None:
        raise EvidenceUnavailable("Give the shift number for that activity.")
    # A delay or a trial finish can mention "start" or "finish" without
    # asking for an activity on a particular shift.
    field, number = "shift", None
    if turn or re.search(r"\b(?:shift\s*#?\s*\d+|this shift)\b", text):
        field, number = schedule_point(text, current)
    if field != "shift" and task[f"current_{field}_shift"] != number:
        return False
    if number and turn and rotation(number) != turn:
        raise EvidenceUnavailable(f"Shift {number} is a {rotation(number)} shift. Check the shift number.")
    excluded = excluded_rotation(text, turn)
    if excluded and any(rotation(s) == excluded for s in task["scheduled_shifts"]):
        return False
    return (not trade or task["primary_craft"] == trade) and any(
        (not number or number == s) and (not turn or rotation(s) == turn) for s in task["scheduled_shifts"])


def _check_target(schedule, key, text, tag=None, current=None):
    task, = _select(schedule, key, tag)
    selection = schedule_selection(text)
    if not selection.matches(task, task["is_critical"]) or not _matches_work(task, text, current):
        raise EvidenceUnavailable(f"{key} does not match the selected area, path, trade or shift.")
    return task


def _span(slot):
    if slot.last - slot.first + 1 != len(slot.load):
        return ", ".join(map(str, slot.load))
    return f"{slot.first} to {slot.last}"


def _link_subjects(text, key, tag):
    """Separate 'critical successors of X' from 'successors of critical X'."""
    direction = re.search(r"\b(?:predecessors?|successors?|depends? on)\b", text)
    if not direction:
        return text, tag, "", None
    # Modifiers in the noun phrase before "of X" describe the neighbors.
    # A trailing plural relative clause also refers to those neighbors.
    anchor = re.search(r"\b(?:of|for|to) (?=[^?]*\b(?:act-5a-\d+|it)\b)", text[direction.end():])
    split = direction.end() + anchor.start() if anchor else text.find(key.lower())
    if split < direction.start():
        split = len(text)
    parts = re.split(r"\b(?:(?:that|which) )?(?=(?:are|have|work|working|start|begin|finish|end)\b)",
                     text[split:], maxsplit=1)
    subject = parts[0]
    neighbors = " ".join([text[:split], *parts[1:]])
    if tag and tag.lower() in neighbors:
        return subject, None, neighbors, tag
    return subject, tag, neighbors, None


SHIFT_COUNT = re.compile(r"\b(?:count|how many|number of) (?:the )?(?:(?:scheduled|working) )?shifts?\b")
SCHEDULED_ACTIVITY = re.compile(
    rf"(?:(?:when|(?:on )?(?:which|what) shifts?|how many (?:working )?shifts?) (?:does|will|is) ({ACTIVITY_SUBJECT}) "
    r"(?:scheduled(?: (?:on|for|during))?|(?:scheduled to )?"
    r"(?:(?P<milestone>start|finish|end|begin)|work(?:ing)?|run(?:ning)?)(?: (?:on|during|in))?)|"
    rf"how many (?:working )?shifts does ({ACTIVITY_SUBJECT}) have|"
    r"(?:(?:what|which) are the|count(?: the)?|(?:what is )?(?:the )?number of|how many) "
    rf"(?:(?:working|scheduled) )?shifts (?:are )?(?:scheduled )?(?:on|for|worked by) ({ACTIVITY_SUBJECT}))[.?!]*", re.I)


FLOAT_OPTIONS = re.compile(
    r"(?:which|what) (?:scheduled )?(?:tasks|activities) (?:may|could|can|might) slip "
    r"without (?:moving|delaying|affecting) (?:the )?(?:planned )?handback[.?!]?", re.I)

_LINK_DET = r"(?:its|the|any|direct|their|these|those)"
_LINK_NOUN = r"(?:predecessors?|successors?|dependenc(?:y|ies))"
_NEG_LINK_PHRASE = re.compile(
    rf"(?:[,;.?!]\s*)?(?:\b(?:and|but)\s+)?\b(?:not|no|without|except)\b(?:\s+{_LINK_DET})*\s+{_LINK_NOUN}"
    rf"(?:\s*(?:,?\s*(?:and|or|nor)\s+|,\s*)(?:{_LINK_DET}\s+)*{_LINK_NOUN})*\b",
    re.I,
)
_PREDECESSOR_WORDS = frozenset({"predecessor", "predecessors"})
_SUCCESSOR_WORDS = frozenset({"successor", "successors"})
_DEPEND_WORDS = frozenset({"depend", "depends"})
_DEPENDENCY_WORDS = frozenset({"dependency", "dependencies"})
_ALL_LINK_WORDS = _PREDECESSOR_WORDS | _SUCCESSOR_WORDS | _DEPEND_WORDS | _DEPENDENCY_WORDS


def strip_negated_link_phrases(text: str) -> str:
    cleaned = _NEG_LINK_PHRASE.sub(" ", text.lower())
    cleaned = re.sub(r"\s+([,;.?!])", r"\1", " ".join(cleaned.split())).strip()
    return re.sub(r"([.?!])[.?!]+", r"\1", cleaned)


def has_positive_link_cue(text: str, words: frozenset[str] = _ALL_LINK_WORDS) -> bool:
    """Return True when an exact positive dependency-link word remains after removing negated link phrases."""
    cleaned = strip_negated_link_phrases(text)
    return any(tok.strip(".,?!:;()[]\"'") in words for tok in cleaned.split())


def path(e, out: Result, previous, tag):
    schedule = e.schedule
    network, ref = _issue(schedule)
    text = e.q.question.lower()
    key = _activity(text, previous if not tag else {})
    if key and key.lower() not in text:
        text = re.sub(rf"\b{ACTIVITY_NOUN}\b", key.lower(), text)
    neg_text = " ".join(m.group(0) for m in _NEG_LINK_PHRASE.finditer(text))
    exclude_before = bool(re.search(r"\bpredecessors?\b", neg_text))
    exclude_after = bool(re.search(r"\bsuccessors?\b", neg_text))
    exclude_deps = bool(re.search(r"\bdependenc(?:y|ies)\b", neg_text))
    text = strip_negated_link_phrases(text)
    before = has_positive_link_cue(text, _PREDECESSOR_WORDS)
    after = has_positive_link_cue(text, _SUCCESSOR_WORDS)
    relation = re.search(r"\bdepends? on\b", text) if has_positive_link_cue(text, _DEPEND_WORDS) else None
    if relation:
        # In "For X, what depends on it?" the object of "on" repeats X.
        # A pronoun in a different clause cannot supply that object.
        anchor = r"\b(?:act-5a-\d+|it|(?:this|that) (?:task|activity))\b"
        tail = text[relation.end():].strip()
        target = re.match(rf"(?:the )?(?:(?:task|activity) )?{anchor}", tail)
        if (before or after or re.search(r"\bdepends? on\b", tail)
                or re.search(anchor, tail[target.end():] if target else tail)
                or re.search(r"\b(?:and|then) (?:who|what|how|which|when|where|show|list)\b", text)):
            raise EvidenceUnavailable("Ask about one dependency at a time.")
        after = bool(target)
        before = not after and bool(re.search(anchor, text[:relation.start()]))
        if not (before or after):
            raise EvidenceUnavailable("Name the activity that you want to trace.")
    if re.fullmatch(
        rf"(?:show |list )?(?:the )?{_LINK_NOUN}(?:\s+and\s+(?:the\s+)?{_LINK_NOUN})*[.!?]?",
        text,
    ):
        key = previous.get("activity")
    dependency = re.search(r"\bdependenc(?:y|ies)\b", text) if has_positive_link_cue(text, _DEPENDENCY_WORDS) else None
    if (before or after or relation or dependency) and not key:
        raise EvidenceUnavailable("Name an activity ID to trace the requested links.")
    plan = solve(network, schedule)
    step = schedule["shift_hours"]
    if not key:
        # A conditional start delay asks about positive network float.
        # It says nothing about the likelihood of a delay.
        flexible = FLOAT_OPTIONS.fullmatch(text)
        selection = schedule_selection("non-critical" if flexible else text)
        if flexible:
            out.warn("Float applies to one later start at a time. Check each change against permits and staffing.")
        selected = _select(schedule, None, tag)
        if selection.critical is None and not tag:
            selected = [a for a in selected if plan[a["activity_id"]].float_shifts == 0]
        rows = []
        for a in selected:
            slot = plan[a["activity_id"]]
            if selection.matches(a, slot.float_shifts == 0) and _matches_work(a, e.q.question, e.q.shift):
                rows.append([a["activity_id"], _span(slot), ", ".join(slot.drivers) or "Start",
                             str(slot.float_shifts * step), str(a["total_float_hours"])])
        location = " " + selection.location if selection.area else ""
        if selection.critical is False:
            location += " off the critical path"
        out.fact(f"{len(rows)} matching activities{location}. Handback is planned for the end of shift "
                 f"{plan[network['handback_activity']].last}. An activity with zero calculated float "
                 "can move that date.", ref)
        if rows:
            out.table("Route to handback", ["Activity", "Shifts", "Driving task", "Float (h)", "Listed (h)"],
                      rows, ref, "Calculated float measures how late work can start before handback moves. "
                      "Listed float is the scheduler’s estimate.", [r[0] for r in rows])
        out.follow = ["What if ACT-5A-100 slips by 2 shifts?", "What if we lose two scaffolding crews?"]
    else:
        subject, target_tag, neighbors, peer_tag = _link_subjects(text, key, tag)
        if neighbors or dependency:
            for phrase, equipment in ((subject, target_tag), (neighbors, peer_tag)):
                _, rest = separate_selection(phrase)
                planned_activity(rest, equipment, link=True)
        task = _check_target(schedule, key, subject, target_tag, e.q.shift)
        slot = plan[key]
        out.assumptions = {"activity": key}
        out.fact(f"{key} · {task['name']}. Shifts {_span(slot)}. Calculated float is {slot.float_shifts * step} h. "
                 f"The scheduler lists {task['total_float_hours']} h.", ref)
        want_before = (before or (not after and not exclude_deps)) and not exclude_before
        want_after = (after or (not before and not exclude_deps)) and not exclude_after
        links = [r for r in network["links"]
                 if (key == r["successor"] and want_before)
                 or (key == r["predecessor"] and want_after)]
        if neighbors:
            selection = schedule_selection(neighbors)
            peers = {a["activity_id"] for a in schedule["activities"]
                     if (not peer_tag or peer_tag in a["equipment_tags"])
                     and selection.matches(a, a["is_critical"]) and _matches_work(a, neighbors, e.q.shift)}
            links = [r for r in links if peers & ({r["predecessor"], r["successor"]} - {key})]
        label = "Predecessors" if want_before and not want_after else "Successors" if want_after and not want_before else "Direct dependencies"
        if "depend" in text and label != "Direct dependencies":
            label = "Direct dependencies · " + label.lower()
        rows = [[l["predecessor"], l["successor"], l["kind"], str(l["lag"]), l["reason"]] for l in links]
        if rows:
            out.table(label, ["Before", "After", "Link", "Lag", "Reason"], rows, ref,
                      "FS waits for finish. SS counts from start. Lag is in elapsed shifts. "
                      "Partial handoffs can also require a minimum amount of work.", [key])
        elif not want_before and not want_after:
            out.fact(f"The question excluded every link direction for {key}.", ref)
        else:
            out.fact(f"No matching {label.lower()} for {key}.", ref)
        out.follow = [f"What if {key} slips by 2 shifts?", f"Which crews cover {key}?"]
    if not key or any(h["activity_id"] == key for h in network["source_holds"]):
        out.fact("Operations hold. Three blind installations start before the sweep finishes. "
                 "The dates reproduce the issued schedule only.", ref)
    out.warn(LIMIT)


def _shift_selector(text, *, allow_rotation=False):
    shift = re.search(r"\bshift\s*#?\s*(\d+)\b", text)
    # A number left after resolving the named identifiers could be another
    # shift. Never substitute the displayed shift for an unrecognized one.
    remainder = text[:shift.start()] + " " + text[shift.end():] if shift else text
    remainder = re.sub(r"\b(?:act-5a-\d+|510-[a-z]|[a-z]{1,2}-\d{4}[a-z]?|5a|t-\d+|\d{4}-\d{2}-\d{2})\b", "", remainder)
    if re.search(r"\d", remainder):
        raise EvidenceUnavailable("Name one shift using its number, for example shift 24.")
    number = int(shift[1]) if shift else None
    requested = schedule_rotation(text)
    if requested and not number and not allow_rotation:
        raise EvidenceUnavailable("Give a shift number or an activity to see that rotation.")
    if requested and number and rotation(number) != requested:
        raise EvidenceUnavailable(f"Shift {number} is a {rotation(number)} shift. Check the shift number.")
    return number, requested


def roster(e, out: Result, previous, tag):
    schedule = e.schedule
    network, ref = _issue(schedule)
    text = roster_subject(e.q.question.lower())
    key = _activity(text, previous if not tag else {})
    if re.search(r"\b(?:start|finish|end|begin)(?:s|es|ing)?\b", text):
        raise EvidenceUnavailable("The roster gives working shifts. Ask when a specific task starts or finishes.")
    # "Show the shift 26 crew roster" has a date. Only a remaining
    # shift noun asks for the inverse mapping from crews to dates.
    if re.search(r"\b(?:what|which|how many|list|show) (?:the )?(?:working )?shifts?\b", SHIFT_POINT.sub(" ", text)):
        raise EvidenceUnavailable("Name a scheduled activity for its working shifts, or a shift number for the crew list.")
    number, requested = _shift_selector(text, allow_rotation=bool(key or tag))
    if not key and activity_argument(text):
        raise EvidenceUnavailable("Name the activity for that crew assignment.")
    if number is None and ("this shift" in text or not key and not tag):
        number = e.q.shift
    trade = schedule_trade(text)
    selected = _select(schedule, key, tag)
    selection = schedule_selection(text)
    selected = [a for a in selected if selection.matches(a, a["is_critical"])]
    if not selected and (key or tag):
        raise EvidenceUnavailable(f"{key or tag} does not match the area or critical path filter. Check the selection.")
    teams = {t["activity_id"]: t["assignments"] for t in network["tasks"]}
    rows = []
    for a in selected:
        aid = a["activity_id"]
        for crew in teams[aid]:
            if trade and crew["trade"] != trade:
                continue
            if requested and crew["rotation"] != requested:
                continue
            if number and (number not in a["scheduled_shifts"] or rotation(number) != crew["rotation"]):
                continue
            rows.append([aid, crew["crew_id"], crew["rotation"], crew["trade"], str(crew["people"])])
    label = f"Shift {number}" if number else key or tag
    if number and text != e.q.question.lower():
        label += f" · {rotation(number)} rotation"
    if selection.area:
        label += f" · {selection.location}"
    if selection.critical is not None:
        label += " · critical work" if selection.critical else " · non-critical work"
    if requested:
        label += f" · {requested} rotation"
    if trade:
        label += f" · {trade}"
    if key:
        out.assumptions = {"activity": key}
    if not rows:
        out.fact(f"{label} · no crew scheduled for {key or tag or 'this selection'}.", ref)
    else:
        noun = "assignment" if len(rows) == 1 else "assignments"
        out.fact(f"{label} · {len(rows)} planned crew {noun}. {network['crew_basis']}", ref)
        out.table("Planned coverage", ["Activity", "Crew", "Rotation", "Trade", "People"], rows, ref,
                  "An assignment counts only on a working shift. Day and night crews rotate separately.",
                  [r[1] for r in rows])
        if number:
            trades = {r[3] for r in rows}
            gaps = [g for g in network["coverage_gaps"] if g["day"] == (number + 1) // 2 and g["trade"] in trades]
            for gap in gaps:
                out.fact(f"Day {gap['day']} · {gap['trade']} demand exceeds the cap by {gap['unfilled']} "
                         f"person-shifts across both rotations ({gap['demand']} required, {gap['cap']} available).", ref)
    out.warn(LIMIT)


def exposure(out, schedule, hours, reason):
    economics = schedule["economics"]
    if not economics or economics.get("lp_daily_outage_margin_usd") is None:
        out.warn("No issued outage margin is visible for this role and date.")
        return
    rate = Decimal(str(economics["lp_daily_outage_margin_usd"]))
    amount = rate * Decimal(hours) / 24
    out.fact(f"Conditional exposure is ${amount:,.2f} if {reason} extends the actual outage by {hours} h. "
             f"The daily margin is ${rate:,.2f}.", economics["source_artifact"])
    out.warn("Illustrative lost margin only. The schedule does not establish the restart change.")


def _new_area_overlaps(schedule, network, trial):
    """Screen each new working shift against fixed neighboring windows.

    Assigned resources and permit checks have their own expiry review.
    The plan's hazard-specific clash rules answer a different question.
    """
    windows = [(obj["object_id"], obj.get("affected_areas") or [obj["area"]],
                obj["active_start_shift"], obj["active_end_shift"]) for obj in schedule["logistics_objects"]]
    windows.extend((p["permit_id"], [p["area"]], p["start_shift"], p["end_shift"]) for p in schedule["permits"])
    assigned = {t["activity_id"]: set(t["resources"]) for t in network["tasks"]}
    for permit, tasks in network["permit_checks"].items():
        for key in tasks:
            assigned[key].add(permit)

    rows = []
    for activity in schedule["activities"]:
        key, area = activity["activity_id"], activity["area"]
        added = sorted(set(trial[key].load).difference(activity["scheduled_shifts"]))
        if not added:
            continue
        for record, areas, start, end in windows:
            if area in areas and record not in assigned[key]:
                shifts = [str(shift) for shift in added if start <= shift <= end]
                if shifts:
                    rows.append([key, record, area, ", ".join(shifts)])
    return rows


def _checks(out, schedule, network, result, ref):
    trial = result.windows
    holds = sorted(result.holds, key=lambda r: r["existing"])
    if holds:
        out.fact(f"{len(holds)} reviews remain open. "
                 f"Check {holds[0]['id']} with the {' and '.join(holds[0]['reviewers'])}.", ref)
        rows = []
        for item in holds:
            shifts = ", ".join(map(str, item["shifts"])) or "No overlap"
            if item["existing"] and item["issued_shifts"] != item["shifts"]:
                shifts += " · originally " + ", ".join(map(str, item["issued_shifts"]))
            rows.append([item["id"], item["activity_id"], shifts, item["reason"], " and ".join(item["reviewers"])])
        out.table("Reviews required", ["Record", "Activity", "Shifts", "Reason", "Review with"], rows, ref,
                  "Permits, routes and logistics keep their original dates. Moving work does not close an issued review.",
                  [r["id"] for r in holds])
    gaps = result.coverage_gaps
    prior = network["coverage_gaps"]
    changes = [[str(g["day"]), g["trade"], str(g["unfilled"] - g["change"]), str(g["unfilled"])]
               for g in gaps if g["change"]]
    if changes:
        out.table("Changes in staffing shortages", ["Day", "Trade", "Plan", "Trial"], changes, ref,
                  "Unfilled person-shifts across both rotations. Zero means the shortage clears. "
                  "Outside the event, capacity is unknown.")
    extra = _new_area_overlaps(schedule, network, trial)
    if extra:
        out.table("New overlaps to review", ["Activity", "Fixed record", "Area", "Added shifts"], extra, ref,
                  "New working shifts in a logistics area or a draft permit’s area during its fixed window. "
                  "Excludes assigned resources and required permits. An overlap alone cannot establish a physical clash.",
                  [key for row in extra for key in row[:2]])
    open_gaps = sum(g["unfilled"] > 0 for g in gaps)
    out.warn(f"{len(prior)} daily trade limits already exceeded. {open_gaps} in the trial within the issued window. "
             "No automatic reallocation, permit extension or clearance.")


def _show_trial(schedule, out, network, ref, base, result):
    trial = result.windows
    finish = network["handback_activity"]
    slip = trial[finish].last - base[finish].last
    step = schedule["shift_hours"]
    moved = [k for k in base if trial[k].load != base[k].load]
    if slip:
        out.fact(f"Handback moves from shift {base[finish].last} to {trial[finish].last}, "
                 f"{slip * step} hours later. Staffing after shift {schedule['total_shifts']} needs confirmation.", ref)
        exposure(out, schedule, slip * step, "the handback delay")
    else:
        out.fact(f"Handback stays at shift {base[finish].last}. The calculated delay adds no outage hours.", ref)
    out.table("Affected activities", ["Activity", "Plan", "Trial", "Finish change"],
              [[key, _span(base[key]), _span(trial[key]), f"+{trial[key].last - base[key].last} shifts"] for key in moved],
              ref, "Working shifts, with gaps shown separately. Other activities keep their durations.", moved)
    _checks(out, schedule, network, result, ref)
    out.warn(LIMIT)


def delay_activity(schedule, out: Result, key: str, hours: int, text: str):
    network, ref = _issue(schedule)
    task = _check_target(schedule, key, text)
    step = schedule["shift_hours"]
    if not step or hours % step:
        raise EvidenceUnavailable("Use a delay in whole scheduled shifts for an individual activity.")
    base = solve(network, schedule)
    trial = simulate(network, schedule, delay=(key, hours // step))
    out.assumptions = {"activity": key, "delay_hours": hours}
    out.fact(f"{key} · move the start by {hours} h, then take the next working shift. "
             f"The network gives {base[key].float_shifts * step} h of float before handback moves. "
             f"The scheduler lists {task['total_float_hours']} h.", ref)
    _show_trial(schedule, out, network, ref, base, trial)
    out.follow = [f"Show dependencies for {key}", f"Who is assigned to {key}?"]


def crew_loss(schedule, out: Result, trade, crews, text, tag, pattern):
    network, ref = _issue(schedule)
    candidates = [t for t in network["tasks"] if t.get("reduced_coverage")
                  and t["assignments"][0]["trade"] == trade]
    if len(candidates) != 1:
        return False
    task, = candidates
    rule = task["reduced_coverage"]
    key = task["activity_id"]
    if _activity(text, {}) not in (None, key):
        raise EvidenceUnavailable("The named task has no issued productivity assumption for this trade.")
    # The loss can apply only at night on a task with both rotations.
    # The validated loss pattern already owns that qualifier.
    scope = re.sub(r"\b(?:without (?=\d+ )|only\b)", "", text)
    _check_target(schedule, key, scope, tag)
    base = solve(network, schedule)
    trial = {}
    try:
        for rotation_name in (("day", "night", "both") if pattern == "both" else (pattern,)):
            trial[rotation_name] = simulate(network, schedule, loss=(key, crews, rotation_name))
    except ValueError as exc:
        raise EvidenceUnavailable(str(exc)) from exc
    out.fact(f"{key} · assume {crews} of {rule['crews_per_shift']} crews unavailable on "
             f"{'both rotations' if pattern == 'both' else 'the ' + pattern + ' rotation'} until completion. "
             f"{rule['people_per_crew']} people per crew. {rule['basis']}", ref)
    if len(trial) > 1:
        out.table("If only one rotation loses crews", ["Loss on", "Finish shift", "Handback shift"],
                  [[name, str(result.windows[key].last), str(result.windows[network["handback_activity"]].last)]
                   for name, result in trial.items()], ref,
                  "Each row uses the same lost crew count per affected shift. The details below use both rotations.")
    _show_trial(schedule, out, network, ref, base, trial[pattern])
    out.follow = [f"What if we lose {crews} scaffolding crews on nights only?", f"Show dependencies for {key}"]
    return True


TRIAL_FINISH = re.compile(r"\b(?:new|trial|proposed) finish\b|^when will (.+?) (?:now finish|finish now)[?.!]*$")


def _finish_target(schedule, network, text, prior, tag):
    """An unnamed finish inherits the trial. A named finish must resolve independently."""
    # A trial lookup only selects an output. It cannot introduce a new
    # intervention or turn a planned handback date into a restart claim.
    match = TRIAL_FINISH.search(text)
    target = match[1]
    if not target:
        lookup = re.fullmatch(
            r"(?:show(?: me)? |what(?: is|['’]s) |give me )?(?:the |its )?(?:new|trial|proposed) finish"
            r"(?: date| time)?(?: (?:of|for) (.+?))?[.!?]*", text)
        if not lookup:
            raise EvidenceUnavailable("Ask about the previous trial or give a new start delay separately.")
        target = lookup[1] or ""
    if not tag and target in {"", "it", "that task", "that activity"}:
        return prior
    if re.fullmatch(r"(?:the )?(?:handback|handoff)(?: date| time)?", target):
        return network["handback_activity"]
    if re.fullmatch(r"(?:(?:task|activity) )?act-5a-\d+", target):
        return _activity(target, {})
    if re.search(r"\b(?:and|or|if|after|before|restart|shift|shifts|hours?|days?|delay\w*)\b|[,/&]", target):
        raise EvidenceUnavailable("Name one activity for the previous trial. Test another delay separately.")
    words = set(re.findall(r"[a-z0-9]+", target)) - {"the", "activity", "task", "job"}
    rows = [r["activity_id"] for r in _select(schedule, None, tag)
            if words and words <= set(re.findall(r"[a-z0-9]+", r["name"].lower()))]
    if len(rows) != 1:
        choices = " Matches include " + ", ".join(rows) + "." if rows else ""
        raise EvidenceUnavailable("Name one activity ID for the proposed finish." + choices)
    return rows[0]


def timing(e, out, shift, previous, tag):
    from datetime import timedelta
    from twin.observable import _parse_aware_utc

    schedule = e.schedule
    step = schedule.get("shift_hours")
    start = _parse_aware_utc(schedule.get("window_start_utc"))
    if not start or not step or not schedule["schedule_available"]:
        raise EvidenceUnavailable("No issued outage calendar for this date and role.")

    def at(boundary):
        return (start + timedelta(hours=boundary * step)).strftime("%d %b %Y %H:%M UTC")

    text = e.q.question.lower()
    ref = schedule["baseline_id"]
    if dated := SCHEDULED_ACTIVITY.fullmatch(text):
        named = re.search(r"\bact-5a-\d+\b", next(subject for subject in dated.groups() if subject))
        if not named and previous.get("delay_hours"):
            raise EvidenceUnavailable("Ask for the trial finish or give the activity ID for its issued dates.")
        key = named[0].upper() if named else previous.get("activity")
        if not key:
            raise EvidenceUnavailable("Name one scheduled activity for its issued dates.")
        task, = _select(schedule, key, tag)
        shifts = task["scheduled_shifts"]
        first, last = task["current_start_shift"], task["current_finish_shift"]
        base_start, base_end = task["baseline_start_shift"], task["baseline_finish_shift"]
        slip = task["slip_shifts"]
        change = ("unchanged" if not slip else
                  f"{abs(slip)} shift{'s' if abs(slip) != 1 else ''} {'later' if slip > 0 else 'earlier'}")
        workload = ""
        if SHIFT_COUNT.search(text):
            # The schedule has one current start and one current finish,
            # even when work spans several disjoint shifts.
            if boundary := dated["milestone"]:
                kind = "start" if boundary in ("start", "begin") else "finish"
                workload = f"1 {kind} shift. "
            else:
                workload = f"{len(shifts)} working shift{'s' if len(shifts) != 1 else ''}. "
        out.fact(f"{key} is scheduled to start on shift {first} and finish on shift {last}. {workload}"
                 f"Compared with baseline shift {base_end}, the finish is {change}.", ref)
        out.table("Issued activity dates",
                  ["Activity", "Baseline shifts", "Current shifts", "Finish change (shifts)",
                   "Current start (UTC)", "Current finish (UTC)", "Working shifts"],
                  [[key, f"{base_start}–{base_end}", f"{first}–{last}", f"{slip:+d}",
                    at(first - 1), at(last), ", ".join(map(str, shifts))]], ref,
                  "Only listed shifts count as working time.", [key])
        out.assumptions = {"activity": key}
    elif TRIAL_FINISH.search(text):
        key = previous.get("activity")
        hours = previous.get("delay_hours")
        if not key or not hours:
            raise EvidenceUnavailable("Run one activity delay first.")
        network, ref = _issue(schedule)
        changed = simulate(network, schedule, delay=(key, hours // step))
        # The intervention stays fixed. A pronoun selects the last result
        # inspected, even when that result is downstream of the delayed job.
        target = _finish_target(schedule, network, text, previous.get("finish_target", key), tag)
        _check_target(schedule, target, text, tag, shift)
        slot = changed.windows[target]
        out.fact(f"{target} · the proposed finish is shift {slot.last}, {at(slot.last)}. "
                 f"{len(changed.holds)} reviews remain open.", ref)
        out.assumptions = {**previous, "finish_target": target}
        out.warn(LIMIT)
    elif "shift" in text and "duration" not in text:
        if "remain" in text:
            raise EvidenceUnavailable("Remaining work needs actual progress. This view has the issued plan only.")
        specified, _ = _shift_selector(text)
        if specified is None and not re.search(r"\b(?:this|the selected) shift\b", text):
            raise EvidenceUnavailable("Name one shift using its number, for example shift 24.")
        shift = specified or shift
        out.fact(f"Shift {shift} runs from {at(shift - 1)} to {at(shift)}.", ref)
    else:
        n = schedule["total_shifts"]
        out.fact(f"The planned outage spans {n} shifts of {step} hours ({n * step / 24:g} days). "
                 f"{at(0)} to {at(n)}.", ref)
    if re.search(r"\blpo\b|lost (?:profit|margin)|daily margin", text):
        economics = schedule["economics"]
        daily = economics.get("lp_daily_outage_margin_usd")
        total = economics.get("planned_total_lpo_usd")
        if daily is None or total is None:
            out.warn("The outage margin is unavailable for this role and date.")
        else:
            out.fact(f"The planning case uses ${daily:,.2f} per day and ${total:,.2f} for the full window.",
                     economics["source_artifact"])
            out.warn("This is illustrative exposure. Actual production loss is unknown.")
    out.warn("These are planned dates. No live progress is implied.")


def resources(e, out):
    schedule = e.schedule
    network, ref = _issue(schedule)
    activities = {a["activity_id"]: a for a in schedule["activities"]}
    if "crane" in e.q.question.lower():
        for item in schedule["logistics_objects"]:
            if item["type"] == "crane":
                jobs = [t["activity_id"] for t in network["tasks"] if item["object_id"] in t["resources"]]
                if jobs:
                    out.fact(f"{item['object_id']} · {', '.join(jobs)}. "
                             f"Planned window {item['active_start_shift']} to {item['active_end_shift']}.", ref)
        out.warn("A shared resource can constrain the plan. A listed slot is not a lift clearance.")
        return
    tasks = [t for t in network["tasks"] if "critical" not in e.q.question.lower()
             or activities[t["activity_id"]]["is_critical"]]
    without = [t["activity_id"] for t in tasks if not t["assignments"]]
    out.fact(f"{len(tasks)} scheduled activities checked. {len(without)} have no crew assignment. "
             f"The plan still has {len(network['coverage_gaps'])} daily trade shortages.", ref)
    out.warn("The network covers scheduled activities. It cannot verify a crew for each individual work request.")
    out.follow = ["Which trades are overloaded on day 9?"]
