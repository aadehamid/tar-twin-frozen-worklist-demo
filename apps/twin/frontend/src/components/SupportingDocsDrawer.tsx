import React, { useEffect, useMemo, useState } from "react";
import { twinApi, twinDocumentFileUrl } from "../api";
import type { SupportingDocumentItem } from "../types";

interface SupportingDocsDrawerProps {
  initialTag?: string;
  initialRequestId?: string;
  initialDocId?: string;
  onClose: () => void;
}

const DOC_TYPE_LABELS: Record<string, string> = {
  email: "Email (.eml)",
  pdf: "Report (.pdf)",
  blinds_list: "Blinds list (.csv)",
  csv: "Blinds list (.csv)",
};

export const SupportingDocsDrawer: React.FC<SupportingDocsDrawerProps> = ({
  initialTag = "",
  initialRequestId = "",
  initialDocId = "",
  onClose,
}) => {
  const [docs, setDocs] = useState<SupportingDocumentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState("");
  const [query, setQuery] = useState(initialDocId ? "" : initialRequestId || initialTag);
  const [selected, setSelected] = useState<SupportingDocumentItem | null>(null);
  const [rawContent, setRawContent] = useState<string | null>(null);
  const [rawLoading, setRawLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    twinApi
      .documents()
      .then((list) => {
        if (cancelled) return;
        setDocs(list);
        if (list.length > 0) {
          const preferred =
            (initialDocId &&
              list.find((d) => d.id.toUpperCase() === initialDocId.toUpperCase())) ||
            (initialRequestId &&
              list.find((d) =>
                d.work_request_ids.some((r) => r.toUpperCase() === initialRequestId.toUpperCase()),
              )) ||
            (initialTag &&
              list.find((d) =>
                d.equipment_tags.some((t) => t.toUpperCase() === initialTag.toUpperCase()),
              )) ||
            list[0];
          setSelected(preferred ?? null);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [initialTag, initialRequestId, initialDocId]);

  useEffect(() => {
    if (!selected || selected.doc_type === "pdf") {
      setRawContent(null);
      return;
    }
    let cancelled = false;
    setRawLoading(true);
    fetch(twinDocumentFileUrl(selected.filename))
      .then((resp) => {
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return resp.text();
      })
      .then((txt) => {
        if (!cancelled) setRawContent(txt);
      })
      .catch(() => {
        if (!cancelled) setRawContent(selected.preview_text || null);
      })
      .finally(() => {
        if (!cancelled) setRawLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selected]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return docs.filter((d) => {
      if (typeFilter && d.doc_type !== typeFilter) return false;
      if (!q) return true;
      return (
        d.title.toLowerCase().includes(q) ||
        d.filename.toLowerCase().includes(q) ||
        d.summary.toLowerCase().includes(q) ||
        d.equipment_tags.some((t) => t.toLowerCase().includes(q)) ||
        d.work_request_ids.some((r) => r.toLowerCase().includes(q)) ||
        (d.change_request_ids || []).some((c) => c.toLowerCase().includes(q))
      );
    });
  }, [docs, typeFilter, query]);

  return (
    <div
      className="modal-backdrop docs-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Unit 5A supporting documents"
      onClick={onClose}
    >
      <div className="docs-drawer-panel" onClick={(e) => e.stopPropagation()}>
        <div className="docs-drawer-header">
          <div>
            <h2 className="view-title" style={{ margin: 0 }}>
              Unit 5A supporting documents (read-only)
            </h2>
            <div style={{ fontSize: "var(--text-sm)", color: "var(--ink-secondary)", marginTop: "0.15rem" }}>
              Outlook emails, engineering and inspection PDFs, 2025 Phase 7 Lookback, and Master Blinds List.
            </div>
          </div>
          <button type="button" className="btn-subtle" onClick={onClose}>
            Close
          </button>
        </div>

        <div className="docs-toolbar">
          <input
            type="search"
            aria-label="Filter supporting documents"
            placeholder="Filter by tag (C-5101, E-5101B, D-5102), WR-5A-xxxx, or keyword..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ flex: "1 1 260px" }}
          />
          <select
            aria-label="Filter by document type"
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
          >
            <option value="">All types ({docs.length})</option>
            <option value="email">Emails (.eml)</option>
            <option value="pdf">Reports (.pdf)</option>
            <option value="blinds_list">Blinds list (.csv)</option>
          </select>
          {query && (
            <button type="button" className="btn-subtle" onClick={() => setQuery("")}>
              Clear
            </button>
          )}
        </div>

        <div className="docs-split">
          <div className="docs-sidebar">
            {loading && <div className="docs-empty">Loading supporting documents...</div>}
            {error && <div className="notice err" style={{ margin: "0.75rem" }}>{error}</div>}
            {!loading && !error && filtered.length === 0 && (
              <div className="docs-empty">No documents match the current filter.</div>
            )}
            {filtered.map((doc) => {
              const active = selected?.filename === doc.filename;
              return (
                <button
                  key={doc.filename}
                  type="button"
                  className={`docs-item ${active ? "active" : ""}`}
                  onClick={() => setSelected(doc)}
                >
                  <div className="docs-item-meta">
                    <span className="tone-code" style={{ fontWeight: 600 }}>
                      {DOC_TYPE_LABELS[doc.doc_type] ?? doc.doc_type}
                    </span>
                    <span className="mono tone-muted">{doc.authored_by}</span>
                  </div>
                  <div className="docs-item-title">{doc.title}</div>
                  <div className="docs-item-summary">{doc.summary}</div>
                  {doc.equipment_tags.length > 0 && (
                    <div className="docs-item-tags mono">
                      {doc.equipment_tags.slice(0, 6).join(", ")}
                      {doc.equipment_tags.length > 6 ? ` +${doc.equipment_tags.length - 6}` : ""}
                    </div>
                  )}
                </button>
              );
            })}
          </div>

          <div className="docs-viewer">
            {!selected ? (
              <div className="docs-empty">Select a supporting document to inspect.</div>
            ) : (
              <>
                <div className="docs-viewer-head">
                  <div>
                    <div style={{ fontWeight: 600, fontSize: "var(--text-body)" }}>{selected.title}</div>
                    <div className="mono" style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)" }}>
                      {selected.filename} · {selected.authored_by}
                    </div>
                  </div>
                  <a
                    className="btn-primary"
                    style={{ textDecoration: "none" }}
                    href={twinDocumentFileUrl(selected.filename)}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Open raw file
                  </a>
                </div>

                {(selected.equipment_tags.length > 0 || selected.work_request_ids.length > 0) && (
                  <div className="docs-tags-bar">
                    {selected.equipment_tags.length > 0 && (
                      <span>
                        <strong>Equipment:</strong>{" "}
                        <span className="mono tone-code">{selected.equipment_tags.join(", ")}</span>
                      </span>
                    )}
                    {selected.work_request_ids.length > 0 && (
                      <span>
                        <strong>Work requests:</strong>{" "}
                        <span className="mono">{selected.work_request_ids.slice(0, 8).join(", ")}</span>
                      </span>
                    )}
                  </div>
                )}

                {selected.doc_type === "pdf" ? (
                  <iframe
                    title={selected.title}
                    src={twinDocumentFileUrl(selected.filename)}
                    className="docs-pdf-iframe"
                  />
                ) : (
                  <pre className="docs-raw-text">
                    {rawLoading ? "Loading file..." : rawContent ?? selected.preview_text}
                  </pre>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
