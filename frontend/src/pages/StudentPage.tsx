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
  Paperclip,
  Plus,
  SendHorizontal,
  SlidersHorizontal,
  X,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { usePreferences } from "../a11y/PreferencesContext";
import { ActionsContext, type Actions } from "../api/ActionsContext";
import { ACCEPTED_FILES, ApiError, api, type Course, type CourseDocument } from "../api/client";
import { fileError } from "../components/DocumentList";
import { t } from "../i18n";
import type { MessageKey } from "../i18n";
import { UISpecRenderer } from "../renderer/UISpecRenderer";
import { parseTutorResponse, type TutorResponse } from "../ui-schema/schema";

const FORMATS = [
  "explanation",
  "quiz",
  "flashcards",
  "concept_cards",
  "concept_map",
  "steps",
  "comparison",
  "visual_summary",
  "video_lesson",
] as const;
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
  /** Course to start on (from "Study this course"); otherwise the first course available. */
  initialCourseId?: string | null;
  /** Conversation to show (opened from the history); ``null`` = a new conversation. */
  conversationId: string | null;
  onConversationChange(id: string | null): void;
}

export function StudentPage({ userName, initialCourseId, conversationId, onConversationChange }: Props) {
  const { preferences } = usePreferences();
  const [course, setCourse] = useState(initialCourseId ?? DEFAULT_COURSE);
  const [courses, setCourses] = useState<Course[]>([]);
  const [attachments, setAttachments] = useState<CourseDocument[]>([]);
  const [attaching, setAttaching] = useState<string | null>(null);
  const [attachNotice, setAttachNotice] = useState<string | null>(null);
  const createdByAttach = useRef<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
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

  // The courses of the student's classes: the tutor answers from the one chosen here.
  useEffect(() => {
    let cancelled = false;
    api
      .listCourses()
      .then((list) => {
        if (cancelled) return;
        setCourses(list);
        // a new conversation starts on the requested course, else on the first course available
        if (!shownId.current && list.length > 0) {
          setCourse((current) => {
            if (initialCourseId && list.some((c) => c.id === initialCourseId)) return initialCourseId;
            return list.some((c) => c.id === current) ? current : list[0].id;
          });
        }
      })
      .catch(() => !cancelled && setCourses([])); // the demo course stays available
    return () => {
      cancelled = true;
    };
  }, [initialCourseId]);

  // Files attached to the conversation on screen.
  useEffect(() => {
    // a conversation just created by an attachment already shows its file and the confirmation
    if (conversationId !== null && conversationId === createdByAttach.current) return;
    createdByAttach.current = null;
    setAttachNotice(null);
    if (conversationId === null) {
      setAttachments([]);
      return;
    }
    let cancelled = false;
    api
      .listAttachments(conversationId)
      .then((list) => !cancelled && setAttachments(list))
      .catch(() => !cancelled && setAttachments([]));
    return () => {
      cancelled = true;
    };
  }, [conversationId]);

  async function attach(files: FileList | null) {
    const file = files?.[0];
    if (!file) return;
    setError(null);
    setAttachNotice(null);
    setAttaching(t("learn.attaching", { name: file.name }));
    try {
      const added = await api.attach(file, course, conversationId);
      setAttachments((list) => [...list, added.document]);
      setAttachNotice(t("learn.attached", { name: added.document.filename }));
      if (added.conversation_id !== conversationId) {
        shownId.current = added.conversation_id; // nothing to reload: the thread is on screen
        createdByAttach.current = added.conversation_id;
        onConversationChange(added.conversation_id);
      }
    } catch (e) {
      setError(t("courses.upload_failed", { name: file.name, reason: fileError(e) }));
    } finally {
      setAttaching(null);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function detach(document: CourseDocument) {
    if (!conversationId) return;
    try {
      await api.deleteAttachment(conversationId, document.id);
      setAttachments((list) => list.filter((d) => d.id !== document.id));
    } catch (e) {
      setError(errorMessage(e));
    }
  }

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

  const canSend = message.trim() !== "" || format !== "";

  async function onSubmit(event?: FormEvent) {
    event?.preventDefault();
    if (busy || loading || !canSend) return;
    setBusy(true);
    setError(null);
    // a format chip alone is a complete request ("Quiz"): the tutor continues on the subject
    const sent = message.trim() || t(`format.${format}` as MessageKey);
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
  // A conversation stays on the course it started with (its passages and files belong to it).
  const started = exchanges.length > 0 || attachments.length > 0;
  const courseOptions = courses.some((c) => c.id === course)
    ? courses
    : [...courses, { id: course, title: course === DEFAULT_COURSE ? t("learn.course_demo") : course, class_name: "" }];
  return (
    <ActionsContext.Provider value={actions}>
      <div className="chat">
        <div className="chat-context">
          <label className="course-select">
            <BookOpen aria-hidden="true" size={18} />
            <span>{t("learn.course")}</span>
            <select value={course} onChange={(e) => setCourse(e.target.value)} disabled={started || busy}>
              {courseOptions.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.class_name ? `${c.class_name} — ${c.title}` : c.title}
                </option>
              ))}
            </select>
          </label>
          {courses.length === 0 && <span className="muted small">{t("learn.no_course_hint")}</span>}
          <span className="spacer" />
          {started && (
            <button type="button" className="secondary" onClick={() => onConversationChange(null)}>
              <Plus aria-hidden="true" size={18} />
              {t("learn.new")}
            </button>
          )}
        </div>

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
            <h2 id="thread-title" className="sr-only">
              {t("learn.thread")}
            </h2>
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

        <p role="status" className={attaching || attachNotice ? "muted small" : "sr-only"}>
          {attaching ?? attachNotice}
        </p>

        <form onSubmit={onSubmit} className="composer">
          {attachments.length > 0 && (
            <section className="attachments" aria-labelledby="attachments-title">
              <h2 id="attachments-title" className="h-small">
                <Paperclip aria-hidden="true" size={16} />
                {t("learn.attached_title")}
              </h2>
              <ul className="attachment-list">
                {attachments.map((d) => (
                  <li key={d.id} className="attachment">
                    <a href={api.documentUrl(d.id)} target="_blank" rel="noopener">
                      {d.filename}
                    </a>
                    <button
                      type="button"
                      className="ghost icon-button"
                      aria-label={t("learn.remove_attachment", { name: d.filename })}
                      title={t("learn.remove_attachment", { name: d.filename })}
                      onClick={() => void detach(d)}
                    >
                      <X aria-hidden="true" size={16} />
                    </button>
                  </li>
                ))}
              </ul>
              <p className="muted small">{t("learn.attached_hint")}</p>
            </section>
          )}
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
            required={format === ""}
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
            <label className={`button ghost attach-button${attaching ? " disabled" : ""}`} title={t("learn.attach")}>
              <Paperclip aria-hidden="true" size={18} />
              <span>{t("learn.attach")}</span>
              <input
                ref={fileInput}
                type="file"
                className="sr-only"
                accept={ACCEPTED_FILES}
                disabled={attaching !== null || busy}
                onChange={(e) => void attach(e.target.files)}
              />
            </label>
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
            <button type="submit" className="send-button" disabled={busy || loading || !canSend}>
              <SendHorizontal aria-hidden="true" size={18} />
              {busy ? t("form.sending") : t("form.send")}
            </button>
          </div>
          <div id={optionsId} className="composer-options" hidden={!showOptions}>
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
