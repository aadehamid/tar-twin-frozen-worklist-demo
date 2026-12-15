# Owner decision: simplify live D25 validators (2026-12-14)

## Prompt to owner

After 19 review rounds on PR #96 (`feat/reader-live-route`) and a 235-case live evaluation showing 48 post-model fallback turns caused by regex keyword-cue validators, the owner asked:

> "are we still hardcoding things? we realized this is nit the way ti go. i thiught we chbaged course"

Options presented:
1. Strip the English regex NLP validator layer on the live route, keeping only deterministic safety, privacy, cutoff, schema, math, and existence guards, and verify semantic accuracy through the live evaluation gates.
2. Keep the current regex-hardened validators and patch around the remaining Suite 4 failures.

## Owner answer (verbatim)

> "we shiukd do away with comolicated and not easy to maintain regex."

Follow-up owner instructions (2026-12-14):

> "this has caused us a lot of time. how do we make sure we dont slide back to regex abyss"
> "feel free to soend $10 more on [the model provider]"
> "make sure you are updaying the memory graoh to document status. i shoukd be abke to reviewbthe graph and know where things go wrong ir ineffcient"

## Recorded architectural rule

1. **Deterministic code guards kept on the live D25 route:**
   - Pre-model safety, authority, privacy, date-cutoff, and hard domain-impossibility guards (`analyst_guards.py`).
   - Strict zero-row-data privacy on all external model calls (shape-only prior metadata, boolean `selected_tag` and `selected_shift`, relative shift text kept unexpanded in prompts, server-side binding of selected equipment, shift offsets, and `from_prior` context).
   - Closed schema, enum, and authorized entity-ID existence validation (`SCHEMA_ENUMS`, `FIELDS`, `TYPED_TOOLS`, `evidence` ID lookups).
   - Numeric field-class math rules (additive `sum`, averagable `avg`, filterable-only calendar/index keys, single-shift `coverage.people` rule) and stated-size (`expected_subject_size`) verification against real rows.
   - Read-only Cypher AST, clause, label, property, and row-limit validation (`analyst_cypher.py`), plus Pydantic strict tool argument validation and D23 scenario invariants (start-delay only, issued supplier promise only, shift/rotation parity).
   - Transparent deterministic plain-English reading (`reading`) rendered from the executed plan, Cypher query, or tool call.
2. **Removed from the live D25 route:**
   - Brittle English keyword-cue and phrase-matching regex validators that attempt to re-parse the user's English sentence to second-guess a schema-valid live plan (including `_TABLE_SOURCE_CUES`, `_CATEGORICAL_VALUE_CUES`, `_is_categorical_grounded`, `_validate_grounded_numbers`, `_CYPHER_LABEL_CUES`, `_verify_cypher_grounding`, `_check_unknown_qualifiers`, and `_verify_tool_grounding` English cue regexes).
3. **Mechanical guardrails against sliding back into regex bloat:**
   - `REVIEW_STANDARDS.md` judgement check #5 forbids English keyword-cue regex NLP validators on the live D25 route and directs reviewers to audit deterministic safety, privacy, schema, math, existence, read-only Cypher, and D23 invariants instead.
   - `tests/test_live_validator_guardrail.py` runs in `scripts/check.sh` and CI and fails if banned English cue-validator symbols reappear or if `re.compile` counts or line counts on `analyst_schema.py`, `analyst_tools.py`, or `analyst.py` exceed hard ceilings.
4. **Budget and verification:**
   - Cumulative live-evaluation provider budget ceiling raised by $10 to **$30.00** (from $20.00).
   - Semantic accuracy of the live planner is measured by the five D25 release gates across three uncached live runs on all four suites (including the sealed held-out Suite 4), not by hostile-mock English regex tests.
   - The legacy deterministic reader (`analyst_plan.py`) remains intact as the offline/guest fallback.
