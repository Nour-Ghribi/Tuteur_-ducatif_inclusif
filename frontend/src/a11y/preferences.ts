/**
 * Accessibility preferences declared by the user (or an authorized application setting).
 * They are never inferred from behaviour; the same object is sent to the backend with each request.
 */
export type ColorVision = "none" | "protanopia" | "deuteranopia" | "tritanopia";

export interface Preferences {
  simplified_language: boolean;
  short_segments: boolean;
  reduced_visual_complexity: boolean;
  screen_reader_optimized: boolean;
  high_contrast: boolean;
  color_vision: ColorVision;
  text_scale: number;
  // Audio + karaoke (Step 7)
  audio_enabled: boolean;
  audio_speed: number;    // 0.5 – 2.0
  karaoke_mode: boolean;
}

export const DEFAULT_PREFERENCES: Preferences = {
  simplified_language: false,
  short_segments: false,
  reduced_visual_complexity: false,
  screen_reader_optimized: false,
  high_contrast: false,
  color_vision: "none",
  text_scale: 1,
  audio_enabled: false,
  audio_speed: 1.0,
  karaoke_mode: false,
};

const STORAGE_KEY = "tutor.preferences.v2";
const COLOR_VISIONS: ColorVision[] = ["none", "protanopia", "deuteranopia", "tritanopia"];

/** Defensive parse: storage can be empty, blocked or edited by hand. */
export function sanitizePreferences(raw: unknown): Preferences {
  const r = (typeof raw === "object" && raw !== null ? raw : {}) as Record<string, unknown>;
  const flag = (name: keyof Preferences) => (typeof r[name] === "boolean" ? (r[name] as boolean) : false);
  const scale = typeof r.text_scale === "number" ? Math.min(2, Math.max(1, r.text_scale)) : 1;
  const speed = typeof r.audio_speed === "number" ? Math.min(2, Math.max(0.5, r.audio_speed)) : 1;
  return {
    simplified_language: flag("simplified_language"),
    short_segments: flag("short_segments"),
    reduced_visual_complexity: flag("reduced_visual_complexity"),
    screen_reader_optimized: flag("screen_reader_optimized"),
    high_contrast: flag("high_contrast"),
    color_vision: COLOR_VISIONS.includes(r.color_vision as ColorVision) ? (r.color_vision as ColorVision) : "none",
    text_scale: scale,
    audio_enabled: flag("audio_enabled"),
    audio_speed: speed,
    karaoke_mode: flag("karaoke_mode"),
  };
}

export function loadPreferences(): Preferences {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    return sanitizePreferences(stored ? JSON.parse(stored) : null);
  } catch {
    return DEFAULT_PREFERENCES;
  }
}

export function savePreferences(preferences: Preferences): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(preferences));
  } catch {
    /* storage unavailable: preferences simply last for this page view */
  }
}

/**
 * Applies what the student's profile requires (needs declared at sign-up, e.g. low vision →
 * larger text and high contrast) on top of the preferences of this browser. Like the backend:
 * the profile can turn things on, never off; the reading speed stays the student's choice.
 */
export function withProfile(current: Preferences, profile: unknown): Preferences {
  const required = (profile as { rendering_preferences?: unknown } | null)?.rendering_preferences;
  if (typeof required !== "object" || required === null) return current;
  const p = sanitizePreferences(required);
  return {
    ...current,
    simplified_language: current.simplified_language || p.simplified_language,
    short_segments: current.short_segments || p.short_segments,
    reduced_visual_complexity: current.reduced_visual_complexity || p.reduced_visual_complexity,
    screen_reader_optimized: current.screen_reader_optimized || p.screen_reader_optimized,
    high_contrast: current.high_contrast || p.high_contrast,
    color_vision: p.color_vision !== "none" ? p.color_vision : current.color_vision,
    text_scale: Math.max(current.text_scale, p.text_scale),
    audio_enabled: current.audio_enabled || p.audio_enabled,
    karaoke_mode: current.karaoke_mode || p.karaoke_mode,
  };
}
