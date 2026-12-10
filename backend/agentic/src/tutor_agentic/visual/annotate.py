"""Writes a figure's annotations on an illustration, the way a textbook labels its figures.

The diffusion model paints the picture without any text (it spells letters badly). The text model
names the parts worth knowing, with the course's own words (often the labels of the course's own
figure, found in the retrieved passages), and says where its image prompt put each one (``x``,
``y`` from 0 to 1). This module draws each name in a white tag at the side of the picture, with a
leader line ending on a dot over that part.

Tags go to the side nearest their part (left half: left edge, right half: right edge), sorted
from top to bottom and spread apart so they never overlap; a tag that would hide its own part
moves just above (or below) it. Dots are drawn last, so every annotated part stays marked. Scripts that need shaping (Arabic) are
not drawn: the names stay in the alternative text.
"""

from __future__ import annotations

import io
from collections.abc import Sequence

from PIL import Image, ImageDraw

from ..schemas.content import ImageLabel
from .compose import _NEEDS_SHAPING, _font

SIZE = 768  # drawn at this size, so the tags stay sharp once the picture is scaled down
_BRAND = (67, 56, 202)
_TEXT = (17, 24, 39)
_WHITE = (255, 255, 255)
_MARGIN, _PAD, _GAP, _FONT_SIZE, _DOT = 12, 10, 8, 28, 8


def annotate(picture_png: bytes, labels: Sequence[ImageLabel], *, language: str = "fr") -> bytes:
    """The picture with its labels drawn on it (PNG, SIZE×SIZE); unchanged without labels."""
    if not labels or language.lower().startswith(_NEEDS_SHAPING):
        return picture_png
    picture = Image.open(io.BytesIO(picture_png)).convert("RGB")
    picture = picture.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(picture)
    font = _font(_FONT_SIZE, bold=True)
    height = _FONT_SIZE + 2 * _PAD

    tags = []  # (text, box, anchor)
    for left_side in (True, False):
        group = sorted((lb for lb in labels if (lb.x < 0.5) == left_side), key=lambda lb: lb.y)
        texts = [_fit(draw, lb.text, font, SIZE / 2 - _MARGIN - 2 * _PAD) for lb in group]
        widths = [draw.textlength(text, font=font) + 2 * _PAD for text in texts]
        lefts = [_MARGIN if left_side else SIZE - _MARGIN - w for w in widths]
        wanted = []
        for label, left, width in zip(group, lefts, widths, strict=True):
            x, y = label.x * SIZE, label.y * SIZE
            if left - _DOT <= x <= left + width + _DOT:  # the tag would hide its part: go above
                above = y - height - 3 * _DOT
                wanted.append(above if above >= _MARGIN else y + 3 * _DOT)
            else:  # beside the part, at its height
                wanted.append(y - height / 2)
        for label, text, left, width, top in zip(
            group, texts, lefts, widths, _spread(wanted, height), strict=True
        ):
            tags.append(
                (text, (left, top, left + width, top + height), (label.x * SIZE, label.y * SIZE))
            )

    for _, box, (x, y) in tags:  # leader lines first, so the tags and dots stay on top
        start = (
            (min(max(x, box[0] + 10), box[2] - 10), box[3] if y > box[3] else box[1])
            if box[0] <= x <= box[2]
            else (box[2] if x > box[2] else box[0], (box[1] + box[3]) / 2)
        )
        draw.line((start, (x, y)), fill=_WHITE, width=7)
        draw.line((start, (x, y)), fill=_BRAND, width=3)
    for text, box, _ in tags:
        draw.rounded_rectangle(box, radius=10, fill=_WHITE, outline=_BRAND, width=3)
        draw.text((box[0] + _PAD, (box[1] + box[3]) / 2), text, font=font, fill=_TEXT, anchor="lm")
    for _, _, (x, y) in tags:  # a dot on every annotated part, always visible
        draw.ellipse((x - _DOT, y - _DOT, x + _DOT, y + _DOT), fill=_BRAND, outline=_WHITE, width=3)

    buffer = io.BytesIO()
    picture.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _spread(tops: list[float], height: float) -> list[float]:
    """Tag tops in the same order, at least ``height + _GAP`` apart, inside the picture."""
    step = height + _GAP
    placed: list[float] = []
    for top in tops:
        placed.append(max(top, _MARGIN, placed[-1] + step if placed else _MARGIN))
    floor = SIZE - _MARGIN - height
    for i in range(len(placed) - 1, -1, -1):  # pushed past the bottom: move up from the end
        placed[i] = min(placed[i], floor)
        floor = placed[i] - step
    return [max(top, _MARGIN) for top in placed]


def _fit(draw: ImageDraw.ImageDraw, text: str, font, width_px: float) -> str:
    if draw.textlength(text, font=font) <= width_px:
        return text
    while text and draw.textlength(text + "…", font=font) > width_px:
        text = text[:-1]
    return text.rstrip() + "…"
