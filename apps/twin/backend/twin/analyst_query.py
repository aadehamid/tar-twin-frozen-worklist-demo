"""Small read algebra over authorized projections. No expression language or database access."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from twin.planning_evidence import Brief


MAX_CONDITIONS = 7

# A number can be ranked without being additive. Never total dates, rates, scores or percentages.
ADDITIVE = frozenset({"hours", "cost", "gap", "headroom", "excess", "planned_hours", "actual_hours",
                      "variance_hours", "balance_hours", "planned_cost", "actual_cost", "variance_cost", "balance_cost"})


class InvalidRead(ValueError):
    """A proposed operation has no meaning on this source."""


class SizeMismatch(InvalidRead):
    """A stated number of jobs or tasks disagrees with the selected evidence."""


@dataclass(frozen=True)
class Ranking:
    where: tuple[str, ...]
    measure: str
    descending: bool
    limit: int
    include_ties: bool = False
    by: str = ""
    op: str = ""


class Read(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    source: str = Field(pattern=r"^[a-z_]{1,24}$")
    op: Literal["list", "count", "sum", "avg", "max", "min"] = "list"
    measure: str = Field(default="", pattern=r"^[a-z_]{0,24}$")
    by: str = Field(default="", pattern=r"^[a-z_]{0,24}$")
    where: list[str] = Field(default_factory=list, max_length=MAX_CONDITIONS)
    limit: int = Field(default=8, ge=1, le=30)
    order: Literal["asc", "desc"] = "desc"
    # Semi-join against matching keys of the preceding read, without duplicating its rows.
    link: Literal["", "tag", "area", "activity", "request"] = ""
    # Only the server can restrict a follow-up to earlier leaders or a ranked subset.
    # These recipes stay out of both the provider schema and its response.
    _explicit_rank: bool = PrivateAttr(False)
    _leading_groups: bool = PrivateAttr(False)
    _within: tuple[Ranking, ...] = PrivateAttr(())
    # A count can narrow the selected jobs without replacing the input
    # list for the next measure. Empty filters still mean a valid input.
    _count_basis: tuple[str, ...] | None = PrivateAttr(None)
    # Whole-list requests affect presentation, never the provider's
    # ranking limit. Check a stated size against this read's selection.
    _all_rows: bool = PrivateAttr(False)
    _expected_size: int | None = PrivateAttr(None)
    _size_filters: tuple[str, ...] | None = PrivateAttr(None)
    _size_on_groups: bool = PrivateAttr(False)
    # "Of the top jobs, which use a scaffold?" ranks before the link.
    # "Top scaffold users" ranks after it. Preserve that order on replay.
    _link_after: int = PrivateAttr(0)
    # The second table may show evidence for the first. Preserve the
    # question's subject independently of the order the join executes.
    _supports_previous: bool = PrivateAttr(False)
    _single_record: bool = PrivateAttr(False)
    _events_requested: bool = PrivateAttr(False)
    _rank_by: str = PrivateAttr("")
    _own_extreme: bool = PrivateAttr(False)

    @property
    def sort_field(self) -> str:
        return self._rank_by or self.measure

    def keep_extreme(self, descending: bool, measure: str):
        """Retain the extremum as a filter so subsequent reads also include all ties."""
        if len(self._within) >= 5 or not measure:
            raise InvalidRead("Extreme ranking requires a measure and at most 5 nested rankings.")
        self._within += (Ranking(tuple(self.where), measure, descending, 1, include_ties=True),)
        self._own_extreme = True

    def shares_input(self, prior: Read) -> bool:
        """Can this measure and a sibling count start from the displayed records?"""
        if (self.source != prior.source or self.link or self.by or self._explicit_rank
                or self._single_record or self.op not in {"sum", "avg", "count"}):
            return False
        # Reuse follow() so a rank inherited from the previous turn is
        # distinct from one introduced by the current command.
        original = Read(source=prior.source)
        original.follow(prior)
        if self._within != original._within:
            return False
        # Sibling counts can partition the same input by a predicate.
        # A sum on a newly filtered subset would leave two possible lists.
        return set(prior.where) <= set(self.where) if self.op == "count" else set(prior.where) == set(self.where)

    def comparison_base(self):
        """Keep prior rankings, excluding only this clause's final extremum."""
        ranks = self._within[:-1] if self._own_extreme else self._within
        return self.source, self.by, self.op, frozenset(self.where), ranks, self._link_after

    def count_extreme(self):
        self.keep_extreme(self.op == "max", self.measure)
        self.measure, self.op = "", "count"

    def follow(self, prior: Read):
        self._events_requested |= prior._events_requested
        self._within = prior._within
        self._link_after = prior._link_after
        if prior.by and (prior._leading_groups or prior._explicit_rank):
            # Replay the comparison before applying any new filter. A named
            # number selects exactly those groups, a superlative keeps ties.
            if len(self._within) >= 5:
                raise InvalidRead("Too many nested rankings in follow-up chain.")
            self._within += (Ranking(tuple(prior.where), prior.measure, prior.order == "desc",
                                     prior.limit if prior._explicit_rank else 1,
                                     include_ties=prior._leading_groups, by=prior.by, op=prior.op),)
        elif prior._explicit_rank:
            if prior.op != "list" or len(self._within) >= 5:
                raise InvalidRead("Cannot chain ranked follow-up from a non-list read.")
            self._within += (Ranking(tuple(prior.where), prior.sort_field, prior.order == "desc", prior.limit),)
        if self.link and not prior.link:
            self._link_after = len(self._within)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reads: list[Read] = Field(min_length=1, max_length=5)

    @property
    def subject(self) -> Read:
        if len(self.reads) > 1 and self.reads[-1]._supports_previous:
            return self.reads[-2]
        return self.reads[-1]

    def has_distinct_lists(self) -> bool:
        """Successive joins produce one selection. Independent tables may not."""
        if all(r.link for r in self.reads[1:]):
            return False
        first = self.reads[0]
        return any(r.link or r.source != first.source or set(r.where) != set(first.where)
                   or r._within != first._within or r._leading_groups or r._explicit_rank
                   for r in self.reads)

    def regroup(self, dimension: str, *, replace=False, filters=()) -> Plan:
        """Reapply every measure to the same members using the new grouping."""
        subject = self.subject
        reads = []
        for prior in self.reads:
            if (prior._events_requested or prior.source != subject.source or prior.where != subject.where or prior._within != subject._within
                    or prior.by != subject.by or prior.op != subject.op or prior.link
                    or len(self.reads) > 1 and (prior.op == "list" or prior._explicit_rank)):
                raise InvalidRead("Cannot regroup this prior multi-read or ranked plan.")
            op = prior.op if prior.op != "list" else "sum" if prior.measure else "count"
            where = list(dict.fromkeys([*prior.where, *filters]))
            read = Read(source=prior.source, op=op, by=dimension, measure=prior.measure, where=where, order=prior.order)
            if replace and prior.by:
                read.limit = prior.limit
                # Keep the same comparison of all groups, including order and display limit.
                read._within, read._explicit_rank = prior._within, prior._explicit_rank
                read._leading_groups = prior._leading_groups
            else:
                # The number of source groups limits membership. A fresh
                # breakdown can need more rows, even after a second split.
                read.limit = max(read.limit, prior.limit)
                read.follow(prior)
            reads.append(read)
        return Plan(reads=reads)


@dataclass
class Dataset:
    title: str
    source: str
    rows: list[dict]
    display: tuple[str, ...]
    limit: str
    numeric: tuple[str, ...] = ()
    # Values with multiple entries can be tested for membership but never grouped and summed twice.
    multiple: tuple[str, ...] = ()


@dataclass
class Result:
    brief: Brief = field(default_factory=lambda: Brief(""))
    tables: list[dict] = field(default_factory=list)
    focus: str = ""
    assumptions: dict = field(default_factory=dict)
    follow: list[str] = field(default_factory=list)

    def table(self, title, columns, rows, source, basis, ids=()):
        self.tables.append({"title": title, "columns": columns, "rows": rows, "source": source,
                            "basis": basis, "records": list(dict.fromkeys(ids))})

    def warn(self, message: str):
        if message and message not in self.brief.limit:
            self.brief.limit = (self.brief.limit + " " + message).strip()

    def fact(self, text: str, source: str, **refs):
        self.brief.add(f"finding_{len(self.brief.facts)}", text, source, required=True, **refs)


def number(value, *, money=False) -> str:
    n = Decimal(str(value))
    if money and n < 0:
        return "-" + number(-n, money=True)
    return ("$" if money else "") + (f"{n:,.0f}" if n == n.to_integral() else f"{n:,.2f}".rstrip("0"))


def show(value, key="") -> str:
    if isinstance(value, (tuple, list)):
        return ", ".join(show(v, key) for v in value) or "None listed"
    if value is None or value == "":
        return "Unknown"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str):
        return value.replace("_", " ")
    if key == "probability":
        return f"{number(value)}%"
    return number(value, money=key.endswith("cost") or key.endswith("_usd"))


def name(key):
    return {"id": "Record", "tag": "Equipment", "cost": "Cost (USD)", "match": "Tag status",
            "proposed": "Pending proposal",
            "balance_cost": "Planned minus actual cost", "balance_hours": "Planned minus actual hours",
            "variance_cost": "Cost variance (actual minus planned)",
            "variance_hours": "Hours variance (actual minus planned)",
            "hours": "Hours", "gap": "Gap (h)", "headroom": "Headroom (h)", "by": "Group"}.get(key, key.replace("_", " ").capitalize())


def condition(text: str) -> tuple[str, str, str]:
    # Support multi-value set filters (2 to 8 values) on categorical fields.
    if group := re.fullmatch(
        r"([a-z_]{1,24}) (in) ([A-Za-z0-9 _.-]{1,32}(?:,[A-Za-z0-9 _.-]{1,32}){1,7})",
        text,
    ):
        return group.groups()
    match = re.fullmatch(r"([a-z_]{1,24})\s*(>=|<=|!=|=|>|<|~)\s*([a-zA-Z0-9][a-zA-Z0-9 ,&./_+-]{0,74}|-\d+(?:\.\d+)?)", text)
    if not match:
        raise InvalidRead(f"Invalid filter clause {text[:40]!r}; use field=value or at most 8 values for 'in'.")
    return match.groups()


def _norm(value):
    return show(value).lower().strip()


def _predicate(data: Dataset, key, op, value):
    if key not in data.rows[0]:
        raise InvalidRead(f"Unknown filter field {key!r} on {data.title}.")
    if op == "in":
        if key in data.numeric:
            raise InvalidRead(f"'in' operator is not supported on numeric field {key!r}.")
        choices = frozenset(_norm(p.strip()) for p in value.split(",") if p.strip())
        if len(choices) < 2:
            raise InvalidRead(f"'in' list requires at least 2 distinct values for {key!r}.")
        if key in data.multiple:
            return lambda row: any(_norm(v) in choices for v in (row[key] or []))
        return lambda row: row[key] is not None and _norm(row[key]) in choices
    if key in data.numeric or key == "shift":
        if not re.fullmatch(r"-?\d{1,12}(\.\d{1,4})?", value) or op == "~":
            raise InvalidRead(f"Numeric field {key!r} requires a numeric comparison value.")
        if key == "shift" and (not value.isdigit() or not 1 <= int(value) <= 56):
            raise InvalidRead("Shift filter must be an integer between 1 and 56.")
        target = Decimal(value)

        def test(n):
            n = Decimal(str(n))
            return {"=": n == target, "!=": n != target, "<": n < target, ">": n > target,
                    ">=": n >= target, "<=": n <= target}[op]
    else:
        if op not in {"=", "!=", "~"}:
            raise InvalidRead(f"Comparator {op!r} is invalid on non-numeric field {key!r}.")
        target = _norm(value)

        def test(v):
            if op == "~":
                return target in _norm(v)
            return (_norm(v) == target) == (op == "=")

    def accepts(row):
        if row[key] is None:
            return False
        if key in data.multiple:
            quantifier = all if op == "!=" else any
            return quantifier(test(x) for x in row[key])
        return test(row[key])
    return accepts


def matching_rows(data: Dataset, clauses, rows=None):
    if not data.rows:
        return []
    tests = [_predicate(data, *condition(clause)) for clause in clauses]
    return [row for row in (data.rows if rows is None else rows) if all(test(row) for test in tests)]


def _ordered(rows, measure, descending):
    # Source IDs break ties. Unmeasured values sort last in either direction.
    if not measure:
        return rows
    known = [r for r in rows if r[measure] is not None]
    known.sort(key=lambda r: r[measure], reverse=descending)
    return known + [r for r in rows if r[measure] is None]


def _link_values(row, key):
    if key not in row:
        raise InvalidRead(f"Link field {key!r} is not present on the selected table.")
    v = row[key]
    return set(v) if isinstance(v, (tuple, list)) else {v} if v else set()


def _stat(rows, read: Read | Ranking):
    if read.op == "count":
        return len(rows)
    values = [Decimal(str(row[read.measure])) for row in rows if row[read.measure] is not None]
    if not values or len(values) != len(rows):
        return None
    if read.op == "avg":
        return sum(values) / len(values)
    if read.op in ("max", "min"):
        return (max if read.op == "max" else min)(values)
    return sum(values)


def _group_stats(rows, read: Read | Ranking, descending):
    groups = defaultdict(list)
    for row in rows:
        groups[row[read.by]].append(row)
    stats = [(k, _stat(v, read)) for k, v in groups.items()]
    if any(value is None for _, value in stats):
        raise InvalidRead(f"Missing numeric values for {read.measure!r} in grouped {read.source} read.")
    stats.sort(key=lambda kv: str(kv[0]))
    stats.sort(key=lambda kv: kv[1], reverse=descending)
    best = stats[0][1] if stats else None
    return stats, [k for k, value in stats if value == best]


def _ranked_selection(data, selected, steps, context):
    for rank in steps:
        if rank.measure and rank.measure not in data.numeric:
            raise InvalidRead
        population = matching_rows(data, rank.where, selected)
        order = "highest" if rank.descending else "lowest"
        if rank.by:
            stats, tied = _group_stats(population, rank, rank.descending)
            groups = tied if rank.include_ties else [key for key, _ in stats[:rank.limit]]
            selected = [r for r in population if r[rank.by] in groups]
            if stats:
                metric = name(rank.measure).lower() if rank.measure else "count"
                if rank.op in ("sum", "avg"):
                    metric = ("total " if rank.op == "sum" else "average ") + metric
                labels = ", ".join(show(key, rank.by) for key in groups[:4])
                if len(groups) > 4:
                    labels += f" and {len(groups) - 4} more"
                if rank.include_ties or len(groups) == 1:
                    labels += f" at {show(stats[0][1], rank.measure)}"
                context.append(f"{order.capitalize()} {metric} by {name(rank.by).lower()} · {labels}")
            continue
        ranked = _ordered(population, rank.measure, rank.descending)
        if rank.include_ties and ranked:
            amount = ranked[0][rank.measure]
            if amount is None:
                raise InvalidRead
            selected = [row for row in ranked if row[rank.measure] == amount]
            context.append(f"{order.capitalize()} {name(rank.measure).lower()} {show(amount, rank.measure)}")
            continue
        included = {row["id"] for row in ranked[:rank.limit]}
        selected = [row for row in selected if row["id"] in included]
        context.append(f"within the {rank.limit} {order} by {name(rank.measure)}" if rank.measure
                       else f"within the first {rank.limit} by record ID")
    return selected


def _rank_summary(read, selected):
    """Report the selected value and how we chose the rows. The table gives the detail."""
    n = len(selected)
    if read.source == "work":
        single, plural = ("job", "jobs")
    elif read.source == "activities":
        single, plural = ("activity", "activities")
    else:
        single, plural = ("record", "records")
    item = single if n == 1 else f"{n} {plural}"
    labels = {"hours": "hours", "cost": "estimated direct cost", "score": "RIPT score", "float_hours": "float"}
    sort_label = labels.get(read.sort_field, name(read.sort_field).lower())
    high = read.order == "desc"
    direction = ("most" if high else "fewest") if read.sort_field == "hours" else ("highest" if high else "lowest")
    scope = f"the {item} with the {direction} {sort_label}"
    if read.measure in ADDITIVE:
        total = _stat(selected, read.model_copy(update={"op": "sum"}))
        if total is None:
            raise InvalidRead
        unit = (
            "in estimated direct costs"
            if read.measure == "cost"
            else "estimated hours"
            if read.measure == "hours"
            else name(read.measure).lower()
        )
        return f"{show(total, read.measure)} {unit} for {scope}."
    # Non-additive metrics (e.g. float, score, people, weeks) cannot be summed.
    measure_label = "RIPT scores" if read.measure == "score" else (
        "Float in hours" if read.measure == "float_hours" else name(read.measure)
    )
    return f"{measure_label} for {scope}."


def query(result: Result, read: Read, data: Dataset, prior: list[dict] | None = None) -> list[dict]:
    """Select first, calculate over the entire selection, then limit only the display."""
    if not data.rows:
        result.warn(f"No {data.title.lower()} available for this date and access.")
        return []
    if read.by and read.op == "list":
        raise InvalidRead("op='list' cannot set 'by'; omit 'by' or use count/sum/avg/max/min.")
    if read.by and read.by in data.multiple:
        raise InvalidRead(
            f"Cannot group by multi-value fields {sorted(data.multiple)} on {read.source}; "
            "MUST set op='list' and by='' (empty string) to show rows."
        )
    if read.by and read.by not in data.rows[0]:
        raise InvalidRead(f"Unknown group-by field {read.by!r} on {read.source}.")
    if read.measure and read.measure not in data.numeric:
        raise InvalidRead(
            f"Measure {read.measure!r} is not numeric on {read.source}; "
            f"numeric measures are {list(data.numeric)} (or set measure='' for op='list'/'count')."
        )
    if read._rank_by and (read._rank_by not in data.numeric or not read._explicit_rank or (read.op != "count" and not read.measure)):
        raise InvalidRead(f"rank_by {read._rank_by!r} requires a numeric field, explicit rank, and a measure for non-count ops.")
    if read.op not in ("count", "list") and not read.measure:
        raise InvalidRead(f"Operation {read.op!r} requires a numeric measure.")
    if read.op == "count" and read.measure:
        raise InvalidRead("Count reads must not set a measure.")

    if read.source == "orders":
        # A role may see the orders without the calendar. Filtering out
        # unknown comparisons would turn missing evidence into a false zero.
        needed = {read.by}
        for step in (*read._within, read):
            needed.add(step.measure)
            needed.update(condition(clause)[0] for clause in step.where)
        timing = needed & {"late", "slack_days"}
        if timing and any(row.get(key) is None for row in data.rows for key in timing):
            result.warn("I need the issued outage start and supplier promises to check timing. "
                        "Some dates are unavailable for this role or issue.")
            return []

    single_shift = any(re.fullmatch(r"shift=\d+", clause) for clause in read.where)
    can_count_people = read.measure == "people" and read.source == "coverage" and single_shift
    trade_capacity = read.source == "trades" and read.measure == "capacity"
    signal_hours = read.source == "signals" and read.measure == "excursion_hours" and read.op == "sum"
    if read.op == "sum" and read.measure not in ADDITIVE and not (can_count_people or trade_capacity or signal_hours):
        result.warn(f"I cannot add {name(read.measure).lower()} across records. Ask for the highest, lowest or average.")
        return []
    selected = sorted(data.rows, key=lambda r: str(r["id"]))
    context = []
    selected = _ranked_selection(data, selected, read._within[:read._link_after], context)
    if read.link:
        if prior is None:
            raise InvalidRead("A linked read requires a preceding read in the same plan (or use Cypher / from_prior).")
        keys = {v for row in prior for v in _link_values(row, read.link)}
        selected = [row for row in selected if keys & _link_values(row, read.link)]
        context.append(f"linked by {read.link} to all {len(prior)} selected records in the preceding table in this answer")
        if read.link == "activity" and read.source == "permits":
            selected = [dict(row, activity=[a for a in row["activity"] if a in keys]) for row in selected]
            if result.tables:
                context.append(result.tables[-1]["basis"])
    selected = _ranked_selection(data, selected, read._within[read._link_after:], context)
    if read._expected_size is not None:
        filters = read.where if read._size_filters is None else read._size_filters
        matched_for_size = matching_rows(data, filters, selected)
        if read._size_on_groups and read.by:
            actual_size = len({v for row in matched_for_size for v in _link_values(row, read.by)})
        else:
            actual_size = len(matched_for_size)
        if actual_size != read._expected_size:
            raise SizeMismatch
    selected = matching_rows(data, read.where, selected)
    if read._single_record and len(selected) != 1:
        raise InvalidRead("Single-record read requires exactly one matching row.")
    for clause in read.where:
        key, op, value = condition(clause)
        if read.source == "permits" and key == "activity" and op == "=":
            selected = [dict(row, activity=[value]) for row in selected]
        if op == "in":
            choices = value.split(",")
            context.append(f"{name(key)} in {show(choices)}")
            present = {r[key] for r in selected}
            missing = [trade for trade in choices if trade not in present]
            if missing and read.source == "labor" and read.by == "trade":
                result.warn(f"No recorded hours for {show(missing)} in this selection.")
        else:
            context.append(f"{name(key)} {op} {show(value)}")
    reverse = read.order == "desc"
    if read._rank_by or (read.op == "list" and read.sort_field):
        selected = _ordered(selected, read.sort_field, reverse)
        if (read._explicit_rank and len(selected) > read.limit
                and selected[read.limit - 1][read.sort_field] == selected[read.limit][read.sort_field]):
            context.append("Ties at the cutoff are ordered by record ID")
        if read._rank_by:
            # The requested value describes the ranked rows only. Use
            # those same rows for the subtotal, aggregate, citations and any join.
            selected = selected[:read.limit]
            if read.op != "list":
                direction = "top" if reverse else "bottom"
                context.append(f"{direction} {len(selected)} by {name(read._rank_by).lower()}")
    count = len(selected)
    if read.source == "signals" and (read.by == "status" or any(
            condition(clause)[0] == "status" for clause in read.where)):
        result.warn(
            "This selection uses the latest status. For modeled readings, cumulative hours "
            "count time above the standard limit. Other hours are inherited assumptions."
        )
        if read.measure == "excursion_hours":
            return []
    if signal_hours and count > 1:
        result.warn("Excursion hours on different signals can overlap. Name one instrument or list the hours by signal.")
        return []
    if read.source == "signals" and read.op == "count":
        result.warn("PPC records cumulative hours per signal. It cannot identify separate excursions.")
    noun = data.title.lower()
    if read.link == "request" and read.source == "work":
        noun = "requests using the selected setups"
        basis = f"{count:,} {noun}"
    else:
        basis = f"{count:,} of {len(data.rows):,} {noun}"
    if context:
        basis += " · " + ", ".join(context)
    if (read.source == "activities" and any(c.startswith("shift=") for c in read.where)
            and (read.measure == "hours" or read.op == "list")):
        result.warn("Hours cover the whole activity. Ask for worker hours on that shift to see the assignment.")
    result.warn(data.limit)
    result.focus = ""
    if not count:
        result.fact(f"No matching records. {basis}.", data.source)
        return []
    if read.op == "list":
        job_detail = (read.source == "work" and read.measure and read._within and not read._rank_by
                      and read._within[-1].include_ties and not read._within[-1].by)
        fields = list(data.display)
        if read.measure:
            if read.source == "signals":
                # Sort by elapsed hours without showing a process reading divorced from its unit.
                fields = ["instrument", "tag", "excursion_hours", "status"]
            elif read.source == "trades":
                fields = ["trade", "hours", "capacity", "headroom" if read.measure == "headroom" else "gap"]
            elif read._rank_by:
                row_keys = data.rows[0]
                fields = [
                    k for k in dict.fromkeys(["id", read.measure, read.sort_field, "area", *data.display])
                    if k and k in row_keys
                ][:4]
            elif job_detail:
                fields = ["id", read.measure, "area", "tag"]
            elif read.source == "risk":
                fields = list(dict.fromkeys(["id", read.measure, *fields]))[:5]
            elif read.source != "loading":
                fields = list(dict.fromkeys(["id", read.measure, *fields]))[:4]
            basis += f" · {name(read.sort_field)} {'high to low' if reverse else 'low to high'}"
        if read._explicit_rank and not read._rank_by:
            basis += f" · A follow-up uses the first {min(read.limit, count)} rows"
        columns = list(map(name, fields))
        visible = selected if read._all_rows and not read._explicit_rank else selected[:read.limit]
        rows = [[show(r[k], k) for k in fields] for r in visible]
        first = " · ".join(rows[0])
        if read.source == "signals" and read.measure == "excursion_hours":
            instrument, tag, hours, status = rows[0]
            first = f"{instrument} on {tag} · {hours} cumulative excursion hours · {status}"
        elif read.source == "trades":
            noun = "trades"
            trade, hours, capacity, delta = rows[0]
            label = "unused" if fields[-1] == "headroom" else "short"
            first = f"{trade} needs {hours} h against {capacity} h of capacity, {delta} h {label}"
        elif read.source == "loading" and read.measure == "people":
            peak = selected[0]["people"]
            shifts = sorted(row["shift"] for row in selected if row["people"] == peak)
            label = "shift" if len(shifts) == 1 else "shifts"
            first = f"{show(peak)} people planned on {label} {show(shifts)}"
        if count == 1 and read.source == "activities":
            noun = "scheduled activity"
        if count == 1 and read.source == "work" and not read.link:
            noun = "active request"
        if job_detail:
            unit = " h" if read.measure == "hours" else ""
            labels = [f"{job} · {amount}{unit} · {area} · {tag}" for job, amount, area, tag in rows[:3]]
            if count > len(labels):
                labels.append(f"{count - len(labels)} more")
            first = ". ".join(labels)
        answer = f"{count:,} {noun} matched. {first}."
        if read._rank_by:
            answer = _rank_summary(read, selected)
        elif read._explicit_rank and read.measure and read.source in {"work", "activities"}:
            order = "highest" if reverse else "lowest"
            measure = "direct cost" if read.measure == "cost" else name(read.measure).lower()
            answer = f"Showing {len(rows)} of {count} {noun} with the {order} {measure}. {first}."
    else:
        metric = {"sum": "Total", "avg": "Average", "max": "Maximum", "min": "Minimum", "count": "Count"}[read.op]
        caption = f"{metric} {name(read.measure).lower()}" if read.measure else metric
        total = _stat(selected, read)
        if total is None:
            result.warn(f"Missing values for {name(read.measure).lower()}. The total is unavailable.")
            return []
        overall = show(total, read.measure)
        if read.source == "history" and read.op == "sum" and read.measure.startswith(("variance_", "balance_")):
            # Show the two inputs in subtraction order on the same selection.
            unit = read.measure.partition("_")[2]
            sides = ("actual", "planned") if read.measure.startswith("variance_") else ("planned", "actual")
            amounts = [_stat(selected, read.model_copy(update={"measure": f"{side}_{unit}"})) for side in sides]
            basis += " · " + " minus ".join(show(value, read.measure) for value in amounts)
        columns = [name(read.by) if read.by else "Population", caption]
        if read.by:
            stats, leaders = _group_stats(selected, read, reverse)
            rows = [[show(k, read.by), show(v, read.measure)] for k, v in stats[:read.limit]]
            extreme = "highest" if reverse else "lowest"
            answer = f"{data.title} · {caption.lower()} {overall}. "
            if len(leaders) == 1:
                if leaders[0] is not None and (not read._explicit_rank or len(rows) == 1):
                    result.focus = f"{read.by}={show(leaders[0])}"
                if read.source == "work" and read.by == "tag" and rows[0][0] == "Unknown" and read.op == "sum":
                    unit = " h" if read.measure == "hours" else ""
                    answer += f"Jobs without a confirmed equipment tag account for {rows[0][1]}{unit}."
                elif read.source == "coverage" and read._leading_groups and read.op == "sum":
                    quantity = "worker hours" if read.measure == "hours" else "people"
                    direction = "most" if reverse else "fewest"
                    answer = f"{rows[0][0]} has the {direction} {quantity}, {rows[0][1]} of {overall}."
                else:
                    answer += f"{rows[0][0]} has the {extreme} value at {rows[0][1]}."
            else:
                labels = [show(k, read.by) for k in leaders[:3]]
                if len(leaders) > len(labels):
                    labels.append(f"{len(leaders) - len(labels)} more")
                names = ", ".join(labels[:-1]) + " and " + labels[-1]
                answer += f"{names} share the {extreme} value at {rows[0][1]}."
            if (read.source == "labor" and read.by == "trade" and read.op == "sum"
                    and any(c.startswith("trade in ") for c in read.where)):
                # The question asks for each craft's estimate, even
                # when two are tied or another has no recorded hours.
                answer = f"The named crafts account for {overall} job hours. " + " · ".join(
                    f"{trade} {amount} h" for trade, amount in rows) + "."
            shown = f"showing {len(rows)} of " if len(rows) < len(stats) else ""
            basis += f" · {caption} by {name(read.by).lower()} · {shown}{len(stats)} groups"
            if read._explicit_rank and len(rows) < len(stats):
                answer += f" The overall figure covers all {len(stats)} groups. A breakdown uses the {len(rows)} shown."
                if stats[read.limit - 1][1] == stats[read.limit][1]:
                    basis += " · Ties at the cutoff are ordered by group name"
        else:
            rows = [[data.title, overall]]
            answer = f"{data.title} · {caption.lower()} {overall}."
            basis += f" · {caption}"
    if read.source == "signals" and read.op == "count":
        affected = sum(row["excursion_hours"] > 0 for row in selected)
        population = "signal" if count == 1 else "signals"
        if read._events_requested:
            answer = "PPC cannot count separate excursions."
        if read._events_requested and count == 1:
            answer += (" The signal recorded time outside the operating limits." if affected
                       else " The signal recorded no time outside the operating limits.")
        else:
            answer += f" {affected} of {count} {population} recorded time outside the operating limits."
    single_winner = None
    if not read.by and not result.focus:
        if count == 1:
            single_winner = selected[0]
        elif read.op == "list" and len(selected) >= 2 and read.sort_field and (
            read.limit == 1 or (read.source == "signals" and read.sort_field == "excursion_hours")
            or (read.source == "trades" and read.sort_field in {"headroom", "gap"})
        ):
            top_val = selected[0][read.sort_field]
            tied_top = [r for r in selected if r[read.sort_field] == top_val]
            if len(tied_top) == 1:
                single_winner = tied_top[0]
            elif read.source in {"overload", "trades"}:
                trades_top = {r.get("trade") for r in tied_top if isinstance(r.get("trade"), str) and r.get("trade")}
                if len(trades_top) == 1:
                    result.focus = f"trade={next(iter(trades_top))}"
            elif read.source in {"equipment", "risk", "signals", "orders", "repairs", "relief", "work", "history"}:
                tags_top = {r.get("tag") for r in tied_top if isinstance(r.get("tag"), str) and r.get("tag")}
                if len(tags_top) == 1:
                    result.focus = f"tag={next(iter(tags_top))}"
    if single_winner is not None:
        if read.source in {"activities", "reviews"} and isinstance(single_winner.get("activity"), str):
            result.focus = f"activity={single_winner['activity']}"
        elif isinstance(single_winner.get("tag"), str) and single_winner["tag"] and read.source in {
            "equipment", "risk", "signals", "orders", "repairs", "relief", "work", "history",
        }:
            result.focus = f"tag={single_winner['tag']}"
        elif isinstance(single_winner.get("area"), str) and single_winner["area"] and read.source in {"conflicts"}:
            result.focus = f"area={single_winner['area']}"
        elif isinstance(single_winner.get("trade"), str) and single_winner["trade"] and read.source in {"overload", "trades"}:
            result.focus = f"trade={single_winner['trade']}"
    if context:
        answer += " " + " · ".join(context) + "."
    result.fact(answer, data.source)
    result.table(data.title, columns, rows, data.source, basis, (str(row["id"]) for row in selected))
    return selected[:read.limit] if read._explicit_rank and read.op == "list" else selected
