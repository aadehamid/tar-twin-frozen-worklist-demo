import { useEffect, useMemo, useState } from "react";
import { twinApi } from "../api";
import type {
  EngineeringAssessResponse,
  EquipmentDetail,
  IsolationVerifyResponse,
  TelemetryIowResponse,
} from "../types";
import { PlotlyChart } from "./PlotlyChart";

interface TelemetryEngineeringViewProps {
  selectedTag: string;
  equipment: EquipmentDetail[];
  theme: "light" | "dark";
  onSelectTag: (tag: string) => void;
  onOpenPid: (sheetNo: string, tag: string) => void;
}

const MONTHS = [
  "T-12", "T-11", "T-10", "T-9", "T-8", "T-7", "T-6", "T-5", "T-4", "T-3", "T-2", "T-1", "T-0",
];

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
};

export function TelemetryEngineeringView({
  selectedTag,
  equipment,
  theme,
  onSelectTag,
  onOpenPid,
}: TelemetryEngineeringViewProps) {
  const [asOfMonth, setAsOfMonth] = useState<string>("T-0");
  const [iowData, setIowData] = useState<TelemetryIowResponse | null>(null);
  const [activeStreamTag, setActiveStreamTag] = useState<string>(selectedTag || "R-5102");
  const [workType, setWorkType] = useState<string>("");
  const [isolation, setIsolation] = useState<IsolationVerifyResponse | null>(null);
  const [assessment, setAssessment] = useState<EngineeringAssessResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Engineering / MOC screening controls
  const [replacementInKind, setReplacementInKind] = useState<boolean>(true);
  const [changesMetallurgy, setChangesMetallurgy] = useState<boolean>(false);
  const [modifiesPsv, setModifiesPsv] = useState<boolean>(false);
  const [changesEnvelope, setChangesEnvelope] = useState<boolean>(false);
  const [tempRepairExt, setTempRepairExt] = useState<boolean>(false);

  useEffect(() => {
    let active = true;
    twinApi
      .telemetryIow(asOfMonth)
      .then((res) => {
        if (!active) return;
        setIowData(res);
        setError(null);
        const hasTag = res.streams.some((s) => s.equipment_tag === activeStreamTag);
        if (!hasTag && res.streams.length > 0) {
          setActiveStreamTag(res.streams[0].equipment_tag);
        }
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load OT telemetry");
      });
    return () => {
      active = false;
    };
  }, [asOfMonth]);

  const activeStream = useMemo(() => {
    if (!iowData) return null;
    return (
      iowData.streams.find((s) => s.equipment_tag === activeStreamTag) ||
      iowData.streams[0] ||
      null
    );
  }, [iowData, activeStreamTag]);

  const inspectTag = activeStream?.equipment_tag || selectedTag || "R-5102";

  useEffect(() => {
    let active = true;
    twinApi
      .verifyIsolation(inspectTag, workType || undefined)
      .then((res) => {
        if (active) setIsolation(res);
      })
      .catch(() => {
        if (active) setIsolation(null);
      });
    return () => {
      active = false;
    };
  }, [inspectTag, workType]);

  useEffect(() => {
    let active = true;
    twinApi
      .assessEngineering({
        equipment_tag: inspectTag,
        proposed_deferral_cycle: "TAR-5A-2032",
        replacement_in_kind: replacementInKind,
        changes_metallurgy: changesMetallurgy,
        modifies_psv_or_safety_device: modifiesPsv,
        changes_operating_envelope: changesEnvelope,
        temporary_repair_extension: tempRepairExt,
        as_of_month: asOfMonth,
      })
      .then((res) => {
        if (active) setAssessment(res);
      })
      .catch(() => {
        if (active) setAssessment(null);
      });
    return () => {
      active = false;
    };
  }, [
    inspectTag,
    replacementInKind,
    changesMetallurgy,
    modifiesPsv,
    changesEnvelope,
    tempRepairExt,
    asOfMonth,
  ]);

  const trendChartData = useMemo(() => {
    if (!activeStream) return [];
    const xs = activeStream.points.map((p) => p.month_label);
    const ys = activeStream.points.map((p) => p.value);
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
  }, [activeStream]);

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
  }, [activeStream]);

  const excursionChartData = useMemo(() => {
    if (!activeStream) return [];
    const xs = activeStream.points.map((p) => p.month_label);
    return [
      {
        type: "bar",
        name: "Monthly excursion hours",
        x: xs,
        y: activeStream.points.map((p) => p.monthly_excursion_hours),
        marker: { color: "#ea580c" },
      },
      {
        type: "scatter",
        mode: "lines+markers",
        name: "Cumulative hours",
        x: xs,
        y: activeStream.points.map((p) => p.cumulative_excursion_hours),
        yaxis: "y2",
        line: { color: "#7c3aed", width: 2.2 },
      },
    ];
  }, [activeStream]);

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
            {iowData?.safety_boundary_note ||
              "Operating context rooted in Pearland Petroleum Corporation WM-3 physics and DEXPI plant connectivity."}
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
              value={inspectTag}
              onChange={(e) => {
                setActiveStreamTag(e.target.value);
                onSelectTag(e.target.value);
              }}
            >
              {(iowData?.streams || []).map((s) => (
                <option key={s.stream_id} value={s.equipment_tag}>
                  {s.equipment_tag} ({s.instrument_tag})
                </option>
              ))}
              {equipment
                .filter((eq) => !(iowData?.streams || []).some((s) => s.equipment_tag === eq.tag))
                .map((eq) => (
                  <option key={eq.tag} value={eq.tag}>
                    {eq.tag} ({eq.equipment_class})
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

      {iowData && (
        <div className="wave-a-metrics" aria-label="Operating context summary">
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">Source mode</span>
            <strong className="wave-a-metric-val">
              {iowData.envelope.data_mode === "ppc_live" ? "PPC live" : "PPC unit5a-v2 projection"}
            </strong>
          </div>
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">Critical IOW assets</span>
            <strong className="wave-a-metric-val tabular-nums">
              {iowData.summary.critical_exceedance_count}
            </strong>
          </div>
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">Standard IOW assets</span>
            <strong className="wave-a-metric-val tabular-nums">
              {iowData.summary.standard_exceedance_count}
            </strong>
          </div>
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">HOIS-RP-103 NII candidates</span>
            <strong className="wave-a-metric-val tabular-nums">
              {iowData.summary.nii_candidate_count}
            </strong>
          </div>
          <div className="wave-a-metric">
            <span className="wave-a-metric-label">Total excursion hours ({asOfMonth})</span>
            <strong className="wave-a-metric-val tabular-nums">
              {iowData.summary.total_excursion_hours_as_of} h
            </strong>
          </div>
        </div>
      )}

      {activeStream && (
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
              Physics lineage: {activeStream.physics_source}. Damage mechanism: {activeStream.damage_mechanism}.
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
              Current status ({asOfMonth}): {STATUS_LABELS[activeStream.latest_iow_status_as_of] || activeStream.latest_iow_status_as_of}, {activeStream.latest_value_as_of} {activeStream.unit}, {activeStream.cumulative_excursion_hours_as_of} cumulative excursion hours.
            </p>
          </div>
        </div>
      )}

      {iowData && (
        <div className="wave-a-panel">
          <h3>Monitored Unit 5A streams and HOIS-RP-103 NII screening</h3>
          <div className="wave-a-table-wrap">
            <table className="wave-a-table">
              <thead>
                <tr>
                  <th>Equipment</th>
                  <th>Instrument</th>
                  <th>Latest ({asOfMonth})</th>
                  <th>IOW status</th>
                  <th>Excursion hours</th>
                  <th>NII candidate</th>
                </tr>
              </thead>
              <tbody>
                {iowData.streams.map((s) => (
                  <tr
                    key={s.stream_id}
                    className={s.equipment_tag === inspectTag ? "is-selected-row" : ""}
                    onClick={() => {
                      setActiveStreamTag(s.equipment_tag);
                      onSelectTag(s.equipment_tag);
                    }}
                  >
                    <td>
                      <strong>{s.equipment_tag}</strong>
                    </td>
                    <td>{s.instrument_tag}</td>
                    <td className="tabular-nums">
                      {s.latest_value_as_of} {s.unit}
                    </td>
                    <td>{STATUS_LABELS[s.latest_iow_status_as_of] || s.latest_iow_status_as_of}</td>
                    <td className="tabular-nums">{s.cumulative_excursion_hours_as_of} h</td>
                    <td>{s.nii_eligible_as_of ? "Yes (HOIS-RP-103 review)" : "Intrusive"}</td>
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
            <h3>Positive-isolation check and child-scope cascade ({inspectTag})</h3>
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

          {isolation && (
            <>
              <p className="wave-a-advisory-box">
                <strong>Advisory label:</strong> {isolation.safety_advisory_label}. {isolation.advisory_note}
              </p>
              <div className="wave-a-kv-row">
                <span>
                  Candidate envelopes:{" "}
                  <strong>{isolation.candidate_envelopes.join(", ") || "None (utility driver)"}</strong>
                </span>
                <span className="tabular-nums">
                  Boundary valves: <strong>{isolation.boundary_valve_count}</strong>
                </span>
                <span className="tabular-nums">
                  Protected PSVs: <strong>{isolation.protected_relief_valves.length}</strong>
                </span>
                {isolation.sheet && (
                  <button
                    type="button"
                    className="btn-subtle"
                    onClick={() => onOpenPid(isolation.sheet, isolation.equipment_tag)}
                  >
                    Open {isolation.sheet}
                  </button>
                )}
              </div>

              {isolation.protected_relief_valves.length > 0 && (
                <div className="wave-a-psv-list">
                  <strong>PSV relief-path checks (:ReliefValve PROTECTS):</strong>
                  <ul>
                    {isolation.protected_relief_valves.slice(0, 6).map((p) => (
                      <li key={p.psv_tag}>
                        <strong>{p.psv_tag}</strong> protects {p.protects_tag}
                        {p.set_pressure_barg ? ` (${p.set_pressure_barg} barg)` : ""}: {p.isolation_check}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <h4>
                Child-scope cascade ({isolation.work_type.replaceAll("_", " ")},{" "}
                <span className="tabular-nums">{isolation.child_scope_cascade.total_cascade_hours} h</span> total)
              </h4>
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
                  {isolation.child_scope_cascade.tasks.map((t) => (
                    <tr key={t.category}>
                      <td>{t.category.replaceAll("_", " ")}</td>
                      <td>{t.craft}</td>
                      <td className="tabular-nums">{t.estimated_hours} h</td>
                      <td>{t.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </div>

        <div className="wave-a-panel">
          <h3>Engineering basis, deferral assessment, and OSHA 1910.119(l) MOC</h3>
          <div className="wave-a-checkbox-grid">
            <label>
              <input
                type="checkbox"
                checked={replacementInKind}
                onChange={(e) => setReplacementInKind(e.target.checked)}
              />
              Replacement-in-kind (RIK)
            </label>
            <label>
              <input
                type="checkbox"
                checked={changesMetallurgy}
                onChange={(e) => setChangesMetallurgy(e.target.checked)}
              />
              Metallurgy or material change
            </label>
            <label>
              <input
                type="checkbox"
                checked={modifiesPsv}
                onChange={(e) => setModifiesPsv(e.target.checked)}
              />
              Modifies PSV or safety device
            </label>
            <label>
              <input
                type="checkbox"
                checked={changesEnvelope}
                onChange={(e) => setChangesEnvelope(e.target.checked)}
              />
              Changes operating envelope
            </label>
            <label>
              <input
                type="checkbox"
                checked={tempRepairExt}
                onChange={(e) => setTempRepairExt(e.target.checked)}
              />
              Extends temporary repair
            </label>
          </div>

          {assessment && (
            <div className="wave-a-assessment">
              <div className="wave-a-assess-block">
                <h4>Deferral disposition ({assessment.deferral_assessment.proposed_deferral_cycle})</h4>
                <p>
                  <strong>{assessment.deferral_assessment.disposition.replaceAll("_", " ")}</strong>
                </p>
                <p>{assessment.deferral_assessment.rationale}</p>
                <p className="wave-a-footnote">
                  Required human sign-off roles: {assessment.deferral_assessment.required_signoff_roles.join(", ")}.
                </p>
              </div>

              <div className="wave-a-assess-block">
                <h4>{assessment.moc_screening.regulation_ref} screening</h4>
                <p>
                  <strong>
                    {assessment.moc_screening.moc_required ? "MOC required" : "No MOC trigger detected"}
                  </strong>{" "}
                  (routes to {assessment.moc_screening.routing_role})
                </p>
                <p>{assessment.moc_screening.screening_summary}</p>
                {assessment.moc_screening.triggers.length > 0 && (
                  <ul>
                    {assessment.moc_screening.triggers.map((tr) => (
                      <li key={tr}>{tr}</li>
                    ))}
                  </ul>
                )}
              </div>

              <p className="wave-a-footnote">{assessment.human_authority_note}</p>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
