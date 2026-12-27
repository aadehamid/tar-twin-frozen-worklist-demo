import { useEffect, useRef, useState } from "react";
import { apiFetch, twinApi } from "./api";
import type { PlannerLocation, Scenario } from "./plannerLocation";
import type { TemporaryRepairRecord, ScopeItem, ScheduleSimopsResponse } from "./types";

export type Observation = { label: string; at: string };
export type Owner = { owner_role: string };
type Issue = Owner & { record_id: string; revision: number; published_at_utc: string };
type Pair = {
  request_ids: string[]; in_minutes: boolean | null; computed: boolean;
  decision: string | null; page: number | null; reason: string | null;
};
type Craft = { hours: number; capacity: number; delta_hours: number; excess_hours: number };
type Affected = {
  id: string; name: string; type: string; retained_ids: string[]; new_ids: string[];
  removed_ids: string[]; still_needed: boolean; hours: number; cost_usd: number;
};
export type Option = {
  count: number; included_ids: string[]; direct_hours: number; shared_hours: number; hours: number;
  cost_usd: number; shared_usd: number; setup_count: number; delta_hours: number; delta_usd: number;
  delta_shared_usd: number; within_budget: boolean; crafts: Record<string, Craft>; over_capacity_count: number;
  added_ids: string[]; removed_ids: string[]; added_direct_hours: number; pairs: Pair[];
  outside_repairs: string[]; affected_setups: Affected[]; outage_change_days: number | null;
  value: null | {
    estimate_key: string; stage: string; source_id: string; revision: number; estimate_change_usd: number;
    approved_usd: number | null; realized_usd: number | null; basis_description: string; approval_role: string;
  };
};
export type Options = Record<Scenario | "original", Option>;
export interface Comparison {
  inactive_mandatory: { request_id: string; status: string }[];
  snapshot_status: "no_active_scope" | "no_basis" | "historical" | "awaiting_sync" | "preview" | "frozen_preview" | "reconcile_decision";
  exercise_id: string; epoch?: number; snapshot?: string; as_of_month: string; selected_ids: string[]; candidate_ids: string[];
  challenge: null | (Issue & { source_id: string; page: number; request_id: string; equipment_tag: string;
    reason: string; required_review: string; decision: unknown; valid_until_utc: string });
  calendar: null | (Issue & { window_start_utc: string; window_end_utc: string; freeze_target_utc: string;
    actual_freeze_utc: string | null; supersedes: { planned_start: string } });
  repairs: (TemporaryRepairRecord & { equipment_tag: string; request_id: string; page: number; closed: boolean })[];
  register: null | (Issue & {
    board_pairs: number; computed_pairs: number | null; source_id: string; allocation_usd: number;
    allocation_hours: number; estimate_hours: number | null; estimate_usd: number | null; pair_review: Pair[] | null;
    allocations: { id: string; kind: string; equipment_tags: string[]; name: string; cost_usd: number; hours: number; page: number }[];
    groups: { id: string; type: string; name: string; equipment_tags: string[]; shared_hours: number; shared_cost_usd: number }[];
    worked_example: { page: number; reference: string };
  });
  drills: null | (Issue & {
    setup: { name: string; hours: number; cost_usd: number; basis: string; users: { id: string; equipment_tag: string }[] };
    tag_cases: { id: string; equipment_text: string; title: string; area: string }[];
  });
  basis: null | (Issue & { basis: string; source: string; budget_usd: number; crafts: { craft: string; rate_usd_h: number }[] });
  cases: Partial<Options>;
}

export type ShiftReview = Issue & {
  activity_id: string; baseline_id: string; resource_id: string; affected_areas: string[];
  permit_id: string; active_shifts: number[]; start_shift: number; end_shift: number;
  reviewers: string[]; expires_at_utc: string; status: string; invalidate_on: string[];
  overlaps: { activity_id: string; area: string; start_shift: number; end_shift: number; permit_ids: string[] }[];
  route: { from: string; to: string; next_transfer_shift: number; restriction: string; activity_ids: string[];
    geometry: { status: string }; overlapping_activity_ids: string[] };
};

export type PlanningBasis = {
  request_status: "outside_active_scope" | "confirmation_required" | "confirmed";
  approval_applies_to_current_revision: boolean;
  order: Issue & {
    equipment_tag: string; request_ids: string[]; revision_id: string; approval_role: string;
    approval_scope: string; approved_by: string; approved_at_utc: string; repair_id: string | null;
    procedure: { id: string; revision: string; title: string }; drawing: { sheet: string; revision: string };
    finding: { actual_id: string; step_id: string; adopted_in: string; change: string;
      decision_role: string; comparable_outcome_id: string | null };
    steps: (Owner & { title: string; step_id: string; hold: boolean; evidence: string; basis: string[] })[];
    spare_requirement: { reason: string };
    moc: Owner & { screening: string };
  };
  assignments: null | (Issue & { baseline_id: string; links: { activity_id: string; step_id: string;
    purpose: string; method_review?: Owner & { issue: string; status: string } }[] });
  materials: null | (Issue & { lines: {
    required: boolean; step_id: string; name: string; item_code: string; po_number: string; quantity: number;
    received_qty: number; reserved_qty: number; staged_qty: number; need_at_utc: string; promise_at_utc: string;
  }[] });
};

export function activeAt(r: { start_shift: number; end_shift: number }, shift: number) {
  return r.start_shift <= shift && r.end_shift >= shift;
}

export function shiftWindow(schedule: ScheduleSimopsResponse, shift: number) {
  const plans = schedule.shift_reviews.filter((r) => r.baseline_id === schedule.baseline_id);
  const review = plans.find((r) => activeAt(r, shift)) ?? plans[0];
  const open = review && activeAt(review, shift);
  const overlaps = open ? review.overlaps.filter((row) => activeAt(row, shift)) : [];
  const affected = new Set(overlaps.map((r) => r.activity_id));
  const activeTags = new Set(schedule.activities.filter((a) => affected.has(a.activity_id)).flatMap((a) => a.equipment_tags));
  const status = !open ? null : review.active_shifts.includes(shift) ? "Radiography planned" : "Area review stays open";
  return { review, open, overlaps, activeTags, status };
}

export function hasOptions(data?: Comparison): data is Comparison & { cases: Options; basis: NonNullable<Comparison["basis"]> } {
  return Boolean(data?.basis && data.cases.original && data.cases.hold && data.cases.refill && data.cases.protect && data.cases.mandatory);
}

// A key names the exact view allowed to consume this response. Never display
// the previous exercise, month or tag while a different request is in flight.
type Read<T> = { key: string; scope?: ScopeItem[]; data?: T; error?: string };
export function useRead<T>(key: string | null, fetcher: (signal: AbortSignal) => Promise<T>, scope?: ScopeItem[]) {
  const [state, setState] = useState<Read<T>>();
  const [attempt, retry] = useState(0);
  useEffect(() => {
    // A pending request must invalidate the last result even if we return to its key.
    setState(undefined);
    if (!key) return;
    const controller = new AbortController();
    const { signal } = controller;
    fetcher(signal).then(
      (data) => { if (!signal.aborted) setState({ key, scope, data }); },
      (e) => { if (!signal.aborted) setState({ key, scope, error: e instanceof Error ? e.message : "Evidence unavailable" }); }
    );
    return () => controller.abort();
  }, [key, attempt, scope]);
  const current = state?.key === key && state.scope === scope ? state : undefined;
  return { data: current?.data, error: current?.error, loading: Boolean(key && !current), revision: current,
    retry: () => { setState(undefined); retry((n) => n + 1); },
    update: (edit: (data: T) => T) => setState((prev) => {
      if (prev !== current || prev?.data === undefined) return prev;
      const data = edit(prev.data);
      return Object.is(data, prev.data) ? prev : { ...prev, data };
    }),
  };
}

// Optional answers run only on an explicit request. Changing inputs cancels
// the answer and cannot initiate a second call, even on returning to the key.
export function useRequestedRead<T>(key: string | null, fetcher: (signal: AbortSignal) => Promise<T>) {
  const [requested, setRequested] = useState<string | null>(null);
  useEffect(() => setRequested(null), [key]);
  const read = useRead(requested === key ? key : null, fetcher);
  return { ...read, run: () => requested === key ? read.retry() : setRequested(key) };
}

// Keep drafts in this view only. A response for an older save cannot clear
// edits made while it was in flight or attach them to a different revision.
export function useDraft<T extends object>(key: string, initial: T) {
  const [all, setAll] = useState<Record<string, T>>({});
  const value = all[key] ?? initial;
  function edit(patch: Partial<T>) {
    setAll((prev) => ({ ...prev, [key]: { ...(prev[key] ?? initial), ...patch } }));
  }
  function saved() {
    setAll((prev) => {
      if (prev[key] !== value) return prev;
      const copy = { ...prev };
      delete copy[key];
      return copy;
    });
  }
  return [value, edit, saved] as const;
}

// Serialize writes that share one read. Only the selection that submitted a
// write can apply its response, even if the user leaves and returns to it.
export function useEditableRead<T>(key: string, fetcher: (signal: AbortSignal) => Promise<T>) {
  const read = useRead(key, fetcher);
  const pending = useRef<symbol | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    setSaving(false);
    return () => { pending.current = null; };
  }, [key]);

  async function save<R>(send: () => Promise<R>, saved: (value: R) => void, failed: (message: string) => void) {
    if (pending.current || !read.data) return;
    const id = Symbol();
    pending.current = id;
    setSaving(true);
    let value: R;
    try {
      value = await send();
      if (pending.current !== id) return;
    } catch (err) {
      if (pending.current === id) {
        failed(err instanceof Error ? err.message : "Unable to save changes");
        read.retry();
      }
      return;
    } finally {
      if (pending.current === id) {
        pending.current = null;
        setSaving(false);
      }
    }
    saved(value);
  }

  return { ...read, saving, save };
}

export function comparisonBody({ exercise, month, preset, cuts }: PlannerLocation) {
  return { exercise_id: exercise, as_of_month: month, preset, remove_ids: month === "T-0" ? cuts : null };
}

export function useDecisionData(loc: PlannerLocation, signedIn: boolean, items: ScopeItem[]) {
  const { exercise, tag, panel, month, preset, cuts } = loc;
  const when = JSON.stringify([exercise, month]);
  const dates = useRead("dates", (signal) => apiFetch<Observation[]>("/api/v1/plant/observations", { signal }));
  const at = dates.data?.find((d) => d.label === month)?.at;
  const documents = useRead(signedIn ? "sources" : null, (signal) => twinApi.documents({ docType: "pdf" }, signal));
  const comparison = useRead(signedIn ? JSON.stringify([when, preset, cuts]) : null,
    (signal) => apiFetch<Comparison>("/api/v1/cut-line/compare", {
      signal, method: "POST", body: comparisonBody(loc),
    }), items);
  const schedule = useRead(signedIn && (panel !== "scope" || loc.bay) ? when : null,
    (signal) => twinApi.scheduleSimops(month, exercise, undefined, signal));
  const packs = useRead(signedIn && panel === "pack" ? when : null,
    (signal) => twinApi.jobPacks(month, exercise, undefined, signal), items);
  const context = useRead(signedIn && tag ? when + tag : null,
    (signal) => twinApi.equipmentContext(tag, exercise, month, signal), items);
  return { dates, at, documents: documents.data?.filter((d) => at && d.delivered_at && Date.parse(d.delivered_at) <= Date.parse(at)) ?? [],
    comparison, schedule, packs, context };
}

export type DecisionData = ReturnType<typeof useDecisionData>;
