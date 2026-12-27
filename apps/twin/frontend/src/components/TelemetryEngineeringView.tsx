import { useEffect, useMemo, useState } from "react";
import { twinApi } from "../api";
import type {
  EngineeringAssessResponse,
  EquipmentDetail,
  IsolationVerifyResponse,
  TelemetryIowResponse,
} from "../types";
import { basisLabel, operatingMonths as MONTHS, reading } from "../operatingHistory";
import { PlotlyChart } from "./PlotlyChart";

interface TelemetryEngineeringViewProps {
  exerciseId: string;
  asOfMonth: string;
  setAsOfMonth: (month: string) => void;
  selectedTag: string;
  equipment: EquipmentDetail[];
  theme: "light" | "dark";
  onSelectTag: (tag: string) => void;
  onOpenPid: (sheetNo: string, tag: string) => void;
}

type TriState = "" | "yes" | "no";

const WORK_TYPES = [
  { value: "", label: "Auto by equipment class" },
  { value: "catalyst_reload", label: "Catalyst reload" },
  { value: "bundle_pull", label: "Exchanger bundle pull" },
  { value: "heater_repair", label: "Heater coil repair" },
  { value: "column_entry", label: "Column internal entry" },
  { value: "vessel_inspection", label: "Vessel inspection" },
  { value: "compressor_overhaul", label: "Compressor overhaul" },
  { value: "psv_recert", label: "PSV recertification" },
];

const STATUS_LABELS: Record<string, string> = {
  normal: "Normal",
  informational_alert: "Informational IOW",
  standard_exceedance: "Standard IOW",
  critical_exceedance: "Critical IOW",
  not_established: "Not established",
  incomplete_publication_evidence: "Incomplete publication evidence",
};

function triToBool(v: TriState): boolean | null {
  if (v === "yes") return true;
  if (v === "no") return false;
  return null;
}

export function TelemetryEngineeringView({ exerciseId, asOfMonth, setAsOfMonth,
  selectedTag,
  equipment,
  theme,
  onSelectTag,
  onOpenPid,
}: TelemetryEngineeringViewProps) {
  const selectedAssetTag = selectedTag;
  const [workType, setWorkType] = useState<string>("");

  const [iowData, setIowData] = useState<TelemetryIowResponse | null>(null);
  const [iowLoading, setIowLoading] = useState<boolean>(true);
  const [iowError, setIowError] = useState<string | null>(null);

  const [isolation, setIsolation] = useState<IsolationVerifyResponse | null>(null);
  const [isolationLoading, setIsolationLoading] = useState<boolean>(true);
  const [isolationError, setIsolationError] = useState<string | null>(null);

  const [assessmentState, setAssessmentState] = useState<{
    key: string;
    data: EngineeringAssessResponse;
  } | null>(null);
  const [assessmentLoading, setAssessmentLoading] = useState<boolean>(true);
  const [assessmentError, setAssessmentError] = useState<string | null>(null);

  // Explicit tri-state MOC screening inputs (reset on asset switch; never carry over across assets)
  const [replacementInKind, setReplacementInKind] = useState<TriState>("");
  const [changesMetallurgy, setChangesMetallurgy] = useState<TriState>("");
  const [modifiesPsv, setModifiesPsv] = useState<TriState>("");
  const [changesEnvelope, setChangesEnvelope] = useState<TriState>("");
  const [tempRepairExt, setTempRepairExt] = useState<TriState>("");

  const handleSelectAsset = onSelectTag;

  useEffect(() => {
    let active = true;
    setIowLoading(true);
    setIowError(null);
    twinApi
      .telemetryIow(asOfMonth, exerciseId)
      .then((res) => {
        if (!active) return;
        setIowData(res);
        setIowLoading(false);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setIowData(null);
        setIowLoading(false);
        setIowError(err instanceof Error ? err.message : "Failed to load OT telemetry");
      });
    return () => {
      active = false;
    };
  }, [asOfMonth, exerciseId]);

  // Only show OT data when response cutoff strictly matches the selected cutoff control
  const syncedIow = iowData && iowData.as_of_month === asOfMonth ? iowData : null;

  // Look up OT stream strictly for selectedAssetTag (never silently substituting a different asset)
  const activeStream = useMemo(() => {
    if (!syncedIow) return null;
    return syncedIow.streams.find((s) => s.equipment_tag === selectedAssetTag) || null;
  }, [syncedIow, selectedAssetTag]);

  useEffect(() => {
    let active = true;
    setIsolationLoading(true);
    setIsolationError(null);
    twinApi
      .verifyIsolation(selectedAssetTag, workType || undefined)
      .then((res) => {
        if (!active) return;
        setIsolation(res);
        setIsolationLoading(false);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setIsolation(null);
        setIsolationLoading(false);
        setIsolationError(err instanceof Error ? err.message : "Failed to verify isolation");
      });
    return () => {
      active = false;
    };
  }, [selectedAssetTag, workType]);

  const syncedIsolation =
    isolation &&
    isolation.equipment_tag === selectedAssetTag &&
    (!workType || isolation.work_type === workType)
      ? isolation
      : null;

  const assessmentRequestKey = useMemo(
    () =>
      JSON.stringify([
        selectedAssetTag,
        asOfMonth,
        replacementInKind,
        changesMetallurgy,
        modifiesPsv,
        changesEnvelope,
        tempRepairExt,
      ]),
    [
      selectedAssetTag,
      asOfMonth,
      replacementInKind,
      changesMetallurgy,
      modifiesPsv,
      changesEnvelope,
      tempRepairExt,
    ],
  );

  useEffect(() => {
    let active = true;
    const reqKey = assessmentRequestKey;
    setAssessmentLoading(true);
    setAssessmentError(null);
    twinApi
      .assessEngineering(exerciseId, {
        equipment_tag: selectedAssetTag,
        proposed_deferral_cycle: "TAR-5A-2032",
        replacement_in_kind: triToBool(replacementInKind),
        changes_metallurgy: triToBool(changesMetallurgy),
        modifies_psv_or_safety_device: triToBool(modifiesPsv),
        changes_operating_envelope: triToBool(changesEnvelope),
        temporary_repair_extension: triToBool(tempRepairExt),
        as_of_month: asOfMonth,
      })
      .then((res) => {
        if (!active) return;
        setAssessmentState({ key: reqKey, data: res });
        setAssessmentLoading(false);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setAssessmentState(null);
        setAssessmentLoading(false);
        setAssessmentError(err instanceof Error ? err.message : "Failed to run engineering assessment");
      });
    return () => {
      active = false;
    };
  }, [
    assessmentRequestKey,
    exerciseId,
    selectedAssetTag,
    replacementInKind,
    changesMetallurgy,
    modifiesPsv,
    changesEnvelope,
    tempRepairExt,
    asOfMonth,
  ]);

  // Key displayed assessment strictly to the full submitted input tuple so stale MOC passes hide immediately on any edit
  const syncedAssessment =
    assessmentState && assessmentState.key === assessmentRequestKey ? assessmentState.data : null;

  const timeline = useMemo(() => {
    const byMonth = new Map(activeStream?.points.map((p) => [p.month_label, p]));
    return MONTHS.slice(0, MONTHS.indexOf(asOfMonth) + 1).map((label) => ({ label, point: byMonth.get(label) }));
  }, [asOfMonth, activeStream]);

  const trendChartData = useMemo(() => {
    if (!activeStream || activeStream.points.length === 0) return [];
    const xs = timeline.map((p) => p.label);
    const ys = timeline.map((p) => p.point?.value ?? null);
    const { informational, standard, critical } = activeStream.limits;
    return [
      {
        type: "scatter",
        mode: "lines+markers",
        name: `${activeStream.instrument_tag} (${activeStream.unit})`,
        x: xs,
        y: ys,
        line: { color: "#2563eb", width: 2.5 },
        marker: { size: 7 },
      },
      {
        type: "scatter",
        mode: "lines",
        name: `Informational IOW (${informational})`,
        x: xs,
        y: xs.map(() => informational),
        line: { color: "#0ea5e9", width: 1.5, dash: "dot" },
      },
      {
        type: "scatter",
        mode: "lines",
        name: `Standard IOW (${standard})`,
        x: xs,
        y: xs.map(() => standard),
        line: { color: "#d97706", width: 1.8, dash: "dash" },
      },
      {
        type: "scatter",
        mode: "lines",
        name: `Critical IOW (${critical})`,
        x: xs,
        y: xs.map(() => critical),
        line: { color: "#dc2626", width: 2, dash: "dashdot" },
      },
    ];
  }, [activeStream, timeline]);

  const trendChartLayout = useMemo(() => {
    if (!activeStream) return {};
    const { standard, critical } = activeStream.limits;
    return {
      title: {
        text: `${activeStream.equipment_tag} ${activeStream.metric_name} (${activeStream.opc_ua_tag})`,
        font: { size: 13 },
      },
      yaxis: { title: { text: activeStream.unit } },
      xaxis: { title: { text: "Turnaround countdown month" } },
      legend: { orientation: "h", y: -0.24 },
      shapes: [
        {
          type: "rect",
          xref: "paper",
          x0: 0,
          x1: 1,
          yref: "y",
          y0: standard,
          y1: critical,
          fillcolor: "rgba(217, 119, 6, 0.10)",
          line: { width: 0 },
        },
      ],
    };
  }, [activeStream, timeline]);

  const excursionChartData = useMemo(() => {
    if (!activeStream || activeStream.points.length === 0) return [];
    const xs = timeline.map((p) => p.label);
    return [
      {
        type: "bar",
        name: "Monthly excursion hours",
        x: xs,
        y: timeline.map((p) => p.point?.monthly_excursion_hours ?? null),
        marker: { color: "#ea580c" },
      },
      {
        type: "scatter",
        mode: "lines+markers",
        name: "Cumulative hours",
        x: xs,
        y: timeline.map((p) => p.point?.cumulative_excursion_hours ?? null),
        yaxis: "y2",
        line: { color: "#7c3aed", width: 2.2 },
      },
    ];
  }, [activeStream, timeline]);

  const excursionChartLayout = useMemo(
    () => ({
      title: { text: "API RP 584 IOW excursion hours", font: { size: 13 } },
      yaxis: { title: { text: "Monthly hours" } },
      yaxis2: { title: { text: "Cumulative" }, overlaying: "y", side: "right", showgrid: false },
      legend: { orientation: "h", y: -0.24 },
    }),
    [],
  );

  return (
    <section className="wave-a-workspace" aria-label="OT telemetry, IOW drift, and engineering checks">
      <div className="wave-a-header">
        <div>
          <h2>OT telemetry, API RP 584 IOW drift, and engineering checks</h2>
          <p className="wave-a-sub">
            {syncedIow?.safety_boundary_note ||
              "Checking the issued operating history."}
            {syncedIow?.streams.length ? " Operating limits are inherited assumptions." : ""}
          </p>
        </div>

        <div className="wave-a-controls">
          <label className="wave-a-field">
            <span>Cutoff month</span>
            <select
              aria-label="Cutoff month"
              value={asOfMonth}
              onChange={(e) => setAsOfMonth(e.target.value)}
            >
              {MONTHS.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </label>

          <label className="wave-a-field">
            <span>Monitored asset</span>
            <select
              aria-label="Monitored asset"
              value={selectedAssetTag}
              onChange={(e) => handleSelectAsset(e.target.value)}
            >
              {(syncedIow?.streams || []).map((s) => (
                <option key={s.stream_id} value={s.equipment_tag}>
                  {s.equipment_tag} ({s.instrument_tag})
                </option>
              ))}
              {equipment
                .filter((eq) => !(syncedIow?.streams || []).some((s) => s.equipment_tag === eq.tag))
                .map((eq) => (
                  <option key={eq.tag} value={eq.tag}>
                    {eq.tag} ({eq.equipment_class}, no visible stream)
                  </option>
                ))}
            </select>
          </label>
        </div>
      </div>

      {iowError && (
        <div className="notice err" role="alert">
          {iowError}
        </div>
      )}

      {iowLoading && !syncedIow && (
        <div className="wave-a-panel">Loading Unit 5A OT telemetry as of {asOfMonth}...</div>
      )}

      {syncedIow && (
        <div className="wave-a-metrics" aria-label="Operating context summary">
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">Source mode</span>
            <strong className="wave-a-metric-val">
              {syncedIow.bundle_version ? `World Model v2 · ${syncedIow.bundle_version}` : "Not established"}
            </strong>
          </div>
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">Critical IOW assets ({syncedIow.as_of_month})</span>
            <strong className="wave-a-metric-val tabular-nums">
              {syncedIow.summary.critical_exceedance_count ?? "Not established"}
            </strong>
          </div>
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">Standard IOW assets ({syncedIow.as_of_month})</span>
            <strong className="wave-a-metric-val tabular-nums">
              {syncedIow.summary.standard_exceedance_count ?? "Not established"}
            </strong>
          </div>
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">HOIS-RP-103 NII candidates</span>
            <strong className="wave-a-metric-val tabular-nums">
              {syncedIow.summary.nii_candidate_count ?? "Not established"}
            </strong>
          </div>
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">Sum of excursion hours ({syncedIow.as_of_month})</span>
            <strong className="wave-a-metric-val tabular-nums">
              {reading(syncedIow.summary.total_excursion_hours_as_of, "h")}
            </strong>
            <span className="metric-note">Hours on different instruments can overlap.</span>
          </div>
        </div>
      )}

      {syncedIow && activeStream && activeStream.points.length > 0 && (
        <div className="wave-a-charts-grid">
          <div className="wave-a-panel">
            <PlotlyChart
              data={trendChartData}
              layout={trendChartLayout}
              ariaLabel={`${activeStream.equipment_tag} operating trend with API RP 584 IOW limits`}
              height={300}
              theme={theme}
            />
            <p className="wave-a-footnote">
              {activeStream.physics_source} · {activeStream.damage_mechanism}.
              {activeStream.not_established_reason && ` ${activeStream.not_established_reason}`}
              {activeStream.recommended_scope_action ? ` Advisory action: ${activeStream.recommended_scope_action}` : ""}
            </p>
          </div>
          <div className="wave-a-panel">
            <PlotlyChart
              data={excursionChartData}
              layout={excursionChartLayout}
              ariaLabel={`${activeStream.equipment_tag} cumulative IOW excursion hours`}
              height={300}
              theme={theme}
            />
            <p className="wave-a-footnote">
              {basisLabel(activeStream.value_basis)} · {syncedIow.as_of_month} ·{" "}
              {STATUS_LABELS[activeStream.latest_iow_status_as_of] || activeStream.latest_iow_status_as_of},{" "}
              {reading(activeStream.latest_value_as_of, activeStream.unit)}.
              {activeStream.value_basis === "INHERITED_ASSUMPTION"
                ? " Inherited excursion hours"
                : " Time above the standard limit"} · {reading(activeStream.cumulative_excursion_hours_as_of, "h")} in total.
              {activeStream.value_basis !== "INHERITED_ASSUMPTION" &&
                " The monthly reading can miss excursions between samples."}
            </p>
          </div>
        </div>
      )}

      {syncedIow && !activeStream?.points.length && (
        <div className="wave-a-panel">
          <h3>OT historian stream ({selectedAssetTag})</h3>
          <p className="wave-a-footnote">
            Operating history for {selectedAssetTag} · Not established at {asOfMonth}.
            The isolation checks below use the equipment drawings.
          </p>
        </div>
      )}

      {syncedIow && (
        <div className="wave-a-panel">
          <h3>Monitored Unit 5A streams and HOIS-RP-103 NII screening ({syncedIow.as_of_month})</h3>
          <div className="wave-a-table-wrap">
            <table className="wave-a-table">
              <thead>
                <tr>
                  <th>Equipment</th>
                  <th>Instrument</th>
                  <th>Latest ({syncedIow.as_of_month})</th>
                  <th>IOW status</th>
                  <th>Excursion hours</th>
                  <th>NII candidate</th>
                </tr>
              </thead>
              <tbody>
                {syncedIow.streams.map((s) => (
                  <tr
                    key={s.stream_id}
                    className={s.equipment_tag === selectedAssetTag ? "is-selected-row" : ""}
                    onClick={() => handleSelectAsset(s.equipment_tag)}
                  >
                    <td>
                      <strong>{s.equipment_tag}</strong>
                    </td>
                    <td>{s.instrument_tag}</td>
                    <td className="tabular-nums">
                      {reading(s.latest_value_as_of, s.unit)}
                      <div className="metric-note">{basisLabel(s.value_basis)}</div>
                    </td>
                    <td>{STATUS_LABELS[s.latest_iow_status_as_of] || s.latest_iow_status_as_of}</td>
                    <td className="tabular-nums">{reading(s.cumulative_excursion_hours_as_of, "h")}</td>
                    <td>{!s.publication_evidence_complete ? "Review required" : s.nii_eligible_as_of ? "Yes (HOIS-RP-103 review)" : "Intrusive"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="wave-a-split-grid">
        <div className="wave-a-panel">
          <div className="wave-a-panel-head">
            <h3>Positive-isolation check and child-scope cascade ({selectedAssetTag})</h3>
            <select
              aria-label="Work type for child-scope cascade"
              value={workType}
              onChange={(e) => setWorkType(e.target.value)}
            >
              {WORK_TYPES.map((w) => (
                <option key={w.value} value={w.value}>
                  {w.label}
                </option>
              ))}
            </select>
          </div>

          {isolationError && (
            <div className="notice err" role="alert">
              {isolationError}
            </div>
          )}
          {isolationLoading && !syncedIsolation && (
            <p className="wave-a-footnote">Checking DEXPI isolation graph for {selectedAssetTag}...</p>
          )}

          {syncedIsolation && (
            <>
              <p className="wave-a-advisory-box">
                <strong>Advisory label:</strong> {syncedIsolation.safety_advisory_label} (closure:{" "}
                {syncedIsolation.closure_status.replaceAll("_", " ")}). {syncedIsolation.advisory_note}
              </p>
              <div className="wave-a-kv-row">
                <span>
                  Candidate envelopes:{" "}
                  <strong>{syncedIsolation.candidate_envelopes.join(", ") || "None (utility driver)"}</strong>
                </span>
                <span className="tabular-nums">
                  Boundary valves: <strong>{syncedIsolation.boundary_valve_count}</strong>
                </span>
                <span className="tabular-nums">
                  Protected PSVs: <strong>{syncedIsolation.protected_relief_valves.length}</strong>
                </span>
                {syncedIsolation.sheet && (
                  <button
                    type="button"
                    className="btn-subtle"
                    onClick={() => onOpenPid(syncedIsolation.sheet, syncedIsolation.equipment_tag)}
                  >
                    Open {syncedIsolation.sheet}
                  </button>
                )}
              </div>

              {syncedIsolation.protected_relief_valves.length > 0 && (
                <div className="wave-a-psv-list">
                  <strong>
                    All {syncedIsolation.protected_relief_valves.length} PSV relief-path checks (:ReliefValve PROTECTS,{" "}
                    selected asset first):
                  </strong>
                  <div className="wave-a-psv-scroll">
                    <table className="wave-a-table">
                      <thead>
                        <tr>
                          <th>PSV</th>
                          <th>Protects</th>
                          <th>Set (barg)</th>
                          <th>Evidence</th>
                        </tr>
                      </thead>
                      <tbody>
                        {syncedIsolation.protected_relief_valves.map((p) => (
                          <tr
                            key={`${p.psv_tag}-${p.protects_tag}`}
                            className={p.protects_selected_equipment ? "is-selected-row" : ""}
                          >
                            <td>
                              <strong>{p.psv_tag}</strong>
                            </td>
                            <td>
                              {p.protects_tag}
                              {p.protects_selected_equipment ? " (selected)" : ""}
                            </td>
                            <td className="tabular-nums">{p.set_pressure_barg ?? "n/a"}</td>
                            <td>{p.relief_path_evidence.replaceAll("_", " ")}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              <h4>
                Child-scope cascade ({syncedIsolation.work_type.replaceAll("_", " ")},{" "}
                <span className="tabular-nums">
                  {syncedIsolation.child_scope_cascade.total_cascade_hours} h
                </span>{" "}
                total)
              </h4>
              {syncedIsolation.child_scope_cascade.withheld ? (
                <p className="wave-a-advisory-box">{syncedIsolation.child_scope_cascade.reason}</p>
              ) : (
                <table className="wave-a-table">
                  <thead>
                    <tr>
                      <th>Category</th>
                      <th>Craft</th>
                      <th>Est. hours</th>
                      <th>Scope detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {syncedIsolation.child_scope_cascade.tasks.map((t) => (
                      <tr key={t.category}>
                        <td>{t.category.replaceAll("_", " ")}</td>
                        <td>{t.craft}</td>
                        <td className="tabular-nums">{t.estimated_hours} h</td>
                        <td>{t.summary}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          )}
        </div>

        <div className="wave-a-panel">
          <h3>Engineering basis, deferral assessment, and OSHA 1910.119(l) MOC ({selectedAssetTag})</h3>
          <div className="wave-a-moc-grid">
            <label className="wave-a-field">
              <span>Replacement-in-kind (RIK)</span>
              <select
                aria-label="Replacement-in-kind (RIK)"
                value={replacementInKind}
                onChange={(e) => setReplacementInKind(e.target.value as TriState)}
              >
                <option value="">Unanswered</option>
                <option value="yes">Yes</option>
                <option value="no">No</option>
              </select>
            </label>
            <label className="wave-a-field">
              <span>Metallurgy or material change</span>
              <select
                aria-label="Metallurgy or material change"
                value={changesMetallurgy}
                onChange={(e) => setChangesMetallurgy(e.target.value as TriState)}
              >
                <option value="">Unanswered</option>
                <option value="no">No</option>
                <option value="yes">Yes</option>
              </select>
            </label>
            <label className="wave-a-field">
              <span>Modifies PSV or safety device</span>
              <select
                aria-label="Modifies PSV or safety device"
                value={modifiesPsv}
                onChange={(e) => setModifiesPsv(e.target.value as TriState)}
              >
                <option value="">Unanswered</option>
                <option value="no">No</option>
                <option value="yes">Yes</option>
              </select>
            </label>
            <label className="wave-a-field">
              <span>Changes operating envelope</span>
              <select
                aria-label="Changes operating envelope"
                value={changesEnvelope}
                onChange={(e) => setChangesEnvelope(e.target.value as TriState)}
              >
                <option value="">Unanswered</option>
                <option value="no">No</option>
                <option value="yes">Yes</option>
              </select>
            </label>
            <label className="wave-a-field">
              <span>Extends temporary repair</span>
              <select
                aria-label="Extends temporary repair"
                value={tempRepairExt}
                onChange={(e) => setTempRepairExt(e.target.value as TriState)}
              >
                <option value="">Unanswered</option>
                <option value="no">No</option>
                <option value="yes">Yes</option>
              </select>
            </label>
          </div>

          {assessmentError && (
            <div className="notice err" role="alert">
              {assessmentError}
            </div>
          )}
          {assessmentLoading && !syncedAssessment && (
            <p className="wave-a-footnote">Evaluating engineering basis for {selectedAssetTag}...</p>
          )}

          {syncedAssessment && (
            <div className="wave-a-assessment">
              {syncedAssessment.engineering_basis.active_temporary_repairs.length > 0 && (
                <p className="wave-a-advisory-box">
                  <strong>Open temporary repair detected on register:</strong>{" "}
                  {syncedAssessment.engineering_basis.active_temporary_repairs.length} active record(s) on{" "}
                  {selectedAssetTag}.
                </p>
              )}

              <div className="wave-a-assess-block">
                <h4>Deferral disposition ({syncedAssessment.deferral_assessment.proposed_deferral_cycle})</h4>
                <p>
                  <strong>{syncedAssessment.deferral_assessment.disposition.replaceAll("_", " ")}</strong>
                </p>
                <p>{syncedAssessment.deferral_assessment.rationale}</p>
                <p className="wave-a-footnote">
                  Required human sign-off roles:{" "}
                  {syncedAssessment.deferral_assessment.required_signoff_roles.join(", ")}.
                </p>
              </div>

              <div className="wave-a-assess-block">
                <h4>{syncedAssessment.moc_screening.regulation_ref} screening</h4>
                <p>
                  <strong>
                    {syncedAssessment.moc_screening.moc_required === true
                      ? "MOC required"
                      : syncedAssessment.moc_screening.moc_required === false
                        ? "Replacement-in-Kind screened"
                        : "Incomplete screening (inputs required)"}
                  </strong>{" "}
                  (routes to {syncedAssessment.moc_screening.routing_role})
                </p>
                <p>{syncedAssessment.moc_screening.screening_summary}</p>
                {syncedAssessment.moc_screening.triggers.length > 0 && (
                  <ul>
                    {syncedAssessment.moc_screening.triggers.map((tr) => (
                      <li key={tr}>{tr}</li>
                    ))}
                  </ul>
                )}
              </div>

              <p className="wave-a-footnote">{syncedAssessment.human_authority_note}</p>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
