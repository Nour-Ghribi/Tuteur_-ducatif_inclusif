/**
 * Teacher: manage classes (create, rename, delete) and their students (invite, move to another
 * class, remove from the class).
 *
 * An invitation is a single-use link tied to one email address. The page shows it once, to be
 * copied or sent through the teacher's own email client (``mailto:``): the platform itself does
 * not send email. Student accounts belong to the students: a teacher manages who is in their
 * classes, never the account itself.
 */
import {
  ArrowRightLeft,
  Copy,
  Mail,
  Pencil,
  Plus,
  Search,
  Trash2,
  UserPlus,
  Users,
  X,
} from "lucide-react";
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
  const [notice, setNotice] = useState<string | null>(null);

  const reload = useCallback(async () => {
    const list = await api.listClasses();
    setClasses(list);
    // keep the selection while it exists (it may just have been deleted)
    setSelected((current) => (list.some((c) => c.id === current) ? current : (list[0]?.id ?? null)));
  }, []);

  useEffect(() => {
    reload().catch((e) => setError(errorMessage(e)));
  }, [reload]);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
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
      <p role="status" className={notice ? "callout callout-success" : "sr-only"}>
        {notice}
      </p>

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
              onClick={() => {
                setSelected(c.id);
                setNotice(null);
              }}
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
      {current && classes && (
        <ClassDetail
          key={current.id}
          schoolClass={current}
          otherClasses={classes.filter((c) => c.id !== current.id)}
          onChange={reload}
          onNotice={setNotice}
        />
      )}
    </section>
  );
}

function ClassDetail({
  schoolClass,
  otherClasses,
  onChange,
  onNotice,
}: {
  schoolClass: SchoolClass;
  otherClasses: SchoolClass[];
  onChange: () => Promise<void>;
  onNotice: (message: string | null) => void;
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
  const [renaming, setRenaming] = useState(false);
  const [newName, setNewName] = useState(schoolClass.name);
  const [query, setQuery] = useState("");
  const [moving, setMoving] = useState<string | null>(null);
  const [target, setTarget] = useState("");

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

  /** Runs a change, then refreshes this class and the class list (student counts). */
  async function act(task: () => Promise<void>, done?: string) {
    setError(null);
    onNotice(null);
    setBusy(true);
    try {
      await task();
      await Promise.all([load(), onChange()]);
      if (done) onNotice(done);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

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

  function rename(event: FormEvent) {
    event.preventDefault();
    void act(async () => {
      await api.renameClass(schoolClass.id, newName);
      setRenaming(false);
    }, t("classes.renamed"));
  }

  async function removeClass() {
    if (!window.confirm(t("classes.delete_confirm", { name: schoolClass.name }))) return;
    setError(null);
    setBusy(true);
    try {
      await api.deleteClass(schoolClass.id);
      onNotice(t("classes.deleted", { name: schoolClass.name }));
      await onChange(); // this detail unmounts: the next class is selected
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  function move(event: FormEvent, student: Student) {
    event.preventDefault();
    const destination = otherClasses.find((c) => c.id === target);
    if (!destination) return;
    void act(async () => {
      await api.moveStudent(schoolClass.id, student.id, destination.id);
      setMoving(null);
    }, t("classes.moved", { name: student.display_name, class: destination.name }));
  }

  async function copy(link: string) {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setCopied(false); // the link stays selectable in the field
    }
  }

  const mailto = (to: { email: string; link: string }) =>
    `mailto:${encodeURIComponent(to.email)}?subject=${encodeURIComponent(
      t("classes.mail_subject"),
    )}&body=${encodeURIComponent(t("classes.mail_body", { class: schoolClass.name, link: to.link }))}`;

  const needle = query.trim().toLowerCase();
  const shown = needle
    ? students.filter(
        (s) => s.display_name.toLowerCase().includes(needle) || s.email.toLowerCase().includes(needle),
      )
    : students;

  return (
    <section aria-labelledby="class-detail-title">
      <div className="detail-header">
        {renaming ? (
          <form onSubmit={rename} className="rename-form">
            <label className="field">
              <span>{t("classes.rename_label")}</span>
              <input
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                required
                maxLength={120}
                autoFocus
              />
            </label>
            <button type="submit" disabled={busy || !newName.trim()}>
              {t("classes.save")}
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setRenaming(false);
                setNewName(schoolClass.name);
              }}
            >
              {t("classes.cancel")}
            </button>
          </form>
        ) : (
          <h2 id="class-detail-title">{schoolClass.name}</h2>
        )}
        {renaming && (
          <h2 id="class-detail-title" className="sr-only">
            {schoolClass.name}
          </h2>
        )}
        {!renaming && (
          <div className="row-actions" role="group" aria-label={t("classes.actions")}>
            <button type="button" className="secondary" onClick={() => setRenaming(true)} disabled={busy}>
              <Pencil aria-hidden="true" size={18} />
              {t("classes.rename")}
            </button>
            <button type="button" className="danger" onClick={() => void removeClass()} disabled={busy}>
              <Trash2 aria-hidden="true" size={18} />
              {t("classes.delete")}
            </button>
          </div>
        )}
      </div>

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
            <>
              {students.length > 3 && (
                <label className="field search-field">
                  <span className="sr-only">{t("classes.search")}</span>
                  <Search aria-hidden="true" size={18} />
                  <input
                    type="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={t("classes.search")}
                  />
                </label>
              )}
              {shown.length === 0 && <p className="muted">{t("classes.no_match")}</p>}
              <ul className="plain-list">
                {shown.map((s) => (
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
                    <span className="row-actions">
                      {otherClasses.length > 0 && (
                        <button
                          type="button"
                          className="ghost"
                          aria-label={t("classes.move", { name: s.display_name })}
                          title={t("classes.move", { name: s.display_name })}
                          aria-expanded={moving === s.id}
                          onClick={() => {
                            setMoving(moving === s.id ? null : s.id);
                            setTarget(otherClasses[0].id);
                          }}
                          disabled={busy}
                        >
                          <ArrowRightLeft aria-hidden="true" size={18} />
                        </button>
                      )}
                      <button
                        type="button"
                        className="ghost"
                        aria-label={t("classes.remove", { name: s.display_name })}
                        title={t("classes.remove", { name: s.display_name })}
                        disabled={busy}
                        onClick={() =>
                          window.confirm(t("classes.remove_confirm", { name: s.display_name })) &&
                          void act(
                            () => api.removeStudent(schoolClass.id, s.id),
                            t("classes.removed", { name: s.display_name }),
                          )
                        }
                      >
                        <X aria-hidden="true" size={18} />
                      </button>
                    </span>
                    {moving === s.id && (
                      <form className="move-form" onSubmit={(e) => move(e, s)}>
                        <label className="field">
                          <span>{t("classes.move_to", { name: s.display_name })}</span>
                          <select value={target} onChange={(e) => setTarget(e.target.value)} autoFocus>
                            {otherClasses.map((c) => (
                              <option key={c.id} value={c.id}>
                                {c.name}
                              </option>
                            ))}
                          </select>
                        </label>
                        <button type="submit" disabled={busy}>
                          {t("classes.move_short")}
                        </button>
                        <button type="button" className="secondary" onClick={() => setMoving(null)}>
                          {t("classes.cancel")}
                        </button>
                      </form>
                    )}
                  </li>
                ))}
              </ul>
            </>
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
