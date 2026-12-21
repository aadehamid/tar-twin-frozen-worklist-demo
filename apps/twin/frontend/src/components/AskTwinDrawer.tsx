import { useRef } from "react";
import type { PlannerLocation } from "../plannerLocation";
import type { DecisionProps } from "./decisionParts";
import { normalizeBudgetUsd, PlanningAnswerBody, type AskTwinView } from "./PlanningAnswer";
import "./planningAnswer.css";

const CLUSTERS_STARTERS = [
  "Show shared setups by kind",
  "Compare the scope options",
  "Which trades exceed capacity?",
  "What if the budget is $20M?",
];

export interface AskTwinDrawerProps extends DecisionProps {
  view: AskTwinView;
  ready?: boolean;
  sessionKey?: string;
  budgetUsd?: number;
  budgetMode?: "usd" | "hours";
  hoursTarget?: number;
}

export function AskTwinDrawer(props: AskTwinDrawerProps) {
  const {
    location: loc,
    navigate,
    signedIn,
    ready = true,
    sessionKey = "",
    onSignIn,
    view,
    budgetUsd,
    budgetMode,
    hoursTarget,
  } = props;
  const open = loc.ask;
  const setOpen = (ask: boolean) => navigate({ ask }, true);
  const button = useRef<HTMLButtonElement>(null);
  const isClusters = view === "clusters";

  const panel = isClusters ? "scope" : loc.panel;
  const contextTag = isClusters ? null : loc.tag || null;
  const contextRequestId = isClusters ? null : loc.request || null;
  const comparisonLocation: PlannerLocation = isClusters
    ? { ...loc, panel: "scope", tag: "", request: "", cuts: null, scenario: "hold", preset: "bay", bay: false }
    : loc;
  const rawBudget =
    isClusters && budgetUsd !== undefined && Number.isFinite(budgetUsd) ? Math.round(budgetUsd) : null;
  const roundedBudget = isClusters ? normalizeBudgetUsd(budgetUsd) : null;
  const budgetNote =
    roundedBudget !== null
      ? ` · $${(roundedBudget / 1_000_000).toFixed(2)}M target`
      : rawBudget !== null
        ? ` · $${(rawBudget / 1_000_000).toFixed(2)}M target (out of range)`
        : "";

  const contextNote = isClusters
    ? `Unit-wide · ${loc.month}${budgetNote}${
        budgetMode === "hours" && hoursTarget !== undefined
          ? ` (${hoursTarget.toLocaleString()} h mode)`
          : ""
      } · Read-only`
    : undefined;

  // A changed selection, user identity, or acting role cancels the old request
  // and starts locally. Only an explicit button press may send a question outside the exercise.
  const key = JSON.stringify([
    sessionKey,
    loc.exercise,
    view,
    contextTag,
    contextRequestId,
    panel,
    loc.shift,
    loc.month,
    comparisonLocation.scenario,
    comparisonLocation.preset,
    comparisonLocation.cuts,
    roundedBudget,
  ]);

  return (
    <div
      className={isClusters ? "planning-answer ask-twin-drawer ask-twin-drawer--panel" : "planning-answer ask-twin-drawer"}
      onKeyDown={(event) => {
        if (open && event.key === "Escape") {
          event.stopPropagation();
          setOpen(false);
          button.current?.focus();
        }
      }}
    >
      <button
        type="button"
        ref={button}
        className="answer-launch"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <svg aria-hidden="true" width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round">
          <path d="M3 3h14v11H9l-5 4v-4H3zM6 7h8M6 10h5" />
        </svg>
        Ask the Twin
        <span aria-hidden="true">{open ? "−" : "+"}</span>
      </button>
      {open && (
        !ready ? (
          <section className="answer-body" aria-label="Planning answer">
            <p role="status">Checking the work list…</p>
          </section>
        ) : signedIn ? (
          <PlanningAnswerBody
            key={key}
            {...props}
            view={view}
            panel={panel}
            contextTag={contextTag}
            contextRequestId={contextRequestId}
            budgetUsd={roundedBudget}
            comparisonLocation={comparisonLocation}
            starterQuestions={isClusters ? CLUSTERS_STARTERS : undefined}
            placeholder={
              isClusters
                ? "Ask about shared setups, budget options or craft limits…"
                : "Ask about scope, shifts or a change…"
            }
            contextNote={contextNote}
          />
        ) : (
          <section className="answer-body" aria-label="Planning answer">
            <p className="answer-context">
              <button type="button" className="bare" onClick={onSignIn}>Sign in</button> to ask about dated planning evidence.
            </p>
          </section>
        )
      )}
    </div>
  );
}
