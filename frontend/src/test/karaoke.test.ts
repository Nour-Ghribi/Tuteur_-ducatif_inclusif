import { describe, expect, it } from "vitest";
import { activeWordIndex } from "../components/AudioPlayer";

const words = [
  { word: "La", start_ms: 0, end_ms: 200 },
  { word: "cellule", start_ms: 250, end_ms: 800 },
  { word: "vit.", start_ms: 1500, end_ms: 1900 },
];

describe("karaoke highlight", () => {
  it("follows the measured word timings", () => {
    expect(activeWordIndex(words, 100)).toBe(0);
    expect(activeWordIndex(words, 300)).toBe(1);
    expect(activeWordIndex(words, 1600)).toBe(2);
  });

  it("stays on the last word through a pause instead of blinking off", () => {
    expect(activeWordIndex(words, 220)).toBe(0);
    expect(activeWordIndex(words, 1200)).toBe(1);
    expect(activeWordIndex(words, 5000)).toBe(2);
  });

  it("highlights nothing before the first word", () => {
    expect(activeWordIndex([{ word: "x", start_ms: 400, end_ms: 600 }], 100)).toBe(-1);
    expect(activeWordIndex([], 100)).toBe(-1);
  });
});
