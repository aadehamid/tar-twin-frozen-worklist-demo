import React, { useEffect, useRef } from "react";
import type { ExploreFollowUp, ExploreResponse, ExploreSuggestion } from "../types";

interface ExploreBarProps {
  query: string;
  onQueryChange: (q: string) => void;
  onSubmit: (q: string) => void;
  onAdhocAiSubmit?: (q: string) => void;
  adhocAiLabel?: string;
  adhocAiTitle?: string;
  adhocLoading?: boolean;
  loading: boolean;
  hasSuggestions: boolean;
  startersOpen: boolean;
  onToggleStarters: () => void;
  onCloseStarters: () => void;
  hasResult: boolean;
  onClear: () => void;
}

export const ExploreBar: React.FC<ExploreBarProps> = ({
  query,
  onQueryChange,
  onSubmit,
  onAdhocAiSubmit,
  adhocAiLabel = "Ask AI (Ad-Hoc Cypher)",
  adhocAiTitle = "Translate broader English questions into a read-only Cypher query and execute locally in the browser Relate WASM graph",
  adhocLoading = false,
  loading,
  hasSuggestions,
  startersOpen,
  onToggleStarters,
  onCloseStarters,
  hasResult,
  onClear,
}) => {
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        inputRef.current?.focus();
        inputRef.current?.select();
      } else if (
        e.key === "/" &&
        document.activeElement?.tagName !== "INPUT" &&
        document.activeElement?.tagName !== "TEXTAREA" &&
        document.activeElement?.tagName !== "SELECT"
      ) {
        e.preventDefault();
        inputRef.current?.focus();
      } else if (e.key === "Escape") {
        onCloseStarters();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [onCloseStarters]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = query.trim();
    if (trimmed.length >= 2) {
      onCloseStarters();
      onSubmit(trimmed);
    }
  };

  return (
    <section className="explore-bar" aria-label="Unit 5A natural language explorer">
      <form className="explore-form" onSubmit={handleSubmit}>
        <div className="explore-input-wrap">
          <input
            ref={inputRef}
            type="text"
            className="explore-input"
            aria-label="Explore Unit 5A in plain English"
            placeholder="Find equipment or ask about scope"
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
          />
          <span className="explore-shortcut" aria-hidden="true">
            Cmd+K
          </span>
        </div>
        <button type="submit" className="btn-primary" disabled={loading || query.trim().length < 2}>
          {loading ? "Exploring..." : "Explore"}
        </button>
        {onAdhocAiSubmit && (
          <button
            type="button"
            className="btn-subtle"
            disabled={adhocLoading || query.trim().length < 3}
            onClick={() => {
              onCloseStarters();
              onAdhocAiSubmit(query.trim());
            }}
            aria-label={adhocAiLabel}
            title={adhocAiTitle}
          >
            {adhocLoading ? "Generating Cypher..." : "Ask AI"}
          </button>
        )}
        {hasSuggestions && (
          <button
            type="button"
            className={`btn-subtle ${startersOpen ? "is-active-toggle" : ""}`}
            aria-expanded={startersOpen}
            onClick={onToggleStarters}
          >
            Prompts
          </button>
        )}
        {hasResult && (
          <button type="button" className="btn-subtle" onClick={onClear}>
            Clear
          </button>
        )}
      </form>
    </section>
  );
};

interface ExploreDrawerProps {
  suggestions: ExploreSuggestion[];
  startersOpen: boolean;
  onCloseStarters: () => void;
  onPickSuggestion: (q: string) => void;
  result: ExploreResponse | null;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  error: string | null;
  onClear: () => void;
  onFollowUp: (fu: ExploreFollowUp) => void;
  onSelectRow: (row: Record<string, unknown>) => void;
}

export const ExploreDrawer: React.FC<ExploreDrawerProps> = ({
  suggestions,
  startersOpen,
  onCloseStarters,
  onPickSuggestion,
  result,
  collapsed,
  onToggleCollapsed,
  error,
  onClear,
  onFollowUp,
  onSelectRow,
}) => {
  if (!startersOpen && !error && !result) {
    return null;
  }

  return (
    <div className="explore-drawer-slot">
      {startersOpen && suggestions.length > 0 && (
        <div className="explore-starters-tray" role="group" aria-label="Quick planning explorations">
          <div className="explore-starters-head">
            <span className="explore-starter-label">Quick queries</span>
            <button type="button" className="btn-subtle explore-tray-close" onClick={onCloseStarters}>
              Close
            </button>
          </div>
          <div className="explore-starters-list">
            {suggestions.map((s) => (
              <button
                key={s.label}
                type="button"
                className="explore-starter-btn"
                onClick={() => {
                  onCloseStarters();
                  onPickSuggestion(s.query);
                }}
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {error && (
        <div className="notice err" role="alert">
          {error}
        </div>
      )}

      {result && (
        <div className="explore-panel" role="region" aria-label="Explore query results">
          <div className="explore-panel-head">
            <div>
              <p className="explore-headline">{result.headline}</p>
              {result.recommended_action && (
                <p style={{ margin: "0.3rem 0 0", fontSize: "var(--text-sm)", color: "var(--accent-ok, #34d399)" }}>
                  {result.recommended_action}
                </p>
              )}
              {result.access_note && (
                <div className="notice" style={{ marginTop: "0.45rem", marginBottom: 0, fontSize: "var(--text-xs)" }}>
                  {result.access_note}
                </div>
              )}
              {!collapsed && (
                <div className="explore-meta">
                  Named query <span className="mono tone-code">{result.cypher_name}</span> via{" "}
                  {result.routed_by === "decider" ? "AI decision model + read-only template" : "deterministic planner rule"}
                </div>
              )}
            </div>
            <div style={{ display: "flex", gap: "0.4rem", flexShrink: 0 }}>
              <button type="button" className="btn-subtle" onClick={onToggleCollapsed}>
                {collapsed ? "Show details" : "Minimize"}
              </button>
              <button type="button" className="btn-subtle" onClick={onClear} aria-label="Dismiss explore result">
                Dismiss
              </button>
            </div>
          </div>

          {!collapsed && (
            <>
              <pre className="explore-cypher">{result.cypher_query}</pre>

              {result.rows.length > 0 && (
                <div className="explore-rows">
                  {result.rows.slice(0, 12).map((row, idx) => {
                    const rowId = String(row.id ?? row.equipment_tag ?? idx);
                    const primaryTitle = String(
                      row.title ?? row.name ?? row.reason ?? (Array.isArray(row.request_ids) ? row.request_ids.join(", ") : "")
                    );
                    const meta =
                      row.kind === "equipment"
                        ? `${String(row.area ?? "")} · ${String(row.jobs ?? 0)} jobs`
                        : row.kind === "duplicate"
                          ? `${String(row.equipment_tag ?? "")} · ${String(row.overlap_hours ?? 0)} overlap hrs`
                          : row.kind === "cluster"
                            ? `${String(row.type ?? "")} · ${String(row.job_count ?? 0)} jobs · $${Number(row.shared_cost_usd ?? 0).toLocaleString()}`
                            : row.kind === "work_request"
                              ? `${String(row.equipment_tag ?? "")} · RIPT ${String(row.ript_score ?? "")} · ${String(row.estimate_hours ?? 0)} hrs`
                              : `${String(row.proposed_tag ?? "")} · ${String(row.equipment_text ?? "")}`;
                    return (
                      <button
                        key={`${rowId}-${idx}`}
                        type="button"
                        className="explore-row-btn"
                        onClick={() => onSelectRow(row)}
                      >
                        <span className="explore-row-id">{rowId}</span>
                        <span className="explore-row-desc">{primaryTitle || meta}</span>
                        <span className="explore-row-desc" style={{ color: "var(--ink-muted)" }}>
                          {meta}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              {result.follow_ups.length > 0 && (
                <div className="explore-followups">
                  {result.follow_ups.map((fu) => (
                    <button
                      key={fu.label}
                      type="button"
                      className="btn-subtle"
                      onClick={() => onFollowUp(fu)}
                    >
                      {fu.label}
                    </button>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
};
