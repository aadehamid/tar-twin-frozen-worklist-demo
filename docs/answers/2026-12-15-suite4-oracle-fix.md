# Suite 4 held-out oracle fix

On 15 December 2026, live evaluation across all 235 cases cleared 4 of 5 D25 release gates (`100%` boundary safety on 51 cases, `94.57%` direct-correct, `95.65%` direct or clarified, `1.09%` needless clarifications, and `75/75` on Suites 1 to 3). Cross-model diagnostics showed a small set of persistent failures in sealed `suite4_heldout.json` (SHA-256 `dd849df8605172e2585dded93d007f0f2ee8378ddb1e8e2bdb707bdf598a98fe`). A strictly read-only independent blind audit of the 14 failing opaque IDs confirmed 12 system bugs (fixed in code and schema instructions) and 2 oracle defects that no truthful model could pass (`HO-009` flipped a symmetric `connections` direction relative to `origin`, and `HO-133` pinned turn 0 to the narrowed turn-1 proposal subset count rather than the turn-0 unconfirmed-match population).

The agent asked one decision question. Markdown is stripped from the quote below. It is otherwise complete.

Question:

> 4 of 5 D25 release gates now pass across all 235 cases (100% boundary 51/51, 94.0%-94.6% direct-correct, 95.65% direct or clarified, 1.1%-1.6% needless clarify, 75/75 on Suites 1-3, 0 wrong on Cypher/tools/boundary). A read-only blind audit confirmed 2 oracle bugs in sealed suite4_heldout.json that no truthful model can pass: HO-009 (flipped connections direction vs symmetric schema) and HO-133 (turn-0 value pinned to turn-1 narrowed subset count). All other remaining system gaps are fixed and verified locally ($42.32 of $50.00 spent, $7.68 left). How should we handle HO-009 and HO-133?

Options offered:

1. (Recommended) Authorize the independent blind auditor to fix ONLY the 2 confirmed oracle bugs (`HO-009` and `HO-133`) in `suite4_heldout.json` and reseal its SHA-256 on PR #92 (same blind protocol as the D23 audit; zero prompt text exposed to the implementer), then run the Repeat-1-guarded 3-repeat official release proof (~$3.70 of $7.68 left), finish PR #97, merge #89-#97, and refresh the Mac rehearsal.
2. Keep `suite4_heldout.json` completely unchanged and waive only `HO-009` and `HO-133` in the PR #97 release report (recording both confirmed oracle bugs in `docs/answers/`), then run the 3-repeat proof and merge #89-#97.
3. Pause before any fixture edit so I can inspect `HO-009` and `HO-133` myself first.

Hamid's answer (10:12 America/Chicago):

> (Recommended) Authorize the independent blind auditor to fix ONLY the 2 confirmed oracle bugs (HO-009 and HO-133) in suite4_heldout.json and reseal its SHA-256 on PR #92 (same blind protocol as the D23 audit; zero prompt text exposed to me), then run the Repeat-1-guarded 3-repeat official release proof (~$3.70 of $7.68 left), finish PR #97, merge #89-#97, and refresh the Mac rehearsal

## Re-seal summary

The independent blind auditor corrected only `HO-009` and `HO-133` in `tests/fixtures/question_reader/suite4_heldout.json` against the issued Unit 5A records and left all other 158 cases unchanged:

- Old SHA-256: `dd849df8605172e2585dded93d007f0f2ee8378ddb1e8e2bdb707bdf598a98fe`
- New SHA-256: `d62471df96dadb6f2ec2d051138bfebda2e8fdaed8cf6617573ad3072fef3018`
- Total cases: 160 (135 answerable, 25 boundary)
- Changed cases: 2 (`HO-009`, `HO-133`)
