import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { UISpecRenderer } from "../renderer/UISpecRenderer";
import { makeActions, renderWith, specOf } from "./utils";

const scene = (n: number, media = true) => ({
  heading: `Scène ${n}`,
  narration: `La lumière entre dans la feuille ${n}.`,
  image_asset_id: media ? `img-${n}` : null,
  alt_text: `Une feuille, vue ${n}`,
  audio_asset_id: media ? `aud-${n}` : null,
  duration_ms: media ? 1500 : 0,
  word_timestamps: media
    ? ["La", "lumière", "entre", "dans", "la", "feuille", `${n}.`].map((word, i) => ({
        word,
        start_ms: i * 200,
        end_ms: i * 200 + 180,
      }))
    : [],
});

const lesson = (scenes: unknown[]) =>
  specOf([{ type: "video_lesson", title: "La photosynthèse", scenes, language: "fr", credit: "Illustrations : IA" }]);

describe("explanatory video", () => {
  let play: ReturnType<typeof vi.fn<() => Promise<void>>>;
  beforeEach(() => {
    play = vi.fn<() => Promise<void>>().mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(play);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);
  });
  afterEach(() => vi.restoreAllMocks());

  it("shows the first scene with its illustration, subtitles and controls", async () => {
    const actions = makeActions({ loadAsset: vi.fn((id: string) => Promise.resolve(`blob:${id}`)) });
    renderWith(<UISpecRenderer ui={lesson([scene(1), scene(2)])} />, { actions });

    expect(await screen.findByAltText("Une feuille, vue 1")).toHaveAttribute("src", "blob:img-1");
    expect(screen.getByRole("heading", { name: "Scène 1" })).toBeInTheDocument();
    expect(screen.getByText("Scène 1 / 2")).toBeInTheDocument();
    expect(screen.getByText("lumière")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scène précédente" })).toBeDisabled();
    expect(actions.loadAsset).toHaveBeenCalledWith("aud-2"); // every scene is fetched up front
  });

  it("plays the narration and moves on to the next scene when it ends", async () => {
    const actions = makeActions({ loadAsset: vi.fn((id: string) => Promise.resolve(`blob:${id}`)) });
    const { container } = renderWith(<UISpecRenderer ui={lesson([scene(1), scene(2)])} />, { actions });
    const playButton = await screen.findByRole("button", { name: "Lecture" });
    await vi.waitFor(() => expect(playButton).toBeEnabled());

    fireEvent.click(playButton);
    expect(play).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Pause" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.ended(container.querySelector("audio")!);
    expect(await screen.findByRole("heading", { name: "Scène 2" })).toBeInTheDocument();
    expect(screen.getByText("Scène 2 / 2")).toBeInTheDocument();
  });

  it("a scene without narration keeps its text and waits for the student", async () => {
    renderWith(<UISpecRenderer ui={lesson([scene(1, false), scene(2, false)])} />);
    expect(screen.getByText("Pas de narration pour cette scène : lis le texte, puis passe à la suivante.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lecture" })).toBeDisabled();
    expect(screen.getByRole("img", { name: "Une feuille, vue 1" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Scène suivante" }));
    expect(screen.getByRole("heading", { name: "Scène 2" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scène suivante" })).toBeDisabled();
  });
});

describe("the lesson as one video file", () => {
  const asVideo = () =>
    specOf([
      {
        type: "video_lesson",
        title: "Du zygote à la naissance",
        scenes: [scene(1), scene(2)],
        language: "fr",
        credit: "Illustrations : IA",
        video_asset_id: "vid-1",
        video_duration_ms: 75000,
      },
    ]);

  it("is a real video player with speeds and a download, not scenes with buttons", async () => {
    const actions = makeActions({ loadAsset: vi.fn((id: string) => Promise.resolve(`blob:${id}`)) });
    const { container } = renderWith(<UISpecRenderer ui={asVideo()} />, { actions });

    await vi.waitFor(() => expect(container.querySelector("video")).toHaveAttribute("src", "blob:vid-1"));
    expect(container.querySelector("video")).toHaveAttribute("controls");
    expect(screen.queryByRole("button", { name: "Scène suivante" })).not.toBeInTheDocument();
    expect(actions.loadAsset).not.toHaveBeenCalledWith("aud-1"); // the scenes' media are not needed
    expect(screen.getByText(/1:15/)).toBeInTheDocument();

    const download = screen.getByRole("link", { name: /Télécharger la vidéo/ });
    expect(download).toHaveAttribute("href", "blob:vid-1");
    expect(download).toHaveAttribute("download", "du-zygote-a-la-naissance.mp4");

    const video = container.querySelector("video")!;
    fireEvent.click(screen.getByRole("button", { name: "1.5×" }));
    expect(video.playbackRate).toBe(1.5);
    expect(screen.getByRole("button", { name: "1.5×" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "1×" })).toHaveAttribute("aria-pressed", "false");
  });

  it("falls back to the scenes when the file cannot be fetched", async () => {
    const loadAsset = vi.fn((id: string) => (id === "vid-1" ? Promise.reject(new Error("404")) : Promise.resolve(`blob:${id}`)));
    renderWith(<UISpecRenderer ui={asVideo()} />, { actions: makeActions({ loadAsset }) });
    expect(await screen.findByAltText("Une feuille, vue 1")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scène suivante" })).toBeInTheDocument();
  });

  it("keeps the chosen speed from one scene to the next in the scene player", async () => {
    const actions = makeActions({ loadAsset: vi.fn((id: string) => Promise.resolve(`blob:${id}`)) });
    const { container } = renderWith(<UISpecRenderer ui={lesson([scene(1), scene(2)])} />, { actions });
    await screen.findByAltText("Une feuille, vue 1");
    fireEvent.click(screen.getByRole("button", { name: "0.75×" }));
    fireEvent.click(screen.getByRole("button", { name: "Scène suivante" }));
    await screen.findByRole("heading", { name: "Scène 2" });
    const audio = container.querySelector("audio")!;
    expect(audio.playbackRate).toBe(0.75);
    expect(audio.defaultPlaybackRate).toBe(0.75);
  });
});

describe("pictures", () => {
  it("can be downloaded", async () => {
    const actions = makeActions({ loadAsset: vi.fn(() => Promise.resolve("blob:pic")) });
    renderWith(
      <UISpecRenderer
        ui={specOf([{ type: "image", asset_id: "img-9", alt_text: "Un fœtus dans l'utérus" }])}
      />,
      { actions },
    );
    const link = await screen.findByRole("link", { name: /Télécharger l'image/ });
    expect(link).toHaveAttribute("href", "blob:pic");
    expect(link).toHaveAttribute("download", "un-foetus-dans-l-uterus.png");
  });
});
