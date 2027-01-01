import { useEffect, useRef } from "react";
import type { PlannerLocation } from "../plannerLocation";
import type { DecisionProps } from "./decisionParts";
import {
  normalizeBudgetUsd,
  PlanningAnswerBody,
  type AskInitialQuestion,
  type AskTwinView,
} from "./PlanningAnswer";
import "./planningAnswer.css";

const CLUSTERS_STARTERS = [
  "Show shared setups by kind",
  "Compare the scope options",
  "Which trades exceed capacity?",
  "What if the budget is $20M?",
];

function uniquePrompts(prompts: string[]): string[] {
  return prompts.filter((p, i) => prompts.indexOf(p) === i);
}

export interface AskTwinDrawerProps extends DecisionProps {
  view: AskTwinView;
  ready?: boolean;
  sessionKey?: string;
  sheet?: string | null;
  envelope?: string | null;
  contextTag?: string | null;
  budgetUsd?: number;
  budgetMode?: "usd" | "hours";
  hoursTarget?: number;
  initialQuestion?: AskInitialQuestion | null;
  onInitialQuestionConsumed?: (nonce: number) => void;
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
    sheet,
    envelope,
    contextTag: contextTagProp,
    budgetUsd,
    budgetMode,
    hoursTarget,
    initialQuestion = null,
    onInitialQuestionConsumed,
  } = props;
  const open = loc.ask;
  const setOpen = (ask: boolean) => navigate({ ask }, true);
  const button = useRef<HTMLButtonElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const isClusters = view === "clusters";
  const isPid = view === "pid";
  const isGraph = view === "graph";
  const isPanelView = isClusters || isPid || isGraph;

  const panel = isClusters || isGraph ? "scope" : isPid ? "pack" : loc.panel;
  const resolvedSheet = sheet?.trim() || (isPid || isGraph ? loc.sheet : null);
  const resolvedEnvelope = envelope?.trim() || null;
  const contextTag = isClusters
    ? null
    : contextTagProp !== undefined
      ? contextTagProp?.trim() || null
      : loc.tag || null;
  const contextRequestId = view === "plot" ? loc.request || null : null;
  const comparisonLocation: PlannerLocation = isPanelView
    ? {
        ...loc,
        panel,
        tag: contextTag ?? "",
        request: "",
        cuts: null,
        scenario: "hold",
        preset: "bay",
        bay: false,
        ...(resolvedSheet ? { sheet: resolvedSheet } : {}),
      }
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
    : isPid
      ? `${resolvedSheet ?? "Unit 5A"}${resolvedEnvelope ? ` · ${resolvedEnvelope}` : ""}${
          contextTag ? ` · ${contextTag}` : ""
        } · ${loc.month} · Read-only`
      : isGraph
        ? `Graph context${resolvedSheet ? ` · ${resolvedSheet}` : ""}${
            resolvedEnvelope ? ` · ${resolvedEnvelope}` : ""
          }${contextTag ? ` · ${contextTag}` : ""} · ${loc.month} · Read-only`
        : undefined;

  const starterQuestions = isClusters
    ? CLUSTERS_STARTERS
    : isPid
      ? uniquePrompts([
          `Which equipment is on ${resolvedSheet ?? "this sheet"}?`,
          `List process neighbours on ${resolvedSheet ?? "this sheet"}`,
          resolvedEnvelope ? `Which equipment is in ${resolvedEnvelope}?` : "Show relief links",
          contextTag ? "What could block this work pack?" : "Show relief links",
        ])
      : isGraph
        ? uniquePrompts([
            `Which equipment is in ${resolvedEnvelope ?? "ENV-510-02"}?`,
            `Which equipment is on ${resolvedSheet ?? "510-PID-002"}?`,
            "Show relief links",
            "List handback envelopes",
          ])
        : undefined;

  const placeholder = isClusters
    ? "Ask about shared setups, budget options or craft limits…"
    : isPid
      ? "Ask about equipment, links or the selected work pack…"
      : isGraph
        ? "Ask about equipment, envelopes, relief links or scope…"
        : "Ask about scope, shifts or a change…";

  const activeInitialQuestion =
    initialQuestion && initialQuestion.view === view ? initialQuestion : null;

  useEffect(() => {
    if (!open) return;
    // On a phone the map is above the question. After sign-in the inspector
    // mounts again and restores its own scroll position first.
    const stacked = window.matchMedia("(max-width: 850px)").matches;
    if (!stacked && !activeInitialQuestion) return;
    const frame = requestAnimationFrame(() =>
      containerRef.current?.scrollIntoView({ block: stacked ? "start" : "nearest" }));
    return () => cancelAnimationFrame(frame);
  }, [open, activeInitialQuestion?.nonce]);

  // A changed selection, user identity, or acting role cancels the old request
  // and starts locally. Only an explicit button press may send a question outside the exercise.
  const key = JSON.stringify([
    sessionKey,
    loc.exercise,
    view,
    contextTag,
    contextRequestId,
    resolvedSheet,
    resolvedEnvelope,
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
      ref={containerRef}
      className={isPanelView ? "planning-answer ask-twin-drawer ask-twin-drawer--panel" : "planning-answer ask-twin-drawer"}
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
            sheet={resolvedSheet}
            envelope={resolvedEnvelope}
            budgetUsd={roundedBudget}
            comparisonLocation={comparisonLocation}
            starterQuestions={starterQuestions}
            placeholder={placeholder}
            contextNote={contextNote}
            initialQuestion={activeInitialQuestion}
            onInitialQuestionConsumed={onInitialQuestionConsumed}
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
