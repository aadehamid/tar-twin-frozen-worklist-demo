import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { twinApi } from "../api";
import type { DiscoveryCaseRecord, DiscoveryRiskResponse, JobPacksResponse, WorkPackageRecord } from "../types";
import { OrderSources } from "./OrderSources";
import { useRead } from "../decisionData";
import { PlotlyChart } from "./PlotlyChart";

interface JobPacksRiskViewProps {
  onOpenPid: (sheet: string) => void;
  selectedTag: string;
  shift: number;
  asOfMonth: string;
  setAsOfMonth: (month: string) => void;
  exerciseId: string;
  token: string | null;
  theme: "light" | "dark";
  onSelectTag: (tag: string) => void;
}

const MONTHS = [
  "T-12", "T-11", "T-10", "T-9", "T-8", "T-7", "T-6", "T-5", "T-4", "T-3", "T-2", "T-1", "T-0",
];

function fmtUsd(val: number): string {
  return `$${Math.round(val).toLocaleString("en-US")}`;
}

type ReviewAction = "comment" | "acknowledge_revision" | "flag_field_constraint";

// Keep drafts in this view only. A response for an older save cannot clear
// edits made while it was in flight or attach them to a different revision.
function useDraft<T extends object>(key: string, initial: T) {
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

export function JobPacksRiskView({ onOpenPid, asOfMonth, setAsOfMonth, selectedTag, shift, exerciseId, token, theme, onSelectTag }: JobPacksRiskViewProps) {
  const [jobPacksState, setJobPacksState] = useState<{ key: string; data: JobPacksResponse } | null>(null);
  const [riskState, setRiskState] = useState<{ key: string; data: DiscoveryRiskResponse } | null>(null);
  const [execCasesState, setExecCasesState] = useState<{ key: string; cases: DiscoveryCaseRecord[] } | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ key: string; text: string; failed: boolean } | null>(null);

  const reqKey = `${exerciseId}:${asOfMonth}`;
  const reqKeyRef = useRef<string>(reqKey);
  const requestGenRef = useRef<number>(0);

  useEffect(() => {
    reqKeyRef.current = reqKey;
    requestGenRef.current += 1;
  }, [reqKey]);

  const loadAll = useCallback(async () => {
    const targetKey = `${exerciseId}:${asOfMonth}`;
    const gen = ++requestGenRef.current;
    setLoading(true);
    setLoadError(null);
    try {
      const [jp, dr, ec] = await Promise.all([
        twinApi.jobPacks(asOfMonth, exerciseId, token),
        twinApi.discoveryRisk(asOfMonth, exerciseId, token),
        asOfMonth === "T-0"
          ? twinApi.discoveryCases(exerciseId, token)
          : Promise.resolve({ unit_id: "5A", exercise_id: exerciseId, exercise_epoch: 1, cases: [] }),
      ]);
      if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
      setJobPacksState({ key: targetKey, data: jp });
      setRiskState({ key: targetKey, data: dr });
      setExecCasesState({ key: targetKey, cases: ec.cases });
      setLoading(false);
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
      setJobPacksState(null);
      setRiskState(null);
      setExecCasesState(null);
      setLoading(false);
      setLoadError(err instanceof Error ? err.message : "Failed to load Wave B job packs and discovery risk");
    }
  }, [asOfMonth, exerciseId, token]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const syncedJobPacks = jobPacksState && jobPacksState.key === reqKey ? jobPacksState.data : null;
  const syncedRisk = riskState && riskState.key === reqKey ? riskState.data : null;
  const syncedExecCases = execCasesState && execCasesState.key === reqKey ? execCasesState.cases : [];
  const isHistoricalReadOnly = asOfMonth !== "T-0";

  const selectedPkg: WorkPackageRecord | null = useMemo(() => {
    if (!syncedJobPacks) return null;
    return syncedJobPacks.packages.find((p) => p.equipment_tag === selectedTag) ?? null;
  }, [syncedJobPacks, selectedTag]);

  const outside = selectedPkg?.planning_basis?.request_status === "outside_active_scope";
  const revisionLocked = outside || isHistoricalReadOnly;
  const permitPlan = useRead(selectedPkg?.planning_basis?.assignments ? reqKey : null,
    (signal) => twinApi.scheduleSimops(asOfMonth, exerciseId, token, signal));

  // A write can finish after a row switch. Keep its message with the originating pack,
  // even when the write creates a new revision and the old drafts no longer apply.
  const packKey = JSON.stringify([reqKey, syncedJobPacks?.exercise_epoch, selectedTag, selectedPkg?.package_id]);
  const currentNotice = notice?.key === packKey ? notice : null;
  const showMessage = (text: string, failed = false) => setNotice({ key: packKey, text, failed });
  const revision = JSON.stringify([packKey, selectedPkg?.current_revision?.revision_id]);
  const contractors = selectedPkg?.eligible_contractors ?? [];
  const [choice, choose] = useDraft(revision, { id: "" });
  const contractorId = contractors.find((item) => item.contractor_id === choice.id)?.contractor_id
    ?? contractors[0]?.contractor_id ?? "";
  const [{ contractorAction, contractorNote }, editReview, savedReview] = useDraft(`${revision}:${contractorId}`, {
    contractorAction: "flag_field_constraint" as ReviewAction, contractorNote: "",
  });
  const [draft, editCase, savedCase] = useDraft(revision, {
    caseTag: selectedTag, caseShift: shift, caseApiPart: "",
    kitCode: "", caseHours: "", caseCost: "", caseSummary: "",
  });
  const { caseTag, caseShift, caseApiPart, caseHours, caseCost, caseSummary } = draft;

  // Filter If-Found kits strictly to kits matching the chosen discovery equipment tag and API 579 part
  const matchingKitsForCase = useMemo(() => {
    if (!syncedRisk) return [];
    return syncedRisk.if_found_kits.filter(
      (k) =>
        k.equipment_tags.includes(caseTag.trim()) &&
        k.supported_api_579_parts.includes(caseApiPart),
    );
  }, [syncedRisk, caseTag, caseApiPart]);

  const caseKitCode = matchingKitsForCase.find((k) => k.item_code === draft.kitCode)?.item_code ?? "";
  const canLogCase = !isHistoricalReadOnly && caseSummary.trim().length >= 5 && caseTag.trim() !== ""
    && caseHours !== "" && caseCost !== "" && syncedRisk?.valid_api_579_parts.includes(caseApiPart);

  function replacePackageIfCurrent(targetKey: string, gen: number, updated: WorkPackageRecord) {
    if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
    setJobPacksState((prev) => {
      if (!prev || prev.key !== targetKey) return prev;
      return {
        ...prev,
        data: {
          ...prev.data,
          packages: prev.data.packages.map((p) => (p.package_id === updated.package_id ? updated : p)),
        },
      };
    });
  }

  async function handleSimulateScopeEdit() {
    if (!selectedPkg || !syncedJobPacks || revisionLocked) return;
    const targetKey = reqKey;
    const gen = ++requestGenRef.current;
    setNotice(null);
    try {
      const updated = await twinApi.recordJobPackScopeEdit(
        selectedPkg.package_id,
        {
          change_summary: `Added supplementary UT thickness grid on ${selectedPkg.equipment_tag} nozzles`,
          expected_epoch: syncedJobPacks.exercise_epoch,
        },
        asOfMonth,
        exerciseId,
        token,
      );
      replacePackageIfCurrent(targetKey, gen, updated);
      if (reqKeyRef.current === targetKey && requestGenRef.current === gen) {
        showMessage(
          `Recorded scope edit on ${selectedPkg.package_id}; revision ${updated.current_revision?.revision_id ?? "current"} is now stale.`,
        );
      }
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
      showMessage(err instanceof Error ? err.message : "Failed to record scope edit", true);
      void loadAll();
    }
  }

  async function handleIssueRevision() {
    if (!selectedPkg || !syncedJobPacks || revisionLocked) return;
    const targetKey = reqKey;
    const gen = ++requestGenRef.current;
    setNotice(null);
    try {
      const updated = await twinApi.createJobPackRevision(
        selectedPkg.package_id,
        {
          revision_note: "Issued refreshed immutable revision incorporating latest scope edits and P&ID redlines.",
          redline_summary: `Updated weld-zone redlines on ${selectedPkg.sheet || "U5A-PID-001"}`,
          expected_epoch: syncedJobPacks.exercise_epoch,
        },
        asOfMonth,
        exerciseId,
        token,
      );
      replacePackageIfCurrent(targetKey, gen, updated);
      if (reqKeyRef.current === targetKey && requestGenRef.current === gen) {
        showMessage(
          `Issued immutable ${updated.current_revision?.revision_id ?? "new revision"} for ${selectedTag}. The previous revision is archived.`,
        );
      }
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
      showMessage(err instanceof Error ? err.message : "Failed to issue new revision", true);
      void loadAll();
    }
  }

  async function handleSubmitContractorReview(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedPkg || !selectedPkg.current_revision || !syncedJobPacks || isHistoricalReadOnly) return;
    if (outside && contractorAction === "acknowledge_revision") return;
    if (!contractorId || contractorNote.trim().length < 3) return;
    const targetKey = reqKey;
    const gen = ++requestGenRef.current;
    setNotice(null);
    try {
      const updated = await twinApi.addContractorReview(
        selectedPkg.package_id,
        {
          contractor_id: contractorId,
          action: contractorAction,
          note: contractorNote.trim(),
          expected_revision_id: selectedPkg.current_revision.revision_id,
          expected_epoch: syncedJobPacks.exercise_epoch,
        },
        asOfMonth,
        exerciseId,
        token,
      );
      replacePackageIfCurrent(targetKey, gen, updated);
      if (reqKeyRef.current === targetKey && requestGenRef.current === gen) {
        savedReview();
        showMessage(`Logged ${contractorAction.replaceAll("_", " ")} from ${contractorId} on ${selectedPkg.package_id}.`);
      }
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
      showMessage(err instanceof Error ? err.message : "Failed to submit contractor review", true);
      void loadAll();
    }
  }

  async function handleLogDiscoveryCase(e: React.FormEvent) {
    e.preventDefault();
    if (!syncedRisk || !canLogCase) return;
    const targetKey = reqKey;
    const gen = ++requestGenRef.current;
    setNotice(null);
    try {
      const created = await twinApi.logDiscoveryCase(
        {
          equipment_tag: caseTag.trim(),
          shift_number: caseShift,
          finding_summary: caseSummary.trim(),
          api_579_part: caseApiPart,
          if_found_kit_code: caseKitCode || null,
          estimated_additional_hours: Number(caseHours),
          estimated_additional_cost_usd: Number(caseCost),
          expected_epoch: syncedRisk.exercise_epoch,
        },
        exerciseId,
        token,
      );
      if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
      savedCase();
      const freshCases = await twinApi.discoveryCases(exerciseId, token);
      if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
      setExecCasesState({ key: targetKey, cases: freshCases.cases });
      showMessage(
        `Logged ${created.case_id} on ${created.equipment_tag} (shift ${created.shift_number}) pending engineering disposition.`,
      );
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey || requestGenRef.current !== gen) return;
      showMessage(err instanceof Error ? err.message : "Failed to log discovery case", true);
    }
  }

  // High-contrast theme-aware palettes (>= 4.5:1 on both dark #202226 and light #ffffff backgrounds)
  const palette = useMemo(
    () =>
      theme === "light"
        ? {
            danger: "#b91c1c",
            warning: "#92400e",
            ok: "#065f46",
            info: "#0369a1",
            curve: "#1d4ed8",
            marker: "#9a3412",
          }
        : {
            danger: "#f87171",
            warning: "#fbbf24",
            ok: "#34d399",
            info: "#38bdf8",
            curve: "#38bdf8",
            marker: "#fbbf24",
          },
    [theme],
  );

  const poChartData = useMemo(() => {
    if (!syncedJobPacks) return [];
    const pos = syncedJobPacks.erp_readiness.purchase_orders.filter((p) => p.days_slack_to_tar_start !== null);
    if (pos.length === 0) return [];
    const labels = pos.map((p) => `${p.equipment_tag} (${p.po_number.slice(-4)})`);
    const slacks = pos.map((p) => p.days_slack_to_tar_start);
    const texts = pos.map((p) => {
      if (p.slips_past_tar_start && (p.days_slack_to_tar_start ?? 0) === 0) {
        return `LATE (<1d slip) | ${p.kitting_status}`;
      }
      if (p.slips_past_tar_start) {
        return `LATE (${p.days_slack_to_tar_start}d) | ${p.kitting_status}`;
      }
      if (p.feasibility_status === "pending_technical_substitution") {
        return `TECH SUB HOLD | ${p.days_slack_to_tar_start ?? "n/a"}d`;
      }
      return `${p.kitting_status} (${p.days_slack_to_tar_start ?? "n/a"}d)`;
    });
    const colors = pos.map((p) =>
      p.feasibility_status === "critical_slip_past_tar_start"
        ? palette.danger
        : p.feasibility_status === "pending_technical_substitution"
          ? palette.warning
          : p.kitting_status === "Kitted"
            ? palette.ok
            : palette.info,
    );
    return [
      {
        type: "bar",
        orientation: "h",
        name: "Days until the planned start",
        y: labels,
        x: slacks,
        text: texts,
        textposition: "auto",
        marker: { color: colors },
      },
    ];
  }, [syncedJobPacks, palette]);

  const poChartLayout = useMemo(
    () => ({
      title: { text: "Delivery dates relative to the planned start", font: { size: 13 } },
      xaxis: { title: { text: "Days before (+) or after (-) TAR start" }, zeroline: true },
      margin: { t: 40, r: 24, b: 48, l: 125 },
    }),
    [],
  );

  const sCurveData = useMemo(() => {
    if (!syncedRisk) return [];
    const pts = syncedRisk.monte_carlo.s_curve_points;
    const mc = syncedRisk.monte_carlo;
    return [
      {
        type: "scatter",
        mode: "lines+markers",
        name: "Discovery cost S-curve",
        x: pts.map((p) => p.discovery_cost_usd),
        y: pts.map((p) => p.percentile),
        line: { color: palette.curve, width: 2.5 },
        marker: { size: 5, color: palette.curve },
      },
      {
        type: "scatter",
        mode: "markers+text",
        name: "P50 / P80 / P90 targets",
        x: [mc.p50_cost_usd, mc.p80_cost_usd, mc.p90_cost_usd],
        y: [50, 80, 90],
        text: [`P50 ${fmtUsd(mc.p50_cost_usd)}`, `P80 ${fmtUsd(mc.p80_cost_usd)}`, `P90 ${fmtUsd(mc.p90_cost_usd)}`],
        textposition: "top left",
        marker: { color: palette.marker, size: 9 },
      },
    ];
  }, [syncedRisk, palette]);

  const sCurveLayout = useMemo(
    () => ({
      title: { text: "AACE RP 112R-20 / 41R-08 Monte Carlo discovery S-curve", font: { size: 13 } },
      xaxis: { title: { text: "Probabilistic discovery cost allowance (USD)" } },
      yaxis: { title: { text: "Cumulative probability (%)" }, range: [0, 105] },
      legend: { orientation: "h", y: -0.24 },
    }),
    [],
  );

  return (
    <section className="wave-a-workspace" aria-label="Job packs, ERP readiness, and discovery risk">
      <div className="wave-a-header">
        <div>
          <h2>Job packs, ERP long-lead materials, and discovery risk</h2>
          <p className="wave-a-sub">
            {syncedJobPacks?.readiness_policy_note ||
              "Versioned work packages, ERPNext long-lead tracking, role-owned Cold Eyes gates, and Monte Carlo discovery risk."}
          </p>
        </div>

        <div className="wave-a-controls">
          <label className="wave-a-field">
            <span>Cutoff month</span>
            <select aria-label="Wave B cutoff month" value={asOfMonth} onChange={(e) => setAsOfMonth(e.target.value)}>
              {MONTHS.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      {isHistoricalReadOnly && (
        <div className="wave-a-advisory-box">
          Historical replay ({asOfMonth}) is read-only to preserve INFO-001 cutoff invariance. Switch cutoff back to T-0 to record edits, revisions, contractor reviews, or execution discovery cases.
        </div>
      )}

      {loadError && <div className="notice err" role="alert">{loadError}</div>}
      {currentNotice && (
        <div className={currentNotice.failed ? "notice err" : "wave-a-advisory-box"}
          role={currentNotice.failed ? "alert" : "status"}>
          {currentNotice.text}
        </div>
      )}
      {loading && !syncedJobPacks && <div className="wave-a-panel">Loading Unit 5A job packs and ERP readiness...</div>}

      {syncedJobPacks && syncedRisk && (
        <>
          <div className="wave-a-metrics" aria-label="ERP and Monte Carlo summary">
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">ERP source ({syncedJobPacks.erp_readiness.as_of_month})</span>
              <strong className="wave-a-metric-val">
                {syncedJobPacks.erp_readiness.envelope.data_mode === "ppc_live"
                  ? "PPC ERPNext live"
                  : "PPC unit5a-v2 projection"}
              </strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">Long-lead PO slips</span>
              <strong className="wave-a-metric-val tabular-nums">
                {syncedJobPacks.erp_readiness.summary.at_risk_slip_count == null
                  ? "Timing unverified"
                  : [syncedJobPacks.erp_readiness.summary.at_risk_slip_count, syncedJobPacks.erp_readiness.summary.po_count].join(" of ")}
              </strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">Base scope (Base bucket only)</span>
              <strong className="wave-a-metric-val tabular-nums">
                {fmtUsd(syncedRisk.deterministic_base_scope.planned_cost_usd)} ({syncedRisk.deterministic_base_scope.planned_hours} h)
              </strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">Discovery P50 / P80 ({syncedRisk.as_of_month})</span>
              <strong className="wave-a-metric-val tabular-nums">
                {fmtUsd(syncedRisk.monte_carlo.p50_cost_usd)} / {fmtUsd(syncedRisk.monte_carlo.p80_cost_usd)}
              </strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">Discovery P90 hours</span>
              <strong className="wave-a-metric-val tabular-nums">{syncedRisk.monte_carlo.p90_hours} h</strong>
            </div>
          </div>

          <div className="wave-a-charts-grid">
            <div className="wave-a-panel">
              <PlotlyChart
                data={poChartData}
                layout={poChartLayout}
                ariaLabel="ERP long-lead PO slack versus TAR start"
                height={320}
                theme={theme}
              />
              <div className="wave-a-psv-scroll">
                <table className="wave-a-table">
                  <thead>
                    <tr>
                      <th>PO</th>
                      <th>Asset</th>
                      <th>Status</th>
                      <th>Kitting</th>
                      <th>Feasibility</th>
                      <th>Slack (d)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {syncedJobPacks.erp_readiness.purchase_orders.map((po) => (
                      <tr key={po.po_number}>
                        <td>{po.po_number}</td>
                        <td>{po.equipment_tag}</td>
                        <td>{po.status}</td>
                        <td>{po.kitting_status}</td>
                        <td>
                          {po.slips_past_tar_start && (po.days_slack_to_tar_start ?? 0) === 0
                            ? "Late (sub-day slip)"
                            : po.feasibility_status.replaceAll("_", " ")}
                        </td>
                        <td className="tabular-nums">
                          {po.slips_past_tar_start && (po.days_slack_to_tar_start ?? 0) === 0
                            ? "<0d (late)"
                            : (po.days_slack_to_tar_start ?? "n/a")}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="wave-a-panel">
              <PlotlyChart
                data={sCurveData}
                layout={sCurveLayout}
                ariaLabel="Monte Carlo discovery cost S-curve"
                height={320}
                theme={theme}
              />
              <p className="wave-a-footnote">
                Seed {syncedRisk.monte_carlo.seed} ({syncedRisk.monte_carlo.trials} trials). Base scope (
                {fmtUsd(syncedRisk.deterministic_base_scope.planned_cost_usd)}, {syncedRisk.deterministic_base_scope.record_count} Base assets) is separated from historical 2025 Emergent (
                {fmtUsd(syncedRisk.historical_growth_buckets_2025.Emergent?.actual_cost_usd ?? 0)}) and Discovery (
                {fmtUsd(syncedRisk.historical_growth_buckets_2025.Discovery?.actual_cost_usd ?? 0)}) buckets.
              </p>
            </div>
          </div>

          <div className="wave-a-panel">
            <h3>Role-owned Cold Eyes readiness gates ({syncedJobPacks.as_of_month})</h3>
            <p className="wave-a-footnote">
              Click any work package row to inspect its immutable revisions, BOM coverage, technical substitutions, and EPG contractor review lane.
            </p>
            <div className="wave-a-table-wrap">
              <table className="wave-a-table">
                <thead>
                  <tr>
                    <th>Package</th>
                    <th>Asset</th>
                    <th>Revision</th>
                    <th>Engineering basis</th>
                    <th>Materials & kitting</th>
                    <th>Operations LOTO</th>
                    <th>Safety & MOC</th>
                  </tr>
                </thead>
                <tbody>
                  {syncedJobPacks.packages.map((pkg) => {
                    const g = Object.fromEntries(pkg.cold_eyes_gates.map((x) => [x.gate_id, x]));
                    return (
                      <tr
                        key={pkg.package_id}
                        className={selectedPkg?.package_id === pkg.package_id ? "is-selected-row" : ""}
                        onClick={() => onSelectTag(pkg.equipment_tag)}
                      >
                        <td>
                          <button type="button" className="link" onClick={(e) => {
                            e.stopPropagation();
                            onSelectTag(pkg.equipment_tag);
                          }}>{pkg.package_id}</button>
                        </td>
                        <td>{pkg.equipment_tag}</td>
                        <td className="tabular-nums">
                          {pkg.current_revision
                            ? `v${pkg.current_revision.revision_number}${pkg.current_revision.stale ? " (stale)" : ""}`
                            : "Not issued"}
                        </td>
                        <td className={`gate-cell gate-${g.engineering_basis?.status}`}>
                          {g.engineering_basis?.status.replaceAll("_", " ")}
                        </td>
                        <td className={`gate-cell gate-${g.materials_kitting?.status}`}>
                          {g.materials_kitting?.status.replaceAll("_", " ")}
                        </td>
                        <td className={`gate-cell gate-${g.operations_isolation?.status}`}>
                          {g.operations_isolation?.status.replaceAll("_", " ")}
                        </td>
                        <td className={`gate-cell gate-${g.safety_moc?.status}`}>
                          {g.safety_moc?.status.replaceAll("_", " ")}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {!selectedPkg && <p className="notice">No work pack for {selectedTag} at {asOfMonth}. Select a row to inspect a different asset.</p>}
          {selectedPkg && (
            <div className="wave-a-split-grid">
              <div className="wave-a-panel">
                <div className="wave-a-panel-head">
                  <h3>
                    {selectedPkg.package_id}: {selectedPkg.equipment_tag} (Area {selectedPkg.area})
                  </h3>
                  <div className="wave-b-btn-row">
                    <button
                      type="button"
                      className="btn-subtle"
                      disabled={revisionLocked}
                      onClick={handleSimulateScopeEdit}
                    >
                      Record scope edit
                    </button>
                    <button
                      type="button"
                      className="btn-subtle"
                      disabled={revisionLocked}
                      onClick={handleIssueRevision}
                    >
                      Issue new revision
                    </button>
                  </div>
                </div>
                <p className="wave-a-footnote">
                  Standards: {selectedPkg.standards.join(", ")}. Active revision:{" "}
                  <strong>{selectedPkg.current_revision?.revision_id ?? "Not yet issued as of cutoff"}</strong>
                  {selectedPkg.current_revision
                    ? ` (${selectedPkg.current_revision.status.replaceAll("_", " ")})`
                    : ""}
                  .
                </p>
                {outside ? <p className="wave-a-advisory-box">
                  Request outside active scope. Check the decision in IMPACT Web.
                </p> : selectedPkg.current_revision?.stale && (
                  <p className="wave-a-advisory-box">
                    Underlying scope changed since {selectedPkg.current_revision.revision_id} was issued. Issue a fresh immutable revision before Cold Eyes engineering sign-off.
                  </p>
                )}

                <h4>Named Cold Eyes gate owners</h4>
                <ul className="wave-b-list">
                  {selectedPkg.cold_eyes_gates.map((gate) => (
                    <li key={gate.gate_id}>
                      <strong>{gate.gate_name}</strong> ({gate.owner_role}, {gate.owner_name}):{" "}
                      <span className={`gate-cell gate-${gate.status}`}>{gate.status.replaceAll("_", " ")}</span>. {gate.reason}
                    </li>
                  ))}
                </ul>

                {selectedPkg.substitutions.length > 0 && (
                  <>
                    <h4>Material substitutions</h4>
                    <ul className="wave-b-list">
                      {selectedPkg.substitutions.map((sub) => (
                        <li key={sub.substitution_id}>
                          <strong>{sub.substitution_id}</strong> ({sub.kind.replaceAll("_", " ")}): {sub.proposed_material}.
                          Routes to: {sub.routing_roles.join(", ")}.
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </div>

              <div className="wave-a-panel">
                <h3>EPG contractor review lane ({selectedPkg.package_id})</h3>
                <p className="wave-a-footnote">
                  Contractors assigned to area {selectedPkg.area} may comment or flag field constraints.
                  {!outside && " They can also acknowledge an active revision."} Scope and safety approvals remain restricted to site authorities.
                </p>
                {selectedPkg.planning_basis && <OrderSources basis={selectedPkg.planning_basis}
                  schedule={permitPlan.data} onOpenPid={onOpenPid} />}
                <form className="wave-b-form" onSubmit={handleSubmitContractorReview}>
                  <div className="wave-a-moc-grid">
                    <label className="wave-a-field">
                      <span>Assigned contractor</span>
                      <select
                        aria-label="Assigned contractor"
                        disabled={isHistoricalReadOnly}
                        value={contractorId}
                        onChange={(e) => choose({ id: e.target.value })}
                      >
                        {selectedPkg.eligible_contractors.map((c) => (
                          <option key={c.contractor_id} value={c.contractor_id}>
                            {c.contractor_id} ({c.name})
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="wave-a-field">
                      <span>Review action</span>
                      <select
                        aria-label="Contractor review action"
                        disabled={isHistoricalReadOnly}
                        value={contractorAction}
                        onChange={(e) => editReview({ contractorAction: e.target.value as ReviewAction })}
                      >
                        <option value="flag_field_constraint">Flag field constraint</option>
                        <option value="acknowledge_revision" disabled={revisionLocked}>Acknowledge revision</option>
                        <option value="comment">Comment</option>
                      </select>
                    </label>
                  </div>
                  <label className="wave-a-field">
                    <span>Field note</span>
                    <input
                      type="text"
                      className="wave-b-input"
                      aria-label="Contractor field note"
                      disabled={isHistoricalReadOnly}
                      placeholder="Describe rigging access, crane mat, or constructability constraint..."
                      value={contractorNote}
                      onChange={(e) => editReview({ contractorNote: e.target.value })}
                    />
                  </label>
                  <button
                    type="submit"
                    className="btn-subtle"
                    disabled={isHistoricalReadOnly || (outside && contractorAction === "acknowledge_revision") ||
                      !selectedPkg.current_revision || !contractorId || contractorNote.trim().length < 3}
                  >
                    Submit contractor entry
                  </button>
                </form>

                {selectedPkg.contractor_reviews.length > 0 && (
                  <ul className="wave-b-list">
                    {selectedPkg.contractor_reviews.map((cr) => (
                      <li key={cr.review_id}>
                        <strong>{cr.contractor_id}</strong> ({cr.action.replaceAll("_", " ")} on {cr.revision_id}
                        {cr.submitted_by ? `, logged by ${cr.submitted_by} (${cr.actor_role ?? "site"})` : ""}): {cr.note}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}

          <div className="wave-a-split-grid">
            <div className="wave-a-panel">
              <h3>Pre-engineered if-found kits & API 579 FFS triggers</h3>
              <div className="wave-a-table-wrap">
                <table className="wave-a-table">
                  <thead>
                    <tr>
                      <th>Kit</th>
                      <th>Assets</th>
                      <th>API 579 trigger</th>
                      <th>ERP status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {syncedRisk.if_found_kits.map((kit) => (
                      <tr key={kit.kit_id}>
                        <td>
                          <strong>{kit.item_code}</strong>
                        </td>
                        <td>{kit.equipment_tags.join(", ")}</td>
                        <td>{kit.api_579_ffs_trigger}</td>
                        <td>
                          {kit.erp_status} ({kit.kitting_status})
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <h4>
                Tabular discovery priors ({syncedRisk.model_predictions.provenance},{" "}
                {syncedRisk.model_predictions.model_backend.replaceAll("_", " ")})
              </h4>
              <p className="wave-a-footnote">{syncedRisk.model_predictions.model_note}</p>
              {syncedRisk.model_predictions.cutoff_status !== "available_as_of_t0" ? (
                <p className="wave-a-advisory-box">
                  Offline tabular snapshot is anchored at T-0 and withheld during earlier {syncedRisk.as_of_month} replays (INFO-001).
                </p>
              ) : (
                <div className="wave-a-psv-scroll">
                  <table className="wave-a-table">
                    <thead>
                      <tr>
                        <th>Asset</th>
                        <th>IOW status</th>
                        <th>Discovery prob.</th>
                        <th>Exp. hours</th>
                        <th>RBWS flag</th>
                      </tr>
                    </thead>
                    <tbody>
                      {syncedRisk.model_predictions.asset_predictions.slice(0, 10).map((row) => (
                        <tr key={row.equipment_tag}>
                          <td>
                            <strong>{row.equipment_tag}</strong>
                          </td>
                          <td>{row.latest_iow_status.replaceAll("_", " ")}</td>
                          <td className="tabular-nums">{Math.round(row.discovery_probability * 100)}%</td>
                          <td className="tabular-nums">{row.expected_discovery_hours} h</td>
                          <td>{row.rbws_repeat_no_defect_flag ? "Repeat no-defect" : "Active risk"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <div className="wave-a-panel">
              <h3>Shift-level DiscoveryCase workflow</h3>
              <p className="wave-a-footnote">
                Log emergent or discovery findings during execution shifts 1 through 56 for Lead Inspection Engineer and Process Safety Lead API 579 disposition.
              </p>
              <form className="wave-b-form" onSubmit={handleLogDiscoveryCase}>
                <div className="wave-a-moc-grid">
                  <label className="wave-a-field">
                    <span>Equipment tag</span>
                    <input
                      type="text"
                      className="wave-b-input"
                      aria-label="Discovery equipment tag"
                      disabled={isHistoricalReadOnly}
                      value={caseTag}
                      onChange={(e) => editCase({ caseTag: e.target.value, kitCode: "" })}
                    />
                  </label>
                  <label className="wave-a-field">
                    <span>Shift (1 to 56)</span>
                    <input
                      type="number"
                      className="wave-b-input"
                      aria-label="Discovery shift number"
                      disabled={isHistoricalReadOnly}
                      min={1}
                      max={56}
                      value={caseShift}
                      onChange={(e) => editCase({ caseShift: Number(e.target.value) })}
                    />
                  </label>
                  <label className="wave-a-field">
                    <span>API 579 part</span>
                    <select
                      aria-label="API 579 part"
                      disabled={isHistoricalReadOnly}
                      value={caseApiPart}
                      onChange={(e) => editCase({ caseApiPart: e.target.value, kitCode: "" })}
                    >
                      <option value="">Select assessment part</option>
                      {syncedRisk.valid_api_579_parts.map((part) => (
                        <option key={part} value={part}>
                          {part}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="wave-a-field">
                    <span>Matched if-found kit</span>
                    <select
                      aria-label="If-found kit code"
                      disabled={isHistoricalReadOnly}
                      value={caseKitCode}
                      onChange={(e) => editCase({ kitCode: e.target.value })}
                    >
                      <option value="">None</option>
                      {matchingKitsForCase.map((k) => (
                        <option key={k.item_code} value={k.item_code}>
                          {k.item_code} ({k.equipment_tags.join("/")})
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="wave-a-field">
                    <span>Est. added hours</span>
                    <input
                      type="number"
                      className="wave-b-input"
                      aria-label="Discovery added hours"
                      disabled={isHistoricalReadOnly}
                      min={0}
                      max={5000}
                      step="0.1"
                      required
                      value={caseHours}
                      onChange={(e) => editCase({ caseHours: e.target.value })}
                    />
                  </label>
                  <label className="wave-a-field">
                    <span>Est. added cost (USD)</span>
                    <input
                      type="number"
                      className="wave-b-input"
                      aria-label="Discovery added cost"
                      disabled={isHistoricalReadOnly}
                      min={0}
                      max={5000000}
                      step="0.01"
                      required
                      value={caseCost}
                      onChange={(e) => editCase({ caseCost: e.target.value })}
                    />
                  </label>
                </div>
                <label className="wave-a-field">
                  <span>Finding summary</span>
                  <input
                    type="text"
                    className="wave-b-input"
                    aria-label="Discovery finding summary"
                    disabled={isHistoricalReadOnly}
                    placeholder="Describe wall loss, pitting, or metallurgical finding..."
                    value={caseSummary}
                    onChange={(e) => editCase({ caseSummary: e.target.value })}
                  />
                </label>
                <button type="submit" className="btn-subtle" disabled={!canLogCase}>
                  Log discovery case
                </button>
              </form>

              {isHistoricalReadOnly ? (
                <p className="wave-a-footnote">
                  Execution-shift discovery cases (May 2028) are withheld during pre-turnaround {asOfMonth} replays.
                </p>
              ) : (
                syncedExecCases.length > 0 && (
                  <ul className="wave-b-list">
                    {syncedExecCases.map((c) => (
                      <li key={c.case_id}>
                        <strong>{c.case_id}</strong> ({c.equipment_tag}, shift {c.shift_number}): {c.finding_summary}.{" "}
                        {c.estimated_additional_hours} h / {fmtUsd(c.estimated_additional_cost_usd)} ({c.status.replaceAll("_", " ")}).
                      </li>
                    ))}
                  </ul>
                )
              )}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
