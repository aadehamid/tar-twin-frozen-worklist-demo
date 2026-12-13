"""Separate an issued pack's staging evidence from the ERP purchase order register."""
from __future__ import annotations

import re
from typing import Literal

from twin.analyst_query import InvalidRead


ORDER_ID = r"po-ref-a-\d+-\d+"
ORDERS = rf"purchase orders?|supplier items?|pos|{ORDER_ID}|long[ -]lead|(?<!work )orders"
# The schedule names two operations on the bundle. Neither names a delivery.
BUNDLE_ITEM = r"bundle(?![ -](?:pull|re[ -]?insertion)\b)"
_SUPPLY = re.compile(
    rf"\b(?:{ORDERS}|po|spare(?! (?:hours?|capacity|trade|craft))|spares|parts?|materials?|inventory|"
    rf"kit(?:ting)?|deliver\w*|shipment|supplier|{BUNDLE_ITEM}|promis\w*|arriv\w*)\b")
_SELECTED = r"(?:(?:the|a|our|that|this|selected|required) )?(?:spare(?: part)?|part|material|bundle|purchase order|po)"
_STATE = r"(?:(?:currently|already|still) )?(?:ready|available|blocked|on hand|in stock|staged|kitted|on time)"
_STATUS = r"(?:status|kitting(?: status)?|staging(?: status)?|promise|promised date|need date|delivery date)"
STAGING_OUTLOOK = re.compile(rf"will {_SELECTED} be staged")
_SELECTED_QUERY = re.compile(
    rf"is {_SELECTED} {_STATE}|do we have {_SELECTED}|check staging for {ORDER_ID}|"
    rf"(?:what is|show(?: me)?|check) (?:the )?{_STATUS} (?:of|for|on) {_SELECTED}|"
    rf"when is {_SELECTED} (?:promised|needed|due)|what is {_SELECTED}'s {_STATUS}")


def selected_material(text: str) -> bool:
    return bool(_SELECTED_QUERY.fullmatch(text) or STAGING_OUTLOOK.fullmatch(text))


def order_reference(text: str) -> Literal["register", "requirement", "unknown"] | None:
    """Determine which evidence can answer a singular order reference."""
    text = re.sub(r"\bwhat['’]s\b", "what is", text.lower()).strip(" ?!.")
    # A named record or pack component has its own source. The displayed
    # spare can belong to a different asset from the previous order.
    if re.search(rf"\b(?:{ORDER_ID}|spare|bundle|part|material)\b", text):
        return None
    pointer = r"(?:(?:the|that|this) (?:purchase order|po|order|item)|it)"
    refers = re.search(rf"\b(?:{pointer}|its)\b", text)
    if not refers:
        return None
    requirement = r"(?:staging(?: status)?|staged quantity|(?:step )?need date)"
    if re.fullmatch(
            rf"is {pointer} staged|when is {pointer} needed|"
            rf"(?:what is|show(?: me)?|check) (?:its {requirement}|(?:the )?{requirement} (?:of|for|on) {pointer})",
            text):
        return "requirement"
    # Only ask for fields in the issued order row. The pack owns physical
    # staging and its need date. Neither a due date nor a timing comparison
    # is interchangeable with the supplier's promise.
    field = r"(?:status|kitting(?: status)?|promise|promised date)"
    state = r"(?:ready|on hand|in stock|kitted|back[ -]?ordered|in transit|at risk)"
    status = re.fullmatch(
        rf"is {pointer} (?:(?:currently|already|still) )?{state}|"
        rf"(?:(?:what is|show(?: me)?|check|how about) )?(?:its {field}|(?:the )?{field} (?:of|for|on) {pointer})|"
        rf"when is {pointer} promised|(?:what|how) about {pointer}", text)
    return "register" if status else "unknown"


def supply_limit(text: str, *, brief_only: bool) -> str:
    """Authorize the observation, without relying on a list of possible future milestones."""
    if selected_material(text):
        return ""
    # A promised date after outage start is a register filter. A future
    # staging question, even with only a pronoun, has no issued answer.
    register = re.search(rf"\b(?:{ORDERS})\b", text)
    if (not register and re.search(r"\b(?:stag(?:ed|ing)|kitted|stocked|on[ -]hand|in stock)\b", text)
            and re.search(r"\b(?:will|would|can|could|going to|future|might|before|after)\b", text)):
        return "Issued quantities cannot establish future staging. Ask for the current spare status."
    if not _SUPPLY.search(text):
        return ""
    if re.fullmatch(rf"is {ORDER_ID} on time|what does {ORDER_ID} mean for [a-z]{{1,2}}-\d{{4}}[a-z]?", text):
        # Selection-only answers must cite the exact reference on the displayed pack.
        return ""
    if (not brief_only and re.search(r"\b(?:what (?:(?:happens|would happen) )?if|suppose|assume)\b", text)
            and re.search(r"\bdays?\b", text)):
        # A quantified delivery trial has its own validation against the pack.
        return ""
    if re.search(r"\b(?:if|assuming|unless|provided|would|could|will|before|until|handback|start[ -]?up|"
                 r"mechanical completion|in time|going to|actually arriv\w*)\b", text):
        return "A supplier promise and issued staging record cannot establish arrival under a changed plan."
    if re.search(r"\b(?:spares|parts|materials|inventory)\b", text) and re.search(
            r"\b(?:which|list|show|what|all|how many|count|are|ready)\b", text):
        return "The selected pack shows required parts and staged quantities. It is not a site inventory."
    if not brief_only and register:
        if re.fullmatch(r"(?:how many|which|what) supplier items do we have", text):
            return "Do you mean items on hand or all purchase orders? Choose a stock status or ask for the register."
        if "ready" in text.split() and not re.search(rf"\b{ORDER_ID}\b", text):
            return "Choose a purchase order status or kitting state. Neither confirms readiness for field use."
        return ""
    if re.search(r"\b(?:capacity to spare|(?:trade|craft) hours? to spare)\b", text):
        return ""
    if brief_only:
        return "A pack brief can show the selected requirement. Ask for the order register in a conversation."
    return "Ask for the selected spare's issued staging status or name a purchase order."


# Distinguish stock and kitting even when two columns happen to select the same IDs.
_PREDICATES = (
    (r"partially[ -]kitted|partial(?: kits?| kitting)?", "kitting=Partial"),
    (r"back[ -]?ordered|on back[ -]?order", "kitting=Backordered"),
    (r"substitution[ -]pending|pending (?:a )?substitution", "kitting=Substitution Pending"),
    (r"(?:fully )?kitted", "kitting=Kitted"),
    (r"at[ -]risk", "status=At Risk"),
    (r"on[ -]hand", "status=On Hand"),
    (r"in[ -]transit", "status=In Transit"),
    (r"long[ -]lead", "long_lead=yes"),
    (r"late|(?:(?:due|promised) )?(?:after|past) (?:the )?(?:tar|turnaround|outage) start", "late=yes"),
)
_REQUEST = frozenset("""
    which how many what are there is the a an our any of all please show give me us tell
    list count number total sum orders order purchase po pos supplier items item with have has
    those them ones these their that only and do we for instead
    about just status kitting average mean avg
""".split())


def has_order_condition(text: str) -> bool:
    return any(re.search(rf"\b(?:{phrase})\b", text) for phrase, _ in _PREDICATES)


def order_filters(text: str, tag: str | None) -> list[str]:
    """Compile the complete selection. An unrecognized qualifier cannot become an all-orders read."""
    text = re.sub(r"\bwhat['’]s\b", "what is", text)
    if re.search(r"\b(?:or|not|no|without|except)\b", text):
        raise InvalidRead
    if tag:
        text = re.sub(rf"\b{re.escape(tag.lower())}\b", " ", text)
    text = re.sub(rf"\b{ORDER_ID}\b", " ", text)
    # All issued purchase orders belong to the plan. The same qualifier
    # on a date or on a shipment would describe a different request.
    text = re.sub(r"\bplanned (?=purchase orders?\b)", "", text)
    # Only a lead-time ranking can consume an arrival verb. A promise
    # neither proves receipt nor defines the set of orders still due.
    text = re.sub(r"\b(?:takes? (?:the )?)?(?:longest|shortest) to (?:arrive|deliver)\b", " ", text)
    text = re.sub(r"\b(?:by )?(?:(?:longest|shortest) )?lead (?:time|weeks?)\b", " ", text)
    text = re.sub(r"\b(?:currently|still|now) (?=(?:on hand|in transit|at risk|backordered|kitted)\b)", "", text)
    text = re.sub(r"\b(?:promise(?:d)? date|eta) (?:of|for)\b", " ", text)
    filters = []
    for phrase, clause in _PREDICATES:
        text, matches = re.subn(rf"\b(?:{phrase})\b", " ", text)
        if matches:
            filters.append(clause)
    if set(re.findall(r"[\w$]+", text)) - _REQUEST or len({f.split("=")[0] for f in filters}) != len(filters):
        raise InvalidRead
    return filters
