import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { twinApi } from "../api";
import type {
  CutLineOptimizeResponse,
  HandbackListResponse,
  HandbackRecord,
  LifecycleLedgersResponse,
  ScheduleSimopsResponse,
  ShadowScopeResponse,
} from "../types";
import { activeAt, shiftWindow } from "../decisionData";
import { PlotlyChart } from "./PlotlyChart";

interface ExecutionLedgersViewProps {
  shift: number;
  onBack: () => void;
  asOfMonth: string;
  setAsOfMonth: (month: string) => void;
  exerciseId: string;
  token: string | null;
  theme: "light" | "dark";
}

const MONTHS = [
  "T-12", "T-11", "T-10", "T-9", "T-8", "T-7", "T-6", "T-5", "T-4", "T-3", "T-2", "T-1", "T-0",
];

function fmtUsd(val: number): string {
  return `$${Math.round(val).toLocaleString("en-US")}`;
}

export function ExecutionLedgersView({ shift, onBack, asOfMonth, setAsOfMonth, exerciseId, token, theme }: ExecutionLedgersViewProps) {
  const [budgetCapUsd, setBudgetCapUsd] = useState<number>(3_500_000);
  const [schedState, setSchedState] = useState<{ key: string; data: ScheduleSimopsResponse } | null>(null);
  const [optState, setOptState] = useState<{ key: string; data: CutLineOptimizeResponse } | null>(null);
  const [shadowState, setShadowState] = useState<{ key: string; data: ShadowScopeResponse } | null>(null);
  const [handbackState, setHandbackState] = useState<{ key: string; data: HandbackListResponse } | null>(null);
  const [ledgerState, setLedgerState] = useState<{ key: string; data: LifecycleLedgersResponse } | null>(null);

  const [loading, setLoading] = useState<boolean>(true);
  const [savingHandback, setSavingHandback] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);

  const [selectedEnvId, setSelectedEnvId] = useState<string>("ENV-510-02");
  const [mcRef, setMcRef] = useState<string>("MC-510-02-01");
  const [punchlistRef, setPunchlistRef] = useState<string>("PL-A-510-02-ZERO");
  const [blindLogRef, setBlindLogRef] = useState<string>("BL-510-02-CLEAR");
  const [mocClosureRef, setMocClosureRef] = useState<string>("MOC-510-02-CLOSED");
  const [authorityNote, setAuthorityNote] = useState<string>("");

  const reqKey = `${exerciseId}:${asOfMonth}`;
  const reqKeyRef = useRef<string>(reqKey);
  const genRef = useRef<number>(0);
  const mutationIdRef = useRef<number>(0);

  useEffect(() => {
    reqKeyRef.current = reqKey;
    genRef.current += 1;
  }, [reqKey]);

  const loadAll = useCallback(async () => {
    const targetKey = `${exerciseId}:${asOfMonth}`;
    const gen = ++genRef.current;
    const isHistorical = asOfMonth !== "T-0";
    setLoading(true);
    setError(null);
    try {
      const [sc, op, sh, lg, hb] = await Promise.all([
        twinApi.scheduleSimops(asOfMonth, exerciseId, token),
        twinApi.optimizeScheduleCutline(
          { max_direct_budget_usd: budgetCapUsd, max_duration_days: 28, as_of_month: asOfMonth },
          exerciseId,
          token,
        ),
        twinApi.shadowScope(asOfMonth, exerciseId, token),
        twinApi.lifecycleLedgers(asOfMonth, exerciseId, token),
        isHistorical ? Promise.resolve(null) : twinApi.handbackList(exerciseId, token),
      ]);
      if (reqKeyRef.current !== targetKey || genRef.current !== gen) return;
      setSchedState({ key: targetKey, data: sc });
      setOptState({ key: targetKey, data: op });
      setShadowState({ key: targetKey, data: sh });
      setLedgerState({ key: targetKey, data: lg });
      setHandbackState(hb ? { key: targetKey, data: hb } : null);
      setLoading(false);
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey || genRef.current !== gen) return;
      setLoading(false);
      setError(err instanceof Error ? err.message : "Failed to load Wave C execution and lifecycle ledgers");
    }
  }, [asOfMonth, budgetCapUsd, exerciseId, token]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const syncedSched = schedState && schedState.key === reqKey ? schedState.data : null;
  const syncedOpt = optState && optState.key === reqKey ? optState.data : null;
  const syncedShadow = shadowState && shadowState.key === reqKey ? shadowState.data : null;
  const syncedHandback = handbackState && handbackState.key === reqKey ? handbackState.data : null;
  const syncedLedger = ledgerState && ledgerState.key === reqKey ? ledgerState.data : null;
  const isHistoricalReadOnly = asOfMonth !== "T-0";

  const selectedHandback: HandbackRecord | null = useMemo(() => {
    if (!syncedHandback) return null;
    return syncedHandback.records.find((r) => r.envelope_id === selectedEnvId) || syncedHandback.records[0] || null;
  }, [syncedHandback, selectedEnvId]);

  function applyUpdatedHandback(targetKey: string, updated: HandbackRecord) {
    setHandbackState((prev) => {
      if (!prev || prev.key !== targetKey) return prev;
      return {
        ...prev,
        data: {
          ...prev.data,
          records: prev.data.records.map((r) => (r.envelope_id === updated.envelope_id ? updated : r)),
        },
      };
    });
  }

  async function handleSubmitEvidence(rec: HandbackRecord) {
    if (!syncedHandback || isHistoricalReadOnly || savingHandback) return;
    const targetKey = reqKey;
    const gen = ++genRef.current;
    const mutId = ++mutationIdRef.current;
    setSavingHandback(true);
    setError(null);
    setActionMsg(null);
    try {
      const updated = await twinApi.updateHandbackEvidence(
        rec.envelope_id,
        {
          expected_revision: rec.revision,
          expected_epoch: syncedHandback.exercise_epoch,
          mechanical_completion_verified: true,
          mechanical_completion_ref: mcRef.trim(),
          punchlist_category_a_closed: true,
          punchlist_ref: punchlistRef.trim(),
          blinds_removed_verified: true,
          blind_log_ref: blindLogRef.trim(),
          moc_closures_verified: true,
          moc_closure_ref: mocClosureRef.trim(),
          notes: authorityNote.trim(),
        },
        exerciseId,
        token,
      );
      if (reqKeyRef.current !== targetKey || genRef.current !== gen) return;
      applyUpdatedHandback(targetKey, updated);
      setActionMsg(`${updated.envelope_id} (rev ${updated.revision}): ${updated.pssr_label}`);
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey) return;
      setError(err instanceof Error ? err.message : "Failed to submit PSSR evidence");
      void loadAll();
    } finally {
      if (mutationIdRef.current === mutId) setSavingHandback(false);
    }
  }

  async function handleAcceptHandback(rec: HandbackRecord) {
    if (!syncedHandback || isHistoricalReadOnly || savingHandback) return;
    const targetKey = reqKey;
    const gen = ++genRef.current;
    const mutId = ++mutationIdRef.current;
    setSavingHandback(true);
    setError(null);
    setActionMsg(null);
    try {
      const updated = await twinApi.acceptHandback(
        rec.envelope_id,
        {
          expected_revision: rec.revision,
          expected_epoch: syncedHandback.exercise_epoch,
          acceptance_note: authorityNote.trim() || "Operations field walkdown complete.",
        },
        exerciseId,
        token,
      );
      if (reqKeyRef.current !== targetKey || genRef.current !== gen) return;
      applyUpdatedHandback(targetKey, updated);
      setActionMsg(`${updated.envelope_id} (rev ${updated.revision}): ${updated.pssr_label}`);
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey) return;
      setError(err instanceof Error ? err.message : "Failed to record Operations Authority acceptance");
      void loadAll();
    } finally {
      if (mutationIdRef.current === mutId) setSavingHandback(false);
    }
  }

  async function handleRevokeHandback(rec: HandbackRecord) {
    if (!syncedHandback || isHistoricalReadOnly || savingHandback) return;
    const targetKey = reqKey;
    const gen = ++genRef.current;
    const mutId = ++mutationIdRef.current;
    setSavingHandback(true);
    setError(null);
    setActionMsg(null);
    try {
      const updated = await twinApi.revokeHandback(
        rec.envelope_id,
        {
          expected_revision: rec.revision,
          expected_epoch: syncedHandback.exercise_epoch,
          revocation_reason: authorityNote.trim() || "Re-opened for additional PSSR field verification.",
        },
        exerciseId,
        token,
      );
      if (reqKeyRef.current !== targetKey || genRef.current !== gen) return;
      applyUpdatedHandback(targetKey, updated);
      setActionMsg(`${updated.envelope_id} (rev ${updated.revision}): ${updated.pssr_label}`);
    } catch (err: unknown) {
      if (reqKeyRef.current !== targetKey) return;
      setError(err instanceof Error ? err.message : "Failed to revoke Operations handback acceptance");
      void loadAll();
    } finally {
      if (mutationIdRef.current === mutId) setSavingHandback(false);
    }
  }

  const palette = useMemo(
    () =>
      theme === "light"
        ? { primary: "#1d4ed8", secondary: "#065f46", warn: "#92400e", danger: "#b91c1c" }
        : { primary: "#38bdf8", secondary: "#34d399", warn: "#fbbf24", danger: "#f87171" },
    [theme],
  );

  const crew = syncedSched?.shift_loading.find((s) => s.shift === shift);
  const windowReview = syncedSched && shiftWindow(syncedSched, shift);

  const craftChartData = useMemo(() => {
    if (!syncedSched || syncedSched.shift_loading.length === 0) return [];
    const xs = syncedSched.shift_loading.map((s) => `S${s.shift}`);
    return [
      {
        type: "bar",
        name: "Boilermaker",
        x: xs,
        y: syncedSched.shift_loading.map((s) => s.by_craft.boilermaker || 0),
        marker: { color: palette.primary },
      },
      {
        type: "bar",
        name: "Pipefitter",
        x: xs,
        y: syncedSched.shift_loading.map((s) => s.by_craft.pipefitter || 0),
        marker: { color: palette.secondary },
      },
      {
        type: "bar",
        name: "Welder / Inspector / Other",
        x: xs,
        y: syncedSched.shift_loading.map(
          (s) => s.total_headcount - (s.by_craft.boilermaker || 0) - (s.by_craft.pipefitter || 0),
        ),
        marker: { color: palette.warn },
      },
    ];
  }, [syncedSched, palette]);

  const craftChartLayout = useMemo(
    () => ({
      title: { text: "Planned crew by shift", font: { size: 13 } },
      barmode: "stack",
      xaxis: { title: { text: "Turnaround shift" } },
      shapes: crew ? [{ type: "rect", x0: shift - 1.5, x1: shift - .5, yref: "paper", y0: 0, y1: 1,
        line: { color: palette.primary, width: 1.5 }, fillcolor: "rgba(0,0,0,0)" }] : [],
      yaxis: { title: { text: "Headcount per shift" } },
      legend: { orientation: "h", y: -0.25 },
    }),
    [crew, shift, palette],
  );

  const bowWaveChartData = useMemo(() => {
    if (!syncedLedger) return [];
    const cycles = syncedLedger.bow_wave_cycles;
    return [
      {
        type: "bar",
        name: "Planned hours",
        x: cycles.map((c) => c.cycle_id),
        y: cycles.map((c) => c.planned_hours),
        marker: { color: palette.primary },
      },
      {
        type: "bar",
        name: "Actual / P80 forecast hours",
        x: cycles.map((c) => c.cycle_id),
        y: cycles.map((c) => c.actual_or_forecast_hours),
        marker: { color: palette.warn },
      },
    ];
  }, [syncedLedger, palette]);

  const bowWaveChartLayout = useMemo(
    () => ({
      title: { text: "Multi-cycle Unit 5A bow-wave ledger (2025 -> 2028 -> 2032)", font: { size: 13 } },
      barmode: "group",
      yaxis: { title: { text: "Man-hours" } },
      legend: { orientation: "h", y: -0.25 },
    }),
    [],
  );

  return (
    <section className="wave-a-workspace" aria-label="Execution schedule, 4D SIMOPS, PSSR handback, and lifecycle ledgers">
      <div className="wave-a-header">
        <div>
          <h2>Execution schedule and handback</h2>
          <p className="wave-a-sub">Review planned activity overlaps, crew limits and startup evidence. The activity budget is separate from the scope estimate.</p>
        </div>

        <div className="wave-a-controls">
          <label className="wave-a-field">
            <span>Cutoff month</span>
            <select aria-label="Wave C cutoff month" value={asOfMonth} onChange={(e) => setAsOfMonth(e.target.value)}>
              {MONTHS.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </label>
          <label className="wave-a-field">
            <span>Direct budget cap (USD)</span>
            <select
              aria-label="Schedule direct budget cap"
              value={String(budgetCapUsd)}
              onChange={(e) => setBudgetCapUsd(Number(e.target.value))}
            >
              <option value="2500000">$2,500,000</option>
              <option value="3500000">$3,500,000</option>
              <option value="5000000">$5,000,000</option>
            </select>
          </label>
        </div>
      </div>

      {isHistoricalReadOnly && (
        <div className="wave-a-advisory-box">
          Historical replay ({asOfMonth}) is read-only to preserve INFO-001 cutoff invariance. Switch to T-0 to update PSSR handback evidence.
        </div>
      )}
      {error && (
        <div className="notice err" role="alert">
          {error}
        </div>
      )}
      {actionMsg && <div className="wave-a-advisory-box">{actionMsg}</div>}
      {loading && !syncedSched && <div className="wave-a-panel">Loading Unit 5A schedule, SIMOPS, and lifecycle ledgers...</div>}

      {syncedSched && syncedOpt && syncedShadow && syncedLedger && (
        <>
          <section className="wave-a-advisory-box" aria-label="Selected shift">
            <button type="button" className="btn-subtle" onClick={onBack}>Back to shift</button>{" "}
            <strong>Shift {shift}</strong>
            {crew ? <> · {crew.total_headcount} planned · {crew.by_craft.inspector ?? 0} inspectors
              {windowReview?.status && <> · {windowReview.status} · {windowReview.review.reviewers.join(" and ")} to review</>}
            </> : " · Staffing unavailable"}
          </section>
          <div className="wave-a-metrics" aria-label="Execution and economics summary">
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">P6 baseline / data date</span>
              <strong className="wave-a-metric-val">
                {syncedSched.schedule_available && syncedSched.data_date_utc
                  ? `${syncedSched.baseline_id} (${syncedSched.data_date_utc.slice(0, 10)})`
                  : `Unpublished as of ${syncedSched.as_of_month}`}
              </strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">4D SIMOPS conflicts ({syncedSched.as_of_month})</span>
              <strong className="wave-a-metric-val tabular-nums">{syncedSched.schedule_available ? syncedSched.summary.simops_clash_count : "Unknown"}</strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">PPC LP daily outage margin</span>
              <strong className="wave-a-metric-val tabular-nums">{syncedOpt.lp_daily_outage_margin_usd == null
                ? "Unavailable" : `${fmtUsd(syncedOpt.lp_daily_outage_margin_usd)}/day`}</strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">Shadow-scope WOs</span>
              <strong className="wave-a-metric-val tabular-nums">
                {syncedShadow.summary.shadow_wo_count} ({syncedShadow.summary.total_shadow_hours} h)
              </strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">Cut-line selected / status</span>
              <strong className="wave-a-metric-val tabular-nums">
                {!syncedOpt.schedule_available
                  ? "Comparison unavailable"
                  : `${syncedOpt.selected_count} acts (${syncedOpt.all_constraints_feasible ? "All feasible" : syncedOpt.budget_feasible && syncedOpt.duration_feasible ? "Craft cap warning" : "Infeasible"})`}
              </strong>
            </div>
          </div>

          {!syncedSched.schedule_available && syncedSched.availability_note && (
            <div className="wave-a-advisory-box">{syncedSched.availability_note}</div>
          )}

          {syncedOpt.schedule_available && syncedOpt.constraint_violations.length > 0 && (
            <div className="wave-a-advisory-box">
              <strong>Constraint audit:</strong> {syncedOpt.constraint_violations.join(" ")}
            </div>
          )}

          <div className="wave-a-charts-grid">
            <div className="wave-a-panel">
              {syncedSched.schedule_available ? (
                <>
                  <PlotlyChart
                    data={craftChartData}
                    layout={craftChartLayout}
                    ariaLabel="Planned crew by shift"
                    height={300}
                    theme={theme}
                  />
                  <p className="wave-a-footnote">
                    Peak staffing is {syncedSched.summary.peak_shift_headcount}.{" "}
                    {syncedOpt.schedule_available && syncedOpt.labor_rate_usd_per_hour != null ? <>
                      The schedule estimate uses an unvalidated {fmtUsd(syncedOpt.labor_rate_usd_per_hour)}/h across crafts.
                      Selected work costs {fmtUsd(syncedOpt.selected_total_direct_cost_usd)}.
                      {syncedOpt.projected_lpo_usd != null && <> Modeled production exposure is {fmtUsd(syncedOpt.projected_lpo_usd)}.</>}
                    </> : syncedOpt.constraint_violations.join(" ")}
                  </p>
                </>
              ) : (
                <p className="wave-a-footnote">
                  Planned staffing is unavailable for {syncedSched.as_of_month}.
                </p>
              )}
            </div>
            <div className="wave-a-panel">
              <PlotlyChart
                data={bowWaveChartData}
                layout={bowWaveChartLayout}
                ariaLabel="Multi-cycle Unit 5A bow-wave hours comparison"
                height={300}
                theme={theme}
              />
              <p className="wave-a-footnote">
                Compare the 2025 record, 2028 forecast and 2032 plan. A forecast is an estimate.
              </p>
            </div>
          </div>

          <div className="wave-a-split-grid">
            <div className="wave-a-panel">
              <h3>Potential conflicts across all shifts {syncedSched.schedule_available && `(${syncedSched.summary.simops_clash_count})`}</h3>
              {syncedSched.simops_clashes.length === 0 ? (
                <p className="wave-a-footnote">No published schedule permits or SIMOPS overlaps as of {syncedSched.as_of_month}.</p>
              ) : (
                <div className="wave-a-table-wrap">
                  <table className="wave-a-table">
                    <thead>
                      <tr>
                        <th>Clash</th>
                        <th>Severity</th>
                        <th>Area</th>
                        <th>Shifts</th>
                        <th>Involved</th>
                        <th>Advisory routing</th>
                      </tr>
                    </thead>
                    <tbody>
                      {syncedSched.simops_clashes.map((c) => {
                        const includesShift = activeAt({ start_shift: c.overlap_start_shift, end_shift: c.overlap_end_shift }, shift);
                        return <tr key={c.clash_id} className={includesShift ? "is-selected-row" : ""}>
                          <td>
                            <strong>{c.clash_id}</strong>
                          </td>
                          <td className={c.severity === "critical" ? "gate-cell gate-blocked" : "gate-cell gate-in_progress"}>
                            {c.severity}
                          </td>
                          <td>{c.area}</td>
                          <td className="tabular-nums">
                            {c.overlap_start_shift} to {c.overlap_end_shift}
                            {includesShift && <small> · Includes {shift}</small>}
                          </td>
                          <td>{c.involved_ids.join(", ")}</td>
                          <td>
                            {c.advisory_label} ({c.required_authority_roles.join(", ")})
                          </td>
                        </tr>;
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <div className="wave-a-panel">
              <h3>Shadow-Scope Detector ({syncedShadow.summary.shadow_wo_count} alerts)</h3>
              <p className="wave-a-footnote">{syncedShadow.advisory_note}</p>
              {syncedShadow.shadow_work_orders.length === 0 ? (
                <p className="wave-a-footnote">No unregistered ERPNext work orders published as of {syncedShadow.as_of_month}.</p>
              ) : (
                <div className="wave-a-table-wrap">
                  <table className="wave-a-table">
                    <thead>
                      <tr>
                        <th>ERP WO</th>
                        <th>Asset</th>
                        <th>Hours</th>
                        <th>Cost</th>
                        <th>Reserved mat.</th>
                      </tr>
                    </thead>
                    <tbody>
                      {syncedShadow.shadow_work_orders.map((w) => (
                        <tr key={w.erp_wo_id}>
                          <td>
                            <strong>{w.erp_wo_id}</strong>
                          </td>
                          <td>{w.equipment_tag}</td>
                          <td className="tabular-nums">{w.estimated_hours} h</td>
                          <td className="tabular-nums">{fmtUsd(w.estimated_cost_usd)}</td>
                          <td>{w.material_reserved_code || "None"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>

          <div className="wave-a-split-grid">
            <div className="wave-a-panel">
              <h3>Control-of-Work & PSSR handback evidence</h3>
              {isHistoricalReadOnly || !syncedHandback ? (
                <p className="wave-a-footnote">
                  Live execution handback records are hidden during historical replay ({asOfMonth}) to avoid mixing current PSSR sign-offs with pre-turnaround cutoffs. Switch to T-0 to review or record handback transitions.
                </p>
              ) : (
                <>
                  <p className="wave-a-footnote">{syncedHandback.safety_boundary_note}</p>
                  <div className="wave-a-table-wrap">
                    <table className="wave-a-table">
                      <thead>
                        <tr>
                          <th>Envelope</th>
                          <th>Rev</th>
                          <th>Status</th>
                          <th>Ops acceptance</th>
                        </tr>
                      </thead>
                      <tbody>
                        {syncedHandback.records.map((r) => (
                          <tr
                            key={r.envelope_id}
                            className={selectedHandback?.envelope_id === r.envelope_id ? "is-selected-row" : ""}
                            onClick={() => setSelectedEnvId(r.envelope_id)}
                          >
                            <td>
                              <strong>{r.envelope_id}</strong>
                            </td>
                            <td className="tabular-nums">r{r.revision}</td>
                            <td>{r.pssr_status.replaceAll("_", " ")}</td>
                            <td>{r.operations_acceptance_signed_by || "Pending"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {selectedHandback && (
                    <div className="wave-a-assess-block" style={{ marginTop: "0.75rem" }}>
                      <h4>
                        {selectedHandback.envelope_id} (rev {selectedHandback.revision}): {selectedHandback.envelope_name}
                      </h4>
                      <p>{selectedHandback.pssr_label}</p>
                      <div className="wave-b-btn-row" style={{ marginTop: "0.5rem" }}>
                        <button
                          type="button"
                          className="btn-subtle"
                          disabled={
                            savingHandback || selectedHandback.pssr_status === "operations_handback_accepted"
                          }
                          onClick={() => handleSubmitEvidence(selectedHandback)}
                        >
                          Verify all 4 PSSR evidence items
                        </button>
                        <button
                          type="button"
                          className="btn-subtle"
                          disabled={
                            savingHandback || selectedHandback.pssr_status !== "pssr_evidence_assembled"
                          }
                          onClick={() => handleAcceptHandback(selectedHandback)}
                        >
                          Record Ops Authority acceptance
                        </button>
                        {selectedHandback.pssr_status === "operations_handback_accepted" && (
                          <button
                            type="button"
                            className="btn-subtle"
                            disabled={savingHandback}
                            onClick={() => handleRevokeHandback(selectedHandback)}
                          >
                            Revoke acceptance
                          </button>
                        )}
                      </div>
                      <div className="wave-a-controls" style={{ marginTop: "0.5rem" }}>
                        <label className="wave-a-field">
                          <span>MC certificate ref</span>
                          <input
                            type="text"
                            className="wave-b-input"
                            aria-label="Mechanical completion reference"
                            disabled={savingHandback}
                            value={mcRef}
                            onChange={(e) => setMcRef(e.target.value)}
                          />
                        </label>
                        <label className="wave-a-field">
                          <span>Cat-A punchlist ref</span>
                          <input
                            type="text"
                            className="wave-b-input"
                            aria-label="Punchlist reference"
                            disabled={savingHandback}
                            value={punchlistRef}
                            onChange={(e) => setPunchlistRef(e.target.value)}
                          />
                        </label>
                        <label className="wave-a-field">
                          <span>Blind-log removal ref</span>
                          <input
                            type="text"
                            className="wave-b-input"
                            aria-label="Blind log reference"
                            disabled={savingHandback}
                            value={blindLogRef}
                            onChange={(e) => setBlindLogRef(e.target.value)}
                          />
                        </label>
                        <label className="wave-a-field">
                          <span>MOC closure ref</span>
                          <input
                            type="text"
                            className="wave-b-input"
                            aria-label="MOC closure reference"
                            disabled={savingHandback}
                            value={mocClosureRef}
                            onChange={(e) => setMocClosureRef(e.target.value)}
                          />
                        </label>
                      </div>
                      <label className="wave-a-field" style={{ marginTop: "0.5rem" }}>
                        <span>Evidence / acceptance audit note (signer derived from authenticated authority role)</span>
                        <input
                          type="text"
                          className="wave-b-input"
                          aria-label="Handback audit note"
                          disabled={savingHandback}
                          value={authorityNote}
                          placeholder="Optional walkdown or revocation rationale"
                          onChange={(e) => setAuthorityNote(e.target.value)}
                        />
                      </label>
                    </div>
                  )}
                </>
              )}
            </div>

            <div className="wave-a-panel">
              <h3>Value evidence and inspection history</h3>
              <p className="wave-a-footnote">{syncedLedger.epm_governance_note}</p>
              {syncedLedger.margin_usd_per_day != null && (
                <p>Modeled exposure is {fmtUsd(syncedLedger.margin_usd_per_day)} per outage day. The finish date impact is unknown.</p>
              )}
              <div className="wave-a-table-wrap">
                <table className="wave-a-table">
                  <thead>
                    <tr>
                      <th>Claim</th>
                      <th>Identified</th>
                      <th>Estimated</th>
                      <th>Approved</th>
                      <th>Realized</th>
                    </tr>
                  </thead>
                  <tbody>
                    {syncedLedger.value_claims.map((c) => (
                      <tr key={c.claim_id}>
                        <td>
                          <strong>{c.title}</strong>
                          <div>{c.source_id} · {c.valuation_basis.replaceAll("_", " ")}</div>
                        </td>
                        <td>{c.basis_description}</td>
                        {[c.estimated_value_usd, c.approved_usd, c.realized_usd].map((amount, i) => (
                          <td key={i} className="tabular-nums">{amount == null ? "No evidence" : fmtUsd(amount)}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <h4>Repeat no-defect RBWS review (TAR-5A-2025 NOF cross-checked with OT IOW)</h4>
              <ul className="wave-b-list">
                {syncedLedger.rbws_repeat_no_defect_candidates.map((item) => (
                  <li key={item.equipment_tag}>
                    <strong>{item.equipment_tag}</strong> ({item.equipment_class}, 2025 actual {item.prior_2025_actual_hours} h /{" "}
                    {fmtUsd(item.prior_2025_actual_cost_usd)}, IOW excursions:{" "}
                    {item.iow_excursion_hours_as_of !== null ? `${item.iow_excursion_hours_as_of} h` : "missing"}, NII eligible:{" "}
                    {item.nii_eligible_as_of ? "Yes" : "No"}): {item.rbws_recommendation}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
