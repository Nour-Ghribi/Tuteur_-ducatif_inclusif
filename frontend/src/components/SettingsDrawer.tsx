/**
 * Side panel holding the accessibility preferences (and, once signed in, the account actions).
 * A modal dialog: focus moves into it, Tab stays inside, Escape or the backdrop closes it and
 * focus returns to the button that opened it.
 */
import { X } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { PreferencesPanel } from "../a11y/PreferencesPanel";
import { t } from "../i18n";

const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function SettingsDrawer({ onClose, children }: { onClose(): void; children?: ReactNode }) {
  const panel = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    closeButton.current?.focus();
    return () => opener?.focus();
  }, []);

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "Escape") {
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.key !== "Tab" || !panel.current) return;
    const items = Array.from(panel.current.querySelectorAll<HTMLElement>(FOCUSABLE));
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} aria-hidden="true" />
      <div
        ref={panel}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        onKeyDown={onKeyDown}
      >
        <div className="drawer-header">
          <h2 id="settings-title">{t("settings.title")}</h2>
          <button
            ref={closeButton}
            type="button"
            className="ghost"
            onClick={onClose}
            aria-label={t("settings.close")}
          >
            <X aria-hidden="true" size={20} />
          </button>
        </div>
        <div className="drawer-body">
          <section className="drawer-section">
            <PreferencesPanel />
          </section>
          {children && <section className="drawer-section">{children}</section>}
        </div>
      </div>
    </>
  );
}
