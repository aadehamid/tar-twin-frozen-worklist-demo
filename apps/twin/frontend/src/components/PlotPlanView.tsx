import React, { useEffect, useMemo, useRef, useState } from "react";
import { select } from "d3-selection";
import { zoom, zoomIdentity, type ZoomBehavior } from "d3-zoom";
import { twinApi } from "../api";
import { getScopeClassification } from "../classification";
import type {
  AssetContextResponse,
  ClustersPayload,
  CutLineResult,
  EquipmentDetail,
  EquipmentImpactResponse,
  PlotLayer,
  PlotPlanData,
  ScopeItem,
  TemporaryRepairRecord,
} from "../types";

interface PlotPlanViewProps {
  exerciseId: string;
  plotPlan: PlotPlanData | null;
  equipment: EquipmentDetail[];
  scopeItems: ScopeItem[];
  clusters: ClustersPayload | null;
  cutLine: CutLineResult | null;
  layer: PlotLayer;
  onLayerChange: (layer: PlotLayer) => void;
  selectedTag: string | null;
  highlightedTags: string[];
  onSelectTag: (tag: string) => void;
  onOpenPid: (sheetNo: string, tag: string) => void;
  onOpenGraph: (tag: string) => void;
  onOpenTrace: (requestId: string) => void;
  onRaiseChangeRequest: (tag: string) => void;
  onOpenDocuments?: (tag: string) => void;
}

const SCALE = 8; // 120m x 80m -> 960 x 640 SVG units

export const PlotPlanView: React.FC<PlotPlanViewProps> = ({
  exerciseId,
  plotPlan,
  equipment,
  scopeItems,
  clusters,
  cutLine,
  layer,
  onLayerChange,
  selectedTag,
  highlightedTags,
  onSelectTag,
  onOpenPid,
  onOpenGraph,
  onOpenTrace,
  onRaiseChangeRequest,
  onOpenDocuments,
}) => {
  const svgRef = useRef<SVGSVGElement>(null);
  const gRef = useRef<SVGGElement>(null);
  const zoomBehaviorRef = useRef<ZoomBehavior<SVGSVGElement, unknown> | null>(null);
  const [impact, setImpact] = useState<EquipmentImpactResponse | null>(null);
  const [assetCtx, setAssetCtx] = useState<AssetContextResponse | null>(null);
  const [tempRepairs, setTempRepairs] = useState<TemporaryRepairRecord[] | null>();
  const [tempSearch, setTempSearch] = useState<string>("");

  useEffect(() => {
    let cancelled = false;
    setTempRepairs(undefined);
    twinApi
      .temporaryRepairs(exerciseId, tempSearch)
      .then((rows) => {
        if (!cancelled) setTempRepairs(rows);
      })
      .catch(() => {
        if (!cancelled) setTempRepairs(null);
      });
    return () => {
      cancelled = true;
    };
  }, [exerciseId, tempSearch]);

  useEffect(() => {
    const tag = selectedTag ?? equipment[0]?.tag;
    if (!tag) return;
    let cancelled = false;
    Promise.all([
      twinApi.equipmentImpact(tag, exerciseId).catch(() => null),
      twinApi.equipmentContext(tag, exerciseId).catch(() => null),
    ]).then(([imp, ctx]) => {
      if (!cancelled) {
        setImpact(imp);
        setAssetCtx(ctx);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [selectedTag, equipment, exerciseId]);

  useEffect(() => {
    if (!svgRef.current || !gRef.current) return;
    const svgSel = select(svgRef.current);
    const gSel = select(gRef.current);
    const zb = zoom<SVGSVGElement, unknown>()
      .scaleExtent([0.65, 4])
      .on("zoom", (event) => {
        gSel.attr("transform", event.transform.toString());
      });
    zoomBehaviorRef.current = zb;
    svgSel.call(zb);
    return () => {
      svgSel.on(".zoom", null);
    };
  }, [plotPlan]);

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
      const targetTag = it.resolved_tag ?? (it.match_status === "needs_review" ? it.proposal?.tag ?? null : null);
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

  const colorForTag = (tag: string): { fill: string; stroke: string } => {
    const jobs = jobsByTag.get(tag) ?? [];
    if (highlightSet.has(tag)) {
      return { fill: "rgba(56, 189, 248, 0.35)", stroke: "#38bdf8" };
    }
    if (layer === "match_status") {
      if (jobs.length === 0) return { fill: "#24272d", stroke: "#4c515c" };
      const hasReview = jobs.some((j) => j.match_status === "needs_review");
      if (hasReview) return { fill: "rgba(245, 158, 11, 0.25)", stroke: "#f59e0b" };
      return { fill: "rgba(52, 211, 153, 0.24)", stroke: "#34d399" };
    }
    if (layer === "clusters") {
      if (clusterTags.scaf.has(tag)) return { fill: "rgba(245, 158, 11, 0.28)", stroke: "#f59e0b" };
      if (clusterTags.acc.has(tag)) return { fill: "rgba(56, 189, 248, 0.26)", stroke: "#38bdf8" };
      if (clusterTags.iso.has(tag)) return { fill: "rgba(52, 211, 153, 0.22)", stroke: "#34d399" };
      return { fill: "#24272d", stroke: "#4c515c" };
    }
    if (layer === "cut_line") {
      const hasBelow = jobs.some((j) => cutLineSets.below.has(j.request_id));
      const hasAbove = jobs.some((j) => cutLineSets.above.has(j.request_id));
      if (hasBelow && !hasAbove) return { fill: "rgba(248, 113, 113, 0.28)", stroke: "#f87171" };
      if (hasBelow && hasAbove) return { fill: "rgba(245, 158, 11, 0.28)", stroke: "#f59e0b" };
      if (hasAbove) return { fill: "rgba(52, 211, 153, 0.26)", stroke: "#34d399" };
      return { fill: "#24272d", stroke: "#4c515c" };
    }
    // post-freeze changes
    const hasLate = jobs.some((j) => j.work_type_label === "LateScopeAdd" || j.version > 1);
    if (hasLate) return { fill: "rgba(245, 158, 11, 0.30)", stroke: "#f59e0b" };
    return { fill: "#24272d", stroke: "#4c515c" };
  };

  const activeEq = selectedTag ? eqByTag.get(selectedTag) ?? null : equipment[0] ?? null;
  const activeJobs = activeEq ? jobsByTag.get(activeEq.tag) ?? [] : [];

  if (!plotPlan) {
    return <div className="surface-panel">Loading Unit 5A plot plan...</div>;
  }

  const widthPx = plotPlan.width_m * SCALE;
  const heightPx = plotPlan.height_m * SCALE;
  const [rackY0, rackY1] = plotPlan.pipe_rack_y_range_m;

  return (
    <div>
      <div className="view-header">
        <div>
          <h1 className="view-title">Unit 5A plot plan</h1>
          <p className="view-subtitle">
            Unit 5A layout (120 m by 80 m) with 32 major equipment items and seven plant areas. Click any asset to inspect its scope, isolation envelope, and knock-on impact.
          </p>
        </div>
        <div className="segmented" role="radiogroup" aria-label="Plot plan overlay layer">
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
        </div>
      </div>

      <div className="split-workspace">
        <div className="plot-canvas-wrap">
          <div className="plot-toolbar">
            <div className="plot-legend">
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
            </div>
            <div style={{ display: "flex", gap: "0.35rem" }}>
              <button type="button" className="btn-subtle" onClick={() => handleZoom(1.25)}>
                Zoom in
              </button>
              <button type="button" className="btn-subtle" onClick={() => handleZoom(0.8)}>
                Zoom out
              </button>
              <button type="button" className="btn-subtle" onClick={handleReset}>
                Reset view
              </button>
            </div>
          </div>

          <svg
            ref={svgRef}
            className="plot-svg"
            viewBox={`0 0 ${widthPx} ${heightPx}`}
            aria-label="Unit 5A 2D plot plan"
          >
            <g ref={gRef}>
              {/* Engineering grid */}
              <rect x={0} y={0} width={widthPx} height={heightPx} fill="#141518" />
              {Array.from({ length: 13 }).map((_, i) => (
                <line
                  key={`vx-${i}`}
                  x1={i * 10 * SCALE}
                  y1={0}
                  x2={i * 10 * SCALE}
                  y2={heightPx}
                  stroke="#25282e"
                  strokeWidth={1}
                />
              ))}
              {Array.from({ length: 9 }).map((_, i) => (
                <line
                  key={`hy-${i}`}
                  x1={0}
                  y1={i * 10 * SCALE}
                  x2={widthPx}
                  y2={i * 10 * SCALE}
                  stroke="#25282e"
                  strokeWidth={1}
                />
              ))}

              {/* Central pipe rack */}
              <rect
                x={8}
                y={rackY0 * SCALE}
                width={widthPx - 16}
                height={(rackY1 - rackY0) * SCALE}
                fill="#1c1e22"
                stroke="#383d46"
                strokeDasharray="6 4"
              />
              <text
                x={widthPx / 2}
                y={((rackY0 + rackY1) / 2) * SCALE + 4}
                textAnchor="middle"
                fill="#9da4b0"
                fontSize={12}
                fontFamily="JetBrains Mono, monospace"
              >
                MAIN PIPE RACK (Y = 36m TO 44m)
              </text>

              {/* 7 Process Areas */}
              {plotPlan.areas.map((a) => (
                <g key={a.code}>
                  <rect
                    x={a.x_min_m * SCALE}
                    y={a.y_min_m * SCALE}
                    width={(a.x_max_m - a.x_min_m) * SCALE}
                    height={(a.y_max_m - a.y_min_m) * SCALE}
                    fill="rgba(32, 34, 38, 0.72)"
                    stroke="#353942"
                    strokeWidth={1.2}
                    rx={4}
                  />
                  <text
                    x={a.x_min_m * SCALE + 8}
                    y={a.y_min_m * SCALE + 16}
                    fill="#c4c8d0"
                    fontSize={12}
                    fontWeight={600}
                  >
                    {a.code} {a.name}
                  </text>
                </g>
              ))}

              {/* 32 Major Equipment Footprints */}
              {plotPlan.equipment.map((eq) => {
                const w = Math.max(50, eq.width_m * SCALE);
                const h = Math.max(24, eq.depth_m * SCALE);
                const x = eq.x_m * SCALE - w / 2;
                const y = eq.y_m * SCALE - h / 2;
                const isSelected = activeEq?.tag === eq.tag;
                const isHighlighted = highlightSet.has(eq.tag);
                const colors = colorForTag(eq.tag);
                const jobCount = (jobsByTag.get(eq.tag) ?? []).length;

                return (
                  <g
                    key={eq.tag}
                    data-tag={eq.tag}
                    role="button"
                    tabIndex={0}
                    aria-label={`Equipment ${eq.tag}, ${jobCount} matched jobs`}
                    style={{ cursor: "pointer" }}
                    onClick={() => onSelectTag(eq.tag)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectTag(eq.tag);
                      }
                    }}
                  >
                    {(isSelected || isHighlighted) && (
                      <rect
                        x={x - 4}
                        y={y - 4}
                        width={w + 8}
                        height={h + 8}
                        fill="none"
                        stroke={isSelected ? "#edf3fb" : "#38bdf8"}
                        strokeWidth={2}
                        rx={5}
                      />
                    )}
                    <rect
                      x={x}
                      y={y}
                      width={w}
                      height={h}
                      fill={colors.fill}
                      stroke={colors.stroke}
                      strokeWidth={1.6}
                      rx={3}
                    />
                    <text
                      x={x + w / 2}
                      y={y + h / 2 + 4}
                      textAnchor="middle"
                      fill="#edf3fb"
                      fontSize={10.5}
                      fontFamily="JetBrains Mono, monospace"
                      fontWeight={600}
                    >
                      {eq.tag}
                    </text>
                    {jobCount > 0 && (
                      <g transform={`translate(${x + w - 2}, ${y - 2})`}>
                        <circle r={9} fill="#0c4a6e" stroke="#38bdf8" strokeWidth={1.2} />
                        <text
                          y={3.5}
                          textAnchor="middle"
                          fill="#f0f9ff"
                          fontSize={9.5}
                          fontWeight={700}
                        >
                          {jobCount}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}
            </g>
          </svg>
        </div>

        {/* Right-hand Equipment Inspector */}
        <aside className="surface-panel" aria-label="Selected equipment details">
          {activeEq ? (
            <>
              <h2 className="view-title" style={{ marginBottom: "0.2rem" }}>
                {activeEq.tag}
              </h2>
              <p style={{ margin: "0 0 0.8rem", color: "var(--ink-secondary)", fontSize: "var(--text-sm)" }}>
                {activeEq.description}
              </p>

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
                    ? `x ${activeEq.plot_position.x ?? activeEq.plot_position.x_m ?? 0} m, y ${activeEq.plot_position.y ?? activeEq.plot_position.y_m ?? 0} m, el ${activeEq.plot_position.elevation ?? activeEq.plot_position.elevation_m ?? 0} m`
                    : "n/a"}
                </dd>
                <dt>Nozzles</dt>
                <dd className="mono">{activeEq.nozzles.map((n) => n.sub_tag).join(", ") || "None"}</dd>
              </dl>

              <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap", marginTop: "0.85rem" }}>
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => onOpenPid(activeEq.sheet, activeEq.tag)}
                >
                  Open on P&ID
                </button>
                <button type="button" onClick={() => onOpenGraph(activeEq.tag)}>
                  Open in Relate graph
                </button>
                <button type="button" onClick={() => onRaiseChangeRequest(activeEq.tag)}>
                  Raise change request
                </button>
                {onOpenDocuments && (
                  <button type="button" className="btn-subtle" onClick={() => onOpenDocuments(activeEq.tag)}>
                    Supporting docs
                  </button>
                )}
              </div>

              <hr className="section-divider" />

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

              <hr className="section-divider" />

              <h3 className="panel-heading">
                Matched work requests ({activeJobs.length})
              </h3>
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
            </>
          ) : (
            <p className="tone-muted">Select an equipment footprint on the plot plan to inspect its scope and isolation.</p>
          )}
        </aside>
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
                  onClick={() => onSelectTag(tr.tag)}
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
