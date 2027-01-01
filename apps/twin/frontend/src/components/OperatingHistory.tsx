import type { ValuePanelData } from "../types";
import { basisLabel, operatingMonths, reading } from "../operatingHistory";

interface OperatingHistoryProps {
  valuePanel: ValuePanelData | null;
  month: string;
  setMonth: (month: string) => void;
  onOpenTrends: () => void;
  error?: string;
  retry: () => void;
}

export function OperatingHistory({ valuePanel: panel, month, setMonth, onOpenTrends, error, retry }: OperatingHistoryProps) {
  const age = panel?.catalyst_aging;
  const diesel = panel?.products.ulsd;
  const source = panel?.bundle_version
    ? `World Model v2 · ${panel.mode === "live" ? "Authenticated" : "Pinned"} bundle ${panel.bundle_version}`
    : "No World Model v2 bundle configured";
  return (
    <section className="surface-panel operating-history" aria-labelledby="operating-history-title">
      <header>
        <div>
          <h2 className="panel-heading" id="operating-history-title">Unit 5A operating history</h2>
          {panel && <div className="metric-note">{source} · Cutoff {panel.as_of_timestamp_utc.slice(0, 10)} UTC</div>}
        </div>
        <div className="operating-actions">
          <label>Operating month
            <select value={month} onChange={(e) => setMonth(e.target.value)} className="exercise-select">
              {operatingMonths.map((m) => <option key={m}>{m}</option>)}
            </select>
          </label>
          <button type="button" className="btn-secondary" onClick={onOpenTrends}>View operating trends</button>
        </div>
      </header>
      {error ? <div role="alert">{error} <button type="button" onClick={retry}>Try again</button></div>
        : !panel ? <p role="status">Loading the operating history for {month}…</p> : (
          <div aria-live="polite">
            <dl>
              <div>
                <dt>Main reactor WABT</dt>
                <dd>{reading(age?.current_wabt_c, "°C")}</dd>
                <dd>R-5102 · TT-5202</dd>
                <dd>{age?.main_gap_reason || basisLabel(age?.value_basis)}</dd>
              </div>
              <div>
                <dt>Guard reactor WABT</dt>
                <dd>{reading(age?.guard_wabt_c, "°C")}</dd>
                <dd>R-5101 · TT-5221</dd>
                <dd>{age?.guard_gap_reason || basisLabel(age?.guard_value_basis)}</dd>
              </div>
              <div>
                <dt>Diesel sulfur</dt>
                <dd>{reading(diesel?.sulfur_ppmw, "ppmw")}</dd>
                <dd>E-5104 · AI-5102</dd>
                <dd>{diesel?.not_established_reason || basisLabel(diesel?.value_basis)}</dd>
              </div>
              <div>
                <dt>Remaining catalyst life</dt>
                <dd>{reading(age?.remaining_run_hours, "h")}</dd>
                <dd>R-5102{age?.remaining_run_hours != null ? " · Estimated" : ""}</dd>
                <dd>{age?.not_established_reason || age?.model}</dd>
              </div>
            </dl>
            {panel.status !== "not_established" && (
              <p className="metric-note">
                Main reactor end-of-run limit · {reading(age?.eor_wabt_c, "°C")} &nbsp; | &nbsp;
                Elapsed run time · {reading(age?.elapsed_run_hours, "h")} &nbsp; | &nbsp;
                Aging rate · {reading(age?.aging_rate_degc_per_1000h, "°C per 1,000 h")}
              </p>
            )}
          </div>
        )}
    </section>
  );
}
