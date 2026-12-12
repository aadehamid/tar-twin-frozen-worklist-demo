import { useState } from "react";
import type { Comparison } from "../decisionData";
import { number, usd } from "./decisionParts";

export function PracticeCases({ drills }: { drills: NonNullable<Comparison["drills"]> }) {
  const { setup, tag_cases: cases } = drills;
  const [removed, setRemoved] = useState<string[]>([]);
  const [example, setExample] = useState(0);
  const [decision, setDecision] = useState("");
  const item = cases[example];
  const retained = setup.users.filter((job) => !removed.includes(job.id));
  return <details className="practice">
    <summary>Practice with separate examples</summary>
    <p>{drills.record_id} · These choices stay here. They cannot change the workshop list.</p>
    <h4>{setup.name}</h4>
    <p>{setup.basis}. Remove one user at a time.</p>
    {setup.users.map((job) => <label className="check-line" key={job.id}>
      <input type="checkbox" checked={removed.includes(job.id)} onChange={(e) => setRemoved(
        e.target.checked ? [...removed, job.id] : removed.filter((v) => v !== job.id))} />
      Remove {job.equipment_tag} · {job.id}
    </label>)}
    <p aria-live="polite">{retained.length ? `${retained.length} remaining · ${number(setup.hours)} h · ${usd(setup.cost_usd)} still needed`
      : `No users left · ${number(setup.hours)} h · ${usd(setup.cost_usd)} released from this example`}.</p>
    {item && <>
      <h4>Would you assign a tag?</h4>
      <select aria-label="Practice tag case" value={example} onChange={(e) => { setExample(Number(e.target.value)); setDecision(""); }}>
        {cases.map((c, i) => <option value={i} key={c.id}>{c.id}</option>)}
      </select>
      <p>{item.title} · {item.area}<br /><strong>{item.equipment_text}</strong></p>
      <div className="choice-tools">
        {["Propose a tag", "Ask the originator"].map((text) =>
          <button key={text} type="button" aria-pressed={decision === text} onClick={() => setDecision(text)}>{text}</button>)}
      </div>
      {decision && <p role="status">{decision === "Propose a tag"
        ? "Check the exact equipment number, location and description against the drawing. Resolve any conflict before confirmation."
        : "Ask for the equipment number and the marked drawing. Leave the request unassigned while the evidence is incomplete."}</p>}
    </>}
  </details>;
}
