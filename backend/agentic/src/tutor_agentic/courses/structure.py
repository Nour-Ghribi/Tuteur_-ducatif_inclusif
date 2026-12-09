"""The outline of a textbook, read from its passages: themes, chapters and front matter.

School textbooks are split into "Thème N" (or "Partie N") made of "Chapitre M", chapters often
numbered again from 1 in each theme. A request such as "quiz sur le premier chapitre" must then
work on that chapter only, and a request with no subject must not land on the cover, the credits
or the preface. Nothing here needs a model: headings are found with patterns, in reading order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .text import fold

_NUMBER = (
    r"(\d{1,2}|[ivx]{1,4}\b|premier|premiere|1er|1ere|second|seconde|un|deux|trois|quatre|cinq|six)"
)
_ORDINAL = (
    r"(premier|premiere|1er|1ere|1e|deuxieme|2eme|2e|second|seconde|troisieme|3eme|3e|"
    r"quatrieme|4eme|4e|cinquieme|5eme|5e|sixieme|6eme|6e)"
)
_WORDS = {
    "premier": 1, "premiere": 1, "1er": 1, "1ere": 1, "1e": 1, "un": 1,
    "deuxieme": 2, "2eme": 2, "2e": 2, "second": 2, "seconde": 2, "deux": 2,
    "troisieme": 3, "3eme": 3, "3e": 3, "trois": 3,
    "quatrieme": 4, "4eme": 4, "4e": 4, "quatre": 4,
    "cinquieme": 5, "5eme": 5, "5e": 5, "cinq": 5,
    "sixieme": 6, "6eme": 6, "6e": 6, "six": 6,
}  # fmt: skip
_ROMAN = {
    "i": 1,
    "ii": 2,
    "iii": 3,
    "iv": 4,
    "v": 5,
    "vi": 6,
    "vii": 7,
    "viii": 8,
    "ix": 9,
    "x": 10,
}

# Headings as printed: capitalised, followed by a number ("Thème 1", "Chapitre 2", "Partie II").
_THEME_HEADING = re.compile(r"\b(?:Th[eè]me|THEME|THÈME|Partie|PARTIE)\s+(\d{1,2}|[IVX]{1,4})\b")
_CHAPTER_HEADING = re.compile(r"\b(?:Chapitre|CHAPITRE)\s+(\d{1,2}|[IVX]{1,4}|premier)\b")
_FRONT_MARKERS = re.compile(
    r"tous droits reserves|remerciements|preface|avant-propos|sommaire|table des matieres|isbn"
)

# What a learner may write: "chapitre 1", "chap. 2", "premier chapitre", "thème 2", "2e partie".
_ASKED_CHAPTER = (
    re.compile(rf"\bchap(?:itre)?\.?\s*{_NUMBER}"),
    re.compile(rf"\b{_ORDINAL}\s+chap(?:itre)?\b"),
)
_ASKED_THEME = (
    re.compile(rf"\b(?:theme|partie)\s*{_NUMBER}"),
    re.compile(rf"\b{_ORDINAL}\s+(?:theme|partie)\b"),
)


def _number(token: str) -> int | None:
    token = token.lower()
    if token.isdigit():
        return int(token)
    return _WORDS.get(token) or _ROMAN.get(token)


@dataclass(frozen=True)
class Place:
    """Where a passage sits in its document."""

    theme: int | None
    chapter: int | None
    front: bool  # cover, credits, preface, contents: never material for a lesson


def outline(texts: list[str]) -> list[Place]:
    """The theme and chapter of each passage of one document, given in reading order.

    A passage naming several chapters is an overview (contents, theme introduction): it does not
    move the current chapter. Chapters only move forward within a theme, so a later "see
    Chapitre 1" does not send the rest of the theme back to chapter 1.
    """
    theme: int | None = None
    chapter: int | None = None
    seen_heading = False
    places = []
    for text in texts:
        themes = {_number(n) for n in _THEME_HEADING.findall(text)} - {None}
        chapters = {_number(n) for n in _CHAPTER_HEADING.findall(text)} - {None}
        if len(themes) == 1:
            (new_theme,) = themes
            if new_theme != theme:
                theme, chapter = new_theme, None
            seen_heading = True
        if len(chapters) == 1:
            (new_chapter,) = chapters
            if chapter is None or new_chapter > chapter:
                chapter = new_chapter
            seen_heading = True
        front = not seen_heading or bool(_FRONT_MARKERS.search(fold(text)))
        places.append(Place(theme, chapter, front))
    if not any(p.theme or p.chapter for p in places):  # notes, a short handout: no outline at all
        return [Place(None, None, bool(_FRONT_MARKERS.search(fold(t)))) for t in texts]
    return places


def asked_section(request: str) -> tuple[int | None, int | None]:
    """The (theme, chapter) a request names, e.g. "quiz sur le premier chapitre" → (None, 1)."""
    text = fold(request)

    def first(patterns: tuple[re.Pattern[str], ...]) -> int | None:
        for pattern in patterns:
            if match := pattern.search(text):
                return _number(match.group(1))
        return None

    return first(_ASKED_THEME), first(_ASKED_CHAPTER)


def in_section(places: list[Place], theme: int | None, chapter: int | None) -> list[int]:
    """Indexes of the passages of the requested section (empty when the outline has none).

    A chapter asked without its theme is the first chapter with that number, in reading order:
    "le premier chapitre" of a textbook is chapter 1 of theme 1.
    """
    if theme is None and chapter is None:
        return []
    if chapter is not None and theme is None:
        theme = next((p.theme for p in places if p.chapter == chapter and not p.front), None)
    return [
        i
        for i, p in enumerate(places)
        if not p.front
        and (theme is None or p.theme == theme)
        and (chapter is None or p.chapter == chapter)
    ]
