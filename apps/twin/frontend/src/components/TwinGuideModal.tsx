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
      title: "Follow a request across the map",
      owner: "Planner and TAR Manager",
      detail:
        "Open Scope, Shift and Work pack on the same asset. In the starting exercise, compare the five cuts on E-5101C. Move from shift 24 to 25. Select E-5101B to see the inspection question and spare. Try an earlier evidence date.",
      view: "plot",
      cta: "Open Plot plan",
    },
    {
      step: "2",
      title: "Check an equipment match",
      owner: "Discipline Planner",
      detail:
        "Use Trace to compare the original request with the proposed equipment. In Review, confirm or correct a match. Matching lab shows the recorded evaluation. A proposal still needs your decision.",
      view: "lab",
      cta: "Open Matching lab",
    },
    {
      step: "3",
      title: "Check the effect of the cuts",
      owner: "Planner and decision board",
      detail:
        "Open Clusters & cut line. Check possible duplicates and who still needs each shared setup. Compare the hours, budget and craft limits before you save an option.",
      view: "clusters",
      cta: "Open Clusters & cut line",
    },
    {
      step: "4",
      title: "Track approved growth",
      owner: "TAR Manager and Planner",
      detail:
        "Freeze the list in IMPACT Web. Check the 95% match gate in Baseline & KPIs. A planner can propose a late change. Only manager approval changes the recorded growth.",
      view: "kpis",
      cta: "Open Baseline & KPIs",
    },
    {
      step: "5",
      title: "Follow the evidence",
      owner: "Any team member",
      detail:
        "Press Cmd+K or / to find equipment. Open Graph to follow equipment and isolation links, or inspect the source drawings in P&ID. Check field conditions with the site team.",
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
              Unit 5A guide to the frozen work list
            </h2>
            <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
              Use the Twin to check the plan. IMPACT Web holds requests, board decisions and the frozen list.
            </p>
          </div>
          <button type="button" className="btn-subtle" onClick={onClose}>
            Close
          </button>
        </div>

        <div className="notice ok" style={{ marginBottom: "0.75rem" }}>
          <strong>Before you change the list</strong> · Agree on a rehearsal exercise in IMPACT Web.
          The demo shares the original work list with everyone in that exercise.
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
