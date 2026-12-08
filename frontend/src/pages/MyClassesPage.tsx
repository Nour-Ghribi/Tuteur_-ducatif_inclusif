/** Student: the classes they joined, and the invitations waiting for an answer. */
import { School } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type PendingInvitation, type SchoolClass } from "../api/client";
import { InvitationInbox } from "../components/InvitationInbox";
import { t } from "../i18n";
import { errorMessage } from "./StudentPage";

export function MyClassesPage({
  email,
  invitations,
  onInvitationsChanged,
}: {
  email: string;
  invitations: PendingInvitation[];
  onInvitationsChanged(): Promise<void>;
}) {
  const [classes, setClasses] = useState<SchoolClass[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadClasses = () =>
    api
      .listClasses()
      .then(setClasses)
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
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}
