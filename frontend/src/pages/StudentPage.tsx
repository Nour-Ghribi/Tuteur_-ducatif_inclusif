/**
 * Learning page: a conversation with the tutor. Every exchange is saved server-side; the
 * conversation id returned by the first answer is sent with the following messages, so the
 * student can leave and find the conversation again in the history.
 */
import {
  BookOpen,
  Bot,
  Layers,
  ListChecks,
  Network,
  Plus,
  SendHorizontal,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { usePreferences } from "../a11y/PreferencesContext";
import { ActionsContext, type Actions } from "../api/ActionsContext";
import { ApiError, api } from "../api/client";
import { t } from "../i18n";
import type { MessageKey } from "../i18n";
import { UISpecRenderer } from "../renderer/UISpecRenderer";
import { parseTutorResponse, type TutorResponse } from "../ui-schema/schema";

const FORMATS = ["explanation", "quiz", "flashcards", "concept_cards", "concept_map", "steps", "comparison"] as const;
const DEFAULT_COURSE = "demo-bio-101";

const SUGGESTIONS: { icon: LucideIcon; title: MessageKey; text: MessageKey; format: string }[] = [
  { icon: BookOpen, title: "learn.suggestion1_title", text: "learn.suggestion1_text", format: "explanation" },
  { icon: ListChecks, title: "learn.suggestion2_title", text: "learn.suggestion2_text", format: "quiz" },
  { icon: Layers, title: "learn.suggestion3_title", text: "learn.suggestion3_text", format: "flashcards" },
  { icon: Network, title: "learn.suggestion4_title", text: "learn.suggestion4_text", format: "concept_map" },
];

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
  userName: string;
  /** Conversation to show (opened from the history); ``null`` = a new conversation. */
  conversationId: string | null;
  onConversationChange(id: string | null): void;
}

export function StudentPage({ userName, conversationId, onConversationChange }: Props) {
  const { preferences } = usePreferences();
  const [course, setCourse] = useState(DEFAULT_COURSE);
  const [topic, setTopic] = useState("");
  const [message, setMessage] = useState("");
  const [format, setFormat] = useState("");
  const [showOptions, setShowOptions] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const latestRef = useRef<HTMLElement>(null);
  const messageRef = useRef<HTMLTextAreaElement>(null);
  const shownId = useRef<string | null>(null);
  const focusLatest = useRef(false);
  const optionsId = useId();
  const hintId = useId();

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

  async function onSubmit(event?: FormEvent) {
    event?.preventDefault();
    if (busy || loading || !message.trim()) return;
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

  // Enter sends, Shift+Enter starts a new line (not while an IME is composing).
  function onMessageKey(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void onSubmit();
    }
  }

  function pickSuggestion(text: string, suggestedFormat: string) {
    setMessage(text);
    setFormat(suggestedFormat);
    messageRef.current?.focus();
  }

  const empty = exchanges.length === 0 && !loading;
  return (
    <ActionsContext.Provider value={actions}>
      <div className="chat">
        {empty && (
          <section className="welcome" aria-labelledby="welcome-title">
            <h2 id="welcome-title">{t("learn.greeting", { name: userName })}</h2>
            <p className="muted">{t("learn.prompt")}</p>
            <ul className="suggestions">
              {SUGGESTIONS.map(({ icon: Icon, title, text, format: f }) => (
                <li key={title}>
                  <button type="button" className="suggestion" onClick={() => pickSuggestion(t(text), f)}>
                    <Icon aria-hidden="true" size={20} />
                    <strong>{t(title)}</strong>
                    <span>{t(text)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {exchanges.length > 0 && (
          <section aria-labelledby="thread-title">
            <div className="chat-context">
              <h2 id="thread-title" className="sr-only">
                {t("learn.thread")}
              </h2>
              <span className="pill pill-muted">
                {t("form.course")} : {course}
              </span>
              <span className="spacer" />
              <button type="button" className="secondary" onClick={() => onConversationChange(null)}>
                <Plus aria-hidden="true" size={18} />
                {t("learn.new")}
              </button>
            </div>
            <ol className="exchanges">
              {exchanges.map((exchange, index) => {
                const last = index === exchanges.length - 1;
                return (
                  <li key={exchange.key} className="exchange">
                    {exchange.kind === "answer" ? (
                      <p className="bubble bubble-answer">
                        <strong>{t("learn.answer_sent")}</strong>
                        {exchange.userText ? ` : ${exchange.userText}` : ""}
                      </p>
                    ) : (
                      exchange.userText && (
                        <p className="bubble">
                          <span className="sr-only">{t("learn.you")} : </span>
                          {exchange.userText}
                        </p>
                      )
                    )}
                    <div className="tutor-turn">
                      <span className="tutor-avatar" aria-hidden="true">
                        <Bot size={20} />
                      </span>
                      <section
                        ref={last ? latestRef : undefined}
                        tabIndex={-1}
                        aria-labelledby={`result-${exchange.key}`}
                        className="result"
                      >
                        <h3 id={`result-${exchange.key}`} className="sr-only">
                          {t("learn.tutor")} — {t("result.title")}
                        </h3>
                        <UISpecRenderer ui={exchange.response.ui} />
                      </section>
                    </div>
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
        {busy && (
          <p role="status" className="typing">
            <span className="tutor-avatar" aria-hidden="true">
              <Bot size={20} />
            </span>
            {t("learn.thinking")}
          </p>
        )}
        {error && (
          <p role="alert" className="callout callout-error">
            {error}
          </p>
        )}

        <form onSubmit={onSubmit} className="composer">
          <label className="sr-only" htmlFor={`${hintId}-message`}>
            {t("form.message")}
          </label>
          <textarea
            id={`${hintId}-message`}
            ref={messageRef}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            onKeyDown={onMessageKey}
            placeholder={t("form.message.placeholder")}
            aria-describedby={hintId}
            required
            maxLength={2000}
            rows={2}
          />
          <p id={hintId} className="sr-only">
            {t("learn.enter_hint")}
          </p>
          <div className="composer-bar">
            <div className="chips" role="group" aria-label={t("form.format")}>
              {FORMATS.map((f) => (
                <button
                  key={f}
                  type="button"
                  className="chip"
                  aria-pressed={format === f}
                  onClick={() => setFormat(format === f ? "" : f)}
                >
                  {t(`format.${f}`)}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="ghost"
              aria-expanded={showOptions}
              aria-controls={optionsId}
              onClick={() => setShowOptions(!showOptions)}
            >
              <SlidersHorizontal aria-hidden="true" size={18} />
              {t("learn.options")}
            </button>
            <button type="submit" className="send-button" disabled={busy || loading || !message.trim()}>
              <SendHorizontal aria-hidden="true" size={18} />
              {busy ? t("form.sending") : t("form.send")}
            </button>
          </div>
          <div id={optionsId} className="composer-options" hidden={!showOptions}>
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
          </div>
        </form>
      </div>
    </ActionsContext.Provider>
  );
}
