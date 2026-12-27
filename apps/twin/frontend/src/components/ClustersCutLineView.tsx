import { targetLabel } from "../cutLineTarget";
import React, { useMemo, useState } from "react";
import { useDecisionData } from "../decisionData";
import type { Navigate, PlannerLocation } from "../plannerLocation";
import type { ClustersPayload, CutLineResult, CutLineRunRecord, ScopeItem } from "../types";
import { AskTwinDrawer } from "./AskTwinDrawer";
import type { AskInitialQuestion } from "./PlanningAnswer";

interface ClustersCutLineViewProps {
  location: PlannerLocation;
  navigate: Navigate;
  signedIn: boolean;
  ready?: boolean;
  sessionKey?: string;
  initialQuestion?: AskInitialQuestion | null;
  onInitialQuestionConsumed?: (nonce: number) => void;
  onSignIn: () => void;
  onSelectTag: (tag: string) => void;
  onSelectRequest: (request: string) => void;
  clusters: ClustersPayload | null;
  cutLine: CutLineResult | null;
  savedRuns: CutLineRunRecord[];
  scopeItems: ScopeItem[];
  budgetUsd: number;
  budgetMode: "usd" | "hours";
  hoursTarget: number;
  forceIncludeIds: string[];
  forceExcludeIds: string[];
  onBudgetChange: (budgetUsd: number) => void;
  onBudgetModeChange: (mode: "usd" | "hours") => void;
  onHoursTargetChange: (hours: number) => void;
  onToggleWhatIf: (requestId: string, action: "include" | "exclude" | "auto") => void;
  onResetWhatIf: () => void;
  onSaveCutLineOption: (name: string) => Promise<void>;
  onValidateCluster: (clusterId: string, decision: "confirm" | "reject" | "reset", note?: string) => Promise<void>;
  onColorCutLineOnPlot: () => void;
  onHighlightTagsOnPlot: (tags: string[]) => void;
  onOpenTrace: (requestId: string) => void;
}

type ClusterTab = "isolation" | "scaffold" | "access" | "duplicates";

const PRESETS = [
  { label: "$10M", value: 10_000_000 },
  { label: "$16M", value: 16_000_000 },
  { label: "$20M", value: 20_000_000 },
  { label: "$22M", value: 22_000_000 },
  { label: "$25M", value: 25_000_000 },
];

const HOURS_PRESETS = [
  { label: "35,000 h", value: 35_000 },
  { label: "45,000 h", value: 45_000 },
  { label: "55,000 h", value: 55_000 },
  { label: "65,000 h", value: 65_000 },
];

export const ClustersCutLineView: React.FC<ClustersCutLineViewProps> = ({
  location,
  navigate,
  signedIn,
  ready = true,
  sessionKey = "",
  initialQuestion = null,
  onInitialQuestionConsumed,
  onSignIn,
  onSelectTag,
  onSelectRequest,
  clusters,
  cutLine,
  savedRuns,
  scopeItems,
  budgetUsd,
  budgetMode,
  hoursTarget,
  forceIncludeIds,
  forceExcludeIds,
  onBudgetChange,
  onBudgetModeChange,
  onHoursTargetChange,
  onToggleWhatIf,
  onResetWhatIf,
  onSaveCutLineOption,
  onValidateCluster,
  onColorCutLineOnPlot,
  onHighlightTagsOnPlot,
  onOpenTrace,
}) => {
  const [tab, setTab] = useState<ClusterTab>("isolation");
  const [optionName, setOptionName] = useState<string>("DRB Option A");
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState<boolean>(false);
  const [whatIfFilter, setWhatIfFilter] = useState<string>("");
  const [validatingId, setValidatingId] = useState<string | null>(null);
  const [valErr, setValErr] = useState<string | null>(null);
  const unitLocation = useMemo<PlannerLocation>(
    () => ({ ...location, panel: "scope", tag: "", request: "", cuts: null, scenario: "hold", preset: "bay", bay: false }),
    [location],
  );
  const reads = useDecisionData(unitLocation, signedIn && ready && location.ask, scopeItems);

  const itemById = useMemo(() => {
    const m = new Map<string, ScopeItem>();
    for (const it of scopeItems) m.set(it.request_id, it);
    return m;
  }, [scopeItems]);

  const activeClusters = useMemo(() => {
    if (!clusters) return [];
    if (tab === "isolation") return clusters.isolation_clusters;
    if (tab === "scaffold") return clusters.scaffold_clusters;
    if (tab === "access") return clusters.access_clusters;
    return [];
  }, [clusters, tab]);

  const overloaded = cutLine?.craft_bottlenecks?.filter((craft) => craft.excess_hours > 0).length ?? 0;
  const remainingSetups = [...new Map(
    (cutLine?.broken_bundle_warnings ?? []).map((warning) => [warning.cluster_id, warning])
  ).values()];
  const belowItems = useMemo(() => {
    if (!cutLine) return [];
    return cutLine.below_ids
      .map((id) => itemById.get(id))
      .filter((x): x is ScopeItem => Boolean(x));
  }, [cutLine, itemById]);

  return (
    <div>
      <div className="view-header">
        <div>
          <h1 className="view-title">Clusters and cut line</h1>
          <p className="view-subtitle">
            Group jobs that share blinds, scaffolding, or crane setups so you pay for each setup once. Adjust the budget or hours target to test what stays above the cut line.
          </p>
        </div>
        <button type="button" className="btn-primary" onClick={onColorCutLineOnPlot}>
          Color cut line on plot plan
        </button>
      </div>

      <AskTwinDrawer
        view="clusters"
        location={location}
        navigate={navigate}
        reads={reads}
        signedIn={signedIn}
        ready={ready}
        sessionKey={sessionKey}
        initialQuestion={initialQuestion}
        onInitialQuestionConsumed={onInitialQuestionConsumed}
        onSignIn={onSignIn}
        onSelectTag={onSelectTag}
        onSelectRequest={onSelectRequest}
        scopeItems={scopeItems}
        budgetUsd={budgetUsd}
        budgetMode={budgetMode}
        hoursTarget={hoursTarget}
      />

      {clusters && clusters.duplicate_pairs.length > 0 && (
        <div className="notice ok" style={{ marginBottom: "1rem" }}>
          <strong>Review {clusters.duplicate_pairs.length} possible overlaps.</strong>{" "}
          Check each pair with the submitting teams. Keep the required work and its owner visible before combining requests in IMPACT Web.
        </div>
      )}

      {/* Budget & Man-Hours Cut Line Control */}
      <section className="surface-panel" style={{ marginBottom: "1rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "1rem", flexWrap: "wrap", marginBottom: "0.85rem" }}>
          <div style={{ minWidth: 0, flex: "1 1 320px" }}>
            <div className="segmented" role="radiogroup" aria-label="Cut line constraint mode" style={{ marginBottom: "0.6rem" }}>
              <button
                type="button"
                role="radio"
                aria-checked={budgetMode === "usd"}
                onClick={() => onBudgetModeChange("usd")}
              >
                Dollar budget ($)
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={budgetMode === "hours"}
                onClick={() => onBudgetModeChange("hours")}
              >
                Man-hours &amp; craft caps (h)
              </button>
            </div>
            <h2 className="panel-heading" style={{ marginBottom: "0.2rem", fontSize: "1.1rem" }}>
              {budgetMode === "hours" ? (
                <>
                  Man-hours target: <span className="mono tone-code">{hoursTarget.toLocaleString()} h</span>
                </>
              ) : (
                <>
                  Budget target: <span className="mono" style={{ color: "var(--accent-brand)" }}>${(budgetUsd / 1_000_000).toFixed(2)}M</span>
                </>
              )}
            </h2>
            <div style={{ fontSize: "var(--text-sm)", color: "var(--ink-secondary)", maxWidth: "66ch" }}>
              Mandatory drivers stay above the line first, followed by discretionary scope ranked by RIPT score and direct execution efficiency. Shared setup (scaffold, blinding, crane access) is counted once per active cluster.
            </div>
          </div>
          <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", alignItems: "center" }}>
            {budgetMode === "hours"
              ? HOURS_PRESETS.map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    className={hoursTarget === p.value ? "btn-primary" : "btn-subtle"}
                    onClick={() => onHoursTargetChange(p.value)}
                  >
                    {p.label}
                  </button>
                ))
              : PRESETS.map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    className={budgetUsd === p.value ? "btn-primary" : "btn-subtle"}
                    onClick={() => onBudgetChange(p.value)}
                  >
                    {p.label}
                  </button>
                ))}
          </div>
        </div>

        {budgetMode === "hours" ? (
          <input
            type="range"
            className="budget-slider"
            aria-label="Turnaround man-hours target"
            min={25_000}
            max={85_000}
            step={1_000}
            value={hoursTarget}
            onChange={(e) => onHoursTargetChange(Number(e.target.value))}
          />
        ) : (
          <input
            type="range"
            className="budget-slider"
            aria-label="Turnaround budget target in USD"
            min={8_000_000}
            max={28_000_000}
            step={250_000}
            value={budgetUsd}
            onChange={(e) => onBudgetChange(Number(e.target.value))}
          />
        )}

        {cutLine && (
          <div className="metrics-strip" style={{ marginTop: "0.85rem", marginBottom: 0 }}>
            <div>
              <div className="metric-label">Cut line status</div>
              <div className={`metric-value ${cutLine.feasible ? "tone-ok" : "tone-danger"}`}>
                {budgetMode === "hours"
                  ? cutLine.feasible ? "Within hours" : "Over hours"
                  : cutLine.feasible ? "Within budget" : "Over budget"}
              </div>
              <div className="metric-note">
                {overloaded > 0 && <strong className="tone-warn">{overloaded} crafts over capacity. </strong>}
                {budgetMode === "hours"
                  ? cutLine.feasible
                    ? `${(cutLine.above_total_hours ?? cutLine.above_hours).toLocaleString()} total h (direct + bundled setup) vs ${hoursTarget.toLocaleString()} h cap`
                    : `Shortfall ${(cutLine.shortfall_hours ?? 0).toLocaleString()} h vs mandatory + setup floor`
                  : cutLine.feasible
                    ? `Mandatory floor $${cutLine.mandatory_cost_usd.toLocaleString()}`
                    : `Shortfall $${cutLine.shortfall_usd.toLocaleString()} vs mandatory floor`}
              </div>
            </div>
            <div>
              <div className="metric-label">Above the line</div>
              <div className="metric-value">
                {cutLine.above_count} jobs
              </div>
              <div className="metric-note">
                ${cutLine.above_cost_usd.toLocaleString()} · {(cutLine.above_total_hours ?? cutLine.above_hours).toLocaleString()} total h
              </div>
            </div>
            <div>
              <div className="metric-label">Below the line</div>
              <div className="metric-value tone-ai">
                {cutLine.below_count} jobs
              </div>
              <div className="metric-note">
                ${cutLine.below_cost_usd.toLocaleString()} · {cutLine.below_hours.toLocaleString()} hrs
              </div>
            </div>
            <div>
              <div className="metric-label">Shared setup estimate</div>
              <div className="metric-value">
                ${(cutLine.shared_setup_cost_clustered_usd ?? 0).toLocaleString()}
              </div>
              <div className="metric-note">
                {(cutLine.shared_setup_hours_clustered ?? 0).toLocaleString()} h counted once
              </div>
            </div>
          </div>
        )}

        {/* Separable Direct Job vs Shared Setup Breakdown */}
        {cutLine && cutLine.direct_hours_above !== undefined && (
          <div style={{ marginTop: "0.85rem", padding: "0.85rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
            <h3 className="panel-heading" style={{ marginBottom: "0.3rem" }}>
              Direct execution vs shared setup (scaffold, blinding, access)
            </h3>
            <p style={{ margin: "0 0 0.55rem", fontSize: "var(--text-xs)", color: "var(--ink-secondary)", lineHeight: 1.45 }}>
              <strong>Allocation rule:</strong> IMPACT Web work-request estimates stay untouched as direct execution hours and cost. Shared scaffold, isolation blinding, and heavy-lift crane setups are computed at the cluster level from the 2D plot plan and DEXPI envelopes, counted once per active bundle, and shown pro-rata by active job count in the ranking preview below.
            </p>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: "0.6rem", fontSize: "var(--text-sm)" }}>
              <div>
                <div style={{ color: "var(--ink-muted)", fontSize: "var(--text-xs)" }}>Direct job execution</div>
                <div className="mono"><strong>{cutLine.direct_hours_above.toLocaleString()} h</strong> · ${(cutLine.direct_cost_above_usd ?? 0).toLocaleString()}</div>
              </div>
              <div>
                <div style={{ color: "var(--ink-muted)", fontSize: "var(--text-xs)" }}>Unclustered setup (double-counted)</div>
                <div className="mono">{(cutLine.shared_setup_hours_unclustered ?? 0).toLocaleString()} h · ${(cutLine.shared_setup_cost_unclustered_usd ?? 0).toLocaleString()}</div>
              </div>
              <div>
                <div style={{ color: "var(--ink-muted)", fontSize: "var(--text-xs)" }}>Bundled setup (counted once)</div>
                <div className="mono tone-ok"><strong>{(cutLine.shared_setup_hours_clustered ?? 0).toLocaleString()} h</strong> · ${(cutLine.shared_setup_cost_clustered_usd ?? 0).toLocaleString()}</div>
              </div>
              <div>
                <div style={{ color: "var(--ink-muted)", fontSize: "var(--text-xs)" }}>Overstatement if charged per job</div>
                <div className="mono"><strong>{(cutLine.setup_hours_saved ?? 0).toLocaleString()} h</strong> · ${(cutLine.setup_cost_saved_usd ?? 0).toLocaleString()}</div>
              </div>
            </div>
          </div>
        )}

        {/* Craft Bottleneck Monitor */}
        {cutLine && cutLine.craft_hours_above && Object.keys(cutLine.craft_hours_above).length > 0 && (
          <div style={{ marginTop: "0.85rem", padding: "0.85rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.45rem", flexWrap: "wrap", gap: 6 }}>
              <h3 className="panel-heading" style={{ margin: 0 }}>
                Craft man-hours &amp; bottleneck monitor (synthetic Unit 5A craft caps)
              </h3>
              {(cutLine.craft_bottlenecks?.length ?? 0) > 0 && (
                <span className="pill warn">
                  {cutLine.craft_bottlenecks!.length} craft bottleneck(s) &ge; 85% cap
                </span>
              )}
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))", gap: "0.55rem" }}>
              {Object.entries(cutLine.craft_hours_above)
                .sort((a, b) => b[1] - a[1])
                .map(([craft, hrs]) => {
                  const cap = cutLine.craft_caps_hours?.[craft] ?? 5000;
                  const pct = Math.round((hrs / Math.max(1, cap)) * 100);
                  const over = hrs > cap;
                  const near = pct >= 85;
                  return (
                    <div key={craft} style={{ padding: "0.55rem 0.65rem", borderRadius: 4, border: `1px solid ${over ? "var(--accent-danger)" : near ? "var(--accent-ai)" : "var(--border-subtle)"}` }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.5rem", flexWrap: "wrap", fontSize: "var(--text-xs)", marginBottom: 6 }}>
                        <span style={{ textTransform: "capitalize", fontWeight: 500 }}>{craft.replace(/_/g, " ")}</span>
                        <span className="mono" style={{ color: over ? "var(--accent-danger)" : near ? "var(--accent-ai)" : "var(--ink-secondary)", whiteSpace: "nowrap" }}>
                          {hrs.toLocaleString()} / {cap.toLocaleString()} h ({pct}%)
                        </span>
                      </div>
                      <div style={{ height: 6, borderRadius: 3, background: "var(--bg-inset)", overflow: "hidden" }}>
                        <div style={{ width: `${Math.min(100, pct)}%`, height: "100%", background: over ? "var(--accent-danger)" : near ? "var(--accent-ai)" : "var(--accent-ok)" }} />
                      </div>
                    </div>
                  );
                })}
            </div>
          </div>
        )}

        <div
          style={{
            marginTop: "0.95rem",
            paddingTop: "0.85rem",
            borderTop: "1px solid var(--border-subtle)",
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
          }}
        >
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!optionName.trim()) return;
              setSaving(true);
              setSaveMessage(null);
              try {
                await onSaveCutLineOption(optionName.trim());
                setSaveMessage(`Saved option "${optionName.trim()}" locally in the twin (IMPACT Web unchanged).`);
              } catch (err) {
                setSaveMessage(err instanceof Error ? err.message : String(err));
              } finally {
                setSaving(false);
              }
            }}
            style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}
          >
            <input
              type="text"
              aria-label="Cut-line option name"
              value={optionName}
              onChange={(e) => setOptionName(e.target.value)}
              placeholder="Option name (e.g. DRB Option A)"
              style={{
                background: "var(--bg-inset)",
                border: "1px solid var(--border-strong)",
                borderRadius: "var(--radius-sm)",
                padding: "0.42rem 0.65rem",
                minWidth: "210px",
              }}
            />
            <button type="submit" className="btn-subtle" disabled={saving}>
              {saving ? "Saving..." : "Save cut-line option"}
            </button>
          </form>
          {saveMessage && (
            <span style={{ fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>{saveMessage}</span>
          )}
        </div>

        {savedRuns.length > 0 && (
          <div style={{ marginTop: "0.75rem", overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Saved option (twin-local)</th>
                  <th>Budget</th>
                  <th>Status</th>
                  <th>Above / below</th>
                  <th>Saved by</th>
                </tr>
              </thead>
              <tbody>
                {savedRuns.map((run) => (
                  <tr key={run.id}>
                    <td>{run.name}</td>
                    <td className="mono">
                      {run.budget_mode === "hours"
                        ? `${(run.hours_target ?? 0).toLocaleString()} h`
                        : `$${run.budget_usd.toLocaleString()}`}
                    </td>
                    <td className={run.feasible ? "tone-ok" : "tone-danger"}>
                      {targetLabel(run)}
                    </td>
                    <td className="mono">
                      {run.above_count} / {run.below_count}
                    </td>
                    <td>{run.saved_by}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Scope Ranking and Shared-Setup Preview (What-If Toggles) */}
      {cutLine && cutLine.item_breakdowns && cutLine.item_breakdowns.length > 0 && (
        <section className="surface-panel" style={{ marginBottom: "1rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.6rem" }}>
            <div>
              <h2 className="panel-heading" style={{ marginBottom: "0.15rem" }}>
                Scope ranking and shared-setup preview (what-if toggles)
              </h2>
              <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
                Force-keep or force-cut borderline jobs as a set to preview net cut-line totals, changes in setup estimates, craft utilization, and upstream/downstream knock-on warnings. This is a ranking preview only; individual job Norms estimates are not re-estimated.
              </div>
            </div>
            <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
              <input
                type="search"
                aria-label="Filter borderline jobs"
                placeholder="Search WR ID, tag, or title..."
                value={whatIfFilter}
                onChange={(e) => setWhatIfFilter(e.target.value)}
                style={{ width: 220 }}
              />
              {(forceIncludeIds.length > 0 || forceExcludeIds.length > 0) && (
                <button type="button" className="btn-subtle" onClick={onResetWhatIf}>
                  Reset set ({forceIncludeIds.length} kept, {forceExcludeIds.length} cut)
                </button>
              )}
            </div>
          </div>

          {(forceIncludeIds.length > 0 || forceExcludeIds.length > 0) && (
            <div className="notice ok" style={{ marginBottom: "0.65rem", fontSize: "var(--text-xs)" }}>
              <strong>Active what-if set delta vs baseline cut line:</strong>{" "}
              {(cutLine.set_delta_hours ?? 0) >= 0 ? "+" : ""}{(cutLine.set_delta_hours ?? 0).toLocaleString()} hours ·{" "}
              {(cutLine.set_delta_cost_usd ?? 0) >= 0 ? "+" : "-"}${Math.abs(cutLine.set_delta_cost_usd ?? 0).toLocaleString()}
            </div>
          )}

          {(cutLine.mandatory_override_warnings?.length ?? 0) > 0 && (
            <div className="notice err" style={{ marginBottom: "0.65rem", fontSize: "var(--text-xs)" }}>
              <strong>Mandatory driver override warnings:</strong>
              <ul style={{ margin: "0.3rem 0 0", paddingLeft: "1.1rem" }}>
                {cutLine.mandatory_override_warnings!.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          {remainingSetups.length > 0 && (
            <details className="notice warn" style={{ marginBottom: "0.65rem" }}>
              <summary>{remainingSetups.length} shared setups used by work on both sides of the cut line</summary>
              <ul>
                {remainingSetups.map((w) => (
                  <li key={w.cluster_id}>{w.cluster_name} · {w.remaining_above_count} remaining · {w.unrecovered_shared_hours.toLocaleString()} h</li>
                ))}
              </ul>
            </details>
          )}

          {(cutLine.critical_path_warnings?.length ?? 0) > 0 && (
            <div className="notice err" style={{ marginBottom: "0.65rem", fontSize: "var(--text-xs)" }}>
              <strong>Critical-path protection alerts ({cutLine.critical_path_warnings!.length}):</strong>
              <ul style={{ margin: "0.3rem 0 0", paddingLeft: "1.1rem" }}>
                {cutLine.critical_path_warnings!.map((w, i) => (
                  <li key={`${w.request_id}-${i}`}>{w.message}</li>
                ))}
              </ul>
            </div>
          )}

          {(cutLine.lookback_expiry_warnings?.length ?? 0) > 0 && (
            <div className="notice err" style={{ marginBottom: "0.65rem", fontSize: "var(--text-xs)" }}>
              <strong>2025 Phase 7 Lookback temporary repair expiry locks ({cutLine.lookback_expiry_warnings!.length}):</strong>
              <ul style={{ margin: "0.3rem 0 0", paddingLeft: "1.1rem" }}>
                {cutLine.lookback_expiry_warnings!.map((w, i) => (
                  <li key={`${w.request_id}-${w.temp_repair_id}-${i}`}>{w.message}</li>
                ))}
              </ul>
            </div>
          )}

          {(cutLine.knock_on_warnings?.length ?? 0) > 0 && (
            <details className="notice warn" style={{ marginBottom: "0.65rem", fontSize: "var(--text-xs)" }}>
              <summary>Connected work and isolation warnings ({cutLine.knock_on_warnings!.length})</summary>
              <ul style={{ margin: "0.3rem 0 0", paddingLeft: "1.1rem" }}>
                {cutLine.knock_on_warnings!.map((w, i) => (
                  <li key={`${w.request_id}-${i}`}>{w.message}</li>
                ))}
              </ul>
            </details>
          )}

          <div style={{ overflowX: "auto", maxHeight: 320, overflowY: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Request</th>
                  <th>Tag</th>
                  <th>Title</th>
                  <th>RIPT</th>
                  <th>Direct h</th>
                  <th>Setup h (raw to bundled)</th>
                  <th>Status</th>
                  <th>What-if toggle</th>
                </tr>
              </thead>
              <tbody>
                {cutLine.item_breakdowns
                  .filter((it) => {
                    const q = whatIfFilter.trim().toLowerCase();
                    if (!q) return !it.mandatory || it.forced !== null;
                    return `${it.request_id} ${it.resolved_tag ?? ""} ${it.title}`.toLowerCase().includes(q);
                  })
                  .slice(0, 30)
                  .map((it) => (
                    <tr key={it.request_id}>
                      <td className="mono">
                        <button type="button" className="btn-link" onClick={() => onOpenTrace(it.request_id)}>
                          {it.request_id}
                        </button>
                      </td>
                      <td className="mono">{it.resolved_tag ?? "Area"}</td>
                      <td style={{ fontSize: "var(--text-xs)" }}>
                        <div>{it.title}</div>
                        <div className="inline-flags-row">
                          {it.mandatory && <span className="pill warn">Mandatory</span>}
                          {it.critical_path && <span className="pill danger">Critical path</span>}
                          {it.lookback_temp_repair_id && <span className="pill danger">Lookback {it.lookback_temp_repair_id}</span>}
                          {it.ifc_gate_status === "missing_ifc_warning" && <span className="pill warn">Missing T-18 IFC</span>}
                          {it.ifc_gate_status === "ifc_verified" && <span className="pill ok">T-18 IFC</span>}
                          {it.nii_candidate && <span className="pill info">NII review flag</span>}
                          {it.requires_downtime === false && <span className="pill warn">Online candidate</span>}
                          {it.damage_mechanism && <span className="tone-muted">{it.damage_mechanism}</span>}
                        </div>
                      </td>
                      <td className="mono">{it.ript_score}</td>
                      <td className="mono">{it.direct_hours.toLocaleString()}</td>
                      <td className="mono" style={{ fontSize: "var(--text-xs)" }}>
                        {it.shared_setup_hours_unclustered > 0
                          ? `${it.shared_setup_hours_unclustered}h to ${it.shared_setup_hours_bundled}h`
                          : "0h"}
                      </td>
                      <td>
                        <span className={`pill ${it.above_line ? "ok" : "warn"}`}>
                          {it.above_line ? "Above" : "Cut"}
                        </span>
                      </td>
                      <td>
                        <div style={{ display: "flex", gap: 4 }}>
                          <button
                            type="button"
                            className={it.forced === "include" ? "btn-primary" : "btn-subtle"}
                            style={{ padding: "2px 6px", fontSize: "var(--text-xs)" }}
                            onClick={() => onToggleWhatIf(it.request_id, it.forced === "include" ? "auto" : "include")}
                          >
                            Keep
                          </button>
                          <button
                            type="button"
                            className={it.forced === "exclude" ? "btn-primary" : "btn-subtle"}
                            style={{ padding: "2px 6px", fontSize: "var(--text-xs)" }}
                            onClick={() => onToggleWhatIf(it.request_id, it.forced === "exclude" ? "auto" : "exclude")}
                          >
                            Cut
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Clusters & Duplicates Tabs */}
      <section className="surface-panel" style={{ marginBottom: "1rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap", marginBottom: "0.85rem" }}>
          <h2 className="panel-heading" style={{ margin: 0 }}>
            Shared-cost clusters and duplicate scope
          </h2>
          <div className="segmented" role="tablist" aria-label="Cluster categories">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "isolation"}
              onClick={() => setTab("isolation")}
            >
              Isolation ({clusters?.isolation_clusters.length ?? 0})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "scaffold"}
              onClick={() => setTab("scaffold")}
            >
              Scaffold ({clusters?.scaffold_clusters.length ?? 0})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "access"}
              onClick={() => setTab("access")}
            >
              Access ({clusters?.access_clusters.length ?? 0})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "duplicates"}
              onClick={() => setTab("duplicates")}
            >
              Duplicate pairs ({clusters?.duplicate_pairs.length ?? 0})
            </button>
          </div>
        </div>

        {tab === "duplicates" ? (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Pair</th>
                  <th>Equipment</th>
                  <th>Work requests</th>
                  <th>Source groups</th>
                  <th className="num">Overlap hours</th>
                  <th className="num">Overlap cost</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {(clusters?.duplicate_pairs ?? []).map((p) => (
                  <tr key={p.id}>
                    <td className="mono tone-ai">{p.id}</td>
                    <td className="mono tone-code">{p.equipment_tag}</td>
                    <td className="mono">{p.request_ids.join(", ")}</td>
                    <td>{p.source_groups.join(" vs ")}</td>
                    <td className="num mono">{p.overlap_hours.toLocaleString()}</td>
                    <td className="num mono">${p.overlap_cost_usd.toLocaleString()}</td>
                    <td>
                      <button
                        type="button"
                        className="btn-subtle"
                        style={{ padding: "0.2rem 0.55rem" }}
                        onClick={() => onHighlightTagsOnPlot([p.equipment_tag])}
                      >
                        Plot plan
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="table-wrap">
            {valErr && (
              <div className="notice err" role="alert" style={{ marginBottom: "0.65rem" }}>
                {valErr}
              </div>
            )}
            <div
              className="notice ok"
              style={{
                marginBottom: "0.75rem",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: "0.5rem",
              }}
            >
              <span>
                <strong>Planner bundle validation:</strong>{" "}
                {clusters?.confirmed_bundle_count ?? 0} of {clusters?.total_bundle_count ?? 0} candidate bundles confirmed
                {" · "}
                {(clusters?.confirmed_shared_hours_saved ?? 0).toLocaleString()} shared-setup hrs ($
                {(clusters?.confirmed_shared_cost_saved_usd ?? 0).toLocaleString()}) in setup estimates, counted once per confirmed group.
              </span>
              <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
                A confirmation records which jobs share a setup. The planner still needs to estimate the effect of a change.
              </span>
            </div>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Cluster</th>
                  <th>Description</th>
                  <th>Equipment tags</th>
                  <th className="num">Jobs</th>
                  <th className="num">Shared hours</th>
                  <th className="num">Shared cost (once)</th>
                  <th>Planner review</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {activeClusters.map((c) => {
                  const status = c.validation_status ?? "pending";
                  const busy = validatingId === c.id;
                  const triggerValidate = async (decision: "confirm" | "reject" | "reset") => {
                    setValErr(null);
                    setValidatingId(c.id);
                    try {
                      await onValidateCluster(c.id, decision);
                    } catch (err) {
                      setValErr(err instanceof Error ? err.message : String(err));
                    } finally {
                      setValidatingId(null);
                    }
                  };
                  return (
                    <tr key={c.id}>
                      <td className="mono tone-code">{c.id}</td>
                      <td>
                        <div>{c.name}</div>
                        {c.computed_from && (
                          <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)" }}>
                            {c.computed_from === "dexpi_isolation_envelopes"
                              ? "Computed from DEXPI isolation envelopes"
                              : c.computed_from === "plot_plan_proximity"
                                ? "Computed from 2D plot-plan proximity (<= 14 m, <= 3 m elev)"
                                : c.computed_from === "plot_plan_heavy_lift_bay"
                                  ? "Computed from plot-plan heavy-lift crane bay"
                                  : c.computed_from}
                          </div>
                        )}
                        {c.validated_by && (
                          <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)" }}>
                            {status === "confirmed" ? "Confirmed" : "Rejected"} by {c.validated_by}
                          </div>
                        )}
                      </td>
                      <td className="mono">{c.equipment_tags.join(", ")}</td>
                      <td className="num mono">{c.request_ids.length}</td>
                      <td className="num mono">{c.shared_hours.toLocaleString()}</td>
                      <td className="num mono">${c.shared_cost_usd.toLocaleString()}</td>
                      <td>
                        <span
                          className={`pill ${status === "confirmed" ? "ok" : status === "rejected" ? "err" : ""}`}
                        >
                          {status === "confirmed" ? "Confirmed" : status === "rejected" ? "Rejected" : "Pending"}
                        </span>
                      </td>
                      <td>
                        <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap" }}>
                          <button
                            type="button"
                            className={status === "confirmed" ? "btn-primary" : "btn-subtle"}
                            style={{ padding: "0.2rem 0.5rem", fontSize: "var(--text-xs)" }}
                            disabled={busy}
                            onClick={() => void triggerValidate(status === "confirmed" ? "reset" : "confirm")}
                          >
                            {status === "confirmed" ? "Confirmed" : "Confirm"}
                          </button>
                          <button
                            type="button"
                            className="btn-subtle"
                            style={{ padding: "0.2rem 0.5rem", fontSize: "var(--text-xs)" }}
                            disabled={busy}
                            onClick={() => void triggerValidate(status === "rejected" ? "reset" : "reject")}
                          >
                            {status === "rejected" ? "Undo reject" : "Reject"}
                          </button>
                          <button
                            type="button"
                            className="btn-subtle"
                            style={{ padding: "0.2rem 0.5rem", fontSize: "var(--text-xs)" }}
                            onClick={() => onHighlightTagsOnPlot(c.equipment_tags)}
                          >
                            Plot
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Below-the-line candidate deferrals */}
      {cutLine && belowItems.length > 0 && (
        <section className="surface-panel">
          <h2 className="panel-heading">Scope below the ${ (budgetUsd / 1_000_000).toFixed(2) }M cut line ({belowItems.length})</h2>
          <div className="table-wrap" style={{ maxHeight: "340px", overflowY: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Request</th>
                  <th>Title</th>
                  <th>Equipment</th>
                  <th>Area</th>
                  <th className="num">RIPT</th>
                  <th className="num">Hours</th>
                  <th className="num">Cost</th>
                </tr>
              </thead>
              <tbody>
                {belowItems.slice(0, 40).map((it) => (
                  <tr key={it.request_id} style={{ cursor: "pointer" }} onClick={() => onOpenTrace(it.request_id)}>
                    <td className="mono tone-code">{it.request_id}</td>
                    <td>{it.title}</td>
                    <td className="mono">{it.resolved_tag ?? it.equipment_text}</td>
                    <td className="mono">{it.area}</td>
                    <td className="num mono">{it.ript_score}</td>
                    <td className="num mono">{it.estimate_hours.toLocaleString()}</td>
                    <td className="num mono">${it.estimate_cost_usd.toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
};
