/**
 * Safety alerts, newest first: what the student wrote (start of the message), why it was
 * flagged, and a "seen" action. Shared by the teacher's Alerts page and the parent space.
 */
import type { SafetyAlert } from "../api/client";
import { t, type MessageKey } from "../i18n";

const CATEGORY: Record<string, MessageKey> = {
  Violent: "alerts.cat.violent",
  "Non-violent Illegal Acts": "alerts.cat.illegal",
  "Sexual Content or Sexual Acts": "alerts.cat.sexual",
  "Suicide & Self-Harm": "alerts.cat.self_harm",
};

export function AlertList({
  alerts,
  showStudent,
  onSeen,
}: {
  alerts: SafetyAlert[];
  showStudent: boolean;
  onSeen: (alert: SafetyAlert) => void;
}) {
  if (alerts.length === 0) return <p className="muted">{t("alerts.none")}</p>;
  return (
    <ul className="alert-list">
      {alerts.map((alert) => {
        const reasons = alert.categories.filter((c) => c in CATEGORY).map((c) => t(CATEGORY[c]));
        return (
          <li
            key={alert.id}
            className={`alert-item alert-${alert.severity}${alert.seen ? " alert-seen" : ""}`}
          >
            <div className="alert-head">
              <strong>
                {alert.kind === "distress" ? t("alerts.kind.distress") : t("alerts.kind.harmful_request")}
              </strong>
              <span className={`alert-badge alert-badge-${alert.severity}`}>
                {alert.severity === "high" ? t("alerts.severity.high") : t("alerts.severity.medium")}
              </span>
              <time dateTime={alert.created_at} className="muted">
                {new Date(alert.created_at).toLocaleString()}
              </time>
            </div>
            {showStudent && (
              <p>
                {t("alerts.student")} : <strong>{alert.student_name ?? alert.student_ref}</strong>
              </p>
            )}
            <blockquote dir="auto">{alert.excerpt}</blockquote>
            {reasons.length > 0 && (
              <p className="muted">
                {t("alerts.reasons")} : {reasons.join(", ")}
              </p>
            )}
            {alert.seen ? (
              <p className="muted">✓ {t("alerts.seen")}</p>
            ) : (
              <button type="button" className="btn-secondary" onClick={() => onSeen(alert)}>
                {t("alerts.mark_seen")}
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}
