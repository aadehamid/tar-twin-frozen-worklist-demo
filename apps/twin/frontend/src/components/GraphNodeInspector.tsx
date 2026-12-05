import React from "react";
import { buildImpactWebRequestUrl, getScopeClassification } from "../classification";
import type { EquipmentDetail, IsolationEnvelope, PidSheet, ScopeItem } from "../types";

export interface ClickedGraphNode {
  id: string;
  label: string;
  kind: string;
  relateKey: string;
}

export interface NodeInspectorProps {
  exerciseId: string;
  clickedNode: ClickedGraphNode | null;
  nodeLabels: string[];
  nodeProps: Record<string, unknown> | null;
  propsLoading: boolean;
  propsError?: string | null;
  scopeItem: ScopeItem | null;
  equipmentItem: EquipmentDetail | null;
  envelopeItem: IsolationEnvelope | null;
  sheetItem: PidSheet | null;
  expanding: boolean;
  onExpandNeighbors: (nodeId: string) => void;
  onFocusGraphNode: (node: ClickedGraphNode) => void;
  onNavigateToPlot: (tag: string) => void;
  onNavigateToTrace: (reqId: string) => void;
  onNavigateToPid: (sheetNo: string, tag?: string) => void;
  onNavigateToClusters: () => void;
  onOpenDocument: (docId: string) => void;
}

const KIND_LABELS: Record<string, string> = {
  equipment: "Equipment",
  peer_equipment: "Equipment",
  envelope: "Isolation envelope",
  valve: "Boundary valve",
  psv: "Relief valve (PSV)",
  scope: "Work request",
  peer_scope: "Work request",
  nozzle: "Equipment nozzle",
  pid_sheet: "P&ID sheet",
  peer_sheet: "Connected P&ID sheet",
  document: "Supporting document",
  area: "Plant area",
  instrument: "Instrument",
  pipe: "Piping segment",
  opc: "Off-page connector",
  tee: "Pipe tee",
};

const HIDDEN_PROP_KEYS = new Set([
  "key",
  "exercise_id",
  "x_m",
  "y_m",
  "footprint_w_m",
  "footprint_h_m",
  "classification_origin",
  "ai_source",
  "match_method",
]);

function formatPropKey(raw: string): string {
  return raw
    .replace(/_/g, " ")
    .replace(/\busd\b/gi, "USD")
    .replace(/\bpsig\b/gi, "(psig)")
    .replace(/\bpid\b/gi, "P&ID")
    .replace(/\bopc\b/gi, "OPC")
    .replace(/\bript\b/gi, "RIPT")
    .replace(/^\w/, (c) => c.toUpperCase());
}

function formatPropValue(key: string, val: unknown): string {
  if (val === null || val === undefined || val === "") return "";
  if (typeof val === "boolean") return val ? "Yes" : "No";
  if (Array.isArray(val)) return val.map(String).join(", ");
  if (typeof val === "number") {
    if (key.includes("cost_usd")) return `$${val.toLocaleString()}`;
    if (key.includes("hours")) return `${val.toLocaleString()} hrs`;
    return val.toLocaleString();
  }
  return String(val);
}

export const GraphNodeInspector: React.FC<NodeInspectorProps> = ({
  exerciseId,
  clickedNode,
  nodeLabels,
  nodeProps,
  propsLoading,
  propsError = null,
  scopeItem,
  equipmentItem,
  envelopeItem,
  sheetItem,
  expanding,
  onExpandNeighbors,
  onFocusGraphNode,
  onNavigateToPlot,
  onNavigateToTrace,
  onNavigateToPid,
  onNavigateToClusters,
  onOpenDocument,
}) => {
  if (!clickedNode) {
    return (
      <section className="node-inspector" aria-label="Node inspector">
        <h2 className="panel-heading" style={{ marginBottom: "0.35rem" }}>
          Node inspector
        </h2>
        <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-secondary)", lineHeight: 1.55 }}>
          Click any node on the canvas to read its properties, see whether it was matched by code or AI, and jump straight to the underlying record.
        </p>
      </section>
    );
  }

  const kindLabel = KIND_LABELS[clickedNode.kind] ?? (nodeLabels[0] || "Graph node");
  const isScope = clickedNode.kind === "scope" || clickedNode.kind === "peer_scope";
  const isEquipment = clickedNode.kind === "equipment" || clickedNode.kind === "peer_equipment";
  const isEnvelope = clickedNode.kind === "envelope";
  const isSheet = clickedNode.kind === "pid_sheet" || clickedNode.kind === "peer_sheet";
  const isDoc = clickedNode.kind === "document";

  const scopeBadge = scopeItem ? getScopeClassification(scopeItem) : null;
  const sheetFromProps =
    equipmentItem?.sheet ||
    (typeof nodeProps?.sheet === "string" && nodeProps.sheet) ||
    (typeof nodeProps?.sheet_number === "string" && nodeProps.sheet_number) ||
    "";

  // Build ordered key-value property rows tailored to each node type
  const rows: { label: string; value: string; mono?: boolean }[] = [];
  if (isScope && scopeItem) {
    rows.push({ label: "Status", value: scopeItem.status.replace(/_/g, " ") });
    rows.push({
      label: "Target asset",
      value:
        scopeItem.match_status === "rejected"
          ? "Rejected"
          : (scopeItem.resolved_tag ?? scopeItem.proposal?.tag ?? "Unresolved"),
      mono: scopeItem.match_status !== "rejected",
    });
    rows.push({ label: "Area and team", value: `${scopeItem.area} · ${scopeItem.source_group.replace(/_/g, " ")}` });
    rows.push({ label: "Driver", value: `${scopeItem.driver} · RIPT ${scopeItem.ript_score}` });
    rows.push({
      label: "Estimate",
      value: `${scopeItem.estimate_hours.toLocaleString()} hrs · $${scopeItem.estimate_cost_usd.toLocaleString()}`,
      mono: true,
    });
    if (scopeBadge) {
      rows.push({
        label: "Classification",
        value: `${scopeBadge.detailLabel} (${scopeBadge.sourceNote})`,
      });
    }
    if (scopeItem.lookback_temp_repair_id) {
      rows.push({ label: "Temporary repair", value: scopeItem.lookback_temp_repair_id, mono: true });
    }
  } else if (isEquipment && equipmentItem) {
    rows.push({ label: "Equipment class", value: equipmentItem.equipment_class.replace(/_/g, " ") });
    rows.push({ label: "Area", value: equipmentItem.area, mono: true });
    rows.push({ label: "P&ID sheet", value: equipmentItem.sheet, mono: true });
    rows.push({
      label: "Isolation envelopes",
      value: equipmentItem.envelopes.length > 0 ? equipmentItem.envelopes.join(", ") : "None",
      mono: true,
    });
    if (typeof nodeProps?.service === "string" && nodeProps.service) {
      rows.push({ label: "Service", value: nodeProps.service });
    }
    if (typeof nodeProps?.rbi_tier === "string" && nodeProps.rbi_tier) {
      rows.push({ label: "RBI tier", value: nodeProps.rbi_tier });
    }
  } else if (isEnvelope && envelopeItem) {
    rows.push({ label: "Equipment inside", value: `${envelopeItem.equipment_tags.length} assets` });
    rows.push({ label: "Boundary valves", value: `${envelopeItem.boundary_valve_count} valves` });
    rows.push({ label: "Blind estimate", value: `${envelopeItem.blind_estimate} blinds` });
    rows.push({
      label: "Assets",
      value: envelopeItem.equipment_tags.join(", "),
      mono: true,
    });
  } else if (isSheet && sheetItem) {
    rows.push({ label: "Sheet number", value: sheetItem.number, mono: true });
    if (typeof nodeProps?.service === "string" && nodeProps.service) {
      rows.push({ label: "Service", value: nodeProps.service });
    }
  } else if (nodeProps) {
    for (const [k, v] of Object.entries(nodeProps)) {
      if (HIDDEN_PROP_KEYS.has(k)) continue;
      if (k === "title" || k === "description" || k === "summary" || k === "name") continue;
      const formatted = formatPropValue(k, v);
      if (formatted) {
        rows.push({
          label: formatPropKey(k),
          value: formatted,
          mono: k.includes("tag") || k.includes("id") || k.includes("sheet") || k.includes("line") || k.includes("number"),
        });
      }
    }
  }

  const headline =
    (isScope && scopeItem?.title) ||
    (isEquipment && equipmentItem?.description) ||
    (isEnvelope && envelopeItem?.name) ||
    (isSheet && sheetItem?.title) ||
    (typeof nodeProps?.title === "string" && nodeProps.title) ||
    (typeof nodeProps?.description === "string" && nodeProps.description) ||
    (typeof nodeProps?.name === "string" && nodeProps.name) ||
    "";

  const summaryNote =
    (isScope && scopeItem?.description) ||
    (typeof nodeProps?.summary === "string" && nodeProps.summary) ||
    "";

  const canFocus = isScope || isEquipment || isEnvelope || isSheet;

  return (
    <section className="node-inspector" aria-label="Selected node properties">
      <div className="node-inspector-header">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
            <h2 className="panel-heading mono" style={{ margin: 0 }}>
              {clickedNode.label}
            </h2>
            <span className="pill">{kindLabel}</span>
            {scopeBadge && (
              <span className={`pill origin-pill origin-${scopeBadge.tone}`}>
                {scopeBadge.shortLabel}
              </span>
            )}
          </div>
          {headline && (
            <p className="node-inspector-title">
              {headline}
            </p>
          )}
        </div>
      </div>

      {isScope && scopeItem && (scopeItem.mandatory || scopeItem.critical_path || scopeItem.requires_downtime === false) && (
        <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", marginBottom: "0.55rem" }}>
          {scopeItem.mandatory && <span className="pill warn">Mandatory</span>}
          {scopeItem.critical_path && <span className="pill danger">Critical path</span>}
          {scopeItem.requires_downtime === false && <span className="pill ok">Online candidate</span>}
        </div>
      )}

      {summaryNote && (
        <p className="node-inspector-summary">
          {summaryNote.length > 210 ? `${summaryNote.slice(0, 207)}...` : summaryNote}
        </p>
      )}

      {propsError && (
        <div className="notice warn" style={{ margin: "0.35rem 0 0.7rem", fontSize: "var(--text-xs)" }}>
          Could not read local graph properties ({propsError}).
        </div>
      )}

      {propsLoading && rows.length === 0 ? (
        <p style={{ margin: "0.4rem 0", fontSize: "var(--text-sm)", color: "var(--ink-muted)" }}>
          Reading node properties...
        </p>
      ) : rows.length > 0 ? (
        <dl className="kv-list" style={{ marginBottom: "0.75rem" }}>
          {rows.map((r) => (
            <React.Fragment key={r.label}>
              <dt>{r.label}</dt>
              <dd className={r.mono ? "mono" : undefined}>{r.value}</dd>
            </React.Fragment>
          ))}
        </dl>
      ) : (
        <p style={{ margin: "0.35rem 0 0.7rem", fontSize: "var(--text-sm)", color: "var(--ink-muted)" }}>
          No additional properties recorded on this node.
        </p>
      )}

      <div className="node-inspector-actions">
        {isScope && (
          <>
            <a
              href={buildImpactWebRequestUrl(exerciseId, clickedNode.label)}
              className="btn-primary"
              style={{ textDecoration: "none", display: "inline-flex", alignItems: "center" }}
            >
              Open in IMPACT Web
            </a>
            <button
              type="button"
              className="btn-subtle"
              onClick={() => onNavigateToTrace(clickedNode.label)}
            >
              Open mapping trace
            </button>
          </>
        )}

        {isEquipment && (
          <>
            <button
              type="button"
              className="btn-primary"
              onClick={() => onNavigateToPlot(clickedNode.label)}
            >
              Show on plot plan
            </button>
            {sheetFromProps && (
              <button
                type="button"
                className="btn-subtle"
                onClick={() => onNavigateToPid(sheetFromProps, clickedNode.label)}
              >
                Open P&amp;ID ({sheetFromProps})
              </button>
            )}
          </>
        )}

        {isEnvelope && (
          <button
            type="button"
            className="btn-primary"
            onClick={onNavigateToClusters}
          >
            Open Clusters &amp; cut line
          </button>
        )}

        {isSheet && (
          <button
            type="button"
            className="btn-primary"
            onClick={() => onNavigateToPid(clickedNode.label)}
          >
            Open P&amp;ID sheet
          </button>
        )}

        {isDoc && (
          <button
            type="button"
            className="btn-primary"
            onClick={() => onOpenDocument(clickedNode.label)}
          >
            Open this document
          </button>
        )}

        {!isEquipment && !isSheet && sheetFromProps && (
          <button
            type="button"
            className="btn-subtle"
            onClick={() => onNavigateToPid(sheetFromProps, clickedNode.label)}
          >
            Open P&amp;ID ({sheetFromProps})
          </button>
        )}

        {canFocus && (
          <button
            type="button"
            className="btn-subtle"
            onClick={() => onFocusGraphNode(clickedNode)}
          >
            Focus graph here
          </button>
        )}

        <button
          type="button"
          className="btn-subtle"
          disabled={expanding}
          onClick={() => onExpandNeighbors(clickedNode.id)}
        >
          {expanding ? "Expanding..." : "Expand neighbors"}
        </button>
      </div>
    </section>
  );
};
