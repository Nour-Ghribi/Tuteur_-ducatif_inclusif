/**
 * Sign-in and sign-up. Opened from an invitation link (``?invite=…``), the page shows which class
 * the link joins and creates a student account with the invited address.
 */
import {
  Accessibility,
  Eye,
  EyeOff,
  GraduationCap,
  Presentation,
  Sparkles,
  Users,
} from "lucide-react";
import { useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api, type InvitationPreview, type Role } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { clearInviteToken, invitationError } from "../auth/invitation";
import { Brand } from "../components/Brand";
import { t } from "../i18n";
import { errorMessage } from "./StudentPage";

type Mode = "login" | "signup";

function authError(error: unknown, mode: Mode, invited: boolean): string {
  if (error instanceof ApiError) {
    if (error.status === 401 && mode === "login") return t("auth.invalid_credentials");
    if (error.code === "email_taken") return t("auth.email_taken");
    if (error.status === 429) return t("auth.too_many");
    if (invited && (error.status === 403 || error.status === 404 || error.status === 409)) {
      return invitationError(error);
    }
  }
  return errorMessage(error);
}

const FEATURES = [
  { icon: Sparkles, title: "auth.feature1_title", text: "auth.feature1_text" },
  { icon: Accessibility, title: "auth.feature2_title", text: "auth.feature2_text" },
  { icon: Users, title: "auth.feature3_title", text: "auth.feature3_text" },
] as const;

function Hero() {
  return (
    <aside className="auth-hero" aria-label={t("app.title")}>
      <Brand />
      <div>
        <p className="hero-title">{t("auth.hero_title")}</p>
        <p className="lead">{t("auth.hero_lead")}</p>
        <ul className="feature-list">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <li key={title}>
              <span className="feature-icon" aria-hidden="true">
                <Icon size={20} />
              </span>
              <span>
                <strong>{t(title)}</strong>
                <span>{t(text)}</span>
              </span>
            </li>
          ))}
        </ul>
      </div>
      <p className="fineprint">{t("auth.fineprint")}</p>
    </aside>
  );
}

export function AuthPage({ inviteToken, topBar }: { inviteToken: string | null; topBar: ReactNode }) {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<Mode>(inviteToken ? "signup" : "login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("student");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [invitation, setInvitation] = useState<InvitationPreview | null>(null);
  const [invitationProblem, setInvitationProblem] = useState<string | null>(null);
  const hintId = useId();
  const passwordId = useId();

  useEffect(() => {
    if (!inviteToken) return;
    let cancelled = false;
    api
      .previewInvitation(inviteToken)
      .then((preview) => {
        if (cancelled) return;
        if (preview.status !== "pending") {
          setInvitationProblem(t(preview.status === "accepted" ? "invite.used" : "invite.expired"));
          return;
        }
        setInvitation(preview);
        setEmail(preview.email);
      })
      .catch((e) => !cancelled && setInvitationProblem(invitationError(e)));
    return () => {
      cancelled = true;
    };
  }, [inviteToken]);

  // An invitation only makes sense when creating (or using) a student account.
  const invited = invitation !== null && mode === "signup";

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "login") {
        await login(email, password);
      } else {
        await register({
          email,
          password,
          display_name: name,
          role: invited ? "student" : role,
          invitation_token: invited && inviteToken ? inviteToken : undefined,
        });
        if (invited) clearInviteToken();
      }
    } catch (e) {
      setError(authError(e, mode, invited));
      setBusy(false);
    }
  }

  function switchMode() {
    setMode(mode === "login" ? "signup" : "login");
    setError(null);
  }

  const login_ = mode === "login";
  return (
    <div className="auth-layout">
      <Hero />
      <div className="auth-main">
        {topBar}
        <main id="main" className="auth-card">
          <h1>{login_ ? t("auth.login_title") : t("auth.signup_title")}</h1>
          <p className="subtitle">{login_ ? t("auth.login_subtitle") : t("auth.signup_subtitle")}</p>

          {invitation && (
            <div className="callout callout-success stack">
              <p>{t("invite.banner", { teacher: invitation.teacher_name, class: invitation.class_name })}</p>
              <p>{t("invite.email_note", { email: invitation.email })}</p>
            </div>
          )}
          {invitationProblem && <p className="callout callout-warning">{invitationProblem}</p>}

          <form onSubmit={onSubmit}>
            {mode === "signup" && !invited && (
              <fieldset className="role-cards">
                <legend>{t("auth.role")}</legend>
                {(["student", "teacher"] as const).map((r) => {
                  const Icon = r === "student" ? GraduationCap : Presentation;
                  return (
                    <label key={r} className="role-card">
                      <input
                        type="radio"
                        name="role"
                        value={r}
                        checked={role === r}
                        onChange={() => setRole(r)}
                      />
                      <Icon aria-hidden="true" size={22} />
                      <span>{t(`auth.role.${r}`)}</span>
                    </label>
                  );
                })}
              </fieldset>
            )}
            {mode === "signup" && (
              <label className="field">
                <span>{t("auth.display_name")}</span>
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  autoComplete="nickname"
                  required
                  maxLength={80}
                />
              </label>
            )}
            <label className="field">
              <span>{t("auth.email")}</span>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="email"
                required
                maxLength={254}
                readOnly={invited}
              />
            </label>
            <div className="field">
              <label htmlFor={passwordId} className="field-label">
                {t("auth.password")}
              </label>
              <div className="password-row">
                <input
                  id={passwordId}
                  type={showPassword ? "text" : "password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete={login_ ? "current-password" : "new-password"}
                  required
                  minLength={login_ ? 1 : 8}
                  maxLength={128}
                  aria-describedby={login_ ? undefined : hintId}
                />
                <button
                  type="button"
                  className="reveal"
                  aria-pressed={showPassword}
                  aria-label={t("auth.show_password")}
                  title={showPassword ? t("auth.hide_password") : t("auth.show_password")}
                  onClick={() => setShowPassword(!showPassword)}
                >
                  {showPassword ? <EyeOff aria-hidden="true" size={20} /> : <Eye aria-hidden="true" size={20} />}
                </button>
              </div>
            </div>
            {!login_ && (
              <p id={hintId} className="hint">
                {t("auth.password_hint")}
              </p>
            )}

            {error && (
              <p role="alert" className="callout callout-error">
                {error}
              </p>
            )}
            <button type="submit" className="block" disabled={busy}>
              {busy ? t("form.sending") : login_ ? t("auth.login") : t("auth.signup")}
            </button>
          </form>

          <p className="auth-switch">
            {login_ ? t("auth.no_account") : t("auth.has_account")}{" "}
            <button type="button" className="link-button" onClick={switchMode} disabled={busy}>
              {login_ ? t("auth.create_account") : t("auth.sign_in_link")}
            </button>
          </p>
        </main>
      </div>
    </div>
  );
}
