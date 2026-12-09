/** Documents of a course or of a conversation: name, what was read from it, open, delete. */
import { FileText, Trash2 } from "lucide-react";
import { ApiError, api, type CourseDocument } from "../api/client";
import { getAppLanguage, t } from "../i18n";
import type { MessageKey } from "../i18n";
import { errorMessage } from "../pages/StudentPage";

export function formatSize(bytes: number): string {
  const units = ["o", "Ko", "Mo"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toLocaleString(getAppLanguage(), { maximumFractionDigits: unit ? 1 : 0 })} ${units[unit]}`;
}

/** Why an upload was refused, in plain language. */
export function fileError(error: unknown): string {
  if (error instanceof ApiError) {
    const key = `file_error.${error.code}` as MessageKey;
    if (t(key) !== key) return t(key);
  }
  return errorMessage(error);
}

const STATUS_CLASS = { ready: "pill-ok", empty: "pill-warn", failed: "pill-muted" } as const;

export function DocumentList({
  documents,
  onDelete,
}: {
  documents: CourseDocument[];
  onDelete?: (document: CourseDocument) => void;
}) {
  return (
    <ul className="plain-list">
      {documents.map((d) => (
        <li key={d.id}>
          <span className="person">
            <span className="avatar file-icon" aria-hidden="true">
              <FileText size={18} />
            </span>
            <span>
              <a href={api.documentUrl(d.id)} target="_blank" rel="noopener" className="doc-link">
                {d.filename}
                <span className="sr-only"> ({t("courses.open", { name: d.filename })})</span>
              </a>
              <small>
                {d.page_count > 1 || d.content_type === "application/pdf"
                  ? t("courses.meta_pages", {
                      pages: d.page_count,
                      chunks: d.chunk_count,
                      size: formatSize(d.size_bytes),
                    })
                  : t("courses.meta_text", { chunks: d.chunk_count, size: formatSize(d.size_bytes) })}
              </small>
            </span>
          </span>
          <span className="row-actions">
            <span className={`pill ${STATUS_CLASS[d.status]}`}>{t(`courses.status.${d.status}`)}</span>
            {onDelete && (
              <button
                type="button"
                className="ghost"
                aria-label={t("courses.doc_delete", { name: d.filename })}
                title={t("courses.doc_delete", { name: d.filename })}
                onClick={() => onDelete(d)}
              >
                <Trash2 aria-hidden="true" size={18} />
              </button>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
}
