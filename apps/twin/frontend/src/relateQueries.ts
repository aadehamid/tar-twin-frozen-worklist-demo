// Named read-only Cypher queries for the in-browser Relate WASM worker.
// The worker executes ONLY these queries with validated string parameters; arbitrary Cypher is refused.

export type NamedQueryId =
  | "work_request_chain"
  | "equipment_neighborhood"
  | "envelope_subgraph"
  | "pid_sheet_context";

export interface NamedQueryDef {
  id: NamedQueryId;
  label: string;
  params: readonly string[];
  displayCypher: string;
  statements: readonly string[];
}

export const NAMED_QUERIES: Record<NamedQueryId, NamedQueryDef> = {
  work_request_chain: {
    id: "work_request_chain",
    label: "Work request to isolation envelope",
    params: ["request_id"],
    displayCypher: `MATCH (s:ScopeItem {request_id: $request_id})-[:RESOLVES_TO]->(e:Equipment)
OPTIONAL MATCH (e)-[:ON_SHEET]->(sh:PidSheet)
OPTIONAL MATCH (e)-[:HAS_NOZZLE]->(nz:Nozzle)
OPTIONAL MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e)
OPTIONAL MATCH (env)-[:BOUNDED_BY]->(v:Valve)
OPTIONAL MATCH (env)-[:CONTAINS]->(peer:Equipment)<-[:RESOLVES_TO]-(o:ScopeItem)
RETURN s, e, sh, nz, env, v, peer, o`,
    statements: [
      "MATCH (s:ScopeItem {request_id: $request_id})-[:RESOLVES_TO]->(e:Equipment) RETURN s.request_id AS request_id, s.title AS title, s.area AS area, e.tag AS tag, e.description AS description, e.sheet AS sheet",
      "MATCH (s:ScopeItem {request_id: $request_id})-[:RESOLVES_TO]->(e:Equipment)-[:HAS_NOZZLE]->(nz:Nozzle) RETURN DISTINCT nz.sub_tag AS sub_tag",
      "MATCH (s:ScopeItem {request_id: $request_id})-[:RESOLVES_TO]->(e:Equipment)<-[:CONTAINS]-(env:IsolationEnvelope) RETURN DISTINCT env.id AS env_id, env.name AS env_name",
      "MATCH (s:ScopeItem {request_id: $request_id})-[:RESOLVES_TO]->(e:Equipment)<-[:CONTAINS]-(env:IsolationEnvelope)-[:BOUNDED_BY]->(v:Valve) RETURN DISTINCT env.id AS env_id, v.tag AS valve_tag",
      "MATCH (s:ScopeItem {request_id: $request_id})-[:RESOLVES_TO]->(e:Equipment)<-[:CONTAINS]-(env:IsolationEnvelope)-[:CONTAINS]->(peer:Equipment)<-[:RESOLVES_TO]-(o:ScopeItem) WHERE o.request_id <> s.request_id RETURN DISTINCT peer.tag AS peer_tag, o.request_id AS peer_request, o.title AS peer_title",
      "MATCH (s:ScopeItem {request_id: $request_id})-[:RESOLVES_TO]->(e:Equipment)-[:ON_SHEET]->(sh:PidSheet) RETURN DISTINCT sh.number AS sheet_number, sh.title AS sheet_title",
    ],
  },
  equipment_neighborhood: {
    id: "equipment_neighborhood",
    label: "Equipment isolation and scope neighborhood",
    params: ["tag"],
    displayCypher: `MATCH (e:Equipment {tag: $tag})
OPTIONAL MATCH (e)-[:ON_SHEET]->(sh:PidSheet)
OPTIONAL MATCH (d:Document)-[:DOCUMENTS_ASSET]->(e)
OPTIONAL MATCH (e)-[:HAS_NOZZLE]->(nz:Nozzle)
OPTIONAL MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e)
OPTIONAL MATCH (env)-[:BOUNDED_BY]->(v:Valve)
OPTIONAL MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e)
RETURN e, sh, d, nz, env, v, s`,
    statements: [
      "MATCH (e:Equipment {tag: $tag}) RETURN e.tag AS tag, e.description AS description, e.area AS area, e.sheet AS sheet, e.equipment_class AS equipment_class",
      "MATCH (e:Equipment {tag: $tag})-[:HAS_NOZZLE]->(nz:Nozzle) RETURN DISTINCT nz.sub_tag AS sub_tag",
      "MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e:Equipment {tag: $tag}) RETURN DISTINCT env.id AS env_id, env.name AS env_name",
      "MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e:Equipment {tag: $tag}), (env)-[:BOUNDED_BY]->(v:Valve) RETURN DISTINCT env.id AS env_id, v.tag AS valve_tag",
      "MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment {tag: $tag}) RETURN s.request_id AS request_id, s.title AS title, s.ript AS ript, s.estimate_hours AS hours",
      "MATCH (e:Equipment {tag: $tag})<-[:CONTAINS]-(env:IsolationEnvelope)-[:CONTAINS]->(peer:Equipment) WHERE peer.tag <> $tag RETURN DISTINCT env.id AS env_id, peer.tag AS peer_tag, peer.description AS peer_desc",
      "MATCH (e:Equipment {tag: $tag})-[:ON_SHEET]->(sh:PidSheet) RETURN DISTINCT sh.number AS sheet_number, sh.title AS sheet_title",
      "MATCH (d:Document)-[:DOCUMENTS_ASSET]->(e:Equipment {tag: $tag}) RETURN DISTINCT d.id AS doc_id, d.title AS doc_title, d.doc_type AS doc_type",
    ],
  },
  envelope_subgraph: {
    id: "envelope_subgraph",
    label: "Isolation envelope closure",
    params: ["envelope_id"],
    displayCypher: `MATCH (env:IsolationEnvelope {id: $envelope_id})-[:CONTAINS]->(e:Equipment)
OPTIONAL MATCH (env)-[:BOUNDED_BY]->(v:Valve)
OPTIONAL MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e)
RETURN env, e, v, s`,
    statements: [
      "MATCH (env:IsolationEnvelope {id: $envelope_id})-[:CONTAINS]->(e:Equipment) RETURN env.id AS env_id, env.name AS env_name, e.tag AS tag, e.description AS description, e.area AS area, e.sheet AS sheet",
      "MATCH (env:IsolationEnvelope {id: $envelope_id})-[:BOUNDED_BY]->(v:Valve) RETURN DISTINCT v.tag AS valve_tag",
      "MATCH (env:IsolationEnvelope {id: $envelope_id})-[:CONTAINS]->(e:Equipment)<-[:RESOLVES_TO]-(s:ScopeItem) RETURN e.tag AS tag, s.request_id AS request_id, s.title AS title, s.estimate_hours AS hours",
    ],
  },
  pid_sheet_context: {
    id: "pid_sheet_context",
    label: "P&ID sheet context (assets, envelopes, peer sheets, docs)",
    params: ["sheet"],
    displayCypher: `MATCH (sh:PidSheet {number: $sheet})
OPTIONAL MATCH (e:Equipment)-[:ON_SHEET]->(sh)
OPTIONAL MATCH (env:IsolationEnvelope)-[:SPANS_SHEET]->(sh)
OPTIONAL MATCH (sh)-[c:CONNECTS_TO_SHEET]->(peer:PidSheet)
OPTIONAL MATCH (d:Document)-[:DOCUMENTS_SHEET]->(sh)
OPTIONAL MATCH (psv:ReliefValve)-[:ON_SHEET]->(sh)
OPTIONAL MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e)
RETURN sh, e, env, peer, d, psv, s`,
    statements: [
      "MATCH (sh:PidSheet {number: $sheet}) RETURN sh.number AS sheet_number, sh.title AS sheet_title",
      "MATCH (e:Equipment)-[:ON_SHEET]->(sh:PidSheet {number: $sheet}) RETURN DISTINCT e.tag AS tag, e.description AS description, e.area AS area",
      "MATCH (env:IsolationEnvelope)-[:SPANS_SHEET]->(sh:PidSheet {number: $sheet}) RETURN DISTINCT env.id AS env_id, env.name AS env_name",
      "MATCH (sh:PidSheet {number: $sheet})-[c:CONNECTS_TO_SHEET]->(peer:PidSheet) RETURN DISTINCT peer.number AS peer_sheet, c.via_opc AS via_opc",
      "MATCH (d:Document)-[:DOCUMENTS_SHEET]->(sh:PidSheet {number: $sheet}) RETURN DISTINCT d.id AS doc_id, d.title AS doc_title, d.doc_type AS doc_type",
      "MATCH (psv:ReliefValve)-[:ON_SHEET]->(sh:PidSheet {number: $sheet}) RETURN DISTINCT psv.tag AS psv_tag",
      "MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment)-[:ON_SHEET]->(sh:PidSheet {number: $sheet}) RETURN e.tag AS tag, s.request_id AS request_id, s.title AS title, s.estimate_hours AS hours",
    ],
  },
};

export function runNamedQuery(
  db: { execute: (cypher: string, params: string | null) => string },
  name: string,
  params: Record<string, unknown>
): Record<string, unknown>[][] {
  if (!Object.prototype.hasOwnProperty.call(NAMED_QUERIES, name)) {
    throw new Error(`Refused unknown query: ${String(name).slice(0, 40)}`);
  }
  const q = NAMED_QUERIES[name as NamedQueryId];
  const keys = Object.keys(params || {}).sort();
  const expected = [...q.params].sort();
  if (JSON.stringify(keys) !== JSON.stringify(expected)) {
    throw new Error(`Query ${name} requires exact params: ${q.params.join(", ")}`);
  }
  for (const k of keys) {
    if (typeof params[k] !== "string") {
      throw new Error(`Parameter ${k} must be a string`);
    }
  }
  const paramJson = JSON.stringify(params);
  return q.statements.map((stmt) => {
    const parsed = JSON.parse(db.execute(stmt, paramJson)) as { error?: string | null; rows?: Record<string, unknown>[] };
    if (parsed.error != null) {
      throw new Error(`${name}: ${parsed.error}`);
    }
    return parsed.rows ?? [];
  });
}

const FORBIDDEN_CYPHER_RE =
  /\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|ALTER|CALL|LOAD|FOREACH|UNWIND|UNION|USING|YIELD|FINISH|SUBQUERY|SHOW|USE|GRANT|REVOKE|DENY|START|INDEX|CONSTRAINT|PERIODIC|TRANSACTIONS|APOC|PROFILE|EXPLAIN|TERMINATE)\b/i;
const STRING_LITERAL_RE = /'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"/g;
const LIMIT_ANY_RE = /\bLIMIT\s+([^\s,]+)/gi;
const LIMIT_TAIL_RE = /\bLIMIT\s+(\d+)\s*$/i;
const RANGE_CALL_RE = /\brange\s*\(/i;

function capLimitsOutsideLiterals(text: string): string {
  const parts: string[] = [];
  let last = 0;
  for (const match of text.matchAll(STRING_LITERAL_RE)) {
    const start = match.index ?? 0;
    const chunk = text
      .slice(last, start)
      .replace(/\bLIMIT\s+(\d+)\b/gi, (_, digits: string) => `LIMIT ${Math.max(1, Math.min(100, Number(digits)))}`);
    parts.push(chunk, match[0]);
    last = start + match[0].length;
  }
  parts.push(
    text
      .slice(last)
      .replace(/\bLIMIT\s+(\d+)\b/gi, (_, digits: string) => `LIMIT ${Math.max(1, Math.min(100, Number(digits)))}`)
  );
  return parts.join("");
}

export function validateReadonlyCypher(raw: string): string {
  const cleaned = (raw || "").trim();
  if (!cleaned) throw new Error("Read-only Cypher query cannot be empty");
  if (cleaned.length > 1200) throw new Error("Read-only Cypher query exceeds 1,200 character limit");
  if (cleaned.includes("//") || cleaned.includes("/*") || cleaned.includes("*/")) {
    throw new Error("Comments are not allowed in ad-hoc Cypher");
  }
  const skeleton = cleaned.replace(STRING_LITERAL_RE, " '' ");
  if (skeleton.includes("`")) throw new Error("Backtick-escaped identifiers are not allowed in ad-hoc Cypher");
  if (skeleton.includes(";")) throw new Error("Multiple Cypher statements are not allowed");
  const collapsed = skeleton.replace(/\s+/g, " ").trim();
  if (!/^(OPTIONAL\s+)?MATCH\b/i.test(collapsed)) {
    throw new Error("Ad-hoc Cypher must start with MATCH or OPTIONAL MATCH");
  }
  if (!/\bRETURN\b/i.test(collapsed)) {
    throw new Error("Ad-hoc Cypher must include RETURN");
  }
  const forb = FORBIDDEN_CYPHER_RE.exec(skeleton);
  if (forb) throw new Error(`Disallowed Cypher keyword: ${forb[1].toUpperCase()}`);
  if (RANGE_CALL_RE.test(skeleton)) throw new Error("range() expressions are not allowed in ad-hoc Cypher");
  if (/\bdb\./i.test(skeleton)) throw new Error("Database procedure calls are not allowed");

  for (const m of skeleton.matchAll(LIMIT_ANY_RE)) {
    if (!/^\d+$/.test(m[1])) {
      throw new Error(`Non-literal LIMIT expression is not allowed: ${m[1]}`);
    }
  }

  let normalized = capLimitsOutsideLiterals(cleaned.replace(/\r?\n/g, " ").trim());
  if (!LIMIT_TAIL_RE.test(normalized)) {
    normalized = `${normalized} LIMIT 50`;
  }
  return normalized;
}

export interface NodeNeighborRow {
  target_key: string;
  target_labels: string[];
  rel_type: string;
  direction: "out" | "in";
  tag?: string | null;
  id?: string | null;
  number?: string | null;
  request_id?: string | null;
  sub_tag?: string | null;
  code?: string | null;
}

export interface NodeNeighborsResult {
  neighbors: NodeNeighborRow[];
  truncatedOut: boolean;
  truncatedIn: boolean;
  limitPerDirection: number;
}

export interface NodePropertiesResult {
  nodeKey: string;
  labels: string[];
  props: Record<string, unknown>;
}

const NODE_PROPS_CYPHER =
  "MATCH (n {key: $node_key}) RETURN labels(n) AS labels, properties(n) AS props LIMIT 1";

export function runNodePropertiesQuery(
  db: { execute: (cypher: string, params: string | null) => string },
  nodeKey: string
): NodePropertiesResult {
  if (typeof nodeKey !== "string" || !NODE_KEY_RE.test(nodeKey)) {
    throw new Error("Invalid node_key parameter for property lookup");
  }
  const parsed = JSON.parse(db.execute(NODE_PROPS_CYPHER, JSON.stringify({ node_key: nodeKey }))) as {
    error?: string | null;
    rows?: { labels?: string[]; props?: Record<string, unknown> }[];
  };
  if (parsed.error != null) {
    throw new Error(`get_node_props: ${parsed.error}`);
  }
  const row = parsed.rows?.[0];
  return {
    nodeKey,
    labels: Array.isArray(row?.labels) ? row.labels : [],
    props: row?.props && typeof row.props === "object" ? row.props : {},
  };
}

export const EXPAND_DIRECTION_LIMIT = 30;
// Admits real piping-segment inch marks (e.g. pipe:8"-P-5101-15A1); parameter is JSON-bound, never interpolated
export const NODE_KEY_RE = /^[A-Za-z0-9_.:/"-]{1,120}$/;

const EXPAND_OUT_CYPHER =
  "MATCH (n {key: $node_key})-[r]->(m) " +
  "WHERE NOT m:PlotPosition AND NOT m:PlotPlanMeta " +
  "RETURN m.key AS target_key, labels(m) AS target_labels, type(r) AS rel_type, " +
  "m.tag AS tag, m.id AS id, m.number AS number, m.request_id AS request_id, m.sub_tag AS sub_tag, m.code AS code " +
  `LIMIT ${EXPAND_DIRECTION_LIMIT + 1}`;

const EXPAND_IN_CYPHER =
  "MATCH (m)-[r]->(n {key: $node_key}) " +
  "WHERE NOT m:PlotPosition AND NOT m:PlotPlanMeta " +
  "RETURN m.key AS target_key, labels(m) AS target_labels, type(r) AS rel_type, " +
  "m.tag AS tag, m.id AS id, m.number AS number, m.request_id AS request_id, m.sub_tag AS sub_tag, m.code AS code " +
  `LIMIT ${EXPAND_DIRECTION_LIMIT + 1}`;

export function runNodeNeighborsQuery(
  db: { execute: (cypher: string, params: string | null) => string },
  nodeKey: string
): NodeNeighborsResult {
  if (typeof nodeKey !== "string" || !NODE_KEY_RE.test(nodeKey)) {
    throw new Error("Invalid node_key parameter for neighbor expansion");
  }
  const paramJson = JSON.stringify({ node_key: nodeKey });
  const runDir = (cypher: string, direction: "out" | "in"): { rows: NodeNeighborRow[]; truncated: boolean } => {
    const parsed = JSON.parse(db.execute(cypher, paramJson)) as {
      error?: string | null;
      rows?: Omit<NodeNeighborRow, "direction">[];
    };
    if (parsed.error != null) {
      throw new Error(`expand_node (${direction}): ${parsed.error}`);
    }
    const rawRows = parsed.rows ?? [];
    const truncated = rawRows.length > EXPAND_DIRECTION_LIMIT;
    const valid = rawRows
      .slice(0, EXPAND_DIRECTION_LIMIT)
      .filter((r) => typeof r.target_key === "string" && r.target_key.length > 0);
    return {
      rows: valid.map((r) => ({ ...r, direction })),
      truncated,
    };
  };
  const outDir = runDir(EXPAND_OUT_CYPHER, "out");
  const inDir = runDir(EXPAND_IN_CYPHER, "in");
  return {
    neighbors: [...outDir.rows, ...inDir.rows],
    truncatedOut: outDir.truncated,
    truncatedIn: inDir.truncated,
    limitPerDirection: EXPAND_DIRECTION_LIMIT,
  };
}

export function runAdhocReadonlyQuery(
  db: { execute: (cypher: string, params: string | null) => string },
  rawCypher: string
): { cypher: string; rows: Record<string, unknown>[] } {
  const safeCypher = validateReadonlyCypher(rawCypher);
  const parsed = JSON.parse(db.execute(safeCypher, null)) as { error?: string | null; rows?: Record<string, unknown>[] };
  if (parsed.error != null) {
    throw new Error(`Relate WASM query error: ${parsed.error}`);
  }
  return { cypher: safeCypher, rows: parsed.rows ?? [] };
}
