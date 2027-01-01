import React, { useEffect, useMemo, useState } from "react";
import { twinApi, twinDocumentFileUrl } from "../api";
import type { SupportingDocumentItem } from "../types";
import {
  buildTypeFilterOptions,
  formatPlainTextPreview,
  resolveDocumentFormat,
} from "../utils/supportingDocFormat";

interface SupportingDocsDrawerProps {
  initialTag?: string;
  initialRequestId?: string;
  initialDocId?: string;
  onClose: () => void;
}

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

  const selectedFormat = useMemo(
    () => (selected ? resolveDocumentFormat(selected) : null),
    [selected],
  );

  const typeFilterOptions = useMemo(() => buildTypeFilterOptions(docs), [docs]);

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
    if (!selected || selected.archive_only || !selectedFormat || !selectedFormat.fetchText) {
      setRawContent(null);
      setRawLoading(false);
      return;
    }
    let cancelled = false;
    setRawContent(null);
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
  }, [selected, selectedFormat]);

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

  const renderedPlainText = useMemo(() => {
    if (!selected || !selectedFormat || selectedFormat.renderMode !== "text") return "";
    const text = rawContent ?? selected.preview_text ?? "";
    return formatPlainTextPreview(text, selected.filename);
  }, [selected, selectedFormat, rawContent]);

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
              Unit 5A turnaround documents and offline supporting artifacts.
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
            {typeFilterOptions.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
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
              const fmt = resolveDocumentFormat(doc);
              return (
                <button
                  key={doc.filename}
                  type="button"
                  className={`docs-item ${active ? "active" : ""}`}
                  onClick={() => setSelected(doc)}
                >
                  <div className="docs-item-meta">
                    <span className="tone-code" style={{ fontWeight: 600 }}>
                      {fmt.label}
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
            {!selected || !selectedFormat ? (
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
                  {selected.archive_only ? (
                    <a className="btn-primary" href={twinDocumentFileUrl(selected.filename) + "?archive=true"}
                       download={"archive-unit5a-v1-" + selected.filename}>Download archive copy</a>
                  ) : selectedFormat.isDownloadOnly ? (
                    <a
                      className="btn-primary"
                      style={{ textDecoration: "none" }}
                      href={twinDocumentFileUrl(selected.filename)}
                      download={selected.filename}
                    >
                      Download file
                    </a>
                  ) : (
                    <a
                      className="btn-primary"
                      style={{ textDecoration: "none" }}
                      href={twinDocumentFileUrl(selected.filename)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open raw file
                    </a>
                  )}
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

                {selected.archive_only && <p className="notice warn">{selected.summary}</p>}
                {!selected.archive_only && selectedFormat.renderMode === "pdf" && (
                  <iframe
                    title={selected.title}
                    src={twinDocumentFileUrl(selected.filename)}
                    className="docs-pdf-iframe"
                  />
                )}

                {!selected.archive_only && selectedFormat.renderMode === "sandbox_html" && (
                  rawLoading ? (
                    <div className="docs-empty">Loading offline HTML snapshot...</div>
                  ) : (
                    <iframe
                      title={`Sandboxed preview of ${selected.title}`}
                      sandbox=""
                      srcDoc={rawContent ?? selected.preview_text}
                      className="docs-html-iframe"
                    />
                  )
                )}

                {!selected.archive_only && selectedFormat.renderMode === "text" && (
                  <pre className="docs-raw-text">
                    {rawLoading ? "Loading file..." : renderedPlainText}
                  </pre>
                )}

                {!selected.archive_only && selectedFormat.renderMode === "office_summary" && (
                  <div className="docs-office-card">
                    <div className="docs-office-badge">{selectedFormat.label}</div>
                    <h3 className="docs-office-title">{selected.title}</h3>
                    <p className="docs-office-summary">{selected.summary}</p>
                    <dl className="docs-office-meta">
                      <div>
                        <dt>Filename</dt>
                        <dd className="mono">{selected.filename}</dd>
                      </div>
                      <div>
                        <dt>Authored by</dt>
                        <dd>{selected.authored_by}</dd>
                      </div>
                      <div>
                        <dt>Category</dt>
                        <dd>{selected.category}</dd>
                      </div>
                      {selected.timeline_stage && (
                        <div>
                          <dt>Timeline stage</dt>
                          <dd>{selected.timeline_stage}</dd>
                        </div>
                      )}
                      {selected.authored_at && (
                        <div>
                          <dt>Authored at</dt>
                          <dd className="mono">{selected.authored_at}</dd>
                        </div>
                      )}
                      {selected.sha256 && (
                        <div>
                          <dt>SHA-256</dt>
                          <dd className="mono">{selected.sha256}</dd>
                        </div>
                      )}
                    </dl>
                    {selected.preview_text && (
                      <div className="docs-office-excerpt">
                        <div className="docs-office-excerpt-label">Indexed excerpt</div>
                        <pre className="docs-office-excerpt-pre">{selected.preview_text}</pre>
                      </div>
                    )}
                    <div className="docs-office-actions">
                      <a
                        className="btn-primary"
                        style={{ textDecoration: "none" }}
                        href={twinDocumentFileUrl(selected.filename)}
                        download={selected.filename}
                      >
                        Download {selected.filename}
                      </a>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
