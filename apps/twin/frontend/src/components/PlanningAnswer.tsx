import { useEffect, useRef, useState } from "react";
import { apiFetch } from "../api";
import { comparisonBody, useRead } from "../decisionData";
import type { Panel, PlannerLocation } from "../plannerLocation";
import { day, Source, type DecisionProps } from "./decisionParts";
import "./planningAnswer.css";

export type AskTwinView = "plot" | "clusters" | "pid" | "graph";

export interface AskInitialQuestion {
  text: string;
  nonce: number;
  view: AskTwinView;
}

const MIN_BUDGET_USD = 1;
const MAX_BUDGET_USD = 500_000_000;

export function normalizeBudgetUsd(value?: number | null): number | null {
  if (value === null || value === undefined || !Number.isFinite(value)) return null;
  const rounded = Math.round(value);
  if (rounded < MIN_BUDGET_USD || rounded > MAX_BUDGET_USD) return null;
  return rounded;
}

export interface PlanningAnswerBodyProps extends DecisionProps {
  view?: AskTwinView;
  panel?: Panel;
  contextTag?: string | null;
  contextRequestId?: string | null;
  sheet?: string | null;
  envelope?: string | null;
  budgetUsd?: number | null;
  comparisonLocation?: PlannerLocation;
  starterQuestions?: string[];
  placeholder?: string;
  contextNote?: string;
  initialQuestion?: AskInitialQuestion | null;
  onInitialQuestionConsumed?: (nonce: number) => void;
}

type Fact = {
  key: string; text: string; source: string;
  document?: string; pages?: number[]; sheet?: string;
};
type Method = "local" | "live" | "cached" | "fallback" | "clarified" | "refused";
type ClarificationOption = {
  choice_id: string; label: string;
};
type Table = {
  title: string; columns: string[]; rows: string[][]; basis: string; source: string; records: string[];
};
type Answer = {
  turn?: string; tables?: Table[]; follow_ups?: string[];
  reading?: string; clarifications?: ClarificationOption[];
  topic: keyof typeof headings;
  as_of_utc: string;
  decision: Method;
  explanation: Method;
  live_access: "off" | "sign_in" | "available";
  limit: string; visible: number; facts: Fact[];
};

const headings = {
  analysis: "Plan analysis", brief: "Manager brief", setups: "Shared setups",
  scope: "Scope challenge", capacity: "Crew capacity", value: "Cost and savings",
  shift: "Area review", handover: "Next shift", pack: "Work pack review",
  materials: "Material readiness", lesson: "Previous finding", unknown: "Check the selection",
};
const questions = {
  scope: ["Can we free a crew?", "What can Finance count?"],
  shift: ["What changes next shift?", "What still needs review?"],
  pack: ["Is the spare ready?", "What changed since the last turnaround?"],
};
const mode = {
  local: "Local", live: "Live AI", cached: "Cached AI",
  fallback: "Local fallback", clarified: "Clarified", refused: "Declined",
};

function Evidence({ row, reads, navigate }: Pick<DecisionProps, "reads" | "navigate"> & { row: Fact }) {
  const plan = reads.comparison.data;
  function documentName(id: string) {
    if (id === plan?.challenge?.source_id) return "Exchanger report";
    if (id === plan?.register?.source_id) return "Board minutes";
    if (plan?.repairs.some(repair => repair.source_document === id)) return "Repair register";
    return reads.documents.find(doc => doc.id === id)?.title ?? id;
  }
  return <li>
    <p>{row.text}</p>
    <span className="mono">{row.source}</span>
    {row.document && row.pages?.map(page => <Source key={page} reads={reads} id={row.document!} name={documentName(row.document!)} page={page} />)}
    {row.sheet && <button className="text-link" type="button" onClick={() => navigate({ sheet: row.sheet!, view: "pid" })}>
      Open {row.sheet} →
    </button>}
  </li>;
}

function AnswerTable({ table, secondary }: { table: Table; secondary: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const limit = table.columns.length > 3 ? 4 : 8;
  const shown = expanded ? table.rows : table.rows.slice(0, limit);
  const content = <div className="answer-table">
    <table role="table" aria-label={table.title} className={table.columns.length > 3 ? "answer-wide" : ""}>
      {!secondary && <caption>{table.title}</caption>}
      <thead role="rowgroup"><tr role="row">
        {table.columns.map((c, i) => <th role="columnheader" scope="col" key={i}>{c}</th>)}
      </tr></thead>
      <tbody role="rowgroup">{shown.map((row, i) => <tr key={i} role="row">
        {row.map((cell, j) => <td key={j} role="cell" data-field={table.columns[j]}>{cell}</td>)}
      </tr>)}</tbody>
    </table>
    {table.rows.length > limit && <button type="button" className="text-link"
      aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? "Show fewer" : `Show all ${table.rows.length} rows`}
    </button>}
    <small>{table.basis}</small>
  </div>;
  return secondary ? <details className="answer-detail">
    <summary><strong>{table.title}</strong> <span>{table.rows.length} {table.rows.length === 1 ? "row" : "rows"}</span></summary>
    {content}
  </details> : content;
}

export function PlanningAnswerBody({
  location: loc,
  reads,
  navigate,
  onSignIn,
  scopeItems,
  view = "plot",
  panel = loc.panel,
  contextTag = loc.tag || null,
  contextRequestId = loc.request || null,
  sheet = null,
  envelope = null,
  budgetUsd = null,
  comparisonLocation = loc,
  starterQuestions,
  placeholder = "Ask about scope, shifts or a change…",
  contextNote,
  initialQuestion = null,
  onInitialQuestionConsumed,
}: PlanningAnswerBodyProps) {
  const [draft, setDraft] = useState("");
  const [showSources, setShowSources] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  type Version = typeof reads.comparison.revision;
  type Prior = { question: string; summary: string };
  const [submission, setSubmission] = useState<{
    question: string; id: number; liveFor?: Version; revision?: Version; turn: string; earlier: Prior[]; choiceId?: string;
  }>({ question: "", id: 0, turn: "", earlier: [] });
  const scopeKey = JSON.stringify(scopeItems);
  const [pickedResult, setPickedResult] = useState<{
    id: number; data: Answer | null; loading: boolean; error: string | null;
    revision?: Version; scopeKey: string;
  }>({ id: 0, data: null, loading: false, error: null, scopeKey: "" });
  const [staleNotice, setStaleNotice] = useState(false);
  const consumedNonceRef = useRef<number | null>(null);
  const choiceAbort = useRef<AbortController | null>(null);
  useEffect(() => () => { choiceAbort.current?.abort(); }, []);
  // The user's explicit request applies to this preview only, even if the
  // refreshed work list happens to contain the same request versions.
  const { data: preview, revision, loading, error: previewError } = reads.comparison;
  const live = Boolean(revision && submission.liveFor === revision);
  const samePlan = submission.revision === revision;
  const earlier = samePlan ? submission.earlier : [];
  // A stale shared cut list must not hide an independent shift or pack review.
  const defaultScope = panel === "scope" && !submission.question;
  // Never re-run a consumed one-time clarification choice_id via useRead when scopeItems refresh,
  // and clear any clarified answer immediately if the selection revision or scope changes.
  const choiceMatchesScope = Boolean(
    submission.choiceId && pickedResult.revision === revision && pickedResult.scopeKey === scopeKey
  );
  useEffect(() => {
    if (submission.choiceId && (pickedResult.revision !== revision || pickedResult.scopeKey !== scopeKey)) {
      choiceAbort.current?.abort();
      choiceAbort.current = null;
      setPickedResult({ id: 0, data: null, loading: false, error: null, scopeKey: "" });
      setSubmission((prev) => (prev.choiceId ? { ...prev, choiceId: undefined, turn: "" } : prev));
      setStaleNotice(true);
    }
  }, [submission.choiceId, pickedResult.revision, pickedResult.scopeKey, revision, scopeKey]);
  const usingChoice = choiceMatchesScope;
  const pendingLaunch = Boolean(
    initialQuestion && initialQuestion.view === view && consumedNonceRef.current !== initialQuestion.nonce
  );
  const key = pendingLaunch || usingChoice || staleNotice || (defaultScope && !preview) || (loading && submission.question) ? null : String(submission.id);
  const activeBudgetUsd = normalizeBudgetUsd(budgetUsd);
  const contextPayload = {
    ...comparisonBody(comparisonLocation),
    view,
    tag: contextTag,
    request_id: contextRequestId,
    scenario: comparisonLocation.scenario,
    panel,
    shift: loc.shift,
    ...(sheet ? { sheet } : {}),
    ...(envelope ? { envelope } : {}),
    ...(activeBudgetUsd !== null ? { budget_usd: activeBudgetUsd } : {}),
  };
  const read = useRead(key, (signal) => apiFetch<Answer>("/api/v1/planning/answer", {
    method: "POST", signal, body: {
      ...contextPayload,
      turn: submission.question ? (samePlan ? submission.turn : "") : undefined,
      expected_snapshot: preview?.snapshot, question: submission.question,
      use_live_ai: live,
    },
  }), scopeItems);
  const data = usingChoice ? pickedResult.data : staleNotice ? null : read.data;
  const requestLoading = usingChoice ? pickedResult.loading : staleNotice ? false : read.loading;
  // Leave the controls mounted during a live call so a second tap cannot
  // land on a suggestion and replace the answer with a different question.
  const askingAI = Boolean(live && !usingChoice && requestLoading);
  const canAskLive = askingAI || data?.live_access === "available";
  const error = (defaultScope && previewError) || (usingChoice ? pickedResult.error : staleNotice ? null : read.error);
  const baseStarters = starterQuestions ?? questions[panel];
  const examples = starterQuestions
    ? [...starterQuestions]
    : [...questions[panel], "Brief the turnaround manager"];
  if (!starterQuestions && reads.schedule.data?.network && panel !== "pack") {
    examples.push(panel === "shift" ? "What if ACT-5A-140 slips by 2 shifts?" : "What if we lose two scaffolding crews?");
  }
  function submit(raw: string, withAI = false, reset = false) {
    choiceAbort.current?.abort();
    choiceAbort.current = null;
    const question = raw.trim();
    const again = !reset && samePlan && question === submission.question && !submission.choiceId;
    const previous = submission.question && data?.turn && question && !reset && !again
      ? { question: submission.question, summary: data.facts[0]?.text ?? data.limit } : null;
    setShowSources(false);
    setStaleNotice(false);
    setDraft(question);
    setPickedResult({ id: 0, data: null, loading: false, error: null, scopeKey: "" });
    setSubmission({
      question, revision, liveFor: withAI ? revision : undefined, id: submission.id + 1,
      turn: again ? submission.turn : previous ? data?.turn ?? "" : "",
      earlier: previous ? [...earlier, previous].slice(-4) : again ? earlier : [],
      choiceId: undefined,
    });
  }
  const submitRef = useRef(submit);
  submitRef.current = submit;
  useEffect(() => {
    if (!initialQuestion || initialQuestion.view !== view) return;
    if (consumedNonceRef.current === initialQuestion.nonce) return;
    consumedNonceRef.current = initialQuestion.nonce;
    const text = initialQuestion.text.trim();
    if (text) {
      submitRef.current(text, false, true);
    }
    onInitialQuestionConsumed?.(initialQuestion.nonce);
  }, [initialQuestion, view, onInitialQuestionConsumed]);

  function chooseClarification(opt: ClarificationOption) {
    if (!data?.turn) return;
    choiceAbort.current?.abort();
    const controller = new AbortController();
    choiceAbort.current = controller;
    const nextId = submission.id + 1;
    const turnToken = data.turn;
    setShowSources(false);
    setStaleNotice(false);
    setSubmission({
      question: submission.question,
      revision,
      liveFor: submission.liveFor,
      id: nextId,
      turn: turnToken,
      earlier,
      choiceId: opt.choice_id,
    });
    setPickedResult({ id: nextId, data: null, loading: true, error: null, revision, scopeKey });
    apiFetch<Answer>("/api/v1/planning/answer", {
      method: "POST",
      signal: controller.signal,
      body: {
        ...contextPayload,
        turn: turnToken, choice_id: opt.choice_id,
        expected_snapshot: preview?.snapshot, question: submission.question,
        use_live_ai: false,
      },
    }).then((ans) => {
      if (controller.signal.aborted) return;
      setPickedResult({ id: nextId, data: ans, loading: false, error: null, revision, scopeKey });
    }).catch((err: unknown) => {
      if (controller.signal.aborted) return;
      const msg = err instanceof Error ? err.message : "Could not run that clarification option.";
      setPickedResult({ id: nextId, data: null, loading: false, error: msg, revision, scopeKey });
    });
  }

  return <section className="answer-body" aria-label="Planning answer">
    {contextNote && <p className="answer-context">{contextNote}</p>}
    <form onSubmit={(e) => { e.preventDefault(); submit(draft); }}>
      <textarea ref={input} rows={2} aria-label="Planning question" maxLength={400}
        placeholder={placeholder} autoComplete="off" value={draft}
        onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            if (!askingAI) submit(draft);
          }
        }} />
      <button type="submit" disabled={askingAI}>Ask (no AI)</button>
    </form>
    {(data || askingAI) && <div className="answer-method">
      {!data ? <small>Waiting for AI</small>
        : data.decision === "local" && data.explanation === "local" ? <small>Local evidence · No model call</small>
        : <small>Question · {mode[data.decision]}<br />{data.topic === "analysis" ? "Read plan" : "Brief"} · {mode[data.explanation]}</small>}
      {data?.live_access === "sign_in" && <button type="button" className="bare" onClick={onSignIn}>Admin sign-in for AI</button>}
      {canAskLive && <button type="button" className="answer-live" disabled={loading || askingAI}
        onClick={() => submit(draft, true)}>Ask external AI</button>}
    </div>}
    {canAskLive && <small className="answer-consent">
      Ask external AI sends your question and planning context to external models. Use synthetic data only.
    </small>}
    {submission.question && <div className="answer-thread">
      <button type="button" className="bare" onClick={() => {
        submit("", false, true);
        input.current?.focus();
      }}>Start over</button>
      {earlier.length > 0 && <details><summary>Earlier {earlier.length === 1 ? "question" : "questions"}</summary>
        {earlier.map((row, i) => <div key={i}><strong>{row.question}</strong><p>{row.summary}</p></div>)}
      </details>}
    </div>}
    {(!submission.question || baseStarters.includes(submission.question)) && <div className="answer-questions">
      {examples.map(q => <button className="bare" key={q} type="button"
        disabled={askingAI} onClick={() => submit(q, false, true)}>{q}</button>)}
    </div>}
    {previewError && comparisonLocation.cuts && <p role="alert">
      Scope preview unavailable. <button type="button" className="bare" onClick={() => navigate({ cuts: null })}>Use preset cuts</button>
    </p>}
    {((loading && !key && !usingChoice) || requestLoading) && <p role="status">{live && !usingChoice ? "Checking the evidence with AI…" : "Checking the evidence…"}</p>}
    {staleNotice && <p role="status">
      The selection changed. <button type="button" className="bare" onClick={() => submit(draft, false, true)}>Ask again</button>
    </p>}
    {error && <p role="alert">{error} <button type="button" className="bare" onClick={() => {
      reads.comparison.retry();
      submit(draft, false, true);
    }}>Refresh plan</button></p>}
    {data && <>
      <div role="status" aria-atomic="true">
        <div className="answer-head"><strong>{headings[data.topic]}</strong><span>{day(data.as_of_utc, true)}</span></div>
        {submission.question && draft.trim() !== submission.question && <p>Answer to “{submission.question}”</p>}
        {data.reading && <p className="answer-reading">{data.reading}</p>}
        {data.facts.slice(0, data.visible).map((row, index) => <p key={row.key} className="answer-fact">
          <span aria-hidden="true">{index + 1}</span>{row.text}
        </p>)}
      </div>
      {!!data.clarifications?.length && <div className="answer-clarifications" role="group" aria-label="Clarification options">
        {data.clarifications.map((opt) => <button type="button" key={opt.choice_id} className="answer-choice"
          disabled={askingAI} onClick={() => chooseClarification(opt)}>
          {opt.label}
        </button>)}
      </div>}
      {data.tables?.map((table, i) => <AnswerTable key={`${submission.id}-${i}`} table={table} secondary={i > 0} />)}
      <p className="answer-limit">{data.limit}</p>
      {!!data.follow_ups?.length && <div className="answer-next">
        {data.follow_ups.map((q) => <button type="button" key={q} className="text-link" onClick={() => submit(q, live)}>
          {q}
        </button>)}
      </div>}
      {data.facts.length > 0 && <>
        <button type="button" className="text-link" aria-expanded={showSources} onClick={() => setShowSources(!showSources)}>
          {showSources ? "Hide sources" : "Show sources"} <span aria-hidden="true">({data.facts.length})</span>
        </button>
        {showSources && <>
          <ol className="answer-evidence">
            {data.facts.map((row) => <Evidence key={row.key} row={row} reads={reads} navigate={navigate} />)}
          </ol>
          {data.tables?.map((table, i) => <details key={i} className="answer-records">
            <summary>{table.title} · {table.source}</summary>
            <p>{table.basis}</p>
            <span className="mono">{table.records.join(", ")}</span>
          </details>)}
        </>}
      </>}
    </>}
  </section>;
}

export function PlanningAnswer(props: DecisionProps) {
  const open = props.location.ask;
  const setOpen = (ask: boolean) => props.navigate({ ask }, true);
  const button = useRef<HTMLButtonElement>(null);
  const { location: loc } = props;
  // A changed selection cancels the old request and starts locally. Only an
  // explicit button press may send a question outside the exercise.
  const key = JSON.stringify([loc.exercise, loc.tag, loc.request, loc.panel, loc.shift, loc.month,
    loc.scenario, loc.preset, loc.cuts]);
  return <div className="planning-answer" onKeyDown={(event) => {
    if (open && event.key === "Escape") {
      event.stopPropagation();
      setOpen(false);
      button.current?.focus();
    }
  }}>
    <button type="button" ref={button} className="answer-launch" aria-expanded={open}
      onClick={() => setOpen(!open)}>
      <svg aria-hidden="true" width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round">
        <path d="M3 3h14v11H9l-5 4v-4H3zM6 7h8M6 10h5" />
      </svg>
      Ask the Twin
      <span aria-hidden="true">{open ? "−" : "+"}</span>
    </button>
    {open && <PlanningAnswerBody key={key} {...props} />}
  </div>;
}
