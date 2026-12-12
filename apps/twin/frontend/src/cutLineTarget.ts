import type { CutLineRunRecord } from "./types";

type RunTarget = Pick<CutLineRunRecord, "budget_mode" | "feasible" | "shortfall_usd" | "shortfall_hours">;

export function targetLabel(run: RunTarget, usd = (n: number) => `$${n.toLocaleString()}`) {
  if (run.feasible) return run.budget_mode === "hours" ? "Within hours" : "Within budget";
  return run.budget_mode === "hours"
    ? `Shortfall ${(run.shortfall_hours ?? 0).toLocaleString()} h`
    : `Shortfall ${usd(run.shortfall_usd)}`;
}
