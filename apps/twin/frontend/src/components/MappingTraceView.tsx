import React, { useMemo, useState } from "react";
import {
  buildImpactWebRequestUrl,
  countByOrigin,
  formatScopeTargetLabel,
  getScopeClassification,
  getScopeOrigin,
  type ClassificationFilter,
} from "../classification";
import type { EquipmentDetail, ScopeItem } from "../types";

interface MappingTraceViewProps {
  exerciseId: string;
  scopeItems: ScopeItem[];
  equipment: EquipmentDetail[];
  selectedRequestId: string;
  onSelectRequestId: (id: string) => void;
  onHighlightPlot: (tag: string) => void;
  onOpenPid: (sheetNo: string, tag: string) => void;
  onOpenGraph: (requestId: string) => void;
}

export const MappingTraceView: React.FC<MappingTraceViewProps> = ({
  exerciseId,
  scopeItems,
  equipment,
  selectedRequestId,
  onSelectRequestId,
  onHighlightPlot,
  onOpenPid,
  onOpenGraph,
}) => {
  const [search, setSearch] = useState("");
  const [originFilter, setOriginFilter] = useState<ClassificationFilter>("all");
  const [sideBySide, setSideBySide] = useState(false);

  const originCounts = useMemo(() => countByOrigin(scopeItems), [scopeItems]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return scopeItems.filter((it) => {
      if (originFilter !== "all" && getScopeOrigin(it) !== originFilter) return false;
      if (!q) return true;
      return (
        it.request_id.toLowerCase().includes(q) ||
        it.title.toLowerCase().includes(q) ||
        it.equipment_text.toLowerCase().includes(q) ||
        (it.resolved_tag ?? "").toLowerCase().includes(q)
      );
    });
  }, [scopeItems, search, originFilter]);

  const item = useMemo(
    () => selectedRequestId ? filtered.find((s) => s.request_id === selectedRequestId) : filtered[0],
    [filtered, selectedRequestId]
  );

  const missing = selectedRequestId && !scopeItems.some((s) => s.request_id === selectedRequestId);
  const resolvedEq = useMemo(
    () => (item?.resolved_tag ? equipment.find((e) => e.tag === item.resolved_tag) ?? null : null),
    [equipment, item]
  );

  if (scopeItems.length === 0) {
    return <div className="surface-panel">No synced work requests available.</div>;
  }

  const trace = item?.mapping_trace ?? null;
  const ai = trace?.ai_proposal ?? null;
  const resolvedTag = item?.resolved_tag ?? null;
  const badge = item ? getScopeClassification(item) : null;

  return (
    <div>
      <div className="view-header">
        <div>
          <h1 className="view-title">Mapping trace</h1>
          <p className="view-subtitle">
            Follow each step that turns a free-text work request into a Unit 5A equipment tag, P&amp;ID sheet, plot location, and isolation envelope.
          </p>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
          <input
            type="text"
            aria-label="Filter work requests in trace"
            placeholder="Filter WR ID, tag, or text..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ width: "210px" }}
          />
          <select
            aria-label="Select work request"
            value={item?.request_id ?? ""}
            disabled={filtered.length === 0}
            onChange={(e) => onSelectRequestId(e.target.value)}
            style={{ maxWidth: "340px" }}
          >
            {!item && filtered.length > 0 && <option value="">Choose a work request</option>}
            {filtered.length === 0 ? (
              <option value="">No matching work requests</option>
            ) : (
              filtered.map((s) => {
                const sb = getScopeClassification(s);
                return (
                  <option key={s.request_id} value={s.request_id}>
                    [{sb.shortLabel}] {s.request_id} ({formatScopeTargetLabel(s)}) - {s.title.slice(0, 36)}
                  </option>
                );
              })
            )}
          </select>
          {item && (
            <a
              href={buildImpactWebRequestUrl(exerciseId, item.request_id)}
              className="btn-subtle"
              style={{ textDecoration: "none" }}
            >
              Open in IMPACT Web
            </a>
          )}
          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "var(--text-sm)", cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={sideBySide}
              onChange={(e) => setSideBySide(e.target.checked)}
            />
            Side-by-side IMPACT Web vs Twin
          </label>
        </div>
      </div>

      <div className="origin-filter-bar" role="group" aria-label="Filter work requests by classification origin" style={{ marginBottom: "0.85rem" }}>
        {(
          [
            { id: "all", label: `All (${originCounts.all})` },
            { id: "deterministic_code", label: `Deterministic code (${originCounts.deterministic_code})` },
            ...(originCounts.ai_proposed > 0 ? [{ id: "ai_proposed" as const, label: `AI proposed (${originCounts.ai_proposed})` }] : []),
            ...(originCounts.ai_abstained > 0 ? [{ id: "ai_abstained" as const, label: `AI abstained (${originCounts.ai_abstained})` }] : []),
            ...(originCounts.ai_rejected > 0 ? [{ id: "ai_rejected" as const, label: `AI rejected (${originCounts.ai_rejected})` }] : []),
            ...(originCounts.code_unmatched > 0 ? [{ id: "code_unmatched" as const, label: `Code unmatched (${originCounts.code_unmatched})` }] : []),
            ...(originCounts.human_override > 0
              ? [{ id: "human_override" as const, label: `Human override (${originCounts.human_override})` }]
              : []),
          ] as { id: ClassificationFilter; label: string }[]
        ).map((f) => (
          <button
            key={f.id}
            type="button"
            className={`origin-filter-btn ${originFilter === f.id ? "active" : ""}`}
            onClick={() => setOriginFilter(f.id)}
          >
            {f.label}
          </button>
        ))}
        {badge && (
          <span className={`pill origin-pill origin-${badge.tone}`} style={{ marginLeft: "auto" }}>
            {badge.shortLabel}: {badge.detailLabel} ({badge.sourceNote})
          </span>
        )}
      </div>

      {!item || !trace ? (
        <div className="surface-panel">
          {missing ? `${selectedRequestId} is not in this exercise. Choose another request.`
            : !filtered.length ? "No requests match these filters. Clear a filter to see more work."
            : !item ? "The selected request is outside these filters. Choose a request to see its trace."
            : "No mapping trace was recorded for this request."}
        </div>
      ) : (
        <>

      {sideBySide && (
        <div className="split-even" style={{ marginBottom: "1rem" }}>
          <section className="surface-panel">
            <h2 className="panel-heading">IMPACT Web record (system of record)</h2>
            <dl className="kv-list">
              <dt>Request ID</dt>
              <dd className="mono">{item.request_id} (v{item.version})</dd>
              <dt>Title</dt>
              <dd>{item.title}</dd>
              <dt>Equipment text</dt>
              <dd className="mono">{trace.raw_equipment_text || "(blank)"}</dd>
              <dt>Description</dt>
              <dd>{trace.raw_description}</dd>
              <dt>Source group</dt>
              <dd>{item.source_group}</dd>
              <dt>Area / RIPT</dt>
              <dd className="mono">
                {item.area} · RIPT {item.ript_score} {item.mandatory ? "(mandatory)" : "(discretionary)"}
              </dd>
              <dt>Estimate</dt>
              <dd className="mono">
                {item.estimate_hours.toLocaleString()} hrs · ${item.estimate_cost_usd.toLocaleString()}
              </dd>
            </dl>
          </section>

          <section className="surface-panel panel-code">
            <h2 className="panel-heading">Twin equipment context (derived mirror)</h2>
            {resolvedTag ? (
              <>
                <dl className="kv-list">
                  <dt>Resolved tag</dt>
                  <dd className="mono tone-ok" style={{ fontWeight: 600 }}>
                    {resolvedTag}
                  </dd>
                  <dt>Description</dt>
                  <dd>{resolvedEq?.description ?? trace.result?.tag}</dd>
                  <dt>Area</dt>
                  <dd className="mono">{trace.result?.area ?? resolvedEq?.area ?? "n/a"}</dd>
                  <dt>P&ID sheet</dt>
                  <dd className="mono">{trace.result?.sheet ?? resolvedEq?.sheet ?? "n/a"}</dd>
                  <dt>Envelopes</dt>
                  <dd className="mono">{(trace.result?.envelopes ?? resolvedEq?.envelopes ?? []).join(", ") || "None"}</dd>
                  <dt>Match method</dt>
                  <dd className="mono">
                    {item.match_method} ({Math.round(item.confidence * 100)}%)
                  </dd>
                </dl>
                <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap", marginTop: "0.85rem" }}>
                  <button type="button" className="btn-primary" onClick={() => onHighlightPlot(resolvedTag)}>
                    Highlight on plot plan
                  </button>
                  {(trace.result?.sheet || resolvedEq?.sheet) && (
                    <button
                      type="button"
                      onClick={() => onOpenPid(trace.result?.sheet || resolvedEq?.sheet || "510-PID-002", resolvedTag)}
                    >
                      Open on P&ID
                    </button>
                  )}
                  <button type="button" onClick={() => onOpenGraph(item.request_id)}>
                    Trace in Relate graph
                  </button>
                </div>
              </>
            ) : (
              <p className="tone-ai" style={{ margin: 0, fontSize: "var(--text-sm)" }}>
                Not yet accepted. Current status: {item.match_status}. Open the Match review tab to accept, reject, or assign a tag.
              </p>
            )}
          </section>
        </div>
      )}

      <div className="surface-panel">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", marginBottom: "0.9rem", flexWrap: "wrap" }}>
          <div>
            <h2 className="panel-heading" style={{ marginBottom: "0.15rem" }}>
              {item.request_id}: {item.title}
            </h2>
            <div style={{ fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
              Status: <strong className={item.match_status === "accepted" ? "tone-ok" : "tone-ai"}>{item.match_status}</strong>
              {resolvedTag ? (
                <>
                  {" "}
                  to <span className="mono tone-code">{resolvedTag}</span>
                </>
              ) : null}
            </div>
          </div>
          {resolvedTag && (
            <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
              <button type="button" className="btn-primary" onClick={() => onHighlightPlot(resolvedTag)}>
                Highlight on plot plan
              </button>
              {trace.result?.sheet && (
                <button type="button" onClick={() => onOpenPid(trace.result!.sheet, resolvedTag)}>
                  Open {trace.result.sheet}
                </button>
              )}
              <button type="button" onClick={() => onOpenGraph(item.request_id)}>
                Trace in Relate graph
              </button>
            </div>
          )}
        </div>

        <ol className="trace-list">
          <li className="trace-step trace-step-code">
            <div className="trace-step-title">1. Raw IMPACT Web input</div>
            <div className="trace-step-body">
              Equipment text: <span className="mono">{trace.raw_equipment_text || "(empty)"}</span> · Area: <span className="mono">{item.area}</span> · Work type: <span className="mono">{item.work_type_label}</span>
              <div style={{ marginTop: "0.2rem" }}>{trace.raw_description}</div>
            </div>
          </li>

          <li className="trace-step trace-step-code">
            <div className="trace-step-title">2. Normalized text and unit check</div>
            <div className="trace-step-body">
              Normalized: <span className="mono">{trace.normalized_text || "(none)"}</span>
              {trace.explicit_unit ? ` · Explicit unit prefix detected: Unit ${trace.explicit_unit}` : ""}
              {trace.instruction_warning && (
                <div className="tone-ai" style={{ marginTop: "0.25rem" }}>
                  Instruction phrase warning: {trace.instruction_hits.join(", ")}
                </div>
              )}
            </div>
          </li>

          <li className="trace-step trace-step-code">
            <div className="trace-step-title">3. Methods run and code findings</div>
            <div className="trace-step-body">
              {trace.methods_run.map((m, idx) => (
                <div key={idx}>
                  <span className="mono tone-code">{m.method}</span>: {m.status}
                  {m.score !== undefined ? ` (score ${m.score})` : ""}
                  {m.detail ? ` - ${m.detail}` : ""}
                </div>
              ))}
              {trace.findings.length > 0 && (
                <div className="tone-danger" style={{ marginTop: "0.3rem" }}>
                  Findings: {trace.findings.map((f) => `${f.kind}${f.tag ? ` (${f.tag})` : ""}: ${f.reason}`).join("; ")}
                </div>
              )}
            </div>
          </li>

          <li className="trace-step trace-step-code">
            <div className="trace-step-title">4. Eligible candidates and DEXPI topology facts ({trace.candidates.length})</div>
            <div className="trace-step-body">
              {trace.candidates.length === 0 ? (
                "No eligible Unit 5A candidates remained after compatibility and unit filters."
              ) : (
                <div className="table-wrap" style={{ marginTop: "0.35rem" }}>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Tag</th>
                        <th>Class</th>
                        <th>Area</th>
                        <th>Sheet</th>
                        <th className="num">Score</th>
                        <th>DEXPI fact sample</th>
                      </tr>
                    </thead>
                    <tbody>
                      {trace.candidates.slice(0, 6).map((c) => (
                        <tr key={c.tag}>
                          <td className="mono tone-code">{c.tag}</td>
                          <td>{c.equipment_class}</td>
                          <td className="mono">{c.area}</td>
                          <td className="mono">{c.sheet}</td>
                          <td className="num mono">{c.score}</td>
                          <td>{c.facts[0]?.text ?? c.description}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </li>

          <li className="trace-step trace-step-ai">
            <div className="trace-step-title">5. AI proposal (decision model + fact summary)</div>
            <div className="trace-step-body">
              {ai ? (
                <>
                  <div>
                    Model: <span className="mono tone-ai">{ai.model_version ?? "decision-model"}</span> · Question:{" "}
                    <span className="mono">{ai.question_version ?? "v1"}</span> · Verdict:{" "}
                    <strong>{ai.verdict?.outcome ?? "evaluated"}</strong>
                    {ai.picked_tag ? (
                      <>
                        {" "}
                        · Picked <span className="mono tone-ai">{ai.picked_tag}</span> ({Math.round((ai.confidence ?? 0) * 100)}%)
                      </>
                    ) : null}
                  </div>
                  {ai.evidence_text && (
                    <div style={{ marginTop: "0.25rem" }}>
                      Evidence fact (<span className="mono">{ai.evidence_id}</span>): {ai.evidence_text}
                    </div>
                  )}
                  {ai.ai_reason && (
                    <div style={{ marginTop: "0.25rem", color: "var(--accent-ai)" }}>
                      {ai.ai_reason_label ?? "AI summary of selected facts"}: {ai.ai_reason}
                    </div>
                  )}
                </>
              ) : (
                "Deterministic code resolved this item or AI was not invoked."
              )}
            </div>
          </li>

          <li className="trace-step">
            <div className="trace-step-title">6. Reviewer decision</div>
            <div className="trace-step-body">
              Outcome: <strong>{trace.decision.outcome}</strong>
              {trace.decision.decided_by ? ` by ${trace.decision.decided_by}` : ""} · {trace.decision.reason}
            </div>
          </li>

          <li className="trace-step trace-step-code">
            <div className="trace-step-title">7. Resolved plant location</div>
            <div className="trace-step-body">
              {trace.result ? (
                <>
                  Tag <span className="mono tone-ok">{trace.result.tag}</span> · Area{" "}
                  <span className="mono">{trace.result.area}</span> · Sheet{" "}
                  <span className="mono">{trace.result.sheet}</span> · Envelopes{" "}
                  <span className="mono">{trace.result.envelopes.join(", ") || "None"}</span>
                </>
              ) : (
                "Unresolved until planner review completes."
              )}
            </div>
          </li>
        </ol>
      </div>
        </>
      )}
    </div>
  );
};
