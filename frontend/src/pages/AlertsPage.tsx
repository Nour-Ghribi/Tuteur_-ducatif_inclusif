/**
 * AlertsPage (teacher): the messages of their students that the safety guard flagged — a child
 * saying they are in danger, or asking for something harmful (weapons, theft...).
 */
import { useCallback, useEffect, useState } from "react";
import { api, type SafetyAlert } from "../api/client";
import { AlertList } from "../components/AlertList";
import { t } from "../i18n";
import { errorMessage } from "./StudentPage";

export function AlertsPage() {
  const [alerts, setAlerts] = useState<SafetyAlert[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .safetyAlerts()
      .then(setAlerts)
      .catch((e) => setError(errorMessage(e)));
  }, []);
  useEffect(load, [load]);

  async function markSeen(alert: SafetyAlert) {
    try {
      await api.markAlertSeen(alert.id);
      load();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const unseen = alerts?.filter((a) => !a.seen).length ?? 0;
  return (
    <section className="panel" aria-labelledby="alerts-title">
      <h2 id="alerts-title">{t("alerts.title")}</h2>
      <p className="muted">{t("alerts.teacher_intro")}</p>
      {unseen > 0 && (
        <p className="callout callout-warning" role="status">
          {t("alerts.unseen", { count: unseen })}
        </p>
      )}
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
      {alerts && <AlertList alerts={alerts} showStudent onSeen={markSeen} />}
    </section>
  );
}
