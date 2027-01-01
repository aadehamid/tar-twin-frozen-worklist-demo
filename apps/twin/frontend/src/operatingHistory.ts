import type { ValueBasis } from "./types";

export const operatingMonths = Array.from({ length: 13 }, (_, i) => `T-${12 - i}`);

export function basisLabel(basis?: ValueBasis | null) {
  if (basis === "INHERITED_ASSUMPTION") return "Inherited assumption";
  if (basis === "DERIVED_FROM_WORLD_MODEL") return "Derived from World Model v2";
  if (basis === "WORLD_MODEL") return "World Model v2";
  return "";
}

export function reading(value: number | null | undefined, unit: string) {
  return value == null ? "Not established" : `${value.toLocaleString("en-US", { maximumFractionDigits: 6 })} ${unit}`;
}

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
export function money(value: number | null | undefined) {
  return value == null ? "Not established" : usd.format(value);
}

export function dailyMargin(value: number | null | undefined) {
  return value == null ? "Not established" : `${usd.format(value)}/day`;
}
