/**
 * Teacher: create classes, invite students by email and follow who joined.
 *
 * An invitation is a single-use link tied to one email address. The page shows it once, to be
 * copied or sent through the teacher's own email client (``mailto:``): the platform itself does
 * not send email.
 */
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
    <section aria-labelledby="classes-title">
      <h2 id="classes-title">{t("classes.title")}</h2>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}

      <form onSubmit={create} className="panel row-form">
        <label className="field">
          <span>{t("classes.name")}</span>
          <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} />
        </label>
        <button type="submit" disabled={busy || !name.trim()}>
          {t("classes.create")}
        </button>
      </form>

      {classes?.length === 0 && <p className="muted">{t("classes.empty")}</p>}
      {classes && classes.length > 0 && (
        <label className="field">
          <span>{t("classes.pick")}</span>
          <select value={selected ?? ""} onChange={(e) => setSelected(e.target.value)}>
            {classes.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.student_count})
              </option>
            ))}
          </select>
        </label>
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
    <div className="panel">
      <h3>{schoolClass.name}</h3>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}

      <h4>{t("classes.students", { count: students.length })}</h4>
      {students.length === 0 ? (
        <p className="muted">{t("classes.no_students")}</p>
      ) : (
        <ul className="plain-list">
          {students.map((s) => (
            <li key={s.id} className="row">
              <span>
                <strong>{s.display_name}</strong> — {s.email} ·{" "}
                {t("classes.joined_on", { date: formatDate(s.joined_at) })}
              </span>
              <button
                type="button"
                className="secondary"
                onClick={() =>
                  window.confirm(t("classes.remove_confirm", { name: s.display_name })) &&
                  void act(() => api.removeStudent(schoolClass.id, s.id))
                }
              >
                {t("classes.remove", { name: s.display_name })}
              </button>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={invite}>
        <h4>{t("classes.invite_title")}</h4>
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
        <button type="submit" disabled={busy || !email.trim()}>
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
              {t("classes.copy")}
            </button>
            <a className="button secondary" href={mailto(created)}>
              {t("classes.mail")}
            </a>
          </div>
          {copied && <p>{t("classes.copied")}</p>}
        </div>
      )}

      {invitations.length > 0 && (
        <>
          <h4>{t("classes.invitations")}</h4>
          <ul className="plain-list">
            {invitations.map((i) => (
              <li key={i.id} className="row">
                <span>
                  {i.email} — {t(`classes.status.${i.status}`)}
                </span>
                {i.status === "pending" && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => void act(() => api.revokeInvitation(schoolClass.id, i.id))}
                  >
                    {t("classes.revoke", { email: i.email })}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
