"""Draws a visual summary: an illustration from the diffusion model, framed by the key points.

Diffusion models paint shapes well but write letters badly, so the picture is split in two jobs:
the model paints the scene (no text), and this module writes the title and the numbered key
points with Pillow, in a layout made for reading (large type, high contrast, short lines).

Scripts that need shaping (Arabic) are not drawn here: the key points are also part of the page
as text, which screen readers, translation and RTL layout handle properly.
"""

from __future__ import annotations

import io
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ..schemas.content import VisualSummaryContent

WIDTH, HEIGHT = 1280, 720
_BRAND = (67, 56, 202)
_BRAND_SOFT = (238, 242, 255)
_TEXT = (17, 24, 39)
_MUTED = (75, 85, 99)
_WHITE = (255, 255, 255)
_FONT_FILES = (
    "DejaVuSans{bold}.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans{bold}.ttf",
    "C:/Windows/Fonts/arial{bold_win}.ttf",
)
_NEEDS_SHAPING = ("ar", "fa", "ur", "he")


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    for pattern in _FONT_FILES:
        path = pattern.format(bold="-Bold" if bold else "", bold_win="bd" if bold else "")
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width_px: int) -> list[str]:
    """Greedy wrap on the rendered width (characters differ in width)."""
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}".strip()
            if draw.textlength(candidate, font=font) <= width_px:
                line = candidate
            else:
                if line:
                    lines.append(line)
                line = (
                    word
                    if draw.textlength(word, font=font) <= width_px
                    else textwrap.shorten(word, 30, placeholder="…")
                )
        lines.append(line)
    return lines


def compose(
    content: VisualSummaryContent,
    illustration_png: bytes | None,
    *,
    language: str = "fr",
    credit: str | None = None,
) -> bytes:
    """The summary picture as PNG (1280×720)."""
    canvas = Image.new("RGB", (WIDTH, HEIGHT), _WHITE)
    draw = ImageDraw.Draw(canvas)
    draw_text = not language.lower().startswith(_NEEDS_SHAPING)

    # header band with the title
    draw.rectangle((0, 0, WIDTH, 96), fill=_BRAND)
    if draw_text:
        title_font = _font(40, bold=True)
        title = _wrap(draw, content.title, title_font, WIDTH - 80)[0]
        draw.text((40, 48), title, font=title_font, fill=_WHITE, anchor="lm")

    # illustration (left) or a soft panel when the diffusion service gave none
    box = (40, 128, 40 + 528, 128 + 528)
    if illustration_png:
        picture = Image.open(io.BytesIO(illustration_png)).convert("RGB")
        picture = picture.resize((box[2] - box[0], box[3] - box[1]), Image.Resampling.LANCZOS)
        mask = Image.new("L", picture.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, *picture.size), radius=24, fill=255)
        canvas.paste(picture, box[:2], mask)
    else:
        draw.rounded_rectangle(box, radius=24, fill=_BRAND_SOFT)
    if not draw_text:  # the key points are on the page as text
        return _png(canvas)

    # numbered key points (right)
    x, y, right = box[2] + 48, 136, WIDTH - 48
    label_font, detail_font = _font(28, bold=True), _font(22)
    for number, point in enumerate(content.key_points, 1):
        if y > HEIGHT - 110:
            break
        draw.ellipse((x, y, x + 40, y + 40), fill=_BRAND)
        draw.text(
            (x + 20, y + 20), str(number), font=_font(22, bold=True), fill=_WHITE, anchor="mm"
        )
        text_x = x + 56
        for line in _wrap(draw, point.label, label_font, right - text_x)[:2]:
            draw.text((text_x, y + 4), line, font=label_font, fill=_TEXT)
            y += 34
        for line in _wrap(draw, point.detail, detail_font, right - text_x)[:3]:
            draw.text((text_x, y + 6), line, font=detail_font, fill=_MUTED)
            y += 28
        y += 26

    if credit:
        draw.text((40, HEIGHT - 28), credit, font=_font(16), fill=_MUTED, anchor="lm")
    return _png(canvas)


def save(png: bytes, directory: Path) -> Path:
    """Writes the picture under ``directory`` (named by content, so the same picture is reused)."""
    import hashlib

    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"visual-{hashlib.sha256(png).hexdigest()[:20]}.png"
    if not path.exists():
        path.write_bytes(png)
    return path


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
