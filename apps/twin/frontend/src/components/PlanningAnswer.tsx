import { useRef, useState } from "react";
import { apiFetch } from "../api";
import { comparisonBody, useRead } from "../decisionData";
import { day, Source, type DecisionProps } from "./decisionParts";
import "./planningAnswer.css";

type Fact = {
  key: string; text: string; source: string;
  document?: string; pages?: number[]; sheet?: string;
};
type Method = "local" | "live" | "cached" | "fallback";
type Answer = {
  topic: keyof typeof headings;
  as_of_utc: string;
  decision: Method;
  explanation: Method;
  live_access: "off" | "sign_in" | "available";
  limit: string; visible: number; facts: Fact[];
};

const headings = {
  brief: "Manager brief", setups: "Shared setups",
  scope: "Scope challenge", capacity: "Crew capacity", value: "Cost and savings",
  shift: "Area review", handover: "Next shift", pack: "Work pack review",
  materials: "Material readiness", lesson: "Previous finding", unknown: "Check the selection",
};
const questions = {
  scope: ["Can we free a crew?", "What can Finance count?"],
  shift: ["What changes next shift?", "What still needs review?"],
  pack: ["Is the spare ready?", "What changed since the last turnaround?"],
};
const mode = { local: "Local", live: "Live AI", cached: "Cached AI", fallback: "Local fallback" };

function Evidence({ row, reads, navigate }: Pick<DecisionProps, "reads" | "navigate"> & { row: Fact }) {
  const name = row.key === "board" ? "Exchanger report" : row.key === "basis" ? "Board minutes" : "Repair register";
  return <li>
    <p>{row.text}</p>
    <span className="mono">{row.source}</span>
    {row.document && row.pages?.map(page => <Source key={page} reads={reads} id={row.document!} name={name} page={page} />)}
    {row.sheet && <button className="text-link" type="button" onClick={() => navigate({ sheet: row.sheet!, view: "pid" })}>
      Open {row.sheet} →
    </button>}
  </li>;
}

function Question({ location: loc, reads, navigate, onSignIn, scopeItems }: DecisionProps) {
  const [draft, setDraft] = useState("");
  const [showSources, setShowSources] = useState(false);
  const [submission, setSubmission] = useState<{ question: string; id: number; liveFor?: typeof reads.comparison.revision }>({
    question: "", id: 0,
  });
  // The user's explicit request applies to this preview only, even if the
  // refreshed work list happens to contain the same request versions.
  const { data: preview, revision, loading, error: previewError } = reads.comparison;
  const live = Boolean(revision && submission.liveFor === revision);
  // A stale shared cut list must not hide an independent shift or pack review.
  const defaultScope = loc.panel === "scope" && !submission.question;
  const key = (defaultScope && !preview) || (loading && submission.question) ? null : String(submission.id);
  const read = useRead(key, (signal) => apiFetch<Answer>("/api/v1/planning/answer", {
    method: "POST", signal, body: {
      ...comparisonBody(loc), tag: loc.tag, request_id: loc.request || null,
      scenario: loc.scenario, panel: loc.panel, shift: loc.shift,
      expected_snapshot: preview?.snapshot, question: submission.question, use_live_ai: live,
    },
  }), scopeItems);
  const data = read.data;
  // Leave the controls mounted during a live call so a second tap cannot
  // land on a suggestion and replace the answer with a different question.
  const askingAI = live && read.loading;
  const canAskLive = askingAI || data?.live_access === "available";
  const error = (defaultScope && previewError) || read.error;
  function submit(question: string, live = false) {
    setShowSources(false);
    setDraft(question);
    setSubmission({ question: question.trim(), liveFor: live ? revision : undefined, id: submission.id + 1 });
  }

  return <section className="answer-body" aria-label="Planning answer">
    <form onSubmit={(e) => { e.preventDefault(); submit(draft); }}>
      <input type="text" aria-label="Planning question" maxLength={400} placeholder="Ask about this plan"
        autoComplete="off" value={draft} onChange={(e) => setDraft(e.target.value)} />
      <button type="submit" disabled={askingAI}>Ask</button>
    </form>
    {(data || askingAI) && <div className="answer-method">
      {!data ? <small>Waiting for AI</small>
        : data.decision === "local" && data.explanation === "local" ? <small>Local evidence · No model call</small>
        : <small>Question · {mode[data.decision]}<br />Brief · {mode[data.explanation]}</small>}
      {data?.live_access === "sign_in" && <button type="button" className="bare" onClick={onSignIn}>Admin sign-in for AI</button>}
      {canAskLive && <button type="button" className="answer-live" disabled={loading || askingAI}
        onClick={() => submit(draft, true)}>Ask with AI</button>}
    </div>}
    {canAskLive && <small className="answer-consent">
      Ask with AI sends your question and planning facts to external models. Use synthetic data only.
    </small>}
    <div className="answer-questions">
      {[...questions[loc.panel], "Brief the turnaround manager"].map((q) => <button className="bare" key={q}
        type="button" disabled={askingAI} onClick={() => submit(q)}>{q}</button>)}
    </div>
    {previewError && loc.cuts && <p role="alert">
      Scope preview unavailable. <button type="button" className="bare" onClick={() => navigate({ cuts: null })}>Use preset cuts</button>
    </p>}
    {((loading && !key) || read.loading) && <p role="status">{live ? "Checking the evidence with AI…" : "Checking the evidence…"}</p>}
    {error && <p role="alert">{error} <button type="button" className="bare" onClick={() => {
      reads.comparison.retry();
      submit(draft);
    }}>Refresh plan</button></p>}
    {data && <>
      <div role="status" aria-atomic="true">
        <div className="answer-head"><strong>{headings[data.topic]}</strong><span>{day(data.as_of_utc, true)}</span></div>
        {submission.question && draft.trim() !== submission.question && <p>Answer to “{submission.question}”</p>}
        {data.facts.slice(0, data.visible).map((row, index) => <p key={row.key} className="answer-fact">
          <span aria-hidden="true">{index + 1}</span>{row.text}
        </p>)}
        <p className="answer-limit">{data.limit}</p>
      </div>
      {data.facts.length > 0 && <>
        <button type="button" className="text-link" aria-expanded={showSources} onClick={() => setShowSources(!showSources)}>
          {showSources ? "Hide sources" : "Show sources"} <span aria-hidden="true">({data.facts.length})</span>
        </button>
        {showSources && <ol className="answer-evidence">
          {data.facts.map((row) => <Evidence key={row.key} row={row} reads={reads} navigate={navigate} />)}
        </ol>}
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
    {open && <Question key={key} {...props} />}
  </div>;
}
