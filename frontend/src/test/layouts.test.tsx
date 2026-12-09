import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { DEFAULT_PREFERENCES, withProfile } from "../a11y/preferences";
import { groupSteps } from "../renderer/Layouts";
import { UISpecRenderer } from "../renderer/UISpecRenderer";
import type { UIBlock } from "../ui-schema/schema";
import { renderWith, specOf } from "./utils";

const BLOCKS = [
  { type: "heading", text: "La photosynthèse", level: 2 },
  { type: "text", text: "La plante fabrique sa nourriture avec la lumière." },
  { type: "heading", text: "Les étapes", level: 3 },
  {
    type: "steps",
    title: "Comment ça marche",
    steps: [
      { title: "Capter", detail: "La feuille capte la lumière." },
      { title: "Fabriquer", detail: "Elle fabrique du sucre." },
    ],
  },
  { type: "callout", tone: "info", text: "Les feuilles rejettent du dioxygène." },
];
const presented = (layout: string, reading_aid = false) =>
  specOf(BLOCKS, { presentation: { layout, reading_aid } });

describe("page layout chosen by the agent from the declared needs", () => {
  it("groups each heading with the block it introduces", () => {
    const groups = groupSteps(specOf(BLOCKS).spec.blocks as UIBlock[]);
    expect(groups.map((g) => g.map((b) => b.type))).toEqual([
      ["heading", "text"],
      ["heading", "steps"],
      ["callout"],
    ]);
  });

  it("shows one step at a time to a student with ADHD, with Previous / Next and a count", async () => {
    const user = userEvent.setup();
    renderWith(<UISpecRenderer ui={presented("step_by_step")} />);
    expect(screen.getByText("Étape 1 sur 3")).toBeInTheDocument();
    expect(screen.getByText("La plante fabrique sa nourriture avec la lumière.")).toBeInTheDocument();
    expect(screen.queryByText("Comment ça marche")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Étape précédente" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Étape suivante" }));
    expect(screen.getByText("Étape 2 sur 3")).toBeInTheDocument();
    expect(screen.getByText("Comment ça marche")).toBeInTheDocument();
    expect(screen.queryByText("La plante fabrique sa nourriture avec la lumière.")).not.toBeInTheDocument();
    expect(document.activeElement).toHaveClass("layout-step"); // read again from the start

    await user.click(screen.getByRole("button", { name: "Étape suivante" }));
    expect(screen.getByText(/Tu as tout vu/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Étape suivante" })).not.toBeInTheDocument();
  });

  it("announces the plan first to an autistic student, then numbered parts in order", () => {
    renderWith(<UISpecRenderer ui={presented("predictable")} />);
    const plan = screen.getByRole("region", { name: "Au programme" });
    expect([...plan.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "La photosynthèse",
      "Les étapes",
      "À savoir",
    ]);
    expect(screen.getByText("Partie 1 sur 3")).toBeInTheDocument();
    expect(screen.getByText("Partie 3 sur 3")).toBeInTheDocument();
    expect(screen.getByText("Comment ça marche")).toBeInTheDocument(); // everything visible
  });

  it("spaces the text out for a dyslexic student", () => {
    const { container } = renderWith(<UISpecRenderer ui={presented("standard", true)} />);
    expect(container.querySelector(".spec")).toHaveClass("reading-aid");
    expect(screen.queryByText(/sur 3/)).not.toBeInTheDocument();
  });

  it("keeps the plain list without needs, in the history, or for an unknown layout", () => {
    renderWith(<UISpecRenderer ui={specOf(BLOCKS)} />);
    expect(screen.getByText("Comment ça marche")).toBeInTheDocument();
    expect(screen.queryByText(/sur 3/)).not.toBeInTheDocument();
    renderWith(<UISpecRenderer ui={presented("step_by_step")} compact />);
    renderWith(<UISpecRenderer ui={presented("carousel")} />);
    expect(screen.queryAllByText(/Étape \d sur 3/)).toHaveLength(0);
  });
});

describe("the sign-up profile reaches the screen", () => {
  it("turns on what the declared needs require, never off", () => {
    const local = { ...DEFAULT_PREFERENCES, text_scale: 1.3, audio_speed: 0.8 };
    const profile = {
      rendering_preferences: {
        ...DEFAULT_PREFERENCES,
        high_contrast: true,
        text_scale: 1.5,
        color_vision: "deuteranopia",
        audio_speed: 1.5,
      },
    };
    const merged = withProfile(local, profile);
    expect(merged.high_contrast).toBe(true);
    expect(merged.text_scale).toBe(1.5);
    expect(merged.color_vision).toBe("deuteranopia");
    expect(merged.audio_speed).toBe(0.8); // a comfort setting: the student's choice
    expect(withProfile({ ...local, high_contrast: true }, { rendering_preferences: DEFAULT_PREFERENCES }).high_contrast).toBe(true);
    expect(withProfile(local, null)).toBe(local);
  });

  it("switches the interface colours for a colour-blind student", () => {
    renderWith(<p>x</p>, { preferences: { color_vision: "protanopia" } });
    expect(document.documentElement.getAttribute("data-color-vision")).toBe("protanopia");
    renderWith(<p>x</p>, { preferences: { color_vision: "none" } });
    expect(document.documentElement.hasAttribute("data-color-vision")).toBe(false);
  });
});
