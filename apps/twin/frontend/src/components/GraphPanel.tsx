import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { InteractiveNvlWrapper } from "@neo4j-nvl/react";
import type { Node as NvlNode, Relationship as NvlRel } from "@neo4j-nvl/base";
import { SHEET_VALUE_RE } from "../types";
import { apiHeaders, apiPrefix, twinApi } from "../api";
import {
  clampZoom,
  classifyExpandedNeighbor,
  computePinchZoomAndPan,
  toRelateKey,
} from "../graphInteraction";
import type { NamedQueryId, NodeNeighborRow, NodePropertiesResult } from "../relateQueries";
import type { EquipmentDetail, GraphExplainResponse, IsolationEnvelope, PidSheet, ScopeItem } from "../types";
import { useDecisionData } from "../decisionData";
import type { Navigate, PlannerLocation } from "../plannerLocation";
import { AskTwinDrawer } from "./AskTwinDrawer";
import { GraphNodeInspector } from "./GraphNodeInspector";
import type { AskInitialQuestion } from "./PlanningAnswer";

interface AdhocCypherPayload {
  question: string;
  cypher: string;
  source?: "external_ai" | "local_deterministic" | null;
  cached?: boolean;
  fallbackNote?: string | null;
  nonce: number;
}

interface GraphPanelProps {
  exerciseId: string;
  equipment: EquipmentDetail[];
  envelopes: IsolationEnvelope[];
  sheets: PidSheet[];
  scopeItems: ScopeItem[];
  initialMode?: NamedQueryId;
  originView?: string;
  selectedTag: string;
  selectedEnvelopeId: string;
  selectedRequestId: string;
  selectedSheet: string;
  adhocCypher?: AdhocCypherPayload | null;
  adhocLoading?: boolean;
  adhocError?: string | null;
  onRunTextToCypher?: (question: string) => void;
  onAdhocTagsFound?: (tags: string[]) => void;
  onSelectTag: (tag: string) => void;
  onSelectEnvelope: (envId: string) => void;
  onSelectRequest: (reqId: string) => void;
  onSelectSheet: (sheetNo: string) => void;
  onNavigateToTrace: (reqId: string) => void;
  onNavigateToPlot: (tag: string) => void;
  onNavigateToPid: (sheetNo: string, tag?: string) => void;
  onNavigateToClusters?: () => void;
  onOpenDocuments: (docId?: string) => void;
  location?: PlannerLocation;
  navigate?: Navigate;
  signedIn?: boolean;
  ready?: boolean;
  sessionKey?: string;
  onSignIn?: () => void;
  initialQuestion?: AskInitialQuestion | null;
  onInitialQuestionConsumed?: (nonce: number) => void;
}

interface WorkerStats {
  nodes: number;
  script_bytes: number;
  init_ms: number;
  fetch_ms: number;
  seed_ms: number;
  warmup_ms: number;
  errors: string[];
}

interface QueryRunOutput {
  name: NamedQueryId;
  displayCypher: string;
  resultSets: Record<string, unknown>[][];
  ms: number;
}

interface AdhocRunOutput {
  question: string;
  cypher: string;
  source: "external_ai" | "local_deterministic" | null;
  cached: boolean;
  fallbackNote: string | null;
  rows: Record<string, unknown>[];
  ms: number;
}

const TEXT_TO_CYPHER_EXAMPLES: { label: string; question: string }[] = [
  {
    label: "Boundary valves on ENV-510-02",
    question: "Show all boundary valves on ENV-510-02",
  },
  {
    label: "P&ID off-page links for 510-PID-002",
    question: "Which P&ID sheets connect to 510-PID-002 via off-page connectors?",
  },
  {
    label: "PSVs on 510-PID-002",
    question: "List PSVs protecting equipment on 510-PID-002",
  },
  {
    label: "Documents linked to 510-PID-002",
    question: "Which supporting documents reference 510-PID-002?",
  },
  {
    label: "High-RIPT scope in ENV-510-02",
    question: "Show work requests with RIPT >= 20 inside ENV-510-02",
  },
];

const ENV_VALUE_RE = /^ENV-510-0[1-6]$/;
const WR_VALUE_RE = /^WR-5A-\d{4}$/;

interface GraphNodeMeta {
  id: string;
  label: string;
  kind: string;
  relateKey: string;
}

// Color-coded circle palette (all nodes rendered as NVL circles with distinct colors and sizes)
const NODE_STYLE: Record<string, { color: string; size: number; label: string }> = {
  equipment: { color: "#38bdf8", size: 26, label: "Equipment" },
  peer_equipment: { color: "#60a5fa", size: 21, label: "Peer equipment" },
  envelope: { color: "#f59e0b", size: 28, label: "Isolation envelope" },
  valve: { color: "#fbbf24", size: 15, label: "Boundary valve" },
  psv: { color: "#fb923c", size: 16, label: "PSV" },
  scope: { color: "#34d399", size: 21, label: "Scope item" },
  peer_scope: { color: "#2dd4bf", size: 17, label: "Peer scope" },
  nozzle: { color: "#a78bfa", size: 13, label: "Nozzle" },
  pid_sheet: { color: "#818cf8", size: 30, label: "P&ID sheet" },
  peer_sheet: { color: "#6366f1", size: 22, label: "Connected P&ID" },
  document: { color: "#f472b6", size: 18, label: "Document" },
  area: { color: "#94a3b8", size: 22, label: "Area" },
  instrument: { color: "#22d3ee", size: 14, label: "Instrument" },
  pipe: { color: "#64748b", size: 14, label: "Piping segment" },
  opc: { color: "#c084fc", size: 14, label: "Off-page connector" },
  tee: { color: "#475569", size: 12, label: "Pipe tee" },
};

const TAG_EXTRACT_RE = /\b(?:FL|D|P|R|E|H|A|C|K|KT|PSV|AIC|HV|XV|FV|LV|PV|PT|TT|FT|FI|LT|AT|AI)-5[1-5]\d{2}[A-Z]?\b/g;

function buildNvlGraph(output: QueryRunOutput, exerciseId: string): {
  nodes: NvlNode[];
  rels: NvlRel[];
  metaById: Map<string, GraphNodeMeta>;
} {
  const nodesMap = new Map<string, NvlNode>();
  const relsMap = new Map<string, NvlRel>();
  const metaById = new Map<string, GraphNodeMeta>();

  const addNode = (id: string, label: string, kind: string) => {
    if (!nodesMap.has(id)) {
      const style = NODE_STYLE[kind] ?? { color: "#38bdf8", size: 20, label: kind };
      nodesMap.set(id, {
        id,
        caption: label,
        color: style.color,
        size: style.size,
      });
      metaById.set(id, { id, label, kind, relateKey: toRelateKey(id, exerciseId) });
    }
  };

  const addEdge = (from: string, to: string, caption: string) => {
    const eid = `${from}__${caption}__${to}`;
    if (!relsMap.has(eid)) {
      relsMap.set(eid, {
        id: eid,
        from,
        to,
        caption,
        color: "#64748b",
      });
    }
  };

  if (output.name === "equipment_neighborhood") {
    const [
      eqRows = [],
      nzRows = [],
      envRows = [],
      valveRows = [],
      scopeRows = [],
      peerRows = [],
      sheetRows = [],
      docRows = [],
    ] = output.resultSets;
    const eq = eqRows[0];
    if (eq && eq.tag) {
      const eqId = `eq:${String(eq.tag)}`;
      addNode(eqId, String(eq.tag), "equipment");

      for (const sh of sheetRows) {
        const shId = `sheet:${String(sh.sheet_number)}`;
        addNode(shId, String(sh.sheet_number), "pid_sheet");
        addEdge(eqId, shId, "ON_SHEET");
      }
      for (const d of docRows.slice(0, 6)) {
        const did = `doc:${String(d.doc_id)}`;
        addNode(did, String(d.doc_id), "document");
        addEdge(did, eqId, "DOCUMENTS_ASSET");
      }
      for (const nz of nzRows.slice(0, 8)) {
        const nid = `nz:${String(eq.tag)}:${String(nz.sub_tag)}`;
        addNode(nid, String(nz.sub_tag), "nozzle");
        addEdge(eqId, nid, "HAS_NOZZLE");
      }
      for (const env of envRows) {
        const envId = `env:${String(env.env_id)}`;
        addNode(envId, String(env.env_id), "envelope");
        addEdge(envId, eqId, "CONTAINS");
      }
      for (const v of valveRows.slice(0, 14)) {
        const envId = `env:${String(v.env_id)}`;
        const vid = `v:${String(v.valve_tag)}`;
        addNode(envId, String(v.env_id), "envelope");
        addNode(vid, String(v.valve_tag), "valve");
        addEdge(envId, vid, "BOUNDED_BY");
      }
      for (const s of scopeRows.slice(0, 12)) {
        const sid = `wr:${String(s.request_id)}`;
        addNode(sid, String(s.request_id), "scope");
        addEdge(sid, eqId, "RESOLVES_TO");
      }
      for (const p of peerRows.slice(0, 10)) {
        const envId = `env:${String(p.env_id)}`;
        const pid = `eq:${String(p.peer_tag)}`;
        addNode(envId, String(p.env_id), "envelope");
        addNode(pid, String(p.peer_tag), "peer_equipment");
        addEdge(envId, pid, "CONTAINS");
      }
    }
  } else if (output.name === "work_request_chain") {
    const [baseRows = [], nzRows = [], envRows = [], valveRows = [], peerRows = [], sheetRows = []] = output.resultSets;
    const b = baseRows[0];
    if (b && b.request_id && b.tag) {
      const sid = `wr:${String(b.request_id)}`;
      const eqId = `eq:${String(b.tag)}`;
      addNode(sid, String(b.request_id), "scope");
      addNode(eqId, String(b.tag), "equipment");
      addEdge(sid, eqId, "RESOLVES_TO");

      for (const sh of sheetRows) {
        const shId = `sheet:${String(sh.sheet_number)}`;
        addNode(shId, String(sh.sheet_number), "pid_sheet");
        addEdge(eqId, shId, "ON_SHEET");
      }
      for (const nz of nzRows.slice(0, 8)) {
        const nid = `nz:${String(b.tag)}:${String(nz.sub_tag)}`;
        addNode(nid, String(nz.sub_tag), "nozzle");
        addEdge(eqId, nid, "HAS_NOZZLE");
      }
      for (const env of envRows) {
        const envId = `env:${String(env.env_id)}`;
        addNode(envId, String(env.env_id), "envelope");
        addEdge(envId, eqId, "CONTAINS");
      }
      for (const v of valveRows.slice(0, 12)) {
        const envId = `env:${String(v.env_id)}`;
        const vid = `v:${String(v.valve_tag)}`;
        addNode(envId, String(v.env_id), "envelope");
        addNode(vid, String(v.valve_tag), "valve");
        addEdge(envId, vid, "BOUNDED_BY");
      }
      for (const p of peerRows.slice(0, 10)) {
        const pid = `eq:${String(p.peer_tag)}`;
        const psid = `wr:${String(p.peer_request)}`;
        addNode(pid, String(p.peer_tag), "peer_equipment");
        addNode(psid, String(p.peer_request), "peer_scope");
        addEdge(psid, pid, "RESOLVES_TO");
        if (envRows[0]) {
          addEdge(`env:${String(envRows[0].env_id)}`, pid, "CONTAINS");
        }
      }
    }
  } else if (output.name === "envelope_subgraph") {
    const [eqRows = [], valveRows = [], scopeRows = []] = output.resultSets;
    const envName = eqRows[0]?.env_id ? String(eqRows[0].env_id) : "";
    if (envName) {
      const envId = `env:${envName}`;
      addNode(envId, envName, "envelope");
      for (const e of eqRows) {
        const eqId = `eq:${String(e.tag)}`;
        addNode(eqId, String(e.tag), "equipment");
        addEdge(envId, eqId, "CONTAINS");
      }
      for (const v of valveRows.slice(0, 16)) {
        const vid = `v:${String(v.valve_tag)}`;
        addNode(vid, String(v.valve_tag), "valve");
        addEdge(envId, vid, "BOUNDED_BY");
      }
      for (const s of scopeRows.slice(0, 18)) {
        const sid = `wr:${String(s.request_id)}`;
        const eqId = `eq:${String(s.tag)}`;
        addNode(sid, String(s.request_id), "scope");
        addEdge(sid, eqId, "RESOLVES_TO");
      }
    }
  } else if (output.name === "pid_sheet_context") {
    const [
      sheetRows = [],
      eqRows = [],
      envRows = [],
      peerSheetRows = [],
      docRows = [],
      psvRows = [],
      scopeRows = [],
    ] = output.resultSets;
    const sh = sheetRows[0];
    if (sh && sh.sheet_number) {
      const shId = `sheet:${String(sh.sheet_number)}`;
      addNode(shId, String(sh.sheet_number), "pid_sheet");
      for (const e of eqRows) {
        const eqId = `eq:${String(e.tag)}`;
        addNode(eqId, String(e.tag), "equipment");
        addEdge(eqId, shId, "ON_SHEET");
      }
      for (const env of envRows) {
        const envId = `env:${String(env.env_id)}`;
        addNode(envId, String(env.env_id), "envelope");
        addEdge(envId, shId, "SPANS_SHEET");
      }
      for (const ps of peerSheetRows) {
        const psId = `sheet:${String(ps.peer_sheet)}`;
        addNode(psId, String(ps.peer_sheet), "peer_sheet");
        addEdge(shId, psId, ps.via_opc ? `OPC ${String(ps.via_opc)}` : "CONNECTS_TO_SHEET");
      }
      for (const d of docRows.slice(0, 8)) {
        const did = `doc:${String(d.doc_id)}`;
        addNode(did, String(d.doc_id), "document");
        addEdge(did, shId, "DOCUMENTS_SHEET");
      }
      for (const psv of psvRows.slice(0, 8)) {
        const pid = `psv:${String(psv.psv_tag)}`;
        addNode(pid, String(psv.psv_tag), "psv");
        addEdge(pid, shId, "ON_SHEET");
      }
      for (const s of scopeRows.slice(0, 16)) {
        const sid = `wr:${String(s.request_id)}`;
        const eqId = `eq:${String(s.tag)}`;
        addNode(sid, String(s.request_id), "scope");
        addEdge(sid, eqId, "RESOLVES_TO");
      }
    }
  }

  return {
    nodes: [...nodesMap.values()],
    rels: [...relsMap.values()],
    metaById,
  };
}

function inlineCypherParams(
  displayCypher: string,
  mode: NamedQueryId,
  tag: string,
  envelopeId: string,
  requestId: string,
  sheetNo: string
): string {
  const esc = (v: string) => `'${v.replace(/'/g, "\\'")}'`;
  if (mode === "equipment_neighborhood") return displayCypher.replace(/\$tag\b/g, esc(tag));
  if (mode === "envelope_subgraph") return displayCypher.replace(/\$envelope_id\b/g, esc(envelopeId));
  if (mode === "pid_sheet_context") return displayCypher.replace(/\$sheet\b/g, esc(sheetNo));
  return displayCypher.replace(/\$request_id\b/g, esc(requestId));
}

export const GraphPanel: React.FC<GraphPanelProps> = ({
  exerciseId,
  equipment,
  envelopes,
  sheets,
  scopeItems,
  initialMode = "equipment_neighborhood",
  originView = "graph",
  selectedTag,
  selectedEnvelopeId,
  selectedRequestId,
  selectedSheet,
  adhocCypher = null,
  adhocLoading = false,
  adhocError = null,
  onRunTextToCypher,
  onAdhocTagsFound,
  onSelectTag,
  onSelectEnvelope,
  onSelectRequest,
  onSelectSheet,
  onNavigateToTrace,
  onNavigateToPlot,
  onNavigateToPid,
  onNavigateToClusters,
  onOpenDocuments,
  location,
  navigate,
  signedIn = false,
  ready = true,
  sessionKey = "",
  onSignIn,
  initialQuestion = null,
  onInitialQuestionConsumed,
}) => {
  const graphLocation = useMemo<PlannerLocation | null>(
    () =>
      location
        ? {
            ...location,
            panel: "scope",
            tag: selectedTag || "",
            request: "",
            cuts: null,
            scenario: "hold",
            preset: "bay",
            bay: false,
            sheet: selectedSheet,
          }
        : null,
    [location, selectedTag, selectedSheet]
  );
  const reads = useDecisionData(
    graphLocation ?? {
      exercise: exerciseId,
      view: "graph",
      panel: "scope",
      month: "T-0",
      shift: 24,
      tag: "",
      bay: false,
      ask: false,
      request: "",
      layer: "match_status",
      sheet: selectedSheet,
      scenario: "hold",
      preset: "bay",
      cuts: null,
    },
    Boolean(graphLocation && signedIn && ready && graphLocation.ask),
    scopeItems
  );
  const [mode, setMode] = useState<NamedQueryId>(initialMode);
  const [stats, setStats] = useState<WorkerStats | null>(null);
  const [workerError, setWorkerError] = useState<string | null>(null);
  const [seedNonce, setSeedNonce] = useState<number>(0);
  const [queryOutput, setQueryOutput] = useState<QueryRunOutput | null>(null);
  const [adhocOutput, setAdhocOutput] = useState<AdhocRunOutput | null>(null);
  const [textQuestion, setTextQuestion] = useState<string>("");
  const [clickedNode, setClickedNode] = useState<GraphNodeMeta | null>(null);
  const [nodePropsResult, setNodePropsResult] = useState<NodePropertiesResult | null>(null);
  const [nodePropsLoading, setNodePropsLoading] = useState<boolean>(false);
  const [nodePropsError, setNodePropsError] = useState<string | null>(null);
  const [expandedNodes, setExpandedNodes] = useState<NvlNode[]>([]);
  const [expandedRels, setExpandedRels] = useState<NvlRel[]>([]);
  const [expandedMeta, setExpandedMeta] = useState<Record<string, GraphNodeMeta>>({});
  const [expandedCount, setExpandedCount] = useState<number>(0);
  const [expandStatus, setExpandStatus] = useState<string | null>(null);
  const [expandingNodeId, setExpandingNodeId] = useState<string | null>(null);
  const [zoomPct, setZoomPct] = useState<number>(100);
  const [fullScreen, setFullScreen] = useState<boolean>(false);
  const [neo4jDrawerOpen, setNeo4jDrawerOpen] = useState<boolean>(false);
  const [copiedMsg, setCopiedMsg] = useState<string | null>(null);
  const [explain, setExplain] = useState<GraphExplainResponse | null>(null);
  const [explainAiLoading, setExplainAiLoading] = useState<boolean>(false);

  const workerRef = useRef<Worker | null>(null);
  const reqSeqRef = useRef<number>(1);
  const pendingRef = useRef<Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void }>>(new Map());
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const nvlRef = useRef<any>(null);
  const canvasWrapRef = useRef<HTMLDivElement | null>(null);
  const metaRef = useRef<Map<string, GraphNodeMeta>>(new Map());
  const nvlDataRef = useRef<{ nodes: NvlNode[]; rels: NvlRel[] }>({ nodes: [], rels: [] });
  const graphGenRef = useRef<number>(0);
  const expandingRef = useRef<boolean>(false);
  const expandNodeRef = useRef<(nodeId: string) => void>(() => {});
  const fitGraphRef = useRef<() => void>(() => {});

  const isLocalHost =
    typeof window !== "undefined" &&
    (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1");

  useEffect(() => {
    setMode(initialMode);
  }, [initialMode]);

  useEffect(() => {
    if (!fullScreen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullScreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullScreen]);

  const callWorker = (payload: Record<string, unknown>): Promise<unknown> => {
    return new Promise((resolve, reject) => {
      if (!workerRef.current) {
        reject(new Error("Relate worker not initialized"));
        return;
      }
      const id = reqSeqRef.current++;
      pendingRef.current.set(id, { resolve, reject });
      workerRef.current.postMessage({ id, ...payload });
    });
  };

  // Keep the worker local to one exercise and signed-in role.
  useEffect(() => {
    let cancelled = false;
    setStats(null);
    setWorkerError(null);
    setQueryOutput(null);

    const w = new Worker(new URL("../relateWorker.ts", import.meta.url), { type: "module" });
    workerRef.current = w;
    const pending = pendingRef.current;

    w.onmessage = (ev: MessageEvent) => {
      const { id, ok, result, error } = ev.data as { id: number; ok: boolean; result?: unknown; error?: string };
      const slot = pending.get(id);
      if (!slot) return;
      pending.delete(id);
      if (ok) slot.resolve(result);
      else slot.reject(new Error(error ?? "Worker error"));
    };

    w.onerror = (ev) => {
      const msg = ev.message || "Relate WASM worker failed";
      for (const slot of pending.values()) {
        slot.reject(new Error(msg));
      }
      pending.clear();
      if (!cancelled) {
        setWorkerError(msg);
      }
    };

    const seedId = reqSeqRef.current++;
    new Promise<WorkerStats>((resolve, reject) => {
      pending.set(seedId, { resolve: resolve as (v: unknown) => void, reject });
      const headers = apiHeaders("/api/v1/graph/export.cypher");
      w.postMessage({ id: seedId, type: "seed", prefix: apiPrefix(), exerciseId, headers });
    })
      .then((res) => {
        if (!cancelled) setStats(res);
      })
      .catch((err) => {
        if (!cancelled) setWorkerError(err instanceof Error ? err.message : String(err));
      });

    return () => {
      cancelled = true;
      for (const slot of pending.values()) {
        slot.reject(new Error("Relate worker reset"));
      }
      pending.clear();
      w.terminate();
      workerRef.current = null;
    };
  }, [exerciseId, sessionKey, seedNonce]);

  const matchedRequests = useMemo(
    () => scopeItems.filter((s) => s.match_status === "accepted" && s.resolved_tag),
    [scopeItems]
  );

  // O(1) lookup maps for instant node inspection without linear scans
  const scopeById = useMemo(() => {
    const m = new Map<string, ScopeItem>();
    for (const s of scopeItems) m.set(s.request_id, s);
    return m;
  }, [scopeItems]);

  const equipmentByTag = useMemo(() => {
    const m = new Map<string, EquipmentDetail>();
    for (const e of equipment) m.set(e.tag, e);
    return m;
  }, [equipment]);

  const envelopeById = useMemo(() => {
    const m = new Map<string, IsolationEnvelope>();
    for (const env of envelopes) m.set(env.id, env);
    return m;
  }, [envelopes]);

  const sheetByNumber = useMemo(() => {
    const m = new Map<string, PidSheet>();
    for (const sh of sheets) m.set(sh.number, sh);
    return m;
  }, [sheets]);

  // Fetch full node properties from local Relate WASM whenever a node is clicked
  const workerReady = stats !== null;
  useEffect(() => {
    setNodePropsResult(null);
    setNodePropsError(null);
    if (!clickedNode || !workerReady || !clickedNode.relateKey) {
      setNodePropsLoading(false);
      return;
    }
    let cancelled = false;
    setNodePropsLoading(true);
    callWorker({ type: "get_node_props", nodeKey: clickedNode.relateKey })
      .then((res) => {
        if (!cancelled) {
          setNodePropsResult(res as NodePropertiesResult);
          setNodePropsLoading(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setNodePropsResult(null);
          setNodePropsError(err instanceof Error ? err.message : String(err));
          setNodePropsLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [clickedNode, workerReady]);

  const activeNodeProps =
    clickedNode && nodePropsResult && nodePropsResult.nodeKey === clickedNode.relateKey
      ? nodePropsResult
      : null;

  const handleFocusGraphNode = useCallback(
    (node: GraphNodeMeta) => {
      if (node.kind === "scope" || node.kind === "peer_scope") {
        onSelectRequest(node.label);
        setMode("work_request_chain");
      } else if (node.kind === "equipment" || node.kind === "peer_equipment") {
        onSelectTag(node.label);
        setMode("equipment_neighborhood");
      } else if (node.kind === "envelope") {
        onSelectEnvelope(node.label);
        setMode("envelope_subgraph");
      } else if (node.kind === "pid_sheet" || node.kind === "peer_sheet") {
        onSelectSheet(node.label);
        setMode("pid_sheet_context");
      }
    },
    [onSelectEnvelope, onSelectRequest, onSelectSheet, onSelectTag]
  );

  const effectiveRequestId = useMemo(() => {
    if (matchedRequests.some((r) => r.request_id === selectedRequestId)) return selectedRequestId;
    return matchedRequests[0]?.request_id ?? "WR-5A-0001";
  }, [matchedRequests, selectedRequestId]);

  // Execute the active named query inside Relate WASM whenever mode or selection changes
  useEffect(() => {
    if (!stats) return;
    let cancelled = false;
    const params =
      mode === "equipment_neighborhood"
        ? { tag: selectedTag }
        : mode === "envelope_subgraph"
          ? { envelope_id: selectedEnvelopeId }
          : mode === "pid_sheet_context"
            ? { sheet: selectedSheet }
            : { request_id: effectiveRequestId };

    callWorker({ type: "query", name: mode, params })
      .then((res) => {
        if (!cancelled) {
          setQueryOutput(res as QueryRunOutput);
          setWorkerError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setWorkerError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [stats, mode, selectedTag, selectedEnvelopeId, selectedSheet, effectiveRequestId]);

  const knownTagSet = useMemo(() => new Set(equipment.map((e) => e.tag)), [equipment]);

  // Execute validated ad-hoc read-only Cypher inside local Relate WASM worker when triggered from Explore bar or Text-to-Cypher panel
  useEffect(() => {
    if (!stats || !adhocCypher?.cypher) return;
    let cancelled = false;
    setTextQuestion(adhocCypher.question);
    callWorker({ type: "adhoc_readonly", cypher: adhocCypher.cypher })
      .then((res) => {
        if (cancelled) return;
        const r = res as { cypher: string; rows: Record<string, unknown>[]; ms: number };
        setAdhocOutput({
          question: adhocCypher.question,
          cypher: r.cypher,
          source: adhocCypher.source ?? null,
          cached: Boolean(adhocCypher.cached),
          fallbackNote: adhocCypher.fallbackNote ?? null,
          rows: r.rows,
          ms: r.ms,
        });
        setWorkerError(null);

        // Extract any returned Unit 5A equipment tags so Plot Plan / P&ID / Graph stay synced
        const foundTags = new Set<string>();
        for (const row of r.rows) {
          for (const v of Object.values(row)) {
            if (typeof v === "string") {
              const matches = v.match(TAG_EXTRACT_RE) ?? [];
              for (const m of matches) {
                if (knownTagSet.has(m)) foundTags.add(m);
              }
            }
          }
        }
        if (foundTags.size > 0 && onAdhocTagsFound) {
          onAdhocTagsFound([...foundTags]);
        }
      })
      .catch((err) => {
        if (!cancelled) setWorkerError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [stats, adhocCypher?.nonce]);

  const baseNvlData = useMemo(() => {
    if (!queryOutput) return { nodes: [] as NvlNode[], rels: [] as NvlRel[], metaById: new Map<string, GraphNodeMeta>() };
    return buildNvlGraph(queryOutput, exerciseId);
  }, [queryOutput, exerciseId]);

  const nvlData = useMemo(() => {
    const nodesMap = new Map<string, NvlNode>();
    const relsMap = new Map<string, NvlRel>();
    const metaById = new Map<string, GraphNodeMeta>();

    for (const n of baseNvlData.nodes) {
      nodesMap.set(n.id, n);
    }
    for (const r of baseNvlData.rels) {
      relsMap.set(r.id, r);
    }
    for (const [k, v] of baseNvlData.metaById.entries()) {
      metaById.set(k, v);
    }
    for (const n of expandedNodes) {
      if (!nodesMap.has(n.id)) nodesMap.set(n.id, n);
    }
    for (const r of expandedRels) {
      if (!relsMap.has(r.id)) relsMap.set(r.id, r);
    }
    for (const [k, v] of Object.entries(expandedMeta)) {
      if (!metaById.has(k)) metaById.set(k, v);
    }

    return {
      nodes: [...nodesMap.values()],
      rels: [...relsMap.values()],
      metaById,
    };
  }, [baseNvlData, expandedNodes, expandedRels, expandedMeta]);

  useEffect(() => {
    metaRef.current = nvlData.metaById;
    nvlDataRef.current = { nodes: nvlData.nodes, rels: nvlData.rels };
  }, [nvlData]);

  // Reset expanded neighbors whenever the base query target changes
  useEffect(() => {
    graphGenRef.current += 1;
    expandingRef.current = false;
    setExpandingNodeId(null);
    setExpandedNodes([]);
    setExpandedRels([]);
    setExpandedMeta({});
    setExpandedCount(0);
    setExpandStatus(null);
    setClickedNode(null);
    setZoomPct(100);
  }, [exerciseId, mode, selectedTag, selectedEnvelopeId, selectedSheet, effectiveRequestId]);

  // Auto-select the exact focal node once the query result for the current target arrives
  useEffect(() => {
    if (baseNvlData.metaById.size === 0) return;
    const preferredId =
      mode === "equipment_neighborhood"
        ? `eq:${selectedTag}`
        : mode === "work_request_chain"
          ? `wr:${effectiveRequestId}`
          : mode === "envelope_subgraph"
            ? `env:${selectedEnvelopeId}`
            : `sheet:${selectedSheet}`;
    const focal = baseNvlData.metaById.get(preferredId) ?? null;
    if (focal) {
      setClickedNode(focal);
    }
  }, [baseNvlData, mode, selectedTag, effectiveRequestId, selectedEnvelopeId, selectedSheet]);

  const sortedViewNodes = useMemo(() => {
    const order: Record<string, number> = {
      scope: 0,
      peer_scope: 1,
      equipment: 2,
      peer_equipment: 3,
      envelope: 4,
      pid_sheet: 5,
      peer_sheet: 6,
      document: 7,
      valve: 8,
      psv: 9,
      nozzle: 10,
    };
    return [...nvlData.metaById.values()].sort((a, b) => {
      const da = order[a.kind] ?? 99;
      const db = order[b.kind] ?? 99;
      if (da !== db) return da - db;
      return a.label.localeCompare(b.label);
    });
  }, [nvlData.metaById]);

  const syncZoomFromNvl = useCallback(() => {
    const scale = nvlRef.current?.getScale?.();
    if (typeof scale === "number" && Number.isFinite(scale) && scale > 0) {
      setZoomPct(Math.round(scale * 100));
    }
  }, []);

  const handleZoomBy = useCallback((factor: number) => {
    const nvl = nvlRef.current;
    if (!nvl) return;
    const current = typeof nvl.getScale === "function" ? nvl.getScale() : 1;
    const limits = typeof nvl.getZoomLimits === "function" ? nvl.getZoomLimits() : null;
    const next = clampZoom((typeof current === "number" && current > 0 ? current : 1) * factor, limits);
    nvl.setZoom?.(next);
    setZoomPct(Math.round(next * 100));
  }, []);

  const handleFitGraph = useCallback(() => {
    const nvl = nvlRef.current;
    const ids = nvlDataRef.current.nodes.map((n) => n.id);
    if (!nvl || ids.length === 0) return;
    nvl.fit?.(ids);
    requestAnimationFrame(() => syncZoomFromNvl());
  }, [syncZoomFromNvl]);

  const handleResetExpanded = useCallback(() => {
    graphGenRef.current += 1;
    expandingRef.current = false;
    setExpandingNodeId(null);
    setExpandedNodes([]);
    setExpandedRels([]);
    setExpandedMeta({});
    setExpandedCount(0);
    setExpandStatus(null);
    requestAnimationFrame(() => handleFitGraph());
  }, [handleFitGraph]);

  const expandNodeById = useCallback(
    async (nodeId: string) => {
      if (!stats || expandingRef.current) return;
      const meta = metaRef.current.get(nodeId);
      const relateKey = meta?.relateKey ?? toRelateKey(nodeId, exerciseId);
      const nodeLabel = meta?.label ?? nodeId;
      const genAtStart = graphGenRef.current;
      expandingRef.current = true;
      setExpandingNodeId(nodeId);
      try {
        const res = (await callWorker({ type: "expand_node", nodeKey: relateKey })) as {
          nodeKey: string;
          neighbors: NodeNeighborRow[];
          truncatedOut?: boolean;
          truncatedIn?: boolean;
          limitPerDirection?: number;
          ms: number;
        };
        if (graphGenRef.current !== genAtStart) return;
        const existingNodeIds = new Set(nvlDataRef.current.nodes.map((n) => n.id));
        const existingRelIds = new Set(nvlDataRef.current.rels.map((r) => r.id));
        const addedNodes: NvlNode[] = [];
        const addedRels: NvlRel[] = [];
        const addedMeta: Record<string, GraphNodeMeta> = {};

        for (const row of res.neighbors) {
          const desc = classifyExpandedNeighbor(row);
          if (!existingNodeIds.has(desc.id)) {
            existingNodeIds.add(desc.id);
            const style = NODE_STYLE[desc.kind] ?? { color: "#38bdf8", size: 18, label: desc.kind };
            addedNodes.push({
              id: desc.id,
              caption: desc.label,
              color: style.color,
              size: style.size,
            });
            addedMeta[desc.id] = {
              id: desc.id,
              label: desc.label,
              kind: desc.kind,
              relateKey: desc.relateKey,
            };
          }
          const from = row.direction === "out" ? nodeId : desc.id;
          const to = row.direction === "out" ? desc.id : nodeId;
          const caption = row.rel_type || "RELATED_TO";
          const relId = `${from}__${caption}__${to}`;
          if (!existingRelIds.has(relId)) {
            existingRelIds.add(relId);
            addedRels.push({
              id: relId,
              from,
              to,
              caption,
              color: "#64748b",
            });
          }
        }

        const truncNote =
          res.truncatedOut || res.truncatedIn
            ? ` (capped at ${res.limitPerDirection ?? 30} links per direction; additional links not shown)`
            : "";

        if (addedNodes.length > 0 || addedRels.length > 0) {
          setExpandedNodes((prev) => [...prev, ...addedNodes]);
          setExpandedRels((prev) => [...prev, ...addedRels]);
          setExpandedMeta((prev) => ({ ...prev, ...addedMeta }));
          setExpandedCount((prev) => prev + addedNodes.length);
          setExpandStatus(
            `Expanded ${nodeLabel}: +${addedNodes.length} node${addedNodes.length === 1 ? "" : "s"}, +${addedRels.length} link${addedRels.length === 1 ? "" : "s"} (${res.ms} ms)${truncNote}`
          );
        } else if (res.neighbors.length > 0) {
          setExpandStatus(
            `${nodeLabel}: all ${res.neighbors.length} queried links are already shown${truncNote}`
          );
        } else {
          setExpandStatus(`${nodeLabel}: no additional links in this graph snapshot`);
        }
      } catch (err) {
        if (graphGenRef.current === genAtStart) {
          setExpandStatus(
            `Expand failed for ${nodeLabel}: ${err instanceof Error ? err.message : String(err)}`
          );
        }
      } finally {
        if (graphGenRef.current === genAtStart) {
          expandingRef.current = false;
          setExpandingNodeId(null);
        }
      }
    },
    [stats, exerciseId]
  );

  useEffect(() => {
    expandNodeRef.current = (nodeId: string) => {
      void expandNodeById(nodeId);
    };
  }, [expandNodeById]);

  useEffect(() => {
    fitGraphRef.current = handleFitGraph;
  }, [handleFitGraph]);

  // Native non-passive touch handler for mobile pinch-zoom, 1-finger pan, node drag, and double-tap expand
  useEffect(() => {
    const container = canvasWrapRef.current;
    if (!container) return;

    type TouchGesture =
      | { kind: "none" }
      | {
          kind: "pan";
          startX: number;
          startY: number;
          startPan: { x: number; y: number };
          moved: boolean;
        }
      | {
          kind: "drag";
          nodeId: string;
          nodeCaption: string;
          startX: number;
          startY: number;
          nodeWorldX: number;
          nodeWorldY: number;
          moved: boolean;
        }
      | {
          kind: "pinch";
          startZoom: number;
          startPan: { x: number; y: number };
          startMid: { x: number; y: number };
          startDistance: number;
        };

    let gesture: TouchGesture = { kind: "none" };
    let lastTap: { time: number; nodeId: string | null; x: number; y: number } | null = null;

    const isControlTarget = (target: EventTarget | null) =>
      target instanceof Element && target.closest('[data-nvl-controls="true"]') !== null;

    const touchDistance = (t0: Touch, t1: Touch) =>
      Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY);

    const touchMidpoint = (t0: Touch, t1: Touch) => ({
      x: (t0.clientX + t1.clientX) * 0.5,
      y: (t0.clientY + t1.clientY) * 0.5,
    });

    const onTouchStart = (e: TouchEvent) => {
      if (isControlTarget(e.target)) return;
      const nvl = nvlRef.current;
      if (!nvl) return;

      if (e.touches.length === 2) {
        e.preventDefault();
        const t0 = e.touches[0];
        const t1 = e.touches[1];
        const scale = typeof nvl.getScale === "function" ? nvl.getScale() : 1;
        const pan = typeof nvl.getPan === "function" ? nvl.getPan() : { x: 0, y: 0 };
        gesture = {
          kind: "pinch",
          startZoom: typeof scale === "number" && scale > 0 ? scale : 1,
          startPan: { x: pan?.x ?? 0, y: pan?.y ?? 0 },
          startMid: touchMidpoint(t0, t1),
          startDistance: Math.max(1, touchDistance(t0, t1)),
        };
        return;
      }

      if (e.touches.length === 1) {
        e.preventDefault();
        const t = e.touches[0];
        const hits =
          typeof nvl.getHits === "function"
            ? nvl.getHits({ clientX: t.clientX, clientY: t.clientY } as MouseEvent, ["node"], {
                hitNodeMarginWidth: 14,
              })
            : null;
        const hitNode = hits?.nvlTargets?.nodes?.[0];
        if (hitNode?.data?.id) {
          gesture = {
            kind: "drag",
            nodeId: String(hitNode.data.id),
            nodeCaption: String(hitNode.data.caption ?? hitNode.data.id),
            startX: t.clientX,
            startY: t.clientY,
            nodeWorldX: Number(hitNode.targetCoordinates?.x ?? 0),
            nodeWorldY: Number(hitNode.targetCoordinates?.y ?? 0),
            moved: false,
          };
        } else {
          const pan = typeof nvl.getPan === "function" ? nvl.getPan() : { x: 0, y: 0 };
          gesture = {
            kind: "pan",
            startX: t.clientX,
            startY: t.clientY,
            startPan: { x: pan?.x ?? 0, y: pan?.y ?? 0 },
            moved: false,
          };
        }
      }
    };

    const onTouchMove = (e: TouchEvent) => {
      if (isControlTarget(e.target)) return;
      const nvl = nvlRef.current;
      if (!nvl || gesture.kind === "none") return;

      if (e.touches.length === 2) {
        e.preventDefault();
        const t0 = e.touches[0];
        const t1 = e.touches[1];
        if (gesture.kind !== "pinch") {
          const scale = typeof nvl.getScale === "function" ? nvl.getScale() : 1;
          const pan = typeof nvl.getPan === "function" ? nvl.getPan() : { x: 0, y: 0 };
          gesture = {
            kind: "pinch",
            startZoom: typeof scale === "number" && scale > 0 ? scale : 1,
            startPan: { x: pan?.x ?? 0, y: pan?.y ?? 0 },
            startMid: touchMidpoint(t0, t1),
            startDistance: Math.max(1, touchDistance(t0, t1)),
          };
          return;
        }
        const rect = container.getBoundingClientRect();
        const dpr = window.devicePixelRatio || 1;
        const limits = typeof nvl.getZoomLimits === "function" ? nvl.getZoomLimits() : null;
        const next = computePinchZoomAndPan({
          startZoom: gesture.startZoom,
          startPan: gesture.startPan,
          startMid: gesture.startMid,
          currentMid: touchMidpoint(t0, t1),
          startDistance: gesture.startDistance,
          currentDistance: touchDistance(t0, t1),
          rect,
          dpr,
          limits,
        });
        nvl.setZoomAndPan?.(next.zoom, next.panX, next.panY);
        setZoomPct(Math.round(next.zoom * 100));
        return;
      }

      if (e.touches.length === 1 && (gesture.kind === "pan" || gesture.kind === "drag")) {
        e.preventDefault();
        const t = e.touches[0];
        const dxPx = t.clientX - gesture.startX;
        const dyPx = t.clientY - gesture.startY;
        if (!gesture.moved && Math.hypot(dxPx, dyPx) > 8) {
          gesture.moved = true;
        }
        if (!gesture.moved) return;

        const scale = typeof nvl.getScale === "function" ? nvl.getScale() : 1;
        const safeZoom = typeof scale === "number" && scale > 0 ? scale : 1;
        const dpr = window.devicePixelRatio || 1;
        const dxWorld = (dxPx / safeZoom) * dpr;
        const dyWorld = (dyPx / safeZoom) * dpr;

        if (gesture.kind === "pan") {
          nvl.setPan?.(gesture.startPan.x - dxWorld, gesture.startPan.y - dyWorld);
        } else {
          nvl.setNodePositions?.(
            [
              {
                id: gesture.nodeId,
                x: gesture.nodeWorldX + dxWorld,
                y: gesture.nodeWorldY + dyWorld,
                pinned: true,
              },
            ],
            true
          );
        }
      }
    };

    const onTouchEnd = (e: TouchEvent) => {
      if (isControlTarget(e.target)) return;
      if (e.touches.length > 0) {
        // Transitioning from 2 fingers to 1 finger: reset to avoid sudden pan jump
        gesture = { kind: "none" };
        return;
      }

      const ended = gesture;
      gesture = { kind: "none" };
      const now = Date.now();

      if (ended.kind === "drag" && !ended.moved) {
        const nvl = nvlRef.current;
        nvl?.deselectAll?.();
        nvl?.addAndUpdateElementsInGraph?.([{ id: ended.nodeId, selected: true }], []);
        const meta = metaRef.current.get(ended.nodeId) ?? {
          id: ended.nodeId,
          label: ended.nodeCaption,
          kind: "node",
          relateKey: toRelateKey(ended.nodeId, exerciseId),
        };
        setClickedNode(meta);
        if (
          lastTap &&
          lastTap.nodeId === ended.nodeId &&
          now - lastTap.time <= 350 &&
          Math.hypot(ended.startX - lastTap.x, ended.startY - lastTap.y) <= 28
        ) {
          lastTap = null;
          expandNodeRef.current(ended.nodeId);
        } else {
          lastTap = { time: now, nodeId: ended.nodeId, x: ended.startX, y: ended.startY };
        }
      } else if (ended.kind === "pan" && !ended.moved) {
        nvlRef.current?.deselectAll?.();
        setClickedNode(null);
        if (
          lastTap &&
          lastTap.nodeId === null &&
          now - lastTap.time <= 350 &&
          Math.hypot(ended.startX - lastTap.x, ended.startY - lastTap.y) <= 28
        ) {
          lastTap = null;
          fitGraphRef.current();
        } else {
          lastTap = { time: now, nodeId: null, x: ended.startX, y: ended.startY };
        }
      }
    };

    const onTouchCancel = () => {
      gesture = { kind: "none" };
    };

    container.addEventListener("touchstart", onTouchStart, { passive: false });
    container.addEventListener("touchmove", onTouchMove, { passive: false });
    container.addEventListener("touchend", onTouchEnd, { passive: false });
    container.addEventListener("touchcancel", onTouchCancel);

    return () => {
      container.removeEventListener("touchstart", onTouchStart);
      container.removeEventListener("touchmove", onTouchMove);
      container.removeEventListener("touchend", onTouchEnd);
      container.removeEventListener("touchcancel", onTouchCancel);
    };
  }, [exerciseId]);

  const activeTargetId =
    mode === "equipment_neighborhood"
      ? selectedTag
      : mode === "envelope_subgraph"
        ? selectedEnvelopeId
        : mode === "pid_sheet_context"
          ? selectedSheet
          : effectiveRequestId;

  // Fetch instant deterministic "What you are seeing" banner whenever subgraph changes
  useEffect(() => {
    if (!queryOutput) return;
    let cancelled = false;
    twinApi
      .explainGraph({
        exercise_id: exerciseId,
        mode,
        target_id: activeTargetId,
        origin_view: originView,
        node_count: baseNvlData.nodes.length,
        edge_count: baseNvlData.rels.length,
        use_ai: false,
      })
      .then((res) => {
        if (!cancelled) setExplain(res);
      })
      .catch(() => {
        // non-fatal
      });
    return () => {
      cancelled = true;
    };
  }, [exerciseId, mode, activeTargetId, originView, baseNvlData.nodes.length, baseNvlData.rels.length, queryOutput]);

  const handleExplainWithAi = async () => {
    setExplainAiLoading(true);
    try {
      const res = await twinApi.explainGraph({
        exercise_id: exerciseId,
        mode,
        target_id: activeTargetId,
        origin_view: originView,
        node_count: nvlData.nodes.length,
        edge_count: nvlData.rels.length,
        use_ai: true,
      });
      setExplain(res);
    } catch {
      // keep existing deterministic summary
    } finally {
      setExplainAiLoading(false);
    }
  };

  const runnableCypher = useMemo(() => {
    if (adhocOutput?.cypher) return adhocOutput.cypher;
    if (!queryOutput?.displayCypher) return "";
    return inlineCypherParams(
      queryOutput.displayCypher,
      mode,
      selectedTag,
      selectedEnvelopeId,
      effectiveRequestId,
      selectedSheet
    );
  }, [adhocOutput, queryOutput, mode, selectedTag, selectedEnvelopeId, effectiveRequestId, selectedSheet]);

  const copyText = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedMsg(`${label} copied to clipboard.`);
      setTimeout(() => setCopiedMsg(null), 2500);
    } catch {
      setCopiedMsg("Copy failed; select and copy the text manually.");
    }
  };

  const nvlOptions = useMemo(
    () => ({
      renderer: "canvas" as const,
      layout: "forceDirected" as const,
      initialZoom: 1.0,
      minZoom: 0.15,
      maxZoom: 6.0,
      disableTelemetry: true,
    }),
    []
  );

  const interactionOptions = useMemo(
    () => ({
      selectOnClick: true,
      drawShadowOnHover: true,
      excludeNodeMargin: true,
    }),
    []
  );

  const mouseEventCallbacks = useMemo(
    () => ({
      onNodeClick: (node: NvlNode) => {
        const meta = metaRef.current.get(node.id);
        setClickedNode(
          meta ?? {
            id: node.id,
            label: String(node.caption ?? node.id),
            kind: "node",
            relateKey: toRelateKey(node.id, exerciseId),
          }
        );
      },
      onNodeDoubleClick: (node: NvlNode) => {
        const meta = metaRef.current.get(node.id);
        setClickedNode(
          meta ?? {
            id: node.id,
            label: String(node.caption ?? node.id),
            kind: "node",
            relateKey: toRelateKey(node.id, exerciseId),
          }
        );
        expandNodeRef.current(node.id);
      },
      onCanvasClick: () => {
        setClickedNode(null);
      },
      onCanvasDoubleClick: () => {
        fitGraphRef.current();
      },
      onHover: true,
      onDrag: true,
      onPan: true,
      onZoomAndPan: (zoom: number) => {
        if (typeof zoom === "number" && Number.isFinite(zoom) && zoom > 0) {
          setZoomPct(Math.round(zoom * 100));
        }
      },
    }),
    [exerciseId]
  );

  return (
    <div>
      <div className="view-header">
        <div>
          <h1 className="view-title">In-browser plant graph (Neo4j NVL)</h1>
          <p className="view-subtitle">
            Explore how work requests connect to equipment, P&amp;ID sheets, valves, and isolation envelopes. Click any node to read its properties and open the source record.
          </p>
        </div>
        <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
          <label style={{ fontSize: "var(--text-sm)", color: "var(--ink-secondary)" }}>
            Query
            <select
              aria-label="Graph query mode"
              value={mode}
              onChange={(e) => setMode(e.target.value as NamedQueryId)}
              style={{ marginLeft: "0.45rem" }}
            >
              <option value="equipment_neighborhood">Equipment neighborhood</option>
              <option value="pid_sheet_context">P&amp;ID sheet context</option>
              <option value="work_request_chain">Work request chain</option>
              <option value="envelope_subgraph">Isolation envelope closure</option>
            </select>
          </label>

          {mode === "pid_sheet_context" && (
            <select
              aria-label="Select P&ID sheet for graph"
              value={selectedSheet}
              onChange={(e) => onSelectSheet(e.target.value)}
            >
              {sheets.map((sh) => (
                <option key={sh.number} value={sh.number}>
                  {sh.number} ({sh.title})
                </option>
              ))}
            </select>
          )}

          {mode === "equipment_neighborhood" && (
            <select
              aria-label="Select equipment for graph"
              value={selectedTag}
              onChange={(e) => onSelectTag(e.target.value)}
            >
              {equipment.map((eq) => (
                <option key={eq.tag} value={eq.tag}>
                  {eq.tag} ({eq.area})
                </option>
              ))}
            </select>
          )}

          {mode === "envelope_subgraph" && (
            <select
              aria-label="Select isolation envelope for graph"
              value={selectedEnvelopeId}
              onChange={(e) => onSelectEnvelope(e.target.value)}
            >
              {envelopes.map((env) => (
                <option key={env.id} value={env.id}>
                  {env.id} ({env.name})
                </option>
              ))}
            </select>
          )}

          {mode === "work_request_chain" && (
            <select
              aria-label="Select work request for graph"
              value={effectiveRequestId}
              onChange={(e) => onSelectRequest(e.target.value)}
            >
              {matchedRequests.slice(0, 80).map((r) => (
                <option key={r.request_id} value={r.request_id}>
                  {r.request_id} ({r.resolved_tag})
                </option>
              ))}
            </select>
          )}

          <button type="button" className="btn-subtle" onClick={() => setNeo4jDrawerOpen(true)}>
            Explore in Neo4j
          </button>
          <button type="button" className="btn-primary" onClick={() => setFullScreen((v) => !v)}>
            {fullScreen ? "Exit full screen" : "Full screen"}
          </button>
        </div>
      </div>

      {location && navigate && onSignIn && (
        <AskTwinDrawer
          view="graph"
          location={location}
          navigate={navigate}
          reads={reads}
          signedIn={signedIn}
          ready={ready}
          sessionKey={sessionKey}
          onSignIn={onSignIn}
          onSelectTag={onSelectTag}
          onSelectRequest={onSelectRequest}
          scopeItems={scopeItems}
          sheet={selectedSheet || null}
          envelope={selectedEnvelopeId || null}
          contextTag={selectedTag || null}
          initialQuestion={initialQuestion}
          onInitialQuestionConsumed={onInitialQuestionConsumed}
        />
      )}

      {/* Instant deterministic "What you are seeing" banner + optional cached AI explanation */}
      {explain && (
        <section className="surface-panel" style={{ marginBottom: "0.9rem", borderLeft: "3px solid var(--accent-code)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "0.75rem", flexWrap: "wrap" }}>
            <div style={{ flex: 1, minWidth: 260 }}>
              <div style={{ fontSize: "var(--text-xs)", color: "var(--accent-code)", fontWeight: 600, marginBottom: 4 }}>
                What you are seeing · {explain.origin_label}
              </div>
              <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-primary)", lineHeight: 1.45 }}>
                {explain.deterministic_summary}
              </p>
              {explain.ai_narrative && (
                <div className="notice ok" style={{ marginTop: "0.55rem", marginBottom: 0, fontSize: "var(--text-xs)" }}>
                  <strong>AI turnaround note{explain.ai_cached ? " (cached)" : ""}:</strong> {explain.ai_narrative}
                </div>
              )}
              {!explain.ai_narrative && explain.access_note && (
                <div className="notice" style={{ marginTop: "0.55rem", marginBottom: 0, fontSize: "var(--text-xs)" }}>
                  {explain.access_note}
                </div>
              )}
            </div>
            <button
              type="button"
              className="btn-subtle"
              disabled={explainAiLoading}
              onClick={() => void handleExplainWithAi()}
            >
              {explainAiLoading ? "Asking AI..." : explain.ai_narrative ? "Refresh AI note" : "Explain with AI"}
            </button>
          </div>
        </section>
      )}

      {workerError && (
        <div className="notice err" role="alert" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem" }}>
          <span>{workerError}</span>
          <button type="button" className="btn-subtle" onClick={() => setSeedNonce((n) => n + 1)}>
            Retry graph load
          </button>
        </div>
      )}

      {onRunTextToCypher && (
        <section
          className="surface-panel"
          aria-label="Text-to-Cypher showcase"
          style={{ marginBottom: "0.9rem", borderLeft: "3px solid #a78bfa" }}
        >
          <div style={{ marginBottom: "0.5rem" }}>
            <h2 className="panel-heading" style={{ margin: 0 }}>
              Graph Query (Text-to-Cypher: English -&gt; Read-Only openCypher -&gt; Relate WASM)
            </h2>
            <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)", marginTop: 2 }}>
              Ask a Unit 5A turnaround question in plain English. Graph Query uses the configured external AI chat endpoint when enabled for an administrator in open-demo mode or a signed-in Issued Account in a private exercise. When live AI is unavailable, disabled, or unconfigured, it translates supported Unit 5A patterns locally. Every query passes read-only syntax validation (LIMIT &lt;= 100) before running in your browser Relate WASM store; unsafe AI output fails closed.
            </div>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const trimmed = textQuestion.trim();
              if (trimmed.length >= 3) onRunTextToCypher(trimmed);
            }}
            style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center", marginBottom: "0.5rem" }}
          >
            <input
              type="text"
              aria-label="Ask Unit 5A graph in plain English"
              className="explore-input"
              style={{ flex: 1, minWidth: 260 }}
              placeholder="Example: Show all boundary valves on ENV-510-02 or PSVs on 510-PID-002..."
              value={textQuestion}
              onChange={(e) => setTextQuestion(e.target.value)}
            />
            <button
              type="submit"
              className="btn-primary"
              disabled={adhocLoading || textQuestion.trim().length < 3}
            >
              {adhocLoading ? "Translating..." : "Run Text-to-Cypher"}
            </button>
          </form>
          <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", alignItems: "center" }}>
            <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)" }}>Try an example:</span>
            {TEXT_TO_CYPHER_EXAMPLES.map((ex) => (
              <button
                key={ex.label}
                type="button"
                className="explore-starter-btn"
                disabled={adhocLoading}
                onClick={() => {
                  setTextQuestion(ex.question);
                  onRunTextToCypher(ex.question);
                }}
              >
                {ex.label}
              </button>
            ))}
          </div>
          {adhocError && (
            <div className="notice err" role="alert" style={{ marginTop: "0.55rem", marginBottom: 0 }}>
              {adhocError}
            </div>
          )}
        </section>
      )}

      {adhocOutput && (
        <section className="surface-panel" style={{ marginBottom: "0.9rem", borderLeft: "3px solid var(--accent-ok)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.5rem" }}>
            <div>
              <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
                <h2 className="panel-heading" style={{ margin: 0 }}>
                  Ad-hoc Relate WASM query result ({adhocOutput.rows.length} rows in {adhocOutput.ms} ms)
                </h2>
                <span className="pill" style={{ fontSize: "var(--text-xs)" }}>
                  {adhocOutput.source === "external_ai"
                    ? `External AI Text-to-Cypher${adhocOutput.cached ? " (cached)" : ""}`
                    : adhocOutput.source === "local_deterministic"
                      ? adhocOutput.fallbackNote
                        ? "Local Text-to-Cypher (fallback)"
                        : "Local Text-to-Cypher"
                      : "Text-to-Cypher"}
                </span>
                <span className="pill" style={{ fontSize: "var(--text-xs)", borderColor: "var(--accent-ok)", color: "var(--accent-ok)" }}>
                  Read-only syntax checked
                </span>
              </div>
              <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)", marginTop: 2 }}>
                Question: &ldquo;{adhocOutput.question}&rdquo; · Executed read-only in local browser WASM store
                {adhocOutput.fallbackNote ? ` · ${adhocOutput.fallbackNote}` : ""}
              </div>
            </div>
            <div style={{ display: "flex", gap: "0.4rem" }}>
              <button
                type="button"
                className="btn-subtle"
                onClick={() => void copyText(adhocOutput.cypher, "Translated Cypher")}
              >
                Copy Cypher
              </button>
              <button type="button" className="btn-subtle" onClick={() => setAdhocOutput(null)}>
                Clear ad-hoc result
              </button>
            </div>
          </div>
          <pre className="cypher-code" style={{ marginBottom: "0.6rem" }}>{adhocOutput.cypher}</pre>
          {adhocOutput.rows.length > 0 ? (
            <div style={{ overflowX: "auto", maxHeight: 240, overflowY: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    {Object.keys(adhocOutput.rows[0]).map((col) => (
                      <th key={col}>{col}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {adhocOutput.rows.slice(0, 25).map((row, i) => (
                    <tr key={i}>
                      {Object.entries(row).map(([k, v]) => {
                        const cellText = typeof v === "object" && v !== null ? JSON.stringify(v) : String(v ?? "");
                        const isTag = typeof v === "string" && knownTagSet.has(v);
                        const isSheet = typeof v === "string" && SHEET_VALUE_RE.test(v);
                        const isEnv = typeof v === "string" && ENV_VALUE_RE.test(v);
                        const isWr = typeof v === "string" && WR_VALUE_RE.test(v);
                        return (
                          <td key={k} className="mono" style={{ fontSize: "var(--text-xs)" }}>
                            {isTag ? (
                              <button
                                type="button"
                                className="btn-subtle"
                                style={{ padding: "1px 6px", fontSize: "var(--text-xs)" }}
                                onClick={() => {
                                  onSelectTag(cellText);
                                  setMode("equipment_neighborhood");
                                }}
                              >
                                {cellText}
                              </button>
                            ) : isSheet ? (
                              <button
                                type="button"
                                className="btn-subtle"
                                style={{ padding: "1px 6px", fontSize: "var(--text-xs)" }}
                                onClick={() => {
                                  onSelectSheet(cellText);
                                  setMode("pid_sheet_context");
                                }}
                              >
                                {cellText}
                              </button>
                            ) : isEnv ? (
                              <button
                                type="button"
                                className="btn-subtle"
                                style={{ padding: "1px 6px", fontSize: "var(--text-xs)" }}
                                onClick={() => {
                                  onSelectEnvelope(cellText);
                                  setMode("envelope_subgraph");
                                }}
                              >
                                {cellText}
                              </button>
                            ) : isWr ? (
                              <button
                                type="button"
                                className="btn-subtle"
                                style={{ padding: "1px 6px", fontSize: "var(--text-xs)" }}
                                onClick={() => onNavigateToTrace(cellText)}
                              >
                                {cellText}
                              </button>
                            ) : (
                              cellText
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)", margin: 0 }}>
              Query executed cleanly and returned 0 matching rows in the local Unit 5A Relate WASM graph.
            </p>
          )}
        </section>
      )}

      <div className="metrics-strip">
        <div>
          <div className="metric-label">Relate WASM store</div>
          <div className="metric-value" style={{ fontSize: "var(--text-body)" }}>
            {stats ? `Relate WASM ready (${stats.nodes} nodes)` : "Seeding in-browser Relate store..."}
          </div>
          <div className="metric-note">
            {stats
              ? `Init ${stats.init_ms} ms · Seed ${stats.seed_ms} ms · Warmup ${stats.warmup_ms} ms`
              : "Fetching /api/v1/graph/export.cypher"}
          </div>
        </div>
        <div>
          <div className="metric-label">Last query execution</div>
          <div className="metric-value" style={{ fontSize: "var(--text-body)" }}>
            {queryOutput ? `${queryOutput.ms} ms (local WASM)` : "Waiting"}
          </div>
          <div className="metric-note">Read-only local graph; write Cypher blocked</div>
        </div>
        <div>
          <div className="metric-label">Selected node</div>
          <div className="metric-value" style={{ fontSize: "var(--text-body)" }}>
            {clickedNode ? clickedNode.label : "Click any node on the canvas"}
          </div>
          <div className="metric-note">
            {clickedNode
              ? "Details and direct links are shown in the Node inspector"
              : "Properties and links open in the right panel"}
          </div>
        </div>
      </div>

      <div
        className={fullScreen ? "" : "split-workspace"}
        style={
          fullScreen
            ? {
                position: "fixed",
                inset: 0,
                zIndex: 900,
                background: "var(--bg-canvas)",
                padding: "1rem",
                display: "flex",
                flexDirection: "column",
              }
            : undefined
        }
      >
        <div
          className="surface-panel"
          style={{
            padding: "0.75rem",
            ...(fullScreen ? { flex: 1, display: "flex", flexDirection: "column", minHeight: 0 } : {}),
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.55rem", flexWrap: "wrap", gap: "0.5rem" }}>
            <div className="plot-legend">
              {[
                { key: "pid_sheet", label: "P&ID sheet", color: "#818cf8" },
                { key: "equipment", label: "Equipment", color: "#38bdf8" },
                { key: "peer_equipment", label: "Peer equip", color: "#60a5fa" },
                { key: "envelope", label: "Envelope", color: "#f59e0b" },
                { key: "valve", label: "Boundary valve", color: "#fbbf24" },
                { key: "psv", label: "PSV", color: "#fb923c" },
                { key: "scope", label: "Scope item", color: "#34d399" },
                { key: "document", label: "Document", color: "#f472b6" },
                { key: "nozzle", label: "Nozzle", color: "#a78bfa" },
              ].map((item) => (
                <span key={item.key} className="legend-item">
                  <span className="legend-swatch" style={{ background: item.color, borderRadius: "50%" }} /> {item.label}
                </span>
              ))}
            </div>
            <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
              {expandedCount > 0 && (
                <button type="button" className="btn-subtle" onClick={handleResetExpanded}>
                  Reset expanded (+{expandedCount})
                </button>
              )}
              <button
                type="button"
                className="btn-subtle"
                onClick={handleFitGraph}
              >
                Fit graph
              </button>
              <button type="button" className="btn-subtle" onClick={() => setNeo4jDrawerOpen(true)}>
                Explore in Neo4j
              </button>
              <button type="button" className="btn-subtle" onClick={() => setFullScreen((v) => !v)}>
                {fullScreen ? "Exit full screen (Esc)" : "Full screen"}
              </button>
            </div>
          </div>

          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: "0.5rem",
              flexWrap: "wrap",
              marginBottom: "0.45rem",
              fontSize: "var(--text-xs)",
              color: "var(--ink-muted)",
            }}
          >
            <span>
              Drag nodes · Drag background to pan · Scroll or pinch to zoom · Double-click or double-tap a node to expand neighbors
            </span>
            {expandStatus && (
              <span style={{ color: "var(--accent-ok)", fontWeight: 500 }} role="status" aria-live="polite">
                {expandStatus}
              </span>
            )}
          </div>

          <div
            ref={canvasWrapRef}
            className="cytoscape-canvas nvl-graph-canvas"
            aria-label="Interactive Neo4j NVL plant graph"
            style={{
              position: "relative",
              background: "#18191b",
              borderRadius: 6,
              overflow: "hidden",
              ...(fullScreen ? { flex: 1, height: "auto", minHeight: 420 } : {}),
            }}
          >
            {nvlData.nodes.length > 0 ? (
              <>
                <InteractiveNvlWrapper
                  ref={nvlRef}
                  nodes={nvlData.nodes}
                  rels={nvlData.rels}
                  nvlOptions={nvlOptions}
                  interactionOptions={interactionOptions}
                  mouseEventCallbacks={mouseEventCallbacks}
                />
                <div
                  className="nvl-zoom-dock"
                  data-nvl-controls="true"
                  role="group"
                  aria-label="Graph zoom and layout controls"
                  onMouseDown={(e) => e.stopPropagation()}
                  onTouchStart={(e) => e.stopPropagation()}
                >
                  <button
                    type="button"
                    className="nvl-zoom-btn"
                    aria-label="Zoom in graph"
                    title="Zoom in"
                    onClick={() => handleZoomBy(1.3)}
                  >
                    +
                  </button>
                  <span className="nvl-zoom-readout" aria-live="polite">
                    {zoomPct}%
                  </span>
                  <button
                    type="button"
                    className="nvl-zoom-btn"
                    aria-label="Zoom out graph"
                    title="Zoom out"
                    onClick={() => handleZoomBy(1 / 1.3)}
                  >
                    -
                  </button>
                  <button
                    type="button"
                    className="nvl-zoom-btn nvl-zoom-btn-text"
                    aria-label="Fit graph to view"
                    title="Fit graph"
                    onClick={handleFitGraph}
                  >
                    Fit
                  </button>
                </div>
              </>
            ) : (
              <div style={{ padding: "2rem", textAlign: "center", color: "var(--ink-muted)" }}>
                {stats ? "No matching nodes in this subgraph." : "Loading Relate WASM graph..."}
              </div>
            )}
          </div>
        </div>

        {!fullScreen && (
          <aside className="surface-panel" aria-label="Node inspector and query details">
            {sortedViewNodes.length > 0 && (
              <div style={{ marginBottom: "0.75rem" }}>
                <label
                  htmlFor="graph-node-picker"
                  style={{ display: "block", fontSize: "var(--text-xs)", color: "var(--ink-muted)", marginBottom: "0.25rem" }}
                >
                  Inspect node in view ({sortedViewNodes.length})
                </label>
                <select
                  id="graph-node-picker"
                  aria-label="Inspect node in view"
                  value={clickedNode?.id ?? ""}
                  onChange={(e) => {
                    const next = nvlData.metaById.get(e.target.value) ?? null;
                    setClickedNode(next);
                    if (next) {
                      nvlRef.current?.deselectAll?.();
                      nvlRef.current?.addAndUpdateElementsInGraph?.([{ id: next.id, selected: true }], []);
                    }
                  }}
                  style={{ width: "100%" }}
                >
                  {!clickedNode && <option value="">Select a node on canvas...</option>}
                  {sortedViewNodes.map((n) => {
                    const kindLabel = NODE_STYLE[n.kind]?.label ?? n.kind;
                    return (
                      <option key={n.id} value={n.id}>
                        {kindLabel} · {n.label}
                      </option>
                    );
                  })}
                </select>
              </div>
            )}
            <GraphNodeInspector
              exerciseId={exerciseId}
              clickedNode={clickedNode}
              nodeLabels={activeNodeProps?.labels ?? []}
              nodeProps={activeNodeProps?.props ?? null}
              propsLoading={nodePropsLoading}
              propsError={nodePropsError}
              scopeItem={clickedNode ? (scopeById.get(clickedNode.label) ?? null) : null}
              equipmentItem={clickedNode ? (equipmentByTag.get(clickedNode.label) ?? null) : null}
              envelopeItem={clickedNode ? (envelopeById.get(clickedNode.label) ?? null) : null}
              sheetItem={clickedNode ? (sheetByNumber.get(clickedNode.label) ?? null) : null}
              expanding={Boolean(clickedNode && expandingNodeId === clickedNode.id)}
              onExpandNeighbors={(id) => void expandNodeById(id)}
              onFocusGraphNode={handleFocusGraphNode}
              onNavigateToPlot={onNavigateToPlot}
              onNavigateToTrace={onNavigateToTrace}
              onNavigateToPid={onNavigateToPid}
              onNavigateToClusters={() => onNavigateToClusters?.()}
              onOpenDocument={(docId) => onOpenDocuments(docId)}
            />
            <hr className="section-divider" />
            <details className="tech-details" open>
              <summary className="tech-details-summary">
                <span>Executed Cypher and parameters</span>
                <span className="tech-details-hint">Technical details</span>
              </summary>
              <div style={{ marginTop: "0.6rem" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, marginBottom: 6 }}>
                  <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>Read-only named query</span>
                  <button
                    type="button"
                    className="btn-subtle"
                    style={{ padding: "2px 8px", fontSize: "var(--text-xs)" }}
                    onClick={() => void copyText(runnableCypher, "Cypher query")}
                  >
                    Copy Cypher
                  </button>
                </div>
                {copiedMsg && (
                  <div className="notice ok" style={{ padding: "0.35rem 0.55rem", fontSize: "var(--text-xs)", marginBottom: 6 }}>
                    {copiedMsg}
                  </div>
                )}
                <pre className="cypher-code">
                  {queryOutput?.displayCypher ?? "Waiting for Relate WASM query..."}
                </pre>
                <dl className="kv-list" style={{ marginTop: "0.6rem" }}>
                  {mode === "equipment_neighborhood" && (
                    <>
                      <dt>$tag</dt>
                      <dd className="mono">{selectedTag}</dd>
                    </>
                  )}
                  {mode === "envelope_subgraph" && (
                    <>
                      <dt>$envelope_id</dt>
                      <dd className="mono">{selectedEnvelopeId}</dd>
                    </>
                  )}
                  {mode === "work_request_chain" && (
                    <>
                      <dt>$request_id</dt>
                      <dd className="mono">{effectiveRequestId}</dd>
                    </>
                  )}
                  {mode === "pid_sheet_context" && (
                    <>
                      <dt>$sheet</dt>
                      <dd className="mono">{selectedSheet}</dd>
                    </>
                  )}
                </dl>
              </div>
            </details>
          </aside>
        )}
        {fullScreen && clickedNode && (
          <aside className="surface-panel graph-fullscreen-inspector" aria-label="Selected node properties">
            <GraphNodeInspector
              exerciseId={exerciseId}
              clickedNode={clickedNode}
              nodeLabels={activeNodeProps?.labels ?? []}
              nodeProps={activeNodeProps?.props ?? null}
              propsLoading={nodePropsLoading}
              propsError={nodePropsError}
              scopeItem={scopeById.get(clickedNode.label) ?? null}
              equipmentItem={equipmentByTag.get(clickedNode.label) ?? null}
              envelopeItem={envelopeById.get(clickedNode.label) ?? null}
              sheetItem={sheetByNumber.get(clickedNode.label) ?? null}
              expanding={expandingNodeId === clickedNode.id}
              onExpandNeighbors={(id) => void expandNodeById(id)}
              onFocusGraphNode={handleFocusGraphNode}
              onNavigateToPlot={(tag) => {
                setFullScreen(false);
                onNavigateToPlot(tag);
              }}
              onNavigateToTrace={(reqId) => {
                setFullScreen(false);
                onNavigateToTrace(reqId);
              }}
              onNavigateToPid={(sheetNo, tag) => {
                setFullScreen(false);
                onNavigateToPid(sheetNo, tag);
              }}
              onNavigateToClusters={() => {
                setFullScreen(false);
                onNavigateToClusters?.();
              }}
              onOpenDocument={(docId) => {
                setFullScreen(false);
                onOpenDocuments(docId);
              }}
            />
          </aside>
        )}
      </div>

      {/* Explore in Neo4j Modal Drawer */}
      {neo4jDrawerOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Explore in Neo4j"
          onClick={() => setNeo4jDrawerOpen(false)}
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 1000,
            background: "rgba(3, 8, 18, 0.72)",
            display: "flex",
            justifyContent: "flex-end",
          }}
        >
          <div
            className="surface-panel"
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "min(540px, 95vw)",
              height: "100%",
              overflowY: "auto",
              borderRadius: 0,
              padding: "1.25rem",
              display: "flex",
              flexDirection: "column",
              gap: "0.85rem",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h2 className="view-title" style={{ margin: 0 }}>Explore in master Neo4j graph</h2>
              <button type="button" className="btn-subtle" onClick={() => setNeo4jDrawerOpen(false)}>
                Close
              </button>
            </div>
            <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--ink-secondary)", lineHeight: 1.5 }}>
              The browser view runs on a read-only Relate WASM snapshot. Copy the ready-to-run Cypher query below to inspect the full master Neo4j 5.26 graph in Neo4j Browser.
            </p>
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <strong style={{ fontSize: "var(--text-sm)" }}>Ready-to-paste Cypher (parameters inlined)</strong>
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => void copyText(runnableCypher, "Runnable Cypher")}
                >
                  Copy Cypher
                </button>
              </div>
              <pre className="cypher-code">{runnableCypher || "MATCH (e:Equipment) RETURN e LIMIT 25"}</pre>
            </div>
            {copiedMsg && <div className="notice ok" style={{ margin: 0, fontSize: "var(--text-xs)" }}>{copiedMsg}</div>}
            <div style={{ padding: "0.75rem", borderRadius: 4, background: "var(--bg-inset)", border: "1px solid var(--border-subtle)" }}>
              <strong style={{ fontSize: "var(--text-sm)", display: "block", marginBottom: 6 }}>
                {isLocalHost ? "Local laptop connection" : "Hosted exe.dev SSH tunnel (port 7474 stays private)"}
              </strong>
              {isLocalHost ? (
                <>
                  <p style={{ margin: "0 0 0.6rem", fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
                    When running the local laptop profile with Neo4j Browser enabled on localhost, open Neo4j Browser directly and paste the Cypher above.
                  </p>
                  <a
                    href="http://localhost:7474"
                    target="_blank"
                    rel="noreferrer"
                    className="btn-primary"
                    style={{ display: "inline-block", textDecoration: "none" }}
                  >
                    Open Neo4j Browser (localhost:7474)
                  </a>
                </>
              ) : (
                <>
                  <p style={{ margin: "0 0 0.5rem", fontSize: "var(--text-xs)", color: "var(--ink-secondary)" }}>
                    Neo4j publishes zero host ports on exe.dev (`docs/hosting.md`). Run this command on your laptop to resolve the Neo4j container address on the Docker bridge network and open an SSH tunnel, then open{" "}
                    <span className="mono">http://localhost:7474</span> and paste the Cypher above:
                  </p>
                  <pre className="cypher-code" style={{ marginBottom: "0.5rem", whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
                    {`NEO4J_IP=$(ssh tar-frozen-work-list.exe.xyz "docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' \\$(docker compose -f /opt/tar-twin/repo/compose.yml ps -q neo4j)") && ssh -L 7474:\${NEO4J_IP}:7474 -L 7687:\${NEO4J_IP}:7687 tar-frozen-work-list.exe.xyz`}
                  </pre>
                  <button
                    type="button"
                    className="btn-subtle"
                    onClick={() =>
                      void copyText(
                        `NEO4J_IP=$(ssh tar-frozen-work-list.exe.xyz "docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' \\$(docker compose -f /opt/tar-twin/repo/compose.yml ps -q neo4j)") && ssh -L 7474:\${NEO4J_IP}:7474 -L 7687:\${NEO4J_IP}:7687 tar-frozen-work-list.exe.xyz`,
                        "SSH tunnel command"
                      )
                    }
                  >
                    Copy SSH tunnel command
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
