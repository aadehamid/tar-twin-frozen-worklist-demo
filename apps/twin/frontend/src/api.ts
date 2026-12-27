import type {
  ActiveTagOption,
  AdhocCypherResponse,
  AssetContextResponse,
  AuthMember,
  BaselineSummary,
  ChangeRequestPrefill,
  ChangeRequestRecord,
  ClusterRecord,
  ClustersPayload,
  CutLineOptimizeResponse,
  CutLineResult,
  CutLineRunRecord,
  DebriefReport,
  DiscoveryCaseRecord,
  DiscoveryRiskResponse,
  EngineeringAssessResponse,
  EquipmentDetail,
  EquipmentImpactResponse,
  ExerciseSummary,
  ExploreResponse,
  ExploreSuggestion,
  FeaturedWalkthroughResponse,
  GraphExplainResponse,
  HandbackListResponse,
  HandbackRecord,
  IsolationEnvelope,
  IsolationVerifyResponse,
  JobPacksResponse,
  KpisSummary,
  LabCompareResponse,
  LabStepResponse,
  LifecycleLedgersResponse,
  MatchingSummary,
  PidSheet,
  PlotPlanData,
  ScenarioConfig,
  ScheduleSimopsResponse,
  ScopeItem,
  ShadowScopeResponse,
  SideQuestionsEvalResponse,
  SideQuestionsSummaryResponse,
  SupportingDocumentItem,
  TelemetryIowResponse,
  ValuePanelData,
  WorkPackageRecord,
} from "./types";

export function apiPrefix(): string {
  const p = window.location.pathname;
  return p === "/twin" || p.startsWith("/twin/") ? "/twin" : "";
}

function apiUrl(path: string): string {
  return `${apiPrefix()}${path}`;
}

export const TOKEN_KEY = "tar_twin_local_token";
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
    // ignore storage errors
  }
}

type RequestOptions = {
  method?: string; body?: unknown; token?: string | null;
  extraHeaders?: Record<string, string>; signal?: AbortSignal;
};

export function apiHeaders(path: string, options: RequestOptions = {}): Record<string, string> {
  const headers: Record<string, string> = { ...(options.extraHeaders ?? {}) };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const token = options.token === undefined && path.startsWith("/api/v1/") && !path.startsWith("/api/v1/auth/")
    ? window.sessionStorage.getItem(TOKEN_KEY) : options.token;
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const actAs = getSavedActAs();
  if (actAs && !headers["X-Act-As-Role"]) {
    if (actAs.startsWith("source_group:")) {
      headers["X-Act-As-Role"] = "source_group";
      headers["X-Act-As-Source-Group"] = actAs.slice("source_group:".length);
    } else {
      headers["X-Act-As-Role"] = actAs;
    }
  }
  return headers;
}

export async function apiResponse(path: string, options: RequestOptions = {}): Promise<Response> {
  const headers = apiHeaders(path, options);
  const resp = await fetch(apiUrl(path), {
    signal: options.signal, method: options.method ?? "GET",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (!resp.ok) {
    let msg = `Request failed (${resp.status})`;
    try {
      const err = await resp.json();
      if (err && typeof err.detail === "string") msg = err.detail;
    } catch {
      // ignore non-json error
    }
    throw new Error(msg);
  }
  return resp;
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  return (await apiResponse(path, options)).json();
}

export function twinDocumentFileUrl(filename: string): string {
  return apiUrl(`/api/v1/documents/${encodeURIComponent(filename)}`);
}

export async function fetchSvgText(sheetNo: string, signal?: AbortSignal): Promise<string> {
  const resp = await fetch(apiUrl(`/api/v1/plant/sheets/${encodeURIComponent(sheetNo)}.svg`), { signal });
  if (!resp.ok) throw new Error(`Unable to load P&ID sheet ${sheetNo}`);
  return await resp.text();
}

export const twinApi = {
  authMode: () =>
    apiFetch<{ auth_mode: string; impactweb_connected: boolean; ai_configured?: boolean; demo_open_access?: boolean; requires_membership?: boolean }>(
      "/api/v1/auth/mode"
    ),
  authMe: (token: string | null, exerciseId = "EX-DEMO") =>
    apiFetch<AuthMember>(`/api/v1/auth/me?exercise_id=${encodeURIComponent(exerciseId)}`, { token }),
  authLogin: (email: string, password: string) =>
    apiFetch<{ access_token: string; user: { id: string; email: string; full_name: string } }>("/api/v1/auth/login", {
      method: "POST",
      body: { email, password },
    }),

  plotPlan: () => apiFetch<PlotPlanData>("/api/v1/plant/plot-plan"),
  scenarioConfig: () => apiFetch<ScenarioConfig>("/api/v1/scenario/config"),
  documents: (params?: { tag?: string; requestId?: string; docType?: string }, signal?: AbortSignal) => {
    const qs = new URLSearchParams();
    if (params?.tag) qs.set("tag", params.tag);
    if (params?.requestId) qs.set("request_id", params.requestId);
    if (params?.docType) qs.set("doc_type", params.docType);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<SupportingDocumentItem[]>(`/api/v1/documents${suffix}`, { signal });
  },
  equipment: () => apiFetch<EquipmentDetail[]>("/api/v1/plant/equipment"),
  activeTags: () => apiFetch<ActiveTagOption[]>("/api/v1/plant/active-tags"),
  sheets: () => apiFetch<PidSheet[]>("/api/v1/plant/sheets"),
  envelopes: () => apiFetch<IsolationEnvelope[]>("/api/v1/plant/envelopes"),

  exercises: () => apiFetch<ExerciseSummary[]>("/api/v1/exercises"),
  sync: (exerciseId = "EX-DEMO", useAi = true, token?: string | null, expectedEpoch?: number) => {
    const epochParam = expectedEpoch !== undefined ? `&expected_epoch=${encodeURIComponent(String(expectedEpoch))}` : "";
    return apiFetch<Record<string, unknown>>(
      `/api/v1/sync?exercise_id=${encodeURIComponent(exerciseId)}&use_ai=${useAi ? "true" : "false"}${epochParam}`,
      { method: "POST", token }
    );
  },
  scopeItems: (exerciseId = "EX-DEMO") =>
    apiFetch<ScopeItem[]>(`/api/v1/scope-items?exercise_id=${encodeURIComponent(exerciseId)}`),
  matchingSummary: (exerciseId = "EX-DEMO") =>
    apiFetch<MatchingSummary>(`/api/v1/matching/summary?exercise_id=${encodeURIComponent(exerciseId)}`),
  reviewQueue: (exerciseId = "EX-DEMO") =>
    apiFetch<ScopeItem[]>(`/api/v1/matching/review-queue?exercise_id=${encodeURIComponent(exerciseId)}`),
  decideReview: (
    requestId: string,
    payload: { action: "accept" | "reject" | "pick_another"; tag?: string; reason?: string },
    token: string | null,
    exerciseId = "EX-DEMO",
    epoch?: number
  ) =>
    apiFetch<ScopeItem>(
      `/api/v1/matching/review/${encodeURIComponent(requestId)}?exercise_id=${encodeURIComponent(exerciseId)}`,
      {
        method: "POST",
        body: payload,
        token,
        extraHeaders: epoch !== undefined ? { "X-Exercise-Epoch": String(epoch) } : undefined,
      }
    ),

  featuredWalkthrough: (exerciseId = "EX-DEMO") =>
    apiFetch<FeaturedWalkthroughResponse>(
      `/api/v1/matching/featured-walkthrough?exercise_id=${encodeURIComponent(exerciseId)}`
    ),
  labStep: (requestId: string, exerciseId = "EX-DEMO", signal?: AbortSignal) =>
    apiFetch<LabStepResponse>(
      `/api/v1/matching/lab/step/${encodeURIComponent(requestId)}?exercise_id=${encodeURIComponent(exerciseId)}`, { signal }
    ),
  labCompare: (exerciseId = "EX-DEMO") =>
    apiFetch<LabCompareResponse>(`/api/v1/matching/lab/compare?exercise_id=${encodeURIComponent(exerciseId)}`),
  sideQuestionsSummary: (exerciseId = "EX-DEMO") =>
    apiFetch<SideQuestionsSummaryResponse>(
      `/api/v1/matching/side-questions?exercise_id=${encodeURIComponent(exerciseId)}`
    ),
  evaluateSideQuestions: (payload: {
    exercise_id: string;
    task_id: "match_gate" | "duplicate_pair" | "fit_to_frame_online";
    state: string;
    example_id?: string | null;
    use_live_ai: boolean;
  }, signal?: AbortSignal) =>
    apiFetch<SideQuestionsEvalResponse>("/api/v1/matching/side-questions/evaluate", {
      method: "POST", signal,
      body: payload,
    }),

  clusters: (exerciseId = "EX-DEMO") =>
    apiFetch<ClustersPayload>(`/api/v1/clusters?exercise_id=${encodeURIComponent(exerciseId)}`),
  validateCluster: (
    clusterId: string,
    decision: "confirm" | "reject" | "reset",
    note = "",
    exerciseId = "EX-DEMO",
    token?: string | null,
    epoch?: number
  ) =>
    apiFetch<ClusterRecord>(
      `/api/v1/clusters/${encodeURIComponent(clusterId)}/validate?exercise_id=${encodeURIComponent(exerciseId)}`,
      {
        method: "POST",
        body: { decision, note },
        token,
        extraHeaders: epoch !== undefined ? { "X-Exercise-Epoch": String(epoch) } : undefined,
      }
    ),
  cutLineRuns: (exerciseId = "EX-DEMO") =>
    apiFetch<CutLineRunRecord[]>(`/api/v1/cut-line/runs?exercise_id=${encodeURIComponent(exerciseId)}`),
  evaluateCutLine: (
    budgetUsd: number,
    exerciseId = "EX-DEMO",
    saveName?: string,
    token?: string | null,
    options?: {
      month?: string;
      signal?: AbortSignal;
      budgetMode?: "usd" | "hours";
      hoursTarget?: number;
      forceIncludeIds?: string[];
      forceExcludeIds?: string[];
    }
  ) =>
    apiFetch<CutLineResult>("/api/v1/cut-line/evaluate", {
      method: "POST",
      signal: options?.signal,
      body: {
        exercise_id: exerciseId,
        budget_usd: budgetUsd,
        budget_mode: options?.budgetMode ?? "usd",
        as_of_month: options?.month ?? "T-0",
        ...(options?.hoursTarget !== undefined ? { hours_target: options.hoursTarget } : {}),
        ...(options?.forceIncludeIds?.length ? { force_include_ids: options.forceIncludeIds } : {}),
        ...(options?.forceExcludeIds?.length ? { force_exclude_ids: options.forceExcludeIds } : {}),
        ...(saveName ? { save_name: saveName } : {}),
      },
      token,
    }),
  equipmentImpact: (tag: string, exerciseId = "EX-DEMO", signal?: AbortSignal) =>
    apiFetch<EquipmentImpactResponse>(
      `/api/v1/plant/equipment/${encodeURIComponent(tag)}/impact?exercise_id=${encodeURIComponent(exerciseId)}`, { signal }
    ),
  equipmentContext: (tag: string, exerciseId = "EX-DEMO", month = "T-0", signal?: AbortSignal) =>
    apiFetch<AssetContextResponse>(
      `/api/v1/plant/equipment/${encodeURIComponent(tag)}/context?exercise_id=${encodeURIComponent(exerciseId)}&as_of_month=${encodeURIComponent(month)}`, { signal }
    ),
  debrief: (exerciseId = "EX-DEMO", month = "T-0", signal?: AbortSignal) =>
    apiFetch<DebriefReport>(`/api/v1/debrief?exercise_id=${encodeURIComponent(exerciseId)}&as_of_month=${encodeURIComponent(month)}`, { signal }),

  exploreSuggestions: () => apiFetch<ExploreSuggestion[]>("/api/v1/explore/suggestions"),
  exploreQuery: (query: string, exerciseId = "EX-DEMO", allowExternalAi = false, signal?: AbortSignal) =>
    apiFetch<ExploreResponse>("/api/v1/explore/query", {
      method: "POST", signal,
      body: { exercise_id: exerciseId, query, allow_external_ai: allowExternalAi },
    }),
  adhocCypher: (question: string, exerciseId = "EX-DEMO", allowExternalAi = true, allowLocalFallback = true, signal?: AbortSignal) =>
    apiFetch<AdhocCypherResponse>("/api/v1/explore/adhoc-cypher", {
      method: "POST", signal,
      body: {
        exercise_id: exerciseId,
        question,
        allow_external_ai: allowExternalAi,
        allow_local_fallback: allowLocalFallback,
      },
    }),
  explainGraph: (payload: {
    exercise_id: string;
    mode: "equipment_neighborhood" | "work_request_chain" | "envelope_subgraph" | "pid_sheet_context" | "adhoc_cypher";
    target_id: string;
    origin_view: string;
    node_count: number;
    edge_count: number;
    use_ai: boolean;
  }, signal?: AbortSignal) =>
    apiFetch<GraphExplainResponse>("/api/v1/graph/explain", {
      method: "POST", signal,
      body: payload,
    }),

  baseline: (exerciseId = "EX-DEMO", signal?: AbortSignal) =>
    apiFetch<BaselineSummary>(`/api/v1/baseline?exercise_id=${encodeURIComponent(exerciseId)}`, { signal }),
  kpis: (exerciseId = "EX-DEMO", month = "T-0", signal?: AbortSignal) =>
    apiFetch<KpisSummary>(`/api/v1/kpis?exercise_id=${encodeURIComponent(exerciseId)}&as_of_month=${encodeURIComponent(month)}`, { signal }),
  valuePanel: (exerciseId = "EX-DEMO", month = "T-0", signal?: AbortSignal) =>
    apiFetch<ValuePanelData>(`/api/v1/value?exercise_id=${encodeURIComponent(exerciseId)}&as_of_month=${encodeURIComponent(month)}`, { signal }),
  changeRequestPrefill: (tag: string, exerciseId = "EX-DEMO", month = "T-0") =>
    apiFetch<ChangeRequestPrefill>(
      `/api/v1/change-requests/prefill?exercise_id=${encodeURIComponent(exerciseId)}&tag=${encodeURIComponent(tag)}&as_of_month=${encodeURIComponent(month)}`
    ),
  raiseFromTwin: (payload: Record<string, unknown>, token: string | null) =>
    apiFetch<ChangeRequestRecord>("/api/v1/change-requests/raise-from-twin", {
      method: "POST",
      body: payload,
      token,
    }),
  telemetryIow: (asOfMonth: string, exerciseId: string, equipmentTag?: string, signal?: AbortSignal) => {
    const qs = new URLSearchParams({ as_of_month: asOfMonth, exercise_id: exerciseId });
    if (equipmentTag) qs.set("equipment_tag", equipmentTag);
    return apiFetch<TelemetryIowResponse>(`/api/v1/telemetry/iow?${qs.toString()}`, { signal });
  },
  verifyIsolation: (equipmentTag: string, exerciseId: string, workType?: string, signal?: AbortSignal) => {
    const qs = new URLSearchParams({ exercise_id: exerciseId });
    if (workType) qs.set("work_type", workType);
    return apiFetch<IsolationVerifyResponse>(
      `/api/v1/isolation/verify/${encodeURIComponent(equipmentTag)}?${qs}`, { signal },
    );
  },
  assessEngineering: (exerciseId: string, payload: {
    equipment_tag: string;
    request_id?: string | null;
    proposed_deferral_cycle?: string;
    replacement_in_kind?: boolean | null;
    changes_metallurgy?: boolean | null;
    modifies_psv_or_safety_device?: boolean | null;
    changes_operating_envelope?: boolean | null;
    temporary_repair_extension?: boolean | null;
    as_of_month: string;
  }, signal?: AbortSignal) =>
    apiFetch<EngineeringAssessResponse>(`/api/v1/engineering/assess?exercise_id=${encodeURIComponent(exerciseId)}`, {
      method: "POST",
      body: payload,
      signal,
    }),
  jobPacks: (asOfMonth = "T-0", exerciseId = "EX-DEMO", token?: string | null, signal?: AbortSignal) =>
    apiFetch<JobPacksResponse>(
      `/api/v1/job-packs?as_of_month=${encodeURIComponent(asOfMonth)}&exercise_id=${encodeURIComponent(exerciseId)}`,
      { token, signal },
    ),
  recordJobPackScopeEdit: (
    packageId: string,
    payload: { change_summary: string; expected_epoch?: number },
    asOfMonth = "T-0",
    exerciseId = "EX-DEMO",
    token?: string | null,
  ) =>
    apiFetch<WorkPackageRecord>(
      `/api/v1/job-packs/${encodeURIComponent(packageId)}/scope-edit?as_of_month=${encodeURIComponent(asOfMonth)}&exercise_id=${encodeURIComponent(exerciseId)}`,
      { method: "POST", body: payload, token },
    ),
  createJobPackRevision: (
    packageId: string,
    payload: { revision_note: string; redline_summary?: string; expected_epoch?: number },
    asOfMonth = "T-0",
    exerciseId = "EX-DEMO",
    token?: string | null,
  ) =>
    apiFetch<WorkPackageRecord>(
      `/api/v1/job-packs/${encodeURIComponent(packageId)}/revisions?as_of_month=${encodeURIComponent(asOfMonth)}&exercise_id=${encodeURIComponent(exerciseId)}`,
      { method: "POST", body: payload, token },
    ),
  addContractorReview: (
    packageId: string,
    payload: {
      contractor_id: string;
      action: "comment" | "acknowledge_revision" | "flag_field_constraint";
      note: string;
      expected_revision_id: string;
      expected_epoch?: number;
    },
    asOfMonth = "T-0",
    exerciseId = "EX-DEMO",
    token?: string | null,
  ) =>
    apiFetch<WorkPackageRecord>(
      `/api/v1/job-packs/${encodeURIComponent(packageId)}/contractor-review?as_of_month=${encodeURIComponent(asOfMonth)}&exercise_id=${encodeURIComponent(exerciseId)}`,
      { method: "POST", body: payload, token },
    ),
  discoveryRisk: (asOfMonth = "T-0", exerciseId = "EX-DEMO", token?: string | null, signal?: AbortSignal) =>
    apiFetch<DiscoveryRiskResponse>(
      `/api/v1/discovery/risk?as_of_month=${encodeURIComponent(asOfMonth)}&exercise_id=${encodeURIComponent(exerciseId)}`,
      { token, signal },
    ),
  discoveryCases: (exerciseId = "EX-DEMO", token?: string | null, signal?: AbortSignal) =>
    apiFetch<{ unit_id: string; exercise_id: string; exercise_epoch: number; cases: DiscoveryCaseRecord[] }>(
      `/api/v1/discovery/cases?exercise_id=${encodeURIComponent(exerciseId)}`,
      { token, signal },
    ),
  logDiscoveryCase: (
    payload: {
      equipment_tag: string;
      shift_number: number;
      finding_summary: string;
      api_579_part: string;
      if_found_kit_code?: string | null;
      estimated_additional_hours: number;
      estimated_additional_cost_usd: number;
      expected_epoch?: number;
    },
    exerciseId = "EX-DEMO",
    token?: string | null,
  ) =>
    apiFetch<DiscoveryCaseRecord>(
      `/api/v1/discovery/cases?exercise_id=${encodeURIComponent(exerciseId)}`,
      { method: "POST", body: payload, token },
    ),
  scheduleSimops: (asOfMonth = "T-0", exerciseId = "EX-DEMO", token?: string | null, signal?: AbortSignal) =>
    apiFetch<ScheduleSimopsResponse>(
      `/api/v1/schedule/simops?as_of_month=${encodeURIComponent(asOfMonth)}&exercise_id=${encodeURIComponent(exerciseId)}`,
      { token, signal },
    ),
  optimizeScheduleCutline: (
    payload: { max_direct_budget_usd: number; max_duration_days?: number; as_of_month: string },
    exerciseId = "EX-DEMO",
    token?: string | null,
    signal?: AbortSignal,
  ) =>
    apiFetch<CutLineOptimizeResponse>(
      `/api/v1/schedule/cutline-optimize?exercise_id=${encodeURIComponent(exerciseId)}`,
      { method: "POST", body: payload, token, signal },
    ),
  shadowScope: (asOfMonth = "T-0", exerciseId = "EX-DEMO", token?: string | null, signal?: AbortSignal) =>
    apiFetch<ShadowScopeResponse>(
      `/api/v1/execution/shadow-scope?as_of_month=${encodeURIComponent(asOfMonth)}&exercise_id=${encodeURIComponent(exerciseId)}`,
      { token, signal },
    ),
  handbackList: (exerciseId = "EX-DEMO", token?: string | null, signal?: AbortSignal) =>
    apiFetch<HandbackListResponse>(
      `/api/v1/execution/handback?exercise_id=${encodeURIComponent(exerciseId)}`,
      { token, signal },
    ),
  updateHandbackEvidence: (
    envelopeId: string,
    payload: {
      expected_revision: number;
      expected_epoch: number;
      mechanical_completion_verified: boolean;
      mechanical_completion_ref?: string;
      punchlist_category_a_closed: boolean;
      punchlist_ref?: string;
      blinds_removed_verified: boolean;
      blind_log_ref?: string;
      moc_closures_verified: boolean;
      moc_closure_ref?: string;
      notes?: string;
    },
    exerciseId = "EX-DEMO",
    token?: string | null,
  ) =>
    apiFetch<HandbackRecord>(
      `/api/v1/execution/handback/${encodeURIComponent(envelopeId)}/evidence?exercise_id=${encodeURIComponent(exerciseId)}`,
      { method: "POST", body: payload, token },
    ),
  acceptHandback: (
    envelopeId: string,
    payload: {
      expected_revision: number;
      expected_epoch: number;
      acceptance_note?: string;
    },
    exerciseId = "EX-DEMO",
    token?: string | null,
  ) =>
    apiFetch<HandbackRecord>(
      `/api/v1/execution/handback/${encodeURIComponent(envelopeId)}/accept?exercise_id=${encodeURIComponent(exerciseId)}`,
      { method: "POST", body: payload, token },
    ),
  revokeHandback: (
    envelopeId: string,
    payload: {
      expected_revision: number;
      expected_epoch: number;
      revocation_reason: string;
    },
    exerciseId = "EX-DEMO",
    token?: string | null,
  ) =>
    apiFetch<HandbackRecord>(
      `/api/v1/execution/handback/${encodeURIComponent(envelopeId)}/revoke?exercise_id=${encodeURIComponent(exerciseId)}`,
      { method: "POST", body: payload, token },
    ),
  lifecycleLedgers: (asOfMonth = "T-0", exerciseId = "EX-DEMO", token?: string | null, signal?: AbortSignal) =>
    apiFetch<LifecycleLedgersResponse>(
      `/api/v1/ledgers/lifecycle?as_of_month=${encodeURIComponent(asOfMonth)}&exercise_id=${encodeURIComponent(exerciseId)}`,
      { token, signal },
    ),
};
