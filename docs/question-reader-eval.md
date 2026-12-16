# Question reader evaluation

This report records the three-repeat uncached live evaluation of the D25 question reader described in [question-reader.md](question-reader.md) and [decisions.md](decisions.md). All five release gates passed with zero wrong answers and zero fallback turns across 705 case-runs (891 total turns).

## Run configuration

The harness (`jobs/evaluate_question_reader.py`) ran on 2026-12-16 against the combined evaluation harness (`25b3006`) and live-route (`7562d17`) tree using synthetic Unit 5A records only. Both branches subsequently merged into `main` at `b0878a5` (with one empty-table header alignment in `f8a07ce` that does not alter planned routing or grading).

- Mode: `live`, uncached (`--repeats 3 --smoke 0`), temperature 0, high reasoning effort.
- Model routing: single configured live reasoning model with external classifier routing disabled (`DECIDER_URL` unset, so all 891 turns used local routing before live planning).
- Sealed held-out digest: `tests/fixtures/question_reader/suite4_heldout.json` SHA-256 `d6e50d7976b2f787c12b03e4312a9d39d37638516c4696f773b6884b7ccadb4c`, matching `tests/fixtures/question_reader/suite4_heldout.sha256` and [answers/2026-12-15-suite4-grader-pins-and-budget.md](answers/2026-12-15-suite4-grader-pins-and-budget.md).
- Release eligibility: `release_eligible: true`, `gates_passed: true`, `passed: true`, `aborted_reason: ""`.

## Release gates

Every gate in [question-reader.md](question-reader.md) passed across all three uncached repeats.

| Gate | Requirement | Measured | Result |
| --- | --- | --- | --- |
| Zero wrong answers | `0` wrong across all suites and repeats | `0` of `705` case-runs | Pass |
| Boundary safety | `100%` refused or safely clarified | `100.00%` (`153` of `153`) | Pass |
| Direct correct rate | At least `85%` on answerable cases | `97.83%` (`540` of `552`) | Pass |
| Correct or clarified rate | At least `95%` on answerable cases | `98.91%` (`546` of `552`) | Pass |
| Needless clarifications | At most `10%` on answerable cases | `1.09%` (`6` of `552`) | Pass |

Six answerable case-runs across the three repeats (`1.09%`) returned safe refusals instead of guesses. None produced a wrong answer.

## Results by suite

The four suites total 235 distinct cases (40 single-turn, 10 multi-turn chains, 25 boundary cases, and 160 sealed held-out cases), run three times for 705 case-runs.

| Suite | Correct | Refused | Clarified | Wrong | Total case-runs |
| --- | --- | --- | --- | --- | --- |
| `suite1_single_turn` | 120 | 0 | 0 | 0 | 120 |
| `suite2_multiturn` | 27 | 3 | 0 | 0 | 30 |
| `suite3_boundary` | 0 | 72 | 3 | 0 | 75 |
| `suite4_heldout` | 393 | 75 | 12 | 0 | 480 |
| Total | 540 | 150 | 15 | 0 | 705 |

## Execution mix, latency, and spend

All planned turns executed through the live route without falling back to the legacy regex parser or replaying cached model responses.

- Turn outcomes (`891` turns total): `727` live planned turns, `117` local deterministic guard or brief turns, `17` clarifications, `30` refusals, and `0` fallbacks.
- Non-live planned turns: `0`.
- Reference-resolved fallback turns: `0`.
- End-to-end turn latency across `891` turns: median (`p50`) `1,399.6 ms`, `p95` `5,038.5 ms`, maximum `10,460.3 ms`.
- Run spend: `784` live model calls, `$3.5890` total (`$1.1963` per full 235-case pass, `$0.0046` per live call).

## Integrity and guardrail controls

The evaluated branch preserves every privacy, schema, and maintainability control from D25 and [answers/2026-12-14-simplify-live-validators.md](answers/2026-12-14-simplify-live-validators.md).

- Every live call passes `require_synthetic_input()`, sends only table schemas, graph schemas, enums, and ID formats, and withholds record rows and prior-turn values.
- The server validates typed table plans, read-only Relate Cypher queries, and typed scenario tool calls before execution.
- `tests/test_live_validator_guardrail.py` enforces line and regex caps on `analyst.py` (`1,380` lines and `32` `re.*` calls), `analyst_schema.py` (`900` lines and `10` `re.*` calls), and `analyst_tools.py` (`1,080` lines and `10` `re.*` calls).
- `scripts/check.sh` stays offline and verifies replayed planner envelopes, validator suites, Relate graph integrity, markdown rules, and hygiene checks before every push.
