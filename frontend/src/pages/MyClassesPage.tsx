/** Student: the classes they joined, their courses, and the invitations waiting for an answer. */
import { BookOpen, MessageSquareText, School } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Course, type CourseDocument, type PendingInvitation, type SchoolClass } from "../api/client";
import { DocumentList } from "../components/DocumentList";
import { InvitationInbox } from "../components/InvitationInbox";
import { t } from "../i18n";
import { errorMessage } from "./StudentPage";

export function MyClassesPage({
  email,
  invitations,
  onInvitationsChanged,
  onStudy,
}: {
  email: string;
  invitations: PendingInvitation[];
  onInvitationsChanged(): Promise<void>;
  /** Opens the tutor on this course. */
  onStudy(courseId: string): void;
}) {
  const [classes, setClasses] = useState<SchoolClass[] | null>(null);
  const [courses, setCourses] = useState<Course[]>([]);
  const [documents, setDocuments] = useState<Record<string, CourseDocument[]>>({});
  const [error, setError] = useState<string | null>(null);

  const loadClasses = () =>
    Promise.all([api.listClasses(), api.listCourses().catch(() => [] as Course[])])
      .then(async ([cls, crs]) => {
        setClasses(cls);
        setCourses(crs);
        const details = await Promise.all(crs.map((c) => api.getCourse(c.id).catch(() => ({ ...c, documents: [] }))));
        setDocuments(Object.fromEntries(details.map((d) => [d.id, d.documents])));
      })
      .catch((e) => setError(errorMessage(e)));

  useEffect(() => {
    void loadClasses();
  }, []);

  return (
    <>
      <InvitationInbox
        invitations={invitations}
        onChanged={async () => {
          await Promise.all([onInvitationsChanged(), loadClasses()]);
        }}
      />

      <section aria-labelledby="joined-title">
        <h2 id="joined-title" className="section-title">
          <School aria-hidden="true" size={20} />
          {t("my_classes.joined_title")}
        </h2>
        {error && (
          <p role="alert" className="callout callout-error">
            {error}
          </p>
        )}
        {classes?.length === 0 && (
          <div className="empty-state">
            <School aria-hidden="true" size={32} />
            <p>{t("my_classes.empty")}</p>
            <p>{t("my_classes.how")}</p>
            <p>
              <strong>{t("my_classes.your_email", { email })}</strong>
            </p>
          </div>
        )}
        {classes && classes.length > 0 && (
          <ul className="class-grid">
            {classes.map((c) => (
              <li key={c.id} className="class-card">
                <span className="class-banner" aria-hidden="true" />
                <strong>{c.name}</strong>
                <span>{t("my_classes.teacher", { name: c.teacher_name })}</span>
                <ClassCourses
                  courses={courses.filter((k) => k.class_id === c.id)}
                  documents={documents}
                  onStudy={onStudy}
                />
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}

function ClassCourses({
  courses,
  documents,
  onStudy,
}: {
  courses: Course[];
  documents: Record<string, CourseDocument[]>;
  onStudy(courseId: string): void;
}) {
  return (
    <div className="class-courses">
      <h3>{t("my_classes.courses")}</h3>
      {courses.length === 0 && <p className="muted small">{t("my_classes.no_courses")}</p>}
      {courses.map((course) => (
        <div key={course.id} className="class-course">
          <div className="class-course-head">
            <strong>
              <BookOpen aria-hidden="true" size={16} /> {course.title}
            </strong>
            <button type="button" onClick={() => onStudy(course.id)}>
              <MessageSquareText aria-hidden="true" size={18} />
              {t("courses.study")}
              <span className="sr-only"> : {course.title}</span>
            </button>
          </div>
          {course.description && <p className="muted small">{course.description}</p>}
          <DocumentList documents={documents[course.id] ?? []} />
        </div>
      ))}
    </div>
  );
}
