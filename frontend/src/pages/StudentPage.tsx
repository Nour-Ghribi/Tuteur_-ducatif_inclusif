/**
 * Learning page: a conversation with the tutor. Every exchange is saved server-side; the
 * conversation id returned by the first answer is sent with the following messages, so the
 * student can leave and find the conversation again in the history.
 */
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { usePreferences } from "../a11y/PreferencesContext";
import { ActionsContext, type Actions } from "../api/ActionsContext";
import { ApiError, api } from "../api/client";
import { t } from "../i18n";
import type { MessageKey } from "../i18n";
import { UISpecRenderer } from "../renderer/UISpecRenderer";
import { parseTutorResponse, type TutorResponse } from "../ui-schema/schema";

const FORMATS = ["explanation", "quiz", "flashcards", "concept_cards", "concept_map", "steps", "comparison"] as const;
const DEFAULT_COURSE = "demo-bio-101";

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 0) return t("error.network");
    const key = `error.${error.status}` as MessageKey;
    return t(key) !== key ? t(key) : t("error.generic");
  }
  return t("error.generic");
}

interface Exchange {
  key: string;
  kind: "experience" | "answer";
  userText: string | null;
  response: TutorResponse;
}

interface Props {
  /** Conversation to show (opened from the history); ``null`` = a new conversation. */
  conversationId: string | null;
  onConversationChange(id: string | null): void;
}

export function StudentPage({ conversationId, onConversationChange }: Props) {
  const { preferences } = usePreferences();
  const [course, setCourse] = useState(DEFAULT_COURSE);
  const [topic, setTopic] = useState("");
  const [message, setMessage] = useState("");
  const [format, setFormat] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const latestRef = useRef<HTMLElement>(null);
  const shownId = useRef<string | null>(null);
  const focusLatest = useRef(false);

  // Open a saved conversation (or clear the thread for a new one). Skipped when the id only
  // changed because the server just created the conversation for the exchange on screen.
  useEffect(() => {
    if (conversationId === shownId.current) return;
    shownId.current = conversationId;
    setError(null);
    if (conversationId === null) {
      setExchanges([]);
      return;
    }
    let cancelled = false;
    setLoading(true);
    api
      .getConversation(conversationId)
      .then((detail) => {
        if (cancelled) return;
        setCourse(detail.course_id);
        setExchanges(
          detail.messages.map((m) => ({
            key: `saved-${m.id}`,
            kind: m.kind,
            userText: m.user_text,
            response: parseTutorResponse(m.response),
          })),
        );
      })
      .catch((e) => !cancelled && setError(errorMessage(e)))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [conversationId]);

  // Moving focus to the new result lets keyboard and screen-reader users land on it.
  useEffect(() => {
    if (focusLatest.current) {
      focusLatest.current = false;
      latestRef.current?.focus();
    }
  }, [exchanges]);

  // Answers to quiz questions are saved in the same conversation.
  const conversationRef = useRef(conversationId);
  conversationRef.current = conversationId;
  const actions = useMemo<Actions>(
    () => ({
      submitAnswer: (questionId, answer) =>
        api.submitAnswer(questionId, answer, preferences, conversationRef.current),
      reportOutcome: (id, outcome) => api.reportOutcome(id, outcome),
      loadAsset: (id) => api.assetUrl(id),
    }),
    [preferences],
  );

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const sent = message;
    try {
      const response = await api.createExperience({
        message: sent,
        course_id: course,
        topic,
        requested_format: format,
        preferences,
        conversation_id: conversationId,
      });
      focusLatest.current = true;
      setExchanges((previous) => [
        ...previous,
        { key: response.request_id + previous.length, kind: "experience", userText: sent, response },
      ]);
      setMessage("");
      const savedTo = response.conversation_id ?? null;
      if (savedTo && savedTo !== conversationId) {
        shownId.current = savedTo; // already on screen: no reload
        onConversationChange(savedTo);
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <ActionsContext.Provider value={actions}>
      {exchanges.length > 0 && (
        <section aria-labelledby="thread-title" className="thread">
          <div className="row thread-head">
            <h2 id="thread-title">{t("learn.thread")}</h2>
            <button type="button" className="secondary" onClick={() => onConversationChange(null)}>
              {t("learn.new")}
            </button>
          </div>
          <ol className="exchanges">
            {exchanges.map((exchange, index) => {
              const last = index === exchanges.length - 1;
              return (
                <li key={exchange.key}>
                  {exchange.kind === "answer" ? (
                    <p className="bubble bubble-user">
                      <strong>{t("learn.answer_sent")}</strong>
                      {exchange.userText ? ` : ${exchange.userText}` : ""}
                    </p>
                  ) : (
                    exchange.userText && (
                      <p className="bubble bubble-user">
                        <strong>{t("learn.you")} : </strong>
                        {exchange.userText}
                      </p>
                    )
                  )}
                  <section
                    ref={last ? latestRef : undefined}
                    tabIndex={-1}
                    aria-labelledby={`result-${exchange.key}`}
                    className="result"
                  >
                    <h3 id={`result-${exchange.key}`}>{t("result.title")}</h3>
                    <UISpecRenderer ui={exchange.response.ui} />
                  </section>
                </li>
              );
            })}
          </ol>
        </section>
      )}

      {loading && (
        <p role="status" className="muted">
          {t("learn.loading")}
        </p>
      )}

      <form onSubmit={onSubmit} className="panel">
        <label className="field">
          <span>{t("form.course")}</span>
          <input
            value={course}
            onChange={(e) => setCourse(e.target.value)}
            required
            maxLength={64}
            readOnly={exchanges.length > 0}
          />
        </label>
        <label className="field">
          <span>{t("form.topic")}</span>
          <input value={topic} onChange={(e) => setTopic(e.target.value)} maxLength={200} />
        </label>
        <label className="field">
          <span>{t("form.message")}</span>
          <textarea
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder={t("form.message.placeholder")}
            required
            maxLength={2000}
            rows={3}
          />
        </label>
        <label className="field">
          <span>{t("form.format")}</span>
          <select value={format} onChange={(e) => setFormat(e.target.value)}>
            <option value="">{t("form.format.auto")}</option>
            {FORMATS.map((f) => (
              <option key={f} value={f}>
                {t(`format.${f}`)}
              </option>
            ))}
          </select>
        </label>
        <div className="row">
          <button type="submit" disabled={busy || loading || !message.trim()}>
            {busy ? t("form.sending") : t("form.send")}
          </button>
        </div>
      </form>

      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
    </ActionsContext.Provider>
  );
}
