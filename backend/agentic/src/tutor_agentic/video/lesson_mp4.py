"""Turns an explanatory video lesson into one real MP4 file (H.264 + AAC), ready to download.

Each scene becomes a clip: its illustration with a slow zoom (Ken Burns), the scene heading at the
top and karaoke subtitles burned in at the bottom (the word being read is highlighted, from the
speech service's word timings), over the scene's narration. A title card opens the video. The
clips share one format, so they are joined without re-encoding.

Pillow draws the frames; ffmpeg (the static build shipped by ``imageio-ffmpeg``) encodes them.
Without ffmpeg, ``VideoRenderUnavailable`` is raised and the browser keeps its scene player.
Scripts that need shaping (Arabic) are not drawn: their lesson keeps the scene player too.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from ..visual.compose import _font, _wrap

WIDTH, HEIGHT = 1280, 720
FPS = 24
TITLE_S = 2.5  # opening title card
TAIL_S = 0.7  # breath after each narration
ZOOM_PER_FRAME = 0.0005  # Ken Burns: +1.2 % per second, capped at +10 %
_BRAND = (67, 56, 202)
_INK = (17, 24, 39)
_WHITE = (255, 255, 255)
_HIGHLIGHT = (250, 204, 21)  # the word being read
_NEEDS_SHAPING = ("ar", "fa", "ur", "he")


class VideoRenderUnavailable(RuntimeError):
    """ffmpeg is missing or failed: the lesson stays playable scene by scene."""


@dataclass(frozen=True)
class Word:
    text: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class SceneMedia:
    heading: str
    narration: str
    image: Path | None = None
    audio: Path | None = None
    duration_ms: int = 0
    words: list[Word] = field(default_factory=list)


def can_render(language: str | None) -> bool:
    return (language or "fr").split("-")[0].lower() not in _NEEDS_SHAPING


def render_lesson_mp4(
    title: str, scenes: list[SceneMedia], directory: Path, *, credit: str | None = None
) -> tuple[Path, int]:
    """Writes the lesson's MP4 under ``directory``; returns (path, duration in ms)."""
    ffmpeg = _ffmpeg()
    with tempfile.TemporaryDirectory(prefix="lesson-") as tmp:
        work = Path(tmp)
        clips = [_title_clip(ffmpeg, work, title, credit)]
        clips += [_scene_clip(ffmpeg, work, i, scene) for i, scene in enumerate(scenes)]
        listing = work / "clips.txt"
        listing.write_text("".join(f"file '{c.as_posix()}'\n" for c, _ in clips), encoding="utf-8")
        joined = work / "lesson.mp4"
        _run(ffmpeg, ["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy",
                      "-movflags", "+faststart", str(joined)])  # fmt: skip
        data = joined.read_bytes()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"lesson-{hashlib.sha256(data).hexdigest()[:20]}.mp4"
    if not path.exists():
        path.write_bytes(data)
    return path, int(sum(seconds for _, seconds in clips) * 1000)


# --- clips -----------------------------------------------------------------------------------


def _title_clip(ffmpeg: str, work: Path, title: str, credit: str | None) -> tuple[Path, float]:
    card = Image.new("RGB", (WIDTH, HEIGHT), _BRAND)
    draw = ImageDraw.Draw(card)
    font = _font(64, bold=True)
    lines = _wrap(draw, title, font, WIDTH - 240)[:3]
    y = HEIGHT // 2 - len(lines) * 40
    for line in lines:
        draw.text((WIDTH // 2, y), line, font=font, fill=_WHITE, anchor="mt")
        y += 80
    if credit:
        draw.text((WIDTH // 2, HEIGHT - 60), credit, font=_font(24), fill=(199, 210, 254), anchor="mt")
    background = work / "title.png"
    card.save(background)
    overlay = work / "title-overlay.png"
    Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0)).save(overlay)
    clip = work / "clip-title.mp4"
    _encode_clip(ffmpeg, background, [(overlay, TITLE_S)], None, TITLE_S, clip, zoom=False)
    return clip, TITLE_S


def _scene_clip(ffmpeg: str, work: Path, index: int, scene: SceneMedia) -> tuple[Path, float]:
    spoken = scene.duration_ms / 1000 if scene.audio and scene.duration_ms else 0.0
    reading = max(4.0, 0.42 * len(scene.narration.split()))  # no narration: time to read it
    seconds = round((spoken or reading) + TAIL_S, 3)
    background = work / f"scene-{index}.png"
    _backdrop(scene.image).save(background)
    timeline = _subtitle_timeline(scene, seconds)
    overlays = []
    for n, (image, duration) in enumerate(timeline):
        path = work / f"scene-{index}-sub-{n:03}.png"
        image.save(path)
        overlays.append((path, duration))
    clip = work / f"clip-{index}.mp4"
    _encode_clip(ffmpeg, background, overlays, scene.audio, seconds, clip, zoom=True)
    return clip, seconds


def _encode_clip(
    ffmpeg: str,
    background: Path,
    overlays: list[tuple[Path, float]],
    audio: Path | None,
    seconds: float,
    out: Path,
    *,
    zoom: bool,
) -> None:
    listing = out.with_suffix(".txt")
    entries = [f"file '{p.as_posix()}'\nduration {d:.3f}\n" for p, d in overlays]
    entries.append(f"file '{overlays[-1][0].as_posix()}'\n")  # concat demuxer: last one again
    listing.write_text("".join(entries), encoding="utf-8")
    if zoom:  # upscaled first, so the slow zoom does not jitter
        moving = (
            f"scale={WIDTH * 2}:{HEIGHT * 2},zoompan=z='min(1+{ZOOM_PER_FRAME}*on,1.1)'"
            f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={WIDTH}x{HEIGHT}:fps={FPS}"
        )
    else:
        moving = f"fps={FPS}"
    graph = (
        f"[0:v]{moving},format=rgba[bg];[1:v]fps={FPS},format=rgba[sub];"
        "[bg][sub]overlay=0:0:format=auto,format=yuv420p[v]"
    )
    sound = (
        ["-i", str(audio)]
        if audio
        else ["-f", "lavfi", "-t", f"{seconds:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
    )
    _run(ffmpeg, [
        "-loop", "1", "-framerate", str(FPS), "-t", f"{seconds:.3f}", "-i", str(background),
        "-f", "concat", "-safe", "0", "-i", str(listing),
        *sound,
        "-filter_complex", graph, "-map", "[v]", "-map", "2:a", "-af", "apad",
        "-t", f"{seconds:.3f}", "-r", str(FPS),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        str(out),
    ])  # fmt: skip


# --- frames ------------------------------------------------------------------------------------


def _backdrop(image: Path | None) -> Image.Image:
    """The illustration centred over a blurred, darkened copy of itself (or a plain backdrop)."""
    if image is None:
        return Image.new("RGB", (WIDTH, HEIGHT), (30, 27, 75))
    with Image.open(image) as source:
        picture = source.convert("RGB")
    scale = max(WIDTH / picture.width, HEIGHT / picture.height)
    blurred = picture.resize((round(picture.width * scale), round(picture.height * scale)))
    left, top = (blurred.width - WIDTH) // 2, (blurred.height - HEIGHT) // 2
    blurred = blurred.crop((left, top, left + WIDTH, top + HEIGHT))
    blurred = blurred.filter(ImageFilter.GaussianBlur(28))
    canvas = Image.blend(blurred, Image.new("RGB", (WIDTH, HEIGHT), (15, 15, 30)), 0.45)
    side = HEIGHT - 200  # room for the heading above and the subtitles below
    fitted = picture.resize((round(picture.width * side / picture.height), side), Image.LANCZOS)
    mask = Image.new("L", fitted.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *fitted.size), radius=22, fill=255)
    canvas.paste(fitted, ((WIDTH - fitted.width) // 2, 60), mask)
    return canvas


def _subtitle_timeline(scene: SceneMedia, seconds: float) -> list[tuple[Image.Image, float]]:
    """Overlay frames and how long each stays: one per word read (the word highlighted)."""
    words = [w for w in scene.words if w.text.strip()]
    if not words:  # no timings: the narration shown page by page, evenly
        tokens = scene.narration.split()
        pages = _pages(tokens)
        share = seconds / max(len(pages), 1)
        return [(_overlay(scene.heading, tokens, page, None), share) for page in pages]
    tokens = [w.text.strip() for w in words]
    pages = _pages(tokens)
    page_of = {i: page for page in pages for i in page}
    frames = [(_overlay(scene.heading, tokens, pages[0], None), words[0].start_ms / 1000)]
    for i, word in enumerate(words):
        end = words[i + 1].start_ms / 1000 if i + 1 < len(words) else seconds
        frames.append((_overlay(scene.heading, tokens, page_of[i], i), end - word.start_ms / 1000))
    return [(image, max(duration, 0.04)) for image, duration in frames]


_SUB_FONT_SIZE = 34
_SUB_WIDTH = WIDTH - 200
_SUB_LINES = 2


def _pages(tokens: list[str]) -> list[list[int]]:
    """Token indexes grouped in pages of at most two subtitle lines."""
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    font = _font(_SUB_FONT_SIZE, bold=True)
    pages, page, lines, width = [], [], 1, 0.0
    space = draw.textlength(" ", font=font)
    for i, token in enumerate(tokens):
        size = draw.textlength(token, font=font)
        if page and width + space + size > _SUB_WIDTH:
            lines, width = lines + 1, 0.0
            if lines > _SUB_LINES:
                pages.append(page)
                page, lines = [], 1
        width = size if width == 0.0 else width + space + size
        page.append(i)
    if page:
        pages.append(page)
    return pages or [[]]


def _overlay(heading: str, tokens: list[str], page: list[int], current: int | None) -> Image.Image:
    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    title_font = _font(30, bold=True)
    title = heading.strip()
    if title:
        box = draw.textbbox((0, 0), title, font=title_font)
        draw.rounded_rectangle(
            (36, 14, 36 + box[2] + 36, 14 + box[3] + 20), radius=14, fill=(*_BRAND, 235)
        )
        draw.text((54, 22), title, font=title_font, fill=_WHITE)
    if not page:
        return layer
    font = _font(_SUB_FONT_SIZE, bold=True)
    space = draw.textlength(" ", font=font)
    lines: list[list[int]] = [[]]
    width = 0.0
    for i in page:
        size = draw.textlength(tokens[i], font=font)
        if lines[-1] and width + space + size > _SUB_WIDTH:
            lines.append([])
            width = 0.0
        width = size if not lines[-1] else width + space + size
        lines[-1].append(i)
    line_h = _SUB_FONT_SIZE + 12
    top = HEIGHT - 24 - line_h * len(lines) - 16
    draw.rounded_rectangle((70, top, WIDTH - 70, HEIGHT - 20), radius=16, fill=(0, 0, 0, 170))
    y = top + 14
    for line in lines:
        text_w = sum(draw.textlength(tokens[i], font=font) for i in line) + space * (len(line) - 1)
        x = (WIDTH - text_w) / 2
        for i in line:
            color = _HIGHLIGHT if i == current else _WHITE
            draw.text((x, y), tokens[i], font=font, fill=color)
            x += draw.textlength(tokens[i], font=font) + space
        y += line_h
    return layer


# --- ffmpeg ------------------------------------------------------------------------------------


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # package missing or no binary for this platform
        found = shutil.which("ffmpeg")
        if found:
            return found
        raise VideoRenderUnavailable("ffmpeg not found (pip install imageio-ffmpeg)") from None


def _run(ffmpeg: str, arguments: list[str]) -> None:
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *arguments],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode != 0:
        raise VideoRenderUnavailable(f"ffmpeg failed: {result.stderr.strip()[-400:]}")
