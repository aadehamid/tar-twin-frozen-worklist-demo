import React, { useEffect, useMemo, useRef, useState } from "react";
import { select } from "d3-selection";
import { zoom, zoomIdentity, type ZoomBehavior } from "d3-zoom";
import { twinApi } from "../api";
import { EquipmentMark, PlantLayout, plotFrame } from "./PlantDrawing";
import { getScopeClassification } from "../classification";
import type {
  ClustersPayload,
  CutLineResult,
  EquipmentDetail,
  PlotLayer,
  PlotPlanData,
  ScopeItem,
} from "../types";

import { scopeTag, type Navigate, type PlannerLocation } from "../plannerLocation";
import { shiftWindow, useDecisionData, useRead } from "../decisionData";
import { DecisionInspector, MeetingHeader, PlanningStrip } from "./DecisionInspector";

interface PlotPlanViewProps {
  location: PlannerLocation;
  navigate: Navigate;
  signedIn: boolean;
  onSignIn: () => void;
  onSelectRequest: (request: string) => void;
  exerciseId: string;
  plotPlan: PlotPlanData | null;
  equipment: EquipmentDetail[];
  scopeItems: ScopeItem[];
  clusters: ClustersPayload | null;
  cutLine: CutLineResult | null;
  layer: PlotLayer;
  onLayerChange: (layer: PlotLayer) => void;
  highlightedTags: string[];
  onSelectTag: (tag: string) => void;
  onOpenPid: (sheetNo: string, tag: string) => void;
  onOpenGraph: (tag: string) => void;
  onOpenTrace: (requestId: string) => void;
  onRaiseChangeRequest: (tag: string) => void;
  onOpenDocuments?: (tag: string) => void;
}



export const PlotPlanView: React.FC<PlotPlanViewProps> = ({
  exerciseId, location, navigate, signedIn, onSignIn, onSelectRequest,
  plotPlan,
  equipment,
  scopeItems,
  clusters,
  cutLine,
  layer,
  onLayerChange,
  highlightedTags,
  onSelectTag,
  onOpenPid,
  onOpenGraph,
  onOpenTrace,
  onRaiseChangeRequest,
  onOpenDocuments,
}) => {
  const [focusArea, setFocusArea] = useState(() => window.matchMedia("(max-width: 620px)").matches);
  const focus = focusArea ? equipment.find((eq) => eq.tag === location.tag)?.area : undefined;
  const svgRef = useRef<SVGSVGElement>(null);
  const gRef = useRef<SVGGElement>(null);
  const zoomBehaviorRef = useRef<ZoomBehavior<SVGSVGElement, unknown> | null>(null);
  const { month, panel, shift, tag: selectedTag } = location;
  const reads = useDecisionData(location, signedIn, scopeItems);
  const assetCtx = reads.context.data;
  const impact = useRead(month === "T-0" && selectedTag ? selectedTag : null,
    (signal) => twinApi.equipmentImpact(selectedTag, exerciseId, signal), scopeItems).data;
  const [tempSearch, setTempSearch] = useState("");
  const repairRows = useRead(signedIn ? month : null,
    (signal) => twinApi.temporaryRepairs(exerciseId, "", month, signal), scopeItems);
  const tempRepairs = !signedIn || repairRows.error ? null : repairRows.data?.filter((r) =>
    [r.tag, r.repair_id, r.repair_type, r.summary, r.parent_equipment].join(" ").toLowerCase().includes(tempSearch.trim().toLowerCase()));
  const review = panel === "shift" && reads.schedule.data?.schedule_available
    ? shiftWindow(reads.schedule.data, shift) : null;

  useEffect(() => {
    if (!svgRef.current || !gRef.current) return;
    const svgSel = select(svgRef.current);
    const gSel = select(gRef.current);
    const zb = zoom<SVGSVGElement, unknown>()
      .scaleExtent([0.8, 5])
      .filter((event) => event.type === "wheel" ? (event.ctrlKey || event.metaKey)
        : event.type === "touchstart" ? event.touches.length >= 2 : !event.button)
      .on("zoom", (event) => {
        gSel.attr("transform", event.transform.toString());
      });
    zoomBehaviorRef.current = zb;
    svgSel.call(zb).call(zb.transform, zoomIdentity);
    return () => {
      svgSel.on(".zoom", null);
    };
  }, [plotPlan, focus]);

  const handleZoom = (factor: number) => {
    if (!svgRef.current || !zoomBehaviorRef.current) return;
    select(svgRef.current).call(zoomBehaviorRef.current.scaleBy, factor);
  };

  const handleReset = () => {
    if (!svgRef.current || !zoomBehaviorRef.current) return;
    select(svgRef.current).call(zoomBehaviorRef.current.transform, zoomIdentity);
  };

  const eqByTag = useMemo(() => {
    const m = new Map<string, EquipmentDetail>();
    for (const e of equipment) m.set(e.tag, e);
    return m;
  }, [equipment]);

  const jobsByTag = useMemo(() => {
    const m = new Map<string, ScopeItem[]>();
    for (const it of scopeItems) {
      const targetTag = scopeTag(it);
      if (targetTag) {
        const list = m.get(targetTag) ?? [];
        list.push(it);
        m.set(targetTag, list);
      }
    }
    return m;
  }, [scopeItems]);

  const clusterTags = useMemo(() => {
    const iso = new Set<string>();
    const scaf = new Set<string>();
    const acc = new Set<string>();
    if (clusters) {
      for (const c of clusters.isolation_clusters) c.equipment_tags.forEach((t) => iso.add(t));
      for (const c of clusters.scaffold_clusters) c.equipment_tags.forEach((t) => scaf.add(t));
      for (const c of clusters.access_clusters) c.equipment_tags.forEach((t) => acc.add(t));
    }
    return { iso, scaf, acc };
  }, [clusters]);

  const cutLineSets = useMemo(() => {
    const above = new Set(cutLine?.above_ids ?? []);
    const below = new Set(cutLine?.below_ids ?? []);
    return { above, below };
  }, [cutLine]);

  const highlightSet = useMemo(() => new Set(highlightedTags), [highlightedTags]);

  const colorForTag = (tag: string): string => {
    const jobs = jobsByTag.get(tag) ?? [];
    if (highlightSet.has(tag)) {
      return "#38bdf8";
    }
    if (layer === "match_status") {
      if (jobs.length === 0) return "#8595a6";
      const hasReview = jobs.some((j) => j.match_status === "needs_review");
      if (hasReview) return "#f59e0b";
      return "#34d399";
    }
    if (layer === "clusters") {
      if (clusterTags.scaf.has(tag)) return "#f59e0b";
      if (clusterTags.acc.has(tag)) return "#38bdf8";
      if (clusterTags.iso.has(tag)) return "#34d399";
      return "#8595a6";
    }
    if (layer === "cut_line") {
      const hasBelow = jobs.some((j) => cutLineSets.below.has(j.request_id));
      const hasAbove = jobs.some((j) => cutLineSets.above.has(j.request_id));
      if (hasBelow && !hasAbove) return "#f87171";
      if (hasBelow && hasAbove) return "#f59e0b";
      if (hasAbove) return "#34d399";
      return "#8595a6";
    }
    // post-freeze changes
    const hasLate = jobs.some((j) => j.work_type_label === "LateScopeAdd" || j.version > 1);
    if (hasLate) return "#f59e0b";
    return "#8595a6";
  };

  const activeEq = selectedTag ? eqByTag.get(selectedTag) ?? null : equipment[0] ?? null;
  const activeJobs = month === "T-0" && activeEq ? jobsByTag.get(activeEq.tag) ?? [] : [];
  const actions = { location, navigate, reads, signedIn, onSignIn, onSelectRequest, onSelectTag, scopeItems };

  if (!plotPlan) {
    return <div className="surface-panel">Loading Unit 5A plot plan...</div>;
  }

  const layers = month === "T-0" && panel !== "shift";
  const visibleAreas = review?.open ? review.review.affected_areas : [];
  const selectedOption = reads.comparison.data?.cases[location.scenario];
  const inOption = new Set(selectedOption?.included_ids);
  const cut = (item: ScopeItem) => inOption.has(item.request_id);

  return (
    <div className="planning">
      <MeetingHeader {...actions} equipment={equipment} />
      <div className="planning-grid">
        <div className="planning-left">
          <PlanningStrip {...actions} />
          <div className="map-frame">
      <div className="map-head">
        <button className="focus-area" type="button" aria-pressed={Boolean(focus)}
          onClick={() => setFocusArea(!focusArea)} disabled={!activeEq}>
          {focus ? "Whole unit" : `Focus ${activeEq?.area ?? "area"}`}
        </button>
        {layers ? <div className="segmented" role="radiogroup" aria-label="Plot plan overlay layer">
          {(
            [
              ["match_status", "Match status"],
              ["clusters", "Clusters"],
              ["cut_line", "Cut line"],
              ["changes", "Post-freeze changes"],
            ] as [PlotLayer, string][]
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="radio"
              aria-checked={layer === id}
              onClick={() => onLayerChange(id)}
            >
              {label}
            </button>
          ))}
        </div> : <span className="map-title">{panel === "shift" ? `Shift ${shift} · area review` : "Equipment locations"}</span>}
      </div>

        <div className="plot-canvas-wrap">
          <div className="plot-toolbar">
            <div className="plot-legend">
              {!layers ? <span>{review?.open ? "Hatched areas need review · Amber marks overlaps" : "Schematic · select equipment"}</span> : <>
              {layer === "match_status" && (
                <>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#34d399" }} /> Accepted scope
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#f59e0b" }} /> Needs review
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#38bdf8" }} /> Explore highlight
                  </span>
                </>
              )}
              {layer === "clusters" && (
                <>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#f59e0b" }} /> Scaffold cluster
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#38bdf8" }} /> Access cluster
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#34d399" }} /> Isolation envelope
                  </span>
                </>
              )}
              {layer === "cut_line" && (
                <>
                  <span>{selectedOption ? "Selected option" : "Expert preview"}</span>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#34d399" }} /> Above cut line
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#f59e0b" }} /> Mixed above/below
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#f87171" }} /> Below cut line
                  </span>
                </>
              )}
              {layer === "changes" && (
                <>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#f59e0b" }} /> Post-freeze / revised scope
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch" style={{ background: "#3d5578" }} /> Unchanged baseline
                  </span>
                </>
              )}
              </>}
            </div>
            <div className="zoom-tools">
              <span className="map-caption">Schematic</span>
              <button type="button" className="btn-subtle" onClick={() => handleZoom(1.25)}>
                <span aria-hidden="true">+</span><span className="sr-only">Zoom in</span>
              </button>
              <button type="button" className="btn-subtle" onClick={() => handleZoom(0.8)}>
                <span aria-hidden="true">−</span><span className="sr-only">Zoom out</span>
              </button>
              <button type="button" className="btn-subtle" onClick={handleReset}>
                Reset view
              </button>
            </div>
          </div>

          <svg
            ref={svgRef}
            className="plot-svg"
            viewBox={plotFrame(plotPlan, focus)}
            aria-label="Unit 5A 2D plot plan" aria-description="Schematic equipment locations. Not to scale."
          >
            <g ref={gRef}>
              <PlantLayout plan={plotPlan} reviewAreas={visibleAreas} focus={focus} />
              {plotPlan.equipment.filter((eq) => !focus || eq.area === focus).map((eq) => {
                const tag = eq.tag;
                const overlap = review?.activeTags.has(tag);
                const jobs = jobsByTag.get(tag) ?? [];
                let color = layers ? colorForTag(tag) : overlap ? "#ffb339" : "#90a1b4";
                if (layers && layer === "cut_line" && selectedOption && jobs.length) {
                  color = jobs.every(cut) ? "#34d399" : jobs.some(cut) ? "#f59e0b" : "#f87171";
                }
                return <EquipmentMark key={tag} asset={eq} kind={eqByTag.get(tag)?.equipment_class ?? ""}
                  selected={activeEq?.tag === tag} highlighted={Boolean(overlap || highlightSet.has(tag))}
                  color={color} count={layers ? jobs.length : undefined} onPick={() => onSelectTag(tag)} />;
              })}
            </g>
          </svg>
        </div>

          </div>
        </div>
        <DecisionInspector {...actions} asset={activeEq} jobs={activeJobs}
          onOpenPid={onOpenPid} onOpenGraph={onOpenGraph} onRaise={onRaiseChangeRequest}
          onOpenDocuments={onOpenDocuments}>
          {activeEq && (
            <details className="tech-fold">
              <summary>Equipment record and connections</summary>
              <dl className="kv-list">
                <dt>Class</dt>
                <dd>{activeEq.equipment_class}</dd>
                <dt>Area</dt>
                <dd className="mono">{activeEq.area}</dd>
                <dt>P&ID sheet</dt>
                <dd className="mono">{activeEq.sheet}</dd>
                <dt>Envelopes</dt>
                <dd className="mono">{activeEq.envelopes.join(", ") || "None"}</dd>
                <dt>Position</dt>
                <dd className="mono">
                  {activeEq.plot_position
                    ? `x ${activeEq.plot_position.x ?? activeEq.plot_position.x_m ?? 0} m, y ${activeEq.plot_position.y ?? activeEq.plot_position.y_m ?? 0} m, el ${activeEq.plot_position.elevation ?? activeEq.plot_position.elevation_m ?? "unknown"} m`
                    : "n/a"}
                </dd>
                <dt>Nozzles</dt>
                <dd className="mono">{activeEq.nozzles.map((n) => n.sub_tag).join(", ") || "None"}</dd>
              </dl>

              {impact && impact.tag === activeEq.tag && (
                <div style={{ marginBottom: "0.85rem" }}>
                  <h3 className="panel-heading">Upstream and downstream knock-on impact</h3>
                  <p style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)", marginTop: 0, lineHeight: 1.45 }}>
                    {impact.knock_on_summary}
                  </p>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.5rem", marginBottom: "0.5rem" }}>
                    <div style={{ padding: "0.5rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
                      <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)", marginBottom: 4 }}>Upstream feeds</div>
                      <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                        {impact.upstream_tags.length > 0 ? (
                          impact.upstream_tags.map((nb) => (
                            <button
                              key={nb.tag}
                              type="button"
                              className="btn-subtle"
                              style={{ padding: "2px 6px", fontSize: "var(--text-xs)" }}
                              onClick={() => onSelectTag(nb.tag)}
                              title={`${nb.active_request_count} active jobs (${nb.total_hours}h) on ${nb.sheet}`}
                            >
                              {nb.tag} ({nb.active_request_count})
                            </button>
                          ))
                        ) : (
                          <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)" }}>Unit feed limit</span>
                        )}
                      </div>
                    </div>
                    <div style={{ padding: "0.5rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
                      <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)", marginBottom: 4 }}>Downstream targets</div>
                      <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                        {impact.downstream_tags.length > 0 ? (
                          impact.downstream_tags.map((nb) => (
                            <button
                              key={nb.tag}
                              type="button"
                              className="btn-subtle"
                              style={{ padding: "2px 6px", fontSize: "var(--text-xs)" }}
                              onClick={() => onSelectTag(nb.tag)}
                              title={`${nb.active_request_count} active jobs (${nb.total_hours}h) on ${nb.sheet}`}
                            >
                              {nb.tag} ({nb.active_request_count})
                            </button>
                          ))
                        ) : (
                          <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)" }}>Unit product limit</span>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {!assetCtx && <p className="metric-note">Equipment history unavailable.</p>}
              {assetCtx && !assetCtx.repair_register_available && (
                <p className="tone-warn">Repair register unavailable for this role and date.</p>
              )}
              {assetCtx && assetCtx.tag === activeEq.tag && (
                <div style={{ marginBottom: "0.85rem", padding: "0.65rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                    <h3 className="panel-heading" style={{ margin: 0 }}>Asset context (remote estimating)</h3>
                    <span className="pill" style={{ fontSize: "10px" }}>SYNTHETIC</span>
                  </div>
                  <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)", marginBottom: 6 }}>
                    <strong>Condition:</strong> {assetCtx.inspection_summary.condition_grade} · RBI {assetCtx.inspection_summary.rbi_risk_tier} · Last insp. {assetCtx.inspection_summary.last_inspection_date}
                  </div>
                  {assetCtx.prior_tar_history.map((h) => (
                    <div key={h.tar_event} style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)", marginBottom: 6 }}>
                      <strong>{h.tar_event} actuals:</strong> {h.actual_hours}h actual vs {h.estimated_hours}h est {h.variance_pct != null && " (" + (h.variance_pct >= 0 ? "+" : "") + h.variance_pct + "%)"}. {h.lesson_learned}
                    </div>
                  ))}
                  {assetCtx.p6_schedule_history && (
                    <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)", marginBottom: 4 }}>
                      <strong>P6 schedule ({assetCtx.p6_schedule_history.activity_id}):</strong>{" "}
                      {assetCtx.p6_schedule_history.actual_duration_days}d actual vs {assetCtx.p6_schedule_history.planned_duration_days}d plan
                      {" · "}Float {assetCtx.p6_schedule_history.total_float_days}d
                      {assetCtx.p6_schedule_history.critical_path ? " (Critical path)" : ""}. {assetCtx.p6_schedule_history.note}
                    </div>
                  )}
                  {assetCtx.epcc_cost_history && (
                    <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)", marginBottom: 6 }}>
                      <strong>EPCC cost ({assetCtx.epcc_cost_history.cost_code}):</strong>{" "}
                      ${assetCtx.epcc_cost_history.actual_cost_usd.toLocaleString()} actual vs ${assetCtx.epcc_cost_history.estimated_cost_usd.toLocaleString()} est {assetCtx.epcc_cost_history.variance_pct != null && " (" + (assetCtx.epcc_cost_history.variance_pct >= 0 ? "+" : "") + assetCtx.epcc_cost_history.variance_pct + "%)"} · {assetCtx.epcc_cost_history.variance_driver}.
                    </div>
                  )}
                  <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)", marginBottom: 4 }}>
                    <strong>Norms benchmarks:</strong>{" "}
                    {assetCtx.norms_benchmarks.map((n) => `${n.task} (${n.norm_hours}h ${n.primary_craft})`).join(" | ")}
                  </div>
                  {assetCtx.temporary_repairs.length > 0 && (
                    <div className="notice warn" style={{ marginTop: 6, marginBottom: 0, padding: "0.45rem 0.6rem", fontSize: "var(--text-xs)" }}>
                      <strong>Phase 7 open temporary repair:</strong>{" "}
                      {assetCtx.temporary_repairs.map((t) => `${t.repair_id} (${t.repair_type}): ${t.summary}`).join(" ")}
                    </div>
                  )}
                </div>
              )}

              {month === "T-0" && <>
              <hr className="section-divider" />
              <h3 className="panel-heading">Work requests on this asset</h3>
              {activeJobs.length === 0 ? (
                <p style={{ fontSize: "var(--text-sm)", color: "var(--ink-muted)", margin: 0 }}>
                  No accepted scope items resolved to {activeEq.tag} yet.
                </p>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem", maxHeight: "260px", overflowY: "auto" }}>
                  {activeJobs.map((job) => {
                    const badge = getScopeClassification(job);
                    return (
                      <button
                        key={job.request_id}
                        type="button"
                        className="explore-row-btn"
                        onClick={() => onOpenTrace(job.request_id)}
                      >
                        <span className="explore-row-id" style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem" }}>
                          {job.request_id}
                          <span className={`pill origin-pill origin-${badge.tone}`}>{badge.shortLabel}</span>
                        </span>
                        <span className="explore-row-desc">{job.title}</span>
                        <span className="explore-row-desc" style={{ color: "var(--ink-muted)" }}>
                          RIPT {job.ript_score} · {job.estimate_hours.toLocaleString()} hrs · ${job.estimate_cost_usd.toLocaleString()}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
              </>}
            </details>
          )}
        </DecisionInspector>
      </div>

      {/* Phase 7 Lookback: Collapsible Searchable Open Temporary Repairs Register */}
      <details className="surface-panel lookback-accordion" style={{ marginTop: "1rem" }}>
        <summary className="lookback-summary">
          <h2 className="panel-heading lookback-heading">
            {tempRepairs === null ? "Register unavailable" : tempRepairs === undefined
              ? "Reading the repair register…" : `Open temporary repairs (${tempRepairs.length})`}
          </h2>
          <span className="lookback-subtitle">
            {tempRepairs === null ? "Check access and the evidence date." : "2025 turnaround lookback"}
          </span>
          <span className="lookback-chevron" aria-hidden="true">
            Expand / collapse
          </span>
        </summary>
        {tempRepairs === null ? <p>Repair register unavailable for this role and date.</p> : <div className="lookback-body">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.75rem" }}>
            <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
              Click any repair row to highlight its equipment tag on the 2D plot plan and inspect permanent scope coverage.
            </div>
            <input
              type="search"
              aria-label="Search temporary repairs"
              placeholder="Filter by tag, clamp, wrap, plug..."
              value={tempSearch}
              onChange={(e) => setTempSearch(e.target.value)}
              style={{ width: 240 }}
            />
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
            <thead>
              <tr>
                <th>Repair ID</th>
                <th>Tag</th>
                <th>Area</th>
                <th>Repair type</th>
                <th>Installed</th>
                <th>Summary</th>
                <th>TAR coverage</th>
              </tr>
            </thead>
            <tbody>
              {tempRepairs?.map((tr) => (
                <tr
                  key={tr.repair_id}
                  style={{ cursor: "pointer" }}
                  onClick={() => onSelectTag(tr.parent_equipment || tr.tag)}
                >
                  <td className="mono">{tr.repair_id}</td>
                  <td className="mono"><strong>{tr.tag}</strong></td>
                  <td className="mono">{tr.area}</td>
                  <td>{tr.repair_type}</td>
                  <td className="mono">{tr.installed_date ?? "Unknown"}</td>
                  <td style={{ fontSize: "var(--text-xs)" }}>{tr.summary}</td>
                  <td>
                    <span className={`pill ${tr.covered ? "ok" : "warn"}`}>
                      {tr.covered == null ? "Coverage unknown" : tr.covered ? `${tr.covered_by_request_ids?.length} WR linked` : "Uncovered"}
                    </span>
                  </td>
                </tr>
              ))}
              {tempRepairs?.length === 0 && (
                <tr>
                  <td colSpan={7} style={{ textAlign: "center", color: "var(--ink-muted)" }}>
                    No temporary repairs match "{tempSearch}".
                  </td>
                </tr>
              )}
              </tbody>
            </table>
          </div>
        </div>}
      </details>
    </div>
  );
};
