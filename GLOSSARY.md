# Unit 5A Turnaround Digital Twin

Shared vocabulary for planning the synthetic Unit 5A diesel hydrotreater turnaround (`TAR-5A-2028`) and asking questions across the Digital Twin views.

## Language

**Explore**:
The top navigation and highlight bar that matches plain-English lookups against fixed rules and switches or highlights views in the workspace.
_Avoid_: AI chat, search chatbot

**Ask the Twin**:
The single plain-language turnaround assistant that reads the planner's question against the issued planning records, schedule trials, and scoped graph, verifies every calculation locally, and returns a cited answer with follow-up options.
_Avoid_: Graph AI, ad-hoc Cypher chat, side chatbot

**Graph Query**:
The read-only openCypher query workbench inside the Plant Graph view for inspecting the browser graph directly as rows.
_Avoid_: Ask AI, Ask the Twin, planning chat

**Question Log**:
The admin-only append-only record of every question submitted to **Ask the Twin** or **Graph Query**, linked to its asking person, active view context, and prior turn when part of a follow-up chain.
_Avoid_: Chat history, prompt cache

**Issued Account**:
An individual, revocable login with an expiration date granted to a teammate so they can use live **Ask with AI** without holding administrator privileges and with their questions attributed to them in the **Question Log**.
_Avoid_: Shared admin login, guest AI session
