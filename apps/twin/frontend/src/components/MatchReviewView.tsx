import React, { useEffect, useMemo, useState } from "react";
import {
  buildImpactWebRequestUrl,
  countByOrigin,
  getScopeClassification,
  getScopeOrigin,
  type ClassificationFilter,
} from "../classification";
import type { ActiveTagOption, AuthMember, MatchingSummary, ScopeItem } from "../types";

interface MatchReviewViewProps {
  onReturn: () => void;
  selectedId: string;
  setSelectedId: (request: string) => void;
  exerciseId: string;
  summary: MatchingSummary | null;
  queue: ScopeItem[];
  activeTags: ActiveTagOption[];
  authMember: AuthMember | null;
  authMode: string;
  onQuickPlannerLogin: () => Promise<void>;
  onOpenLoginModal: () => void;
  onDecide: (
    requestId: string,
    payload: { action: "accept" | "reject" | "pick_another"; tag?: string; reason?: string }
  ) => Promise<void>;
  onOpenTrace: (requestId: string) => void;
}

export const MatchReviewView: React.FC<MatchReviewViewProps> = ({
  onReturn, selectedId, setSelectedId,
  exerciseId,
  summary,
  queue,
  activeTags,
  authMember,
  authMode,
  onQuickPlannerLogin,
  onOpenLoginModal,
  onDecide,
  onOpenTrace,
}) => {
  const [originFilter, setOriginFilter] = useState<ClassificationFilter>("all");
  const [pickTag, setPickTag] = useState<string>("");
  const [reason, setReason] = useState<string>("");
  const [busy, setBusy] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const originCounts = useMemo(() => countByOrigin(queue), [queue]);

  useEffect(() => {
    if (originFilter !== "all" && originCounts[originFilter] === 0) {
      setOriginFilter("all");
    }
  }, [originFilter, originCounts]);

  const filteredQueue = useMemo(() => {
    if (originFilter === "all") return queue;
    return queue.filter((it) => getScopeOrigin(it) === originFilter);
  }, [queue, originFilter]);

  const selectedIndex = useMemo(() => {
    if (filteredQueue.length === 0) return -1;
    const idx = filteredQueue.findIndex((q) => q.request_id === selectedId);
    return selectedId ? idx : 0;
  }, [filteredQueue, selectedId]);

  const selected = selectedIndex >= 0 ? filteredQueue[selectedIndex] : null;
  useEffect(() => {
    setReason("");
    setPickTag("");
  }, [selected?.request_id]);

  const selectedBadge = selected ? getScopeClassification(selected) : null;
  const proposalReason = selected?.proposal?.ai_reason ?? selected?.proposal?.reason ?? null;
  const proposalReasonLabel = selected?.proposal?.ai_reason_label ?? selected?.proposal?.reason_label ?? "AI summary of selected facts";

  const effRole = authMember?.effective_role ?? authMember?.role;
  const canReview = Boolean(authMember && (effRole === "admin_all" || effRole === "planner" || effRole === "ta_manager"));

  const runDecision = async (action: "accept" | "reject" | "pick_another", tag?: string) => {
    if (!selected) return;
    setBusy(true);
    setFeedback(null);
    try {
      const updated = await onDecide(selected.request_id, {
        action,
        tag,
        reason: reason.trim(),
      });
      void updated;
      setFeedback({
        kind: "ok",
        text:
          action === "accept"
            ? `Accepted match for ${selected.request_id} (${tag ?? selected.proposal?.tag ?? ""}).`
            : action === "pick_another"
              ? `Assigned ${tag} to ${selected.request_id}.`
              : `Rejected match for ${selected.request_id}.`,
      });
      setReason("");
      setPickTag("");
    } catch (err) {
      setFeedback({ kind: "err", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const matchPct = summary?.match_rate != null ? `${(summary.match_rate * 100).toFixed(1)}%` : "n/a";
  const coveragePct =
    summary?.proposal_coverage_rate != null ? `${(summary.proposal_coverage_rate * 100).toFixed(1)}%` : "n/a";

  return (
    <div>
      <div className="view-header">
        <div>
          <h1 className="view-title">Match review queue</h1>
          <p className="view-subtitle">
            Review AI tag proposals and unmatched work requests here. Every confirmation updates your live match rate toward the 95% freeze readiness gate.
          </p>
        </div>
        {!canReview && authMode === "local" && (
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <button type="button" className="btn-primary" onClick={onQuickPlannerLogin}>
              Sign in as J. Planner
            </button>
            <button type="button" className="btn-subtle" onClick={onOpenLoginModal}>
              Choose account
            </button>
          </div>
        )}
        {authMember && (
          <div style={{ fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
            Signed in as <strong>{authMember.full_name}</strong> ({effRole === "admin_all" ? "Admin (All)" : effRole})
            {" · "}
            <span className={canReview ? "tone-ok" : "tone-ai"}>
              {canReview
                ? "Can decide matches (typical owner: Discipline Planner / TAR Manager)"
                : "Read-only role (match approval requires Planner, TAR Manager, or Admin All)"}
            </span>
          </div>
        )}
      </div>

      {summary && (
        <div className="metrics-strip">
          <div>
            <div className="metric-label">Accepted match rate</div>
            <div className="metric-value" data-testid="match-rate-value">
              {matchPct}
            </div>
            <div className="bar-track" style={{ marginTop: "0.35rem" }}>
              <div
                className={`bar-fill ${summary.gate_passed ? "ok" : "ai"}`}
                style={{ width: `${Math.min(100, Math.round((summary.match_rate ?? 0) * 100))}%` }}
              />
            </div>
            <div className="metric-note" style={{ marginTop: "0.25rem" }}>
              {summary.accepted_count} of {summary.total_active} active items (gate {Math.round(summary.gate_threshold * 100)}%)
            </div>
          </div>
          <div>
            <div className="metric-label">Proposal coverage</div>
            <div className="metric-value">{coveragePct}</div>
            <div className="metric-note">{summary.proposal_coverage_count} items have an accepted or proposed tag</div>
          </div>
          <div>
            <div className="metric-label">Awaiting review</div>
            <div className="metric-value tone-ai">{summary.needs_review_count}</div>
            <div className="metric-note">Includes AI proposals and no-match findings</div>
          </div>
          <div>
            <div className="metric-label">Rejected</div>
            <div className="metric-value">{summary.rejected_count}</div>
            <div className="metric-note">Confirmed outside Unit 5A or invalid</div>
          </div>
        </div>
      )}

      {summary?.by_origin && summary.total_active > 0 && (
        <div className="origin-split-card surface-panel" style={{ marginBottom: "1rem", padding: "0.75rem 1rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem", marginBottom: "0.45rem" }}>
            <strong style={{ fontSize: "var(--text-sm)" }}>How active scope was classified (Code vs AI)</strong>
            <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
              Deterministic code handles exact and alias matches first. Only unresolved items go to AI or human review.
            </span>
          </div>
          <div className="origin-split-bar" aria-label="Classification origin breakdown">
            {summary.by_origin.deterministic_code > 0 && (
              <div
                className="origin-seg origin-seg-code"
                style={{ width: `${(summary.by_origin.deterministic_code / summary.total_active) * 100}%` }}
                title={`Deterministic code: ${summary.by_origin.deterministic_code}`}
              />
            )}
            {summary.by_origin.ai_proposed > 0 && (
              <div
                className="origin-seg origin-seg-ai"
                style={{ width: `${(summary.by_origin.ai_proposed / summary.total_active) * 100}%` }}
                title={`AI proposed: ${summary.by_origin.ai_proposed}`}
              />
            )}
            {summary.by_origin.human_override > 0 && (
              <div
                className="origin-seg origin-seg-ok"
                style={{ width: `${(summary.by_origin.human_override / summary.total_active) * 100}%` }}
                title={`Human decided: ${summary.by_origin.human_override}`}
              />
            )}
            {summary.by_origin.ai_abstained + summary.by_origin.ai_rejected + summary.by_origin.code_unmatched > 0 && (
              <div
                className="origin-seg origin-seg-muted"
                style={{
                  width: `${
                    ((summary.by_origin.ai_abstained + summary.by_origin.ai_rejected + summary.by_origin.code_unmatched) /
                      summary.total_active) *
                    100
                  }%`,
                }}
                title={`Unmatched or abstained: ${summary.by_origin.ai_abstained + summary.by_origin.ai_rejected + summary.by_origin.code_unmatched}`}
              />
            )}
          </div>
          <div className="origin-legend">
            <span><span className="pill origin-pill origin-code">Code</span> {summary.by_origin.deterministic_code}</span>
            <span><span className="pill origin-pill origin-ai">AI</span> {summary.by_origin.ai_proposed}</span>
            {summary.by_origin.ai_abstained > 0 && (
              <span><span className="pill origin-pill origin-muted">AI abstained</span> {summary.by_origin.ai_abstained}</span>
            )}
            {summary.by_origin.ai_rejected > 0 && (
              <span><span className="pill origin-pill origin-muted">AI rejected</span> {summary.by_origin.ai_rejected}</span>
            )}
            {summary.by_origin.code_unmatched > 0 && (
              <span><span className="pill origin-pill origin-muted">Code unmatched</span> {summary.by_origin.code_unmatched}</span>
            )}
            {summary.by_origin.human_override > 0 && (
              <span><span className="pill origin-pill origin-ok">Human</span> {summary.by_origin.human_override}</span>
            )}
          </div>
        </div>
      )}

      {feedback && (
        <div className={`notice ${feedback.kind}`} role="status">
          {feedback.text}
        </div>
      )}

      <div className="split-workspace">
        {/* Queue table */}
        <div className="surface-panel">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.65rem" }}>
            <h2 className="panel-heading" style={{ margin: 0 }}>Items needing review ({filteredQueue.length})</h2>
            <div className="origin-filter-bar" role="group" aria-label="Filter review queue by classification origin">
              {(
                [
                  { id: "all", label: `All (${originCounts.all})` },
                  ...(originCounts.ai_proposed > 0 ? [{ id: "ai_proposed" as const, label: `AI proposed (${originCounts.ai_proposed})` }] : []),
                  ...(originCounts.deterministic_code > 0 ? [{ id: "deterministic_code" as const, label: `Code fuzzy (${originCounts.deterministic_code})` }] : []),
                  ...(originCounts.ai_abstained > 0 ? [{ id: "ai_abstained" as const, label: `AI abstained (${originCounts.ai_abstained})` }] : []),
                  ...(originCounts.ai_rejected > 0 ? [{ id: "ai_rejected" as const, label: `AI rejected (${originCounts.ai_rejected})` }] : []),
                  ...(originCounts.code_unmatched > 0 ? [{ id: "code_unmatched" as const, label: `Code unmatched (${originCounts.code_unmatched})` }] : []),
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
            </div>
          </div>
          {filteredQueue.length === 0 ? (
            <p className="tone-ok" style={{ margin: 0, fontSize: "var(--text-sm)" }}>
              {queue.length === 0
                ? "All active scope items have been reviewed."
                : "No review items match this filter."}
            </p>
          ) : (
            <div className="table-wrap" style={{ maxHeight: "480px", overflowY: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Request</th>
                    <th>Raw equipment text</th>
                    <th>Proposed tag</th>
                    <th>Classified by</th>
                    <th className="num">Confidence</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredQueue.map((it) => {
                    const isSel = selected?.request_id === it.request_id;
                    const badge = getScopeClassification(it);
                    return (
                      <tr
                        key={it.request_id}
                        style={{
                          cursor: "pointer",
                          background: isSel ? "var(--accent-code-dim)" : undefined,
                        }}
                        onClick={() => { if (!busy) setSelectedId(it.request_id); }}
                      >
                        <td className="mono tone-code">
                          <button type="button" className="btn-subtle" disabled={busy}
                            onClick={(event) => { event.stopPropagation(); setSelectedId(it.request_id); }}>{it.request_id}</button>
                        </td>
                        <td>{it.equipment_text || "(blank)"}</td>
                        <td className="mono tone-ai">{it.proposal?.tag ?? "none"}</td>
                        <td>
                          <span className={`pill origin-pill origin-${badge.tone}`} title={badge.sourceNote}>
                            {badge.shortLabel}
                          </span>{" "}
                          <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
                            {badge.detailLabel}
                          </span>
                        </td>
                        <td className="num mono">
                          {it.proposal ? `${Math.round(it.proposal.confidence * 100)}%` : "0%"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Focused Review Inspector */}
        <aside className="surface-panel" aria-label="Review decision panel">
          {selectedId && !selected && <button type="button" className="btn-subtle" onClick={onReturn}>
            Return to {selectedId} on the map
          </button>}
          {selected ? (
            <>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.4rem", flexWrap: "wrap", marginBottom: "0.35rem" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
                  <h2 className="panel-heading mono" style={{ margin: 0 }}>
                    {selected.request_id}
                  </h2>
                  {selectedBadge && (
                    <span className={`pill origin-pill origin-${selectedBadge.tone}`}>
                      {selectedBadge.shortLabel}
                    </span>
                  )}
                </div>
                <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn-subtle"
                    style={{ padding: "0.18rem 0.45rem" }}
                    disabled={selectedIndex <= 0}
                    onClick={() => {
                      const prev = filteredQueue[selectedIndex - 1];
                      if (prev) setSelectedId(prev.request_id);
                    }}
                  >
                    Prev
                  </button>
                  <button
                    type="button"
                    className="btn-subtle"
                    style={{ padding: "0.18rem 0.45rem" }}
                    disabled={selectedIndex < 0 || selectedIndex >= filteredQueue.length - 1}
                    onClick={() => {
                      const next = filteredQueue[selectedIndex + 1];
                      if (next) setSelectedId(next.request_id);
                    }}
                  >
                    Next
                  </button>
                  <button
                    type="button"
                    className="btn-subtle"
                    style={{ padding: "0.18rem 0.5rem" }}
                    onClick={() => onOpenTrace(selected.request_id)}
                  >
                    Full trace
                  </button>
                  <a
                    href={buildImpactWebRequestUrl(exerciseId, selected.request_id)}
                    className="btn-subtle"
                    style={{ padding: "0.18rem 0.5rem", textDecoration: "none" }}
                  >
                    IMPACT Web
                  </a>
                </div>
              </div>
              <p style={{ margin: "0 0 0.65rem", fontSize: "var(--text-sm)", color: "var(--ink-primary)" }}>
                {selected.title}
              </p>

              <dl className="kv-list">
                <dt>Equipment text</dt>
                <dd className="mono">{selected.equipment_text || "(blank)"}</dd>
                <dt>Area / work type</dt>
                <dd className="mono">
                  {selected.area} · {selected.work_type_label}
                </dd>
                <dt>Proposed tag</dt>
                <dd className="mono tone-ai" style={{ fontWeight: 600 }}>
                  {selected.proposal?.tag ?? "No proposal (abstained)"}
                </dd>
                {selectedBadge && (
                  <>
                    <dt>Classified by</dt>
                    <dd>
                      {selectedBadge.detailLabel} ({selectedBadge.sourceNote})
                    </dd>
                  </>
                )}
              </dl>

              {selected.mapping_trace.findings.length > 0 && (
                <div className="notice err" style={{ marginTop: "0.7rem", marginBottom: "0.5rem" }}>
                  {selected.mapping_trace.findings.map((f, i) => (
                    <div key={i}>
                      <strong>{f.kind}</strong>: {f.reason}
                    </div>
                  ))}
                </div>
              )}

              {selected.mapping_trace.instruction_warning && (
                <div className="notice warn" style={{ marginTop: "0.5rem", marginBottom: "0.5rem" }}>
                  Instruction phrase detected: {selected.mapping_trace.instruction_hits.join(", ")}. Confirm the physical target asset.
                </div>
              )}

              {selected.proposal?.evidence_text && (
                <div style={{ marginTop: "0.7rem", fontSize: "var(--text-sm)" }}>
                  <div style={{ color: "var(--ink-muted)" }}>Evidence fact ({selected.proposal.evidence_id})</div>
                  <div>{selected.proposal.evidence_text}</div>
                </div>
              )}

              {proposalReason && (
                <div
                  style={{
                    marginTop: "0.65rem",
                    padding: "0.55rem 0.65rem",
                    background: "var(--accent-ai-dim)",
                    borderLeft: "2px solid var(--accent-ai)",
                    fontSize: "var(--text-sm)",
                  }}
                >
                  <div style={{ color: "var(--accent-ai)", fontWeight: 600 }}>
                    {proposalReasonLabel}
                  </div>
                  <div style={{ marginTop: "0.15rem" }}>{proposalReason}</div>
                </div>
              )}

              {selected.proposal?.probabilities && Object.keys(selected.proposal.probabilities).length > 0 && (
                <div style={{ marginTop: "0.75rem" }}>
                  <div style={{ fontSize: "var(--text-sm)", color: "var(--ink-muted)", marginBottom: "0.35rem" }}>
                    Candidate probabilities
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: "0.3rem" }}>
                    {Object.entries(selected.proposal.probabilities)
                      .sort((a, b) => b[1] - a[1])
                      .slice(0, 5)
                      .map(([tag, prob]) => (
                        <div key={tag} style={{ fontSize: "var(--text-sm)" }}>
                          <div style={{ display: "flex", justifyContent: "space-between" }}>
                            <span className="mono">{tag}</span>
                            <span className="mono">{(prob * 100).toFixed(1)}%</span>
                          </div>
                          <div className="bar-track" style={{ height: "5px", marginTop: "2px" }}>
                            <div className="bar-fill ai" style={{ width: `${Math.round(prob * 100)}%` }} />
                          </div>
                        </div>
                      ))}
                  </div>
                </div>
              )}

              <hr className="section-divider" />

              <div style={{ display: "flex", flexDirection: "column", gap: "0.55rem" }}>
                <input
                  type="text"
                  aria-label="Review reason note"
                  placeholder="Optional review note..."
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />

                <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn-ok"
                    disabled={busy || !canReview || !selected.proposal?.tag}
                    onClick={() => runDecision("accept", selected.proposal?.tag)}
                  >
                    Accept proposed tag
                  </button>
                  <button
                    type="button"
                    className="btn-danger"
                    disabled={busy || !canReview}
                    onClick={() => runDecision("reject")}
                  >
                    Reject
                  </button>
                </div>

                <div style={{ display: "flex", gap: "0.45rem", alignItems: "center" }}>
                  <select
                    aria-label="Pick another Unit 5A tag"
                    value={pickTag}
                    onChange={(e) => setPickTag(e.target.value)}
                    style={{ flex: 1, minWidth: 0 }}
                  >
                    <option value="">Pick another active Unit 5A tag...</option>
                    {activeTags.map((t) => (
                      <option key={t.tag} value={t.tag}>
                        {t.tag} ({t.area} · {t.equipment_class})
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    disabled={busy || !canReview || !pickTag}
                    onClick={() => runDecision("pick_another", pickTag)}
                  >
                    Assign
                  </button>
                </div>

                {!canReview && (
                  <p className="tone-ai" style={{ margin: "0.2rem 0 0", fontSize: "var(--text-sm)" }}>
                    Sign in as a planner or TA manager to record review decisions.
                  </p>
                )}
              </div>
            </>
          ) : (
            <>
              <p className="tone-muted">{selectedId
                ? `${selectedId} is outside this review queue.` : "No items currently waiting in the queue."}</p>
              {filteredQueue.length > 0 && <button type="button" disabled={busy}
                onClick={() => { setFeedback(null); setSelectedId(filteredQueue[0].request_id); }}>Review next request</button>}
            </>
          )}
        </aside>
      </div>

      {summary && (
        <div className="split-even" style={{ marginTop: "1rem" }}>
          <section className="surface-panel">
            <h2 className="panel-heading">Match rate by area</h2>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Area</th>
                    <th className="num">Accepted</th>
                    <th className="num">Active</th>
                    <th className="num">Rate</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.by_area.map((b) => (
                    <tr key={b.key}>
                      <td className="mono">{b.key}</td>
                      <td className="num mono">{b.accepted}</td>
                      <td className="num mono">{b.total}</td>
                      <td className={`num mono ${b.match_rate >= 0.95 ? "tone-ok" : "tone-ai"}`}>
                        {(b.match_rate * 100).toFixed(1)}%
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="surface-panel">
            <h2 className="panel-heading">Match rate by source group</h2>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Source group</th>
                    <th className="num">Accepted</th>
                    <th className="num">Active</th>
                    <th className="num">Rate</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.by_source_group.map((b) => (
                    <tr key={b.key}>
                      <td>{b.key.replace(/_/g, " ")}</td>
                      <td className="num mono">{b.accepted}</td>
                      <td className="num mono">{b.total}</td>
                      <td className={`num mono ${b.match_rate >= 0.95 ? "tone-ok" : "tone-ai"}`}>
                        {(b.match_rate * 100).toFixed(1)}%
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
};
