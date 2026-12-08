/** The signed-in user's saved conversations: reopen one to continue it, or delete it. */
import { MessageSquareText, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type ConversationSummary } from "../api/client";
import { getAppLanguage, t } from "../i18n";
import { errorMessage } from "./StudentPage";

export const formatDate = (iso: string): string =>
  new Date(iso).toLocaleString(getAppLanguage(), { dateStyle: "medium", timeStyle: "short" });

export function HistoryPage({ onOpen, onNew }: { onOpen(conversationId: string): void; onNew(): void }) {
  const [items, setItems] = useState<ConversationSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .listConversations()
      .then((list) => !cancelled && setItems(list))
      .catch((e) => !cancelled && setError(errorMessage(e)));
    return () => {
      cancelled = true;
    };
  }, []);

  async function remove(item: ConversationSummary) {
    if (!window.confirm(t("history.delete_confirm", { title: item.title }))) return;
    try {
      await api.deleteConversation(item.id);
      setItems((list) => list?.filter((c) => c.id !== item.id) ?? null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <section aria-label={t("history.title")}>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
      {items === null && !error && (
        <p role="status" className="muted">
          {t("auth.loading")}
        </p>
      )}
      {items?.length === 0 && (
        <div className="empty-state">
          <MessageSquareText aria-hidden="true" size={32} />
          <p>{t("history.empty")}</p>
          <button type="button" onClick={onNew}>
            <Plus aria-hidden="true" size={18} />
            {t("learn.new")}
          </button>
        </div>
      )}
      {items && items.length > 0 && (
        <ul className="card-list">
          {items.map((item) => (
            <li key={item.id} className="card list-row">
              <span className="row-icon" aria-hidden="true">
                <MessageSquareText size={20} />
              </span>
              <div className="row-main">
                <h2 className="h3-like">{item.title}</h2>
                <p className="muted">
                  {item.course_id} ·{" "}
                  {t("history.meta", { count: item.message_count, date: formatDate(item.updated_at) })}
                </p>
              </div>
              <div className="row-actions">
                <button type="button" className="secondary" onClick={() => onOpen(item.id)}>
                  {t("history.open")}
                  <span className="sr-only"> : {item.title}</span>
                </button>
                <button
                  type="button"
                  className="ghost"
                  onClick={() => void remove(item)}
                  aria-label={`${t("history.delete")} : ${item.title}`}
                  title={t("history.delete")}
                >
                  <Trash2 aria-hidden="true" size={18} />
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
