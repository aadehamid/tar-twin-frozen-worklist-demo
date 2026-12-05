import React from "react";
import type { BaselineSummary, KpisSummary, ValuePanelData } from "../types";

interface BaselineKpisViewProps {
  baseline: BaselineSummary | null;
  kpis: KpisSummary | null;
  valuePanel: ValuePanelData | null;
  onOpenRaiseModal: (tag: string) => void;
}

export const BaselineKpisView: React.FC<BaselineKpisViewProps> = ({
  baseline,
  kpis,
  valuePanel,
  onOpenRaiseModal,
}) => {
  const frozenRatePct =
    baseline?.frozen_match_rate != null ? `${(baseline.frozen_match_rate * 100).toFixed(1)}%` : "n/a";
  const siteRatePct =
    kpis?.tag_match_rate != null ? `${(kpis.tag_match_rate * 100).toFixed(1)}%` : "n/a";

  return (
    <div>
      <div className="view-header">
        <div>
          <h1 className="view-title">Baseline, KPIs, and value</h1>
          <p className="view-subtitle">
            Check whether the frozen work list meets the 95% tag-match gate and track approved scope growth in man-hours after freeze.
          </p>
        </div>
        <button type="button" className="btn-primary" onClick={() => onOpenRaiseModal("C-5101")}>
          Raise change request (C-5101 N3)
        </button>
      </div>

      <div className={`notice ${baseline?.frozen ? "ok" : "warn"}`} style={{ marginBottom: "1rem", display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
        <span>
          <strong>{baseline?.frozen ? "Baseline locked:" : "Not frozen yet:"}</strong>{" "}
          {baseline?.frozen
            ? `Freeze ${baseline.freeze_id} holds ${baseline.baseline_item_count} items (${baseline.baseline_hours.toLocaleString()} hrs). Approved change requests add to post-freeze growth below.`
            : "Accept and freeze the scope in IMPACT Web, then click Sync now to load the frozen baseline."}
        </span>
        {!baseline?.frozen && (
          <a href="/impactweb/" className="btn-subtle" style={{ textDecoration: "none", whiteSpace: "nowrap" }}>
            Open IMPACT Web
          </a>
        )}
      </div>

      {/* Baseline & Growth Metrics Strip */}
      <div className="metrics-strip">
        <div>
          <div className="metric-label">Frozen baseline</div>
          <div className={`metric-value ${baseline?.frozen ? "tone-ok" : "tone-ai"}`}>
            {baseline?.frozen ? `${baseline.baseline_item_count} frozen items` : "Not frozen yet"}
          </div>
          <div className="metric-note">
            {baseline?.frozen
              ? `${baseline.baseline_hours.toLocaleString()} hrs · ${baseline.freeze_id}`
              : "Freeze TAR-5A-2028 in IMPACT Web to snapshot baseline"}
          </div>
        </div>

        <div>
          <div className="metric-label">3.1 readiness gate (separate from freeze)</div>
          <div className={`metric-value ${baseline?.ready_for_use ? "tone-ok" : "tone-ai"}`}>
            {baseline?.ready_for_use ? "Ready for 3.1 use" : "Not ready"}
          </div>
          <div className="metric-note">
            Frozen match rate {frozenRatePct} vs {Math.round((baseline?.gate_threshold ?? 0.95) * 100)}% gate
          </div>
        </div>

        <div>
          <div className="metric-label">Post-freeze net growth</div>
          <div className="metric-value" data-testid="growth-hours-value">
            {kpis ? `${kpis.growth_hours >= 0 ? "+" : ""}${kpis.growth_hours.toLocaleString()} hrs` : "0 hrs"}
          </div>
          <div className="metric-note">
            {kpis
              ? `${kpis.growth_pct_of_baseline.toFixed(1)}% of baseline · Mandatory ${kpis.mandatory_growth_hours >= 0 ? "+" : ""}${kpis.mandatory_growth_hours.toLocaleString()} / Disc. ${kpis.discretionary_growth_hours >= 0 ? "+" : ""}${kpis.discretionary_growth_hours.toLocaleString()}`
              : "Approved changes only"}
          </div>
        </div>

        <div>
          <div className="metric-label">Write-through switch</div>
          <div className={`metric-value ${kpis?.twin_write_through ? "tone-code" : "tone-ai"}`}>
            {kpis?.twin_write_through ? "On (demo delegated raise)" : "Off (read-only fallback)"}
          </div>
          <div className="metric-note">
            {kpis
              ? `${kpis.adds_approved} adds, ${kpis.deletes_approved} deletes approved, ${kpis.rejected_count} rejected, ${kpis.pending_count} pending`
              : "IMPACT Web remains system of record"}
          </div>
        </div>
      </div>

      {/* 3.1 Pilot Measures Panel */}
      <section className="surface-panel" style={{ marginBottom: "1rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.65rem" }}>
          <h2 className="panel-heading" style={{ margin: 0 }}>3.1 Pilot measures &amp; AP-Networks scope-growth benchmark</h2>
          <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)" }}>
            Measured directly from synced IMPACT Web scope, review queue, and planner-confirmed bundles
          </span>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "0.75rem" }}>
          <div style={{ padding: "0.75rem 0.85rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
            <div className="metric-label">1. Confirmed equipment &amp; location coverage</div>
            <div className="metric-value tone-ok">{siteRatePct}</div>
            <div className="metric-note">
              {kpis?.confirmed_match_count ?? 0} confirmed · {kpis?.unresolved_match_count ?? 0} unresolved items
            </div>
          </div>
          <div style={{ padding: "0.75rem 0.85rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
            <div className="metric-label">2. Post-freeze additions &amp; removals</div>
            <div className="metric-value">
              +{kpis?.adds_approved ?? 0} adds / -{kpis?.deletes_approved ?? 0} removals
            </div>
            <div className="metric-note">
              {kpis ? `${kpis.growth_hours >= 0 ? "+" : ""}${kpis.growth_hours.toLocaleString()} net hrs (${kpis.growth_pct_of_baseline.toFixed(1)}% of baseline)` : "0 net hrs"}
            </div>
          </div>
          <div style={{ padding: "0.75rem 0.85rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
            <div className="metric-label">3. Planner-confirmed shared-setup reduction</div>
            <div className="metric-value tone-code">
              {(kpis?.confirmed_shared_hours_saved ?? 0).toLocaleString()} hrs
            </div>
            <div className="metric-note">
              {kpis?.confirmed_bundle_count ?? 0} / {kpis?.total_bundle_count ?? 0} bundles confirmed · ${(kpis?.confirmed_shared_cost_saved_usd ?? 0).toLocaleString()} confirmed (of {(kpis?.hours_bundled ?? 0).toLocaleString()} candidate hrs)
            </div>
          </div>
          {kpis?.prior_tar_2025_comparison && (
            <div style={{ padding: "0.75rem 0.85rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
              <div className="metric-label">4. Prior {kpis.prior_tar_2025_comparison.prior_event_id} comparison</div>
              <div className="metric-value mono">
                {kpis.prior_tar_2025_comparison.delta_hours >= 0 ? "+" : ""}
                {kpis.prior_tar_2025_comparison.delta_pct.toFixed(1)}%
              </div>
              <div className="metric-note">
                2028: {kpis.prior_tar_2025_comparison.current_2028_hours.toLocaleString()} h vs 2025: {kpis.prior_tar_2025_comparison.prior_2025_hours.toLocaleString()} h
              </div>
            </div>
          )}
        </div>

        {kpis?.scope_growth_benchmark && (
          <div style={{ marginTop: "0.85rem", paddingTop: "0.75rem", borderTop: "1px solid var(--border-subtle)" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.5rem", flexWrap: "wrap", fontSize: "var(--text-sm)" }}>
              <span>
                <strong>AP-Networks quartile band:</strong>{" "}
                <span className={kpis.scope_growth_benchmark.quartile_band === "top_quartile" ? "tone-ok" : kpis.scope_growth_benchmark.quartile_band === "within_industry_avg" ? "tone-ai" : "tone-danger"}>
                  {kpis.scope_growth_benchmark.quartile_band.replace(/_/g, " ")} ({kpis.scope_growth_benchmark.growth_pct.toFixed(1)}% net growth)
                </span>
              </span>
              <span className="mono" style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
                Top quartile &le; {kpis.scope_growth_benchmark.top_quartile_pct}% · Industry avg ~{kpis.scope_growth_benchmark.ap_networks_avg_pct}% · PPC LP LPO ${kpis.scope_growth_benchmark.ppc_lp_lpo_usd_per_day.toLocaleString()}/day (vs workshop ${(kpis.scope_growth_benchmark.workshop_default_lpo_usd_per_day / 1_000_000).toFixed(1)}M/day)
              </span>
            </div>
            <div className="bench-scale" aria-label="Scope growth vs AP-Networks benchmark">
              <div
                className="bench-marker"
                style={{ left: `${Math.min(98, Math.max(1, (Math.max(0, kpis.scope_growth_benchmark.growth_pct) / 25) * 100))}%` }}
                title={`Current net scope growth: ${kpis.scope_growth_benchmark.growth_pct.toFixed(1)}%`}
              />
            </div>
          </div>
        )}
      </section>

      {/* Pre-freeze Cold Eyes 5-Gate Readiness Checklist (Enhancement #6) */}
      {kpis?.cold_eyes_checklist && (
        <section className="surface-panel" style={{ marginBottom: "1rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.65rem" }}>
            <h2 className="panel-heading" style={{ margin: 0 }}>
              Pre-freeze Cold Eyes readiness ({kpis.cold_eyes_checklist.passed_count} / {kpis.cold_eyes_checklist.total_gates} gates passed)
            </h2>
            <span className={`pill ${kpis.cold_eyes_checklist.ready_for_cold_eyes ? "ok" : "warn"}`}>
              {kpis.cold_eyes_checklist.ready_for_cold_eyes ? "Ready for Cold Eyes sign-off" : "Action required before freeze"}
            </span>
          </div>
          <div className="gate-grid">
            {kpis.cold_eyes_checklist.gates.map((g) => (
              <div key={g.id} className={`gate-row ${g.passed ? "passed" : "blocked"}`}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.4rem", marginBottom: "0.25rem" }}>
                  <strong style={{ fontSize: "var(--text-sm)" }}>{g.label}</strong>
                  <span className={`pill ${g.passed ? "ok" : "warn"}`}>{g.passed ? "Pass" : "Open"}</span>
                </div>
                <div className="mono" style={{ fontSize: "var(--text-xs)", color: "var(--accent-code)", marginBottom: "0.2rem" }}>
                  {g.actual}
                </div>
                <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>{g.detail}</div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Enhancements #2, #3, #4: API 580/581 RBSR & NII, Critical Path & One-In/One-Out, Capital T-18 IFC Gate */}
      {(kpis?.rbi_and_nii_summary || kpis?.capital_tie_ins || kpis?.critical_path_summary) && (
        <div className="split-even" style={{ marginBottom: "1rem" }}>
          <section className="surface-panel">
            <h2 className="panel-heading">API 580/581 RBSR, API 571 mechanisms &amp; NII candidates</h2>
            {kpis?.rbi_and_nii_summary && (
              <>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", marginBottom: "0.65rem" }}>
                  {kpis.rbi_and_nii_summary.top_damage_mechanisms.map((dm) => (
                    <span key={dm.mechanism} className="pill info">
                      {dm.mechanism}: {dm.count}
                    </span>
                  ))}
                </div>
                <div style={{ fontSize: "var(--text-sm)", color: "var(--ink-secondary)", marginBottom: "0.6rem" }}>
                  Non-intrusive inspection (NII) deferral candidates:{" "}
                  <strong className="mono tone-code">
                    {kpis.rbi_and_nii_summary.nii_candidate_count} item(s) · {kpis.rbi_and_nii_summary.nii_deferral_hours.toLocaleString()} h (${kpis.rbi_and_nii_summary.nii_deferral_cost_usd.toLocaleString()})
                  </strong>
                </div>
                {kpis.rbi_and_nii_summary.nii_candidates.length > 0 && (
                  <div style={{ display: "flex", flexDirection: "column", gap: "0.3rem", fontSize: "var(--text-xs)" }}>
                    {kpis.rbi_and_nii_summary.nii_candidates.map((c) => (
                      <div key={c.request_id}>
                        <span className="mono tone-code">{c.request_id}</span> ({c.tag}): {c.title} ·{" "}
                        <span className="mono">{c.estimate_hours} h</span>
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}

            {kpis?.capital_tie_ins && kpis.capital_tie_ins.length > 0 && (
              <>
                <hr className="section-divider" />
                <h3 className="panel-heading" style={{ marginBottom: "0.4rem" }}>T-18 capital tie-in IFC drawing gate</h3>
                <div style={{ display: "flex", flexDirection: "column", gap: "0.35rem", fontSize: "var(--text-xs)" }}>
                  {kpis.capital_tie_ins.map((cap) => (
                    <div key={cap.request_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                      <span>
                        <span className="mono tone-code">{cap.request_id}</span> ({cap.tag}) · {cap.title}
                      </span>
                      <span className={`pill ${cap.ifc_gate_status === "ifc_verified" ? "ok" : "danger"}`}>
                        {cap.ifc_gate_status === "ifc_verified" ? "T-18 IFC verified" : "Missing T-18 IFC"}
                      </span>
                    </div>
                  ))}
                </div>
              </>
            )}
          </section>

          <section className="surface-panel">
            <h2 className="panel-heading">Critical path protection &amp; One-In, One-Out offsets</h2>
            {kpis?.critical_path_summary && (
              <div className="notice warn" style={{ marginBottom: "0.65rem" }}>
                <strong>Driver path:</strong> {kpis.critical_path_summary.driver_path} ({kpis.critical_path_summary.item_count} jobs,{" "}
                {kpis.critical_path_summary.total_hours.toLocaleString()} h). Each day of slip costs{" "}
                <strong className="mono">${kpis.critical_path_summary.lpo_usd_per_day.toLocaleString()}/day</strong> (PPC Refinery A Pyomo LP).
              </div>
            )}
            {kpis?.one_in_one_out_offsets && kpis.one_in_one_out_offsets.length > 0 && (
              <>
                <div style={{ fontSize: "var(--text-sm)", fontWeight: 600, marginBottom: "0.35rem" }}>
                  Top discretionary offset candidates for late scope
                </div>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>WR</th>
                        <th>Tag</th>
                        <th>Offset rationale</th>
                        <th className="num">Hours</th>
                      </tr>
                    </thead>
                    <tbody>
                      {kpis.one_in_one_out_offsets.slice(0, 5).map((off) => (
                        <tr key={off.request_id}>
                          <td className="mono tone-code">{off.request_id}</td>
                          <td className="mono">{off.tag}</td>
                          <td style={{ fontSize: "var(--text-xs)" }}>{off.rationale}</td>
                          <td className="num mono tone-ok">-{off.estimate_hours.toLocaleString()}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>
        </div>
      )}

      {/* Post-freeze Change Log */}
      <section className="surface-panel" style={{ marginBottom: "1rem" }}>
        <h2 className="panel-heading">
          Post-freeze change log ({kpis?.all_change_requests.length ?? 0} requests mirrored from IMPACT Web)
        </h2>
        {!kpis || kpis.all_change_requests.length === 0 ? (
          <p className="tone-muted" style={{ margin: 0, fontSize: "var(--text-sm)" }}>
            No post-freeze change requests recorded yet. Freeze in IMPACT Web, run the late-scope simulation, or raise a change request from the Twin.
          </p>
        ) : (
          <div className="table-wrap" style={{ maxHeight: "340px", overflowY: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Change ID</th>
                  <th>Type</th>
                  <th>Title</th>
                  <th>Source group</th>
                  <th>Provenance</th>
                  <th>Status</th>
                  <th className="num">Hours delta</th>
                </tr>
              </thead>
              <tbody>
                {kpis.all_change_requests.map((cr) => (
                  <tr key={cr.id}>
                    <td className="mono tone-code">{cr.id}</td>
                    <td className="mono">
                      {cr.change_type} {cr.mandatory ? "(mandatory)" : "(discretionary)"}
                    </td>
                    <td>
                      <div>{cr.title}</div>
                      <div style={{ fontSize: "var(--text-sm)", color: "var(--ink-muted)" }}>{cr.reason}</div>
                    </td>
                    <td>{(cr.source_group ?? "operations").replace(/_/g, " ")}</td>
                    <td className={cr.raised_via === "twin" ? "tone-code" : "tone-muted"}>
                      {cr.raised_via === "twin"
                        ? `Raised from twin (${cr.raised_by_name ?? "planner"})`
                        : `IMPACT Web (${cr.raised_by_name ?? "user"})`}
                    </td>
                    <td
                      className={
                        cr.status === "approved"
                          ? "tone-ok"
                          : cr.status === "rejected"
                            ? "tone-danger"
                            : "tone-ai"
                      }
                    >
                      {cr.status}
                    </td>
                    <td className="num mono">
                      {cr.hours_delta >= 0 ? "+" : ""}
                      {cr.hours_delta.toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Value Panel (Unvalidated Assumptions) + Measured Counts */}
      {valuePanel && (
        <div className="split-even" style={{ marginBottom: "1rem" }}>
          <section className="surface-panel panel-ai">
            <h2 className="panel-heading">Value panel (unvalidated brief assumptions)</h2>
            <div className="notice warn">{valuePanel.assumption_notice}</div>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Lever</th>
                    <th className="num">Default per TAR</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {valuePanel.levers.map((lv) => (
                    <tr key={lv.lever}>
                      <td>{lv.lever}</td>
                      <td className="num mono">{lv.display_amount}</td>
                      <td className="tone-ai">Unvalidated assumption</td>
                    </tr>
                  ))}
                  <tr>
                    <td>
                      <strong>Total</strong>
                    </td>
                    <td className="num mono">
                      <strong>{valuePanel.total_display}</strong>
                    </td>
                    <td className="tone-ai">
                      <strong>Unvalidated assumption</strong>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section className="surface-panel panel-code">
            <h2 className="panel-heading">Measured in Unit 5A dataset &amp; PPC Refinery A basis</h2>
            <p style={{ margin: "0 0 0.75rem", fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
              Counts computed from the synthetic Pearland Refinery A Unit 5A plant graph, PPC Pyomo LP, and synced IMPACT Web scope.
            </p>
            <dl className="kv-list">
              <dt>Tag match rate</dt>
              <dd className="mono">{siteRatePct}</dd>
              <dt>Hours bundled</dt>
              <dd className="mono">{valuePanel.measured_in_demo.hours_bundled.toLocaleString()} shared hrs</dd>
              <dt>Duplicate pairs</dt>
              <dd className="mono">
                {valuePanel.measured_in_demo.duplicate_pair_count} pairs (
                {valuePanel.measured_in_demo.duplicate_hours_flagged.toLocaleString()} overlap hrs)
              </dd>
              <dt>Baseline hours</dt>
              <dd className="mono">{valuePanel.measured_in_demo.baseline_hours.toLocaleString()} hrs</dd>
              <dt>Growth after freeze</dt>
              <dd className="mono">
                {valuePanel.measured_in_demo.post_freeze_growth_hours >= 0 ? "+" : ""}
                {valuePanel.measured_in_demo.post_freeze_growth_hours.toLocaleString()} hrs
              </dd>
              {valuePanel.ppc_lp_economics && (
                <>
                  <dt>PPC LP LPO/day</dt>
                  <dd className="mono tone-code">
                    ${valuePanel.ppc_lp_economics.ppc_lp_lpo_usd_per_day.toLocaleString()}/day (0.3d = $
                    {valuePanel.ppc_lp_economics.duration_0_3_day_ppc_usd.toLocaleString()})
                  </dd>
                </>
              )}
              {valuePanel.catalyst_aging?.current_wabt_c && (
                <>
                  <dt>WM-3 Catalyst</dt>
                  <dd className="mono">
                    {valuePanel.catalyst_aging.current_wabt_c} C / {valuePanel.catalyst_aging.eor_wabt_c} C EOR (
                    {valuePanel.catalyst_aging.remaining_run_hours?.toLocaleString()} h left)
                  </dd>
                </>
              )}
              {valuePanel.hydrogen_ot?.ot_tag && (
                <>
                  <dt>OT H2 meter</dt>
                  <dd className="mono">
                    {valuePanel.hydrogen_ot.ot_tag} ({valuePanel.hydrogen_ot.makeup_h2_t_day?.toFixed(1)} t/day)
                  </dd>
                </>
              )}
            </dl>
          </section>
        </div>
      )}

      {/* Reserved 4.1 and 4.2 Schema Slots Only */}
      <section className="surface-panel">
        <h2 className="panel-heading">Reserved wave-2 schema slots (release one scope boundary)</h2>
        <div className="split-even">
          <div>
            <div style={{ fontWeight: 600, marginBottom: "0.25rem" }}>4.1 Work packages</div>
            <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
              Schema slots reserved on the same graph (<span className="mono">WorkPackage</span>,{" "}
              <span className="mono">Standard</span>, <span className="mono">Material</span>,{" "}
              <span className="mono">Redline</span>). Status: <span className="mono">schema_slot_only (null)</span>.
            </p>
          </div>
          <div>
            <div style={{ fontWeight: 600, marginBottom: "0.25rem" }}>4.2 Execution plan and logistics</div>
            <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
              Schema slots reserved on the same graph (<span className="mono">Activity</span>,{" "}
              <span className="mono">LogisticsObject</span>, <span className="mono">Permit</span>). Status:{" "}
              <span className="mono">schema_slot_only (null)</span>.
            </p>
          </div>
        </div>
      </section>
    </div>
  );
};
