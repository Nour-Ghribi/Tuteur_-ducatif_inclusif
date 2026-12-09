import {
  Accessibility,
  BarChart3,
  BookOpen,
  History,
  HeartHandshake,
  LogOut,
  MessageSquareText,
  School,
  ShieldAlert,
  UserRound,
  Users,
  type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { PreferencesProvider, usePreferences } from "./a11y/PreferencesContext";
import { withProfile } from "./a11y/preferences";
import { ActionsContext, type Actions } from "./api/ActionsContext";
import { api, type InvitationPreview, type PendingInvitation, type User } from "./api/client";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { clearInviteToken, invitationError, readInviteToken } from "./auth/invitation";
import { Brand } from "./components/Brand";
import { InvitationInbox } from "./components/InvitationInbox";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { SUPPORTED_LANGUAGES, type SupportedLanguage, setAppLanguage, t } from "./i18n";
import type { MessageKey } from "./i18n";
import { AlertsPage } from "./pages/AlertsPage";
import { AuthPage } from "./pages/AuthPage";
import { ClassesPage } from "./pages/ClassesPage";
import { CoursesPage } from "./pages/CoursesPage";
import { HistoryPage } from "./pages/HistoryPage";
import { MyClassesPage } from "./pages/MyClassesPage";
import { OnboardingPage } from "./pages/OnboardingPage";
import { ParentPage } from "./pages/ParentPage";
import { ParentSpacePage } from "./pages/ParentSpacePage";
import { ProgressPage } from "./pages/ProgressPage";
import { StudentPage, errorMessage } from "./pages/StudentPage";
import { TeacherPage } from "./pages/TeacherPage";

// ---------------------------------------------------------------------------
// Header controls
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

/** Language and accessibility controls, shown above every page (signed in or not). */
function TopBar({
  language,
  onLanguage,
  onSettings,
}: {
  language: SupportedLanguage;
  onLanguage(lang: SupportedLanguage): void;
  onSettings(): void;
}) {
  return (
    <div className="topbar">
      <button type="button" className="ghost" onClick={onSettings} aria-haspopup="dialog">
        <Accessibility aria-hidden="true" size={20} />
        {t("settings.open")}
      </button>
      <LanguageSelector current={language} onChange={onLanguage} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Views by role
// ---------------------------------------------------------------------------
type StudentView = "learn" | "history" | "my_classes" | "progress" | "parent_space";
type TeacherView = "classes" | "courses" | "class_report" | "student_report" | "alerts";
type View = StudentView | TeacherView;

const VIEWS: Record<User["role"], { key: View; label: MessageKey; icon: LucideIcon }[]> = {
  student: [
    { key: "learn", label: "nav.learn", icon: MessageSquareText },
    { key: "history", label: "nav.history", icon: History },
    { key: "my_classes", label: "nav.my_classes", icon: School },
    { key: "progress", label: "nav.progress", icon: BarChart3 },
    { key: "parent_space", label: "nav.parent_space", icon: HeartHandshake },
  ],
  teacher: [
    { key: "classes", label: "nav.classes", icon: Users },
    { key: "courses", label: "nav.courses", icon: BookOpen },
    { key: "class_report", label: "nav.class_report", icon: BarChart3 },
    { key: "student_report", label: "nav.student_report", icon: UserRound },
    { key: "alerts", label: "nav.alerts", icon: ShieldAlert },
  ],
};

/** Invitations addressed to a signed-in student; always empty for teachers. */
function useMyInvitations(user: User | null) {
  const [invitations, setInvitations] = useState<PendingInvitation[]>([]);
  const isStudent = user?.role === "student";
  const refresh = useCallback(async () => {
    if (!isStudent) {
      setInvitations([]);
      return;
    }
    try {
      setInvitations(await api.myInvitations());
    } catch {
      // never block the app on this list: it is retried on the next refresh
    }
  }, [isStudent]);
  useEffect(() => {
    void refresh();
  }, [refresh, user?.id]);
  return { invitations, refresh };
}

const skippedKey = (user: User) => `tutor.onboarding.skipped.${user.id}`;

/** A student signed in with an invitation link in the address bar: offer to join the class. */
function InvitationBanner({
  token,
  user,
  onJoined,
}: {
  token: string;
  user: User;
  onJoined(): void;
}) {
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
      onJoined();
    } catch (e) {
      setMessage({ text: invitationError(e), ok: false });
    }
  }

  function dismiss() {
    clearInviteToken();
    setHidden(true);
  }

  if (hidden || (!preview && !message)) return null;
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

function AccountSettings() {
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
    <>
      <h3>{t("settings.account")}</h3>
      <p className="muted">{t("settings.account_note")}</p>
      <button type="button" className="danger" onClick={() => void deleteAccount()}>
        {t("account.delete")}
      </button>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
    </>
  );
}

function PageHeader({ view }: { view: View }) {
  return (
    <header className="page-header">
      <div>
        <h1>{t(`page.${view}.title` as MessageKey)}</h1>
        <p>{t(`page.${view}.subtitle` as MessageKey)}</p>
      </div>
    </header>
  );
}

function Workspace({
  user,
  view,
  navigate,
  invitations,
  refreshInvitations,
  showInbox,
}: {
  user: User;
  view: View;
  navigate: (view: View) => void;
  invitations: PendingInvitation[];
  refreshInvitations(): Promise<void>;
  showInbox: boolean;
}) {
  const { preferences, setPreferences } = usePreferences();
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [studyCourseId, setStudyCourseId] = useState<string | null>(null);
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
      .then((profile) => {
        if (cancelled) return;
        if (profile) setPreferences((current) => withProfile(current, profile));
        setOnboarding(profile ? "done" : "needed");
      })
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
          else
            void api
              .getProfile()
              .then((profile) => setPreferences((current) => withProfile(current, profile)))
              .catch(() => undefined); // the backend applies the profile anyway
          setOnboarding("done");
        }}
      />
    );
  }

  return (
    <ActionsContext.Provider value={actions}>
      <PageHeader view={view} />
      {showInbox && view !== "my_classes" && (
        <InvitationInbox invitations={invitations} onChanged={refreshInvitations} />
      )}
      {view === "learn" && (
        <StudentPage
          userName={user.display_name}
          initialCourseId={studyCourseId}
          conversationId={conversationId}
          onConversationChange={setConversationId}
        />
      )}
      {view === "history" && (
        <HistoryPage
          onOpen={(id) => {
            setConversationId(id);
            navigate("learn");
          }}
          onNew={() => {
            setConversationId(null);
            navigate("learn");
          }}
        />
      )}
      {view === "my_classes" && (
        <MyClassesPage
          email={user.email}
          invitations={invitations}
          onInvitationsChanged={refreshInvitations}
          onStudy={(courseId) => {
            setStudyCourseId(courseId);
            setConversationId(null);
            navigate("learn");
          }}
        />
      )}
      {view === "progress" && <ProgressPage />}
      {view === "classes" && <ClassesPage />}
      {view === "courses" && <CoursesPage />}
      {view === "class_report" && <TeacherPage />}
      {view === "student_report" && <ParentPage />}
      {view === "parent_space" && <ParentSpacePage />}
      {view === "alerts" && <AlertsPage />}
    </ActionsContext.Provider>
  );
}

function Sidebar({
  user,
  current,
  onNavigate,
  onLogout,
  pendingInvitations,
}: {
  user: User;
  current: View;
  onNavigate(view: View): void;
  onLogout(): void;
  pendingInvitations: number;
}) {
  return (
    <aside className="sidebar" aria-label={t("nav.section")}>
      <Brand />
      <nav aria-label={t("nav.label")}>
        <p className="nav-heading" aria-hidden="true">
          {t("nav.section")}
        </p>
        <ul className="nav-list">
          {VIEWS[user.role].map(({ key, label, icon: Icon }) => (
            <li key={key}>
              <button
                type="button"
                className="nav-item"
                aria-current={current === key ? "page" : undefined}
                onClick={() => onNavigate(key)}
              >
                <Icon aria-hidden="true" size={20} />
                {t(label)}
                {key === "my_classes" && pendingInvitations > 0 && (
                  <span className="nav-badge" title={t("invite.badge", { count: pendingInvitations })}>
                    <span aria-hidden="true">{pendingInvitations}</span>
                    <span className="sr-only"> ({t("invite.badge", { count: pendingInvitations })})</span>
                  </span>
                )}
              </button>
            </li>
          ))}
        </ul>
      </nav>
      <div className="sidebar-footer">
        <div className="user-card">
          <span className="avatar" aria-hidden="true">
            {user.display_name.trim().charAt(0).toUpperCase() || "?"}
          </span>
          <span className="who">
            <strong>{user.display_name}</strong>
            <span>{t(`role.${user.role}`)}</span>
          </span>
        </div>
        <button type="button" className="ghost nav-item" onClick={onLogout}>
          <LogOut aria-hidden="true" size={20} />
          {t("auth.logout")}
        </button>
      </div>
    </aside>
  );
}

// ---------------------------------------------------------------------------
// App shell
// ---------------------------------------------------------------------------
function Shell() {
  const { state, logout } = useAuth();
  const [language, setLanguage] = useState<SupportedLanguage>("fr");
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Read on every render: the token leaves the address bar once used or dismissed.
  const inviteToken = readInviteToken();
  const [view, setView] = useState<View | null>(null);

  // The translator reads the current language while rendering: switch it before re-rendering.
  const changeLanguage = (lang: SupportedLanguage) => {
    setAppLanguage(lang);
    setLanguage(lang);
  };

  const user = state.status === "authenticated" ? state.user : null;
  const { invitations, refresh: refreshInvitations } = useMyInvitations(user);
  const views = user ? VIEWS[user.role] : [];
  const current: View | null = user
    ? views.some((v) => v.key === view)
      ? (view as View)
      : views[0].key
    : null;

  const topBar = (
    <TopBar language={language} onLanguage={changeLanguage} onSettings={() => setSettingsOpen(true)} />
  );

  return (
    <>
      <a href="#main" className="skip-link">
        {t("app.skip")}
      </a>
      {state.status === "loading" && (
        <main id="main">
          <p role="status" className="muted">
            {t("auth.loading")}
          </p>
        </main>
      )}
      {state.status === "anonymous" && <AuthPage inviteToken={inviteToken} topBar={topBar} />}
      {user && current && (
        <div className="app-shell">
          <Sidebar
            user={user}
            current={current}
            onNavigate={setView}
            onLogout={() => void logout()}
            pendingInvitations={invitations.length}
          />
          <div className="content">
            {topBar}
            <main id="main">
              {inviteToken && (
                <InvitationBanner token={inviteToken} user={user} onJoined={() => void refreshInvitations()} />
              )}
              <Workspace
                key={user.id}
                user={user}
                view={current}
                navigate={setView}
                invitations={invitations}
                refreshInvitations={refreshInvitations}
                showInbox={!inviteToken}
              />
            </main>
          </div>
        </div>
      )}
      {settingsOpen && (
        <SettingsDrawer onClose={() => setSettingsOpen(false)}>
          {user && <AccountSettings />}
        </SettingsDrawer>
      )}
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
