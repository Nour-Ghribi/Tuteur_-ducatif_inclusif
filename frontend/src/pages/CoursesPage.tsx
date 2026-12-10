/**
 * Teacher: the courses of each class and their documents. What is uploaded here is the corpus
 * the tutor retrieves from when the students of the class ask it something.
 */
import { BookOpen, Pencil, Plus, Trash2, Upload } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import {
  ACCEPTED_FILES,
  api,
  type Course,
  type CourseDetail,
  type CourseDocument,
  type SchoolClass,
} from "../api/client";
import { DocumentList, fileError } from "../components/DocumentList";
import { t } from "../i18n";
import { errorMessage } from "./StudentPage";

const MAX_MB = 25;

export function CoursesPage() {
  const [classes, setClasses] = useState<SchoolClass[] | null>(null);
  const [classId, setClassId] = useState("");
  const [courses, setCourses] = useState<Course[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const reload = useCallback(async () => {
    const list = await api.listCourses();
    setCourses(list);
    return list;
  }, []);

  useEffect(() => {
    Promise.all([api.listClasses(), reload()])
      .then(([cls]) => {
        setClasses(cls);
        setClassId((current) => current || cls[0]?.id || "");
      })
      .catch((e) => setError(errorMessage(e)));
  }, [reload]);

  const inClass = courses.filter((c) => c.class_id === classId);
  const current = inClass.find((c) => c.id === selected) ?? inClass[0] ?? null;

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await api.createCourse(classId, title, description);
      setTitle("");
      setDescription("");
      await reload();
      setSelected(created.id);
      setNotice(t("courses.created", { title: created.title }));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  if (classes === null && !error) {
    return (
      <p role="status" className="muted">
        {t("auth.loading")}
      </p>
    );
  }
  return (
    <section aria-label={t("page.courses.title")}>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
      <p role="status" className={notice ? "callout callout-success" : "sr-only"}>
        {notice}
      </p>

      {classes?.length === 0 ? (
        <p className="callout callout-warning">{t("courses.no_class")}</p>
      ) : (
        <>
          <label className="field class-picker">
            <span>{t("courses.class_pick")}</span>
            <select
              value={classId}
              onChange={(e) => {
                setClassId(e.target.value);
                setSelected(null);
                setNotice(null);
              }}
            >
              {classes?.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>

          <div className="courses-layout">
            <div>
              <form onSubmit={create} className="panel">
                <h2 className="section-title">
                  <Plus aria-hidden="true" size={20} />
                  {t("courses.new_title")}
                </h2>
                <label className="field">
                  <span>{t("courses.title_label")}</span>
                  <input value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={160} />
                </label>
                <label className="field">
                  <span>{t("courses.description_label")}</span>
                  <textarea
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    maxLength={2000}
                    rows={2}
                  />
                </label>
                <button type="submit" className="block" disabled={busy || !title.trim() || !classId}>
                  {t("courses.create")}
                </button>
              </form>

              <h2 className="section-title">
                <BookOpen aria-hidden="true" size={20} />
                {t("courses.list_label")}
              </h2>
              {inClass.length === 0 ? (
                <p className="muted">{t("courses.empty")}</p>
              ) : (
                <ul className="course-list">
                  {inClass.map((c) => (
                    <li key={c.id}>
                      <button
                        type="button"
                        className="course-item"
                        aria-pressed={current?.id === c.id}
                        onClick={() => {
                          setSelected(c.id);
                          setNotice(null);
                        }}
                      >
                        <strong>{c.title}</strong>
                        <span>{t("courses.count", { count: c.document_count })}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {current && (
              <CourseEditor
                key={current.id}
                courseId={current.id}
                onChanged={async () => {
                  await reload();
                }}
                onDeleted={async (deletedTitle) => {
                  setSelected(null);
                  await reload();
                  setNotice(t("courses.deleted", { title: deletedTitle }));
                }}
              />
            )}
          </div>
        </>
      )}
    </section>
  );
}

function CourseEditor({
  courseId,
  onChanged,
  onDeleted,
}: {
  courseId: string;
  onChanged(): Promise<void>;
  onDeleted(title: string): Promise<void>;
}) {
  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [progress, setProgress] = useState<string | null>(null);
  const [messages, setMessages] = useState<{ text: string; ok: boolean }[]>([]);
  const [error, setError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const hintId = useId();

  const load = useCallback(async () => {
    const detail = await api.getCourse(courseId);
    setCourse(detail);
    setTitle(detail.title);
    setDescription(detail.description ?? "");
  }, [courseId]);

  useEffect(() => {
    load().catch((e) => setError(errorMessage(e)));
  }, [load]);

  async function upload(files: FileList | null) {
    if (!files?.length) return;
    setMessages([]);
    const results: { text: string; ok: boolean }[] = [];
    for (const file of Array.from(files)) {
      setProgress(t("courses.uploading", { name: file.name }));
      try {
        const document = await api.uploadDocument(courseId, file);
        results.push(
          document.status === "ready"
            ? { text: t("courses.uploaded", { name: file.name, chunks: document.chunk_count }), ok: true }
            : { text: t("courses.uploaded_empty", { name: file.name }), ok: false },
        );
      } catch (e) {
        results.push({ text: t("courses.upload_failed", { name: file.name, reason: fileError(e) }), ok: false });
      }
    }
    setProgress(null);
    setMessages(results);
    if (fileInput.current) fileInput.current.value = "";
    await Promise.all([load(), onChanged()]);
  }

  async function removeDocument(document: CourseDocument) {
    if (!window.confirm(t("courses.doc_delete_confirm", { name: document.filename }))) return;
    try {
      await api.deleteDocument(courseId, document.id);
      await Promise.all([load(), onChanged()]);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    try {
      await api.updateCourse(courseId, { title, description });
      setEditing(false);
      setMessages([{ text: t("courses.updated"), ok: true }]);
      await Promise.all([load(), onChanged()]);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function remove() {
    if (!course || !window.confirm(t("courses.delete_confirm", { title: course.title }))) return;
    try {
      await api.deleteCourse(courseId);
      await onDeleted(course.title);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  if (!course) {
    return error ? (
      <p role="alert" className="callout callout-error">
        {error}
      </p>
    ) : (
      <p role="status" className="muted">
        {t("auth.loading")}
      </p>
    );
  }
  return (
    <section className="panel course-editor" aria-labelledby="course-title">
      {editing ? (
        <form onSubmit={save}>
          <h2 id="course-title" className="sr-only">
            {course.title}
          </h2>
          <label className="field">
            <span>{t("courses.title_label")}</span>
            <input value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={160} autoFocus />
          </label>
          <label className="field">
            <span>{t("courses.description_label")}</span>
            <textarea value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} rows={2} />
          </label>
          <div className="row">
            <button type="submit" disabled={!title.trim()}>
              {t("classes.save")}
            </button>
            <button type="button" className="secondary" onClick={() => setEditing(false)}>
              {t("classes.cancel")}
            </button>
          </div>
        </form>
      ) : (
        <div className="detail-header">
          <div>
            <h2 id="course-title">{course.title}</h2>
            {course.description && <p className="muted">{course.description}</p>}
          </div>
          <div className="row-actions">
            <button type="button" className="secondary" onClick={() => setEditing(true)}>
              <Pencil aria-hidden="true" size={18} />
              {t("courses.edit")}
            </button>
            <button type="button" className="danger" onClick={() => void remove()}>
              <Trash2 aria-hidden="true" size={18} />
              {t("courses.delete")}
            </button>
          </div>
        </div>
      )}

      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}

      <div className="dropzone">
        <Upload aria-hidden="true" size={28} />
        <label className="button upload-button">
          {t("courses.upload")}
          <input
            ref={fileInput}
            type="file"
            className="sr-only"
            accept={ACCEPTED_FILES}
            multiple
            aria-describedby={hintId}
            disabled={progress !== null}
            onChange={(e) => void upload(e.target.files)}
          />
        </label>
        <p id={hintId} className="muted">
          {t("courses.upload_hint", { max: MAX_MB })}
        </p>
      </div>
      <div role="status">
        {progress && <p className="muted">{progress}</p>}
        {messages.map((m) => (
          <p key={m.text} className={`callout ${m.ok ? "callout-success" : "callout-warning"}`}>
            {m.text}
          </p>
        ))}
      </div>

      <h3>{t("courses.documents", { count: course.documents.length })}</h3>
      {course.documents.length === 0 ? (
        <p className="muted">{t("courses.no_documents")}</p>
      ) : (
        <DocumentList documents={course.documents} onDelete={(d) => void removeDocument(d)} />
      )}
    </section>
  );
}
