export interface Membership {
  exercise_id: string;
  role: string;
  source_group: string | null;
}

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  is_admin?: boolean;
  act_as_role?: string | null;
  act_as_source_group?: string | null;
  memberships: Membership[];
}

export interface ExerciseDetail {
  id: string;
  name: string;
  mode: string;
  starting_fixture: string;
  clock_step: string;
  clock_steps?: string[];
  twin_write_through: boolean;
  allow_external_ai?: boolean;
  epoch: number;
  frozen: boolean;
  freeze_id: string | null;
  event: {
    id: string;
    site: string;
    unit: string;
    name: string;
    planned_start: string;
    duration_days: number;
    freeze_date: string;
    budget_target_usd: number;
  } | null;
}

export interface ExerciseListItem {
  id: string;
  name: string;
  mode: string;
  starting_fixture: string;
  clock_step: string;
  twin_write_through: boolean;
  allow_external_ai?: boolean;
  epoch: number;
  frozen: boolean;
  freeze_id: string | null;
}

export interface MembershipDetail {
  exercise_id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  source_group: string | null;
  managed_by_allowlist?: boolean;
}

export interface LibraryInject {
  inject_id: string;
  title: string;
  description: string;
  allowed_phases: string[];
  requires_frozen: boolean;
  action_kind: string;
}

export interface AppliedInject {
  id: number;
  exercise_id: string;
  inject_id: string;
  phase: string;
  actor: string;
  payload: Record<string, unknown>;
  applied_at: string;
}

export interface ArchiveRecord {
  id: number;
  exercise_id: string;
  epoch: number;
  archived_at: string;
  summary: Record<string, unknown>;
}

export interface ReviewDecisionItem {
  id: number;
  stage: string;
  kind: string;
  decision: string;
  reason: string;
  request_version: number;
  stale: boolean;
  decided_by: string;
  decided_at: string;
}

export interface ScenarioConfig {
  enterprise: string;
  facility_id: string;
  site: string;
  unit_id: string;
  unit_code: string;
  unit: string;
  event_id: string;
  prior_event_id: string;
  event_name: string;
  ot_h2_tag: string;
  planned_duration_days: number;
  budget_target_usd: number;
  ppc_lp_lpo_usd_per_day: number;
  workshop_default_lpo_usd_per_day: number;
  workshop_default_lpo_provenance: "SCENARIO_ASSUMPTION";
  areas: string[];
  sheets: string[];
}

export interface SupportingDocumentItem {
  id: string;
  filename: string;
  title: string;
  doc_type: "email" | "pdf" | "csv" | "vtt" | "json" | "plotly_html" | "docx" | "pptx" | "xlsx" | string;
  file_format?: string;
  media_type?: string;
  timeline_stage?: string;
  authored_at?: string;
  category: string;
  authored_by: string;
  summary: string;
  equipment_tags: string[];
  work_request_ids: string[];
  change_request_ids?: string[];
  preview_text: string;
  sha256?: string;
}

export interface WorkRequestItem {
  id: string;
  exercise_id: string;
  event_id: string;
  title: string;
  description: string;
  equipment_text: string;
  category: string;
  work_type_label: string;
  driver: string;
  source_group: string;
  area: string;
  ript_score: number;
  mandatory: boolean;
  requires_downtime?: boolean;
  damage_mechanism?: string;
  rbi_tier?: string;
  nii_candidate?: boolean;
  critical_path?: boolean;
  ifc_gate_status?: string;
  lookback_temp_repair_id?: string | null;
  prior_tar_2025_hours?: number;
  estimate_hours: number;
  estimate_hours_by_craft: Record<string, number>;
  estimate_cost_usd: number;
  status: string;
  version: number;
  decision_reason: string;
  work_package_id: string | null;
  schedule_activity_id: string | null;
  needs_re_review: boolean;
  drb_final_decision: string | null;
  decisions: ReviewDecisionItem[];
  submitted_at: string;
  updated_at: string;
}

export interface ChangeRequestItem {
  id: string;
  exercise_id: string;
  request_id: string | null;
  base_version: number;
  change_type: string;
  mandatory: boolean;
  schedule_impact_days: number;
  risk_if_not_done: string;
  hours_delta: number;
  cost_delta_usd: number;
  title: string;
  equipment_text: string;
  category: string;
  driver: string;
  source_group: string;
  area: string;
  evidence: string;
  reason: string;
  raised_by: string;
  raised_by_name: string;
  raised_via: "iw" | "twin";
  delegate_token_id: string | null;
  status: "pending" | "approved" | "rejected";
  decided_by: string | null;
  decision_reason: string;
  created_at: string;
  decided_at: string | null;
}

export const ACT_AS_STORAGE_KEY = "tar_twin_act_as_role";

export const ACT_AS_OPTIONS = [
  { value: "admin_all", label: "Admin (All actions)" },
  { value: "ta_manager", label: "TAR Manager" },
  { value: "planner", label: "Discipline Planner" },
  { value: "source_group:fixed_equipment", label: "Fixed Equipment Lead" },
  { value: "drb_member", label: "DRB Member" },
  { value: "viewer", label: "Viewer (Read-only)" },
];

export function getSavedActAs(): string {
  try {
    return localStorage.getItem(ACT_AS_STORAGE_KEY) || "admin_all";
  } catch {
    return "admin_all";
  }
}

export function setSavedActAs(val: string): void {
  try {
    localStorage.setItem(ACT_AS_STORAGE_KEY, val);
  } catch {
    // ignore storage restrictions
  }
}

export const DEMO_PERSONAS = [
  { email: "ta.manager@demo.local", label: "M. Turnaround (TAR Manager)" },
  { email: "j.planner@demo.local", label: "J. Planner (Planner)" },
  { email: "fixed.lead@demo.local", label: "R. Fixed-Equip (Fixed Equipment)" },
  { email: "rotating.lead@demo.local", label: "S. Rotating (Rotating)" },
  { email: "inspection.lead@demo.local", label: "K. Inspection (Inspection)" },
  { email: "operations.lead@demo.local", label: "D. Operations (Operations)" },
  { email: "projects.lead@demo.local", label: "L. Projects (Projects)" },
  { email: "inst.lead@demo.local", label: "T. Instrumentation (Instrumentation)" },
  { email: "drb.member@demo.local", label: "P. Review-Board (DRB Member)" },
  { email: "facilitator@demo.local", label: "A. Lead (TAR Lead / Admin)" },
  { email: "viewer@demo.local", label: "V. Observer (Viewer)" },
];

export const CRAFT_RATES: Record<string, number> = {
  boilermaker: 235,
  pipefitter: 225,
  millwright: 245,
  instrument_tech: 240,
  inspector_nde: 260,
  scaffolder: 195,
  crane_rigging: 275,
  catalyst_specialist: 295,
};

function apiPrefix(): string {
  const path = window.location.pathname;
  if (path.startsWith("/impactweb")) {
    return "/impactweb";
  }
  return "";
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function apiFetch<T>(
  path: string,
  token: string | null,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const actAs = getSavedActAs();
  if (actAs && !headers.has("X-Act-As-Role")) {
    if (actAs.startsWith("source_group:")) {
      headers.set("X-Act-As-Role", "source_group");
      headers.set("X-Act-As-Source-Group", actAs.slice("source_group:".length));
    } else {
      headers.set("X-Act-As-Role", actAs);
    }
  }
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(`${apiPrefix()}${path}`, { ...init, headers });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const parsed = await resp.json();
      if (parsed && typeof parsed.detail === "string") {
        detail = parsed.detail;
      } else if (parsed && Array.isArray(parsed.detail) && parsed.detail[0]?.msg) {
        detail = parsed.detail.map((d: { msg: string }) => d.msg).join("; ");
      }
    } catch {
      // keep default status text
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as T;
}

export function documentFileUrl(filename: string): string {
  return `${apiPrefix()}/api/v1/documents/${encodeURIComponent(filename)}`;
}

export async function loginDemoPersona(
  email: string,
  password = "demo-pass-2028",
): Promise<{ access_token: string }> {
  return apiFetch<{ access_token: string }>("/api/v1/auth/login", null, {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}
