import { twinDocumentFileUrl } from "../api";
import type { DecisionData } from "../decisionData";
import type { Navigate, PlannerLocation } from "../plannerLocation";
import type { ScopeItem } from "../types";

export interface DecisionProps {
  reads: DecisionData;
  signedIn: boolean;
  onSignIn: () => void;
  location: PlannerLocation;
  navigate: Navigate;
  onSelectTag: (tag: string) => void;
  scopeItems: ScopeItem[];
  onSelectRequest: (request: string) => void;
}

export const number = (n: number) => n.toLocaleString("en-US");
export const usd = (n: number) => (n < 0 ? "−" : "") + "$" + number(Math.abs(n));
export const signed = (n: number, dollars = false) =>
  (n < 0 ? "−" : n > 0 ? "+" : "") + (dollars ? "$" : "") + number(Math.abs(n));
export const day = (stamp?: string | null, year = false) => stamp
  ? new Date(stamp).toLocaleDateString("en-US", { year: year ? "numeric" : undefined, month: "short", day: "numeric", timeZone: "UTC" })
  : "Unknown";
export const label = (s: string) => s.replaceAll("_", " ");

export function Source({ reads, id, page, name }: { reads: DecisionData; id: string; page: number; name: string }) {
  const item = reads.documents.find((doc) => doc.id === id);
  if (item?.archive_only) return (
    <a className="page-source" href={twinDocumentFileUrl(item.filename) + "?archive=true"} download title={item.title}>
      {name}, page {page} · Download archive
    </a>
  );
  return item
    ? <a className="page-source" href={twinDocumentFileUrl(item.filename) + "#page=" + page} target="_blank"
        rel="noopener noreferrer" title={item.title}>{name}, page {page}<span aria-hidden="true"> ↗</span></a>
    : <span className="subtle">{name} · page {page} unavailable</span>;
}

export function Loading({ name, read }: { name: string; read: { error?: string; retry: () => void } }) {
  return read.error
    ? <div role="alert" className="notice warn">Could not load {name}. <button type="button" onClick={read.retry}>Retry</button></div>
    : <div role="status" className="loading-evidence">Reading {name}…</div>;
}

export function Requests({ ids, onPick }: { ids: string[]; onPick: (id: string) => void }) {
  return <div className="request-links">{ids.map((id) =>
    <button type="button" title={id} aria-label={id} key={id} onClick={() => onPick(id)}>{id.split("-").pop()}</button>)}</div>;
}
