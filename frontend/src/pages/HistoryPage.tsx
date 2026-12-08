/** The signed-in user's saved conversations: reopen one to continue it, or delete it. */
import { useEffect, useState } from "react";
import { api, type ConversationSummary } from "../api/client";
import { getAppLanguage, t } from "../i18n";
import { errorMessage } from "./StudentPage";

export const formatDate = (iso: string): string =>
  new Date(iso).toLocaleString(getAppLanguage(), { dateStyle: "medium", timeStyle: "short" });

export function HistoryPage({ onOpen }: { onOpen(conversationId: string): void }) {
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
    <section aria-labelledby="history-title">
      <h2 id="history-title">{t("history.title")}</h2>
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
      {items?.length === 0 && <p className="muted">{t("history.empty")}</p>}
      {items && items.length > 0 && (
        <ul className="card-list">
          {items.map((item) => (
            <li key={item.id} className="card">
              <h3>{item.title}</h3>
              <p className="muted">
                {item.course_id} ·{" "}
                {t("history.meta", { count: item.message_count, date: formatDate(item.updated_at) })}
              </p>
              <div className="row">
                <button type="button" onClick={() => onOpen(item.id)}>
                  {t("history.open")}
                  <span className="sr-only"> : {item.title}</span>
                </button>
                <button type="button" className="secondary" onClick={() => void remove(item)}>
                  {t("history.delete")}
                  <span className="sr-only"> : {item.title}</span>
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
