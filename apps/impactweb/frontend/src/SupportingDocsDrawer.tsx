import React, { useEffect, useMemo, useState } from "react";
import { SupportingDocumentItem, apiFetch, documentFileUrl } from "./api";

interface SupportingDocsDrawerProps {
  token: string | null;
  initialTag?: string;
  initialRequestId?: string;
  onClose: () => void;
}

const DOC_TYPE_LABELS: Record<string, string> = {
  email: "Email (.eml)",
  pdf: "Report (.pdf)",
  blinds_list: "Blinds list (.csv)",
  csv: "Blinds list (.csv)",
};

export const SupportingDocsDrawer: React.FC<SupportingDocsDrawerProps> = ({
  token,
  initialTag = "",
  initialRequestId = "",
  onClose,
}) => {
  const [docs, setDocs] = useState<SupportingDocumentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState<string>("");
  const [query, setQuery] = useState<string>(initialRequestId || initialTag);
  const [selected, setSelected] = useState<SupportingDocumentItem | null>(null);
  const [rawContent, setRawContent] = useState<string | null>(null);
  const [rawLoading, setRawLoading] = useState(false);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const list = await apiFetch<SupportingDocumentItem[]>("/api/v1/documents", token);
        if (cancelled) return;
        setDocs(list);
        if (list.length > 0) {
          const preferred =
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
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Could not load supporting documents");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [token, initialTag, initialRequestId]);

  useEffect(() => {
    if (!selected || selected.doc_type === "pdf") {
      setRawContent(null);
      return;
    }
    let cancelled = false;
    async function loadRaw() {
      setRawLoading(true);
      try {
        const resp = await fetch(documentFileUrl(selected!.filename));
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const text = await resp.text();
        if (!cancelled) setRawContent(text);
      } catch {
        if (!cancelled) setRawContent(selected?.preview_text || null);
      } finally {
        if (!cancelled) setRawLoading(false);
      }
    }
    void loadRaw();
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
    <div className="drawer-backdrop" onClick={onClose}>
      <div
        className="drawer docs-drawer"
        role="dialog"
        aria-modal="true"
        aria-label="Supporting documents viewer"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-header">
          <div>
            <h2 className="panel-title">Supporting documents (read-only)</h2>
            <p className="panel-subtitle">
              Unit 5A turnaround emails, engineering and inspection PDFs, and the Master Blinds List.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose}>
            Close
          </button>
        </div>

        <div className="toolbar">
          <input
            type="search"
            className="input search-input"
            aria-label="Filter supporting documents"
            placeholder="Filter by tag (C-5101, E-5101B), WR-5A-xxxx, or keyword..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <select
            aria-label="Filter by document type"
            className="select"
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
          >
            <option value="">All types ({docs.length})</option>
            <option value="email">Emails (.eml)</option>
            <option value="pdf">Reports (.pdf)</option>
            <option value="blinds_list">Blinds list (.csv)</option>
          </select>
          {query && (
            <button type="button" className="btn btn-sm" onClick={() => setQuery("")}>
              Clear
            </button>
          )}
        </div>

        <div className="docs-layout">
          <div className="docs-list">
            {loading && <div className="docs-empty">Loading supporting documents...</div>}
            {error && <div className="docs-empty status-rejected">{error}</div>}
            {!loading && !error && filtered.length === 0 && (
              <div className="docs-empty">No supporting documents match the current filter.</div>
            )}
            {filtered.map((doc) => {
              const active = selected?.filename === doc.filename;
              return (
                <button
                  key={doc.filename}
                  type="button"
                  className={`doc-list-item ${active ? "active" : ""}`}
                  onClick={() => setSelected(doc)}
                >
                  <div className="doc-item-head">
                    <span className="doc-kind-label">{DOC_TYPE_LABELS[doc.doc_type] ?? doc.doc_type}</span>
                    <span className="mono doc-author">{doc.authored_by}</span>
                  </div>
                  <div className="doc-item-title">{doc.title}</div>
                  <div className="doc-item-summary">{doc.summary}</div>
                  {doc.equipment_tags.length > 0 && (
                    <div className="doc-item-tags mono">
                      {doc.equipment_tags.slice(0, 5).join(", ")}
                      {doc.equipment_tags.length > 5 ? ` +${doc.equipment_tags.length - 5}` : ""}
                    </div>
                  )}
                </button>
              );
            })}
          </div>

          <div className="docs-preview">
            {!selected ? (
              <div className="docs-empty">Select a document to preview its contents.</div>
            ) : (
              <>
                <div className="docs-preview-head">
                  <div>
                    <div className="doc-preview-title">{selected.title}</div>
                    <div className="field-hint mono">
                      {selected.filename} · {selected.authored_by}
                    </div>
                  </div>
                  <a
                    className="btn btn-sm btn-primary"
                    href={documentFileUrl(selected.filename)}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Open raw file
                  </a>
                </div>

                {(selected.equipment_tags.length > 0 || selected.work_request_ids.length > 0) && (
                  <div className="docs-meta-strip">
                    {selected.equipment_tags.length > 0 && (
                      <span>
                        <strong>Equipment:</strong>{" "}
                        <span className="mono">{selected.equipment_tags.join(", ")}</span>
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
                  <div className="docs-pdf-wrap">
                    <iframe
                      title={selected.title}
                      src={documentFileUrl(selected.filename)}
                      className="docs-pdf-frame"
                    />
                  </div>
                ) : (
                  <pre className="docs-raw-pre">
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
