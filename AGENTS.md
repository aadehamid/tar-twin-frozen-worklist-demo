# Agent instructions

This repository holds the 3.1 Frozen Work List turnaround digital twin demo (synthetic Pearland Petroleum Corporation Refinery A Unit 5A diesel hydrotreater, `510`-series tags, `TAR-5A-2028`).

## Standing rules

- **Writing.** Before writing anything a person will read, load the `clear-writing` skill and follow it. This covers every reply, status update, email, doc, README, commit and PR description, post, and any text the user asks to edit. It applies to subagents too. Use periods and commas instead of em dashes or en dashes.
- **Working on a repository.** Before changing anything, load the `way-of-working` skill and follow it. It covers how decisions get recorded, the pull request every change goes through, the checks before each push, the independent review before a PR opens, watching an open PR until it merges, and the retro that improves the standard.

## Session start

1. Read [CONTRIBUTING.md](CONTRIBUTING.md), [REVIEW_STANDARDS.md](REVIEW_STANDARDS.md), and [docs/decisions.md](docs/decisions.md). Where this repository states a project rule, follow it.
2. Wire the pre-push hook on a fresh clone with `git config core.hooksPath scripts/hooks`, and run `scripts/check.sh` to confirm the baseline passes.
3. Check for open pull requests (`gh pr list --state open`) and finish watching them before starting unrelated work.
4. Confirm available cross-model reviewers before the first push. The author model and reviewer model must differ ([CONTRIBUTING.md](CONTRIBUTING.md)).
5. Confirm you are on a feature branch off current `main`. Commit directly to branches and merge through reviewed PRs.
6. Read shared project memory with `scripts/memory.sh brief`. Before you finish, save decisions, corrections and findings. Read [.agents/skills/project-memory/SKILL.md](.agents/skills/project-memory/SKILL.md) before your first save ([docs/decisions.md](docs/decisions.md) D17).

## Project boundaries

- **Synthetic data only.** Invent every Pearland Petroleum Corporation Refinery A Unit 5A (`510`-series) tag, equipment name, scenario persona, supporting document, cost, and hour estimate. Keep real client, consultant, real site, and workshop participant names out of code, data, docs, and commits. Governance references to the repository owner in project docs are allowed.
- **Hybrid synthetic data generation split (D18, amended by D21).** Currently, deterministic Python (`jobs/scenario/`) owns structured data in `data/scenario/` (JSON scenario files, pyDEXPI 2.0.1 XMLs, Master Blinds List CSV, exercise fixtures, and `data/scenario/manifest.json`); once the planned D21 vendoring PR lands `data/upstream/unit5a-v1/` from PPC, PPC owns the upstream Unit 5A plant, OT, and context bundle while `jobs/scenario/` owns turnaround scenario data (worklists, isolation envelopes, exercise fixtures). AI-assisted authoring owns non-deterministic visual and unstructured artifacts (the 5 interactive ISA 5.1 / ISO 10628-2 P&ID SVGs `510-PID-001.svg` to `005.svg`, Outlook `.eml` emails, and engineering/inspection/governance PDFs tracked in `data/scenario/unstructured-manifest.json`), validated automatically for XML validity, 100% `<g id>` parity, `filter.py` compliance, and factual consistency with the Python JSONs.
- **Validation before code.** Write acceptance criteria and failing checks before writing implementation code ([CONTRIBUTING.md](CONTRIBUTING.md)).
- **Write-through and post-workshop write-back (D9, amended by D22).** At the `v1.0-workshop-baseline` tag, IMPACT Web stays read-only except `POST /api/v1/twin/change-requests` under `TWIN_RAISE_TOKEN` when `twin_write_through` is on ([docs/decisions.md](docs/decisions.md) D9, [docs/design.md](docs/design.md) section 5.8). Under D22, post-workshop slices may enable audited write-back beside untouched raw intake text while keeping IMPACT Web as the scope system of record.
- **Beyond-workshop scope (D22).** Release One workshop constraints stay frozen at tag `v1.0-workshop-baseline`. Active development under D22 populates `4.1` (work packages, materials) and `4.2` (schedules, logistics, permits) and wires PPC-rooted OT/IOW and ERPNext connectors while keeping unvalidated focus-area assumptions and synthetic Unit 5A values clearly labeled.
- **Dates.** Record dated notes using the local date in `America/Chicago` (`YYYY-MM-DD`).

## Context pointers

Load only the document matching the current task:

- **Architecture, data model, APIs, write-through contracts, build phases:** [docs/design.md](docs/design.md)
- **Unit 5A equipment, P&ID sheets, work list counts, planted problems, walkthrough:** [docs/scenario-spec.md](docs/scenario-spec.md)
- **Schemas, SHACL/n10s rules, Hypothesis properties, Quint invariants:** [docs/verification.md](docs/verification.md)
- **Deterministic vs AI matching split, difficulty classes, evaluation fixtures:** [docs/matching-showcase.md](docs/matching-showcase.md)
- **Planning mode roles, exercise clock, injects, debrief:** [docs/interactive-planning.md](docs/interactive-planning.md)
- **exe.dev VM hosting, auth headers, 4 GB memory budget:** [docs/hosting.md](docs/hosting.md)
- **Recorded architecture choices (D1 to D25):** [docs/decisions.md](docs/decisions.md)
- **Turnaround question reader design (D25):** [docs/question-reader.md](docs/question-reader.md)
- **Beyond-workshop value case and roadmap (`v1.0-workshop-baseline`):** [docs/beyond-workshop-value.md](docs/beyond-workshop-value.md)
- **Shared facts and cross-line repo search (`summary`, `check`, `find`):** [scripts/repo_facts.py](scripts/repo_facts.py)
- **Twin specification graph in Relate (`check`, `impact`, `query`):** [scripts/twin_graph.py](scripts/twin_graph.py)
- **Phase 0 spike results and rerun commands:** [docs/spikes/](docs/spikes/)
- **PR body checklist:** [.github/pull_request_template.md](.github/pull_request_template.md)
