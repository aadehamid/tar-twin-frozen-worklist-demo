import type { NodeNeighborRow } from "./relateQueries";

export interface ExpandedNodeDescriptor {
  id: string;
  label: string;
  kind: string;
  relateKey: string;
}

export interface ZoomLimits {
  minZoom?: number;
  maxZoom?: number;
}

export function clampZoom(zoom: number, limits?: ZoomLimits | null): number {
  const minZoom = typeof limits?.minZoom === "number" && limits.minZoom > 0 ? limits.minZoom : 0.15;
  const maxZoom = typeof limits?.maxZoom === "number" && limits.maxZoom > minZoom ? limits.maxZoom : 6.0;
  return Math.min(maxZoom, Math.max(minZoom, zoom));
}

export function toRelateKey(nvlId: string, exerciseId: string): string {
  if (nvlId.startsWith("v:")) {
    return `valve:${nvlId.slice(2)}`;
  }
  if (nvlId.startsWith("wr:")) {
    const rest = nvlId.slice(3);
    // Already exercise-scoped (e.g., wr:EX-DEMO:WR-5A-0001)
    if (rest.includes(":")) return nvlId;
    return `wr:${exerciseId}:${rest}`;
  }
  return nvlId;
}

export function toNvlNodeId(relateKey: string): string {
  if (relateKey.startsWith("valve:")) {
    return `v:${relateKey.slice("valve:".length)}`;
  }
  if (relateKey.startsWith("wr:")) {
    const parts = relateKey.split(":");
    if (parts.length >= 3) {
      return `wr:${parts.slice(2).join(":")}`;
    }
  }
  return relateKey;
}

export function classifyExpandedNeighbor(row: NodeNeighborRow): ExpandedNodeDescriptor {
  const key = row.target_key;
  const labels = new Set(Array.isArray(row.target_labels) ? row.target_labels : []);
  const id = toNvlNodeId(key);

  let kind = "node";
  if (labels.has("Equipment") || key.startsWith("eq:")) kind = "equipment";
  else if (labels.has("IsolationEnvelope") || key.startsWith("env:")) kind = "envelope";
  else if (labels.has("ReliefValve") || key.startsWith("psv:")) kind = "psv";
  else if (labels.has("Valve") || key.startsWith("valve:")) kind = "valve";
  else if (labels.has("ScopeItem") || key.startsWith("wr:")) kind = "scope";
  else if (labels.has("PidSheet") || key.startsWith("sheet:")) kind = "pid_sheet";
  else if (labels.has("Document") || key.startsWith("doc:")) kind = "document";
  else if (labels.has("Nozzle") || key.startsWith("nz:")) kind = "nozzle";
  else if (labels.has("Area") || key.startsWith("area:")) kind = "area";
  else if (labels.has("Instrument") || key.startsWith("inst:")) kind = "instrument";
  else if (labels.has("PipingSegment") || key.startsWith("pipe:")) kind = "pipe";
  else if (labels.has("OffPageConnector") || key.startsWith("opc:")) kind = "opc";
  else if (labels.has("PipeTee") || key.startsWith("tee:")) kind = "tee";

  const label =
    (row.tag && String(row.tag)) ||
    (row.request_id && String(row.request_id)) ||
    (row.number && String(row.number)) ||
    (row.sub_tag && String(row.sub_tag)) ||
    (row.code && String(row.code)) ||
    (row.id && String(row.id)) ||
    key.split(":").slice(-1)[0] ||
    key;

  return { id, label, kind, relateKey: key };
}

export interface Point2D {
  x: number;
  y: number;
}

export interface Rect2D {
  left: number;
  top: number;
  width: number;
  height: number;
}

/**
 * Computes anchored pinch-zoom + 2-finger pan coordinates matching NVL's coordinate system
 * (container center origin scaled by devicePixelRatio).
 */
export function computePinchZoomAndPan(args: {
  startZoom: number;
  startPan: Point2D;
  startMid: Point2D;
  currentMid: Point2D;
  startDistance: number;
  currentDistance: number;
  rect: Rect2D;
  dpr: number;
  limits?: ZoomLimits | null;
}): { zoom: number; panX: number; panY: number } {
  const { startZoom, startPan, startMid, currentMid, startDistance, currentDistance, rect, dpr, limits } = args;
  const safeDpr = dpr > 0 ? dpr : 1;
  const ratio = startDistance > 0 ? currentDistance / startDistance : 1;
  const zoom = clampZoom(startZoom * ratio, limits);

  const off0x = (startMid.x - rect.left - rect.width * 0.5) * safeDpr;
  const off0y = (startMid.y - rect.top - rect.height * 0.5) * safeDpr;
  const off1x = (currentMid.x - rect.left - rect.width * 0.5) * safeDpr;
  const off1y = (currentMid.y - rect.top - rect.height * 0.5) * safeDpr;

  const panX = startPan.x + off0x / startZoom - off1x / zoom;
  const panY = startPan.y + off0y / startZoom - off1y / zoom;
  return { zoom, panX, panY };
}
