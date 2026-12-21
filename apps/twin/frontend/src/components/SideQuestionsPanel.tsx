import React, { useEffect, useMemo, useState } from "react";
import { twinApi } from "../api";
import { formatAccuracyDelta, formatBrierDelta } from "../classification";
import type {
  SideQuestionsBreakdownItem,
  SideQuestionsEvalResponse,
  SideQuestionsSummaryResponse,
  SideQuestionsTaskSummary,
  SideQuestionsTestTrace,
} from "../types";

interface SideQuestionsPanelProps {
  exerciseId: string;
}

type TaskId = "match_gate" | "duplicate_pair" | "fit_to_frame_online";

const TASK_TABS: { id: TaskId; label: string }[] = [
  { id: "match_gate", label: "Match abstain gate" },
  { id: "duplicate_pair", label: "Duplicate screening" },
  { id: "fit_to_frame_online", label: "Fit-to-Frame online" },
];

function pct(v: number): string {
  return `${(v * 100).toFixed(1)}%`;
}

export const SideQuestionsPanel: React.FC<SideQuestionsPanelProps> = ({ exerciseId }) => {
  const [summary, setSummary] = useState<SideQuestionsSummaryResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTask, setActiveTask] = useState<TaskId>("match_gate");
  const [onlyFlipped, setOnlyFlipped] = useState<boolean>(false);
  const [selectedExampleId, setSelectedExampleId] = useState<string>("");

  // Interactive custom evaluator state
  const [customState, setCustomState] = useState<string>("");
  const [useLiveAi, setUseLiveAi] = useState<boolean>(true);
  const [evalBusy, setEvalBusy] = useState<boolean>(false);
  const [evalResult, setEvalResult] = useState<SideQuestionsEvalResponse | null>(null);
  const [evalError, setEvalError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    twinApi
      .sideQuestionsSummary(exerciseId)
      .then((res) => {
        if (!cancelled) {
          setSummary(res);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [exerciseId]);

  const task: SideQuestionsTaskSummary | null = summary?.tasks?.[activeTask] ?? null;

  const visibleExamples: SideQuestionsTestTrace[] = useMemo(() => {
    if (!task) return [];
    const list = task.test_examples ?? [];
    if (onlyFlipped) {
      const flipped = list.filter((e) => e.flipped_to_correct);
      return flipped.length > 0 ? flipped : list;
    }
    return list;
  }, [task, onlyFlipped]);

  useEffect(() => {
    if (!task) return;
    const first = task.test_examples[0];
    if (first) {
      setSelectedExampleId(first.id);
      setCustomState(first.state);
      setEvalResult(null);
      setEvalError(null);
    }
    setOnlyFlipped(false);
  }, [activeTask, task]);

  const selectedTrace = useMemo(() => {
    if (!task) return null;
    return task.test_examples.find((e) => e.id === selectedExampleId) ?? task.test_examples[0] ?? null;
  }, [task, selectedExampleId]);

  const canRunLive = Boolean(summary?.live_ai_configured && summary?.exercise_allow_external_ai);

  async function handleRunCustom(e: React.FormEvent) {
    e.preventDefault();
    if (!customState.trim()) return;
    setEvalBusy(true);
    setEvalError(null);
    try {
      const res = await twinApi.evaluateSideQuestions({
        exercise_id: exerciseId,
        task_id: activeTask,
        state: customState.trim(),
        example_id: selectedTrace && customState.trim() === selectedTrace.state ? selectedTrace.id : null,
        use_live_ai: canRunLive && useLiveAi,
      });
      setEvalResult(res);
    } catch (err) {
      setEvalError(err instanceof Error ? err.message : String(err));
    } finally {
      setEvalBusy(false);
    }
  }

  if (loading) {
    return (
      <section className="surface-panel" style={{ marginTop: "1rem" }}>
        <h2 className="panel-heading">SideQuestions triage studio</h2>
        <p className="tone-muted" style={{ margin: 0 }}>
          Loading held-out SideQuestions benchmark...
        </p>
      </section>
    );
  }

  if (error || !summary?.available || !task) {
    return (
      <section className="surface-panel" style={{ marginTop: "1rem" }}>
        <h2 className="panel-heading">SideQuestions triage studio</h2>
        <p className="tone-muted" style={{ margin: 0 }}>
          {error ?? "SideQuestions benchmark artifact not present in scenario directory."}
        </p>
      </section>
    );
  }

  const direct = task.test_metrics.direct;
  const sq = task.test_metrics.side_questions;
  const accDeltaLabel = formatAccuracyDelta(sq.accuracy, direct.accuracy);
  const brierDeltaLabel = formatBrierDelta(direct.brier_score, sq.brier_score);
  const totalTrain = Object.values(summary.benchmark_counts ?? {}).reduce((acc, c) => acc + (c.train ?? 0), 0);
  const totalVal = Object.values(summary.benchmark_counts ?? {}).reduce((acc, c) => acc + (c.val ?? 0), 0);
  const totalTest = Object.values(summary.benchmark_counts ?? {}).reduce((acc, c) => acc + (c.test ?? 0), 0);

  const activeBreakdown: SideQuestionsBreakdownItem[] = evalResult?.breakdown ?? selectedTrace?.breakdown ?? [];

  return (
    <section className="surface-panel sq-studio" style={{ marginTop: "1rem" }} aria-label="SideQuestions triage studio">
      <div className="sq-studio-head">
        <div>
          <h2 className="panel-heading" style={{ marginBottom: "0.2rem" }}>
            SideQuestions triage studio
          </h2>
          <p className="view-subtitle" style={{ margin: 0 }}>
            Double-checks risky triage calls by asking the AI a short yes/no checklist in one request. Fit on {totalTrain}, tuned on {totalVal}, and tested on {totalTest} held-out Unit 5A cases.
          </p>
        </div>

        <div className="segmented" role="radiogroup" aria-label="SideQuestions benchmark task">
          {TASK_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="radio"
              aria-checked={activeTask === tab.id}
              className={activeTask === tab.id ? "active" : ""}
              onClick={() => setActiveTask(tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      <p style={{ margin: "0.65rem 0 0.9rem", fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
        {task.description}
      </p>

      {/* Held-out test KPI strip */}
      <div className="sq-kpi-grid">
        <div className="sq-kpi-card">
          <div className="sq-kpi-label">Held-out test accuracy (n={sq.count})</div>
          <div className="sq-kpi-value mono">
            <span className="tone-ok">{pct(sq.accuracy)}</span>
            <span className="sq-kpi-vs">vs {pct(direct.accuracy)} direct</span>
          </div>
          <div className="sq-kpi-sub">
            {accDeltaLabel} · {task.test_metrics.flips_to_correct} fixed / {task.test_metrics.flips_to_wrong} regressed
          </div>
        </div>

        <div className="sq-kpi-card">
          <div className="sq-kpi-label">Held-out F1 score</div>
          <div className="sq-kpi-value mono">
            <span className="tone-code">{sq.f1.toFixed(3)}</span>
            <span className="sq-kpi-vs">vs {direct.f1.toFixed(3)} direct</span>
          </div>
          <div className="sq-kpi-sub">
            Precision {pct(sq.precision)} · Recall {pct(sq.recall)}
          </div>
        </div>

        <div className="sq-kpi-card">
          <div className="sq-kpi-label">Probability calibration (Brier)</div>
          <div className="sq-kpi-value mono">
            <span className="tone-ok">{sq.brier_score.toFixed(3)}</span>
            <span className="sq-kpi-vs">vs {direct.brier_score.toFixed(3)} direct</span>
          </div>
          <div className="sq-kpi-sub">
            Lower is better ({brierDeltaLabel})
          </div>
        </div>

        <div className="sq-kpi-card">
          <div className="sq-kpi-label">Training batch time including throttling</div>
          <div className="sq-kpi-value mono">
            <span className="tone-ai">{task.avg_batched_latency_ms} ms</span>
            <span className="sq-kpi-vs">1 call · {task.questions_per_single_call} Qs</span>
          </div>
          <div className="sq-kpi-sub">
            Threshold {task.combiner.threshold.toFixed(2)} · L2={task.combiner.l2}
          </div>
        </div>
      </div>

      {/* Learned side questions table */}
      <div className="sq-section-grid">
        <div className="sq-subpanel">
          <div className="sq-subhead">
            <span>Learned side questions &amp; combiner weights</span>
            <span className="mono tone-muted">bias {task.combiner.bias >= 0 ? "+" : ""}{task.combiner.bias.toFixed(2)}</span>
          </div>
          <div className="sq-weights-list">
            {task.combiner.feature_ids.map((fid, idx) => {
              const weight = task.combiner.weights[idx] ?? 0;
              const sqMeta =
                fid === "base"
                  ? { short_label: task.base_question.short_label, instructions: task.base_question.instructions }
                  : task.selected_side_questions.find((q) => q.id === fid);
              return (
                <div key={fid} className="sq-weight-row">
                  <div>
                    <div className="sq-weight-title">{sqMeta?.short_label ?? fid}</div>
                    <div className="sq-weight-desc">{sqMeta?.instructions ?? ""}</div>
                  </div>
                  <span className={`mono sq-weight-pill ${weight >= 0 ? "is-pos" : "is-neg"}`}>
                    {weight >= 0 ? `+${weight.toFixed(2)}` : weight.toFixed(2)}
                  </span>
                </div>
              );
            })}
          </div>
        </div>

        {/* Held-out test case explorer */}
        <div className="sq-subpanel">
          <div className="sq-subhead">
            <span>Held-out test cases ({visibleExamples.length})</span>
            {task.test_metrics.flips_to_correct > 0 && (
              <button
                type="button"
                className={`btn-subtle ${onlyFlipped ? "is-active-toggle" : ""}`}
                onClick={() => setOnlyFlipped((v) => !v)}
                style={{ padding: "0.2rem 0.55rem", fontSize: "var(--text-xs)" }}
              >
                {onlyFlipped ? "Show all 40" : `Fixed by SideQuestions (${task.test_metrics.flips_to_correct})`}
              </button>
            )}
          </div>
          <div className="sq-case-list">
            {visibleExamples.map((ex) => {
              const active = selectedTrace?.id === ex.id;
              return (
                <button
                  key={ex.id}
                  type="button"
                  className={`sq-case-btn ${active ? "is-active" : ""}`}
                  onClick={() => {
                    setSelectedExampleId(ex.id);
                    setCustomState(ex.state);
                    setEvalResult(null);
                    setEvalError(null);
                  }}
                >
                  <span className="mono sq-case-id">{ex.id}</span>
                  <span className="sq-case-title">{ex.title}</span>
                  {ex.flipped_to_correct ? (
                    <span className="sq-tag-fixed">Fixed</span>
                  ) : ex.side_questions_correct ? (
                    <span className="sq-tag-ok">Correct</span>
                  ) : (
                    <span className="sq-tag-err">Miss</span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Interactive inspector + live evaluator */}
      <div className="sq-inspector-grid">
        <form className="sq-subpanel" onSubmit={handleRunCustom}>
          <div className="sq-subhead">
            <span>Inspect or test custom Unit 5A text</span>
            <span className="mono tone-muted">
              {selectedTrace ? `${selectedTrace.id} · ${selectedTrace.category}` : activeTask}
            </span>
          </div>
          <textarea
            aria-label="SideQuestions test input"
            rows={5}
            value={customState}
            onChange={(e) => setCustomState(e.target.value)}
            style={{ width: "100%", fontFamily: "var(--font-mono)", fontSize: "var(--text-xs)", lineHeight: 1.5 }}
          />
          <div className="sq-eval-controls">
            <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
              <input
                type="checkbox"
                checked={canRunLive && useLiveAi}
                disabled={!canRunLive}
                onChange={(e) => setUseLiveAi(e.target.checked)}
              />
              {canRunLive
                ? "Run live via AI decision endpoint (single batched call)"
                : "Offline mode (enable external AI in IMPACT Web TAR Controls for live calls)"}
            </label>
            <button type="submit" className="btn-primary" disabled={evalBusy || customState.trim().length < 5}>
              {evalBusy ? "Evaluating..." : "Evaluate with SideQuestions"}
            </button>
          </div>
          {evalError && (
            <div className="notice err" role="alert" style={{ marginTop: "0.6rem" }}>
              {evalError}
            </div>
          )}
          {evalResult?.access_note && (
            <div className="notice" style={{ marginTop: "0.6rem", marginBottom: 0, fontSize: "var(--text-xs)" }}>
              {evalResult.access_note}
            </div>
          )}
        </form>

        <div className="sq-subpanel">
          <div className="sq-subhead">
            <span>Per-question binary evidence breakdown</span>
            <span className="mono tone-muted">
              {evalResult
                ? `${evalResult.source}${evalResult.latency_ms > 0 ? ` · ${evalResult.latency_ms}ms` : ""}`
                : "Recorded held-out test trace"}
            </span>
          </div>

          {(evalResult || selectedTrace) && (
            <div className="sq-verdict-row">
              <div>
                <div className="sq-verdict-k">Direct single question</div>
                <div className="mono sq-verdict-v">
                  {evalResult
                    ? `${evalResult.direct_label} (${pct(evalResult.direct_prob)})`
                    : `${(selectedTrace!.direct_prob >= 0.5 ? task.positive_label : task.negative_label)} (${pct(selectedTrace!.direct_prob)})`}
                </div>
              </div>
              <div>
                <div className="sq-verdict-k">SideQuestions + combiner</div>
                <div className="mono sq-verdict-v tone-ok">
                  {evalResult
                    ? `${evalResult.side_questions_label} (${pct(evalResult.side_questions_prob)})`
                    : `${(selectedTrace!.side_questions_prob >= task.combiner.threshold ? task.positive_label : task.negative_label)} (${pct(selectedTrace!.side_questions_prob)})`}
                </div>
              </div>
              {selectedTrace && !evalResult && (
                <div>
                  <div className="sq-verdict-k">Ground truth</div>
                  <div className="mono sq-verdict-v tone-code">
                    {selectedTrace.label === 1 ? task.positive_label : task.negative_label}
                  </div>
                </div>
              )}
            </div>
          )}

          <div className="sq-breakdown-list">
            {activeBreakdown.map((item) => {
              const barPct = Math.round(item.yes_prob * 100);
              return (
                <div key={item.id} className="sq-breakdown-row">
                  <div className="sq-breakdown-top">
                    <span className="sq-breakdown-name">{item.short_label}</span>
                    <span className="mono sq-breakdown-nums">
                      P(yes) {pct(item.yes_prob)} · contrib {item.contribution >= 0 ? "+" : ""}
                      {item.contribution.toFixed(2)}
                    </span>
                  </div>
                  <div className="sq-bar-track">
                    <div
                      className={`sq-bar-fill ${item.contribution >= 0 ? "is-pos" : "is-neg"}`}
                      style={{ width: `${Math.max(2, barPct)}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </section>
  );
};
