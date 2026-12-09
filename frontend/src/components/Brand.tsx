import { GraduationCap } from "lucide-react";
import { t } from "../i18n";

/** Product name and tagline. A paragraph, not a heading: each page has its own h1. */
export function Brand() {
  return (
    <p className="brand">
      <span className="brand-mark" aria-hidden="true">
        <GraduationCap size={22} />
      </span>
      <span>
        {t("app.title")}
        <small>{t("app.tagline")}</small>
      </span>
    </p>
  );
}
