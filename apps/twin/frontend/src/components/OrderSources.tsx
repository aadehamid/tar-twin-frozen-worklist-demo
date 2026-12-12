import type { PlanningBasis } from "../decisionData";
import type { ScheduleSimopsResponse } from "../types";
import { label } from "./decisionParts";

export function OrderSources({ basis, schedule, onOpenPid }: {
  basis: PlanningBasis; schedule?: ScheduleSimopsResponse; onOpenPid: (sheet: string) => void;
}) {
  const { order, assignments } = basis;
  const source: Record<string, string | null> = {
    procedure: `${order.procedure.id} rev ${order.procedure.revision}`,
    drawing: `${order.drawing.sheet} rev ${order.drawing.revision}`,
    repair: order.repair_id,
    finding: order.finding.actual_id,
  };
  const aligned = schedule?.schedule_available && schedule.baseline_id === assignments?.baseline_id;
  return <details className="order-sources">
    <summary>Hold points and sources</summary>
    <p>{order.revision_id} · {order.procedure.title}</p>
    <button type="button" className="text-link" onClick={() => onOpenPid(order.drawing.sheet)}>
      {source.drawing} →</button>
    {basis.request_status !== "outside_active_scope" && !basis.approval_applies_to_current_revision && <p className="attention">
      Check these references against the current revision. The order covers the original plan only.</p>}
    {order.steps.map((step) => <div className="entry" key={step.step_id}>
      <strong>{step.step_id} · {step.owner_role}</strong>
      <p>{step.title}. {step.evidence}.</p>
      <small>{step.basis.map((k) => source[k] ?? `${label(k)} unavailable`).join(" · ")}</small>
      {assignments?.links.filter((a) => a.step_id === step.step_id).map((a) => <div key={a.activity_id}>
        <p>{a.activity_id} · {a.purpose}</p>
        {a.method_review && <p>{a.method_review.issue} {a.method_review.owner_role} · {label(a.method_review.status)}</p>}
        {aligned && schedule.permits.filter((permit) => permit.activity_id === a.activity_id).map((permit) =>
          <p key={permit.permit_id}>{permit.permit_id} · {label(permit.permit_type)} · {label(permit.status)} · {permit.issuer_role}</p>)}
      </div>)}
    </div>)}
    <p>{assignments?.baseline_id ?? "No published activity link"} · {order.record_id}</p>
    <p>{aligned ? "Check issued permits with Operations before work." : "No matching permit review is available."} Planning evidence gives no field clearance.</p>
  </details>;
}
