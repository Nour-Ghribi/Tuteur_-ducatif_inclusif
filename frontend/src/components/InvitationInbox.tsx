/**
 * Invitations addressed to the signed-in student's email: join or decline them right here, no
 * link needed. Shown on every student page while some are pending, and in "My classes".
 */
import { Mail } from "lucide-react";
import { useState } from "react";
import { api, type PendingInvitation } from "../api/client";
import { invitationError } from "../auth/invitation";
import { getAppLanguage, t } from "../i18n";

const formatDay = (iso: string) =>
  new Date(iso).toLocaleDateString(getAppLanguage(), { dateStyle: "long" });

export function InvitationInbox({
  invitations,
  onChanged,
}: {
  invitations: PendingInvitation[];
  /** Called after a join or a decline, to refresh the list (and the joined classes). */
  onChanged(): Promise<void> | void;
}) {
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(task: () => Promise<string>) {
    setBusy(true);
    setMessage(null);
    try {
      const text = await task();
      await onChanged();
      setMessage({ text, ok: true });
    } catch (e) {
      setMessage({ text: invitationError(e), ok: false });
      await onChanged();
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p role="status" className={message ? `callout ${message.ok ? "callout-success" : "callout-error"}` : "sr-only"}>
        {message?.text}
      </p>
      {invitations.length > 0 && (
        <section className="invite-inbox" aria-labelledby="invite-inbox-title">
          <h2 id="invite-inbox-title" className="section-title">
            <Mail aria-hidden="true" size={20} />
            {t("invite.pending_title")}
          </h2>
          <ul className="card-list">
            {invitations.map((i) => (
              <li key={i.id} className="card list-row">
                <div className="row-main">
                  <p>
                    <strong>{t("invite.banner", { teacher: i.teacher_name, class: i.class_name })}</strong>
                  </p>
                  <p className="muted">{t("invite.expires", { date: formatDay(i.expires_at) })}</p>
                </div>
                <div className="row-actions">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void run(async () => {
                        const joined = await api.acceptMyInvitation(i.id);
                        return t("invite.joined", { class: joined.name });
                      })
                    }
                  >
                    {t("invite.accept")}
                    <span className="sr-only"> : {i.class_name}</span>
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() =>
                      window.confirm(t("invite.decline_confirm", { class: i.class_name })) &&
                      void run(async () => {
                        await api.declineMyInvitation(i.id);
                        return t("invite.declined");
                      })
                    }
                  >
                    {t("invite.decline")}
                    <span className="sr-only"> : {i.class_name}</span>
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
