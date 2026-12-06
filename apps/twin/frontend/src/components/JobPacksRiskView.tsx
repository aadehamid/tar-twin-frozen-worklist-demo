import { useEffect, useMemo, useState } from "react";
import { twinApi } from "../api";
import type { DiscoveryRiskResponse, JobPacksResponse, WorkPackageRecord } from "../types";
import { PlotlyChart } from "./PlotlyChart";

interface JobPacksRiskViewProps {
  exerciseId: string;
  theme: "light" | "dark";
  onSelectTag: (tag: string) => void;
}

const MONTHS = [
  "T-12", "T-11", "T-10", "T-9", "T-8", "T-7", "T-6", "T-5", "T-4", "T-3", "T-2", "T-1", "T-0",
];

function fmtUsd(val: number): string {
  return `$${Math.round(val).toLocaleString("en-US")}`;
}

export function JobPacksRiskView({ exerciseId, theme, onSelectTag }: JobPacksRiskViewProps) {
  const [asOfMonth, setAsOfMonth] = useState<string>("T-0");
  const [jobPacksState, setJobPacksState] = useState<{ key: string; data: JobPacksResponse } | null>(null);
  const [riskState, setRiskState] = useState<{ key: string; data: DiscoveryRiskResponse } | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);

  const [selectedPkgId, setSelectedPkgId] = useState<string>("WP-5A-E5101B");
  const [contractorId, setContractorId] = useState<string>("");
  const [contractorAction, setContractorAction] = useState<"comment" | "acknowledge_revision" | "flag_field_constraint">(
    "flag_field_constraint",
  );
  const [contractorNote, setContractorNote] = useState<string>("");

  const [caseTag, setCaseTag] = useState<string>("E-5101B");
  const [caseShift, setCaseShift] = useState<number>(21);
  const [caseApiPart, setCaseApiPart] = useState<string>("API 579-1 Part 5 (Local Metal Loss)");
  const [caseKitCode, setCaseKitCode] = useState<string>("REFA-U5A-MAT-012");
  const [caseHours, setCaseHours] = useState<number>(140);
  const [caseCost, setCaseCost] = useState<number>(68000);
  const [caseSummary, setCaseSummary] = useState<string>("");

  const reqKey = `${exerciseId}:${asOfMonth}`;

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    Promise.all([twinApi.jobPacks(asOfMonth, exerciseId), twinApi.discoveryRisk(asOfMonth, exerciseId)])
      .then(([jp, dr]) => {
        if (!active) return;
        setJobPacksState({ key: reqKey, data: jp });
        setRiskState({ key: reqKey, data: dr });
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setJobPacksState(null);
        setRiskState(null);
        setLoading(false);
        setError(err instanceof Error ? err.message : "Failed to load Wave B job packs and discovery risk");
      });
    return () => {
      active = false;
    };
  }, [asOfMonth, exerciseId, reqKey]);

  const syncedJobPacks = jobPacksState && jobPacksState.key === reqKey ? jobPacksState.data : null;
  const syncedRisk = riskState && riskState.key === reqKey ? riskState.data : null;

  const selectedPkg: WorkPackageRecord | null = useMemo(() => {
    if (!syncedJobPacks) return null;
    return syncedJobPacks.packages.find((p) => p.package_id === selectedPkgId) || syncedJobPacks.packages[0] || null;
  }, [syncedJobPacks, selectedPkgId]);

  useEffect(() => {
    if (selectedPkg && selectedPkg.eligible_contractors.length > 0) {
      const stillValid = selectedPkg.eligible_contractors.some((c) => c.contractor_id === contractorId);
      if (!stillValid) {
        setContractorId(selectedPkg.eligible_contractors[0].contractor_id);
      }
    } else {
      setContractorId("");
    }
  }, [selectedPkg, contractorId]);

  function replacePackage(updated: WorkPackageRecord) {
    setJobPacksState((prev) => {
      if (!prev) return prev;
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
    if (!selectedPkg) return;
    setActionMsg(null);
    setError(null);
    try {
      const updated = await twinApi.recordJobPackScopeEdit(
        selectedPkg.package_id,
        {
          edited_by: "TAR Manager",
          change_summary: `Added supplementary UT thickness grid on ${selectedPkg.equipment_tag} nozzles`,
        },
        asOfMonth,
        exerciseId,
      );
      replacePackage(updated);
      setActionMsg(`Recorded scope edit on ${selectedPkg.package_id}; revision ${updated.current_revision.revision_id} is now stale.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to record scope edit");
    }
  }

  async function handleIssueRevision() {
    if (!selectedPkg) return;
    setActionMsg(null);
    setError(null);
    try {
      const updated = await twinApi.createJobPackRevision(
        selectedPkg.package_id,
        {
          issued_by: "Lead Inspection Engineer",
          revision_note: "Issued refreshed immutable revision incorporating latest scope edits and P&ID redlines.",
          redline_summary: `Updated weld-zone redlines on ${selectedPkg.sheet || "U5A-PID-001"}`,
        },
        asOfMonth,
        exerciseId,
      );
      replacePackage(updated);
      setActionMsg(`Issued immutable ${updated.current_revision.revision_id}; prior revision archived as superseded.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to issue new revision");
    }
  }

  async function handleSubmitContractorReview(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedPkg || !contractorId || contractorNote.trim().length < 3) return;
    setActionMsg(null);
    setError(null);
    try {
      const updated = await twinApi.addContractorReview(
        selectedPkg.package_id,
        {
          contractor_id: contractorId,
          action: contractorAction,
          note: contractorNote.trim(),
        },
        asOfMonth,
        exerciseId,
      );
      replacePackage(updated);
      setContractorNote("");
      setActionMsg(`Logged ${contractorAction.replaceAll("_", " ")} from ${contractorId} on ${selectedPkg.package_id}.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to submit contractor review");
    }
  }

  async function handleLogDiscoveryCase(e: React.FormEvent) {
    e.preventDefault();
    if (caseSummary.trim().length < 5) return;
    setActionMsg(null);
    setError(null);
    try {
      const created = await twinApi.logDiscoveryCase(
        {
          equipment_tag: caseTag,
          shift_number: caseShift,
          finding_summary: caseSummary.trim(),
          api_579_part: caseApiPart,
          if_found_kit_code: caseKitCode || null,
          estimated_additional_hours: caseHours,
          estimated_additional_cost_usd: caseCost,
          reported_by: "David Okafor (Synthetic)",
        },
        exerciseId,
      );
      setCaseSummary("");
      const freshRisk = await twinApi.discoveryRisk(asOfMonth, exerciseId);
      setRiskState({ key: reqKey, data: freshRisk });
      setActionMsg(`Logged ${created.case_id} on ${created.equipment_tag} (shift ${created.shift_number}) pending engineering disposition.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to log discovery case");
    }
  }

  const poChartData = useMemo(() => {
    if (!syncedJobPacks) return [];
    const pos = syncedJobPacks.erp_readiness.purchase_orders;
    if (pos.length === 0) return [];
    const labels = pos.map((p) => `${p.equipment_tag} (${p.po_number.slice(-4)})`);
    const slacks = pos.map((p) => p.days_slack_to_tar_start ?? 0);
    const colors = pos.map((p) =>
      p.feasibility_status === "critical_slip_past_tar_start"
        ? "#ef4444"
        : p.feasibility_status === "pending_technical_substitution"
          ? "#f59e0b"
          : p.kitting_status === "Kitted"
            ? "#10b981"
            : "#38bdf8",
    );
    return [
      {
        type: "bar",
        orientation: "h",
        name: "Days slack to May 1 TAR start",
        y: labels,
        x: slacks,
        marker: { color: colors },
      },
    ];
  }, [syncedJobPacks]);

  const poChartLayout = useMemo(
    () => ({
      title: { text: "ERP long-lead PO slack vs May 1, 2028 TAR start (days)", font: { size: 13 } },
      xaxis: { title: { text: "Days before (+) or after (-) TAR start" }, zeroline: true },
      margin: { t: 40, r: 20, b: 48, l: 120 },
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
        line: { color: "#38bdf8", width: 2.5 },
        marker: { size: 5 },
      },
      {
        type: "scatter",
        mode: "markers+text",
        name: "P50 / P80 / P90 targets",
        x: [mc.p50_cost_usd, mc.p80_cost_usd, mc.p90_cost_usd],
        y: [50, 80, 90],
        text: [`P50 ${fmtUsd(mc.p50_cost_usd)}`, `P80 ${fmtUsd(mc.p80_cost_usd)}`, `P90 ${fmtUsd(mc.p90_cost_usd)}`],
        textposition: "top left",
        marker: { color: "#f59e0b", size: 9 },
      },
    ];
  }, [syncedRisk]);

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

      {error && (
        <div className="notice err" role="alert">
          {error}
        </div>
      )}
      {actionMsg && <div className="wave-a-advisory-box">{actionMsg}</div>}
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
                {syncedJobPacks.erp_readiness.summary.at_risk_slip_count} of {syncedJobPacks.erp_readiness.summary.po_count}
              </strong>
            </div>
            <div className="wave-a-metric">
              <span className="wave-a-metric-label">Pending tech substitutions</span>
              <strong className="wave-a-metric-val tabular-nums">
                {syncedJobPacks.erp_readiness.summary.pending_technical_substitution_count}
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
              <p className="wave-a-footnote">
                Negative bars indicate promised delivery after May 1, 2028 turnaround start (40 to 50 week long-lead items).
              </p>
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
                Seed {syncedRisk.monte_carlo.seed} ({syncedRisk.monte_carlo.trials} trials). Deterministic base scope (
                {fmtUsd(syncedRisk.deterministic_base_scope.planned_cost_usd)}) stays separate from probabilistic discovery contingency.
              </p>
            </div>
          </div>

          <div className="wave-a-panel">
            <h3>Role-owned Cold Eyes readiness gates ({syncedJobPacks.as_of_month})</h3>
            <p className="wave-a-footnote">
              Click any work package row to inspect its immutable revisions, technical substitutions, and EPG contractor review lane.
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
                        onClick={() => {
                          setSelectedPkgId(pkg.package_id);
                          onSelectTag(pkg.equipment_tag);
                        }}
                      >
                        <td>
                          <strong>{pkg.package_id}</strong>
                        </td>
                        <td>{pkg.equipment_tag}</td>
                        <td className="tabular-nums">
                          v{pkg.current_revision.revision_number}
                          {pkg.current_revision.stale ? " (stale)" : ""}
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

          {selectedPkg && (
            <div className="wave-a-split-grid">
              <div className="wave-a-panel">
                <div className="wave-a-panel-head">
                  <h3>
                    {selectedPkg.package_id}: {selectedPkg.equipment_tag} (Area {selectedPkg.area})
                  </h3>
                  <div className="wave-b-btn-row">
                    <button type="button" className="btn-subtle" onClick={handleSimulateScopeEdit}>
                      Record scope edit
                    </button>
                    <button type="button" className="btn-subtle" onClick={handleIssueRevision}>
                      Issue new revision
                    </button>
                  </div>
                </div>
                <p className="wave-a-footnote">
                  Standards: {selectedPkg.standards.join(", ")}. Active revision:{" "}
                  <strong>{selectedPkg.current_revision.revision_id}</strong> ({selectedPkg.current_revision.status.replaceAll("_", " ")}).
                </p>
                {selectedPkg.current_revision.stale && (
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
                  Contractors assigned to area {selectedPkg.area} may comment, acknowledge a revision, or flag field constraints. Scope and safety approvals remain restricted to site authorities.
                </p>
                <form className="wave-b-form" onSubmit={handleSubmitContractorReview}>
                  <div className="wave-a-moc-grid">
                    <label className="wave-a-field">
                      <span>Assigned contractor</span>
                      <select
                        aria-label="Assigned contractor"
                        value={contractorId}
                        onChange={(e) => setContractorId(e.target.value)}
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
                        value={contractorAction}
                        onChange={(e) =>
                          setContractorAction(
                            e.target.value as "comment" | "acknowledge_revision" | "flag_field_constraint",
                          )
                        }
                      >
                        <option value="flag_field_constraint">Flag field constraint</option>
                        <option value="acknowledge_revision">Acknowledge revision</option>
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
                      placeholder="Describe rigging access, crane mat, or constructability constraint..."
                      value={contractorNote}
                      onChange={(e) => setContractorNote(e.target.value)}
                    />
                  </label>
                  <button type="submit" className="btn-subtle" disabled={!contractorId || contractorNote.trim().length < 3}>
                    Submit contractor entry
                  </button>
                </form>

                {selectedPkg.contractor_reviews.length > 0 && (
                  <ul className="wave-b-list">
                    {selectedPkg.contractor_reviews.map((cr) => (
                      <li key={cr.review_id}>
                        <strong>{cr.contractor_id}</strong> ({cr.action.replaceAll("_", " ")} on {cr.revision_id}): {cr.note}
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
                  Offline TabPFN/fallback snapshot is anchored at T-0 and withheld during earlier {syncedRisk.as_of_month} replays (INFO-001).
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
                      value={caseTag}
                      onChange={(e) => setCaseTag(e.target.value)}
                    />
                  </label>
                  <label className="wave-a-field">
                    <span>Shift (1 to 56)</span>
                    <input
                      type="number"
                      className="wave-b-input"
                      aria-label="Discovery shift number"
                      min={1}
                      max={56}
                      value={caseShift}
                      onChange={(e) => setCaseShift(Number(e.target.value))}
                    />
                  </label>
                  <label className="wave-a-field">
                    <span>If-found kit code</span>
                    <select
                      aria-label="If-found kit code"
                      value={caseKitCode}
                      onChange={(e) => setCaseKitCode(e.target.value)}
                    >
                      <option value="">None</option>
                      {syncedRisk.if_found_kits.map((k) => (
                        <option key={k.item_code} value={k.item_code}>
                          {k.item_code} ({k.equipment_tags.join("/")})
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="wave-a-field">
                    <span>API 579 part</span>
                    <input
                      type="text"
                      className="wave-b-input"
                      aria-label="API 579 part"
                      value={caseApiPart}
                      onChange={(e) => setCaseApiPart(e.target.value)}
                    />
                  </label>
                  <label className="wave-a-field">
                    <span>Est. added hours</span>
                    <input
                      type="number"
                      className="wave-b-input"
                      aria-label="Discovery added hours"
                      min={0}
                      value={caseHours}
                      onChange={(e) => setCaseHours(Number(e.target.value))}
                    />
                  </label>
                  <label className="wave-a-field">
                    <span>Est. added cost (USD)</span>
                    <input
                      type="number"
                      className="wave-b-input"
                      aria-label="Discovery added cost"
                      min={0}
                      value={caseCost}
                      onChange={(e) => setCaseCost(Number(e.target.value))}
                    />
                  </label>
                </div>
                <label className="wave-a-field">
                  <span>Finding summary</span>
                  <input
                    type="text"
                    className="wave-b-input"
                    aria-label="Discovery finding summary"
                    placeholder="Describe wall loss, pitting, or metallurgical finding..."
                    value={caseSummary}
                    onChange={(e) => setCaseSummary(e.target.value)}
                  />
                </label>
                <button type="submit" className="btn-subtle" disabled={caseSummary.trim().length < 5}>
                  Log discovery case
                </button>
              </form>

              {syncedRisk.logged_discovery_cases.length > 0 && (
                <ul className="wave-b-list">
                  {syncedRisk.logged_discovery_cases.map((c) => (
                    <li key={c.case_id}>
                      <strong>{c.case_id}</strong> ({c.equipment_tag}, shift {c.shift_number}): {c.finding_summary}.{" "}
                      {c.estimated_additional_hours} h / {fmtUsd(c.estimated_additional_cost_usd)} ({c.status.replaceAll("_", " ")}).
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
