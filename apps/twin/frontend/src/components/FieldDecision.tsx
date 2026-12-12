import { OrderSources } from "./OrderSources";
import { activeAt, shiftWindow, type DecisionData, type PlanningBasis } from "../decisionData";
import type { ScheduleSimopsResponse, WorkPackageRecord } from "../types";
import { day, label, Loading, number, Requests, type DecisionProps } from "./decisionParts";

function shiftTime(schedule: ScheduleSimopsResponse, shift: number) {
  if (!schedule.window_start_utc || !schedule.shift_hours) return "";
  const time = new Date(Date.parse(schedule.window_start_utc) + (shift - 1) * schedule.shift_hours * 3_600_000);
  return `${day(time.toISOString())} · ${time.toISOString().slice(11, 16)} UTC`;
}

export function ShiftSummary({ reads, location: { shift }, navigate }: DecisionProps) {
  const schedule = reads.schedule.data;
  if (!schedule) return <div className="plan-strip"><Loading name="schedule" read={reads.schedule} /></div>;
  if (!schedule.schedule_available) return <div className="plan-strip action-line">The shift plan is unavailable at this date.</div>;
  const { review } = shiftWindow(schedule, shift);
  const first = Math.max(1, Math.min(shift - 4, schedule.total_shifts - 8));
  const shifts = Array.from({ length: Math.min(schedule.total_shifts, 9) }, (_, i) => first + i);
  return <section className="plan-strip" aria-label="Shift timeline">
    <div className="strip-head">
      <strong>Shift {shift}</strong><span>{shiftTime(schedule, shift)}</span>
      <button type="button" className="bare" onClick={() => navigate({ view: "execution" })}>Full schedule →</button>
    </div>
    <div className="shift-strip">{shifts.map((s) => {
      const count = schedule.shift_loading.find((row) => row.shift === s)?.total_headcount;
      const inside = review && activeAt(review, s);
      const night = inside && review.active_shifts.includes(s);
      const title = [count != null ? `${count} planned` : "Headcount unknown", shiftTime(schedule, s), night ? "Radiography" : inside ? "Area review" : ""].filter(Boolean).join(" · ");
      return <button key={s} className={night ? "night" : inside ? "overlap" : ""}
        aria-label={`Shift ${s}, ${title}`} type="button" title={title} aria-pressed={s === shift}
        onClick={() => navigate({ shift: s })}>
        <span>{s}</span>{" "}
        <span className="load-chart">
          {count != null && <i style={{ height: `${100 * count / Math.max(schedule.summary.peak_shift_headcount, 1)}%` }} />}
        </span>
        <small>{count ?? "?"}</small>
      </button>;
    })}</div>
    <div className="option-foot"><span>Planned headcount</span>
      {review && <button className="bare" type="button" onClick={() => navigate({ shift: review.start_shift })}>
        Area review {review.start_shift} to {review.end_shift}
      </button>}</div>
  </section>;
}

function permitText(schedule: ScheduleSimopsResponse, id: string) {
  const permit = schedule.permits.find((row) => row.permit_id === id);
  return permit ? `${id} · ${label(permit.permit_type)} · ${label(permit.status)}` : `${id} · status unavailable`;
}

export function ShiftBrief({ reads, location: { shift, tag }, navigate, onSelectTag }: DecisionProps) {
  const schedule = reads.schedule.data;
  if (!schedule) return <Loading name="shift evidence" read={reads.schedule} />;
  if (!schedule.schedule_available) return <p>{schedule.availability_note ?? "No schedule published for this date or role."}</p>;
  const { review, open, overlaps, activeTags, status } = shiftWindow(schedule, shift);
  const get = (id: string) => schedule.activities.find((a) => a.activity_id === id);
  const source = review && get(review.activity_id);
  return <>
    <div className="shift-select">
      <button type="button" disabled={shift <= 1} aria-label="Previous shift" onClick={() => navigate({ shift: shift - 1 })}>←</button>
      <select value={shift} aria-label="Review shift" onChange={(e) => navigate({ shift: Number(e.target.value) })}>
        {Array.from({ length: schedule.total_shifts }, (_, i) =>
          <option key={i} value={i + 1}>Shift {i + 1}</option>)}
      </select>
      <button type="button" disabled={shift >= schedule.total_shifts} aria-label="Next shift" onClick={() => navigate({ shift: shift + 1 })}>→</button>
    </div>
    <ShiftCrews schedule={schedule} shift={shift} />
    {!review ? <p>No area review is available for this baseline. Check with Operations.</p> : <>
      <div className={open ? "question" : "question plain"}>
        <span className="eyebrow">{review.affected_areas.join(" / ")} · Shift {shift}</span>
        <h3>{status ?? (shift > review.end_shift ? "Review window ended" : "Review window ahead")}</h3>
        <p>{open ? activeTags.has(tag) ? `${tag} has work inside the review window.` :
          `${tag} has no listed overlap this shift.` : "Check the current plan before work."} No field clearance.</p>
        <p>{review.reviewers.join(" and ")}</p>
      </div>
      <div data-active-overlaps="" className="overlap-list">
        <strong>{overlaps.length} listed overlaps</strong>
        {overlaps.map((intersection) => {
          const task = get(intersection.activity_id);
          return <div key={intersection.activity_id} className="entry">
            <strong>{intersection.activity_id}</strong> <span>Through shift {intersection.end_shift}</span>
            <p>{task?.name ?? intersection.area}</p>
            {intersection.permit_ids.map((id) => <small key={id}>{permitText(schedule, id)}</small>)}
            <div className="request-links">
              {task?.equipment_tags.map((id) => <button key={id} type="button" aria-pressed={tag === id} onClick={() => onSelectTag(id)}>{id}</button>)}
            </div>
          </div>;
        })}
      </div>
      {shift < schedule.total_shifts && <Handover schedule={schedule} shift={shift} overlaps={overlaps} />}
      <details>
        <summary>Review limits and expiry</summary>
        <p>{review.resource_id} · {review.record_id} rev {review.revision} · {label(review.status)}</p>
        <p>{source?.name} · {review.activity_id}. Active shifts {review.active_shifts.join(", ")}. Review covers shifts {review.start_shift} through {review.end_shift}.</p>
        <p>{permitText(schedule, review.permit_id)}</p>
        <p>Expires {day(review.expires_at_utc, true)} at {review.expires_at_utc.slice(11, 16)} UTC. Review again if any of these change · {review.invalidate_on.join(", ")}.</p>
      </details>
      <details>
        <summary>Bundle transfer route</summary>
        <p>{review.route.from} → {review.route.to} · geometry {review.route.geometry.status}</p>
        {review.route.activity_ids.map((id) => {
          const task = get(id);
          return task && <p key={id}>{id} · shifts {task.current_start_shift} to {task.current_finish_shift} · {task.name}</p>;
        })}
        <p>{review.route.overlapping_activity_ids.length ? review.route.overlapping_activity_ids.join(", ") : "No listed move overlaps this window."} {review.route.restriction}</p>
      </details>
    </>}
    <p className="subtle">{schedule.baseline_id} · The scope options leave the schedule unchanged.</p>
  </>;
}

function ShiftCrews({ schedule, shift }: { schedule: ScheduleSimopsResponse; shift: number }) {
  const net = schedule.network;
  if (!net) return <p className="subtle">Crew assignments and dependencies are unavailable for this plan.</p>;
  const rotation = shift % 2 ? "day" : "night";
  const work = schedule.activities.filter(a => a.scheduled_shifts.includes(shift));
  const dayNumber = Math.ceil(shift / 2);
  const gaps = net.coverage_gaps.filter(g => g.day === dayNumber);
  const holds = net.source_holds.filter(h => work.some(a => a.activity_id === h.activity_id));
  return <details className="shift-crews">
    <summary><strong>Crews and dependencies</strong> <span className="subtle">{rotation === "day" ? "Day" : "Night"} · {work.length} {work.length === 1 ? "task" : "tasks"}</span></summary>
    {holds.length > 0 && <p className="attention">Operations hold · {holds.map(h => h.activity_id).join(", ")}. {holds[0].reason}</p>}
    {gaps.map(g => <p className="attention" key={g.trade}>
      Day {dayNumber} · {label(g.trade)} short by {g.unfilled} person-shifts. Both rotations need {g.demand} against a limit of {g.cap}.
    </p>)}
    <p className="subtle">{net.id} · Planned crews only. The Lead Scheduler must confirm coverage.</p>
    {work.map(a => {
      const id = a.activity_id;
      const crews = net.tasks.find(t => t.activity_id === id)?.assignments.filter(c => c.rotation === rotation) ?? [];
      const links = net.links.filter(l => l.successor === id);
      return <section className="shift-task" key={id}>
        <strong>{id}{a.is_critical && " · Critical"}</strong>
        <p>{a.name}</p>
        <p>{label(a.primary_craft)} · {crews.reduce((n, c) => n + c.people, 0)} planned</p>
        <span className="mono">{crews.map(c => c.crew_id).join(", ")}</span>
        {links.length > 0 && <details>
          <summary>Depends on {links.length} {links.length === 1 ? "activity" : "activities"}</summary>
          {links.map(l => <p key={l.predecessor}>
            <strong>{l.predecessor}</strong> · {l.kind === "FS" ? "After finish" : "From start"}
            {l.lag > 0 && ` + ${l.lag} ${l.lag === 1 ? "shift" : "shifts"}`}
            {l.required_person_shifts && ` · ${l.required_person_shifts} person-shifts required`}. {l.reason}
          </p>)}
        </details>}
      </section>;
    })}
  </details>;
}

function Handover({ schedule, shift, overlaps }: {
  schedule: ScheduleSimopsResponse; shift: number; overlaps: ReturnType<typeof shiftWindow>["overlaps"];
}) {
  const next = shiftWindow(schedule, shift + 1);
  const remaining = new Set(next.overlaps.map((r) => r.activity_id));
  const leaving = overlaps.filter((r) => !remaining.has(r.activity_id));
  return <details>
    <summary>Handover to shift {shift + 1}</summary>
    <p>{shiftTime(schedule, shift + 1)} · {next.overlaps.length} listed overlaps. No field report available.</p>
    {leaving.map((row) => <p key={row.activity_id}>{row.activity_id} leaves the review window.</p>)}
    {next.overlaps.map((row) => {
      const task = schedule.activities.find((a) => a.activity_id === row.activity_id);
      return task && <p key={row.activity_id}><strong>{task.activity_id}</strong> · {task.area}<br />
        Baseline {task.baseline_start_shift} to {task.baseline_finish_shift} · current plan {task.current_start_shift} to {task.current_finish_shift}
      </p>;
    })}
    {next.open && <p>{next.review.reviewers.join(" and ")} to verify the handover. {permitText(schedule, next.review.permit_id)}.</p>}
  </details>;
}

function packFor(reads: DecisionData, tag: string) {
  return reads.packs.data?.packages.find((pack) => pack.equipment_tag === tag);
}

export function PackSummary({ reads, tag }: { reads: DecisionData; tag: string }) {
  const pack = packFor(reads, tag);
  const rev = pack?.current_revision;
  const basis = pack?.planning_basis;
  if (!reads.packs.data) return <div className="plan-strip"><Loading name="issued work packs" read={reads.packs} /></div>;
  if (!rev) return <div className="plan-strip action-line">No issued work pack for {tag} at this date.</div>;
  const outside = basis?.request_status === "outside_active_scope";
  return <section className="plan-strip" aria-label="Work pack revision">
    <div className="strip-head">
      <strong>Revision {rev.revision_number}</strong><span>{day(rev.issued_at_utc, true)}</span>
      <span className={rev.stale ? "attention" : "mono"}>{outside ? "Outside active scope" : rev.stale ? "Review changes" : rev.revision_id}</span>
    </div>
    <p className="pack-title">{pack.title}</p>
    {outside ? <p>Original plan for reference. Check the board decision in IMPACT Web.</p>
      : basis && !basis.approval_applies_to_current_revision && <p className="attention">
      Reference steps from {basis.order.revision_id} · reconcile with current scope</p>}
    {basis && !outside && <div className="step-list">
      {basis.order.steps.map((step) => <div key={step.step_id}>
        <strong>{step.step_id} {step.hold && "· Hold"}</strong>
        <span>{step.title}</span>
      </div>)}
    </div>}
    <div className="option-foot"><span>{rev.issued_by}</span><span>Planning only</span></div>
  </section>;
}

function Parts({ basis, reads }: { basis: PlanningBasis; reads: DecisionData }) {
  const start = reads.packs.data?.erp_readiness.tar_start_utc;
  const { materials } = basis;
  if (!materials) return <p>No dated material requirements available.</p>;
  return <>
    {materials.lines.filter((row) => row.required).map((row) => <div key={row.item_code} className="case-note">
      <strong>Required spare · {row.step_id}</strong>
      <p>{row.name}</p>
      <dl className="facts">
        <dt>Promised</dt><dd>{day(row.promise_at_utc)}</dd>
        <dt>Needed</dt><dd>{day(row.need_at_utc)}</dd>
        <dt>Staged</dt><dd>{row.staged_qty} of {row.quantity}</dd>
      </dl>
      <p>{start && Date.parse(start) < Date.parse(row.promise_at_utc) ? `Promised after the ${day(start)} outage start. ` : ""}
        {row.staged_qty < row.quantity ? `${materials.owner_role} to verify staging.` : "Check the current staging record."}</p>
    </div>)}
    <details>
      <summary>Material evidence</summary>
      <p>{basis.order.spare_requirement.reason}</p>
      {materials.lines.map((row) => <div className="entry" key={row.item_code}>
        <strong>{row.required ? "Required" : "If found"} · {row.step_id}</strong>
        <p>{row.name} · {row.item_code}</p>
        <p>{row.po_number} · {day(row.promise_at_utc)} promised · {day(row.need_at_utc)} needed</p>
        <p>{row.received_qty} received · {row.reserved_qty} reserved · {row.staged_qty} staged</p>
      </div>)}
    </details>
  </>;
}

function PackOrder({ reads, basis, navigate }: DecisionProps & { basis: PlanningBasis }) {
  const { order, assignments } = basis;
  const finding = order.finding;
  const prior = reads.context.data?.prior_tar_history.find((r) => r.actual_id === finding.actual_id);
  const unresolved = assignments?.links.filter((a) => a.method_review?.status === "unresolved") ?? [];
  return <>
    {unresolved.map(({ step_id, method_review: issue }) => issue && <div className="question" key={step_id}>
      <span className="eyebrow">{issue.owner_role} · {step_id}</span>
      <h3>Confirm the inspection method</h3>
      <p>{issue.issue}</p>
    </div>)}
    {!assignments && <p>Step assignments are unavailable. Check the issued plan with the scheduler.</p>}
    <Parts basis={basis} reads={reads} />
    <div className="entry">
      <strong>{finding.actual_id} → {finding.step_id}</strong>
      {prior && <p>{number(prior.estimated_hours)} h planned · {number(prior.actual_hours)} h actual</p>}
      <p>{finding.change}</p>
      <p>{finding.adopted_in} · {finding.decision_role}. {finding.comparable_outcome_id ?? "No comparable outcome yet."}</p>
    </div>
    <OrderSources basis={basis} schedule={reads.schedule.data} onOpenPid={(sheet) => navigate({ view: "pid", sheet })} />
    <details>
      <summary>Planning authority</summary>
      <p>{order.record_id} · {order.approval_role} · {order.approved_by} · {day(order.approved_at_utc, true)}</p>
      <p>{order.revision_id} · {order.approval_scope}</p>
      <p>Change screening · {order.moc.screening} · {order.moc.owner_role}</p>
    </details>
  </>;
}

export function PackBrief(props: DecisionProps) {
  const { reads, location: loc, navigate, onSelectRequest, onSelectTag } = props;
  if (!reads.packs.data) return <Loading name="work pack" read={reads.packs} />;
  const pack = packFor(reads, loc.tag);
  const basis = pack?.planning_basis;
  const revision = pack?.current_revision;
  const linked = basis?.order.request_ids.includes(loc.request);
  const related = reads.packs.data.packages.find((p: WorkPackageRecord) =>
    p.current_revision && p.planning_basis && p.equipment_tag !== loc.tag);
  return <>
    {!revision && <p>No issued work pack for this equipment at the selected date.</p>}
    {revision && basis?.request_status === "outside_active_scope" ?
      <div className="case-note">
        <strong>Request link · Outside active scope</strong>
        <p>{basis.order.revision_id} is for reference. Check the decision on {basis.order.request_ids.join(", ")} in IMPACT Web.</p>
        <OrderSources basis={basis} schedule={reads.schedule.data} onOpenPid={(sheet) => navigate({ view: "pid", sheet })} />
      </div>
      : revision && <>
      {revision.stale && <div className="question">The scope changed after issue. Check the revision with {revision.issued_by}.</div>}
      {basis && !basis.approval_applies_to_current_revision && <p className="attention">The planning approval covers {basis.order.revision_id} only. Reconcile this revision before use.</p>}
      {basis && !linked && <div className="case-note">
        <strong>Different request selected</strong>
        <p>The evidence below belongs to {basis.order.record_id}. Select the linked request to review its match.</p>
        <Requests ids={basis.order.request_ids} onPick={onSelectRequest} />
      </div>}
      {basis && linked && <div className="request-match">
        {basis.request_status === "confirmation_required" ? <button type="button" className="next-owner"
          onClick={() => navigate({ view: "review" })}>Planner to confirm proposed tag <span aria-hidden="true">→</span></button>
          : <p>Request link · {label(basis.request_status)}</p>}
      </div>}
      {basis ? <PackOrder {...props} basis={basis} /> : <p>{revision.revision_note} No linked planning order is available here.</p>}
    </>}
    {related && !basis && <button type="button" className="text-link" onClick={() => onSelectTag(related.equipment_tag)}>
      Review issued order · {related.equipment_tag} →
    </button>}
    {pack && revision && basis?.request_status !== "outside_active_scope" && <details>
      <summary>Readiness by owner</summary>
      {pack.cold_eyes_gates.map((gate) => <div key={gate.gate_id} className="entry">
        <strong>{gate.owner_role} · {label(gate.status)}</strong>
        <p>{gate.reason}</p>
      </div>)}
    </details>}
    {pack && <button type="button" className="quiet-action" onClick={() => navigate({ view: "jobpacks" })}>Open Job Packs &amp; Risk →</button>}
  </>;
}
