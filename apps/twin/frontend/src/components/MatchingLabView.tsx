import React, { useEffect, useMemo, useState } from "react";
import { twinApi } from "../api";
import {
  countByOrigin,
  formatRuntimeSource,
  getScopeClassification,
  getScopeOrigin,
  type ClassificationFilter,
} from "../classification";
import type { FeaturedWalkthroughResponse, LabCompareResponse, LabStepResponse, ScopeItem } from "../types";
import { SideQuestionsPanel } from "./SideQuestionsPanel";

interface MatchingLabViewProps {
  exerciseId: string;
  scopeItems: ScopeItem[];
  initialRequestId: string;
  onJumpToLocation?: (tag: string, sheetNo: string, view: "plot" | "pid" | "graph") => void;
}

export const MatchingLabView: React.FC<MatchingLabViewProps> = ({
  exerciseId,
  scopeItems,
  initialRequestId,
  onJumpToLocation,
}) => {
  const [originFilter, setOriginFilter] = useState<ClassificationFilter>("all");
  const [selectedId, setSelectedId] = useState<string>(initialRequestId || "WR-5A-0147");
  const [stepData, setStepData] = useState<LabStepResponse | null>(null);
  const [compareData, setCompareData] = useState<LabCompareResponse | null>(null);
  const [walkthrough, setWalkthrough] = useState<FeaturedWalkthroughResponse | null>(null);
  const [loadingCompare, setLoadingCompare] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const originCounts = useMemo(() => countByOrigin(scopeItems), [scopeItems]);

  const filteredItems = useMemo(() => {
    if (originFilter === "all") return scopeItems;
    return scopeItems.filter((it) => getScopeOrigin(it) === originFilter);
  }, [scopeItems, originFilter]);

  useEffect(() => {
    let cancelled = false;
    setLoadingCompare(true);
    Promise.all([
      twinApi.labCompare(exerciseId),
      twinApi.featuredWalkthrough(exerciseId).catch(() => null),
    ])
      .then(([cmp, fw]) => {
        if (!cancelled) {
          setCompareData(cmp);
          setWalkthrough(fw);
          setLoadingCompare(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
          setLoadingCompare(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [exerciseId]);

  useEffect(() => {
    if (!selectedId) return;
    let cancelled = false;
    twinApi
      .labStep(selectedId, exerciseId)
      .then((res) => {
        if (!cancelled) setStepData(res);
      })
      .catch(() => {
        // ignore transient lookup
      });
    return () => {
      cancelled = true;
    };
  }, [exerciseId, selectedId]);

  const modes = compareData?.modes;
  const codeOnly = modes?.code_only;
  const codeThenAi = modes?.code_then_ai;
  const aiAll = modes?.ai_on_everything;

  const classes = codeThenAi?.by_class.map((r) => r.difficulty_class) ?? [];

  const quickExamples = useMemo(() => {
    const exact = scopeItems.find((s) => s.match_method === "exact");
    const alias = scopeItems.find((s) => s.match_method === "alias");
    const aiProp = scopeItems.find((s) => getScopeOrigin(s) === "ai_proposed");
    const abstained = scopeItems.find((s) => getScopeOrigin(s) === "ai_abstained");
    return [
      exact ? { label: "Exact code", item: exact, tone: "code" } : null,
      alias ? { label: "Alias rule", item: alias, tone: "code" } : null,
      aiProp ? { label: "AI proposal", item: aiProp, tone: "ai" } : null,
      abstained ? { label: "AI abstained trap", item: abstained, tone: "muted" } : null,
    ].filter((x): x is { label: string; item: ScopeItem; tone: string } => Boolean(x));
  }, [scopeItems]);

  return (
    <div>
      <div className="view-header">
        <div>
          <h1 className="view-title">Matching lab: Free text to equipment tag</h1>
          <p className="view-subtitle">
            Compare deterministic code rules (cyan) against AI proposals (amber) across all 200 Unit 5A work requests.
          </p>
        </div>
        <select
          aria-label="Step through work request in matching lab"
          value={selectedId}
          onChange={(e) => setSelectedId(e.target.value)}
          style={{ maxWidth: "360px" }}
        >
          {filteredItems.map((it) => {
            const b = getScopeClassification(it);
            return (
              <option key={it.request_id} value={it.request_id}>
                [{b.shortLabel}] {it.request_id}: {it.equipment_text.slice(0, 32) || "(blank)"}
              </option>
            );
          })}
        </select>
      </div>

      <div className="origin-filter-bar" role="group" aria-label="Filter step-through items by Code vs AI" style={{ marginBottom: "0.9rem" }}>
        {(
          [
            { id: "all", label: `All (${originCounts.all})` },
            { id: "deterministic_code", label: `Deterministic code (${originCounts.deterministic_code})` },
            ...(originCounts.ai_proposed > 0 ? [{ id: "ai_proposed" as const, label: `AI proposed (${originCounts.ai_proposed})` }] : []),
            ...(originCounts.ai_abstained > 0 ? [{ id: "ai_abstained" as const, label: `AI abstained (${originCounts.ai_abstained})` }] : []),
            ...(originCounts.ai_rejected > 0 ? [{ id: "ai_rejected" as const, label: `AI rejected (${originCounts.ai_rejected})` }] : []),
            ...(originCounts.code_unmatched > 0 ? [{ id: "code_unmatched" as const, label: `Code unmatched (${originCounts.code_unmatched})` }] : []),
          ] as { id: ClassificationFilter; label: string }[]
        ).map((f) => (
          <button
            key={f.id}
            type="button"
            className={`origin-filter-btn ${originFilter === f.id ? "active" : ""}`}
            onClick={() => {
              setOriginFilter(f.id);
              const nextPool = f.id === "all" ? scopeItems : scopeItems.filter((s) => getScopeOrigin(s) === f.id);
              if (nextPool.length > 0 && !nextPool.some((s) => s.request_id === selectedId)) {
                setSelectedId(nextPool[0].request_id);
              }
            }}
          >
            {f.label}
          </button>
        ))}
        {quickExamples.length > 0 && (
          <div style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", flexWrap: "wrap", marginLeft: "auto" }}>
            <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)" }}>Jump to example:</span>
            {quickExamples.map((ex) => (
              <button
                key={ex.label}
                type="button"
                className="btn-subtle"
                style={{ padding: "0.22rem 0.55rem", fontSize: "var(--text-xs)" }}
                onClick={() => {
                  setOriginFilter("all");
                  setSelectedId(ex.item.request_id);
                }}
              >
                {ex.label}
              </button>
            ))}
          </div>
        )}
      </div>

      {error && (
        <div className="notice err" role="alert">
          {error}
        </div>
      )}

      {/* Featured Walkthrough Pair: Deterministic vs AI Decision */}
      {walkthrough && (
        <section className="surface-panel" style={{ marginBottom: "1rem" }}>
          <h2 className="panel-heading">Featured walkthrough: how Free Text resolves to Equipment Tag and Physical Location</h2>
          <div className="split-even">
            <div className="surface-panel panel-code" style={{ margin: 0 }}>
              <div style={{ fontWeight: 600, marginBottom: "0.35rem" }} className="tone-code">
                Example 1: Deterministic rule match (zero AI calls)
              </div>
              <div style={{ fontSize: "var(--text-sm)", marginBottom: "0.45rem" }}>
                <strong>1. IMPACT Web free text:</strong> <span className="mono">{walkthrough.deterministic.raw_equipment_text}</span>{" "}
                ({walkthrough.deterministic.request_id})
              </div>
              <div style={{ fontSize: "var(--text-sm)", marginBottom: "0.45rem" }}>
                <strong>2. Deterministic resolution:</strong> {walkthrough.deterministic.how_it_worked}
              </div>
              <div style={{ fontSize: "var(--text-sm)", marginBottom: "0.55rem" }}>
                <strong>3. Physical Twin location:</strong>{" "}
                <span className="mono tone-code">{walkthrough.deterministic.location.tag}</span> · Area{" "}
                <span className="mono">{walkthrough.deterministic.location.area}</span> · Sheet{" "}
                <span className="mono">{walkthrough.deterministic.location.sheet}</span> · Envelope{" "}
                <span className="mono">{walkthrough.deterministic.location.envelopes.join(", ") || "none"}</span>
              </div>
              <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                <button type="button" className="btn-subtle" onClick={() => setSelectedId(walkthrough.deterministic.request_id)}>
                  Inspect trace below
                </button>
                {onJumpToLocation && walkthrough.deterministic.location.tag && (
                  <>
                    <button
                      type="button"
                      className="btn-subtle"
                      onClick={() =>
                        onJumpToLocation(walkthrough.deterministic.location.tag!, walkthrough.deterministic.location.sheet, "plot")
                      }
                    >
                      Show on Plot plan
                    </button>
                    <button
                      type="button"
                      className="btn-subtle"
                      onClick={() =>
                        onJumpToLocation(walkthrough.deterministic.location.tag!, walkthrough.deterministic.location.sheet, "pid")
                      }
                    >
                      Open P&amp;ID
                    </button>
                  </>
                )}
              </div>
            </div>

            <div className="surface-panel panel-ai" style={{ margin: 0 }}>
              <div style={{ fontWeight: 600, marginBottom: "0.35rem" }} className="tone-ai">
                Example 2: AI decision match + human review
              </div>
              <div style={{ fontSize: "var(--text-sm)", marginBottom: "0.45rem" }}>
                <strong>1. IMPACT Web free text:</strong> <span className="mono">{walkthrough.ai_decider.raw_equipment_text}</span>{" "}
                ({walkthrough.ai_decider.request_id})
              </div>
              <div style={{ fontSize: "var(--text-sm)", marginBottom: "0.45rem" }}>
                <strong>2. AI decision resolution:</strong> {walkthrough.ai_decider.how_it_worked}
                {walkthrough.ai_decider.ai_rationale ? ` Rationale: ${walkthrough.ai_decider.ai_rationale}` : ""}
              </div>
              <div style={{ fontSize: "var(--text-sm)", marginBottom: "0.55rem" }}>
                <strong>3. Proposed Twin location:</strong>{" "}
                <span className="mono tone-ai">{walkthrough.ai_decider.location.tag ?? "review"}</span> · Area{" "}
                <span className="mono">{walkthrough.ai_decider.location.area}</span> · Sheet{" "}
                <span className="mono">{walkthrough.ai_decider.location.sheet}</span> · Envelope{" "}
                <span className="mono">{walkthrough.ai_decider.location.envelopes.join(", ") || "none"}</span>
              </div>
              <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                <button type="button" className="btn-subtle" onClick={() => setSelectedId(walkthrough.ai_decider.request_id)}>
                  Inspect trace below
                </button>
                {onJumpToLocation && walkthrough.ai_decider.location.tag && (
                  <>
                    <button
                      type="button"
                      className="btn-subtle"
                      onClick={() =>
                        onJumpToLocation(walkthrough.ai_decider.location.tag!, walkthrough.ai_decider.location.sheet, "plot")
                      }
                    >
                      Show on Plot plan
                    </button>
                    <button
                      type="button"
                      className="btn-subtle"
                      onClick={() =>
                        onJumpToLocation(walkthrough.ai_decider.location.tag!, walkthrough.ai_decider.location.sheet, "graph")
                      }
                    >
                      Open Graph
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Single-request Code vs AI step-through */}
      {stepData && (
        <div className="split-even" style={{ marginBottom: "1rem" }}>
          <section className="surface-panel panel-code">
            <h2 className="panel-heading tone-code">What deterministic code did</h2>
            <dl className="kv-list">
              <dt>Request</dt>
              <dd className="mono">{stepData.item.request_id}</dd>
              <dt>Raw text</dt>
              <dd className="mono">{stepData.item.equipment_text || "(blank)"}</dd>
              <dt>Normalized</dt>
              <dd className="mono">{stepData.item.mapping_trace.normalized_text || "(none)"}</dd>
              <dt>Candidates built</dt>
              <dd className="mono">{stepData.item.mapping_trace.candidates.length} eligible Unit 5A tags</dd>
              <dt>Code findings</dt>
              <dd>
                {stepData.item.mapping_trace.findings.length > 0
                  ? stepData.item.mapping_trace.findings.map((f) => `${f.kind}: ${f.reason}`).join("; ")
                  : "None"}
              </dd>
              <dt>Answer key</dt>
              <dd className="mono tone-ok">
                {stepData.answer_key
                  ? `${stepData.answer_key.true_tag} (${stepData.answer_key.difficulty_class})`
                  : "n/a"}
              </dd>
            </dl>
          </section>

          <section className="surface-panel panel-ai">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", marginBottom: "0.35rem" }}>
              <h2 className="panel-heading tone-ai" style={{ margin: 0 }}>What the AI decision model + checker did</h2>
              {stepData.item.mapping_trace.ai_proposal && (() => {
                const src = formatRuntimeSource(stepData.item.mapping_trace.ai_proposal.source);
                return <span className={`pill origin-pill origin-${src.tone}`}>{src.label}</span>;
              })()}
            </div>
            {stepData.item.mapping_trace.ai_proposal ? (
              <dl className="kv-list">
                <dt>Model</dt>
                <dd className="mono">
                  {stepData.item.mapping_trace.ai_proposal.model_version ??
                    stepData.item.mapping_trace.ai_proposal.model ??
                    "decision-model"}
                </dd>
                <dt>Verdict</dt>
                <dd className="mono">{stepData.item.mapping_trace.ai_proposal.verdict?.outcome}</dd>
                <dt>Picked tag</dt>
                <dd className="mono tone-ai">
                  {stepData.item.mapping_trace.ai_proposal.verdict?.outcome === "rejected"
                    ? "none (rejected by checker)"
                    : stepData.item.mapping_trace.ai_proposal.verdict?.outcome === "proposal"
                      ? (stepData.item.mapping_trace.ai_proposal.picked_tag ??
                          stepData.item.mapping_trace.ai_proposal.verdict.tag ??
                          "none (abstained)")
                      : "none (abstained)"}
                </dd>
                <dt>Evidence fact</dt>
                <dd>
                  {stepData.item.mapping_trace.ai_proposal.evidence_text ??
                    stepData.item.mapping_trace.ai_proposal.verdict?.evidence_text ??
                    "None"}
                </dd>
                <dt>AI summary</dt>
                <dd>{stepData.item.mapping_trace.ai_proposal.ai_reason ?? "Not generated"}</dd>
              </dl>
            ) : (
              <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
                Deterministic rules resolved {stepData.item.request_id} to{" "}
                <span className="mono tone-code">{stepData.item.resolved_tag ?? "review"}</span> without calling AI.
              </p>
            )}
          </section>
        </div>
      )}

      {/* 3-mode comparison summary */}
      <section className="surface-panel" style={{ marginBottom: "1rem" }}>
        <h2 className="panel-heading">Three-mode pipeline comparison (read-only)</h2>
        {loadingCompare || !codeOnly || !codeThenAi || !aiAll ? (
          <p className="tone-muted" style={{ margin: 0 }}>
            Evaluating 200 work requests across all three modes...
          </p>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Mode</th>
                  <th className="num">Auto-accepted</th>
                  <th className="num">Correct</th>
                  <th className="num">Wrong</th>
                  <th className="num">Review queue</th>
                  <th className="num">Abstained</th>
                  <th className="num">Candidate recall</th>
                  <th className="num">AI calls</th>
                </tr>
              </thead>
              <tbody>
                {[
                  { label: "Code only", data: codeOnly.totals, tone: "tone-code" },
                  { label: "Code then AI", data: codeThenAi.totals, tone: "tone-ok" },
                  { label: "AI on everything", data: aiAll.totals, tone: "tone-ai" },
                ].map((row) => (
                  <tr key={row.label}>
                    <td className={row.tone} style={{ fontWeight: 600 }}>
                      {row.label}
                    </td>
                    <td className="num mono">{row.data.auto_accepted}</td>
                    <td className="num mono tone-ok">{row.data.correct}</td>
                    <td className={`num mono ${row.data.wrong > 0 ? "tone-danger" : ""}`}>{row.data.wrong}</td>
                    <td className="num mono">{row.data.sent_to_review}</td>
                    <td className="num mono">{row.data.abstained}</td>
                    <td className="num mono tone-ok">{(row.data.candidate_recall * 100).toFixed(1)}%</td>
                    <td className="num mono">{row.data.ai_calls}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Difficulty class breakdown */}
      {codeOnly && codeThenAi && aiAll && (
        <section className="surface-panel">
          <h2 className="panel-heading">Breakdown across difficulty classes</h2>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Difficulty class</th>
                  <th className="num">Requests</th>
                  <th className="num">Code only correct</th>
                  <th className="num">Code then AI correct</th>
                  <th className="num">AI on everything correct</th>
                  <th className="num">Candidate recall</th>
                </tr>
              </thead>
              <tbody>
                {classes.map((cls) => {
                  const c1 = codeOnly.by_class.find((r) => r.difficulty_class === cls);
                  const c2 = codeThenAi.by_class.find((r) => r.difficulty_class === cls);
                  const c3 = aiAll.by_class.find((r) => r.difficulty_class === cls);
                  return (
                    <tr key={cls}>
                      <td>{cls}</td>
                      <td className="num mono">{c2?.count ?? 0}</td>
                      <td className="num mono">{c1?.correct ?? 0}</td>
                      <td className="num mono tone-ok">{c2?.correct ?? 0}</td>
                      <td className="num mono">{c3?.correct ?? 0}</td>
                      <td className="num mono">{((c2?.candidate_recall ?? 1) * 100).toFixed(1)}%</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <SideQuestionsPanel exerciseId={exerciseId} />
    </div>
  );
};
