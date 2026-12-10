/**
 * ParentSpacePage — the parents' corner of the student's account.
 *
 * Parents have no account of their own: they open this page on their child's account with a
 * parent code (4 to 8 digits) they chose and the child does not know. Inside: the safety alerts
 * (the child said they were in danger, or asked for something harmful) and the progress report.
 * The code stays in memory only and is forgotten when the space is closed.
 */
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiError, api, type ParentSpaceStatus, type SafetyAlert } from "../api/client";
import { AlertList } from "../components/AlertList";
import { t } from "../i18n";
import { UISpecRenderer } from "../renderer/UISpecRenderer";
import type { TutorResponse } from "../ui-schema/schema";
import { errorMessage } from "./StudentPage";

const isoDay = (date: Date) => date.toISOString().slice(0, 10);
const CODE_PATTERN = "[0-9]{4,8}";

function codeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "wrong_parent_code") return t("parent_space.wrong_code");
    if (error.code === "parent_code_locked") return t("parent_space.locked");
  }
  return errorMessage(error);
}

function CodeInput({
  label,
  value,
  onChange,
  autoFocus,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  autoFocus?: boolean;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <input
        type="password"
        inputMode="numeric"
        autoComplete="off"
        pattern={CODE_PATTERN}
        minLength={4}
        maxLength={8}
        value={value}
        onChange={(e) => onChange(e.target.value.replace(/\D/g, ""))}
        autoFocus={autoFocus}
        required
      />
    </label>
  );
}

export function ParentSpacePage() {
  const [status, setStatus] = useState<ParentSpaceStatus | null>(null);
  const [code, setCode] = useState<string | null>(null); // set once the space is open
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api
      .parentSpaceStatus()
      .then(setStatus)
      .catch((e) => setError(errorMessage(e)));
  }, []);
  useEffect(refresh, [refresh]);

  return (
    <section className="panel" aria-labelledby="parent-space-title">
      <h2 id="parent-space-title">{t("parent_space.title")}</h2>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
      {status && !status.code_set && (
        <CreateCode
          onCreated={(created) => {
            setCode(created);
            refresh();
          }}
        />
      )}
      {status?.code_set && code === null && <Unlock locked={status.locked} onOpen={setCode} />}
      {code !== null && <OpenSpace code={code} onClose={() => setCode(null)} onCode={setCode} />}
    </section>
  );
}

function CreateCode({ onCreated }: { onCreated: (code: string) => void }) {
  const [code, setCode] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (code !== confirm) {
      setError(t("parent_space.mismatch"));
      return;
    }
    try {
      await api.setParentCode(code);
      onCreated(code);
    } catch (e) {
      setError(codeError(e));
    }
  }

  return (
    <form onSubmit={onSubmit}>
      <p>{t("parent_space.intro")}</p>
      <p className="callout callout-info">{t("parent_space.create_hint")}</p>
      <CodeInput label={t("parent_space.new_code")} value={code} onChange={setCode} autoFocus />
      <CodeInput label={t("parent_space.confirm_code")} value={confirm} onChange={setConfirm} />
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
      <button type="submit">{t("parent_space.create")}</button>
    </form>
  );
}

function Unlock({ locked, onOpen }: { locked: boolean; onOpen: (code: string) => void }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(locked ? t("parent_space.locked") : null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.parentAlerts(code); // checks the code
      onOpen(code);
    } catch (e) {
      setError(codeError(e));
      setCode("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit}>
      <p>{t("parent_space.intro")}</p>
      <CodeInput label={t("parent_space.code")} value={code} onChange={setCode} autoFocus />
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
      <button type="submit" disabled={busy}>
        {busy ? t("form.sending") : t("parent_space.open")}
      </button>
    </form>
  );
}

function OpenSpace({
  code,
  onClose,
  onCode,
}: {
  code: string;
  onClose: () => void;
  onCode: (code: string) => void;
}) {
  const [alerts, setAlerts] = useState<SafetyAlert[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .parentAlerts(code)
      .then(setAlerts)
      .catch((e) => setError(codeError(e)));
  }, [code]);
  useEffect(load, [load]);

  async function markSeen(alert: SafetyAlert) {
    try {
      await api.parentMarkSeen(code, alert.id);
      load();
    } catch (e) {
      setError(codeError(e));
    }
  }

  return (
    <>
      <div className="parent-space-bar">
        <p className="muted">{t("parent_space.opened")}</p>
        <button type="button" className="btn-secondary" onClick={onClose}>
          {t("parent_space.close")}
        </button>
      </div>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}

      <h3>{t("parent_space.alerts_title")}</h3>
      <p className="muted">{t("parent_space.alerts_intro")}</p>
      {alerts && <AlertList alerts={alerts} showStudent={false} onSeen={markSeen} />}

      <h3>{t("parent_space.report_title")}</h3>
      <ChildReport code={code} />

      <details className="parent-space-settings">
        <summary>{t("parent_space.change_code")}</summary>
        <ChangeCode current={code} onChanged={onCode} />
      </details>
    </>
  );
}

function ChildReport({ code }: { code: string }) {
  const today = new Date();
  const [start, setStart] = useState(isoDay(new Date(today.getTime() - 30 * 86_400_000)));
  const [end, setEnd] = useState(isoDay(today));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [response, setResponse] = useState<TutorResponse | null>(null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setResponse(await api.parentSpaceReport({ code, period_start: start, period_end: end }));
    } catch (e) {
      setResponse(null);
      setError(codeError(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <form onSubmit={onSubmit} className="parent-report-form">
        <label className="field">
          <span>{t("parent.start")}</span>
          <input type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} required />
        </label>
        <label className="field">
          <span>{t("parent.end")}</span>
          <input
            type="date"
            value={end}
            min={start}
            max={isoDay(today)}
            onChange={(e) => setEnd(e.target.value)}
            required
          />
        </label>
        <button type="submit" disabled={busy}>
          {busy ? t("form.sending") : t("parent.send")}
        </button>
      </form>
      {error && (
        <p role="alert" className="callout callout-error">
          {error}
        </p>
      )}
      {response && <UISpecRenderer ui={response.ui} />}
    </>
  );
}

function ChangeCode({ current, onChanged }: { current: string; onChanged: (code: string) => void }) {
  const [code, setCode] = useState("");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    try {
      await api.setParentCode(code, current);
      onChanged(code);
      setCode("");
      setMessage({ ok: true, text: t("parent_space.code_changed") });
    } catch (e) {
      setMessage({ ok: false, text: codeError(e) });
    }
  }

  return (
    <form onSubmit={onSubmit}>
      <CodeInput label={t("parent_space.new_code")} value={code} onChange={setCode} />
      <button type="submit">{t("parent_space.save_code")}</button>
      {message && (
        <p role="status" className={`callout ${message.ok ? "callout-success" : "callout-error"}`}>
          {message.text}
        </p>
      )}
    </form>
  );
}
