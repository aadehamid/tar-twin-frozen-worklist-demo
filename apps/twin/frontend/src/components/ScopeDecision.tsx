import { useState } from "react";
import { hasOptions, type Comparison, type Option } from "../decisionData";
import { scopeTag, type Scenario } from "../plannerLocation";
import type { ScopeItem } from "../types";
import { day, label, Loading, number, Requests, signed, Source, usd, type DecisionProps } from "./decisionParts";
import { PracticeCases } from "./PracticeCases";

const titles: Record<Scenario, string> = {
  hold: "Leave space open",
  refill: "Refill to budget",
  protect: "Keep review items",
  mandatory: "Mandatory only",
};

function unavailable(data: Comparison) {
  switch (data.snapshot_status) {
    case "historical": return "Earlier evidence only. Use the latest date to compare the current intake.";
    case "no_active_scope": return "No active requests. Review the decisions in IMPACT Web.";
    case "awaiting_sync": return "Sync the requests from IMPACT Web to compare the scope.";
    case "reconcile_decision": return "Check the board decision against IMPACT Web before comparing cuts.";
    default: return "The estimate basis is unavailable for this date or role.";
  }
}

export function ScopeChoices({ location: loc, navigate, reads, scopeItems, onSelectRequest }: DecisionProps) {
  const read = reads.comparison;
  const data = read.data;
  const [editing, setEditing] = useState(false);
  if (!data) return <div className="plan-strip">
    <Loading name="scope comparison" read={read} />
    {read.error && loc.cuts && <button type="button" onClick={() => navigate({ cuts: null })}>Reset cuts</button>}
  </div>;
  const omitted = data.inactive_mandatory;
  const warning = omitted.length > 0 && <details className="strip-extra attention">
    <summary>Mandatory work outside active scope · {omitted.length}</summary>
    <div>Check these decisions with the board. The estimates exclude these requests.</div>
    <Requests ids={omitted.map((row) => row.request_id)} onPick={(request) => {
      const item = scopeItems.find((r) => r.request_id === request);
      if (item && scopeTag(item)) onSelectRequest(request);
      else navigate({ view: "trace", request });
    }} />
  </details>;
  if (!hasOptions(data)) return <section className="plan-strip action-line" aria-label="Scope comparison">
    {unavailable(data)}{warning}
  </section>;
  const { cases, basis, candidate_ids: candidates, selected_ids: selected } = data;
  const start = cases.original;
  const option = cases[loc.scenario];
  const set = (v: Scenario) => navigate({ scenario: v });
  return <section className="plan-strip" aria-label="Scope comparison">
    <div className="strip-head">
      <strong>{data.snapshot_status === "frozen_preview" ? "Frozen list · what if" : "What changes with the cuts?"}</strong>
      <span>{usd(basis.budget_usd)} preview</span>
      <button className="bare" type="button" aria-expanded={editing} onClick={() => setEditing(!editing)}>
        Choose cuts <span>({selected.length})</span> {editing ? "−" : "+"}
      </button>
    </div>
    {warning}
    {editing && <div className="cut-edit">
      <div className="choice-tools">
        <select aria-label="Cut candidates" value={loc.preset} onChange={(e) =>
          navigate({ preset: e.target.value === "bay" ? "bay" : "last_five", cuts: null, scenario: "hold" })}>
          <option value="bay">Exchanger bay</option><option value="last_five">Last five above the line</option>
        </select>
        <button type="button" onClick={() => navigate({ cuts: null })}>{candidates.length >= 5 ? "All five" : "Reset"}</button>
        <button type="button" onClick={() => navigate({ cuts: [] })}>Clear</button>
      </div>
      <div className="cut-list">
        {candidates.map((id) => {
          const item = scopeItems.find((r) => r.request_id === id);
          const included = selected.includes(id);
          return <label key={id} title={item?.title}>
            <input type="checkbox" checked={included} disabled={!included && selected.length >= 5}
              onChange={() => navigate({ cuts: included ? selected.filter((s) => s !== id) : [...selected, id] })} />
            <span>{id}</span><small>{item && scopeTag(item)} · {item && number(item.estimate_hours)} h</small>
          </label>;
        })}
      </div>
      <p>Check up to five discretionary requests to leave out. Mandatory work stays in every option.</p>
    </div>}
    <div className="compare-row">
      <div className="start-value">
        <span>Original · {start.count} jobs</span>
        <b>{number(start.hours)} h</b><small>{usd(start.cost_usd)}</small>
      </div>
      {(["hold", "refill"] as const).map((choice) => <button type="button" key={choice}
        aria-pressed={loc.scenario === choice} onClick={() => set(choice)}>
        <span>{titles[choice]}</span>
        <b>{signed(cases[choice].delta_hours)} h</b>
        <small>{signed(cases[choice].delta_usd, true)}</small>
      </button>)}
    </div>
    <div className="option-foot" aria-live="polite">
      <span>{option.count} jobs · {number(option.hours)} h · {usd(option.cost_usd)}</span>
      <span className={option.over_capacity_count ? "attention" : ""}>
        {option.over_capacity_count} crafts over limit
      </span>
    </div>
    {loc.scenario === "refill" && <div className="strip-extra">
      {option.added_ids.length} jobs add {number(option.added_direct_hours)} direct hours after the cuts.
    </div>}
    {loc.scenario === "protect" && <div className="strip-extra">Keep active work linked to repairs and board questions. Inactive requests stay out.</div>}
    {loc.scenario === "mandatory" && <div className="strip-extra">The minimum scope keeps {option.setup_count} shared setups. Cuts have no effect on this option.</div>}
    <div className="other-options">
      {(["protect", "mandatory"] as const).map((v) =>
        <button type="button" key={v} aria-pressed={v === loc.scenario} onClick={() => set(v)}>{titles[v]}</button>)}
      <span>{usd(Math.abs(basis.budget_usd - option.cost_usd))} {option.within_budget ? "under" : "over"} budget</span>
    </div>
  </section>;
}

function Capacity({ option, basis }: { option: Option; basis: NonNullable<Comparison["basis"]> }) {
  return <details>
    <summary>Craft limits and rates <span>{option.over_capacity_count} over</span></summary>
    <p>{option.within_budget ? "Within" : "Over"} the {usd(basis.budget_usd)} budget. {number(option.direct_hours)} direct hours plus {number(option.shared_hours)} shared hours.</p>
    <table className="tight-table">
      <caption>Workshop limits in hours</caption>
      <thead><tr><th>Craft</th><th>Rate</th><th>Hours</th><th>Limit</th><th>Over</th></tr></thead>
      <tbody>{basis.crafts.map(({ craft, rate_usd_h }) => {
        const entry = option.crafts[craft];
        return entry && <tr key={craft}>
          <th scope="row">{label(craft)}</th><td>{usd(rate_usd_h)}</td>
          <td>{number(entry.hours)}</td><td>{number(entry.capacity)}</td>
          <td className={entry.excess_hours ? "attention" : ""}>{number(entry.excess_hours)}</td>
        </tr>;
      })}</tbody>
    </table>
    <p>Rates are per hour. The limits test workload. Crew commitments and the effect on outage days remain unknown.</p>
  </details>;
}

function Value({ option, title }: { option: Option; title: string }) {
  const value = option.value;
  return <details>
    <summary>What counts as value?</summary>
    <p>{title} · Time released from this list may move to a later event.</p>
    <dl className="facts">
      <dt>Identified</dt><dd>{option.removed_ids.length} out · {option.added_ids.length} in</dd>
      <dt>Estimated</dt><dd>{value ? signed(value.estimate_change_usd, true) : "No separate estimate"}</dd>
      <dt>Approved</dt><dd>{value?.approved_usd != null ? usd(value.approved_usd) : "No finance approval"}</dd>
      <dt>Realized</dt><dd>{value?.realized_usd != null ? usd(value.realized_usd) : "No comparable actuals"}</dd>
    </dl>
    {value && <>
      <p>{value.basis_description} {value.approval_role} reviews the financial case.</p>
      <p className="subtle">{value.source_id} · rev {value.revision} · estimate {value.estimate_key.slice(0, 12)}</p>
    </>}
    <p>Compare one option with the original. Do not add alternatives, shared charges or modeled production exposure to a benefit total.</p>
  </details>;
}

export function RepairRegister({ reads, location: loc, onSelectRequest, onSelectTag }: DecisionProps) {
  const [search, setSearch] = useState("");
  const data = reads.comparison.data;
  if (!data?.basis) return <p className="lookback-heading subtle">
    {reads.comparison.loading ? "Reading the repair register…" : "Register unavailable for this role or date."}</p>;
  const option = data.cases[loc.scenario];
  const open = data.repairs.filter((r) => !r.closed);
  const q = search.trim().toLowerCase();
  const shown = open.filter((r) => [r.tag, r.equipment_tag, r.request_id, r.repair_id, r.repair_type, r.summary]
    .join(" ").toLowerCase().includes(q));
  return <details className="repair-register">
    <summary className="lookback-heading">Open repairs <span>{open.length} open</span></summary>
    <p>Keeping a request carries the obligation forward. It stays open until closure is recorded.</p>
    <input type="search" aria-label="Search temporary repairs" placeholder="Search by repair, tag or request"
      value={search} onChange={(event) => setSearch(event.target.value)} />
    {!shown.length && <p>No open repairs match this search.</p>}
    {shown.map((r) => <div className="entry" key={r.repair_id}>
      <strong>{r.repair_id} · {r.tag}</strong>
      {option && <span className={option.outside_repairs.includes(r.repair_id) ? "attention" : "subtle"}>
        {option.outside_repairs.includes(r.repair_id) ? "Outside preview" : "Included in preview"}</span>}
      <p>{r.repair_type}. {r.summary}</p>
      <p className="subtle">Installed {r.installed_date ?? "date unknown"} · {r.equipment_tag}</p>
      {option ? <Requests ids={[r.request_id]} onPick={onSelectRequest} />
        : <button className="text-link" type="button" onClick={() => onSelectTag(r.equipment_tag)}>{r.equipment_tag} · {r.request_id}</button>}
      {r.source_document && <Source reads={reads} id={r.source_document} page={r.page} name="Repair register" />}
    </div>)}
  </details>;
}

function SharedWork({ data, option, reads, onSelectRequest, location: loc }: DecisionProps & {
  data: Comparison; option: Option;
}) {
  const reg = data.register;
  const knownPairs = reg?.pair_review ?? option.pairs;
  const includedPairs = option.pairs.filter((p) => p.in_minutes).length;
  const proposed = option.pairs.filter((p) => p.computed && !p.in_minutes).length;
  const groups = option.affected_setups;
  return <>
    <details>
      <summary>Shared setups <span>{option.setup_count} needed</span></summary>
      <p>{usd(option.shared_usd)} for the selected jobs. Change from original {signed(option.delta_shared_usd, true)}. Charge each setup once, while any user remains.</p>
      {groups.map((group) => {
        const definition = reg?.groups.find((g) => g.id === group.id);
        const source = definition && reg?.allocations.find((a) => a.kind === definition.type
          && a.equipment_tags.length === definition.equipment_tags.length
          && a.equipment_tags.every((tag) => definition.equipment_tags.includes(tag)));
        return <div className="entry" key={group.id}>
          <strong>{group.name}</strong>
          <p>{group.still_needed ? "Retained" : "Removed"} · {number(group.hours)} h · {usd(group.cost_usd)}</p>
          {group.still_needed && <>
            <p>Remaining users</p><Requests ids={[...group.retained_ids, ...group.new_ids]} onPick={onSelectRequest} />
          </>}
          {reg && source && <p>Allocation for the same tags · {number(source.hours)} h · {usd(source.cost_usd)}<br />
            <Source reads={reads} id={reg.source_id} page={source.page} name="Board minutes" /></p>}
        </div>;
      })}
      {reg && reg.estimate_usd != null && reg.estimate_hours != null && <>
        <p>All groups · {usd(reg.allocation_usd)} allocated in the minutes and {usd(reg.estimate_usd)} estimated by the Twin. Reconcile {signed(reg.estimate_usd - reg.allocation_usd, true)} and {signed(reg.estimate_hours - reg.allocation_hours)} h.</p>
        <p>{reg.worked_example.reference} is a worked example only. <Source reads={reads} id={reg.source_id} page={reg.worked_example.page} name="Board minutes" /></p>
      </>}
    </details>
    <details>
      <summary>Duplicate review <span>{option.pairs.length} pairs in scope</span></summary>
      {reg ? <>
        <p>Full list · {reg.board_pairs} pairs in the minutes and {reg.computed_pairs} flagged by the Twin.</p>
        <p>{titles[loc.scenario]} · {includedPairs} documented and {proposed} additional proposals. Check the work before combining any two requests.</p>
      </> : <p>Only computed pairs are available. Board evidence is unavailable.</p>}
      {knownPairs.map((p) => <div key={p.request_ids.join("/")} className="entry">
        <span>{p.request_ids.every((id) => option.included_ids.includes(id)) ? "Both included" : "Outside this option"}</span>
        <Requests ids={p.request_ids} onPick={onSelectRequest} />
        <p>{p.reason}</p>
        {reg && p.page ? <Source reads={reads} id={reg.source_id} page={p.page} name="Board minutes" /> : <span>Computed proposal</span>}
        <p>{p.decision ?? "No decision recorded"}</p>
      </div>)}
    </details>
  </>;
}

export function ScopeBrief(props: DecisionProps & { item?: ScopeItem }) {
  const { item, reads, location: loc, navigate, onSelectRequest } = props;
  const data = reads.comparison.data;
  if (!data) return <Loading name="scope evidence" read={reads.comparison} />;
  const { challenge, basis } = data;
  const option = hasOptions(data) ? data.cases[loc.scenario] : undefined;
  const asked = challenge && challenge.equipment_tag === loc.tag && challenge.request_id === loc.request;
  const repair = data.repairs.find((r) => r.request_id === loc.request && r.equipment_tag === loc.tag && !r.closed);
  const uncovered = data.repairs.filter((r) => option?.outside_repairs.includes(r.repair_id));
  return <>
    {asked && challenge ? <div className="question">
      <span className="eyebrow">{challenge.owner_role} · {challenge.decision ? "Reconcile decision" : "Board review"}</span>
      <h3>Should this inspection stay in scope?</h3>
      <p>{challenge.reason}. {challenge.required_review}.</p>
      <Source reads={reads} id={challenge.source_id} page={challenge.page} name="Exchanger report" />
    </div> : repair ? <div className="question">
      <span className="eyebrow">{repair.repair_id} · Open repair</span>
      <h3>{repair.repair_type}</h3>
      <p>{repair.summary}</p>
      {repair.source_document && <Source reads={reads} id={repair.source_document} page={repair.page} name="Repair register" />}
    </div> : item && option ? <div className="question plain">
      <span className="eyebrow">{item.mandatory ? "Mandatory" : "Discretionary"} · {label(item.driver)}</span>
      <h3>{item.title}</h3>
      <p>{number(item.estimate_hours)} direct hours · {usd(item.estimate_cost_usd)}</p>
    </div> : <p>{option ? "Choose a linked request to review it." : unavailable(data)}</p>}
    {item?.active && item.match_status === "needs_review" && <button className="next-owner" type="button"
      onClick={() => navigate({ view: "review" })}>Planner to confirm proposed tag <span aria-hidden="true">→</span></button>}
    {option && basis && <>
      <div className="case-note">
        <strong>{titles[loc.scenario]}</strong>
        {item && <span>{option.included_ids.includes(item.request_id) ? "In scope" : "Outside scope"}</span>}
        <p>{option.removed_ids.length} out · {option.added_ids.length} in · {signed(option.delta_shared_usd, true)} change in setup cost</p>
        {uncovered.map((r) => <button key={r.repair_id} type="button" className="text-link alert-link" onClick={() => onSelectRequest(r.request_id)}>
          {r.repair_id} outside scope · Review {r.request_id.slice(-4)} →
        </button>)}
        {challenge && !asked && !option.included_ids.includes(challenge.request_id) &&
          <button type="button" className="text-link" onClick={() => onSelectRequest(challenge.request_id)}>Board question · {challenge.request_id} →</button>}
      </div>
      <details>
        <summary>Changed requests <span>{option.removed_ids.length + option.added_ids.length}</span></summary>
        <p>Removed</p><Requests ids={option.removed_ids} onPick={onSelectRequest} />
        <p>Added · {number(option.added_direct_hours)} direct hours</p><Requests ids={option.added_ids} onPick={onSelectRequest} />
        <p>{data.exercise_id} · cycle {data.epoch} · {basis.record_id} issued {day(basis.published_at_utc, true)}</p>
      </details>
      <Capacity option={option} basis={basis} />
      <Value option={option} title={titles[loc.scenario]} />
    </>}
    {option && <SharedWork data={data} option={option} {...props} />}
    {data.drills && <PracticeCases key={data.drills.record_id} drills={data.drills} />}
  </>;
}
