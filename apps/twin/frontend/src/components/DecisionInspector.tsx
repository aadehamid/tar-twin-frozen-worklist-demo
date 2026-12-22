import { useEffect, useRef, useState, type ReactNode } from "react";
import type { DecisionData } from "../decisionData";
import { scopeTag, type Navigate, type Panel } from "../plannerLocation";
import type { EquipmentDetail, ScopeItem } from "../types";
import { AskTwinDrawer } from "./AskTwinDrawer";
import type { AskInitialQuestion } from "./PlanningAnswer";
import { RepairRegister, ScopeBrief, ScopeChoices } from "./ScopeDecision";
import { PackBrief, PackSummary, ShiftBrief, ShiftSummary } from "./FieldDecision";
import { day, number, Source, type DecisionProps } from "./decisionParts";

export function MeetingHeader({ location: loc, reads, equipment, onSelectTag, navigate }: DecisionProps & {
  equipment: EquipmentDetail[];
}) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      window.prompt("Copy the link to this decision", window.location.href);
    }
  }
  return <header className="meeting-head">
    <div>
      <div className="plant-id">Refinery A <span>/</span> TAR-5A-2028 <span>/</span> Synthetic</div>
      <h1>Unit 5A plot plan</h1>
    </div>
    <div className="selection-controls">
      <label>Equipment
        <select aria-label="Equipment" value={loc.tag} onChange={(e) => onSelectTag(e.target.value)}>
          {!equipment.some((a) => a.tag === loc.tag) && <option value={loc.tag}>Select equipment</option>}
          {[...equipment].sort((a,b) => a.tag.localeCompare(b.tag)).map((e) => <option key={e.tag} value={e.tag}>{e.tag}</option>)}
        </select>
      </label>
      <label>Evidence date
        <select aria-label="Evidence date" value={loc.month} disabled={!reads.dates.data}
          onChange={(e) => navigate({ month: e.target.value })}>
          {!reads.dates.data && <option>{reads.dates.error ? "Unavailable" : loc.month}</option>}
          {reads.dates.data?.map(({ label, at }) => <option key={label} value={label}>{day(at, true)} · {label}</option>)}
        </select>
      </label>
      <button className="copy-link" type="button" onClick={copy} title="Copy link to this decision">
        <svg viewBox="0 0 24 24" fill="none" width="18" height="18" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
          <path d="M9 15l6-6M7 11l-2 2a4.25 4.25 0 0 0 6 6l2-2M11 7l2-2a4.25 4.25 0 0 1 6 6l-2 2" />
        </svg>
        <span aria-live="polite">{copied ? "Copied" : "Copy link"}</span>
      </button>
    </div>
  </header>;
}

function SignIn({ onSignIn }: { onSignIn: () => void }) {
  return <p className="action-line"><button type="button" onClick={onSignIn}>Sign in</button> to review dated planning evidence.</p>;
}

export function PlanningStrip(props: DecisionProps) {
  const { location, signedIn, reads } = props;
  if (!signedIn) return <SignIn onSignIn={props.onSignIn} />;
  if (location.panel === "scope") return <ScopeChoices {...props} />;
  if (location.panel === "shift") return <ShiftSummary {...props} />;
  return <PackSummary tag={location.tag} reads={reads} />;
}

const tabs: { id: Panel; title: string }[] = [
  { id: "scope", title: "Scope" }, { id: "shift", title: "Shift" }, { id: "pack", title: "Work pack" },
];
export function DecisionTabs({ panel, navigate }: { panel: Panel; navigate: Navigate }) {
  function select(next: Panel) {
    navigate({ panel: next });
    if (window.matchMedia("(max-width: 850px)").matches) {
      requestAnimationFrame(() => document.querySelector(".planning-left > .plan-strip")?.scrollIntoView({ block: "nearest" }));
    }
  }
  return <div className="decision-tabs" role="tablist" aria-label="Equipment views">
    {tabs.map(({ id, title }, index) => <button
      key={id} type="button" role="tab" id={`panel-${id}`} aria-controls="decision-body"
      aria-selected={panel === id} tabIndex={panel === id ? 0 : -1}
      onClick={() => select(id)}
      onKeyDown={(event) => {
        const count = tabs.length;
        const next = { ArrowLeft: (index + count - 1) % count, ArrowRight: (index + 1) % count,
          Home: 0, End: count - 1 }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        select(tabs[next].id);
        document.getElementById(`panel-${tabs[next].id}`)?.focus();
      }}>{title}</button>)}
  </div>;
}

type InspectorProps = DecisionProps & {
  stacked: boolean;
  askReady?: boolean;
  askInitialQuestion?: AskInitialQuestion | null;
  onAskInitialQuestionConsumed?: (nonce: number) => void;
  asset: EquipmentDetail | null;
  jobs: ScopeItem[];
  children: ReactNode;
  onOpenPid: (sheet: string, tag: string) => void;
  onOpenGraph: (tag: string) => void;
  onRaise: (tag: string) => void;
  onOpenDocuments?: (tag: string) => void;
};

function Premise({ reads, navigate, onSelectTag }: DecisionProps) {
  const issued = reads.comparison.data;
  if (!issued?.basis) return null;
  const brief = reads.documents.find((d) => d.id === "ART-U5A-07-PDF");
  const memo = reads.documents.find((d) => d.id === "DOC-PDF-01");
  if (!brief && !memo) return null;
  return <details>
    <summary>Why this outage?</summary>
    <p>Daily margin is an unvalidated planning estimate. The work list alone cannot show a change in outage length.</p>
    {brief && <div className="entry">
      <strong>{day(brief.delivered_at, true)} · Readiness</strong>
      <p>{brief.summary || brief.preview_text}</p>
      <Source reads={reads} id={brief.id} page={1} name="Readiness brief" />
    </div>}
    {memo && <div className="entry">
      <strong>{day(memo.delivered_at, true)} · Reload planning</strong>
      <p>{memo.summary}</p>
      <Source reads={reads} id={memo.id} page={1} name="Catalyst memo" />
      {issued.register && <Source reads={reads} id={issued.register.source_id} page={3} name="Board minutes" />}
    </div>}
    {memo && <button type="button" className="text-link" onClick={() => {
      onSelectTag("R-5102");
      navigate({ view: "telemetry" });
    }}>Inspect R-5102 at {day(reads.at, true)} →</button>}
  </details>;
}

function Calendar({ reads }: { reads: DecisionData }) {
  const event = reads.comparison.data?.calendar;
  if (!event) return null;
  return <details>
    <summary>Outage calendar</summary>
    <p>{event.record_id} · {event.owner_role}</p>
    <p>Planned outage from {day(event.window_start_utc)} to {day(event.window_end_utc, true)}. This schedule supersedes the {event.supersedes.planned_start} premise.</p>
    <p>Freeze target {day(event.freeze_target_utc, true)}. Check IMPACT Web for the actual freeze.</p>
  </details>;
}

export function DecisionInspector(props: InspectorProps) {
  const { asset, location: loc, navigate, reads, jobs, signedIn, onSelectRequest, children } = props;
  const panelRef = useRef<HTMLElement>(null);
  useEffect(() => { panelRef.current?.scrollTo({ top: 0 }); }, [loc.tag, loc.panel, loc.month, loc.request]);
  const current = loc.month === "T-0";
  const selected = current ? props.scopeItems.find((r) =>
    r.request_id === loc.request && scopeTag(r) === loc.tag) : undefined;
  const confirmed = jobs.filter((r) => r.match_status === "accepted").length;
  const proposed = jobs.filter((r) => r.match_status === "needs_review" && r.proposal?.tag).length;
  return <section ref={panelRef} className="equipment-decision" aria-label="Equipment decision">
    {!props.stacked && <DecisionTabs panel={loc.panel} navigate={navigate} />}
    <div className="decision-body" id="decision-body" tabIndex={-1} role="tabpanel" aria-labelledby={`panel-${loc.panel}`}>
      {!asset ? <p>Choose a mapped asset to review its work.</p> : <>
        <div className="identity">
          <div className="identity-heading"><h2>{asset.tag}</h2>
            <span className="zone-label">{asset.area}</span>
            {loc.panel !== "shift" && <span className="shift-note">Shift {loc.shift}</span>}
          </div>
          <p>{asset.description}</p>
          <div className="request-context">
            {current && jobs.length > 0 ? <select value={selected?.request_id ?? ""} aria-label="Work request" onChange={(e) => onSelectRequest(e.target.value)}>
              {!selected && <option value="">Choose a request</option>}
              {selected && !selected.active && <option value={selected.request_id}>{selected.request_id}</option>}
              {jobs.map((it) => <option key={it.request_id} value={it.request_id}>{it.request_id}</option>)}
            </select> : <span className="mono">{loc.request || "No request selected"}</span>}
            <span>{current ? `${confirmed} confirmed · ${proposed} proposed` : "Earlier evidence"}</span>
          </div>
        </div>
        <AskTwinDrawer
          {...props}
          ready={props.askReady ?? true}
          view="plot"
          initialQuestion={props.askInitialQuestion}
          onInitialQuestionConsumed={props.onAskInitialQuestionConsumed}
        />
        {selected && !selected.active && <div className="attention">
          {selected.status[0].toUpperCase() + selected.status.slice(1).replaceAll("_", " ")} in IMPACT Web · Outside active scope
        </div>}
        {!signedIn ? <p>The map remains available. Dated records require a signed-in member.</p>
          : loc.panel === "scope" ? <ScopeBrief {...props} item={selected} />
          : loc.panel === "shift" ? <ShiftBrief {...props} />
          : <PackBrief {...props} />}
        {signedIn && <RepairRegister key={loc.month} {...props} />}
        <div className="record-actions">
          {current && selected && <button type="button" onClick={() => navigate({ view: "trace" })}>Trace {selected.request_id.split("-").pop()}</button>}
          <button type="button" onClick={() => props.onOpenPid(asset.sheet, asset.tag)}>P&amp;ID</button>
          <button type="button" onClick={() => props.onOpenGraph(asset.tag)}>Graph</button>
          {current && props.onOpenDocuments && <button type="button" onClick={() => props.onOpenDocuments?.(asset.tag)}>Sources</button>}
        </div>
        {current && selected && <details>
          <summary>Request and match</summary>
          <p className="mono">{selected.request_id} · {selected.mandatory ? "Mandatory" : "Discretionary"} · {number(selected.estimate_hours)} h</p>
          <p>{selected.title}</p>
          <p>{selected.proposal?.evidence_text || selected.equipment_text}</p>
          {selected.active && selected.match_status === "needs_review" && <button type="button" onClick={() => navigate({ view: "review" })}>Review proposed tag</button>}
        </details>}
        {signedIn && <><Calendar reads={reads} /><Premise {...props} /></>}
        {children}
        {props.stacked && <button className="quiet-action" type="button"
          onClick={() => document.querySelector(".meeting-head")?.scrollIntoView()}>Back to map</button>}
        {current && <button type="button" className="quiet-action" onClick={() => props.onRaise(asset.tag)}>Raise change request</button>}
      </>}
    </div>
  </section>;
}
