export type DocumentRenderMode = "pdf" | "text" | "sandbox_html" | "office_summary";

export interface SupportingDocLike {
  filename: string;
  doc_type: string;
  file_format?: string;
}

export interface ResolvedDocumentFormat {
  renderMode: DocumentRenderMode;
  fetchText: boolean;
  isDownloadOnly: boolean;
  label: string;
  extension: string;
}

export interface TypeFilterOption {
  value: string;
  label: string;
}

const KNOWN_TYPE_LABELS: Record<string, string> = {
  email: "Email (.eml)",
  eml: "Email (.eml)",
  pdf: "Report (.pdf)",
  blinds_list: "Blinds list (.csv)",
  csv: "Table (.csv)",
  vtt: "Transcript (.vtt)",
  json: "Data (.json)",
  plotly_html: "Plotly snapshot (.html)",
  html: "HTML snapshot (.html)",
  docx: "Word report (.docx)",
  pptx: "Slide deck (.pptx)",
  xlsx: "Spreadsheet (.xlsx)",
};

const TEXT_EXTENSIONS = new Set([".eml", ".csv", ".vtt", ".json", ".txt", ".md"]);
const HTML_EXTENSIONS = new Set([".html", ".htm"]);
const OFFICE_EXTENSIONS = new Set([".docx", ".pptx", ".xlsx"]);

function extractExtension(filename: string): string {
  const lower = filename.trim().toLowerCase();
  const idx = lower.lastIndexOf(".");
  return idx >= 0 ? lower.slice(idx) : "";
}

export function resolveDocumentFormat(doc: SupportingDocLike): ResolvedDocumentFormat {
  const ext = extractExtension(doc.filename);
  const dtype = (doc.doc_type || "").trim().toLowerCase();
  const fmt = (doc.file_format || "").trim().toLowerCase();
  const fallbackLabel = KNOWN_TYPE_LABELS[dtype] ?? KNOWN_TYPE_LABELS[fmt] ?? (ext ? `File (${ext})` : dtype || "Document");

  if (ext === ".pdf" || dtype === "pdf" || fmt === "pdf") {
    return {
      renderMode: "pdf",
      fetchText: false,
      isDownloadOnly: false,
      label: KNOWN_TYPE_LABELS[dtype] ?? KNOWN_TYPE_LABELS.pdf,
      extension: ext || ".pdf",
    };
  }

  if (HTML_EXTENSIONS.has(ext) || dtype === "plotly_html" || dtype === "html" || fmt === "plotly_html") {
    return {
      renderMode: "sandbox_html",
      fetchText: true,
      isDownloadOnly: false,
      label: KNOWN_TYPE_LABELS[dtype] ?? KNOWN_TYPE_LABELS.plotly_html,
      extension: ext || ".html",
    };
  }

  if (TEXT_EXTENSIONS.has(ext)) {
    const extKey = ext.slice(1);
    return {
      renderMode: "text",
      fetchText: true,
      isDownloadOnly: false,
      label: KNOWN_TYPE_LABELS[dtype] ?? KNOWN_TYPE_LABELS[extKey] ?? fallbackLabel,
      extension: ext,
    };
  }

  if (OFFICE_EXTENSIONS.has(ext) || dtype === "docx" || dtype === "pptx" || dtype === "xlsx") {
    const extKey = ext ? ext.slice(1) : dtype;
    return {
      renderMode: "office_summary",
      fetchText: false,
      isDownloadOnly: true,
      label: KNOWN_TYPE_LABELS[dtype] ?? KNOWN_TYPE_LABELS[extKey] ?? fallbackLabel,
      extension: ext || `.${extKey}`,
    };
  }

  return {
    renderMode: "office_summary",
    fetchText: false,
    isDownloadOnly: true,
    label: fallbackLabel,
    extension: ext,
  };
}

export function formatPlainTextPreview(rawText: string, filename: string): string {
  const ext = extractExtension(filename);
  if (ext === ".json") {
    try {
      return JSON.stringify(JSON.parse(rawText), null, 2);
    } catch {
      return rawText;
    }
  }
  return rawText;
}

export function buildTypeFilterOptions(docs: SupportingDocLike[]): TypeFilterOption[] {
  const seen = new Set<string>();
  const out: TypeFilterOption[] = [];
  for (const doc of docs) {
    const value = (doc.doc_type || "").trim();
    if (!value || seen.has(value)) continue;
    seen.add(value);
    const resolved = resolveDocumentFormat(doc);
    out.push({
      value,
      label: KNOWN_TYPE_LABELS[value.toLowerCase()] ?? resolved.label,
    });
  }
  return out;
}
