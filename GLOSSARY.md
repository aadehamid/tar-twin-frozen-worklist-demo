# Unit 5A Turnaround Digital Twin

Shared vocabulary for planning the synthetic Unit 5A diesel hydrotreater turnaround (`TAR-5A-2028`) and asking questions across the Digital Twin views.

Note: These entries reflect the implemented vocabulary from the 2026-12-21 design session ([docs/answers/2026-12-21-in-context-ask-the-twin.md](docs/answers/2026-12-21-in-context-ask-the-twin.md)), landed under Spec #110 (Tickets #111 to #116 in PRs #119 through #124, plus Ticket #117 verification and docs).

## Language

**Explore**:
The top navigation and highlight bar that matches plain-English lookups against rules and, when configured and allowed, a classifier to highlight or switch views in the workspace.
_Avoid_: AI chat, search chatbot

**Ask the Twin**:
The primary plain-language turnaround assistant that reads a planner's question against the issued planning records, schedule trials, and scoped plant data, verifies every calculation locally, and returns a cited answer with follow-up options.
_Avoid_: Graph AI, ad-hoc Cypher chat, side chatbot

**Graph Query**:
The read-only query workbench inside the Plant Graph view for inspecting the plant graph directly as rows.
_Avoid_: Ask AI, Ask the Twin, planning chat

**Question Log**:
The administrator-only append-only record of every question submitted to **Ask the Twin** or **Graph Query**, linked to its asking person, active view context, and prior turn when part of a follow-up chain.
_Avoid_: Chat history, prompt cache

**Issued Account**:
An individual, revocable login with an expiration date granted to a teammate so they can use live AI in **Ask the Twin** and **Graph Query** without holding administrator privileges, with their questions attributed to them in the **Question Log**.
_Avoid_: Shared admin login, guest AI session
