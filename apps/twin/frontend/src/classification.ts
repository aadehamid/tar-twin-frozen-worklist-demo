import type { ScopeItem } from "./types";

export type ClassificationOrigin =
  | "deterministic_code"
  | "code_unmatched"
  | "ai_proposed"
  | "ai_abstained"
  | "ai_rejected"
  | "human_override";

export type ClassificationFilter = "all" | ClassificationOrigin;

export interface ClassificationBadgeInfo {
  origin: ClassificationOrigin;
  shortLabel: string;
  detailLabel: string;
  sourceNote: string;
  tone: "code" | "ai" | "ok" | "muted";
}

export function getScopeOrigin(item: ScopeItem): ClassificationOrigin {
  return item.classification_origin ?? "code_unmatched";
}

export function countByOrigin(items: ScopeItem[]): Record<"all" | ClassificationOrigin, number> {
  const counts: Record<"all" | ClassificationOrigin, number> = {
    all: items.length,
    deterministic_code: 0,
    code_unmatched: 0,
    ai_proposed: 0,
    ai_abstained: 0,
    ai_rejected: 0,
    human_override: 0,
  };
  for (const it of items) {
    counts[getScopeOrigin(it)] += 1;
  }
  return counts;
}

export function getScopeClassification(item: ScopeItem): ClassificationBadgeInfo {
  const origin = getScopeOrigin(item);
  const aiSource = item.ai_source ?? "none";
  const aiSourceText =
    aiSource === "live_ai"
      ? "Live AI call"
      : aiSource === "recorded_fixture"
        ? "Recorded AI fixture"
        : aiSource === "unavailable"
          ? "Live AI unavailable; fell back to code"
          : aiSource === "unknown"
            ? "AI source not recorded"
            : "";

  if (origin === "human_override") {
    return {
      origin,
      shortLabel: "Human",
      detailLabel: item.match_status === "rejected" ? "Rejected by planner" : "Assigned by planner",
      sourceNote: item.mapping_trace?.decision?.decided_by || "Planner decision",
      tone: "ok",
    };
  }

  if (origin === "ai_proposed") {
    const confirmed = item.match_status === "accepted";
    return {
      origin,
      shortLabel: confirmed ? "AI + Human" : "AI",
      detailLabel: confirmed ? "AI proposal confirmed by planner" : "AI proposal",
      sourceNote: aiSourceText || "AI decision model",
      tone: "ai",
    };
  }

  if (origin === "ai_rejected") {
    return {
      origin,
      shortLabel: "AI rejected",
      detailLabel: "AI answer rejected by checker",
      sourceNote: aiSourceText || "Blocked by deterministic checker",
      tone: "muted",
    };
  }

  if (origin === "ai_abstained") {
    return {
      origin,
      shortLabel: "AI abstained",
      detailLabel: "No safe match (AI abstained)",
      sourceNote: aiSourceText || "Abstained to human review",
      tone: "muted",
    };
  }

  if (origin === "deterministic_code") {
    const methodMap: Record<string, string> = {
      exact: "Exact tag rule",
      alias: "Alias rule",
      fuzzy: "Fuzzy rule",
    };
    return {
      origin,
      shortLabel: "Code",
      detailLabel: methodMap[item.match_method] ?? "Deterministic code",
      sourceNote: aiSource === "unavailable" ? aiSourceText : "Zero AI calls",
      tone: "code",
    };
  }

  return {
    origin: "code_unmatched",
    shortLabel: "Unmatched",
    detailLabel: "No safe match (code only)",
    sourceNote: aiSource === "unavailable" ? aiSourceText : "AI not invoked",
    tone: "muted",
  };
}

export function formatRuntimeSource(source: string | null | undefined): {
  label: string;
  tone: "code" | "ai" | "muted";
} {
  if (!source) return { label: "Code", tone: "code" };
  if (source === "live_ai_decision" || source === "external_ai" || source === "live_ai") {
    return { label: "Live AI", tone: "ai" };
  }
  if (source === "recorded_test_trace" || source === "recorded_fixture") {
    return { label: "Recorded AI", tone: "ai" };
  }
  if (source === "offline_heuristic_preview") {
    return { label: "Offline preview", tone: "muted" };
  }
  if (source === "unknown") {
    return { label: "AI (legacy)", tone: "ai" };
  }
  return { label: "Deterministic code", tone: "code" };
}

export function buildImpactWebRequestUrl(exerciseId: string, requestId: string): string {
  const params = new URLSearchParams();
  params.set("exercise", exerciseId || "EX-DEMO");
  params.set("request", requestId);
  return `/impactweb/?${params.toString()}`;
}
