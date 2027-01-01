import { useRead } from "./decisionData";
import { scopeTag, usePlannerLocation } from "./plannerLocation";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { TOKEN_KEY, ACT_AS_OPTIONS, ACT_AS_STORAGE_KEY, getSavedActAs, setSavedActAs, twinApi } from "./api";
import { BaselineKpisView } from "./components/BaselineKpisView";
import { ClustersCutLineView } from "./components/ClustersCutLineView";
import { DebriefView } from "./components/DebriefView";
import { ExploreBar, ExploreDrawer } from "./components/ExploreBar";
import type { AskInitialQuestion, AskTwinView } from "./components/PlanningAnswer";
import { MappingTraceView } from "./components/MappingTraceView";
import { MatchingLabView } from "./components/MatchingLabView";
import { MatchReviewView } from "./components/MatchReviewView";
import { PidViewer } from "./components/PidViewer";
import { PlotPlanView } from "./components/PlotPlanView";
import { RaiseChangeRequestModal } from "./components/RaiseChangeRequestModal";
import { SupportingDocsDrawer } from "./components/SupportingDocsDrawer";
import { TwinGuideModal } from "./components/TwinGuideModal";
import { useSuiteTheme } from "./theme";

const GraphPanel = React.lazy(() =>
  import("./components/GraphPanel").then((m) => ({ default: m.GraphPanel })),
);
const TelemetryEngineeringView = React.lazy(() =>
  import("./components/TelemetryEngineeringView").then((m) => ({ default: m.TelemetryEngineeringView })),
);
const JobPacksRiskView = React.lazy(() =>
  import("./components/JobPacksRiskView").then((m) => ({ default: m.JobPacksRiskView })),
);
const ExecutionLedgersView = React.lazy(() =>
  import("./components/ExecutionLedgersView").then((m) => ({ default: m.ExecutionLedgersView })),
);
import type { NamedQueryId } from "./relateQueries";
import type {
  AuthMember,
  ClustersPayload,
  CutLineRunRecord,
  ExerciseSummary,
  ExploreFollowUp,
  ExploreResponse,
  MatchingSummary,
  PlotLayer,
  ScopeItem,
  TwinView,
} from "./types";


const DEMO_ACCOUNTS = [
  { email: "j.planner@demo.local", label: "J. Planner (Planner)" },
  { email: "ta.manager@demo.local", label: "M. Turnaround (TAR Manager)" },
  { email: "facilitator@demo.local", label: "A. Lead (TAR Lead / Admin)" },
];

const VIEW_TIPS: Record<TwinView, string> = {
  plot: "Click any Unit 5A equipment item to view its active scope, switch map layers, or jump straight to its P&ID sheet, graph, or supporting documents.",
  pid: "Pan and zoom across the five Unit 5A P&ID sheets. Click an equipment item or isolation envelope to highlight its boundary valves.",
  graph: "Explore how work requests link to equipment, P&ID sheets, valves, and envelopes. Click any node to read its properties and open the source record.",
  telemetry: "Inspect T-12 to T-0 Unit 5A operating trends against API RP 584 IOW limits, review HOIS-RP-103 NII nominations, verify candidate isolation envelopes, and screen deferrals or OSHA 1910.119(l) MOC triggers.",
  jobpacks: "Track versioned work package revisions, ERPNext long-lead materials, four independent role-owned Cold Eyes gates, contractor constructability reviews, and AACE RP 112R-20 Monte Carlo discovery risk.",
  execution: "Inspect Primavera P6 baseline versus current shifts, 4D SIMOPS and radiography clashes, PPC LP cut-line economics, ERP shadow-scope alerts, PSSR handback evidence, and multi-cycle EPM ledgers.",
  trace: "Follow all seven steps that turn one free-text work request into a verified equipment tag and plant location.",
  review: "Confirm or override AI proposals and unmatched items here. Reaching 95% accepted matches passes the freeze readiness gate.",
  lab: "Compare deterministic code rules against AI proposals across all 200 work requests, and test batched SideQuestions triage below.",
  clusters: "Review duplicate jobs across teams, confirm shared blind, scaffold, and crane bundles, and slide the cut line to test budget options.",
  kpis: "Track the frozen baseline, check the 95% tag-match gate, monitor post-freeze scope growth, and raise change requests.",
  debrief: "Review exercise outcomes: match rate over time, bundled vs missed shared costs, saved cut lines, and post-freeze growth.",
};

// Shared plant geometry and labels are independent of the exercise and role.
async function loadPlant() {
  const [mode, plotPlan, equipment, activeTags, sheets, envelopes, exploreSuggestions] = await Promise.all([
    twinApi.authMode(), twinApi.plotPlan(), twinApi.equipment(), twinApi.activeTags(),
    twinApi.sheets(), twinApi.envelopes(), twinApi.exploreSuggestions(),
  ]);
  return { mode, plotPlan, equipment, activeTags, sheets, envelopes, exploreSuggestions };
}

export default function App() {
  const routing = usePlannerLocation();
  const plant = useRead("unit5a", loadPlant);
  if (plant.error) return <main className="notice err" role="alert">
    {plant.error} <button className="btn-subtle" onClick={plant.retry}>Try again</button>
  </main>;
  if (!plant.data) return <main className="plan-loading" role="status">Loading Unit 5A…</main>;
  return <Exercise key={routing.location.exercise} {...routing} plant={plant.data} />;
}

type ExerciseProps = ReturnType<typeof usePlannerLocation> & { plant: Awaited<ReturnType<typeof loadPlant>> };

// A new identity must not inherit any scope, pending reply, form or graph from the last one.
// Preserve navigation and the open tools menu while a planner finishes signing in.
function Exercise(props: ExerciseProps) {
  const [session, setSession] = useState(0);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [raiseModalTag, setRaiseModalTag] = useState<string | null>(null);
  const restart = useCallback(() => setSession((n) => n + 1), []);
  useEffect(() => {
    const changed = (event: StorageEvent) => {
      if (event.key === ACT_AS_STORAGE_KEY || event.key === null) restart();
    };
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }, [restart]);
  return <Workspace key={session} {...props} restart={restart}
    toolsOpen={toolsOpen} setToolsOpen={setToolsOpen}
    raiseModalTag={raiseModalTag} setRaiseModalTag={setRaiseModalTag} />;
}

type WorkspaceProps = ExerciseProps & {
  restart: () => void;
  toolsOpen: boolean;
  setToolsOpen: (open: boolean) => void;
  raiseModalTag: string | null;
  setRaiseModalTag: (tag: string | null) => void;
};

const ASK_TWIN_VIEWS = new Set<TwinView>(["plot", "clusters", "pid", "graph"]);

function Workspace({ location, navigate, plant, restart, toolsOpen, setToolsOpen,
  raiseModalTag, setRaiseModalTag }: WorkspaceProps) {
  const { mode, plotPlan, equipment, activeTags, sheets, envelopes, exploreSuggestions } = plant;
  const authMode = mode.auth_mode;
  const [ready, setReady] = useState(false);
  const [authRefreshing, setAuthRefreshing] = useState(false);
  const [askLaunch, setAskLaunch] = useState<AskInitialQuestion | null>(null);
  const askNonceRef = useRef(0);
  const consumeAskLaunch = useCallback((nonce: number) => {
    setAskLaunch((prev) => (prev?.nonce === nonce ? null : prev));
  }, []);
  useEffect(() => {
    if (askLaunch && (!location.ask || askLaunch.view !== location.view)) {
      setAskLaunch(null);
    }
  }, [askLaunch, location.ask, location.view]);
  const [theme, toggleTheme] = useSuiteTheme();
  const [exercises, setExercises] = useState<ExerciseSummary[]>([]);
  const { exercise: exerciseId, tag: selectedTag, request: selectedRequestId, sheet: activeSheet,
          layer: plotLayer, view, month: asOfMonth } = location;
  const setExerciseId = (exercise: string, replace = false) => navigate({
    exercise, view: "plot", request: "", cuts: null, scenario: "hold", panel: "scope",
  }, replace);
  const setView = (view: TwinView) => navigate({ view });
  const setPlotLayer = (layer: PlotLayer) => navigate({ layer });
  const setAsOfMonth = (month: string) => navigate({ month });
  const setActiveSheet = (sheet: string) => navigate({ sheet });
  const [scopeItems, setScopeItems] = useState<ScopeItem[]>([]);
  const [matchingSummary, setMatchingSummary] = useState<MatchingSummary | null>(null);
  const [reviewQueue, setReviewQueue] = useState<ScopeItem[]>([]);
  const [clusters, setClusters] = useState<ClustersPayload | null>(null);
  const [savedCutLineRuns, setSavedCutLineRuns] = useState<CutLineRunRecord[]>([]);
  const [reportRevision, refreshReports] = useState(0);
  const [budgetUsd, setBudgetUsd] = useState<number>(22_000_000);
  const [budgetMode, setBudgetMode] = useState<"usd" | "hours">("usd");
  const [hoursTarget, setHoursTarget] = useState<number>(45_000);
  const [forceIncludeIds, setForceIncludeIds] = useState<string[]>([]);
  const [forceExcludeIds, setForceExcludeIds] = useState<string[]>([]);

  // Shared cross-view selection and highlights
  const [highlightedTags, setHighlightedTags] = useState<string[]>([]);
  const [activeEnvelopeId, setActiveEnvelopeId] = useState<string | null>("ENV-510-02");
  const [docsOpen, setDocsOpen] = useState<boolean>(false);
  const [docsInitTag, setDocsInitTag] = useState<string>("");
  const [docsInitReqId, setDocsInitReqId] = useState<string>("");
  const [docsInitDocId, setDocsInitDocId] = useState<string>("");
  const [graphMode, setGraphMode] = useState<NamedQueryId>("equipment_neighborhood");
  const [graphOrigin, setGraphOrigin] = useState<string>("graph");
  const [adhocCypher, setAdhocCypher] = useState<{
    question: string;
    cypher: string;
    source: "external_ai" | "local_deterministic" | null;
    cached: boolean;
    fallbackNote: string | null;
    nonce: number;
  } | null>(null);

  // Native natural-language Explore bar state
  const [exploreQuery, setExploreQuery] = useState<string>("");
  const [exploreResult, setExploreResult] = useState<ExploreResponse | null>(null);
  const [exploreCollapsed, setExploreCollapsed] = useState<boolean>(false);
  const [exploreStartersOpen, setExploreStartersOpen] = useState<boolean>(false);
  const queryController = useRef<AbortController | null>(null);
  const [pendingQuery, setPendingQuery] = useState<"explore" | "graph" | null>(null);
  const adhocLoading = pendingQuery === "graph";
  const [exploreError, setExploreError] = useState<string | null>(null);
  const [adhocError, setAdhocError] = useState<string | null>(null);

  // Auth & sync state
  const [token] = useState(() => window.sessionStorage.getItem(TOKEN_KEY));
  const [authMember, setAuthMember] = useState<AuthMember | null>(null);
  const [actAsValue] = useState(getSavedActAs);
  const [guideOpen, setGuideOpen] = useState<boolean>(false);
  const [showTips, setShowTips] = useState<boolean>(false);
  const [loginModalOpen, setLoginModalOpen] = useState<boolean>(false);
  const [loginEmail, setLoginEmail] = useState<string>("j.planner@demo.local");
  const [loginPassword, setLoginPassword] = useState<string>("demo-pass-2028");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState<boolean>(false);
  const [bootError, setBootError] = useState<string | null>(null);

  function setSelectedRequestId(request: string) {
    const item = scopeItems.find((r) => r.request_id === request);
    const tag = item && scopeTag(item);
    navigate({ request, ...(tag ? { tag } : {}) });
  }

  function setSelectedTag(tag: string) {
    if (tag === selectedTag) return;
    const matches = scopeItems.filter((r) => r.active && scopeTag(r) === tag);
    const focus = matches.find((r) => r.request_id === "WR-5A-0147" || r.request_id === "WR-5A-0171");
    navigate({ tag, request: (focus ?? matches[0])?.request_id ?? "" });
  }

  // Old links contain just a request. Resolve its asset from the loaded exercise.
  useEffect(() => {
    const item = scopeItems.find((r) => r.request_id === selectedRequestId);
    const tag = item && scopeTag(item);
    if (tag && tag !== selectedTag) navigate({ tag }, true);
  }, [scopeItems, selectedRequestId, selectedTag, navigate]);

  // Keep the operating date independent of the write-capable exercise sync.
  const sessionKey = JSON.stringify([authMember?.user_id, authMember?.effective_role, authMember?.is_admin, actAsValue]);
  const exerciseKey = JSON.stringify([exerciseId, sessionKey]);
  const needsMember = Boolean(mode.requires_membership && !authMember);
  const settled = ready && !authRefreshing;
  const canRead = settled && !needsMember && !bootError;
  // The KPI header offers sign-in to a guest who wants to raise a change request.
  const showGuestKpis = settled && !bootError && needsMember && view === "kpis";
  const visibleView = canRead || showGuestKpis ? view : null;
  const baseline = useRead(canRead ? JSON.stringify([exerciseKey, reportRevision]) : null,
    (signal) => twinApi.baseline(exerciseId, signal), scopeItems);
  const reportKey = canRead ? JSON.stringify([exerciseKey, asOfMonth, reportRevision]) : null;
  const reports = useRead(reportKey, async (signal) => {
    const [kpis, value] = await Promise.all([
      twinApi.kpis(exerciseId, asOfMonth, signal),
      twinApi.valuePanel(exerciseId, asOfMonth, signal),
    ]);
    if (value.as_of_month !== asOfMonth || kpis.as_of_month !== asOfMonth ||
        value.exercise_id !== exerciseId || kpis.exercise_id !== exerciseId) {
      throw new Error("The response does not match this exercise and month.");
    }
    return { kpis, value };
  }, scopeItems);
  const kpis = reports.data?.kpis ?? null;
  const debrief = useRead(view === "debrief" ? reportKey : null,
    (signal) => twinApi.debrief(exerciseId, asOfMonth, signal), scopeItems);

  const cutOptions = { month: asOfMonth, budgetMode, hoursTarget, forceIncludeIds, forceExcludeIds };
  const cutPreview = useRead(
    reportKey && JSON.stringify([reportKey, budgetUsd, cutOptions]),
    (signal) => twinApi.evaluateCutLine(budgetUsd, exerciseId, undefined, undefined, { ...cutOptions, signal }),
    scopeItems,
  );
  const cutLine = cutPreview.data?.as_of_month === asOfMonth ? cutPreview.data : null;

  const refreshScopeData = useCallback(
    async (targetExerciseId: string, existingItems?: ScopeItem[]) => {
      const [items, summary, queue, cl, runs] = await Promise.all([
        existingItems ?? twinApi.scopeItems(targetExerciseId),
        twinApi.matchingSummary(targetExerciseId),
        twinApi.reviewQueue(targetExerciseId),
        twinApi.clusters(targetExerciseId),
        twinApi.cutLineRuns(targetExerciseId),
      ]);
      setScopeItems(items);
      setMatchingSummary(summary);
      setReviewQueue(queue);
      setClusters(cl);
      setSavedCutLineRuns(runs);
      refreshReports((n) => n + 1);
    },
    []
  );

  const mounted = useRef(false);
  // Wait for the real access mode and current snapshot before asking for evidence.
  useEffect(() => {
    let cancelled = false;
    mounted.current = true;
    setBootError(null);
    (async () => {
      try {
        // A deleted event cannot answer auth/me. Keep the event selector available
        // even when the current identity cannot open the selected exercise.
        const list = await twinApi.exercises().catch(() => [] as ExerciseSummary[]);
        if (cancelled) return;
        setExercises(list);
        const exercise = list.find((e) => e.id === exerciseId);
        if (list.length && !exercise) {
          setExerciseId(list[0].id, true);
          return;
        }
        const member = authMode === "exe" || mode.demo_open_access || token
          ? await twinApi.authMe(authMode === "exe" ? null : token, exerciseId)
          : null;
        if (cancelled) return;
        setAuthMember(member);
        if (mode.requires_membership && !member) return;

        const items = await twinApi.scopeItems(exerciseId);
        if (cancelled) return;
        const needsSync = !items.length || (exercise?.allow_external_ai &&
          items.some((it) => it.match_status === "needs_review" && !it.matched_with_ai));
        if (needsSync) {
          try {
            await twinApi.sync(exerciseId, true, token, exercise?.epoch);
          } catch {
            // Read-only visitors cannot trigger sync on a planning exercise.
          }
        }
        if (!cancelled) await refreshScopeData(exerciseId, needsSync ? undefined : items);
      } catch (err) {
        if (!cancelled) setBootError(err instanceof Error ? err.message : String(err));
      } finally {
        if (!cancelled) {
          setReady(true);
          setAuthRefreshing(false);
        }
      }
    })();

    return () => {
      cancelled = true;
      mounted.current = false;
      queryController.current?.abort();
    };
  }, [exerciseId, authMode, mode.demo_open_access, mode.requires_membership, refreshScopeData, token, actAsValue]);

  const handleSaveCutLineOption = async (saveName: string) => {
    await twinApi.evaluateCutLine(budgetUsd, exerciseId, saveName, token, cutOptions);
    setSavedCutLineRuns(await twinApi.cutLineRuns(exerciseId));
    refreshReports((n) => n + 1);
  };

  const handleSyncNow = async () => {
    setSyncing(true);
    setBootError(null);
    try {
      const activeEx = exercises.find((e) => e.id === exerciseId);
      await twinApi.sync(exerciseId, true, token, activeEx?.epoch);
      const exList = await twinApi.exercises().catch(() => exercises);
      setExercises(exList);
      await refreshScopeData(exerciseId);
    } catch (err) {
      setBootError(err instanceof Error ? err.message : String(err));
    } finally {
      setSyncing(false);
    }
  };

  const performLogin = async (email: string, password: string) => {
    setLoginError(null);
    // Stop edits immediately. A successful login reloads the form for the new member.
    setAuthRefreshing(true);
    try {
      const res = await twinApi.authLogin(email, password);
      await twinApi.authMe(res.access_token, exerciseId);
      if (!mounted.current) return;
      window.sessionStorage.setItem(TOKEN_KEY, res.access_token);
      restart();
    } catch (error) {
      setAuthRefreshing(false);
      throw error;
    }
  };

  const handleQuickPlannerLogin = async () => {
    try {
      await performLogin("j.planner@demo.local", "demo-pass-2028");
    } catch (err) {
      setLoginError(err instanceof Error ? err.message : String(err));
      setLoginModalOpen(true);
    }
  };

  const handleSignOut = () => {
    window.sessionStorage.removeItem(TOKEN_KEY);
    setRaiseModalTag(null);
    restart();
  };

  // Both query forms can navigate the shared workspace. Only the latest
  // request from this session may select equipment or open a different view.
  function clearExploration() {
    queryController.current?.abort();
    setPendingQuery(null);
    setExploreResult(null);
    setExploreCollapsed(false);
    setExploreError(null);
    setAdhocError(null);
    setAdhocCypher(null);
    setHighlightedTags([]);
  }

  function beginQuery(kind: "explore" | "graph") {
    clearExploration();
    queryController.current = new AbortController();
    setPendingQuery(kind);
    return queryController.current.signal;
  }

  const handleExploreSubmit = async (q: string) => {
    const signal = beginQuery("explore");
    try {
      const exAi = Boolean(exercises.find((e) => e.id === exerciseId)?.allow_external_ai);
      const res = await twinApi.exploreQuery(q, exerciseId, exAi, signal);
      if (signal.aborted) return;
      setExploreResult(res);
      setExploreCollapsed(false);

      // Drive the live workspace directly from structured highlight directives
      const hl = res.highlight;
      if (hl.equipment_tags && hl.equipment_tags.length > 0) {
        setHighlightedTags(hl.equipment_tags);
        setSelectedTag(hl.equipment_tags[0]);
      } else {
        setHighlightedTags([]);
      }
      if (hl.envelope_id) setActiveEnvelopeId(hl.envelope_id);
      if (hl.sheet_no) setActiveSheet(hl.sheet_no);
      if (hl.layer) setPlotLayer(hl.layer);
      if (typeof hl.budget_usd === "number") {
        setBudgetUsd(hl.budget_usd);
      }
      if (hl.view && (["plot", "pid", "graph", "trace", "review", "lab", "clusters", "kpis"] as string[]).includes(hl.view)) {
        if (hl.view === "graph") setGraphOrigin("explore");
        setView(hl.view as TwinView);
      }
    } catch (err) {
      if (!signal.aborted) setExploreError(err instanceof Error ? err.message : String(err));
    } finally {
      if (!signal.aborted) setPendingQuery(null);
    }
  };

  const handleAdhocAiExplore = async (q: string, fromExploreBar = true) => {
    const signal = beginQuery("graph");
    try {
      const activeEx = exercises.find((e) => e.id === exerciseId);
      const exAi = activeEx ? Boolean(activeEx.allow_external_ai) : true;
      const res = await twinApi.adhocCypher(q, exerciseId, exAi, true, signal);
      if (signal.aborted) return;
      if (!res.validated || !res.cypher) {
        const msg = res.rejected_reason ?? "Could not generate a validated read-only Cypher query for that question.";
        setAdhocError(msg);
        if (fromExploreBar) setExploreError(msg);
        return;
      }
      setAdhocCypher({
        question: q,
        cypher: res.cypher,
        source: res.source ?? null,
        cached: Boolean(res.cached),
        fallbackNote: res.fallback_note ?? null,
        nonce: Date.now(),
      });
      setGraphOrigin("explore");
      setView("graph");
    } catch (err) {
      if (signal.aborted) return;
      const msg = err instanceof Error ? err.message : String(err);
      setAdhocError(msg);
      if (fromExploreBar) setExploreError(msg);
    } finally {
      if (!signal.aborted) setPendingQuery(null);
    }
  };

  const handleExploreFollowUp = (fu: ExploreFollowUp) => {
    if (fu.query) {
      setExploreQuery(fu.query);
      void handleExploreSubmit(fu.query);
      return;
    }
    if (fu.sheet_no) setActiveSheet(fu.sheet_no);
    if (fu.envelope_id) {
      setActiveEnvelopeId(fu.envelope_id);
      setGraphMode("envelope_subgraph");
    }
    if (fu.equipment_tags && fu.equipment_tags.length > 0) {
      setHighlightedTags(fu.equipment_tags);
      setSelectedTag(fu.equipment_tags[0]);
      if (fu.view === "graph") setGraphMode("equipment_neighborhood");
    }
    if (fu.layer) setPlotLayer(fu.layer);
    if (fu.view) setView(fu.view);
    setExploreCollapsed(true);
  };

  const handleExploreRowSelect = (row: Record<string, unknown>) => {
    const kind = String(row.kind ?? "");
    if (kind === "equipment") {
      const tag = String(row.id ?? "");
      if (tag) {
        setSelectedTag(tag);
        setHighlightedTags([tag]);
        setView("plot");
      }
    } else if (kind === "work_request" || kind === "review_item") {
      const rid = String(row.id ?? "");
      if (rid) {
        setSelectedRequestId(rid);
        setView(kind === "review_item" ? "review" : "trace");
      }
    } else if (kind === "duplicate") {
      const tag = String(row.equipment_tag ?? "");
      if (tag) {
        setSelectedTag(tag);
        setHighlightedTags([tag]);
        setPlotLayer("clusters");
        setView("plot");
      }
    } else if (kind === "cluster" && Array.isArray(row.equipment_tags)) {
      const tags = row.equipment_tags.map(String);
      setHighlightedTags(tags);
      if (tags[0]) setSelectedTag(tags[0]);
      setPlotLayer("clusters");
      setView("plot");
    }
  };

  const handleDecideReview = async (
    requestId: string,
    payload: { action: "accept" | "reject" | "pick_another"; tag?: string; reason?: string }
  ) => {
    const activeEx = exercises.find((e) => e.id === exerciseId);
    await twinApi.decideReview(requestId, payload, token, exerciseId, activeEx?.epoch);
    await refreshScopeData(exerciseId);
  };

  const navGroups: { title: string; items: { id: TwinView; label: string; badge?: number }[] }[] = [
    {
      title: "Plant",
      items: [
        { id: "plot", label: "Plot plan" },
        { id: "pid", label: "P&ID" },
        { id: "graph", label: "Graph" },
        { id: "telemetry", label: "OT & Engineering" },
        { id: "jobpacks", label: "Job Packs & Risk" },
        { id: "execution", label: "Execution & Ledgers" },
      ],
    },
    {
      title: "Scope",
      items: [
        { id: "review", label: "Review", badge: reviewQueue.length > 0 ? reviewQueue.length : undefined },
        { id: "trace", label: "Trace" },
        { id: "lab", label: "Matching lab" },
      ],
    },
    {
      title: "Freeze",
      items: [
        { id: "clusters", label: "Clusters & cut line" },
        { id: "kpis", label: "Baseline & KPIs" },
        { id: "debrief", label: "Freeze audit" },
      ],
    },
  ];

  const activeExMeta = exercises.find((e) => e.id === exerciseId);
  const lastSyncShort = kpis?.last_synced_at
    ? new Date(kpis.last_synced_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : null;

  return (
    <div className="twin-shell" data-tools={toolsOpen}>
      <a className="skip-link" href="#twin-main">
        Skip to workspace
      </a>

      <aside className="twin-rail" aria-label="Unit 5A Digital Twin navigation">
        <div className="rail-head">
          <a className="brand-home" href="/" title="Back to Unit 5A overview">
            <svg
              className="brand-mark"
              width="22"
              height="22"
              viewBox="0 0 20 20"
              fill="none"
              aria-hidden="true"
            >
              <rect x="2.5" y="4" width="5.5" height="12" rx="2.75" stroke="#ff4a1f" strokeWidth="1.7" />
              <rect x="12" y="2.5" width="5.5" height="15" rx="2.75" stroke="#ff4a1f" strokeWidth="1.7" />
              <line x1="8" y1="10" x2="12" y2="10" stroke="currentColor" strokeWidth="1.5" />
            </svg>
            <span className="brand-wordmark">Unit 5A Twin</span>
          </a>
        </div>

        <div className="rail-exercise">
          {exercises.length > 0 ? (
            <select
              aria-label="Active TAR event"
              disabled={authRefreshing}
              className="exercise-select rail-select"
              value={exerciseId}
              onChange={(e) => {
                setExerciseId(e.target.value);
              }}
            >
              {exercises.map((ex) => (
                <option key={ex.id} value={ex.id}>
                  {ex.id === "EX-DEMO" ? "TAR-5A-2028" : ex.name || ex.id}
                </option>
              ))}
            </select>
          ) : (
            <span className="brand-sub">{activeExMeta?.id ?? exerciseId}</span>
          )}
        </div>

        <button type="button" className="tool-switch" aria-expanded={toolsOpen} aria-controls="auxiliary twin-tools"
          onClick={() => setToolsOpen(!toolsOpen)}>Tools {toolsOpen ? "−" : "+"}</button>

        <nav className="rail-nav" role="tablist" aria-label="Digital twin views">
          {navGroups.map((grp) => (
            <div key={grp.title} className="rail-group">
              <div className="rail-group-title">{grp.title}</div>
              {grp.items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  className="rail-tab"
                  aria-selected={view === item.id}
                  onClick={() => {
                    setView(item.id);
                    if (exploreResult) setExploreCollapsed(true);
                  }}
                >
                  <span>{item.label}</span>
                  {item.badge !== undefined && (
                    <>
                      {" "}
                      <span className="rail-badge">
                        {item.badge}
                        <span className="sr-only"> pending</span>
                      </span>
                    </>
                  )}
                </button>
              ))}
            </div>
          ))}
        </nav>

        <div className="rail-footer" id="auxiliary">
          <button
            type="button"
            className="rail-util-btn"
            disabled={!canRead}
            onClick={() => {
              setDocsInitTag("");
              setDocsInitReqId("");
              setDocsOpen(true);
            }}
          >
            Documents
          </button>
          <button
            type="button"
            className="rail-util-btn"
            onClick={() => setGuideOpen(true)}
          >
            Guide
          </button>
          <a className="rail-util-link" href={`/impactweb/?exercise=${encodeURIComponent(exerciseId)}`}>
            IMPACT Web ↗
          </a>
        </div>
      </aside>

      <div className="twin-stage">
        <header className="twin-topbar" id="twin-tools">
          <div className="twin-topbar-left" id="explore-head">
            {canRead && <ExploreBar
              query={exploreQuery}
              onQueryChange={setExploreQuery}
              onSubmit={handleExploreSubmit}
              onAdhocAiSubmit={(q) => {
                if (ASK_TWIN_VIEWS.has(view)) {
                  clearExploration();
                  setAskLaunch({ text: q, nonce: ++askNonceRef.current, view: view as AskTwinView });
                  navigate({ ask: true }, true);
                  return;
                }
                void handleAdhocAiExplore(q);
              }}
              adhocAiLabel={ASK_TWIN_VIEWS.has(view) ? "Ask this page" : "Query graph"}
              adhocAiTitle={
                ASK_TWIN_VIEWS.has(view)
                  ? "Ask this page locally inside Ask the Twin (no external AI call)"
                  : "Jump to Plant graph and translate English into read-only Cypher for the browser Relate WASM graph"
              }
              adhocLoading={ASK_TWIN_VIEWS.has(view) ? false : adhocLoading}
              loading={pendingQuery === "explore"}
              hasSuggestions={exploreSuggestions.length > 0}
              startersOpen={exploreStartersOpen}
              onToggleStarters={() => setExploreStartersOpen((v) => !v)}
              onCloseStarters={() => setExploreStartersOpen(false)}
              hasResult={Boolean(exploreResult)}
              onClear={clearExploration}
            />}
          </div>

          <div className="header-actions">
            <a className="header-link home-nav-btn" href="/">
              Home
            </a>
            <button
              type="button"
              className="btn-subtle theme-toggle-btn"
              onClick={toggleTheme}
              aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
              title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
            >
              {theme === "dark" ? "Light mode" : "Dark mode"}
            </button>
            {lastSyncShort && (
              <span className="sync-stamp" title={`Last synced at ${kpis?.last_synced_at}`}>
                Synced {lastSyncShort}
              </span>
            )}
            <button type="button" className="btn-subtle" onClick={handleSyncNow} disabled={syncing || !canRead}>
              {syncing ? "Syncing..." : "Sync now"}
            </button>
            {authMember?.is_admin && (
              <select
                aria-label="Acting as role"
                disabled={authRefreshing}
                className="exercise-select"
                value={actAsValue}
                onChange={(e) => {
                  setSavedActAs(e.target.value);
                  restart();
                }}
                title="TAR Lead (Admin) can perform all actions or preview any turnaround role"
              >
                {ACT_AS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    Acting as: {opt.label}
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              className={`btn-subtle ${showTips ? "is-active-toggle" : ""}`}
              aria-pressed={showTips}
              onClick={() => setShowTips((v) => !v)}
              title="Toggle contextual screen guidance"
            >
              ? Tip
            </button>
            {authMember ? (
              <button type="button" className="btn-subtle" onClick={authMode === "local" ? handleSignOut : undefined}>
                {authMember.full_name}
              </button>
            ) : authMode === "local" && token && settled ? (
              <button type="button" className="btn-subtle" onClick={handleSignOut}>Sign out</button>
            ) : authMode === "local" ? (
              <button type="button" className="btn-subtle" onClick={() => setLoginModalOpen(true)}>
                Sign in
              </button>
            ) : null}
          </div>
        </header>

        {canRead && <ExploreDrawer
          suggestions={exploreSuggestions}
          startersOpen={exploreStartersOpen}
          onCloseStarters={() => setExploreStartersOpen(false)}
          onPickSuggestion={(q) => {
            setExploreQuery(q);
            void handleExploreSubmit(q);
          }}
          result={exploreResult}
          collapsed={exploreCollapsed}
          onToggleCollapsed={() => setExploreCollapsed((c) => !c)}
          error={exploreError}
          onClear={clearExploration}
          onFollowUp={handleExploreFollowUp}
          onSelectRow={(row) => {
            handleExploreRowSelect(row);
            setExploreCollapsed(true);
          }}
        />}

        <main className="twin-main" id="twin-main" tabIndex={-1}>
          {showTips && (
            <div className="screen-tip-banner">
              <span>
                <strong>What to do here:</strong> {VIEW_TIPS[view]}
              </span>
              <div style={{ display: "flex", gap: "0.35rem", flexShrink: 0 }}>
                <button type="button" className="btn-subtle" onClick={() => setGuideOpen(true)}>
                  Workflow guide
                </button>
                <button type="button" className="btn-subtle" onClick={() => setShowTips(false)}>
                  Hide tip
                </button>
              </div>
            </div>
          )}
        {needsMember && settled && (
          <div className="notice warn" role="status">
            Sign in to this exercise to view the issued evidence.
            {authMode === "local" && <button type="button" className="btn-subtle" onClick={() => setLoginModalOpen(true)}>
              Sign in to exercise
            </button>}
          </div>
        )}
        {bootError && (
          <div className="notice err" role="alert">
            {bootError} <button type="button" className="btn-subtle" onClick={restart}>Try again</button>
          </div>
        )}

        {visibleView === "clusters" && !cutPreview.loading && !cutLine && (
          <div className="notice warn" role="status">Cut line unavailable. Check the repair register and sign-in.</div>
        )}
        {!settled && <div className="plan-loading" role="status">Checking the work list…</div>}
        {visibleView === "plot" && (
          <PlotPlanView
            key={sessionKey}
            askReady={settled}
            askInitialQuestion={askLaunch}
            onAskInitialQuestionConsumed={consumeAskLaunch}
            location={location}
            navigate={navigate}
            signedIn={Boolean(authMember)}
            onSignIn={() => setLoginModalOpen(true)}
            onSelectRequest={setSelectedRequestId}
            exerciseId={exerciseId}
            plotPlan={plotPlan}
            equipment={equipment}
            scopeItems={scopeItems}
            clusters={clusters}
            cutLine={cutLine}
            layer={plotLayer}
            onLayerChange={setPlotLayer}
            highlightedTags={highlightedTags}
            onSelectTag={(tag) => setSelectedTag(tag)}
            onOpenPid={(sheetNo, tag) => {
              setActiveSheet(sheetNo);
              setSelectedTag(tag);
              setHighlightedTags([tag]);
              setView("pid");
            }}
            onOpenGraph={(tag) => {
              setSelectedTag(tag);
              setGraphMode("equipment_neighborhood");
              setGraphOrigin("plot");
              setView("graph");
            }}
            onOpenTrace={(reqId) => {
              setSelectedRequestId(reqId);
              setView("trace");
            }}
            onRaiseChangeRequest={(tag) => setRaiseModalTag(tag)}
            onOpenDocuments={(tag) => {
              setDocsInitTag(tag);
              setDocsInitReqId("");
              setDocsOpen(true);
            }}
          />
        )}

        {visibleView === "pid" && (
          <PidViewer
            sheets={sheets}
            equipment={equipment}
            envelopes={envelopes}
            activeSheet={activeSheet}
            onSelectSheet={setActiveSheet}
            highlightedTags={highlightedTags.length > 0 ? highlightedTags : [selectedTag]}
            activeEnvelopeId={activeEnvelopeId}
            onSelectEquipment={(tag, sheetNo) => {
              setSelectedTag(tag);
              setHighlightedTags([tag]);
              setActiveSheet(sheetNo);
            }}
            onSelectEnvelope={setActiveEnvelopeId}
            onOpenGraphForEnvelope={(envId) => {
              setActiveEnvelopeId(envId);
              setGraphMode("envelope_subgraph");
              setGraphOrigin("pid");
              setView("graph");
            }}
            onOpenGraphForSheet={(sheetNo) => {
              setActiveSheet(sheetNo);
              setGraphMode("pid_sheet_context");
              setGraphOrigin("pid");
              setView("graph");
            }}
            location={location}
            navigate={navigate}
            signedIn={Boolean(authMember)}
            ready={settled}
            sessionKey={sessionKey}
            onSignIn={() => setLoginModalOpen(true)}
            scopeItems={scopeItems}
            selectedTag={selectedTag}
            onSelectTag={setSelectedTag}
            onSelectRequest={setSelectedRequestId}
            initialQuestion={askLaunch}
            onInitialQuestionConsumed={consumeAskLaunch}
          />
        )}

        {visibleView === "telemetry" && (
          <React.Suspense fallback={<div className="surface-panel">Loading OT telemetry and engineering checks...</div>}>
            <TelemetryEngineeringView
              key={exerciseKey + selectedTag}
              exerciseId={exerciseId}
              asOfMonth={asOfMonth}
              setAsOfMonth={setAsOfMonth}
              selectedTag={selectedTag}
              equipment={equipment}
              theme={theme}
              onSelectTag={(tag) => setSelectedTag(tag)}
              onOpenPid={(sheetNo, tag) => {
                setActiveSheet(sheetNo);
                setSelectedTag(tag);
                setHighlightedTags([tag]);
                setView("pid");
              }}
            />
          </React.Suspense>
        )}

        {visibleView === "jobpacks" && (
          <React.Suspense fallback={<div className="surface-panel">Loading job packs, ERP readiness, and discovery risk...</div>}>
            <JobPacksRiskView
              key={exerciseKey}
              onOpenPid={(sheet) => navigate({ view: "pid", sheet })}
              asOfMonth={asOfMonth}
              setAsOfMonth={setAsOfMonth}
              selectedTag={selectedTag}
              shift={location.shift}
              exerciseId={exerciseId}
              token={token}
              theme={theme}
              onSelectTag={(tag) => setSelectedTag(tag)}
            />
          </React.Suspense>
        )}

        {visibleView === "execution" && (
          <React.Suspense fallback={<div className="surface-panel">Loading execution schedule, SIMOPS, and lifecycle ledgers...</div>}>
            <ExecutionLedgersView
              key={exerciseKey}
              shift={location.shift}
              onBack={() => navigate({ view: "plot", panel: "shift" })}
              asOfMonth={asOfMonth}
              setAsOfMonth={setAsOfMonth}
              exerciseId={exerciseId}
              token={token}
              theme={theme}
            />
          </React.Suspense>
        )}

        {visibleView === "graph" && (
          <React.Suspense fallback={<div className="surface-panel">Loading plant graph workspace...</div>}>
            <GraphPanel
              key={exerciseKey}
              exerciseId={exerciseId}
              equipment={equipment}
              envelopes={envelopes}
              sheets={sheets}
              scopeItems={scopeItems}
              initialMode={graphMode}
              originView={graphOrigin}
              selectedTag={selectedTag}
              selectedEnvelopeId={activeEnvelopeId ?? "ENV-510-02"}
              selectedRequestId={selectedRequestId}
              selectedSheet={activeSheet}
              adhocCypher={adhocCypher}
              adhocLoading={adhocLoading}
              adhocError={adhocError}
              onRunTextToCypher={(q) => {
                void handleAdhocAiExplore(q, false);
              }}
              onAdhocTagsFound={(tags) => {
                setHighlightedTags(tags);
                if (tags[0]) setSelectedTag(tags[0]);
              }}
              onSelectTag={setSelectedTag}
              onSelectEnvelope={(envId) => setActiveEnvelopeId(envId)}
              onSelectRequest={setSelectedRequestId}
              onSelectSheet={setActiveSheet}
              onNavigateToTrace={(reqId) => {
                setSelectedRequestId(reqId);
                setView("trace");
              }}
              onNavigateToPlot={(tag) => {
                setSelectedTag(tag);
                setHighlightedTags([tag]);
                setView("plot");
              }}
              onNavigateToPid={(sheetNo, tag) => {
                setActiveSheet(sheetNo);
                if (tag) {
                  setSelectedTag(tag);
                  setHighlightedTags([tag]);
                }
                setView("pid");
              }}
              onNavigateToClusters={() => {
                setView("clusters");
              }}
              onOpenDocuments={(docId?: string) => {
                setDocsInitTag("");
                setDocsInitReqId("");
                setDocsInitDocId(docId ?? "");
                setDocsOpen(true);
              }}
              location={location}
              navigate={navigate}
              signedIn={Boolean(authMember)}
              ready={settled}
              sessionKey={sessionKey}
              onSignIn={() => setLoginModalOpen(true)}
              initialQuestion={askLaunch}
              onInitialQuestionConsumed={consumeAskLaunch}
            />
          </React.Suspense>
        )}

        {visibleView === "trace" && (
          <MappingTraceView
            exerciseId={exerciseId}
            scopeItems={scopeItems}
            equipment={equipment}
            selectedRequestId={selectedRequestId}
            onSelectRequestId={setSelectedRequestId}
            onHighlightPlot={(tag) => {
              setSelectedTag(tag);
              setHighlightedTags([tag]);
              setView("plot");
            }}
            onOpenPid={(sheetNo, tag) => {
              setActiveSheet(sheetNo);
              setSelectedTag(tag);
              setHighlightedTags([tag]);
              setView("pid");
            }}
            onOpenGraph={(reqId) => {
              setSelectedRequestId(reqId);
              setGraphMode("work_request_chain");
              setView("graph");
            }}
          />
        )}

        {visibleView === "review" && (
          <MatchReviewView
            onReturn={() => setView("plot")}
            selectedId={selectedRequestId}
            setSelectedId={setSelectedRequestId}
            exerciseId={exerciseId}
            summary={matchingSummary}
            queue={reviewQueue}
            activeTags={activeTags}
            authMember={authMember}
            authMode={authMode}
            onQuickPlannerLogin={handleQuickPlannerLogin}
            onOpenLoginModal={() => setLoginModalOpen(true)}
            onDecide={handleDecideReview}
            onOpenTrace={(reqId) => {
              setSelectedRequestId(reqId);
              setView("trace");
            }}
          />
        )}

        {visibleView === "lab" && (
          <MatchingLabView
            exerciseId={exerciseId}
            scopeItems={scopeItems}
            initialRequestId={selectedRequestId}
            onJumpToLocation={(tag, sheetNo, targetView) => {
              setSelectedTag(tag);
              setHighlightedTags([tag]);
              if (sheetNo) setActiveSheet(sheetNo);
              if (targetView === "graph") setGraphMode("equipment_neighborhood");
              setView(targetView);
            }}
          />
        )}

        {visibleView === "clusters" && (
          <ClustersCutLineView
            location={location}
            navigate={navigate}
            signedIn={Boolean(authMember)}
            ready={settled}
            sessionKey={sessionKey}
            initialQuestion={askLaunch}
            onInitialQuestionConsumed={consumeAskLaunch}
            onSignIn={() => setLoginModalOpen(true)}
            onSelectTag={setSelectedTag}
            onSelectRequest={setSelectedRequestId}
            clusters={clusters}
            cutLine={cutLine}
            savedRuns={savedCutLineRuns}
            scopeItems={scopeItems}
            budgetUsd={budgetUsd}
            budgetMode={budgetMode}
            hoursTarget={hoursTarget}
            forceIncludeIds={forceIncludeIds}
            forceExcludeIds={forceExcludeIds}
            onBudgetChange={setBudgetUsd}
            onBudgetModeChange={setBudgetMode}
            onHoursTargetChange={setHoursTarget}
            onToggleWhatIf={(reqId, action) => {
              let nextInc = forceIncludeIds.filter((id) => id !== reqId);
              let nextExc = forceExcludeIds.filter((id) => id !== reqId);
              if (action === "include") nextInc = [...nextInc, reqId];
              if (action === "exclude") nextExc = [...nextExc, reqId];
              setForceIncludeIds(nextInc);
              setForceExcludeIds(nextExc);
            }}
            onResetWhatIf={() => {
              setForceIncludeIds([]);
              setForceExcludeIds([]);
            }}
            onSaveCutLineOption={handleSaveCutLineOption}
            onValidateCluster={async (clusterId, decision, note) => {
              const exEpoch = exercises.find((e) => e.id === exerciseId)?.epoch;
              await twinApi.validateCluster(clusterId, decision, note ?? "", exerciseId, token, exEpoch);
              setClusters(await twinApi.clusters(exerciseId));
              refreshReports((n) => n + 1);
            }}
            onColorCutLineOnPlot={() => {
              setPlotLayer("cut_line");
              setView("plot");
            }}
            onHighlightTagsOnPlot={(tags) => {
              setHighlightedTags(tags);
              if (tags[0]) setSelectedTag(tags[0]);
              setPlotLayer("clusters");
              setView("plot");
            }}
            onOpenTrace={(reqId) => {
              setSelectedRequestId(reqId);
              setView("trace");
            }}
          />
        )}

        {visibleView === "kpis" && (
          <BaselineKpisView
            onOpenPlanning={setView}
            baseline={baseline.data ?? null}
            baselineError={baseline.error}
            needsMember={needsMember}
            retryBaseline={baseline.retry}
            kpis={kpis}
            valuePanel={reports.data?.value ?? null}
            error={reports.error}
            retry={reports.retry}
            month={asOfMonth}
            setMonth={setAsOfMonth}
            onOpenTrends={() => navigate({ view: "telemetry", tag: "R-5102", request: "" })}
            onOpenRaiseModal={(tag) => setRaiseModalTag(tag)}
          />
        )}

        {visibleView === "debrief" && debrief.error && <div className="notice err" role="alert">{debrief.error}</div>}
        {visibleView === "debrief" && (
          <DebriefView
            debrief={debrief.data ?? null}
            onRefresh={async () => {
              await twinApi.sync(exerciseId, true, token);
              await refreshScopeData(exerciseId);
            }}
          />
        )}
      </main>

      {guideOpen && (
        <TwinGuideModal
          onClose={() => setGuideOpen(false)}
          onJumpView={(v) => setView(v)}
        />
      )}

      {raiseModalTag && settled && !bootError && (
        <RaiseChangeRequestModal
          key={JSON.stringify([exerciseKey, raiseModalTag, asOfMonth])}
          needsMember={needsMember}
          month={asOfMonth}
          exerciseId={exerciseId}
          tag={raiseModalTag}
          authMember={authMember}
          authMode={authMode}
          token={token}
          onQuickPlannerLogin={handleQuickPlannerLogin}
          onRaised={async () => {
            await twinApi.sync(exerciseId, true, token);
            await refreshScopeData(exerciseId);
          }}
          onClose={() => setRaiseModalTag(null)}
        />
      )}

      {loginModalOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Sign in to Twin">
          <div className="modal-panel">
            <h2 className="panel-heading">Sign in via IMPACT Web identity</h2>
            <p style={{ margin: "0 0 0.85rem", fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
              Match review decisions require a planner or TA manager account verified by IMPACT Web.
            </p>
            {loginError && (
              <div className="notice err" role="alert">
                {loginError}
              </div>
            )}
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                try {
                  await performLogin(loginEmail, loginPassword);
                } catch (err) {
                  setLoginError(err instanceof Error ? err.message : String(err));
                }
              }}
              style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}
            >
              <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "var(--text-sm)" }}>
                Account
                <select value={loginEmail} onChange={(e) => setLoginEmail(e.target.value)}>
                  {DEMO_ACCOUNTS.map((acc) => (
                    <option key={acc.email} value={acc.email}>
                      {acc.label}
                    </option>
                  ))}
                </select>
              </label>
              <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "var(--text-sm)" }}>
                Password
                <input
                  type="password"
                  value={loginPassword}
                  onChange={(e) => setLoginPassword(e.target.value)}
                />
              </label>
              <div style={{ display: "flex", gap: "0.5rem", justifyContent: "flex-end", marginTop: "0.35rem" }}>
                <button type="button" className="btn-subtle" onClick={() => setLoginModalOpen(false)}>
                  Cancel
                </button>
                <button type="submit" disabled={authRefreshing} className="btn-primary">
                  Sign in
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
      {docsOpen && canRead && (
        <SupportingDocsDrawer
          initialTag={docsInitTag}
          initialRequestId={docsInitReqId}
          initialDocId={docsInitDocId}
          onClose={() => {
            setDocsOpen(false);
            setDocsInitDocId("");
          }}
        />
      )}
      </div>
    </div>
  );
}
