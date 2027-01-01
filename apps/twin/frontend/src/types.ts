export const TWIN_VIEWS = [
  "plot", "pid", "graph", "telemetry", "jobpacks", "execution",
  "trace", "review", "lab", "clusters", "kpis", "debrief",
] as const;
export type TwinView = typeof TWIN_VIEWS[number];
export const SHEET_VALUE_RE = /^510-PID-00[1-5]$/;

export interface ExerciseSummary {
  id: string;
  name: string;
  mode: "demo" | "planning" | string;
  starting_fixture: "seeded" | "partial" | "blank" | string;
  clock_step: string;
  twin_write_through: boolean;
  allow_external_ai?: boolean;
  epoch: number;
  frozen: boolean;
  freeze_id: string | null;
}

export interface CutLineRunRecord {
  id: string;
  name: string;
  budget_usd: number;
  budget_mode?: "usd" | "hours";
  hours_target?: number;
  saved_by: string;
  at: string;
  feasible: boolean;
  shortfall_usd: number;
  shortfall_hours?: number;
  above_count: number;
  below_count: number;
  shared_cost_saved_usd?: number;
}

export interface DebriefReport {
  exercise_id: string;
  mode: string;
  starting_fixture: string;
  clock_step: string;
  epoch: number;
  frozen: boolean;
  ready_for_use: boolean;
  match_rate_over_time: {
    clock_step: string;
    at: string;
    total_active: number;
    accepted_count: number;
    match_rate: number | null;
    display: string;
  }[];
  current_match_rate: number | null;
  shared_costs: {
    answer_key_source: string;
    bundled_clusters: { id: string; name: string; shared_hours: number; shared_cost_usd: number }[];
    missed_clusters: { id: string; name: string; shared_hours: number; shared_cost_usd: number; reason: string }[];
    bundled_hours: number;
    missed_hours: number;
    shared_cost_saved_usd: number;
  };
  cut_line_vs_drb: {
    id: string;
    name: string;
    budget_usd: number;
    budget_mode?: "usd" | "hours";
    hours_target?: number;
    saved_by: string;
    at: string;
    feasible: boolean;
    shortfall_usd: number;
    shortfall_hours?: number;
    above_count: number;
    below_count: number;
    drb_accepted_total: number;
    matched_above_and_accepted: number;
    accepted_from_below_line: string[];
    cut_from_above_line: string[];
  }[];
  growth_after_freeze: {
    baseline_hours: number;
    approved_growth_hours: number;
    approved_growth_cost_usd: number;
    mandatory_growth_hours: number;
    discretionary_growth_hours: number;
    pending_count: number;
    rejected_count: number;
    material_changes: {
      request_id: string;
      frozen_hours: number;
      cumulative_hours_delta: number;
      pct_of_frozen_hours: number;
    }[];
  };
  decision_timeline: {
    at: string;
    kind: string;
    actor: string;
    summary: string;
  }[];
  talking_points: string[];
  value_assumptions: ValuePanelData;
}

export type PlotLayer = "match_status" | "clusters" | "cut_line" | "changes";

export interface PlotArea {
  code: string;
  name: string;
  x_min_m: number;
  x_max_m: number;
  y_min_m: number;
  y_max_m: number;
}

export interface PlotEquipmentItem {
  tag: string;
  area: string;
  x_m: number;
  y_m: number;
  elevation_m: number;
  width_m: number;
  depth_m: number;
}

export interface PlotPlanData {
  unit: string;
  width_m: number;
  height_m: number;
  pipe_rack_y_range_m: [number, number];
  areas: PlotArea[];
  equipment: PlotEquipmentItem[];
}

export interface EquipmentDetail {
  tag: string;
  dexpi_id?: string;
  equipment_class: string;
  description: string;
  area: string;
  sheet: string;
  labels: string[];
  envelopes: string[];
  nozzles: { id: string; sub_tag: string; chamber?: string }[];
  plot_position: {
    x?: number;
    y?: number;
    elevation?: number;
    x_m?: number;
    y_m?: number;
    elevation_m?: number;
    width_m?: number;
    depth_m?: number;
  } | null;
}

export interface ActiveTagOption {
  tag: string;
  description: string;
  equipment_class: string;
  area: string;
  sheet: string;
}

export interface PidSheet {
  number: string;
  title: string;
  svg_path: string;
}

export interface IsolationEnvelope {
  id: string;
  name: string;
  equipment_tags: string[];
  boundary_valves: string[];
  boundary_valve_count: number;
  blind_estimate: number;
}

export interface MatchCandidate {
  tag: string;
  score: number;
  equipment_class: string;
  shacl_class: string;
  area: string;
  sheet: string;
  description: string;
  envelopes: string[];
  facts: { id: string; text: string }[];
}

export interface MatchFinding {
  kind: string;
  tag?: string;
  reason: string;
}

export interface AiProposalBlock {
  source?: string;
  model?: string;
  model_version?: string;
  question_version?: string;
  latency_ms?: number;
  probabilities?: Record<string, number>;
  picked_tag?: string | null;
  confidence?: number;
  evidence_id?: string | null;
  evidence_text?: string | null;
  ai_reason?: string | null;
  ai_reason_label?: string | null;
  verdict?: {
    outcome: string;
    tag?: string | null;
    confidence?: number;
    evidence_text?: string | null;
    reason?: string;
  };
}

export interface MappingTrace {
  request_id: string;
  raw_equipment_text: string;
  raw_description: string;
  updated_at: string;
  normalized_text: string;
  explicit_unit: string | null;
  methods_run: { method: string; status: string; score?: number; detail?: string }[];
  findings: MatchFinding[];
  instruction_warning: boolean;
  instruction_hits: string[];
  candidates: MatchCandidate[];
  ai_proposal: AiProposalBlock | null;
  decision: {
    outcome: string;
    decided_by: string | null;
    decided_at?: string;
    reason: string;
  };
  result: {
    tag: string;
    sheet: string;
    area: string;
    envelopes: string[];
    plot_position?: unknown;
  } | null;
}

export interface ScopeItem {
  active: boolean;
  request_id: string;
  exercise_id: string;
  event_id: string;
  version: number;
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
  estimate_hours: number;
  estimate_hours_by_craft: Record<string, number>;
  estimate_cost_usd: number;
  status: string;
  match_status: "accepted" | "needs_review" | "rejected";
  resolved_tag: string | null;
  match_method: string;
  classification_origin?:
    | "deterministic_code"
    | "code_unmatched"
    | "ai_proposed"
    | "ai_abstained"
    | "ai_rejected"
    | "human_override";
  ai_source?: "none" | "recorded_fixture" | "live_ai" | "unknown" | "unavailable";
  matched_with_ai?: boolean;
  confidence: number;
  requires_downtime?: boolean;
  damage_mechanism?: string;
  rbi_tier?: string;
  critical_path?: boolean;
  lookback_temp_repair_id?: string | null;
  proposal: {
    tag: string;
    method: string;
    confidence: number;
    probabilities?: Record<string, number>;
    evidence_id?: string | null;
    evidence_text?: string | null;
    ai_reason?: string | null;
    ai_reason_label?: string | null;
    reason?: string | null;
    reason_label?: string | null;
    model_version?: string;
  } | null;
  mapping_trace: MappingTrace;
}

export interface MatchingSummaryBucket {
  key: string;
  total: number;
  accepted: number;
  needs_review: number;
  match_rate: number;
}

export interface MatchingSummary {
  exercise_id: string;
  total_active: number;
  accepted_count: number;
  proposal_coverage_count: number;
  needs_review_count: number;
  rejected_count: number;
  match_rate: number | null;
  proposal_coverage_rate: number | null;
  gate_threshold: number;
  gate_passed: boolean;
  by_area: MatchingSummaryBucket[];
  by_source_group: MatchingSummaryBucket[];
  by_origin?: {
    deterministic_code: number;
    code_unmatched: number;
    ai_proposed: number;
    ai_abstained: number;
    ai_rejected: number;
    human_override: number;
  };
  ai_cache?: {
    entries: number;
    hits: number;
    misses: number;
  };
}

export interface FeaturedWalkthroughLocation {
  tag: string | null;
  area: string;
  sheet: string;
  description: string;
  envelopes: string[];
  plot_position: { x_m?: number; y_m?: number } | null;
}

export interface FeaturedWalkthroughResponse {
  exercise_id: string;
  deterministic: {
    request_id: string;
    title: string;
    source_group: string;
    raw_equipment_text: string;
    normalized_text: string;
    match_method: string;
    resolved_tag: string | null;
    how_it_worked: string;
    location: FeaturedWalkthroughLocation;
  };
  ai_decider: {
    request_id: string;
    title: string;
    source_group: string;
    raw_equipment_text: string;
    normalized_text: string;
    ai_engine: string;
    model_version: string;
    proposed_tag: string | null;
    confidence: number;
    evidence_fact: string;
    ai_rationale: string;
    how_it_worked: string;
    location: FeaturedWalkthroughLocation;
  };
}

export interface ClusterRecord {
  id: string;
  type: "isolation" | "scaffold" | "access";
  name: string;
  area?: string;
  envelope_id?: string;
  equipment_tags: string[];
  request_ids: string[];
  shared_hours: number;
  shared_cost_usd: number;
  computed_from?: string;
  validation_status?: "pending" | "confirmed" | "rejected";
  validated_by?: string | null;
  validated_at?: string | null;
  validation_note?: string;
}

export interface DuplicatePair {
  id: string;
  equipment_tag: string;
  request_ids: string[];
  source_groups: string[];
  overlap_hours: number;
  overlap_cost_usd: number;
  reason: string;
}

export interface ClustersPayload {
  isolation_clusters: ClusterRecord[];
  scaffold_clusters: ClusterRecord[];
  access_clusters: ClusterRecord[];
  duplicate_pairs: DuplicatePair[];
  total_bundle_count?: number;
  confirmed_bundle_count?: number;
  rejected_bundle_count?: number;
  pending_bundle_count?: number;
  confirmed_shared_hours_saved?: number;
  confirmed_shared_cost_saved_usd?: number;
}

export interface CraftBottleneck {
  craft: string;
  hours_required: number;
  capacity_hours: number;
  utilization_pct: number;
  excess_hours: number;
  severity: "over_capacity" | "near_capacity";
}

export interface BrokenBundleWarning {
  request_id: string;
  cluster_id: string;
  cluster_name: string;
  cluster_type: string;
  remaining_above_count: number;
  unrecovered_shared_hours: number;
  unrecovered_shared_cost_usd: number;
  message: string;
}

export interface KnockOnWarning {
  request_id: string;
  tag: string;
  connected_above_tags: string[];
  shared_envelope_ids: string[];
  message: string;
}

export interface SupportingDocumentItem {
  archive_only?: boolean;
  delivered_at?: string;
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
  workshop_default_lpo_usd_per_day: number;
  workshop_default_lpo_provenance: "SCENARIO_ASSUMPTION";
}

export interface CriticalPathWarning {
  request_id: string;
  tag: string;
  title: string;
  lpo_usd_per_day: number | null;
  message: string;
}

export interface LookbackExpiryWarning {
  request_id: string;
  tag: string;
  temp_repair_id: string;
  repair_type: string;
  expiry: string;
  message: string;
}

export interface CutLineItemBreakdown {
  request_id: string;
  title: string;
  resolved_tag: string | null;
  source_group: string;
  mandatory: boolean;
  requires_downtime?: boolean;
  ript_score: number;
  damage_mechanism?: string;
  rbi_tier?: string;
  nii_candidate?: boolean;
  critical_path?: boolean;
  ifc_gate_status?: string;
  lookback_temp_repair_id?: string | null;
  prior_tar_2025_hours?: number;
  direct_hours: number;
  shared_setup_hours_unclustered: number;
  shared_setup_hours_bundled: number;
  direct_cost_usd: number;
  shared_setup_cost_unclustered_usd: number;
  shared_setup_cost_bundled_usd: number;
  cluster_ids: string[];
  above_line: boolean;
  forced: "include" | "exclude" | null;
}

export interface CutLineResult {
  as_of_month: string;
  budget_usd: number;
  budget_mode?: "usd" | "hours";
  hours_target?: number;
  feasible: boolean;
  shortfall_usd: number;
  shortfall_hours?: number;
  mandatory_cost_usd: number;
  above_count: number;
  below_count: number;
  above_cost_usd: number;
  above_unclustered_cost_usd: number;
  shared_cost_saved_usd: number;
  below_cost_usd: number;
  above_hours: number;
  above_total_hours?: number;
  below_hours: number;
  direct_hours_above?: number;
  shared_setup_hours_unclustered?: number;
  shared_setup_hours_clustered?: number;
  setup_hours_saved?: number;
  direct_cost_above_usd?: number;
  shared_setup_cost_unclustered_usd?: number;
  shared_setup_cost_clustered_usd?: number;
  setup_cost_saved_usd?: number;
  craft_hours_above?: Record<string, number>;
  craft_caps_hours?: Record<string, number>;
  craft_bottlenecks?: CraftBottleneck[];
  force_include_ids?: string[];
  force_exclude_ids?: string[];
  set_delta_hours?: number;
  set_delta_cost_usd?: number;
  broken_bundle_warnings?: BrokenBundleWarning[];
  knock_on_warnings?: KnockOnWarning[];
  critical_path_warnings?: CriticalPathWarning[];
  lookback_expiry_warnings?: LookbackExpiryWarning[];
  mandatory_override_warnings?: string[];
  item_breakdowns?: CutLineItemBreakdown[];
  active_clusters: string[];
  above_ids: string[];
  below_ids: string[];
}

export interface EquipmentImpactNeighbor {
  tag: string;
  line_number: string;
  sheet: string;
  active_request_count: number;
  active_request_ids: string[];
  total_hours: number;
}

export interface EquipmentImpactResponse {
  tag: string;
  description: string;
  area: string;
  sheet: string;
  upstream_tags: EquipmentImpactNeighbor[];
  downstream_tags: EquipmentImpactNeighbor[];
  shared_envelopes: {
    id: string;
    name: string;
    peer_equipment_tags: string[];
    peer_request_ids: string[];
    boundary_valve_count: number;
  }[];
  shared_clusters: {
    id: string;
    type: string;
    name: string;
    shared_hours: number;
    shared_cost_usd: number;
    request_count: number;
    request_ids: string[];
  }[];
  active_requests_on_tag: {
    request_id: string;
    title: string;
    estimate_hours: number;
    estimate_cost_usd: number;
    mandatory: boolean;
    ript_score: number;
  }[];
  knock_on_summary: string;
}

export interface AdhocCypherResponse {
  question: string;
  cypher: string | null;
  validated: boolean;
  ai_required: boolean;
  cached?: boolean;
  source?: "external_ai" | "local_deterministic" | null;
  fallback_note?: string | null;
  live_access?: "available" | "sign_in" | "off";
  execution_target: string;
  model: string | null;
  rejected_reason: string | null;
}

export interface GraphExplainResponse {
  mode: string;
  target_id: string;
  origin_view: string;
  origin_label: string;
  deterministic_summary: string;
  ai_narrative: string | null;
  ai_cached: boolean;
  live_access?: "available" | "sign_in" | "off";
  access_note?: string | null;
}

export interface TemporaryRepairRecord {
  parent_equipment?: string;
  source_document?: string;
  repair_id: string;
  tag: string;
  area: string;
  installed_date: string | null;
  repair_type: string;
  expiry_target: string;
  summary: string;
  status: string;
  provenance: string;
  covered_by_request_ids: string[] | null;
  covered: boolean | null;
}

export interface AssetContextResponse {
  tag: string;
  description: string;
  equipment_class: string;
  area: string;
  sheet: string;
  operating_pressure_barg?: number;
  operating_temp_c?: number;
  provenance: string;
  prior_tar_history: {
    actual_id?: string;
    tar_event: string;
    work_summary: string;
    estimated_hours: number;
    actual_hours: number;
    variance_pct: number | null;
    lesson_learned: string;
  }[];
  p6_schedule_history?: {
    provenance: string;
    prior_tar: string;
    activity_id: string;
    wbs_phase: string;
    planned_duration_days: number;
    actual_duration_days: number;
    total_float_days: number;
    critical_path: boolean;
    note: string;
  };
  epcc_cost_history?: {
    provenance: string;
    prior_tar: string;
    cost_code: string;
    estimated_cost_usd: number;
    actual_cost_usd: number;
    actual_hours: number;
    variance_pct: number | null;
    variance_driver: string;
  };
  norms_benchmarks: {
    task: string;
    norm_hours: number;
    primary_craft: string;
    basis: string;
  }[];
  inspection_summary: {
    condition_grade: string;
    rbi_risk_tier: string;
    last_inspection_date: string;
    corrosion_mechanism: string;
    remaining_life_years: number;
    statutory_window_due: string;
  };
  temporary_repairs: TemporaryRepairRecord[];
  repair_register_available: boolean;
  active_request_count: number | null;
  active_total_hours: number | null;
  active_total_cost_usd: number | null;
}

export interface LabModeTotals {
  total: number;
  auto_accepted: number;
  correct: number;
  wrong: number;
  sent_to_review: number;
  abstained: number;
  rejected_by_checker: number;
  candidate_recall_hits: number;
  resolvable_total: number;
  candidate_recall: number;
  ai_calls: number;
  latency_ms: number;
}

export interface LabClassRow {
  difficulty_class: string;
  count: number;
  auto_accepted: number;
  correct: number;
  wrong: number;
  sent_to_review: number;
  abstained: number;
  rejected_by_checker: number;
  candidate_recall: number;
  ai_calls: number;
}

export interface LabCompareResponse {
  read_only: boolean;
  modes: Record<string, { totals: LabModeTotals; by_class: LabClassRow[] }>;
}

export interface LabStepResponse {
  item: ScopeItem;
  answer_key: {
    request_id: string;
    difficulty_class: string;
    true_tag: string;
    notes?: string;
  } | null;
}

export interface ExploreSuggestion {
  label: string;
  query: string;
}

export interface ExploreFollowUp {
  label: string;
  view?: TwinView;
  query?: string;
  sheet_no?: string;
  envelope_id?: string;
  equipment_tags?: string[];
  layer?: PlotLayer;
}

export interface ExploreResponse {
  query: string;
  intent: string;
  routed_by: "code" | "decider";
  headline: string;
  recommended_action?: string;
  cypher_name: string;
  cypher_params: Record<string, string | number>;
  cypher_query: string;
  highlight: {
    view?: TwinView;
    envelope_id?: string | null;
    area_code?: string | null;
    sheet_no?: string | null;
    equipment_tags?: string[];
    boundary_valves?: string[];
    request_ids?: string[];
    budget_usd?: number;
    layer?: PlotLayer;
  };
  rows: Record<string, unknown>[];
  follow_ups: ExploreFollowUp[];
  live_access?: "available" | "sign_in" | "off";
  access_note?: string | null;
}

export interface AuthMember {
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  effective_role?: string;
  is_admin?: boolean;
  act_as_role?: string | null;
  exercise_id: string;
}

export interface BaselineSummary {
  exercise_id: string;
  event_id: string;
  frozen: boolean;
  freeze_id: string | null;
  frozen_at: string | null;
  list_version: number;
  baseline_item_count: number;
  baseline_hours: number;
  baseline_cost_usd: number;
  frozen_matched_count: number;
  frozen_match_rate: number | null;
  gate_threshold: number;
  ready_for_use: boolean;
  outcome_counts: Record<string, number>;
  reserved_slots: {
    work_packages_4_1: { status: string; work_packages: null; standards: null; materials: null; redlines: null };
    execution_plan_4_2: { status: string; activities: null; logistics_objects: null; permits: null };
  };
}

export interface ChangeRequestRecord {
  id: string;
  request_id: string | null;
  change_type: string;
  mandatory: boolean;
  hours_delta: number;
  cost_delta_usd: number;
  title: string;
  source_group?: string;
  reason: string;
  raised_by_name?: string;
  raised_via: string;
  status: string;
  decided_at?: string | null;
  created_at?: string | null;
}

export interface KpisSummary {
  as_of_month: string;
  exercise_id: string;
  frozen: boolean;
  freeze_id: string | null;
  ready_for_use: boolean;
  twin_write_through: boolean;
  baseline_hours: number;
  baseline_item_count: number;
  growth_hours: number;
  growth_cost_usd: number;
  growth_pct_of_baseline: number | null;
  mandatory_growth_hours: number;
  discretionary_growth_hours: number;
  adds_approved: number;
  deletes_approved: number;
  changes_approved: number;
  pending_count: number;
  rejected_count: number;
  change_events: Record<string, unknown>[];
  all_change_requests: ChangeRequestRecord[];
  tag_match_rate: number | null;
  confirmed_match_count?: number;
  unresolved_match_count?: number;
  total_active_items?: number;
  hours_bundled: number;
  confirmed_shared_hours_saved?: number;
  confirmed_shared_cost_saved_usd?: number;
  confirmed_bundle_count?: number;
  rejected_bundle_count?: number;
  total_bundle_count?: number;
  duplicate_hours_flagged: number;
  duplicate_pair_count: number;
  scope_growth_benchmark?: {
    growth_pct: number | null;
    ap_networks_avg_pct: number;
    top_quartile_pct: number;
    quartile_band: string | null;
    comparison_status: "requires_freeze" | "no_comparable_period";
    ppc_lp_lpo_usd_per_day: number | null;
    ppc_lp_lpo_provenance: "DERIVED" | null;
    workshop_default_lpo_usd_per_day: number;
    workshop_default_lpo_provenance: "SCENARIO_ASSUMPTION";
    planned_duration_days: number | null;
    planned_outage_lpo_usd: number | null;
  };
  rbi_and_nii_summary?: {
    rbi_tier_counts: Record<string, number>;
    top_damage_mechanisms: { mechanism: string; count: number }[];
    nii_candidate_count: number | null;
    nii_deferral_hours: number | null;
    nii_deferral_cost_usd: number | null;
    nii_candidates: {
      value_basis: ValueBasis;
      request_id: string;
      tag: string;
      title: string;
      estimate_hours: number;
      estimate_cost_usd: number;
      damage_mechanism: string;
    }[];
  };
  critical_path_summary?: {
    driver_path: string;
    item_count: number;
    total_hours: number;
    lpo_usd_per_day: number | null;
    items: {
      request_id: string;
      tag: string;
      title: string;
      estimate_hours: number;
      estimate_cost_usd: number;
      status: string;
    }[];
  };
  one_in_one_out_offsets?: {
    request_id: string;
    tag: string;
    title: string;
    area: string;
    ript_score: number;
    estimate_hours: number;
    estimate_cost_usd: number;
    rationale: string;
  }[];
  capital_tie_ins?: {
    request_id: string;
    tag: string;
    title: string;
    ifc_gate_status: string;
    estimate_hours: number;
    estimate_cost_usd: number;
  }[];
  cold_eyes_checklist?: {
    passed_count: number;
    total_gates: number;
    ready_for_cold_eyes: boolean;
    gates: {
      id: string;
      label: string;
      passed: boolean;
      actual: string;
      detail: string;
      flagged_request_ids?: string[];
    }[];
  };
  prior_tar_2025_comparison?: {
    prior_event_id: string;
    current_event_id: string;
    prior_2025_hours: number;
    current_2028_hours: number;
    delta_hours: number;
    delta_pct: number;
  };
  last_synced_at: string | null;
}

export interface ConnectorEnvelope {
  source_system: string;
  source_record_id: string;
  source_updated_at: string;
  source_revision: string;
  ingested_at: string;
  provenance: string;
  data_mode: "ppc_live" | "ppc_projection_v2";
}

export type ValueBasis = "WORLD_MODEL" | "DERIVED_FROM_WORLD_MODEL" | "INHERITED_ASSUMPTION";
export type HistoryStatus = "established" | "partial" | "not_established";

export interface TelemetryPoint {
  month_label: string;
  timestamp_utc: string;
  published_at_utc: string;
  value: number | null;
  monthly_excursion_hours: number | null;
  cumulative_excursion_hours: number | null;
  iow_status: "normal" | "informational_alert" | "standard_exceedance" | "critical_exceedance" | null;
  not_established_reason: string | null;
}

export interface TelemetryStream {
  value_basis: ValueBasis;
  limits_basis: "INHERITED_ASSUMPTION";
  not_established_reason: string | null;
  publication_evidence_complete: boolean;
  stream_id: string;
  equipment_tag: string;
  instrument_tag: string;
  instrument_range: [number, number];
  opc_ua_tag: string;
  metric_name: string;
  unit: string;
  iow_tier: "critical" | "standard" | "informational";
  damage_mechanism: string;
  limits: { informational: number; standard: number; critical: number };
  physics_source: string;
  latest_value_as_of: number | null;
  latest_iow_status_as_of: NonNullable<TelemetryPoint["iow_status"]> | "not_established";
  cumulative_excursion_hours_as_of: number | null;
  nii_eligible_as_of: boolean;
  nii_rationale?: string;
  recommended_scope_action?: string;
  points: TelemetryPoint[];
}

export interface NiiCandidate {
  value_basis: ValueBasis;
  equipment_tag: string;
  instrument_tag: string;
  metric_name: string;
  cumulative_excursion_hours_as_of: number;
  standard_ref: string;
  advisory_note: string;
}

export interface TelemetryIowResponse {
  status: HistoryStatus;
  bundle_version: string | null;
  unit_id: string;
  site_code: string;
  as_of_month: string;
  as_of_timestamp_utc: string;
  timeline_months: string[];
  advisory_role: string;
  safety_boundary_note: string;
  live_source_status: string;
  live_source_error: string | null;
  envelope: ConnectorEnvelope | null;
  summary: {
    stream_count: number;
    critical_exceedance_count: number | null;
    standard_exceedance_count: number | null;
    nii_candidate_count: number | null;
    total_excursion_hours_as_of: number | null;
  };
  streams: TelemetryStream[];
  nii_candidates: NiiCandidate[];
}

export interface IsolationVerifyResponse {
  equipment_tag: string;
  description: string;
  equipment_class: string;
  area: string;
  sheet: string;
  safety_advisory_label: string;
  human_authority_role: string;
  advisory_note: string;
  closure_status: string;
  envelope_closures: {
    envelope_id: string;
    closed: boolean;
    leaked_targets: string[];
    boundary_valve_count: number;
  }[];
  candidate_envelopes: string[];
  shared_envelope_equipment: string[];
  boundary_valve_count: number;
  boundary_valves: string[];
  protected_relief_valves: {
    psv_tag: string;
    protects_tag: string;
    protects_selected_equipment: boolean;
    set_pressure_barg: number | null;
    sheet: string | null;
    relief_path_evidence: string;
    isolation_check: string;
  }[];
  psv_relief_path_warning: boolean;
  work_type: string;
  child_scope_cascade: {
    withheld: boolean;
    reason: string | null;
    total_cascade_hours: number;
    tasks: {
      category: string;
      craft: string;
      estimated_hours: number;
      summary: string;
    }[];
  };
}

export interface EngineeringAssessResponse {
  advisory_role: string;
  human_authority_note: string;
  engineering_basis: {
    equipment_tag: string;
    request_id: string | null;
    equipment_class: string;
    as_of_month: string;
    damage_mechanism: string;
    latest_iow_status: string;
    cumulative_iow_excursion_hours: number | null;
    value_basis: ValueBasis | null;
    nii_eligible_operating_context: boolean;
    active_temporary_repairs: Record<string, unknown>[];
  };
  deferral_assessment: {
    proposed_deferral_cycle: string;
    disposition: string;
    rationale: string;
    required_signoff_roles: string[];
  };
  moc_screening: {
    regulation_ref: string;
    status: string;
    moc_required: boolean | null;
    missing_inputs: string[];
    triggers: string[];
    routing_role: string;
    screening_summary: string;
  };
}

export interface ValuePanelData {
  as_of_month: string;
  as_of_timestamp_utc: string;
  status: HistoryStatus;
  mode: "pinned" | "live" | "not_established";
  bundle_version: string | null;
  world_version: string | null;

  exercise_id: string;
  unvalidated_assumption: boolean;
  assumption_notice: string;
  levers: {
    lever: string;
    default_usd: number;
    display_amount: string;
    unvalidated_assumption: boolean;
    basis: string;
  }[];
  total_default_usd: number;
  total_display: string;
  ppc_lp_economics: {
    ppc_lp_lpo_usd_per_day: number | null;
    ppc_lp_lpo_provenance: "DERIVED" | null;
    workshop_default_lpo_usd_per_day: number;
    workshop_default_lpo_provenance: "SCENARIO_ASSUMPTION";
    duration_0_3_day_ppc_usd: number | null;
    duration_0_3_day_workshop_usd: number;
    planned_duration_days: number | null;
    planned_outage_lpo_usd: number | null;
    lp_basis_note: string | null;
  };
  catalyst_aging: {
    current_wabt_c: number | null;
    main_gap_reason: string | null;
    guard_gap_reason: string | null;
    guard_wabt_c: number | null;
    eor_wabt_c: number | null;
    value_basis: ValueBasis | null;
    guard_value_basis: ValueBasis | null;
    elapsed_run_hours: number | null;
    aging_rate_degc_per_1000h: number | null;
    remaining_run_hours: number | null;
    model: string | null;
    provenance_class: "ESTIMATED" | null;
    not_established_reason: string | null;
  };
  products: { ulsd: { sulfur_ppmw: number | null; value_basis: ValueBasis | null; not_established_reason: string | null } };
  battery_limits?: Record<string, string>;
  measured_in_demo: {
    hours_bundled: number;
    duplicate_pair_count: number;
    duplicate_hours_flagged: number;
    baseline_hours: number;
    post_freeze_growth_hours: number;
    tag_match_rate: number | null;
  };
}

export interface ChangeRequestPrefill {
  exercise_id: string;
  equipment_tag: string;
  equipment_description: string;
  area: string;
  sheet: string;
  frozen: boolean;
  twin_write_through: boolean;
  matched_request_count: number;
  matched_requests: { request_id: string; title: string }[];
  shared_envelopes: string[];
  shared_scaffolds: string[];
  shared_access: string[];
  shared_setup_hours_saved: null;
  setup_hours_assumption: number | null;
  is_critical_path?: boolean;
  ppc_lp_lpo_usd_per_day?: number | null;
  one_in_one_out_offsets?: {
    request_id: string;
    tag: string;
    title: string;
    area: string;
    ript_score: number;
    estimate_hours: number;
    estimate_cost_usd: number;
    rationale: string;
  }[];
  prefilled_title: string;
  prefilled_equipment_text: string;
  prefilled_reason: string;
  default_hours_delta: number | null;
  default_cost_delta_usd: number | null;
  default_source_group: string;
  default_driver: string;
}

export interface SideQuestionsMetrics {
  count: number;
  accuracy: number;
  precision: number;
  recall: number;
  f1: number;
  brier_score: number;
  false_positive_rate: number;
  false_negative_rate: number;
  tp: number;
  fp: number;
  tn: number;
  fn: number;
}

export interface SideQuestionsBreakdownItem {
  id: string;
  short_label: string;
  instructions: string;
  yes_prob: number;
  weight: number;
  contribution: number;
  answer: "yes" | "no";
}

export interface SideQuestionsTestTrace {
  id: string;
  category: string;
  label: number;
  title: string;
  state: string;
  direct_prob: number;
  direct_correct: boolean;
  side_questions_prob: number;
  side_questions_correct: boolean;
  flipped_to_correct: boolean;
  flipped_to_wrong: boolean;
  breakdown: SideQuestionsBreakdownItem[];
}

export interface SideQuestionsTaskSummary {
  name: string;
  description: string;
  positive_label: string;
  negative_label: string;
  base_question: {
    short_label: string;
    instructions: string;
    yes_criteria: string;
    no_criteria: string;
  };
  selected_side_questions: {
    id: string;
    short_label: string;
    instructions: string;
    yes_criteria: string;
    no_criteria: string;
  }[];
  combiner: {
    feature_ids: string[];
    weights: number[];
    bias: number;
    threshold: number;
    l2: number;
    use_logit: boolean;
  };
  avg_batched_latency_ms: number;
  questions_per_single_call: number;
  val_metrics: {
    direct: SideQuestionsMetrics;
    side_questions: SideQuestionsMetrics;
  };
  test_metrics: {
    direct: SideQuestionsMetrics;
    side_questions: SideQuestionsMetrics;
    flips_to_correct: number;
    flips_to_wrong: number;
  };
  test_examples: SideQuestionsTestTrace[];
}

export interface SideQuestionsSummaryResponse {
  available: boolean;
  version?: string;
  generated_at?: string;
  model_label?: string;
  live_ai_configured?: boolean;
  exercise_allow_external_ai?: boolean;
  benchmark_counts?: Record<string, { train: number; val: number; test: number; total: number }>;
  task_order?: ("match_gate" | "duplicate_pair" | "fit_to_frame_online")[];
  tasks: Record<string, SideQuestionsTaskSummary>;
}

export interface SideQuestionsEvalResponse {
  task_id: string;
  source: "live_ai_decision" | "recorded_test_trace" | "offline_heuristic_preview" | string;
  latency_ms: number;
  state: string;
  direct_prob: number;
  direct_label: string;
  side_questions_prob: number;
  side_questions_label: string;
  threshold: number;
  flipped: boolean;
  ground_truth: string | null;
  breakdown: SideQuestionsBreakdownItem[];
  live_access?: "available" | "sign_in" | "off";
  access_note?: string | null;
}

export interface ErpPurchaseOrder {
  po_number: string;
  item_code: string;
  item_name: string;
  item_group: string;
  unit_cost_usd: number | null;
  equipment_tag: string;
  supplier: string;
  warehouse: string;
  ordered_at_utc: string;
  promised_eta_utc: string;
  lead_time_weeks: number;
  is_long_lead: boolean;
  slips_past_tar_start: boolean | null;
  days_slack_to_tar_start: number | null;
  status: string;
  kitting_status: string;
  status_as_of_utc: string;
  feasibility_status: string;
}

export interface ErpSubstitution {
  substitution_id: string;
  po_number: string;
  item_code: string;
  equipment_tag: string;
  kind: string;
  proposed_material: string;
  engineering_review_required: boolean;
  metallurgy_signoff_status: string;
  routing_roles: string[];
  blocks_cold_eyes: boolean;
}

export interface ColdEyesGate {
  gate_id: string;
  gate_name: string;
  owner_role: string;
  owner_name: string;
  status: string;
  reason: string;
}

export interface WorkPackageRevision {
  revision_id: string;
  revision_number: number;
  issued_at_utc: string;
  issued_by: string;
  scope_fingerprint: string;
  status: string;
  stale?: boolean;
  revision_note: string;
  redlines: { redline_id: string; sheet: string; summary: string }[];
}

export interface ContractorReviewEntry {
  review_id: string;
  contractor_id: string;
  contractor_name: string;
  review_lane_role: string;
  entry_source?: string;
  submitted_by?: string;
  actor_role?: string;
  revision_id: string;
  action: string;
  note: string;
  recorded_at_utc: string;
}

export interface WorkPackageRecord {
  planning_basis: import("./decisionData").PlanningBasis | null;
  package_id: string;
  equipment_tag: string;
  equipment_class: string;
  area: string;
  sheet: string;
  title: string;
  standards: string[];
  required_item_codes: string[];
  missing_bom_item_codes: string[];
  current_revision: WorkPackageRevision | null;
  revision_history: WorkPackageRevision[];
  scope_edits: { edit_seq: number; edited_by: string; change_summary: string; recorded_at_utc: string }[];
  materials: ErpPurchaseOrder[];
  substitutions: ErpSubstitution[];
  cold_eyes_gates: ColdEyesGate[];
  eligible_contractors: { contractor_id: string; name: string; disciplines: string[]; allowed_actions: string[] }[];
  contractor_reviews: ContractorReviewEntry[];
}

export interface JobPacksResponse {
  unit_id: string;
  exercise_id: string;
  exercise_epoch: number;
  as_of_month: string;
  read_only_historical_replay: boolean;
  readiness_policy_note: string;
  erp_readiness: {
    erp_system: string;
    as_of_month: string;
    tar_start_utc: string | null;
    weeks_until_tar_start: number | null;
    live_source_status: string;
    envelope: { data_mode: string; provenance: string; source_system: string };
    summary: {
      po_count: number;
      long_lead_po_count: number;
      kitted_count: number;
      at_risk_slip_count: number | null;
      pending_technical_substitution_count: number;
    };
    purchase_orders: ErpPurchaseOrder[];
    substitutions: ErpSubstitution[];
  };
  packages: WorkPackageRecord[];
}

export interface DiscoveryCaseRecord {
  case_id: string;
  equipment_tag: string;
  area: string;
  shift_number: number;
  finding_summary: string;
  api_579_part: string;
  if_found_kit_code: string | null;
  estimated_additional_hours: number;
  estimated_additional_cost_usd: number;
  reported_by: string;
  reported_at_utc: string;
  status: string;
  required_signoff_roles: string[];
}

export interface DiscoveryRiskResponse {
  unit_id: string;
  exercise_id: string;
  exercise_epoch: number;
  as_of_month: string;
  valid_api_579_parts: string[];
  deterministic_base_scope: {
    scope_bucket: string;
    record_count: number;
    planned_hours: number;
    planned_cost_usd: number;
    basis: string;
  };
  historical_growth_buckets_2025: Record<
    string,
    { record_count: number; planned_hours: number; actual_hours: number; planned_cost_usd: number; actual_cost_usd: number }
  >;
  operating_basis: string;
  monte_carlo: null | {
    seed: number;
    trials: number;
    standards: string[];
    p10_hours: number;
    p50_hours: number;
    p80_hours: number;
    p90_hours: number;
    p10_cost_usd: number;
    p50_cost_usd: number;
    p80_cost_usd: number;
    p90_cost_usd: number;
    mean_hours: number;
    mean_cost_usd: number;
    s_curve_points: { percentile: number; discovery_hours: number; discovery_cost_usd: number }[];
  };
  if_found_kits: {
    kit_id: string;
    item_code: string;
    equipment_tags: string[];
    kit_name: string;
    supported_api_579_parts: string[];
    api_579_ffs_trigger: string;
    erp_status: string;
    kitting_status: string;
    warehouse: string;
    signoff_roles: string[];
  }[];
  model_predictions: {
    model_backend: "withheld";
    model_note: string;
    cutoff_status: "not_established";
    asset_predictions: [];
  };
  logged_discovery_cases: DiscoveryCaseRecord[];
}

export interface ShiftNetwork {
  id: string;
  tasks: {
    activity_id: string;
    assignments: { crew_id: string; rotation: "day" | "night"; trade: string; people: number }[];
  }[];
  links: { predecessor: string; successor: string; kind: "FS" | "SS"; lag: number; reason: string; required_person_shifts?: number }[];
  source_holds: { activity_id: string; prerequisite: string; reason: string }[];
  coverage_gaps: { day: number; trade: string; demand: number; cap: number; unfilled: number }[];
}

export interface ScheduleSimopsResponse {
  network?: ShiftNetwork | null;
  envelope: { data_mode: string };
  shift_reviews: import("./decisionData").ShiftReview[];
  window_start_utc: string | null;
  window_end_utc: string | null;
  shift_hours: number | null;
  permits: { activity_id: string; permit_id: string; permit_type: string; status: string; issuer_role: string }[];
  unit_id: string;
  as_of_month: string;
  schedule_available: boolean;
  availability_note?: string | null;
  baseline_id: string;
  data_date_utc: string | null;
  total_shifts: number;
  economics: {
    lp_daily_outage_margin_usd?: number;
    planned_duration_days?: number;
    planned_total_lpo_usd?: number;
    source_artifact?: string;
  };
  craft_daily_caps: Record<string, number>;
  summary: {
    activity_count: number;
    critical_activity_count: number;
    slipped_activity_count: number;
    permit_count: number;
    simops_clash_count: number;
    craft_cap_exceedance_days: number;
    peak_shift_headcount: number;
  };
  activities: {
    activity_id: string;
    equipment_tags: string[];
    name: string;
    area: string;
    primary_craft: string;
    baseline_start_shift: number;
    baseline_finish_shift: number;
    current_start_shift: number;
    current_finish_shift: number;
    scheduled_shifts: number[];
    slip_shifts: number;
    is_critical: boolean;
    total_float_hours: number;
    headcount_per_shift: number;
  }[];
  shift_loading: { shift: number; total_headcount: number; by_craft: Record<string, number> }[];
  craft_cap_exceedances: {
    day: number;
    shifts: number[];
    craft: string;
    scheduled_headcount: number;
    epg_daily_cap: number;
    excess_headcount: number;
  }[];
  simops_clashes: {
    clash_id: string;
    severity: string;
    area: string;
    overlap_start_shift: number;
    overlap_end_shift: number;
    involved_ids: string[];
    advisory_label: string;
    required_authority_roles: string[];
    reason: string;
  }[];
}

export interface CutLineOptimizeResponse {
  unit_id: string;
  as_of_month: string;
  schedule_available: boolean;
  max_direct_budget_usd: number;
  max_duration_days: number;
  budget_feasible: boolean;
  duration_feasible: boolean;
  craft_feasible: boolean;
  all_constraints_feasible: boolean;
  budget_shortfall_usd: number;
  constraint_violations: string[];
  lp_daily_outage_margin_usd: number | null;
  labor_rate_usd_per_hour?: number;
  projected_duration_days: number | null;
  projected_lpo_usd: number | null;
  lpo_delta_vs_baseline_usd: number | null;
  selected_total_direct_cost_usd: number;
  critical_path_protected: boolean;
  objective_score: number;
  selected_count: number;
  deferred_count: number;
}

export interface ShadowScopeResponse {
  unit_id: string;
  as_of_month: string;
  advisory_note: string;
  summary: {
    shadow_wo_count: number;
    total_shadow_hours: number;
    total_shadow_cost_usd: number;
  };
  shadow_work_orders: {
    erp_wo_id: string;
    equipment_tag: string;
    origin_channel: string;
    title: string;
    planned_window: string;
    estimated_hours: number;
    estimated_cost_usd: number;
    material_reserved_code: string | null;
    routing_roles: string[];
  }[];
}

export interface HandbackRecord {
  envelope_id: string;
  envelope_name: string;
  equipment_tags: string[];
  boundary_valve_count: number;
  revision: number;
  mechanical_completion_verified: boolean;
  punchlist_category_a_closed: boolean;
  blinds_removed_verified: boolean;
  moc_closures_verified: boolean;
  pssr_status: string;
  pssr_label: string;
  designated_operations_authority: string;
  operations_acceptance_signed_by: string | null;
  operations_acceptance_signer_user_id: string | null;
  operations_acceptance_signer_role: string | null;
  operations_acceptance_signed_at_utc: string | null;
  last_updated_by: string | null;
}

export interface HandbackListResponse {
  unit_id: string;
  exercise_id: string;
  exercise_epoch: number;
  safety_boundary_note: string;
  summary: {
    envelope_count: number;
    evidence_assembled_count: number;
    operations_accepted_count: number;
  };
  records: HandbackRecord[];
}

export interface LifecycleLedgersResponse {
  unit_id: string;
  as_of_month: string;
  bow_wave_cycles: {
    cycle_id: string;
    cycle_year: number;
    status: string;
    planned_hours: number;
    actual_or_forecast_hours: number | null;
    planned_cost_usd: number;
    actual_or_forecast_cost_usd: number | null;
    notes: string;
  }[];
  iso14224_calibration: {
    requirement_ref: string;
    source_cycle: string;
    total_records: number;
    by_scope_bucket: Record<
      string,
      { record_count: number; planned_hours: number; actual_hours: number; hours_variance_pct: number; cost_variance_pct: number }
    >;
    by_failure_mode: Record<
      string,
      { record_count: number; planned_hours: number; actual_hours: number; hours_variance_pct: number }
    >;
  };
  rbws_repeat_no_defect_candidates: {
    equipment_tag: string;
    equipment_class: string;
    iso14224_failure_mode: string;
    prior_2025_actual_hours: number;
    prior_2025_actual_cost_usd: number;
    telemetry_evidence_status: string;
    value_basis: ValueBasis | null;
    iow_excursion_hours_as_of: number | null;
    nii_eligible_as_of: boolean;
    rbws_recommendation: string;
  }[];
  margin_usd_per_day: number | null;
  value_claims: {
    claim_id: string;
    stage: string;
    source_id: string;
    approved_usd: number | null;
    realized_usd: number | null;
    valuation_basis: string;
    review_status: string;
    provenance: string;
    title: string;
    basis_description: string;
    estimated_value_usd: number | null;
    finance_controller: string;
  }[];
  epm_governance_note: string;
}
