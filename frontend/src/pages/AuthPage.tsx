/**
 * Sign-in and sign-up. Opened from an invitation link (``?invite=…``), the page shows which class
 * the link joins and creates a student account with the invited address.
 */
import { useEffect, useId, useState, type FormEvent } from "react";
import { ApiError, api, type InvitationPreview, type Role } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { clearInviteToken, invitationError } from "../auth/invitation";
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

export function AuthPage({ inviteToken }: { inviteToken: string | null }) {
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

  const title = mode === "login" ? t("auth.login_title") : t("auth.signup_title");
  return (
    <section className="panel auth" aria-labelledby="auth-title">
      <h2 id="auth-title">{title}</h2>
      <p className="muted">{t("auth.intro")}</p>

      {invitation && (
        <div className="callout callout-success">
          <p>{t("invite.banner", { teacher: invitation.teacher_name, class: invitation.class_name })}</p>
          <p>{t("invite.email_note", { email: invitation.email })}</p>
        </div>
      )}
      {invitationProblem && <p className="callout callout-warning">{invitationProblem}</p>}

      <form onSubmit={onSubmit}>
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
        <label className="field">
          <span>{t("auth.password")}</span>
          <input
            type={showPassword ? "text" : "password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            required
            minLength={mode === "signup" ? 8 : 1}
            maxLength={128}
            aria-describedby={mode === "signup" ? hintId : undefined}
          />
        </label>
        {mode === "signup" && (
          <p id={hintId} className="muted">
            {t("auth.password_hint")}
          </p>
        )}
        <label className="check">
          <input
            type="checkbox"
            checked={showPassword}
            onChange={(e) => setShowPassword(e.target.checked)}
          />
          <span>{t("auth.show_password")}</span>
        </label>

        {mode === "signup" && !invited && (
          <fieldset className="field">
            <legend>{t("auth.role")}</legend>
            {(["student", "teacher"] as const).map((r) => (
              <label key={r} className="check">
                <input
                  type="radio"
                  name="role"
                  value={r}
                  checked={role === r}
                  onChange={() => setRole(r)}
                />
                <span>{t(`auth.role.${r}`)}</span>
              </label>
            ))}
          </fieldset>
        )}

        {error && (
          <p role="alert" className="callout callout-error">
            {error}
          </p>
        )}
        <div className="row">
          <button type="submit" disabled={busy}>
            {busy ? t("form.sending") : mode === "login" ? t("auth.login") : t("auth.signup")}
          </button>
          <button type="button" className="secondary" onClick={switchMode} disabled={busy}>
            {mode === "login" ? t("auth.to_signup") : t("auth.to_login")}
          </button>
        </div>
      </form>
    </section>
  );
}
