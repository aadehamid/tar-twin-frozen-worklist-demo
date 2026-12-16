# Suite 4 grader pin hardening and live evaluation cap

On 15 December 2026, automated pull-request review held PR #92 because 39 Cypher answer cases and 30 tool answer cases in sealed `tests/fixtures/question_reader/suite4_heldout.json` did not pin `expected_where_must_include` filters or tool arguments, allowing degenerate Cypher or mismatched tool arguments to pass when returned facts matched by coincidence. On the same run, GitHub CI on Python 3.14 caught a `TestClient` teardown `RuntimeError` when `BudgetExceeded` aborts mid-request, and cumulative live evaluation spend reached `$47.64` against the `$50.00` key cap.

The agent asked two decision questions. Markdown and tool-brand names are omitted from the summary; Hamid's recorded selections are complete.

Question 1 (live evaluation cap):

- Current spend `$47.64` against a `$50.00` hard cap (`$2.36` remaining); one official 3-repeat uncached release proof costs about `$3.55`.

Hamid's answer (12:20 America/Chicago):

> (Recommended) Raise the API key limit to $60.00 (adds $10 for the ~$3.55 3-repeat proof plus one retry buffer) and continue to completion

Question 2 (PR #92 grader hardening and Suite 4 pins):

- Harden `jobs/evaluate_question_reader.py` (fix the Python 3.14 `TestClient` teardown `RuntimeError` on budget abort and reject degenerate Cypher) and authorize the independent blind auditor to add `expected_where_must_include` pins to those 39 Suite 4 Cypher cases and 30 Suite 4 tool cases and reseal SHA-256 on PR #92 without exposing prompt text to the implementer.

Hamid's answer (12:20 America/Chicago):

> (Recommended) Harden evaluate_question_reader.py (fix the Python 3.14 TestClient teardown RuntimeError and reject degenerate Cypher) AND authorize the independent blind auditor to add expected_where_must_include pins to those Suite 4 Cypher and tool cases and reseal SHA-256 on PR #92 (zero prompt text exposed to me)

## Re-seal summary

The independent blind auditor added filter and argument pins strictly to the 69 targeted cases in `tests/fixtures/question_reader/suite4_heldout.json` while leaving every prompt, case ID, category, `expected_outcome`, `expected_route`, `expected_source`, `expected_values`, `expected_turn_values`, and `expected_record_count` unchanged across all 160 cases:

- Old SHA-256: `d62471df96dadb6f2ec2d051138bfebda2e8fdaed8cf6617573ad3072fef3018`
- New SHA-256: `d6e50d7976b2f787c12b03e4312a9d39d37638516c4696f773b6884b7ccadb4c`
- Cypher cases pinned: 39 (32 with property-predicate pins, 7 with explicit empty pin lists where no unambiguous predicate applies)
- Tool cases pinned: 30 (29 with typed argument pins, 1 zero-argument critical-path case with an explicit empty pin list)

A subsequent blind audit corrected exactly two invalid enum pin strings. HO-067 changed `status=pending` to `status=review_required`, and HO-085 changed `match=unmatched` to `match=needs_review`. No prompts, expected values, or other cases changed. The SHA-256 before this correction was `39da16723128a0a909372de011ca5232a639c56d24734a66688bca1f5308532d`.
