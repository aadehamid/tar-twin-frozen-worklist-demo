import React, { useEffect } from "react";

interface WorkflowGuideModalProps {
  onClose: () => void;
  onJumpTab?: (tab: "dashboard" | "work-requests" | "review-queue" | "change-requests" | "facilitator") => void;
  twinUrl?: string;
}

export const WorkflowGuideModal: React.FC<WorkflowGuideModalProps> = ({
  onClose,
  onJumpTab,
  twinUrl = "/twin/",
}) => {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const steps = [
    {
      num: "1",
      title: "Capture discipline scope in IMPACT Web",
      owner: "Discipline Teams / Planners",
      detail:
        "Six discipline groups (Fixed Equipment, Rotating, Inspection, Operations, Projects, Instrumentation) enter turnaround work requests into IMPACT Web. Equipment references stay free text, just as in production.",
      cta: onJumpTab
        ? {
            label: "Open Work requests",
            action: () => {
              onJumpTab("work-requests");
              onClose();
            },
          }
        : null,
    },
    {
      num: "2",
      title: "Resolve free text to Unit 5A tags and physical location",
      owner: "Discipline Planner + AI Decision Model",
      detail:
        "Open the Digital Twin to see how deterministic rules resolve clean tags instantly while the AI decision model proposes matches for messy descriptions. Confirm uncertain matches in Review to cross the 95% baseline readiness gate.",
      cta: { label: "Open Twin Review & Trace", href: twinUrl },
    },
    {
      num: "3",
      title: "Find duplicates, bundle shared setups, and model the cut line",
      owner: "Planner / TAR Manager / DRB",
      detail:
        "In Twin Clusters & cut line, inspect duplicate work pairs across discipline teams, bundle shared scaffolding, isolation, and crane access so setup costs are counted once, and test budget cut lines before DRB.",
      cta: { label: "Open Twin Clusters & cut line", href: twinUrl },
    },
    {
      num: "4",
      title: "Challenge, approve at DRB, and Freeze the Work List",
      owner: "TAR Manager / DRB",
      detail:
        "In IMPACT Web Review queue, record Fit-to-Frame, Challenge, and final DRB decisions (or click Simulate DRB accept all for a fast walkthrough), then click Freeze work list to lock the immutable baseline snapshot.",
      cta: onJumpTab
        ? {
            label: "Open Review queue",
            action: () => {
              onJumpTab("review-queue");
              onClose();
            },
          }
        : null,
    },
    {
      num: "5",
      title: "Govern late scope growth against the frozen baseline",
      owner: "Planner raises / TAR Manager approves",
      detail:
        "After freeze, direct edits close. Any late discovery (such as UT piping thinning) enters through Change requests in IMPACT Web or via demo write-through from the Twin, and Baseline & KPIs tracks net growth against the locked baseline.",
      cta: onJumpTab
        ? {
            label: "Open Change requests",
            action: () => {
              onJumpTab("change-requests");
              onClose();
            },
          }
        : null,
    },
  ];

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="3.1 Frozen Work List workflow guide"
      onClick={onClose}
    >
      <div className="panel guide-modal" onClick={(e) => e.stopPropagation()}>
        <div className="panel-header">
          <div>
            <h2 className="panel-title">3.1 Frozen Work List workflow guide</h2>
            <p className="panel-subtitle">
              How IMPACT Web (system of record) and the Unit 5A Digital Twin work together from initial scope intake to frozen baseline and late-change governance.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose}>
            Close
          </button>
        </div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="feedback-bar success" style={{ margin: 0 }}>
            <span>
              <strong>TAR Lead (Admin) tip:</strong> Use the <strong>Acting as</strong> menu in the top bar to demonstrate every step in <strong>Admin (All actions)</strong> or preview exact role permissions (TAR Manager, Planner, Fixed Equipment Lead, DRB, Viewer). To clear and restart a scenario cleanly, open <strong>TAR Controls</strong> and click <strong>Reset / Clear scenario</strong>.
            </span>
          </div>
          <div className="action-row">
            <a className="btn btn-sm" href="/walkthrough.html" target="_blank" rel="noreferrer">
              Open full System Walkthrough Guide
            </a>
            <a className="btn btn-sm" href="/workbook.html" target="_blank" rel="noreferrer">
              Open Day-in-the-Life Workbook
            </a>
          </div>
          {steps.map((s) => (
            <div key={s.num} className="guide-step-card">
              <div>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>
                  Step {s.num}. {s.title}{" "}
                  <span className="field-hint" style={{ fontWeight: 500 }}>
                    (Typical owner: {s.owner})
                  </span>
                </div>
                <p style={{ margin: 0, fontSize: 13, color: "var(--ink-secondary)" }}>{s.detail}</p>
              </div>
              {s.cta &&
                ("action" in s.cta && s.cta.action ? (
                  <button type="button" className="btn btn-sm" style={{ flexShrink: 0 }} onClick={s.cta.action}>
                    {s.cta.label}
                  </button>
                ) : (
                  <a
                    className="btn btn-sm"
                    style={{ flexShrink: 0 }}
                    href={(s.cta as { href: string }).href}
                  >
                    {s.cta.label}
                  </a>
                ))}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
