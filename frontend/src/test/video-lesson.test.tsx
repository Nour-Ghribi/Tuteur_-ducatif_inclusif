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
