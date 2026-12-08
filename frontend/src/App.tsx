import { useEffect, useMemo, useState } from "react";
import { PreferencesPanel } from "./a11y/PreferencesPanel";
import { PreferencesProvider, usePreferences } from "./a11y/PreferencesContext";
import { ActionsContext, type Actions } from "./api/ActionsContext";
import { api, type InvitationPreview, type User } from "./api/client";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { clearInviteToken, invitationError, readInviteToken } from "./auth/invitation";
import { SUPPORTED_LANGUAGES, type SupportedLanguage, setAppLanguage, t } from "./i18n";
import type { MessageKey } from "./i18n";
import { AuthPage } from "./pages/AuthPage";
import { ClassesPage } from "./pages/ClassesPage";
import { HistoryPage } from "./pages/HistoryPage";
import { OnboardingPage } from "./pages/OnboardingPage";
import { ParentPage } from "./pages/ParentPage";
import { ProgressPage } from "./pages/ProgressPage";
import { StudentPage, errorMessage } from "./pages/StudentPage";
import { TeacherPage } from "./pages/TeacherPage";

// ---------------------------------------------------------------------------
// Language selector
// ---------------------------------------------------------------------------
const LANG_LABELS: Record<SupportedLanguage, string> = {
  fr: "Français",
  ar: "العربية",
  en: "English",
};

function LanguageSelector({
  current,
  onChange,
}: {
  current: SupportedLanguage;
  onChange: (lang: SupportedLanguage) => void;
}) {
  return (
    <label className="lang-selector">
      <span className="sr-only">Langue · Language · اللغة</span>
      <select value={current} onChange={(e) => onChange(e.target.value as SupportedLanguage)}>
        {SUPPORTED_LANGUAGES.map((l) => (
          <option key={l} value={l} lang={l}>
            {LANG_LABELS[l]}
          </option>
        ))}
      </select>
    </label>
  );
}

// ---------------------------------------------------------------------------
// Views by role
// ---------------------------------------------------------------------------
type StudentView = "learn" | "history" | "progress";
type TeacherView = "classes" | "class_report" | "student_report";
type View = StudentView | TeacherView;

const VIEWS: Record<User["role"], { key: View; label: MessageKey }[]> = {
  student: [
    { key: "learn", label: "nav.learn" },
    { key: "history", label: "nav.history" },
    { key: "progress", label: "form.progress" },
  ],
  teacher: [
    { key: "classes", label: "nav.classes" },
    { key: "class_report", label: "nav.class_report" },
    { key: "student_report", label: "nav.student_report" },
  ],
};

const skippedKey = (user: User) => `tutor.onboarding.skipped.${user.id}`;

/** A student signed in with an invitation link in the address bar: offer to join the class. */
function InvitationBanner({ token, user }: { token: string; user: User }) {
  const [preview, setPreview] = useState<InvitationPreview | null>(null);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [hidden, setHidden] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .previewInvitation(token)
      .then((p) => {
        if (cancelled) return;
        if (p.status === "pending") setPreview(p);
        else setMessage({ text: t(p.status === "accepted" ? "invite.used" : "invite.expired"), ok: false });
      })
      .catch((e) => !cancelled && setMessage({ text: invitationError(e), ok: false }));
    return () => {
      cancelled = true;
    };
  }, [token]);

  async function accept() {
    try {
      const joined = await api.acceptInvitation(token);
      clearInviteToken();
      setPreview(null);
      setMessage({ text: t("invite.joined", { class: joined.name }), ok: true });
    } catch (e) {
      setMessage({ text: invitationError(e), ok: false });
    }
  }

  function dismiss() {
    clearInviteToken();
    setHidden(true);
  }

  if (hidden) return null;
  return (
    <div className={`callout stack ${message?.ok ? "callout-success" : "callout-warning"}`} role="status">
      {preview && (
        <>
          <p>{t("invite.banner", { teacher: preview.teacher_name, class: preview.class_name })}</p>
          {user.role === "teacher" ? (
            <p>{t("invite.teacher_cannot_join")}</p>
          ) : (
            <div className="row">
              <button type="button" onClick={() => void accept()}>
                {t("invite.accept")}
              </button>
              <button type="button" className="secondary" onClick={dismiss}>
                {t("invite.dismiss")}
              </button>
            </div>
          )}
        </>
      )}
      {message && <p>{message.text}</p>}
    </div>
  );
}

function AccountPanel() {
  const { sessionExpired } = useAuth();
  const [error, setError] = useState<string | null>(null);

  async function deleteAccount() {
    if (!window.confirm(t("account.delete_confirm"))) return;
    try {
      await api.deleteAccount();
      sessionExpired();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <div className="panel">
      <button type="button" className="secondary" onClick={() => void deleteAccount()}>
        {t("account.delete")}
      </button>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
    </div>
  );
}

function Workspace({
  user,
  view,
  navigate,
}: {
  user: User;
  view: View;
  navigate: (view: View) => void;
}) {
  const { preferences } = usePreferences();
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [onboarding, setOnboarding] = useState<"checking" | "needed" | "done">(
    user.role === "student" ? "checking" : "done",
  );

  // The profile lives server-side: the wizard is shown until the student has one (or skips it).
  useEffect(() => {
    if (user.role !== "student") return;
    if (window.localStorage.getItem(skippedKey(user))) {
      setOnboarding("done");
      return;
    }
    let cancelled = false;
    api
      .getProfile()
      .then((profile) => !cancelled && setOnboarding(profile ? "done" : "needed"))
      .catch(() => !cancelled && setOnboarding("done")); // never block the app on this check
    return () => {
      cancelled = true;
    };
  }, [user]);

  const actions = useMemo<Actions>(
    () => ({
      submitAnswer: (questionId, answer) => api.submitAnswer(questionId, answer, preferences),
      reportOutcome: (id, outcome) => api.reportOutcome(id, outcome),
      loadAsset: (id) => api.assetUrl(id),
    }),
    [preferences],
  );

  if (onboarding === "checking") {
    return (
      <p role="status" className="muted">
        {t("auth.loading")}
      </p>
    );
  }
  if (onboarding === "needed") {
    return (
      <OnboardingPage
        onDone={({ skipped }) => {
          if (skipped) window.localStorage.setItem(skippedKey(user), "1");
          setOnboarding("done");
        }}
      />
    );
  }

  return (
    <ActionsContext.Provider value={actions}>
      {view === "learn" && (
        <StudentPage conversationId={conversationId} onConversationChange={setConversationId} />
      )}
      {view === "history" && (
        <HistoryPage
          onOpen={(id) => {
            setConversationId(id);
            navigate("learn");
          }}
        />
      )}
      {view === "progress" && <ProgressPage />}
      {view === "classes" && <ClassesPage />}
      {view === "class_report" && <TeacherPage />}
      {view === "student_report" && <ParentPage />}
    </ActionsContext.Provider>
  );
}

// ---------------------------------------------------------------------------
// App shell
// ---------------------------------------------------------------------------
function Shell() {
  const { state, logout } = useAuth();
  const [language, setLanguage] = useState<SupportedLanguage>("fr");
  // Read on every render: the token leaves the address bar once used or dismissed.
  const inviteToken = readInviteToken();
  const [view, setView] = useState<View | null>(null);

  // Sync language → document direction + HTML lang
  useEffect(() => {
    setAppLanguage(language);
  }, [language]);

  const user = state.status === "authenticated" ? state.user : null;
  const views = user ? VIEWS[user.role] : [];
  const current: View | null = user
    ? views.some((v) => v.key === view)
      ? (view as View)
      : views[0].key
    : null;

  return (
    <>
      <a href="#main" className="skip-link">
        {t("app.skip")}
      </a>
      <header>
        <h1>{t("app.title")}</h1>
        <div className="user-bar">
          {user && (
            <>
              <span>{t("auth.signed_in_as", { name: user.display_name })}</span>
              <button type="button" className="secondary" onClick={() => void logout()}>
                {t("auth.logout")}
              </button>
            </>
          )}
          <LanguageSelector current={language} onChange={setLanguage} />
        </div>
        {user && (
          <nav aria-label={t("nav.label")}>
            {views.map(({ key, label }) => (
              <button
                key={key}
                type="button"
                className={current === key ? "tab active" : "tab"}
                aria-current={current === key ? "page" : undefined}
                onClick={() => setView(key)}
              >
                {t(label)}
              </button>
            ))}
          </nav>
        )}
      </header>
      <main id="main">
        {state.status === "loading" && (
          <p role="status" className="muted">
            {t("auth.loading")}
          </p>
        )}
        {state.status === "anonymous" && <AuthPage inviteToken={inviteToken} />}
        {user && current && (
          <>
            {inviteToken && <InvitationBanner token={inviteToken} user={user} />}
            <Workspace key={user.id} user={user} view={current} navigate={setView} />
          </>
        )}
        <PreferencesPanel />
        {user && <AccountPanel />}
      </main>
    </>
  );
}

// ---------------------------------------------------------------------------
// Root
// ---------------------------------------------------------------------------
export default function App() {
  return (
    <PreferencesProvider>
      <AuthProvider>
        <Shell />
      </AuthProvider>
    </PreferencesProvider>
  );
}
