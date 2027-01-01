import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ACT_AS_OPTIONS,
  ApiError,
  CRAFT_RATES,
  ChangeRequestItem,
  DEMO_PERSONAS,
  ExerciseDetail,
  ExerciseListItem,
  ScenarioConfig,
  UserProfile,
  WorkRequestItem,
  apiFetch,
  getSavedActAs,
  loginDemoPersona,
  setSavedActAs,
} from "./api";
import { FacilitatorConsole } from "./FacilitatorConsole";
import { Dialog } from "./Dialog";
import { SupportingDocsDrawer } from "./SupportingDocsDrawer";
import { WorkflowGuideModal } from "./WorkflowGuideModal";
import { useSuiteTheme } from "./theme";

type TabId = "dashboard" | "work-requests" | "review-queue" | "change-requests" | "facilitator";
type ReviewStage = "fit_to_frame" | "challenge" | "drb";

const AREAS = ["510-A", "510-B", "510-C", "510-D", "510-E", "510-F", "510-G"];
const DRIVERS = ["inspection", "reliability", "regulatory", "capital", "operations"];
const SOURCE_GROUPS = [
  "fixed_equipment",
  "rotating",
  "inspection",
  "operations",
  "projects",
  "instrumentation",
];
const CATEGORIES = [
  "Exchanger bundle work",
  "Reactor internals and catalyst",
  "Rotating equipment",
  "Fired heater work",
  "Column and vessel internals",
  "PSV and relief devices",
  "General piping and valves",
  "Instrumentation and controls",
  "Corrosion and thickness inspection",
  "Electrical and heat tracing",
  "Capital tie-in",
  "Deferrable cleanup and painting",
];

function fmtUsd(amount: number): string {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(amount);
}

function fmtUsdM(amount: number): string {
  return `$${(amount / 1_000_000).toFixed(2)}M`;
}

function fmtNum(val: number): string {
  return new Intl.NumberFormat("en-US").format(val);
}

function labelize(raw: string): string {
  return raw
    .replace(/_/g, " ")
    .replace(/\bnde\b/gi, "NDE")
    .replace(/^\w/, (c) => c.toUpperCase());
}

export default function App() {
  const [theme, toggleTheme] = useSuiteTheme();
  const [token, setToken] = useState<string | null>(() => localStorage.getItem("impactweb_token"));
  const [exeMode, setExeMode] = useState(false);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [exercise, setExercise] = useState<ExerciseDetail | null>(null);
  const [workRequests, setWorkRequests] = useState<WorkRequestItem[]>([]);
  const [changeRequests, setChangeRequests] = useState<ChangeRequestItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [feedback, setFeedback] = useState<{ kind: "error" | "success"; text: string } | null>(null);

  const [activeTab, setActiveTab] = useState<TabId>("dashboard");
  const [guideOpen, setGuideOpen] = useState(false);
  const [docsOpen, setDocsOpen] = useState(false);
  const [docsInitTag, setDocsInitTag] = useState("");
  const [docsInitReqId, setDocsInitReqId] = useState("");
  const [scenarioConfig, setScenarioConfig] = useState<ScenarioConfig | null>(null);
  const [showInstructions, setShowInstructions] = useState(false);
  const [actAsValue, setActAsValue] = useState<string>(() => getSavedActAs());
  const [searchText, setSearchText] = useState("");
  const [filterArea, setFilterArea] = useState("");
  const [filterDriver, setFilterDriver] = useState("");
  const [filterSource, setFilterSource] = useState("");
  const [filterStatus, setFilterStatus] = useState("");

  const [selectedWr, setSelectedWr] = useState<WorkRequestItem | null>(null);
  const [showNewWrModal, setShowNewWrModal] = useState(false);

  const [reviewStage, setReviewStage] = useState<ReviewStage>("drb");
  const [reviewSearch, setReviewSearch] = useState("");
  const [onlyStale, setOnlyStale] = useState(false);
  const [selectedReviewIds, setSelectedReviewIds] = useState<string[]>([]);
  const [decisionReason, setDecisionReason] = useState("");

  const [crFormOpen, setCrFormOpen] = useState(false);
  const [crTargetId, setCrTargetId] = useState<string>("");
  const [crType, setCrType] = useState<"change" | "add" | "delete">("change");
  const [raisingChange, setRaisingChange] = useState(false);

  const [exercises, setExercises] = useState<ExerciseListItem[]>([]);
  const [creatingSandbox, setCreatingSandbox] = useState(false);
  const [exerciseId, setExerciseId] = useState<string>(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("exercise");
    if (fromUrl) return fromUrl;
    try {
      return localStorage.getItem("tar5a_active_exercise_id") || "EX-DEMO";
    } catch {
      return "EX-DEMO";
    }
  });
  const exerciseIdRef = useRef<string>(exerciseId);
  const deepLinkReqRef = useRef<string | null>(
    new URLSearchParams(window.location.search).get("request")?.trim().toUpperCase() || null,
  );
  const loadSeqRef = useRef<number>(0);

  const persistExerciseSelection = useCallback((nextId: string) => {
    try {
      localStorage.setItem("tar5a_active_exercise_id", nextId);
    } catch {
      // ignore storage errors
    }
    try {
      const url = new URL(window.location.href);
      if (nextId && nextId !== "EX-DEMO") {
        url.searchParams.set("exercise", nextId);
      } else {
        url.searchParams.delete("exercise");
      }
      window.history.replaceState({}, "", url.toString());
    } catch {
      // ignore history errors
    }
  }, []);

  const selectExerciseId = useCallback(
    (nextId: string) => {
      exerciseIdRef.current = nextId;
      setExerciseId(nextId);
      persistExerciseSelection(nextId);
    },
    [persistExerciseSelection],
  );

  const loadWorkspace = useCallback(
    async (activeToken: string | null, overrideExerciseId?: string) => {
      const seq = ++loadSeqRef.current;
      const targetExId = overrideExerciseId ?? exerciseIdRef.current;
      const [me, exList] = await Promise.all([
        apiFetch<UserProfile>("/api/v1/auth/me", activeToken),
        apiFetch<ExerciseListItem[]>("/api/v1/exercises", activeToken),
      ]);
      const resolvedId = exList.some((e) => e.id === targetExId)
        ? targetExId
        : (exList[0]?.id ?? "EX-DEMO");
      const [ex, wrs, crs, cfg] = await Promise.all([
        apiFetch<ExerciseDetail>(`/api/v1/exercises/${resolvedId}`, activeToken),
        apiFetch<WorkRequestItem[]>(`/api/v1/work-requests?exercise_id=${resolvedId}`, activeToken),
        apiFetch<ChangeRequestItem[]>(`/api/v1/change-requests?exercise_id=${resolvedId}`, activeToken),
        apiFetch<ScenarioConfig>("/api/v1/scenario/config", activeToken).catch(() => null),
      ]);
      if (seq !== loadSeqRef.current) return;
      setUser(me);
      setExercises(exList);
      exerciseIdRef.current = resolvedId;
      setExerciseId(resolvedId);
      persistExerciseSelection(resolvedId);
      setExercise(ex);
      if (cfg) setScenarioConfig(cfg);
      setWorkRequests(wrs);
      setChangeRequests(crs);
      if (deepLinkReqRef.current) {
        const targetId = deepLinkReqRef.current;
        deepLinkReqRef.current = null;
        const found = wrs.find((w) => w.id.toUpperCase() === targetId) ?? null;
        if (found) {
          setActiveTab("work-requests");
          setSelectedWr(found);
        } else {
          setFeedback({
            kind: "error",
            text: `Work request ${targetId} was not found in exercise ${resolvedId}.`,
          });
        }
        try {
          const url = new URL(window.location.href);
          url.searchParams.delete("request");
          window.history.replaceState({}, "", url.toString());
        } catch {
          // ignore history errors
        }
      } else {
        setSelectedWr((prev) => (prev ? wrs.find((w) => w.id === prev.id) ?? null : null));
      }
    },
    [persistExerciseSelection],
  );

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      setLoading(true);
      try {
        const modeInfo = await apiFetch<{
          auth_mode: string;
          demo_open_access?: boolean;
          disable_demo_logins?: boolean;
        }>("/api/v1/auth/mode", null);
        if (cancelled) return;
        if (modeInfo.auth_mode === "exe") {
          setExeMode(true);
          await loadWorkspace(null, exerciseIdRef.current);
          return;
        }
        const savedToken = localStorage.getItem("impactweb_token");
        if (savedToken) {
          try {
            await loadWorkspace(savedToken, exerciseIdRef.current);
            return;
          } catch {
            localStorage.removeItem("impactweb_token");
          }
        }
        if (modeInfo.demo_open_access) {
          await loadWorkspace(null, exerciseIdRef.current);
          return;
        }
        if (modeInfo.disable_demo_logins) {
          setFeedback({
            kind: "error",
            text: "Sign in with your issued per-person local account to access IMPACT Web.",
          });
          return;
        }
        const res = await loginDemoPersona("ta.manager@demo.local");
        if (cancelled) return;
        localStorage.setItem("impactweb_token", res.access_token);
        setToken(res.access_token);
        await loadWorkspace(res.access_token, exerciseIdRef.current);
      } catch (err) {
        if (!cancelled) {
          setFeedback({
            kind: "error",
            text: err instanceof Error ? err.message : "Failed to load IMPACT Web workspace",
          });
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    bootstrap();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const membership = useMemo(() => {
    if (!user) return null;
    return user.memberships.find((m) => m.exercise_id === exerciseId) ?? null;
  }, [user, exerciseId]);

  const isGlobalAdmin = Boolean(user?.is_admin);
  const isExerciseFacilitator = membership?.role === "facilitator";
  const baseRole = membership?.role ?? "viewer";
  const parsedActAs = useMemo(() => {
    if (!isGlobalAdmin) return { role: baseRole, sg: membership?.source_group ?? null };
    if (actAsValue.startsWith("source_group:")) {
      return { role: "source_group", sg: actAsValue.slice("source_group:".length) };
    }
    return { role: actAsValue || "admin_all", sg: null };
  }, [isGlobalAdmin, baseRole, membership, actAsValue]);

  const role = parsedActAs.role;
  const userSourceGroup = parsedActAs.sg;
  const canUseTarControls = isGlobalAdmin
    ? role === "admin_all" || role === "facilitator"
    : isExerciseFacilitator;
  const isTarManagerCapable = role === "ta_manager" || role === "admin_all";
  const isPlannerCapable = role === "planner" || role === "ta_manager" || role === "admin_all";
  const isDrbCapable = role === "drb_member" || role === "admin_all";

  useEffect(() => {
    setCrFormOpen(false);
    setCrTargetId("");
    setCrType("change");
  }, [exerciseId, user?.id, role, userSourceGroup]);

  const canCreateWr =
    !exercise?.frozen && (role === "admin_all" || role === "ta_manager" || role === "planner" || role === "source_group");
  const canEditWr = (wr: WorkRequestItem) => {
    if (exercise?.frozen) return false;
    if (role === "admin_all" || role === "ta_manager" || role === "planner") return true;
    return role === "source_group" && userSourceGroup === wr.source_group;
  };
  const canRaiseCr =
    Boolean(exercise?.frozen) && (role === "admin_all" || role === "ta_manager" || role === "planner" || role === "source_group");
  const canToggleWriteThrough = canUseTarControls || role === "ta_manager";

  async function handleSwitchPersona(email: string) {
    setFeedback(null);
    try {
      const res = await loginDemoPersona(email);
      localStorage.setItem("impactweb_token", res.access_token);
      setToken(res.access_token);
      await loadWorkspace(res.access_token);
      setFeedback({ kind: "success", text: `Signed in as ${email}.` });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Sign-in failed",
      });
    }
  }

  async function handleCreateSandbox() {
    setFeedback(null);
    setCreatingSandbox(true);
    try {
      const created = await apiFetch<{ id: string; name: string; seeded_count: number }>(
        "/api/v1/exercises/sandbox",
        token,
        {
          method: "POST",
          body: JSON.stringify({ starting_fixture: "seeded" }),
        },
      );
      selectExerciseId(created.id);
      await loadWorkspace(token, created.id);
      setFeedback({
        kind: "success",
        text: `Created separate sandbox ${created.id} (${created.seeded_count} work requests). Your edits and freeze stay separate from Live.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not create personal sandbox",
      });
    } finally {
      setCreatingSandbox(false);
    }
  }

  async function handleToggleWriteThrough() {
    if (!exercise) return;
    setFeedback(null);
    try {
      const nextVal = !exercise.twin_write_through;
      await apiFetch(`/api/v1/exercises/${exercise.id}/write-through`, token, {
        method: "PATCH",
        body: JSON.stringify({ twin_write_through: nextVal }),
      });
      await loadWorkspace(token);
      setFeedback({
        kind: "success",
        text: `Twin write-through switch is now ${nextVal ? "on" : "off"}.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not update write-through switch",
      });
    }
  }

  const epochHeaders = useMemo<Record<string, string>>(() => {
    const hdrs: Record<string, string> = {};
    if (exercise) {
      hdrs["X-Exercise-Epoch"] = String(exercise.epoch);
    }
    return hdrs;
  }, [exercise]);

  async function handleFreeze() {
    if (!exercise) return;
    setFeedback(null);
    try {
      const res = await apiFetch<{ id: string; item_count: number }>("/api/v1/freezes", token, {
        method: "POST",
        headers: epochHeaders,
        body: JSON.stringify({
          exercise_id: exercise.id,
          event_id: exercise.event?.id ?? scenarioConfig?.event_id ?? "TAR-5A-2028",
        }),
      });
      await loadWorkspace(token);
      setFeedback({
        kind: "success",
        text: `Work list frozen as ${res.id} with ${res.item_count} DRB-accepted items. Direct edits are now closed.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Freeze failed",
      });
    }
  }

  async function handleBulkAcceptCandidates() {
    const candidateIds = workRequests
      .filter((w) => w.status === "candidate" || w.needs_re_review)
      .map((w) => w.id);
    if (candidateIds.length === 0) return;
    setFeedback(null);
    try {
      const res = await apiFetch<{ applied_count: number }>("/api/v1/work-requests/bulk-decisions", token, {
        method: "POST",
        headers: epochHeaders,
        body: JSON.stringify({
          exercise_id: exerciseId,
          request_ids: candidateIds,
          stage: "drb",
          decision: "accept",
          reason: "Accepted by TA Manager at DRB review",
        }),
      });
      await loadWorkspace(token);
      setFeedback({
        kind: "success",
        text: `Recorded final DRB accept on ${res.applied_count} work requests.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Bulk decision failed",
      });
    }
  }

  async function handleSingleDecision(
    wr: WorkRequestItem,
    stage: ReviewStage,
    kind: "recommendation" | "final",
    decision: string,
  ) {
    setFeedback(null);
    const requiresRationale = ["reject", "defer", "screen_out", "remove"].includes(decision);
    const trimmedReason = decisionReason.trim();
    if (requiresRationale && trimmedReason.length < 5) {
      setFeedback({
        kind: "error",
        text: `Enter a written rationale (at least 5 characters) before recording '${decision}' on ${wr.id}.`,
      });
      return;
    }
    try {
      await apiFetch(`/api/v1/work-requests/${wr.id}/decisions?exercise_id=${exerciseId}`, token, {
        method: "POST",
        headers: epochHeaders,
        body: JSON.stringify({
          stage,
          kind,
          decision,
          reason: requiresRationale ? trimmedReason : (trimmedReason || "Accepted in review queue"),
        }),
      });
      await loadWorkspace(token);
      setFeedback({
        kind: "success",
        text: `Recorded ${stage} ${kind} (${decision}) on ${wr.id} at v${wr.version}.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not record decision",
      });
    }
  }

  async function handleBulkSelectedAccept() {
    if (selectedReviewIds.length === 0) return;
    setFeedback(null);
    try {
      const res = await apiFetch<{ applied_count: number }>("/api/v1/work-requests/bulk-decisions", token, {
        method: "POST",
        headers: epochHeaders,
        body: JSON.stringify({
          exercise_id: exerciseId,
          request_ids: selectedReviewIds,
          stage: reviewStage,
          decision: "accept",
          reason: decisionReason.trim() || "Batch accepted in review queue",
        }),
      });
      setSelectedReviewIds([]);
      await loadWorkspace(token);
      setFeedback({
        kind: "success",
        text: `Accepted ${res.applied_count} selected work requests at ${labelize(reviewStage)}.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Batch accept failed",
      });
    }
  }

  async function handleRaiseChangeRequest(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (raisingChange || !e.currentTarget.reportValidity()) return;
    const data = new FormData(e.currentTarget);
    const field = (key: string) => String(data.get(key) ?? "").trim();
    setRaisingChange(true);
    setFeedback(null);
    try {
      const created = await apiFetch<ChangeRequestItem>("/api/v1/change-requests", token, {
        method: "POST",
        headers: epochHeaders,
        body: JSON.stringify({
          exercise_id: exerciseId,
          request_id: crType === "add" ? null : crTargetId || null,
          change_type: crType,
          mandatory: data.has("mandatory"),
          hours_delta: Number(field("hours")),
          cost_delta_usd: Number(field("cost")),
          schedule_impact_days: Number(field("days")),
          title: field("title"),
          equipment_text: field("equipment") || null,
          source_group: crType === "add" ? (userSourceGroup || field("source")) : null,
          area: crType === "add" ? field("area") : null,
          reason: field("reason"),
        }),
      });
      setCrFormOpen(false);
      setCrTargetId("");
      setCrType("change");
      await loadWorkspace(token);
      setFeedback({
        kind: "success",
        text: `Raised pending change request ${created.id} via IMPACT Web.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not raise change request",
      });
    } finally {
      setRaisingChange(false);
    }
  }

  async function handleDecideChangeRequest(cr: ChangeRequestItem, decision: "approved" | "rejected") {
    setFeedback(null);
    try {
      await apiFetch(`/api/v1/change-requests/${cr.id}/decide?exercise_id=${exerciseId}`, token, {
        method: "POST",
        headers: epochHeaders,
        body: JSON.stringify({
          decision,
          reason: decision === "approved" ? "Approved by TA Manager" : "Rejected by TA Manager",
        }),
      });
      await loadWorkspace(token);
      setFeedback({
        kind: "success",
        text: `Change request ${cr.id} marked ${decision}.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not decide change request",
      });
    }
  }

  const filteredWrs = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return workRequests.filter((w) => {
      if (filterArea && w.area !== filterArea) return false;
      if (filterDriver && w.driver !== filterDriver) return false;
      if (filterSource && w.source_group !== filterSource) return false;
      if (filterStatus && w.status !== filterStatus) return false;
      if (q && !`${w.id} ${w.title} ${w.equipment_text} ${w.description}`.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [workRequests, filterArea, filterDriver, filterSource, filterStatus, searchText]);

  const reviewRows = useMemo(() => {
    const q = reviewSearch.trim().toLowerCase();
    return workRequests.filter((w) => {
      if (onlyStale && !w.needs_re_review) return false;
      if (q && !`${w.id} ${w.title} ${w.equipment_text}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [workRequests, reviewSearch, onlyStale]);

  const stats = useMemo(() => {
    const totalHours = workRequests.reduce((acc, w) => acc + w.estimate_hours, 0);
    const totalCost = workRequests.reduce((acc, w) => acc + w.estimate_cost_usd, 0);
    const acceptedCount = workRequests.filter((w) => w.drb_final_decision === "accept").length;
    const staleCount = workRequests.filter((w) => w.needs_re_review).length;
    const pendingCr = changeRequests.filter((c) => c.status === "pending").length;
    const byArea = AREAS.map((area) => {
      const items = workRequests.filter((w) => w.area === area);
      return {
        area,
        count: items.length,
        hours: items.reduce((a, b) => a + b.estimate_hours, 0),
        cost: items.reduce((a, b) => a + b.estimate_cost_usd, 0),
      };
    });
    const bySource = SOURCE_GROUPS.map((sg) => {
      const items = workRequests.filter((w) => w.source_group === sg);
      return {
        sg,
        count: items.length,
        hours: items.reduce((a, b) => a + b.estimate_hours, 0),
        cost: items.reduce((a, b) => a + b.estimate_cost_usd, 0),
      };
    });
    return { totalHours, totalCost, acceptedCount, staleCount, pendingCr, byArea, bySource };
  }, [workRequests, changeRequests]);

  const budgetTarget = exercise?.event?.budget_target_usd ?? 22_000_000;

  if (loading && !user) {
    return (
      <div className="workspace">
        <div className="panel">
          <div className="panel-body">Loading IMPACT Web work list...</div>
        </div>
      </div>
    );
  }

  // A modal makes the workspace inert. Keep a single live region in the active view.
  const notice = (
    <div className={feedback ? `feedback-bar ${feedback.kind}` : undefined}>
      <span id="request-status" role="status">{feedback?.text}</span>
      {feedback && (
        <button type="button" className="btn btn-sm" onClick={() => setFeedback(null)}>
          Dismiss
        </button>
      )}
    </div>
  );

  return (
    <div>
      <a className="skip-link" href="#iw-main">
        Skip to workspace
      </a>
      <header className="topbar">
        <div className="topbar-masthead">
          <div className="topbar-tier topbar-identity">
            <div className="brand-left">
              <a className="brand-home" href="/" title="Back to Unit 5A home">
                <svg
                  className="brand-icon"
                  width="20"
                  height="20"
                  viewBox="0 0 20 20"
                  fill="none"
                  aria-hidden="true"
                >
                  <rect x="2.5" y="4" width="5.5" height="12" rx="2.75" stroke="#ff4a1f" strokeWidth="1.7" />
                  <rect x="12" y="2.5" width="5.5" height="15" rx="2.75" stroke="#ff4a1f" strokeWidth="1.7" />
                  <line x1="8" y1="10" x2="12" y2="10" stroke="currentColor" strokeWidth="1.5" />
                </svg>
                <span className="brand-mark">IMPACT Web</span>
                <span className="brand-sep" aria-hidden="true">/</span>
                <span className="brand-unit">
                  {scenarioConfig?.event_id ?? "TAR-5A-2028"} · {scenarioConfig?.unit ?? "Unit 5A Diesel Hydrotreater"}
                </span>
              </a>
              <a className="masthead-btn masthead-home-btn" href="/">
                Home
              </a>
            </div>
            <div className="user-controls">
              {exercises.length > 0 && (
                <select
                  aria-label="Active TAR event"
                  className="persona-select masthead-select"
                  value={exerciseId}
                  onChange={(e) => {
                    const nextId = e.target.value;
                    selectExerciseId(nextId);
                    void loadWorkspace(token, nextId);
                  }}
                >
                  {exercises.map((ex) => (
                    <option key={ex.id} value={ex.id}>
                      {ex.id === "EX-DEMO" ? `${scenarioConfig?.event_id ?? "TAR-5A-2028"} Live` : ex.name || ex.id}
                    </option>
                  ))}
                </select>
              )}
              {user && role !== "viewer" && (
                <button
                  type="button"
                  className="masthead-btn"
                  disabled={creatingSandbox}
                  onClick={() => void handleCreateSandbox()}
                  title="Clone all 200 Unit 5A work requests into a separate EX-SANDBOX-* sandbox without affecting Live (EX-DEMO)"
                >
                  {creatingSandbox ? "Creating sandbox..." : "New sandbox"}
                </button>
              )}
              {isGlobalAdmin && (
                <select
                  aria-label="Acting as role"
                  className="persona-select masthead-select"
                  value={actAsValue}
                  onChange={(e) => {
                    const next = e.target.value;
                    setSavedActAs(next);
                    setActAsValue(next);
                    void loadWorkspace(token, exerciseId);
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
              {!exeMode && user && (
                <select
                  aria-label="Active persona"
                  className="persona-select masthead-select"
                  value={user.email}
                  onChange={(e) => handleSwitchPersona(e.target.value)}
                >
                  {DEMO_PERSONAS.map((p) => (
                    <option key={p.email} value={p.email}>
                      {p.label}
                    </option>
                  ))}
                </select>
              )}
              {exeMode && user && !isGlobalAdmin && (
                <span className="masthead-user">
                  {user.full_name} ({labelize(role)})
                </span>
              )}
              <button
                type="button"
                className="masthead-btn"
                onClick={() => {
                  setDocsInitTag("");
                  setDocsInitReqId("");
                  setDocsOpen(true);
                }}
              >
                Documents
              </button>
              <button type="button" className="masthead-btn" onClick={() => setGuideOpen(true)}>
                ? Guide
              </button>
              <button
                type="button"
                className="masthead-btn theme-toggle-btn"
                onClick={toggleTheme}
                aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
                title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
              >
                {theme === "dark" ? "Light mode" : "Dark mode"}
              </button>
              <a className="twin-link" href={`/twin/?exercise=${encodeURIComponent(exerciseId)}`}>
                Open digital twin
              </a>
            </div>
          </div>
        </div>

        <div className="topbar-tier topbar-nav-row">
          <nav className="nav-tabs" aria-label="Primary navigation">
            <button
              type="button"
              className={`nav-tab ${activeTab === "dashboard" ? "active" : ""}`}
              onClick={() => setActiveTab("dashboard")}
            >
              Dashboard
            </button>
            <button
              type="button"
              className={`nav-tab ${activeTab === "work-requests" ? "active" : ""}`}
              onClick={() => setActiveTab("work-requests")}
            >
              Work requests ({workRequests.length})
            </button>
            <button
              type="button"
              className={`nav-tab ${activeTab === "review-queue" ? "active" : ""}`}
              onClick={() => setActiveTab("review-queue")}
            >
              Review queue
            </button>
            <button
              type="button"
              className={`nav-tab ${activeTab === "change-requests" ? "active" : ""}`}
              onClick={() => setActiveTab("change-requests")}
            >
              Change requests ({changeRequests.length})
            </button>
            {canUseTarControls && (
              <button
                type="button"
                className={`nav-tab ${activeTab === "facilitator" ? "active" : ""}`}
                onClick={() => setActiveTab("facilitator")}
              >
                TAR Controls
              </button>
            )}
          </nav>

          <div className="gov-controls">
            <span className="gov-pill">
              <span className={`gov-dot ${exercise?.frozen ? "frozen" : ""}`} aria-hidden="true" />
              <span>List state:</span>{" "}
              <span className="gov-state">
                {exercise?.frozen ? `Frozen (${exercise.freeze_id})` : "Open for review"}
              </span>
            </span>
            <span className="gov-pill">
              <span>Twin write-through:</span>{" "}
              <span className="gov-state">{exercise?.twin_write_through ? "On" : "Off"}</span>
            </span>
            {canToggleWriteThrough && (
              <button type="button" className="btn btn-sm" onClick={handleToggleWriteThrough}>
                Turn {exercise?.twin_write_through ? "off" : "on"}
              </button>
            )}
            <button
              type="button"
              className={`btn btn-sm ${showInstructions ? "btn-active-toggle" : ""}`}
              aria-pressed={showInstructions}
              onClick={() => setShowInstructions((v) => !v)}
            >
              ? Tip
            </button>
          </div>
        </div>
      </header>

      <div className="gov-strip">
        <div className="gov-inner">
          <span>
            IMPACT Web system of record for {scenarioConfig?.event_id ?? "TAR-5A-2028"} (
            {scenarioConfig?.site ?? "Pearland Refinery A, Unit 5A"} · stage:{" "}
            <strong>{exercise ? labelize(exercise.clock_step) : "Candidate list"}</strong>, rev {exercise?.epoch ?? 1}).
          </span>
        </div>
      </div>

      <main className="workspace" id="iw-main" tabIndex={-1}>
        {showInstructions && (
          <div className="tip-banner">
            <span>
              {activeTab === "dashboard" && (
                <>
                  <strong>What to do here:</strong> Review incoming scope across all six discipline teams. Click any area or team row to filter Work requests, or open Review queue to approve and freeze the work list.
                </>
              )}
              {activeTab === "work-requests" && (
                <>
                  <strong>What to do here:</strong> Inspect or add free-text turnaround work requests. Open Digital Twin afterward to see how each request resolves to a Unit 5A equipment tag and plant location.
                </>
              )}
              {activeTab === "review-queue" && (
                <>
                  <strong>What to do here:</strong> Screen scope through Fit-to-Frame, Challenge, and DRB review. Check the freeze preview count, then click Freeze work list to lock the baseline.
                </>
              )}
              {activeTab === "change-requests" && (
                <>
                  <strong>What to do here:</strong> Direct edits close after freeze. Raise late discoveries here or from Digital Twin, then approve or reject requests to update post-freeze growth.
                </>
              )}
              {activeTab === "facilitator" && (
                <>
                  <strong>What to do here:</strong> Manage TAR scenarios, advance review stages, assign team roles, toggle AI matching and write-through, or reset the scenario to start fresh.
                </>
              )}
            </span>
            <button type="button" className="btn btn-sm" style={{ flexShrink: 0 }} onClick={() => setGuideOpen(true)}>
              Full workflow guide
            </button>
          </div>
        )}
        {!selectedWr && !showNewWrModal && notice}

        {activeTab === "dashboard" && (
          <>
            <div className="page-head">
              <div>
                <h1 className="page-title">Turnaround scope overview</h1>
                <p className="page-sub">
                  Candidate work list, six-team intake totals, and 3.1 freeze readiness for {scenarioConfig?.event_id ?? "TAR-5A-2028"}.
                </p>
              </div>
              <div className="action-row">
                {canCreateWr && (
                  <button
                    type="button"
                    className="btn"
                    onClick={() => { setFeedback(null); setShowNewWrModal(true); }}
                  >
                    + New work request
                  </button>
                )}
              </div>
            </div>

            <section className="metrics-strip" aria-label="Work list totals">
              <div className="metric-cell">
                <div className="metric-label">Work requests</div>
                <div className="metric-value">{fmtNum(workRequests.length)}</div>
                <div className="metric-sub">
                  {stats.acceptedCount} DRB accepted · {stats.staleCount} need re-review
                </div>
              </div>
              <div className="metric-cell">
                <div className="metric-label">Total estimated hours</div>
                <div className="metric-value">{fmtNum(stats.totalHours)}</div>
                <div className="metric-sub">28-day planned window (Oct 2028)</div>
              </div>
              <div className="metric-cell">
                <div className="metric-label">Candidate estimate vs budget</div>
                <div className="metric-value">{fmtUsdM(stats.totalCost)}</div>
                <div className="metric-sub">
                  Target {fmtUsdM(budgetTarget)} ({stats.totalCost > budgetTarget ? "+" : ""}
                  {Math.round(((stats.totalCost - budgetTarget) / budgetTarget) * 100)}%)
                </div>
              </div>
              <div className="metric-cell">
                <div className="metric-label">Post-freeze change requests</div>
                <div className="metric-value">{fmtNum(changeRequests.length)}</div>
                <div className="metric-sub">{stats.pendingCr} pending TAR Manager approval</div>
              </div>
            </section>

            {/* 5-Step Journey to Frozen Work List */}
            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2 className="panel-title">Path to Frozen Work List (3.1 Lifecycle)</h2>
                  <p className="panel-subtitle">
                    Follow these five stages from raw discipline scope intake to a locked turnaround baseline and post-freeze governance.
                  </p>
                </div>
                <span className={exercise?.frozen ? "status-text status-accepted" : "status-text"}>
                  {exercise?.frozen
                    ? "Frozen baseline locked"
                    : exercise?.event?.freeze_date && exercise.event.planned_start
                      ? `Freeze target ${exercise.event.freeze_date} · Planned start ${exercise.event.planned_start}`
                      : "Planning dates unavailable"}
                </span>
              </div>
              <div className="panel-body lifecycle-grid">
                {[
                  {
                    step: "1. Capture scope",
                    desc: `${workRequests.length} free-text entries from 6 discipline teams`,
                    done: workRequests.length > 0,
                    onClick: () => setActiveTab("work-requests"),
                  },
                  {
                    step: "2. Fit-to-frame",
                    desc: "Screen turnaround eligibility and check scope text",
                    done: stats.acceptedCount > 0 || Boolean(exercise?.frozen),
                    onClick: () => { setReviewStage("fit_to_frame"); setActiveTab("review-queue"); },
                  },
                  {
                    step: "3. Map & bundle in Twin",
                    desc: "Resolve tags (rules + AI decision model), flag duplicates & shared setups",
                    done: Boolean(exercise?.frozen),
                    href: `/twin/?exercise=${encodeURIComponent(exerciseId)}`,
                  },
                  {
                    step: "4. Challenge & DRB",
                    desc: `${stats.acceptedCount} of ${workRequests.length} DRB accepted`,
                    done: stats.acceptedCount > 0 && stats.acceptedCount === workRequests.length,
                    onClick: () => { setReviewStage("drb"); setActiveTab("review-queue"); },
                  },
                  {
                    step: "5. Freeze & govern",
                    desc: exercise?.frozen ? `Locked as ${exercise.freeze_id}` : "Lock immutable snapshot; open change control",
                    done: Boolean(exercise?.frozen),
                    onClick: () => setActiveTab(exercise?.frozen ? "change-requests" : "review-queue"),
                  },
                ].map((s) =>
                  "href" in s && s.href ? (
                    <a
                      key={s.step}
                      href={s.href}
                      className={`lifecycle-step ${s.done ? "is-done" : ""}`}
                    >
                      <div className="lifecycle-step-head">
                        <span className="lifecycle-step-title">{s.step}</span>
                      </div>
                      <div className="lifecycle-step-desc">{s.desc}</div>
                    </a>
                  ) : (
                    <button
                      key={s.step}
                      type="button"
                      onClick={s.onClick}
                      className={`lifecycle-step ${s.done ? "is-done" : ""}`}
                    >
                      <div className="lifecycle-step-head">
                        <span className="lifecycle-step-title">{s.step}</span>
                      </div>
                      <div className="lifecycle-step-desc">{s.desc}</div>
                    </button>
                  ),
                )}
              </div>
            </section>

            {/* 6-Source Discipline Scope Intake Flow */}
            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2 className="panel-title">Six-source scope intake into IMPACT Web</h2>
                  <p className="panel-subtitle">
                    Requests enter IMPACT Web from six discipline teams and merge into one candidate work list before DRB challenge and freeze. Click any discipline team to filter the Work requests table.
                  </p>
                </div>
                <span className="field-hint">
                  {workRequests.length - stats.acceptedCount} awaiting DRB approval
                </span>
              </div>
              <div className="panel-body intake-grid">
                {stats.bySource.map((row) => {
                  const pct = workRequests.length > 0 ? Math.round((row.count / workRequests.length) * 100) : 0;
                  return (
                    <button
                      key={row.sg}
                      type="button"
                      className="intake-card"
                      onClick={() => {
                        setFilterSource(row.sg);
                        setFilterArea("");
                        setActiveTab("work-requests");
                      }}
                    >
                      <div className="intake-head">
                        <span>{labelize(row.sg)}</span>
                        <span className="mono">{row.count} ({pct}%)</span>
                      </div>
                      <div className="intake-bar-track">
                        <div className="intake-bar-fill" style={{ width: `${Math.max(4, pct)}%` }} />
                      </div>
                      <div className="intake-meta">
                        {fmtNum(row.hours)} hrs · {fmtUsd(row.cost)}
                      </div>
                    </button>
                  );
                })}
              </div>
            </section>

            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2 className="panel-title">Scope freeze control</h2>
                  <p className="panel-subtitle">
                    Locking the work list creates an immutable Frozen Work List baseline from every request whose latest version holds a final DRB accept decision. Once frozen, direct edits close and all late scope must enter through Change requests (typical owner: TAR Manager).
                  </p>
                </div>
                <div className="action-row">
                  {isTarManagerCapable && !exercise?.frozen && (
                    <>
                      <button
                        type="button"
                        className="btn"
                        onClick={handleBulkAcceptCandidates}
                        disabled={workRequests.every((w) => w.drb_final_decision === "accept")}
                      >
                        Simulate DRB accept all
                      </button>
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={handleFreeze}
                        disabled={stats.acceptedCount === 0}
                      >
                        Freeze work list ({stats.acceptedCount} items)
                      </button>
                    </>
                  )}
                  {exercise?.frozen && (
                    <span className="status-text status-accepted">
                      Frozen as {exercise.freeze_id}
                    </span>
                  )}
                </div>
              </div>
            </section>

            <div className="two-col">
              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2 className="panel-title">Scope by plant area</h2>
                    <p className="panel-subtitle">Select an area to see its work requests.</p>
                  </div>
                </div>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Area</th>
                        <th className="num">Requests</th>
                        <th className="num">Hours</th>
                        <th className="num">Estimate</th>
                      </tr>
                    </thead>
                    <tbody>
                      {stats.byArea.map((row) => (
                        <tr
                          key={row.area}
                          className="clickable"
                          onClick={() => {
                            setFilterArea(row.area);
                            setFilterSource("");
                            setActiveTab("work-requests");
                          }}
                        >
                          <td className="mono"><button type="button" className="row-action">{row.area}</button></td>
                          <td className="num">{fmtNum(row.count)}</td>
                          <td className="num">{fmtNum(row.hours)}</td>
                          <td className="num">{fmtUsd(row.cost)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2 className="panel-title">Scope by discipline team</h2>
                    <p className="panel-subtitle">Select a team to see its work requests.</p>
                  </div>
                </div>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Source group</th>
                        <th className="num">Requests</th>
                        <th className="num">Hours</th>
                        <th className="num">Estimate</th>
                      </tr>
                    </thead>
                    <tbody>
                      {stats.bySource.map((row) => (
                        <tr
                          key={row.sg}
                          className="clickable"
                          onClick={() => {
                            setFilterSource(row.sg);
                            setFilterArea("");
                            setActiveTab("work-requests");
                          }}
                        >
                          <td><button type="button" className="row-action">{labelize(row.sg)}</button></td>
                          <td className="num">{fmtNum(row.count)}</td>
                          <td className="num">{fmtNum(row.hours)}</td>
                          <td className="num">{fmtUsd(row.cost)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          </>
        )}

        {activeTab === "work-requests" && (
          <section className="panel">
            <div className="panel-header">
              <div>
                <h1 className="panel-title">Work requests</h1>
                <p className="panel-subtitle">
                  Equipment references are free-text entries submitted in IMPACT Web by discipline teams (Fixed Equipment, Rotating, Inspection, Operations, Projects, Instrumentation). Select any row to inspect or edit.
                </p>
              </div>
              <div className="action-row">
                {canCreateWr && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => { setFeedback(null); setShowNewWrModal(true); }}
                  >
                    + New work request
                  </button>
                )}
              </div>
            </div>

            <div className="toolbar">
              <input
                type="search"
                className="input search-input"
                aria-label="Search work requests"
                placeholder="Search ID, title, or equipment text..."
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
              />
              <select
                aria-label="Filter by area"
                className="select"
                value={filterArea}
                onChange={(e) => setFilterArea(e.target.value)}
              >
                <option value="">All areas ({workRequests.length})</option>
                {Array.from(new Set(workRequests.map((w) => w.area)))
                  .sort()
                  .map((a) => {
                    const cnt = workRequests.filter((w) => w.area === a).length;
                    return (
                      <option key={a} value={a}>
                        {a} ({cnt})
                      </option>
                    );
                  })}
              </select>
              <select
                aria-label="Filter by driver"
                className="select"
                value={filterDriver}
                onChange={(e) => setFilterDriver(e.target.value)}
              >
                <option value="">All drivers ({workRequests.length})</option>
                {DRIVERS.map((d) => ({ d, cnt: workRequests.filter((w) => w.driver === d).length }))
                  .filter(({ d, cnt }) => cnt > 0 || filterDriver === d)
                  .map(({ d, cnt }) => (
                    <option key={d} value={d}>
                      {labelize(d)} ({cnt})
                    </option>
                  ))}
              </select>
              <select
                aria-label="Filter by discipline team"
                className="select"
                value={filterSource}
                onChange={(e) => setFilterSource(e.target.value)}
              >
                <option value="">All discipline teams ({workRequests.length})</option>
                {SOURCE_GROUPS.map((sg) => ({ sg, cnt: workRequests.filter((w) => w.source_group === sg).length }))
                  .filter(({ sg, cnt }) => cnt > 0 || filterSource === sg)
                  .map(({ sg, cnt }) => (
                    <option key={sg} value={sg}>
                      {labelize(sg)} ({cnt})
                    </option>
                  ))}
              </select>
              <select
                aria-label="Filter by status"
                className="select"
                value={filterStatus}
                onChange={(e) => setFilterStatus(e.target.value)}
              >
                <option value="">All statuses ({workRequests.length})</option>
                {(["candidate", "accepted", "deferred", "rejected", "screened_out", "deleted"] as const)
                  .map((st) => ({ st, cnt: workRequests.filter((w) => w.status === st).length }))
                  .filter(({ st, cnt }) => cnt > 0 || filterStatus === st)
                  .map(({ st, cnt }) => (
                    <option key={st} value={st}>
                      {labelize(st)} ({cnt})
                    </option>
                  ))}
              </select>
              {(filterArea || filterDriver || filterSource || filterStatus || searchText) && (
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    setSearchText("");
                    setFilterArea("");
                    setFilterDriver("");
                    setFilterSource("");
                    setFilterStatus("");
                  }}
                >
                  Clear filters
                </button>
              )}
              <span className="field-hint" style={{ marginLeft: "auto" }}>
                Showing {filteredWrs.length} of {workRequests.length}
              </span>
            </div>

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Request ID</th>
                    <th>Title</th>
                    <th>Equipment text</th>
                    <th>Area</th>
                    <th>Source group</th>
                    <th className="num">RIPT</th>
                    <th className="num">Hours</th>
                    <th className="num">Cost</th>
                    <th>Status</th>
                    <th className="num">Ver</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredWrs.map((wr) => (
                    <tr
                      key={wr.id}
                      className={`clickable ${selectedWr?.id === wr.id ? "selected-row" : ""}`}
                      onClick={() => { setFeedback(null); setSelectedWr(wr); }}
                    >
                      <td className="mono mono-id"><button type="button" className="row-action" aria-haspopup="dialog">{wr.id}</button></td>
                      <td>
                        <div>{wr.title}</div>
                        <div className="wr-flags">
                          {wr.critical_path && (
                            <span className="inline-flag flag-critical" title="On R-5101/R-5102 catalyst reload critical path">
                              Critical path
                            </span>
                          )}
                          {wr.lookback_temp_repair_id && (
                            <span className="inline-flag flag-lock" title="2025 Phase 7 Lookback temporary repair expiry lock">
                              Lookback {wr.lookback_temp_repair_id}
                            </span>
                          )}
                          {wr.ifc_gate_status === "missing_ifc_warning" && (
                            <span className="inline-flag flag-warn" title="Capital tie-in missing T-18 Issued-for-Construction drawings">
                              Missing T-18 IFC
                            </span>
                          )}
                          {wr.ifc_gate_status === "ifc_verified" && (
                            <span className="inline-flag flag-ok" title="Capital tie-in T-18 IFC drawings verified">
                              T-18 IFC verified
                            </span>
                          )}
                          {wr.nii_candidate && (
                            <span className="inline-flag flag-info" title="Check operating evidence before considering non-intrusive inspection">
                              NII review flag
                            </span>
                          )}
                          {wr.requires_downtime === false && (
                            <span className="inline-flag flag-warn" title="Can execute online outside the TAR shutdown window">
                              Online candidate
                            </span>
                          )}
                          {wr.needs_re_review && (
                            <span className="status-text status-stale">Needs re-review</span>
                          )}
                        </div>
                      </td>
                      <td className="mono">{wr.equipment_text}</td>
                      <td className="mono">{wr.area}</td>
                      <td>{labelize(wr.source_group)}</td>
                      <td className="num">{wr.ript_score}</td>
                      <td className="num">{fmtNum(wr.estimate_hours)}</td>
                      <td className="num">{fmtUsd(wr.estimate_cost_usd)}</td>
                      <td>
                        <span className={`status-text status-${wr.status}`}>
                          {labelize(wr.status)}
                        </span>
                      </td>
                      <td className="num mono">v{wr.version}</td>
                    </tr>
                  ))}
                  {filteredWrs.length === 0 && (
                    <tr>
                      <td colSpan={10} style={{ textAlign: "center", padding: 24 }}>
                        No work requests match the current filters.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {activeTab === "review-queue" && (
          <section className="panel">
            <div className="panel-header">
              <div>
                <h1 className="panel-title">Review queue</h1>
                <p className="panel-subtitle">
                  Decisions attach to the request version shown. Editing a request marks earlier
                  decisions stale and requires re-review before freeze.
                </p>
              </div>
              <div className="segmented" role="tablist" aria-label="Review stage">
                {(
                  [
                    ["fit_to_frame", "Fit to frame"],
                    ["challenge", "Challenge"],
                    ["drb", "DRB"],
                  ] as const
                ).map(([stage, label]) => (
                  <button
                    key={stage}
                    type="button"
                    role="tab"
                    aria-selected={reviewStage === stage}
                    className={reviewStage === stage ? "active" : ""}
                    onClick={() => setReviewStage(stage)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="toolbar">
              <input
                type="search"
                className="input search-input"
                aria-label="Search review queue"
                placeholder="Search ID, title, or equipment..."
                value={reviewSearch}
                onChange={(e) => setReviewSearch(e.target.value)}
              />
              <input
                type="text"
                className="input"
                style={{ minWidth: 260, flex: "1 1 260px" }}
                aria-label="Decision reason"
                placeholder="Decision rationale..."
                value={decisionReason}
                onChange={(e) => setDecisionReason(e.target.value)}
              />
              <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={onlyStale}
                  onChange={(e) => setOnlyStale(e.target.checked)}
                />
                Needs re-review only ({stats.staleCount})
              </label>
              {isTarManagerCapable && !exercise?.frozen && selectedReviewIds.length > 0 && (
                <button type="button" className="btn btn-primary" onClick={handleBulkSelectedAccept}>
                  Accept selected ({selectedReviewIds.length})
                </button>
              )}
              {isTarManagerCapable && !exercise?.frozen && (
                <>
                  <button
                    type="button"
                    className="btn"
                    onClick={handleBulkAcceptCandidates}
                    disabled={workRequests.every((w) => w.drb_final_decision === "accept")}
                    title="Typical owner: TAR Manager"
                  >
                    Simulate DRB accept all
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={handleFreeze}
                    disabled={stats.acceptedCount === 0}
                    title="Typical owner: TAR Manager"
                  >
                    Freeze work list ({stats.acceptedCount} accepted)
                  </button>
                </>
              )}
            </div>

            {!exercise?.frozen && (
              <div className="freeze-preview-bar">
                <span>
                  <strong>Freeze preview:</strong> {stats.acceptedCount} of {workRequests.length} work requests hold a current-version final DRB accept decision and will lock into the immutable baseline when frozen.
                </span>
                <span className="field-hint">
                  Typical owners: Fit-to-Frame (Planner/TAR Manager) · Challenge &amp; DRB Final / Freeze (TAR Manager) · DRB Rec. (DRB)
                </span>
              </div>
            )}

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    {isTarManagerCapable && !exercise?.frozen && <th style={{ width: 32 }}></th>}
                    <th>Request</th>
                    <th>Equipment text</th>
                    <th className="num">Ver</th>
                    <th className="num">Hours</th>
                    <th>Current decisions</th>
                    <th>Actions ({labelize(reviewStage)})</th>
                  </tr>
                </thead>
                <tbody>
                  {reviewRows.slice(0, 60).map((wr) => {
                    const stageDecisions = wr.decisions.filter((d) => d.stage === reviewStage);
                    const checked = selectedReviewIds.includes(wr.id);
                    return (
                      <tr key={wr.id}>
                        {isTarManagerCapable && !exercise?.frozen && (
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`Select ${wr.id}`}
                              checked={checked}
                              onChange={(e) =>
                                setSelectedReviewIds((prev) =>
                                  e.target.checked ? [...prev, wr.id] : prev.filter((id) => id !== wr.id),
                                )
                              }
                            />
                          </td>
                        )}
                        <td>
                          <div className="mono">{wr.id}</div>
                          <div>{wr.title}</div>
                          {wr.needs_re_review && (
                            <span className="status-text status-stale">Needs re-review</span>
                          )}
                        </td>
                        <td className="mono">{wr.equipment_text}</td>
                        <td className="num mono">v{wr.version}</td>
                        <td className="num">{fmtNum(wr.estimate_hours)}</td>
                        <td>
                          {stageDecisions.length === 0 && (
                            <span className="field-hint">No decision yet</span>
                          )}
                          {stageDecisions.map((d) => (
                            <div key={d.id} style={{ fontSize: 13 }}>
                              <span
                                className={`status-text ${d.stale ? "status-stale" : `status-${d.decision === "accept" ? "accepted" : d.decision}`}`}
                              >
                                {labelize(d.kind)}: {labelize(d.decision)} (v{d.request_version}
                                {d.stale ? ", stale" : ""})
                              </span>
                            </div>
                          ))}
                        </td>
                        <td>
                          {exercise?.frozen ? (
                            <span className="field-hint">Frozen</span>
                          ) : reviewStage === "drb" && role === "drb_member" ? (
                            <div className="action-row">
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => handleSingleDecision(wr, "drb", "recommendation", "accept")}
                              >
                                Recommend accept
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => handleSingleDecision(wr, "drb", "recommendation", "defer")}
                              >
                                Recommend defer
                              </button>
                            </div>
                          ) : reviewStage === "drb" && isTarManagerCapable ? (
                            <div className="action-row">
                              <button
                                type="button"
                                className="btn btn-sm btn-primary"
                                onClick={() => handleSingleDecision(wr, "drb", "final", "accept")}
                              >
                                Final accept
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => handleSingleDecision(wr, "drb", "final", "defer")}
                              >
                                Defer
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm btn-danger"
                                onClick={() => handleSingleDecision(wr, "drb", "final", "reject")}
                              >
                                Reject
                              </button>
                            </div>
                          ) : reviewStage === "fit_to_frame" && isPlannerCapable ? (
                            <div className="action-row">
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => handleSingleDecision(wr, "fit_to_frame", "final", "keep")}
                              >
                                Keep
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => handleSingleDecision(wr, "fit_to_frame", "final", "screen_out")}
                              >
                                Screen out
                              </button>
                            </div>
                          ) : reviewStage === "challenge" && isTarManagerCapable ? (
                            <div className="action-row">
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => handleSingleDecision(wr, "challenge", "final", "keep")}
                              >
                                Keep
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => handleSingleDecision(wr, "challenge", "final", "defer")}
                              >
                                Defer
                              </button>
                            </div>
                          ) : (
                            <span className="field-hint">
                              View only for {labelize(role)} {isDrbCapable ? "" : ""}
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {activeTab === "change-requests" && (
          <section className="panel">
            <div className="panel-header">
              <div>
                <h1 className="panel-title">Post-freeze change requests</h1>
                <p className="panel-subtitle">
                  All scope changes after freeze land here as pending requests for TAR Manager
                  approval, showing whether raised directly in IMPACT Web or via the digital twin.
                </p>
              </div>
              <div className="action-row">
                {canRaiseCr && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => setCrFormOpen((v) => !v)}
                  >
                    {crFormOpen ? "Close form" : "Raise change request"}
                  </button>
                )}
              </div>
            </div>

            {!exercise?.frozen && (
              <div className="panel-body">
                Change requests unlock after the TA Manager freezes the work list.
              </div>
            )}

            {crFormOpen && canRaiseCr && (
              <form className="panel-body" style={{ borderBottom: "1px solid var(--border-hairline)" }} onSubmit={handleRaiseChangeRequest}>
                <div className="form-grid">
                  <div className="field">
                    <label htmlFor="cr-type">Change type</label>
                    <select
                      id="cr-type"
                      className="select"
                      value={crType}
                      onChange={(e) => {
                        setCrType(e.target.value as "change" | "add" | "delete");
                        setCrTargetId("");
                      }}
                    >
                      <option value="change">Modify existing request</option>
                      <option value="add">Add new post-freeze work</option>
                      <option value="delete">Delete frozen request</option>
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="cr-target">Target work request</label>
                    <select
                      id="cr-target"
                      className="select"
                      disabled={crType === "add"}
                      required={crType !== "add"}
                      value={crTargetId}
                      onChange={(e) => setCrTargetId(e.target.value)}
                    >
                      <option value="">Select work request...</option>
                      {workRequests.map((w) => (
                        <option key={w.id} value={w.id}>
                          {w.id} (v{w.version}) - {w.title}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="cr-title">Title</label>
                    <input
                      id="cr-title"
                      required
                      className="input"
                      name="title" minLength={3} maxLength={240}
                      placeholder="Short change title"
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="cr-equip">Equipment text (free text)</label>
                    <input
                      id="cr-equip"
                      className="input"
                      name="equipment"
                      placeholder="e.g. C-5101 nozzle N3"
                    />
                  </div>
                </div>
                <div className="form-grid" key={`${crType}:${crTargetId}`}>
                  <div className="field">
                    <label htmlFor="cr-hours">Hours delta</label>
                    <input
                      id="cr-hours"
                      type="number"
                      className="input"
                      name="hours" required min={crType === "add" ? 1 : -2147483648} max={2147483647}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="cr-cost">Cost delta (USD)</label>
                    <input
                      id="cr-cost"
                      type="number"
                      className="input"
                      name="cost" required min={crType === "add" ? 0 : -2147483648} max={2147483647}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="cr-days">Schedule impact in days</label>
                    <input id="cr-days" type="number" className="input" name="days" required
                      min={crType === "add" ? 0 : undefined} step="any" />
                  </div>
                </div>
                {crType === "add" && <div className="form-grid">
                  <div className="field">
                    <label htmlFor="cr-area">Area</label>
                    <select
                      id="cr-area"
                      className="select"
                      name="area" required defaultValue=""
                    >
                      <option value="">Select area</option>
                      {AREAS.map((a) => (
                        <option key={a} value={a}>
                          {a}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="cr-source-group">Source group (new scope)</label>
                    <select
                      id="cr-source-group"
                      className="select"
                      disabled={Boolean(userSourceGroup)}
                      name="source" required defaultValue={userSourceGroup || ""}
                    >
                      <option value="">Select group</option>
                      {SOURCE_GROUPS.map((sg) => (
                        <option key={sg} value={sg}>
                          {labelize(sg)}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>}
                <div className="field">
                  <label style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                    <input type="checkbox" name="mandatory" />
                    Mandatory safety or regulatory change
                  </label>
                </div>
                <div className="field">
                  <label htmlFor="cr-reason">Justification</label>
                  <textarea
                    id="cr-reason"
                    required
                    rows={2}
                    className="textarea"
                    name="reason" minLength={3} maxLength={4000}
                    placeholder="Evidence and scope justification"
                  />
                </div>
                <div className="action-row">
                  <button type="submit" className="btn btn-primary" disabled={raisingChange}>
                    Submit change request
                  </button>
                  <button type="button" className="btn" onClick={() => setCrFormOpen(false)}>
                    Cancel
                  </button>
                </div>
              </form>
            )}

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Change ID</th>
                    <th>Target</th>
                    <th>Type</th>
                    <th>Title and reason</th>
                    <th className="num">Hours delta</th>
                    <th className="num">Base ver</th>
                    <th>Raised by</th>
                    <th>Raised via</th>
                    <th>Status</th>
                    <th>Decision</th>
                  </tr>
                </thead>
                <tbody>
                  {changeRequests.map((cr) => (
                    <tr key={cr.id}>
                      <td className="mono mono-id">{cr.id}</td>
                      <td className="mono mono-id">{cr.request_id ?? "New scope"}</td>
                      <td>{labelize(cr.change_type)}</td>
                      <td>
                        <div style={{ fontWeight: 500 }}>{cr.title}</div>
                        <div className="field-hint">{cr.reason}</div>
                        <div className="field-hint">Estimate · {fmtUsd(cr.cost_delta_usd)} · {cr.schedule_impact_days} days</div>
                      </td>
                      <td className="num">
                        {cr.hours_delta >= 0 ? `+${fmtNum(cr.hours_delta)}` : fmtNum(cr.hours_delta)}
                      </td>
                      <td className="num mono">v{cr.base_version}</td>
                      <td>{cr.raised_by_name}</td>
                      <td>
                        <span className={cr.raised_via === "twin" ? "provenance-twin" : ""}>
                          {cr.raised_via === "twin" ? "Digital twin" : "IMPACT Web"}
                        </span>
                      </td>
                      <td>
                        <span className={`status-text status-${cr.status}`}>{labelize(cr.status)}</span>
                      </td>
                      <td>
                        {cr.status === "pending" && isTarManagerCapable ? (
                          <div className="action-row">
                            <button
                              type="button"
                              className="btn btn-sm btn-primary"
                              onClick={() => handleDecideChangeRequest(cr, "approved")}
                            >
                              Approve
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              onClick={() => handleDecideChangeRequest(cr, "rejected")}
                            >
                              Reject
                            </button>
                          </div>
                        ) : (
                          <span className="field-hint">{cr.decision_reason || "Awaiting TA Manager"}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                  {changeRequests.length === 0 && (
                    <tr>
                      <td colSpan={10} style={{ textAlign: "center", padding: 24 }}>
                        No change requests recorded yet.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {activeTab === "facilitator" && exercise && canUseTarControls && (
          <>
            <div className="page-head">
              <div>
                <h1 className="page-title">TAR Controls</h1>
                <p className="page-sub">
                  Manage rehearsal scenarios, advance the stage clock, assign turnaround roles, and trigger field events.
                </p>
              </div>
            </div>
            <FacilitatorConsole
              token={token}
              exercise={exercise}
              exercises={exercises}
              onSelectExercise={(nextId) => {
                selectExerciseId(nextId);
                void loadWorkspace(token, nextId);
              }}
              onRefreshWorkspace={() => loadWorkspace(token)}
              onFeedback={(msg) => setFeedback(msg)}
            />
          </>
        )}
      </main>

      {guideOpen && (
        <WorkflowGuideModal
          onClose={() => setGuideOpen(false)}
          onJumpTab={(t) => setActiveTab(t)}
          twinUrl={`/twin/?exercise=${encodeURIComponent(exerciseId)}`}
        />
      )}

      {selectedWr && (
        <WorkRequestDrawer
          notice={notice}
          wr={selectedWr}
          epoch={exercise?.epoch ?? 1}
          editable={canEditWr(selectedWr)}
          frozen={Boolean(exercise?.frozen)}
          token={token}
          onClose={() => setSelectedWr(null)}
          onOpenDocs={(reqId) => {
            setDocsInitReqId(reqId);
            setDocsInitTag("");
            setDocsOpen(true);
          }}
          onSaved={async (msg) => {
            await loadWorkspace(token);
            setFeedback({ kind: "success", text: msg });
          }}
          onError={(msg) => setFeedback({ kind: "error", text: msg })}
        />
      )}

      {showNewWrModal && (
        <NewWorkRequestDrawer
          notice={notice}
          exerciseId={exerciseId}
          epoch={exercise?.epoch ?? 1}
          token={token}
          defaultSourceGroup={userSourceGroup ?? "fixed_equipment"}
          lockSourceGroup={role === "source_group" && Boolean(userSourceGroup)}
          onClose={() => setShowNewWrModal(false)}
          onCreated={async (created) => {
            setShowNewWrModal(false);
            await loadWorkspace(token);
            setSelectedWr(created);
            setFeedback({ kind: "success", text: `Created work request ${created.id}.` });
          }}
          onError={(msg) => setFeedback({ kind: "error", text: msg })}
        />
      )}
      {docsOpen && (
        <SupportingDocsDrawer
          token={token}
          initialTag={docsInitTag}
          initialRequestId={docsInitReqId}
          onClose={() => setDocsOpen(false)}
        />
      )}
    </div>
  );
}

function useRequestDraft(onClose: () => void) {
  const dirty = useRef(false);
  const canDiscard = () => !dirty.current || window.confirm("Discard unsaved changes to this work request?");
  return {
    changed: () => { dirty.current = true; },
    saved: () => { dirty.current = false; },
    close: () => { if (canDiscard()) onClose(); },
    canDiscard,
  };
}

function WorkRequestDrawer({
  notice,
  wr,
  epoch,
  editable,
  frozen,
  token,
  onClose,
  onOpenDocs,
  onSaved,
  onError,
}: {
  wr: WorkRequestItem;
  epoch: number;
  editable: boolean;
  frozen: boolean;
  token: string | null;
  notice: React.ReactNode;
  onClose: () => void;
  onOpenDocs: (reqId: string) => void;
  onSaved: (msg: string) => Promise<void>;
  onError: (msg: string) => void;
}) {
  const draft = useRequestDraft(onClose);
  const [title, setTitle] = useState(wr.title);
  const [equipmentText, setEquipmentText] = useState(wr.equipment_text);
  const [description, setDescription] = useState(wr.description);
  const [area, setArea] = useState(wr.area);
  const [driver, setDriver] = useState(wr.driver);
  const [riptScore, setRiptScore] = useState(String(wr.ript_score));
  const [requiresDowntime, setRequiresDowntime] = useState<boolean>(wr.requires_downtime !== false);
  const [crafts, setCrafts] = useState<Record<string, number>>(() => ({
    ...Object.fromEntries(Object.keys(CRAFT_RATES).map((k) => [k, 0])),
    ...wr.estimate_hours_by_craft,
  }));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setTitle(wr.title);
    setEquipmentText(wr.equipment_text);
    setDescription(wr.description);
    setArea(wr.area);
    setDriver(wr.driver);
    setRiptScore(String(wr.ript_score));
    setRequiresDowntime(wr.requires_downtime !== false);
    setCrafts({
      ...Object.fromEntries(Object.keys(CRAFT_RATES).map((k) => [k, 0])),
      ...wr.estimate_hours_by_craft,
    });
  }, [wr]);

  const previewTotals = useMemo(() => {
    let hrs = 0;
    let cost = 0;
    for (const [k, v] of Object.entries(crafts)) {
      const n = Math.max(0, Number(v) || 0);
      hrs += n;
      cost += n * (CRAFT_RATES[k] ?? 235);
    }
    return { hrs, cost };
  }, [crafts]);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      const nonZeroCrafts = Object.fromEntries(
        Object.entries(crafts).filter(([, v]) => (Number(v) || 0) > 0),
      );
      const updated = await apiFetch<WorkRequestItem>(
        `/api/v1/work-requests/${wr.id}?exercise_id=${wr.exercise_id}`,
        token,
        {
          method: "PATCH",
          headers: { "X-Exercise-Epoch": String(epoch) },
          body: JSON.stringify({
            version: wr.version,
            title: title.trim(),
            equipment_text: equipmentText.trim(),
            description: description.trim(),
            area,
            driver,
            ript_score: Number(riptScore),
            requires_downtime: requiresDowntime,
            estimate_hours_by_craft: nonZeroCrafts,
          }),
        },
      );
      draft.saved();
      await onSaved(`Saved ${updated.id} (now v${updated.version}).`);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Could not save work request");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog className="drawer-backdrop" label={`Work request ${wr.id}`} descriptionId="request-status" onClose={draft.close}>
      <div className="drawer">
        <div className="drawer-header">
          <div>
            <div className="mono" style={{ fontWeight: 600 }}>
              {wr.id} · v{wr.version} · {labelize(wr.status)}
            </div>
            <div className="field-hint">
              Source group: {labelize(wr.source_group)} · Category: {wr.category}
            </div>
            {wr.needs_re_review && (
              <div className="status-text status-stale">
                Prior review decision is stale. Re-review required before freeze.
              </div>
            )}
          </div>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => onOpenDocs(wr.id)}
            >
              Documents
            </button>
            <a
              className="twin-link"
              onClick={(event) => {
                if (!event.metaKey && !event.ctrlKey && !event.shiftKey && !draft.canDiscard()) event.preventDefault();
              }}
              href={`/twin/?exercise=${encodeURIComponent(wr.exercise_id)}&request=${encodeURIComponent(wr.id)}`}
            >
              View in twin
            </a>
            <button type="button" className="btn btn-sm" onClick={draft.close}>
              Close
            </button>
          </div>
        </div>

        {notice}
        <form className="drawer-body" onChange={draft.changed} onSubmit={handleSave}>
          <div className="wr-governance-box">
            <div className="wr-gov-grid">
              <div>
                <span className="field-hint">API 571 damage mechanism</span>
                <div className="gov-val">{wr.damage_mechanism || "General mechanical / none"}</div>
              </div>
              <div>
                <span className="field-hint">API 580/581 RBI tier</span>
                <div className="gov-val">
                  {labelize(wr.rbi_tier || "medium")}
                  {wr.nii_candidate ? " · NII review flag" : ""}
                </div>
              </div>
              <div>
                <span className="field-hint">Critical path and lookback lock</span>
                <div className="gov-val">
                  {wr.critical_path ? "Critical path (R-5101/R-5102)" : "Non-critical path"}
                  {wr.lookback_temp_repair_id ? ` · Locked (${wr.lookback_temp_repair_id})` : ""}
                </div>
              </div>
              <div>
                <span className="field-hint">T-18 capital IFC gate · 2025 hours</span>
                <div className="gov-val mono">
                  {wr.ifc_gate_status === "missing_ifc_warning"
                    ? "Missing T-18 IFC"
                    : wr.ifc_gate_status === "ifc_verified"
                      ? "T-18 IFC verified"
                      : "N/A"}
                  {" · "}
                  2025: {wr.prior_tar_2025_hours ? `${fmtNum(wr.prior_tar_2025_hours)} h` : "new in 2028"}
                </div>
              </div>
              {[
                ["Work package", wr.work_package_id],
                ["Schedule activity", wr.schedule_activity_id],
              ].map(([label, value]) => value?.trim() && (
                <div key={label}>
                  <span className="field-hint">{label}</span>
                  <div className="gov-val mono">{value}</div>
                </div>
              ))}
            </div>
          </div>
          <div className="field">
            <label htmlFor="edit-title">Title</label>
            <input
              id="edit-title"
              className="input"
              disabled={!editable}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="edit-equipment">Equipment text (free text, no catalog lookup)</label>
            <input
              id="edit-equipment"
              className="input mono"
              disabled={!editable}
              value={equipmentText}
              onChange={(e) => setEquipmentText(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="edit-desc">Scope description</label>
            <textarea
              id="edit-desc"
              rows={3}
              className="textarea"
              disabled={!editable}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          <div className="form-grid">
            <div className="field">
              <label htmlFor="edit-area">Area</label>
              <select
                id="edit-area"
                className="select"
                disabled={!editable}
                value={area}
                onChange={(e) => setArea(e.target.value)}
              >
                {AREAS.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="edit-driver">Driver</label>
              <select
                id="edit-driver"
                className="select"
                disabled={!editable}
                value={driver}
                onChange={(e) => setDriver(e.target.value)}
              >
                {DRIVERS.map((d) => (
                  <option key={d} value={d}>
                    {labelize(d)}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="edit-ript">RIPT score (1 to 25)</label>
              <input
                id="edit-ript"
                type="number"
                min={1}
                max={25}
                className="input"
                disabled={!editable}
                value={riptScore}
                onChange={(e) => setRiptScore(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="edit-downtime">Downtime test (Fit-to-Frame)</label>
              <select
                id="edit-downtime"
                className="select"
                disabled={!editable}
                value={requiresDowntime ? "yes" : "no"}
                onChange={(e) => setRequiresDowntime(e.target.value === "yes")}
              >
                <option value="yes">Requires TAR shutdown downtime</option>
                <option value="no">Can execute online (screen-out candidate)</option>
              </select>
            </div>
            <div className="field">
              <label>Calculated total</label>
              <div style={{ paddingTop: 6, fontWeight: 600 }} className="mono">
                {fmtNum(previewTotals.hrs)} hrs · {fmtUsd(previewTotals.cost)}
              </div>
            </div>
          </div>

          <div className="field">
            <label>Craft hours breakdown</label>
            <div className="craft-grid">
              {Object.keys(CRAFT_RATES).map((craft) => (
                <div className="craft-row" key={craft}>
                  <label htmlFor={`craft-${craft}`}>{labelize(craft)}</label>
                  <input
                    id={`craft-${craft}`}
                    type="number"
                    min={0}
                    className="input"
                    disabled={!editable}
                    value={crafts[craft] ?? 0}
                    onChange={(e) =>
                      setCrafts((prev) => ({ ...prev, [craft]: Math.max(0, Number(e.target.value) || 0) }))
                    }
                  />
                </div>
              ))}
            </div>
          </div>

          <div className="drawer-footer" style={{ margin: "16px -20px -32px" }}>
            <span className="field-hint">
              {frozen
                ? "Work list is frozen. Use Change requests to modify scope."
                : editable
                  ? "Saving creates a new version."
                  : "Read-only for current role or source group."}
            </span>
            {editable && (
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? "Saving..." : "Save changes"}
              </button>
            )}
          </div>
        </form>
      </div>
    </Dialog>
  );
}

function NewWorkRequestDrawer({
  notice,
  exerciseId,
  epoch,
  token,
  defaultSourceGroup,
  lockSourceGroup,
  onClose,
  onCreated,
  onError,
}: {
  exerciseId: string;
  epoch: number;
  token: string | null;
  defaultSourceGroup: string;
  lockSourceGroup: boolean;
  notice: React.ReactNode;
  onClose: () => void;
  onCreated: (wr: WorkRequestItem) => Promise<void>;
  onError: (msg: string) => void;
}) {
  const draft = useRequestDraft(onClose);
  const [title, setTitle] = useState("");
  const [equipmentText, setEquipmentText] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState(CATEGORIES[0]);
  const [driver, setDriver] = useState("inspection");
  const [sourceGroup, setSourceGroup] = useState(defaultSourceGroup);
  const [area, setArea] = useState("510-C");
  const [riptScore, setRiptScore] = useState("15");
  const [requiresDowntime, setRequiresDowntime] = useState(true);
  const [boilermakerHrs, setBoilermakerHrs] = useState("120");
  const [pipefitterHrs, setPipefitterHrs] = useState("40");
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    try {
      const crafts: Record<string, number> = {};
      if (Number(boilermakerHrs) > 0) crafts.boilermaker = Number(boilermakerHrs);
      if (Number(pipefitterHrs) > 0) crafts.pipefitter = Number(pipefitterHrs);
      const created = await apiFetch<WorkRequestItem>("/api/v1/work-requests", token, {
        method: "POST",
        headers: { "X-Exercise-Epoch": String(epoch) },
        body: JSON.stringify({
          exercise_id: exerciseId,
          event_id: "TAR-5A-2028",
          title: title.trim(),
          description: description.trim(),
          equipment_text: equipmentText.trim(),
          category,
          driver,
          source_group: sourceGroup,
          area,
          ript_score: Number(riptScore),
          requires_downtime: requiresDowntime,
          estimate_hours_by_craft: crafts,
        }),
      });
      await onCreated(created);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Could not create work request");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog className="drawer-backdrop" label="New work request" onClose={draft.close}>
      <div className="drawer">
        <div className="drawer-header">
          <div>
            <h2 className="panel-title">New work request</h2>
            <div className="field-hint">Equipment field accepts free text; synthetic Unit 5A names only.</div>
          </div>
          <button type="button" className="btn btn-sm" onClick={draft.close}>
            Close
          </button>
        </div>

        {notice}
        <form className="drawer-body" onChange={draft.changed} onSubmit={handleSubmit}>
          <div className="field">
            <label htmlFor="new-title">Title</label>
            <input
              id="new-title"
              required
              className="input"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Inspect E-5101B channel head gasket face"
            />
          </div>
          <div className="field">
            <label htmlFor="new-equipment">Equipment text (free text)</label>
            <input
              id="new-equipment"
              required
              className="input mono"
              value={equipmentText}
              onChange={(e) => setEquipmentText(e.target.value)}
              placeholder="e.g. feed effluent exchanger middle shell"
            />
          </div>
          <div className="field">
            <label htmlFor="new-desc">Scope description</label>
            <textarea
              id="new-desc"
              required
              rows={3}
              className="textarea"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Describe turnaround scope, craft needs, and inspection basis"
            />
          </div>
          <div className="form-grid">
            <div className="field">
              <label htmlFor="new-category">Category</label>
              <select
                id="new-category"
                className="select"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              >
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="new-driver">Driver</label>
              <select
                id="new-driver"
                className="select"
                value={driver}
                onChange={(e) => setDriver(e.target.value)}
              >
                {DRIVERS.map((d) => (
                  <option key={d} value={d}>
                    {labelize(d)}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="new-source">Source group</label>
              <select
                id="new-source"
                className="select"
                disabled={lockSourceGroup}
                value={sourceGroup}
                onChange={(e) => setSourceGroup(e.target.value)}
              >
                {SOURCE_GROUPS.map((sg) => (
                  <option key={sg} value={sg}>
                    {labelize(sg)}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="new-area">Area</label>
              <select
                id="new-area"
                className="select"
                value={area}
                onChange={(e) => setArea(e.target.value)}
              >
                {AREAS.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="new-ript">RIPT score</label>
              <input
                id="new-ript"
                type="number"
                min={1}
                max={25}
                className="input"
                value={riptScore}
                onChange={(e) => setRiptScore(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="new-downtime">Downtime test</label>
              <select
                id="new-downtime"
                className="select"
                value={requiresDowntime ? "yes" : "no"}
                onChange={(e) => setRequiresDowntime(e.target.value === "yes")}
              >
                <option value="yes">Requires TAR shutdown downtime</option>
                <option value="no">Can execute online (no unit outage)</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="new-bm">Boilermaker hours</label>
              <input
                id="new-bm"
                type="number"
                min={0}
                className="input"
                value={boilermakerHrs}
                onChange={(e) => setBoilermakerHrs(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="new-pf">Pipefitter hours</label>
              <input
                id="new-pf"
                type="number"
                min={0}
                className="input"
                value={pipefitterHrs}
                onChange={(e) => setPipefitterHrs(e.target.value)}
              />
            </div>
          </div>
          <div className="drawer-footer" style={{ margin: "16px -20px -32px" }}>
            <button type="button" className="btn" onClick={draft.close}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Creating..." : "Create work request"}
            </button>
          </div>
        </form>
      </div>
    </Dialog>
  );
}
