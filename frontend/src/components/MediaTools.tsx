/**
 * Tools shared by the players and pictures: playback speed and download.
 *
 * - SpeedControl: a group of toggle buttons (0.75× … 2×) for an <audio> or <video> element. The
 *   default rate is set too, so the choice survives a change of source (next scene). Browsers
 *   keep the pitch of the voice when the speed changes.
 * - DownloadLink: saves an asset already loaded in the page (a blob URL) under a readable name.
 */
import { useEffect, useState, type RefObject } from "react";
import { t } from "../i18n";

export const SPEEDS = [0.75, 1, 1.25, 1.5, 2] as const;

export function SpeedControl({ media }: { media: RefObject<HTMLMediaElement | null> }) {
  const [rate, setRate] = useState(1);

  // a new element or source: keep the speed the learner chose
  useEffect(() => {
    const element = media.current;
    if (element) {
      element.defaultPlaybackRate = rate;
      element.playbackRate = rate;
    }
  });

  return (
    <div className="speed-control" role="group" aria-label={t("media.speed")}>
      <span className="speed-control-label" aria-hidden="true">
        {t("media.speed")}
      </span>
      {SPEEDS.map((speed) => (
        <button
          key={speed}
          type="button"
          className="speed-button"
          aria-pressed={rate === speed}
          onClick={() => setRate(speed)}
        >
          {`${speed}×`}
        </button>
      ))}
    </div>
  );
}

export function DownloadLink({ url, filename, label }: { url: string; filename: string; label: string }) {
  return (
    <a className="button secondary download-link" href={url} download={filename}>
      <span aria-hidden="true">⬇ </span>
      {label}
    </a>
  );
}

/** "Du zygote à la naissance" → "du-zygote-a-la-naissance" (file names without accents). */
export function fileSlug(text: string, fallback = "tuteur"): string {
  const slug = text
    .replace(/œ/g, "oe")
    .replace(/æ/g, "ae")
    .replace(/Œ/g, "Oe")
    .replace(/Æ/g, "Ae")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
  return slug || fallback;
}
