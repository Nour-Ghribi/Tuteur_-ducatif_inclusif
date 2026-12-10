import { ApiError } from "../api/client";
import { t } from "../i18n";

const PARAM = "invite";

/** The invitation token from a link such as ``https://…/?invite=…``, if any. */
export function readInviteToken(): string | null {
  const token = new URLSearchParams(window.location.search).get(PARAM);
  return token && /^[A-Za-z0-9_-]{20,128}$/.test(token) ? token : null;
}

/** Removes the token from the address bar once used, so it is not shared by accident. */
export function clearInviteToken(): void {
  const url = new URL(window.location.href);
  if (!url.searchParams.has(PARAM)) return;
  url.searchParams.delete(PARAM);
  window.history.replaceState(null, "", url.pathname + url.search + url.hash);
}

/** Plain-language reason an invitation cannot be used. */
export function invitationError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return t("invite.invalid");
    if (error.code === "invitation_used") return t("invite.used");
    if (error.code === "invitation_expired") return t("invite.expired");
    if (error.status === 403) return t("invite.wrong_email");
  }
  return t("error.generic");
}
