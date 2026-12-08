/**
 * Teacher: create classes, invite students by email and follow who joined.
 *
 * An invitation is a single-use link tied to one email address. The page shows it once, to be
 * copied or sent through the teacher's own email client (``mailto:``): the platform itself does
 * not send email.
 */
import { Copy, Mail, Plus, UserPlus, Users, X } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  api,
  invitationLink,
  type Invitation,
  type SchoolClass,
  type Student,
} from "../api/client";
import { t } from "../i18n";
import { formatDate } from "./HistoryPage";
import { errorMessage } from "./StudentPage";

export function ClassesPage() {
  const [classes, setClasses] = useState<SchoolClass[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    const list = await api.listClasses();
    setClasses(list);
    setSelected((current) => current ?? list[0]?.id ?? null);
  }, []);

  useEffect(() => {
    reload().catch((e) => setError(errorMessage(e)));
  }, [reload]);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const created = await api.createClass(name);
      setName("");
      setSelected(created.id);
      await reload();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const current = classes?.find((c) => c.id === selected) ?? null;
  return (
    <section aria-label={t("classes.title")}>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}

      <form onSubmit={create} className="panel">
        <h2 className="section-title">
          <Plus aria-hidden="true" size={20} />
          {t("classes.new_title")}
        </h2>
        <div className="new-class">
          <label className="field">
            <span>{t("classes.name")}</span>
            <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} />
          </label>
          <button type="submit" disabled={busy || !name.trim()}>
            {t("classes.create")}
          </button>
        </div>
      </form>

      {classes?.length === 0 && (
        <div className="empty-state">
          <Users aria-hidden="true" size={32} />
          <p>{t("classes.empty")}</p>
        </div>
      )}
      {classes && classes.length > 0 && (
        <div className="class-grid" role="group" aria-label={t("classes.pick")}>
          {classes.map((c) => (
            <button
              key={c.id}
              type="button"
              className="class-card"
              aria-pressed={c.id === selected}
              onClick={() => setSelected(c.id)}
            >
              <span className="class-banner" aria-hidden="true" />
              <strong>{c.name}</strong>
              <span>
                <Users aria-hidden="true" size={16} />
                {t("classes.count", { count: c.student_count })}
              </span>
            </button>
          ))}
        </div>
      )}
      {current && <ClassDetail key={current.id} schoolClass={current} onChange={reload} />}
    </section>
  );
}

function ClassDetail({
  schoolClass,
  onChange,
}: {
  schoolClass: SchoolClass;
  onChange: () => Promise<void>;
}) {
  const [students, setStudents] = useState<Student[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [email, setEmail] = useState("");
  const [created, setCreated] = useState<{ email: string; link: string; days: number } | null>(
    null,
  );
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [s, i] = await Promise.all([
      api.classStudents(schoolClass.id),
      api.classInvitations(schoolClass.id),
    ]);
    setStudents(s);
    setInvitations(i);
  }, [schoolClass.id]);

  useEffect(() => {
    load().catch((e) => setError(errorMessage(e)));
  }, [load]);

  async function invite(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setCopied(false);
    try {
      const invitation = await api.invite(schoolClass.id, email);
      const days = Math.round(
        (Date.parse(invitation.expires_at) - Date.parse(invitation.created_at)) / 86_400_000,
      );
      setCreated({ email: invitation.email, link: invitationLink(invitation.token), days });
      setEmail("");
      await load();
    } catch (e) {
      setError(
        e instanceof ApiError && e.code === "already_member"
          ? t("classes.already_member")
          : errorMessage(e),
      );
    } finally {
      setBusy(false);
    }
  }

  async function copy(link: string) {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setCopied(false); // the link stays selectable in the field
    }
  }

  async function act(task: () => Promise<void>) {
    setError(null);
    try {
      await task();
      await Promise.all([load(), onChange()]);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const mailto = (target: { email: string; link: string }) =>
    `mailto:${encodeURIComponent(target.email)}?subject=${encodeURIComponent(
      t("classes.mail_subject"),
    )}&body=${encodeURIComponent(
      t("classes.mail_body", { class: schoolClass.name, link: target.link }),
    )}`;

  return (
    <section aria-labelledby="class-detail-title">
      <h2 id="class-detail-title">{schoolClass.name}</h2>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
      <div className="two-col">
        <div className="panel">
          <h3 className="section-title">
            <Users aria-hidden="true" size={20} />
            {t("classes.students", { count: students.length })}
          </h3>
          {students.length === 0 ? (
            <p className="muted">
              {t("classes.no_students")} {t("classes.empty_students_hint")}
            </p>
          ) : (
            <ul className="plain-list">
              {students.map((s) => (
                <li key={s.id}>
                  <span className="person">
                    <span className="avatar" aria-hidden="true">
                      {s.display_name.trim().charAt(0).toUpperCase() || "?"}
                    </span>
                    <span>
                      <strong>{s.display_name}</strong>
                      <small>
                        {s.email} · {t("classes.joined_on", { date: formatDate(s.joined_at) })}
                      </small>
                    </span>
                  </span>
                  <button
                    type="button"
                    className="ghost"
                    aria-label={t("classes.remove", { name: s.display_name })}
                    title={t("classes.remove", { name: s.display_name })}
                    onClick={() =>
                      window.confirm(t("classes.remove_confirm", { name: s.display_name })) &&
                      void act(() => api.removeStudent(schoolClass.id, s.id))
                    }
                  >
                    <X aria-hidden="true" size={18} />
                  </button>
                </li>
              ))}
            </ul>
          )}

          {invitations.length > 0 && (
            <>
              <h3>{t("classes.invitations")}</h3>
              <ul className="plain-list">
                {invitations.map((i) => (
                  <li key={i.id}>
                    <span>
                      {i.email}{" "}
                      <span
                        className={`pill ${
                          i.status === "accepted" ? "pill-ok" : i.status === "pending" ? "pill-warn" : "pill-muted"
                        }`}
                      >
                        {t(`classes.status.${i.status}`)}
                      </span>
                    </span>
                    {i.status === "pending" && (
                      <button
                        type="button"
                        className="ghost"
                        aria-label={t("classes.revoke", { email: i.email })}
                        title={t("classes.revoke", { email: i.email })}
                        onClick={() => void act(() => api.revokeInvitation(schoolClass.id, i.id))}
                      >
                        <X aria-hidden="true" size={18} />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>

        <div className="panel">
          <form onSubmit={invite}>
            <h3 className="section-title">
              <UserPlus aria-hidden="true" size={20} />
              {t("classes.invite_title")}
            </h3>
            <label className="field">
              <span>{t("classes.invite_email")}</span>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                maxLength={254}
                autoComplete="off"
              />
            </label>
            <button type="submit" className="block" disabled={busy || !email.trim()}>
              {t("classes.invite_send")}
            </button>
          </form>

          {created && (
            <div className="callout callout-success stack" role="status">
              <p>{t("classes.invite_created", { email: created.email, days: created.days })}</p>
              <label className="field">
                <span>{t("classes.link")}</span>
                <input value={created.link} readOnly onFocus={(e) => e.currentTarget.select()} />
              </label>
              <div className="row">
                <button type="button" onClick={() => void copy(created.link)}>
                  <Copy aria-hidden="true" size={18} />
                  {t("classes.copy")}
                </button>
                <a className="button secondary" href={mailto(created)}>
                  <Mail aria-hidden="true" size={18} />
                  {t("classes.mail")}
                </a>
              </div>
              {copied && <p>{t("classes.copied")}</p>}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
