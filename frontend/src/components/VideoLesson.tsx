/**
 * VideoLesson — the explanatory video.
 *
 * When the backend could render it, the lesson is one MP4 file (illustrations with a slow zoom,
 * narration, karaoke subtitles burned in): a real video player, with playback speeds and a
 * download button. The transcript (a steps block under the player) keeps the text accessible.
 *
 * Otherwise (no ffmpeg, Arabic script) the scenes are played in the browser, ScenePlayer:
 * - each scene is an illustration and a narration whose words are timed; the subtitles are real
 *   text with the spoken word highlighted (karaoke);
 * - the narration of a scene ends → the next scene starts (while playing);
 * - a scene without narration (speech service down) waits for the student: "Next";
 * - clicking a subtitle word replays from that word.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { useActions } from "../api/ActionsContext";
import { t } from "../i18n";
import type { BlockOf } from "../ui-schema/schema";
import { activeWordIndex } from "./AudioPlayer";
import { DownloadLink, SpeedControl, fileSlug } from "./MediaTools";

type Props = { block: BlockOf<"video_lesson"> };

export function VideoLesson({ block }: Props) {
  return block.video_asset_id ? (
    <LessonVideo block={block} assetId={block.video_asset_id} />
  ) : (
    <ScenePlayer block={block} />
  );
}

function LessonVideo({ block, assetId }: Props & { assetId: string }) {
  const actions = useActions();
  const videoRef = useRef<HTMLVideoElement>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!actions) return;
    let cancelled = false;
    let created: string | null = null;
    actions
      .loadAsset(assetId)
      .then((u) => {
        created = u;
        if (!cancelled) setUrl(u);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
      if (created) URL.revokeObjectURL(created);
    };
  }, [actions, assetId]);

  // the file could not be fetched: the scenes still play in the browser
  if (failed) return <ScenePlayer block={block} />;

  return (
    <figure
      className="video-lesson lesson-video"
      lang={block.language ?? undefined}
      aria-label={t("lesson.label", { title: block.title })}
    >
      {url ? (
        <video ref={videoRef} src={url} controls playsInline preload="metadata" className="lesson-video-player">
          {t("lesson.no_video_support")}
        </video>
      ) : (
        <div className="video-loading" role="status" aria-busy="true">
          {t("video.loading")}
        </div>
      )}
      <div className="lesson-video-tools">
        <SpeedControl media={videoRef} />
        {url && <DownloadLink url={url} filename={`${fileSlug(block.title)}.mp4`} label={t("media.download_video")} />}
      </div>
      <figcaption>
        <strong>{block.title}</strong>
        {block.video_duration_ms > 0 && (
          <span className="muted"> · {formatDuration(block.video_duration_ms)}</span>
        )}
        {block.credit && <span className="video-lesson-credit"> · {block.credit}</span>}
      </figcaption>
    </figure>
  );
}

function formatDuration(ms: number): string {
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function ScenePlayer({ block }: Props) {
  const actions = useActions();
  const audioRef = useRef<HTMLAudioElement>(null);
  const rafRef = useRef<number>(0);
  const [urls, setUrls] = useState<Record<string, string>>({});
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [wordIdx, setWordIdx] = useState(-1);

  const scene = block.scenes[index];
  const last = block.scenes.length - 1;
  const audioUrl = scene.audio_asset_id ? urls[scene.audio_asset_id] : undefined;
  const imageUrl = scene.image_asset_id ? urls[scene.image_asset_id] : undefined;

  // Fetch every scene's media once (authenticated), release them when the block goes away
  useEffect(() => {
    if (!actions) return;
    let cancelled = false;
    const created: string[] = [];
    const ids = block.scenes.flatMap((s) =>
      [s.image_asset_id, s.audio_asset_id].filter((v): v is string => Boolean(v)),
    );
    for (const assetId of ids) {
      actions
        .loadAsset(assetId)
        .then((url) => {
          created.push(url);
          if (!cancelled) setUrls((current) => ({ ...current, [assetId]: url }));
        })
        .catch(() => undefined); // the scene keeps its text
    }
    return () => {
      cancelled = true;
      created.forEach((url) => URL.revokeObjectURL(url));
      cancelAnimationFrame(rafRef.current);
    };
  }, [actions, block.scenes]);

  const tick = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || audio.paused) return;
    setWordIdx(activeWordIndex(scene.word_timestamps, audio.currentTime * 1000));
    rafRef.current = requestAnimationFrame(tick);
  }, [scene.word_timestamps]);

  // A new scene while playing: start its narration, or wait for the student if it has none
  useEffect(() => {
    setWordIdx(-1);
    const audio = audioRef.current;
    if (!playing) return;
    if (!audio || !audioUrl) {
      setPlaying(false);
      return;
    }
    audio.currentTime = 0;
    void audio.play()?.catch(() => setPlaying(false));
  }, [index, audioUrl]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = (next: number) => {
    audioRef.current?.pause();
    cancelAnimationFrame(rafRef.current);
    setIndex(Math.max(0, Math.min(last, next)));
  };

  const toggle = () => {
    const audio = audioRef.current;
    if (playing) {
      audio?.pause();
      setPlaying(false);
      return;
    }
    setPlaying(true);
    if (audio && audioUrl) void audio.play()?.catch(() => setPlaying(false));
  };

  const seekTo = (wordIndex: number) => {
    const audio = audioRef.current;
    if (!audio || !audioUrl) return;
    audio.currentTime = scene.word_timestamps[wordIndex].start_ms / 1000;
    setWordIdx(wordIndex);
    setPlaying(true);
    void audio.play()?.catch(() => setPlaying(false));
  };

  const onEnded = () => {
    cancelAnimationFrame(rafRef.current);
    if (index < last) setIndex(index + 1);
    else {
      setPlaying(false);
      setWordIdx(-1);
    }
  };

  const words = scene.word_timestamps.length
    ? scene.word_timestamps.map((w) => w.word)
    : scene.narration.split(/\s+/).filter(Boolean);

  return (
    <figure
      className="video-lesson"
      lang={block.language ?? undefined}
      aria-label={t("lesson.label", { title: block.title })}
    >
      <div className="video-lesson-stage">
        {imageUrl ? (
          <img src={imageUrl} alt={scene.alt_text} />
        ) : (
          <div className="video-lesson-panel" role="img" aria-label={scene.alt_text} />
        )}
        <h3 className="video-lesson-heading">{scene.heading}</h3>
      </div>

      <p className="video-lesson-subtitles">
        {words.map((word, i) => (
          <span
            key={i}
            onClick={() => seekTo(i)}
            className={
              i === wordIdx ? "karaoke-word karaoke-active" : i < wordIdx ? "karaoke-word karaoke-past" : "karaoke-word"
            }
          >
            {word}{" "}
          </span>
        ))}
      </p>
      {!scene.audio_asset_id && <p className="video-lesson-note">{t("lesson.no_audio")}</p>}

      <audio
        ref={audioRef}
        src={audioUrl}
        preload="auto"
        onPlay={() => (rafRef.current = requestAnimationFrame(tick))}
        onPause={() => cancelAnimationFrame(rafRef.current)}
        onEnded={onEnded}
      />

      <div className="video-lesson-controls">
        <button type="button" className="button secondary" onClick={() => go(index - 1)} disabled={index === 0}>
          {t("lesson.previous")}
        </button>
        <button type="button" className="button" onClick={toggle} disabled={!audioUrl} aria-pressed={playing}>
          {playing ? t("lesson.pause") : t("lesson.play")}
        </button>
        <button type="button" className="button secondary" onClick={() => go(index + 1)} disabled={index === last}>
          {t("lesson.next")}
        </button>
        <span className="video-lesson-counter" aria-live="polite">
          {t("lesson.scene", { n: String(index + 1), total: String(block.scenes.length) })}
        </span>
      </div>
      <SpeedControl media={audioRef} />

      <figcaption>
        <strong>{block.title}</strong>
        {block.credit && <span className="video-lesson-credit"> · {block.credit}</span>}
      </figcaption>
    </figure>
  );
}
