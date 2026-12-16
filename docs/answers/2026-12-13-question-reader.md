# Redesign of the turnaround question reader

On 13 December 2026 Hamid Adesokan wrote the following while PR 89 was in review. These are his words.

> it looks like the way we are building it==this we may be harciding things . We should not the system should be able to answer ad hoc questions as long as it is related to the turnaround

The agent then asked one question. Markdown is stripped from the quotes below. They are otherwise complete.

Question:

> You're right that this is getting hardcoded. The local reader is about 2,400 lines of regular expressions, and every review round adds more. The live model can't fill the gaps either: validate_plan only accepts a model plan that matches the local regex parse exactly, so wording the regexes miss gets no answer on either route. A sturdier design would let the model propose a structured read (table, operation, field, grouping, filters) from the closed set of fields. The server would check that read against the schema and the records, compute it locally, and show the read in plain words so the planner can confirm it. The regexes would stay only as an offline fallback. That keeps acceptance criterion 5 (closed set of operations and fields, all results computed locally) but changes how D15 is applied, so it needs your decision. How should I proceed?

Options offered:

1. (Recommended) Finish PR 89 with the current fix, which is close to review-ready. Then write a design proposal and decision record for model-proposed reads, and build it in a new PR
2. Stop PR 89 now and redesign the question reader before merging anything
3. Keep the current approach and only finish PR 89

Hamid chose option 2:

> Stop PR 89 now and redesign the question reader before merging anything

The answer stops the merge of PR 89 and asks for a redesign first. It does not choose the design. The design proposal goes to Hamid for approval before implementation.

## Answers on the design proposal, 13 December 2026

The agent sent proposal version 2 as a Lavish review page with seven questions. Each question had a recommended option, preselected, and a free-text note. Hamid sent the answers below from that page at 21:18 America/Chicago (03:18 UTC on 14 December). An earlier send from the same page arrived without readable answers because of a bug in the page, so it records nothing. One external model brand name in question 6 is redacted to `[external reviewer]` per repository hygiene rules (`tests/test_hygiene_scrub.py`); the quotes otherwise keep the page's wording exactly.

### 1. Approve the design?

Explanation shown: "Everything above: model reads, server checks and calculates, regex as fallback."

Options: "Approve as written" (recommended), "Approve with the changes in my note", "Rework it, see my note".

Hamid's answer:

> Approve as written

### 2. What does phase 1 cover?

Explanation shown: "Scenario and network tools (delay, staffing, supplier, reprice and others) also parse English with their own patterns today."

Options: "Table questions only. Tools and briefs keep their local handlers for now." (recommended), "Table questions and typed scenario tools together. Larger and slower to ship."

Hamid's answer:

> Table questions only; tools and briefs keep their local handlers

Hamid's note:

> Why can this also cover ad hoc queries. Why are we limiting things to only table questions. We can use text to cypher to do this. Neo4j have a skill for this

The note questions the option it accompanies, so the scope of phase 1 stays open until Hamid answers the follow-up.

### 3. Keep the decision model in front of the planner?

Explanation shown: "Today a separate decision model classifies each question before the planner runs (D16). That is a second call on every question."

Options: "Keep it for briefs and off-topic questions, measure latency, then decide." (recommended), "Drop it on the table-question route now. Faster, but changes how D16 applies."

Hamid's answer:

> Keep it for briefs and off-topic questions, measure latency, decide later

### 4. Which model reads the questions?

Explanation shown: "The configured planner is a small model with reasoning turned off. A stronger model costs more per question."

Options: "Test the configured planner with reasoning turned up. Ask me before trying a stronger, paid model." (recommended), "Start with a stronger model, within the $20 ceiling."

Hamid's answer:

> Start with a stronger model within the $20 ceiling

He did not name a model. The choice of model is not decided.

### 5. Which gates must the new reader pass?

Explanation shown: "The five gates shown in 'How we would know it works'."

Options: "The five proposed gates: 0 wrong, 100% boundary, ≥85% direct, ≥95% total, ≤10% needless clarification." (recommended), "Different thresholds, see my note."

Hamid's answer:

> The five proposed gates

### 6. Who writes the sealed held-out questions?

Explanation shown: "If the prompt's author also writes the test questions, both share the same blind spots."

Options: "A different model family ([external reviewer] or Pi) writes most of them, and I add a few of my own." (recommended), "I write all of them.", "A different model family writes all of them."

Hamid's answer:

> A different model family ([external reviewer] or Pi) writes most; I add a few of my own

### 7. How should the work be split into PRs?

Explanation shown: "PR 89 holds the whole turnaround analyst and four local fixes to the regex reader that guests will still use."

Options: "Small PRs stacked on top of PR 89. Merge only when the whole sequence is approved." (recommended), "A new branch from main that replaces PR 89.", "Everything inside PR 89."

Hamid's answer:

> Small PRs stacked on top of PR 89; merge only when the whole sequence is approved

## Follow-up on phase 1 scope, 13 December 2026

The agent answered the note on question 2 in the chat and asked two questions. Markdown is stripped from the quotes below. They are otherwise complete.

Question 1:

> About text-to-Cypher (your note on decision 2). It would let the model answer relationship questions that the fixed query fields can't, such as equipment to work requests to activities to permits. What I found: the graph today holds only plant topology and work requests (equipment, envelopes, P&ID sheets, scope items). Schedule, crews, costs, 2025 history, orders and signals live in the 21 record tables and are not in the graph. Neo4j runs only in the local compose setup, not on the hosted 4 GB VM. The embedded Relate graph already ships with the project and can run in the backend with no new service. Model-written Cypher is open-ended, so the server would have to parse each query and allow only read clauses, known labels and properties, the reader's role and date, a timeout and a row cap. I found no Neo4j text-to-Cypher skill installed here, only the Neo4j modeling skill. Which approach should phase 1 take?

Options:

1. (Recommended) Both in phase 1: typed plans for table questions, plus text-to-Cypher on a Relate graph holding all 21 tables, scoped to the reader's role and date. Both run against the same evaluation suites and gates
2. Text-to-Cypher as the main route; drop the typed plan
3. Typed plans in phase 1, text-to-Cypher in phase 2

Hamid chose option 1:

> (Recommended) Both in phase 1: typed plans for table questions, plus text-to-Cypher on a Relate graph holding all 21 tables, scoped to the reader's role and date. Both run against the same evaluation suites and gates

Question 2:

> Scenario questions (delay, staffing, supplier delay, reprice and others) are calculations on the schedule network, not lookups, so Cypher can't replace them. They would need typed tool arguments, for example delay(activity, amount, unit), so the model can read ad hoc wording and the server checks the values. Should phase 1 include them?

Options:

1. (Recommended) Yes, typed tool arguments for the scenario tools in phase 1, so ad hoc scenario wording also works
2. No, keep the scenario tools on their local handlers until phase 2

Hamid chose option 1:

> (Recommended) Yes, typed tool arguments for the scenario tools in phase 1, so ad hoc scenario wording also works

These two answers settle question 2 of the design proposal. Phase 1 covers typed table plans, text-to-Cypher on a scoped Relate graph and typed arguments for the scenario tools.
