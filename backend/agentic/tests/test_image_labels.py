"""A figure's annotations: named with the course's words by the text model, written by the platform."""

from __future__ import annotations

import io
import itertools

import pytest
from PIL import Image
from pydantic import ValidationError

from tutor_agentic.genai_ext.loader import load_ext_prompt
from tutor_agentic.graph.nodes import _label_list, _with_labels
from tutor_agentic.schemas.content import ImageLabel, VideoScene, VisualSummaryContent
from tutor_agentic.visual import annotate
from tutor_agentic.visual.annotate import SIZE, _spread

_BRAND = (67, 56, 202)


def _png(color=(250, 250, 250), size=512) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _labels(*items) -> list[ImageLabel]:
    return [ImageLabel(text=t, x=x, y=y) for t, x, y in items]


CELL = _labels(("Noyau", 0.5, 0.5), ("Chloroplaste", 0.2, 0.3), ("Paroi", 0.85, 0.7))


def test_without_labels_the_picture_is_left_as_it_is():
    picture = _png()
    assert annotate(picture, []) is picture


def test_each_label_points_at_its_part():
    out = Image.open(io.BytesIO(annotate(_png(), CELL))).convert("RGB")
    assert out.size == (SIZE, SIZE)
    for label in CELL:  # a brand-coloured dot sits on every annotated part
        x, y = int(label.x * SIZE), int(label.y * SIZE)
        assert out.getpixel((x, y)) == _BRAND

    # tags sit at the side of their part: left half on the left edge, right half on the right
    def framed(x: int) -> bool:
        return any(out.getpixel((x, y)) == _BRAND for y in range(SIZE))

    assert framed(13) and framed(SIZE - 14)


def test_a_script_that_needs_shaping_is_not_drawn():
    picture = _png()
    assert annotate(picture, CELL, language="ar") is picture


def test_tags_never_overlap_and_stay_inside_the_picture():
    height = 44.0
    tops = _spread([300.0, 305.0, 310.0, 760.0, 765.0], height)
    assert all(b - a >= height for a, b in itertools.pairwise(tops))
    assert tops == sorted(tops) and tops[0] >= 0 and tops[-1] + height <= SIZE


def test_a_long_name_is_shortened_rather_than_cut_off():
    long = _labels(("Réticulum endoplasmique granuleux", 0.1, 0.5))
    assert Image.open(io.BytesIO(annotate(_png(), long))).size == (SIZE, SIZE)


def test_labels_are_optional_and_bounded():
    summary = VisualSummaryContent(
        title="La cellule",
        key_points=[{"label": "a", "detail": "b"}, {"label": "c", "detail": "d"}],
        image_prompt="a plant cell",
        alt_text="Une cellule végétale.",
    )
    assert summary.labels == []
    scene = VideoScene(
        heading="La cellule",
        narration="Voici une cellule.",
        image_prompt="a plant cell",
        alt_text="Une cellule.",
        labels=[{"text": "Noyau", "x": 0.5, "y": 0.5}],
    )
    assert scene.labels[0].text == "Noyau"
    with pytest.raises(ValidationError):
        ImageLabel(text="Noyau", x=1.4, y=0.5)


def test_screen_readers_hear_the_annotations():
    assert _label_list(CELL) == "Annotations : Noyau, Chloroplaste, Paroi."
    assert (
        _with_labels("Une cellule.", CELL)
        == "Une cellule. Annotations : Noyau, Chloroplaste, Paroi."
    )
    assert _with_labels("Une cellule.", ()) == "Une cellule."
    assert len(_with_labels("x" * 290, CELL)) == 300


@pytest.mark.parametrize("name", ["visual_summary", "video_lesson"])
def test_the_prompts_ask_for_the_courses_own_labels_placed_in_the_image_prompt(name):
    prompt = load_ext_prompt(name)
    assert prompt.version == 3
    system, user = prompt.render(language="français", school_level="university")
    assert '"labels"' in system and "MOTS DU COURS" in system and "légende d'une figure" in system
    assert "même position" in system  # the picture and its labels agree
    assert "n'invente jamais une partie" in system
    assert "une phrase EN français qui décrit" in system  # alt text in the learner's language
    assert "labels" in user and "{language}" not in system + user
