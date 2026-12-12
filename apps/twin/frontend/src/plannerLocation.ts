import { useCallback, useEffect, useState } from "react";
import { SHEET_VALUE_RE, TWIN_VIEWS, type PlotLayer, type ScopeItem, type TwinView } from "./types";

export type Panel = "scope" | "shift" | "pack";
export type Scenario = "hold" | "refill" | "protect" | "mandatory";
export type Preset = "bay" | "last_five";
export interface PlannerLocation {
  exercise: string;
  view: TwinView;
  panel: Panel;
  month: string;
  shift: number;
  tag: string;
  bay: boolean;
  ask: boolean;
  request: string;
  layer: PlotLayer;
  sheet: string;
  scenario: Scenario;
  preset: Preset;
  cuts: string[] | null;
}
export type Navigate = (patch: Partial<PlannerLocation>, replace?: boolean) => void;

const storageKey = "tar5a_active_exercise_id";
const validId = /^[A-Za-z0-9_.-]{1,80}$/;
const requestId = /^WR-[A-Za-z0-9-]{1,60}$/;

// The selection shortcut is only an entry point. The server verifies the issue
// and both deliveries, and the returned manifest identifies the actual shells.
export function bayCandidate(tag: string, month: string) {
  return month === "T-0" && /^E-5101[ABC]$/.test(tag);
}

function fromLocation(): PlannerLocation {
  const p = new URLSearchParams(window.location.search);
  function take(key: string, pattern: RegExp, fallback: string) {
    const raw = p.get(key);
    return raw && pattern.test(raw) ? raw : fallback;
  }
  function pick<T extends string>(key: string, options: readonly T[], fallback: T): T {
    return options.find((v) => v === p.get(key)) ?? fallback;
  }
  let stored = "";
  try { stored = window.localStorage.getItem(storageKey) || ""; } catch { /* The link works without storage. */ }
  const exercise = take("exercise", validId, validId.test(stored) ? stored : "EX-DEMO");
  const tag = take("tag", validId, "E-5101C");
  const shift = Number(p.get("shift"));
  const cuts = p.get("cuts");
  const ids = cuts ? cuts.split(",") : [];
  const request = take("request", requestId, "");
  const month = take("month", /^T-([0-9]|1[0-2])$/, "T-0");
  return {
    exercise, tag,
    view: pick("view", TWIN_VIEWS, request ? "trace" : "plot"),
    panel: pick("panel", ["scope","shift","pack"], "scope"),
    request: request || (exercise === "EX-DEMO" && !p.has("tag") ? "WR-5A-0171" : ""),
    month, ask: p.get("ask") === "1", bay: p.get("bay") === "1" && bayCandidate(tag, month),
    shift: Number.isInteger(shift) && shift >= 1 && shift <= 56 ? shift : 24,
    sheet: take("sheet", SHEET_VALUE_RE, "510-PID-002"),
    layer: pick("layer", ["match_status","clusters","cut_line","changes"], "match_status"),
    scenario: pick("scenario", ["hold","refill","protect","mandatory"], "hold"),
    preset: pick("preset", ["bay","last_five"], "bay"),
    cuts: cuts !== null && ids.length <= 5 && ids.every((id) => requestId.test(id)) ? ids : null,
  };
}

export function scopeTag(it: ScopeItem): string | null {
  return it.resolved_tag ?? (it.match_status === "needs_review" ? it.proposal?.tag ?? null : null);
}

export function usePlannerLocation() {
  const [location, setLocation] = useState(fromLocation);
  const [replaceNext, setReplaceNext] = useState(true);
  const navigate = useCallback<Navigate>((patch, replace = false) => {
    setReplaceNext(replace);
    setLocation((before) => {
      const next = { ...before, ...patch };
      if (!bayCandidate(next.tag, next.month) || next.exercise !== before.exercise) next.bay = false;
      return next;
    });
  }, []);

  useEffect(() => {
    function restore() {
      setReplaceNext(true);
      setLocation(fromLocation());
    }
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  useEffect(() => {
    try { window.localStorage.setItem(storageKey, location.exercise); } catch { /* Private browsing. */ }
    const url = new URL(window.location.href);
    for (const [name, value] of Object.entries(location)) {
      if (name === "bay" || name === "ask") {
        if (value) url.searchParams.set(name, "1");
        else url.searchParams.delete(name);
      } else if (value == null || value === "" || (name === "layer" && value === "match_status")
          || (name === "sheet" && value === "510-PID-002") || (name === "scenario" && value === "hold")
          || (name === "preset" && value === "bay")) url.searchParams.delete(name);
      else url.searchParams.set(name, String(value));
    }
    if (url.href !== window.location.href) {
      window.history[replaceNext ? "replaceState" : "pushState"]({}, "", url.href);
    }
  }, [location, replaceNext]);
  return { location, navigate };
}
