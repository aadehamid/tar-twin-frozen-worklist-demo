import { dailyMargin } from "../operatingHistory";
import React, { useEffect, useState } from "react";
import { twinApi } from "../api";
import type { AuthMember, ChangeRequestPrefill } from "../types";

const wholeNumber = "[0-9]+";
const integerPattern = new RegExp(`^${wholeNumber}$`);

function parseEstimate(raw: string) {
  const value = Number(raw);
  return integerPattern.test(raw) && value <= 2147483647 ? value : null;
}

interface RaiseChangeRequestModalProps {
  exerciseId: string;
  month: string;
  tag: string;
  authMember: AuthMember | null;
  authMode: string;
  needsMember: boolean;
  token: string | null;
  onQuickPlannerLogin: () => Promise<void>;
  onRaised: () => Promise<void>;
  onClose: () => void;
}

export const RaiseChangeRequestModal: React.FC<RaiseChangeRequestModalProps> = ({
  exerciseId,
  month,
  tag,
  authMember,
  authMode,
  needsMember,
  token,
  onQuickPlannerLogin,
  onRaised,
  onClose,
}) => {
  const [prefill, setPrefill] = useState<ChangeRequestPrefill | null>(null);
  const [title, setTitle] = useState("");
  const equipmentText = prefill?.prefilled_equipment_text ?? "";
  const [hoursDelta, setHoursDelta] = useState("");
  const [costDeltaUsd, setCostDeltaUsd] = useState("");
  const [impactDays, setImpactDays] = useState("");
  const [mandatory, setMandatory] = useState(false);
  const [reason, setReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [copied, setCopied] = useState<boolean | null>(null);

  useEffect(() => {
    if (needsMember) return;
    let cancelled = false;
    setLoading(true);
    setPrefill(null);
    setError(null);
    twinApi
      .changeRequestPrefill(tag, exerciseId, month)
      .then((res) => {
        if (cancelled) return;
        setPrefill(res);
        setTitle(res.prefilled_title);
        setHoursDelta(String(res.default_hours_delta ?? ""));
        setCostDeltaUsd(String(res.default_cost_delta_usd ?? ""));
        setImpactDays("");
        setReason(res.prefilled_reason);
        setLoading(false);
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
  }, [tag, exerciseId, month, needsMember]);

  const effRole = authMember?.effective_role ?? authMember?.role;
  const isPlanner = effRole === "planner" || effRole === "admin_all";
  const writeThroughOn = prefill?.twin_write_through ?? false;

  const impactWeb = `/impactweb/?exercise=${encodeURIComponent(exerciseId)}`;
  const hours = parseEstimate(hoursDelta);
  const cost = parseEstimate(costDeltaUsd);
  const days = impactDays === "" ? null : Number(impactDays);
  const fields = { title: title.trim(), equipment_text: equipmentText.trim(), reason: reason.trim() };
  const canSubmit = isPlanner && prefill?.frozen && writeThroughOn && !submitting
    && hours !== null && hours > 0 && cost !== null && days !== null && Number.isFinite(days) && days >= 0
    && fields.title.length >= 3 && fields.equipment_text.length > 0 && fields.reason.length >= 3;
  const copyableBlock = [
    `Title: ${title}`,
    `Equipment (free text): ${equipmentText}`,
    hours !== null && cost !== null
      ? `Workshop estimate · ${hours} h · $${cost.toLocaleString()}. Verify the schedule impact.`
      : "Enter labor, cost and schedule estimates in IMPACT Web.",
    reason || "Explain the reason and attach the supporting evidence.",
  ].join("\n");

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(copyableBlock);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prefill || !canSubmit) return;
    setSubmitting(true);
    setError(null);
    try {
      const cr = await twinApi.raiseFromTwin(
        {
          exercise_id: exerciseId,
          request_id: null,
          change_type: "add",
          mandatory,
          schedule_impact_days: days,
          risk_if_not_done: "Requires review by the decision board.",
          hours_delta: hours,
          cost_delta_usd: cost,
          ...fields,
          category: "Late Scope",
          driver: prefill.default_driver,
          source_group: prefill.default_source_group,
          area: prefill.area,
          evidence: `Planning links for ${tag} only. Confirm the setup and schedule. Envelopes ${prefill.shared_envelopes.join(", ") || "none"}, scaffolds ${prefill.shared_scaffolds.join(", ") || "none"}.`,
        },
        token
      );
      setCreatedId(cr.id);
      await onRaised();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label={`Raise change request for ${tag}`}>
      <div className="modal-panel" style={{ maxWidth: "600px", maxHeight: "90vh", overflowY: "auto" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", marginBottom: "0.75rem" }}>
          <h2 className="view-title" style={{ margin: 0 }}>
            Raise change request from Twin ({tag})
          </h2>
          <button type="button" className="btn-subtle" onClick={onClose}>
            Close
          </button>
        </div>

        {needsMember && <div className="notice warn">
          Sign in to load the equipment and cost evidence for this exercise.
          {authMode === "local" && (
            <button type="button" className="btn-primary" onClick={onQuickPlannerLogin}>Sign in as J. Planner</button>
          )}
        </div>}
        {!needsMember && loading && <p className="tone-muted">Loading plant context for {tag}...</p>}

        {!loading && !prefill && error && <div role="alert" className="notice err">{error}</div>}
        {prefill && !loading && (
          <>
            <div className="notice" style={{ marginBottom: "0.85rem" }}>
              <div>
                <strong>{prefill.equipment_tag}</strong> · {prefill.equipment_description} · {prefill.area}
                <br />{prefill.matched_request_count} matched requests. Confirm which jobs share setup.
              </div>
              <div>Isolation · {prefill.shared_envelopes.join(", ") || "No link"}</div>
              {prefill.shared_scaffolds.length > 0 && <div>Scaffold · {prefill.shared_scaffolds.join(", ")}</div>}
              {prefill.setup_hours_assumption != null && (
                <p className="tone-ai">
                  Workshop assumption · {prefill.setup_hours_assumption} h of setup could overlap.
                  Enter the impact in days separately. The scheduler must verify both estimates.
                </p>
              )}
              {prefill.is_critical_path && (
                <p className="tone-ai">
                  Check the critical path. The unvalidated margin estimate is
                  {" "}{dailyMargin(prefill.ppc_lp_lpo_usd_per_day)}.
                </p>
              )}
            </div>

            {prefill.one_in_one_out_offsets && prefill.one_in_one_out_offsets.length > 0 && (
              <div className="surface-panel" style={{ marginBottom: "0.85rem", padding: "0.65rem 0.8rem" }}>
                <div style={{ fontWeight: 600, fontSize: "var(--text-sm)", marginBottom: "0.35rem" }}>
                  One-In, One-Out discretionary offset candidates (to stay hours-neutral)
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: "0.3rem", fontSize: "var(--text-xs)" }}>
                  {prefill.one_in_one_out_offsets.slice(0, 3).map((off) => (
                    <div key={off.request_id} style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem" }}>
                      <span>
                        <span className="mono tone-code">{off.request_id}</span> ({off.tag}): {off.title}{" "}
                        <span className="tone-muted">({off.rationale})</span>
                      </span>
                      <span className="mono tone-ok" style={{ whiteSpace: "nowrap" }}>
                        -{off.estimate_hours} h
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {!writeThroughOn ? (
              <div>
                <div className="notice warn" role="status">
                  Write-through is off for this exercise. IMPACT Web refuses delegated raises in read-only mode. Copy the prefilled text below and enter it directly in IMPACT Web.
                </div>
                <label style={{ display: "flex", flexDirection: "column", gap: "0.35rem", fontSize: "var(--text-sm)" }}>
                  Prefilled change request text for IMPACT Web
                  <textarea
                    readOnly
                    rows={6}
                    value={copyableBlock}
                    style={{
                      width: "100%",
                      background: "var(--bg-inset)",
                      border: "1px solid var(--border-strong)",
                      borderRadius: "var(--radius-sm)",
                      padding: "0.6rem",
                      fontFamily: "var(--font-mono)",
                    }}
                  />
                </label>
                <div style={{ display: "flex", gap: "0.5rem", justifyContent: "flex-end", marginTop: "0.8rem" }}>
                  {copied === false && <span role="alert">Select and copy the text above.</span>}
                  <button type="button" className="btn-primary" onClick={handleCopy}>
                    {copied ? "Copied text" : "Copy prefilled text"}
                  </button>
                  <a className="header-link" href={impactWeb}>
                    Open IMPACT Web
                  </a>
                </div>
              </div>
            ) : createdId ? (
              <div>
                <div className="notice ok" role="status">
                  Pending change request <strong className="mono">{createdId}</strong> raised in IMPACT Web by{" "}
                  <strong>{authMember?.full_name ?? "J. Planner"}</strong> (<span className="mono">raised_via = twin</span>).
                  Approve it in IMPACT Web DRB and click Sync now to update scope growth.
                </div>
                <div style={{ display: "flex", gap: "0.5rem", justifyContent: "flex-end" }}>
                  <a className="header-link" href={impactWeb}>
                    Open IMPACT Web
                  </a>
                  <button type="button" className="btn-primary" onClick={onClose}>
                    Done
                  </button>
                </div>
              </div>
            ) : (
              <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
                {!prefill.frozen && (
                  <div className="notice warn">
                    Exercise {exerciseId} is not frozen yet. IMPACT Web only accepts change requests after freeze.
                  </div>
                )}

                {!isPlanner && (
                  <div className="notice warn" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                    <span>Delegated twin change requests require the planner role (J. Planner).</span>
                    {authMode === "local" && (
                      <button type="button" className="btn-primary" onClick={onQuickPlannerLogin}>
                        Sign in as J. Planner
                      </button>
                    )}
                  </div>
                )}

                {error && (
                  <div className="notice err" role="alert">
                    {error}
                  </div>
                )}

                <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "var(--text-sm)" }}>
                  Change request title
                  <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} required />
                </label>

                <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "var(--text-sm)" }}>
                  Equipment text · Select another asset on the map to change it.
                  <input type="text" value={equipmentText} readOnly />
                </label>

                <div className="split-even">
                  <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "var(--text-sm)" }}>
                    Incremental hours
                    <input
                      type="text"
                      inputMode="numeric"
                      value={hoursDelta}
                      required pattern={wholeNumber}
                      onChange={(e) => setHoursDelta(e.target.value)}
                    />
                  </label>
                  <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "var(--text-sm)" }}>
                    Incremental cost (USD)
                    <input
                      type="text"
                      inputMode="numeric"
                      value={costDeltaUsd}
                      required pattern={wholeNumber}
                      onChange={(e) => setCostDeltaUsd(e.target.value)}
                    />
                  </label>
                </div>

                <label style={{ display: "grid", gap: "0.25rem", fontSize: "var(--text-sm)" }}>
                  Schedule impact in days
                  <input type="number" min="0" step="any" required value={impactDays}
                    onChange={(e) => setImpactDays(e.target.value)} />
                </label>
                <label style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", fontSize: "var(--text-sm)" }}>
                  <input type="checkbox" checked={mandatory} onChange={(e) => setMandatory(e.target.checked)} />
                  Mandatory driver
                </label>

                <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "var(--text-sm)" }}>
                  Reason and twin evidence (editable)
                  <textarea
                    rows={4}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                    required
                    style={{
                      width: "100%",
                      background: "var(--bg-inset)",
                      border: "1px solid var(--border-strong)",
                      borderRadius: "var(--radius-sm)",
                      padding: "0.55rem",
                    }}
                  />
                </label>

                <div style={{ display: "flex", gap: "0.5rem", justifyContent: "flex-end", marginTop: "0.35rem" }}>
                  <button type="button" className="btn-subtle" onClick={onClose}>
                    Cancel
                  </button>
                  <button type="submit" className="btn-primary" disabled={!canSubmit}>
                    {submitting ? "Submitting..." : "Submit to IMPACT Web"}
                  </button>
                </div>
              </form>
            )}
          </>
        )}
      </div>
    </div>
  );
};
