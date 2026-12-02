import React from "react";
import type { TwinView } from "../types";

interface TwinGuideModalProps {
  onClose: () => void;
  onJumpView: (v: TwinView) => void;
}

export const TwinGuideModal: React.FC<TwinGuideModalProps> = ({ onClose, onJumpView }) => {
  const sections: { step: string; title: string; owner: string; detail: string; view?: TwinView; cta?: string }[] = [
    {
      step: "1",
      title: "See turnaround scope as a map, not a spreadsheet",
      owner: "Discipline Planner / TAR Manager",
      detail:
        "Start on Plot plan or P&ID to see all 200 IMPACT Web work requests placed on Unit 5A equipment and isolation envelopes (ENV-510-01 to ENV-510-06). Click any asset to inspect active jobs and jump to its P&ID or Graph.",
      view: "plot",
      cta: "Open Plot plan",
    },
    {
      step: "2",
      title: "Prove how Free Text resolves to Tag and Physical Location",
      owner: "Discipline Planner + AI Decision Model",
      detail:
        "Open Matching lab to walk through the side-by-side Deterministic vs AI Decision featured pair, inspect full audit trails in Trace, and confirm uncertain AI proposals in Review to pass the 95% readiness gate.",
      view: "lab",
      cta: "Open Matching lab",
    },
    {
      step: "3",
      title: "Eliminate double-counted setups, duplicates, and test cut lines",
      owner: "Planner / TAR Manager / DRB",
      detail:
        "Open Clusters & cut line to inspect duplicate pairs across discipline teams, bundle shared scaffolding/isolation/access once per cluster, slide the budget target, and save cut-line options for DRB review.",
      view: "clusters",
      cta: "Open Clusters & cut line",
    },
    {
      step: "4",
      title: "Monitor frozen baseline readiness and post-freeze growth",
      owner: "TAR Manager / Planner",
      detail:
        "Once frozen in IMPACT Web, open Baseline & KPIs to check 95% match readiness on frozen items, monitor approved vs pending scope growth, and raise demo write-through change requests directly from an asset.",
      view: "kpis",
      cta: "Open Baseline & KPIs",
    },
    {
      step: "5",
      title: "Explore relationships with Graph and natural-language Explore bar",
      owner: "Any turnaround team member",
      detail:
        "Press Cmd+K (or /) anywhere to run a plain-English query that drives the Plot Plan, P&ID, and Cut Line directly, or open Graph to traverse isolation boundaries and equipment neighborhoods locally in WebAssembly.",
      view: "graph",
      cta: "Open Graph",
    },
  ];

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Digital Twin 3.1 workflow guide">
      <div className="modal-panel" style={{ maxWidth: "780px", maxHeight: "88vh", overflowY: "auto" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "1rem", marginBottom: "0.75rem" }}>
          <div>
            <h2 className="panel-heading" style={{ marginBottom: "0.2rem" }}>
              Unit 5A Digital Twin: 3.1 Frozen Work List guide
            </h2>
            <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
              IMPACT Web owns work requests, DRB approvals, and the scope freeze. The Digital Twin reads from IMPACT Web and adds spatial, relational, matching, and cut-line context.
            </p>
          </div>
          <button type="button" className="btn-subtle" onClick={onClose}>
            Close
          </button>
        </div>

        <div className="notice ok" style={{ marginBottom: "0.75rem" }}>
          <strong>TAR Lead (Admin) tip:</strong> Switch the <strong>Acting as</strong> menu in the top bar to <strong>Admin (All actions)</strong> to demonstrate match review, cut-line saving, and write-through change requests from one login, or pick a specific role to show exact permissions.
        </div>

        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.85rem" }}>
          <a className="header-link" href="/walkthrough.html" target="_blank" rel="noreferrer">
            Open full System Walkthrough Guide
          </a>
          <a className="header-link" href="/workbook.html" target="_blank" rel="noreferrer">
            Open Day-in-the-Life Workbook
          </a>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
          {sections.map((s) => (
            <div
              key={s.step}
              className="surface-panel"
              style={{
                padding: "0.75rem 0.9rem",
                display: "flex",
                justifyContent: "space-between",
                gap: "0.9rem",
                alignItems: "flex-start",
              }}
            >
              <div>
                <div style={{ fontWeight: 600, fontSize: "var(--text-sm)", marginBottom: "0.2rem" }}>
                  Step {s.step}. {s.title}{" "}
                  <span style={{ fontWeight: 400, color: "var(--ink-muted)" }}>(Typical owner: {s.owner})</span>
                </div>
                <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>{s.detail}</p>
              </div>
              {s.view && (
                <button
                  type="button"
                  className="btn-subtle"
                  style={{ flexShrink: 0 }}
                  onClick={() => {
                    onJumpView(s.view!);
                    onClose();
                  }}
                >
                  {s.cta}
                </button>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
