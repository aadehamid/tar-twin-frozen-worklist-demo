import { Dialog } from "./Dialog";
import React, { useEffect, useMemo, useState } from "react";
import { SupportingDocumentItem, apiFetch, documentFileUrl } from "./api";
import {
  buildTypeFilterOptions,
  formatPlainTextPreview,
  resolveDocumentFormat,
} from "./supportingDocFormat";

interface SupportingDocsDrawerProps {
  token: string | null;
  initialTag?: string;
  initialRequestId?: string;
  onClose: () => void;
}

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

  const selectedFormat = useMemo(
    () => (selected ? resolveDocumentFormat(selected) : null),
    [selected],
  );

  const typeFilterOptions = useMemo(() => buildTypeFilterOptions(docs), [docs]);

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
    if (!selected || selected.archive_only || !selectedFormat || !selectedFormat.fetchText) {
      setRawContent(null);
      setRawLoading(false);
      return;
    }
    let cancelled = false;
    async function loadRaw() {
      setRawContent(null);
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
    <Dialog className="drawer-backdrop" label="Supporting documents viewer" onClose={onClose}>
      <div className="drawer docs-drawer">
        <div className="drawer-header">
          <div>
            <h2 className="panel-title">Supporting documents (read-only)</h2>
            <p className="panel-subtitle">
              Unit 5A turnaround documents and offline supporting artifacts.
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
            {typeFilterOptions.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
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
              const fmt = resolveDocumentFormat(doc);
              return (
                <button
                  key={doc.filename}
                  type="button"
                  className={`doc-list-item ${active ? "active" : ""}`}
                  onClick={() => setSelected(doc)}
                >
                  <div className="doc-item-head">
                    <span className="doc-kind-label">{fmt.label}</span>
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
            {!selected || !selectedFormat ? (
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
                  {selected.archive_only ? (
                    <a className="btn btn-sm btn-primary" href={documentFileUrl(selected.filename) + "?archive=true"}
                       download={"archive-unit5a-v1-" + selected.filename}>Download archive copy</a>
                  ) : selectedFormat.isDownloadOnly ? (
                    <a
                      className="btn btn-sm btn-primary"
                      href={documentFileUrl(selected.filename)}
                      download={selected.filename}
                    >
                      Download file
                    </a>
                  ) : (
                    <a
                      className="btn btn-sm btn-primary"
                      href={documentFileUrl(selected.filename)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open raw file
                    </a>
                  )}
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

                {selected.archive_only && <p className="notice warn">{selected.summary}</p>}
                {!selected.archive_only && selectedFormat.renderMode === "pdf" && (
                  <div className="docs-pdf-wrap">
                    <iframe
                      title={selected.title}
                      src={documentFileUrl(selected.filename)}
                      className="docs-pdf-frame"
                    />
                  </div>
                )}

                {!selected.archive_only && selectedFormat.renderMode === "sandbox_html" && (
                  <div className="docs-pdf-wrap">
                    {rawLoading ? (
                      <div className="docs-empty">Loading offline HTML snapshot...</div>
                    ) : (
                      <iframe
                        title={`Sandboxed preview of ${selected.title}`}
                        sandbox=""
                        srcDoc={rawContent ?? selected.preview_text}
                        className="docs-html-iframe"
                      />
                    )}
                  </div>
                )}

                {!selected.archive_only && selectedFormat.renderMode === "text" && (
                  <pre className="docs-raw-pre">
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
                        className="btn btn-sm btn-primary"
                        href={documentFileUrl(selected.filename)}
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
    </Dialog>
  );
};
