"""Word timings for karaoke: put what the recogniser heard back onto the text that was read.

The text shown to the student is the source text, word for word, punctuation included; the
recogniser (Whisper) hears the synthesised audio and returns its own words with times, which may
differ in case, accents, punctuation, numbers ("15" heard as "quinze") or the odd misheard word.
``align`` keeps the source words and gives each one a time:

1. both sides are normalised (lower case, accents and punctuation removed);
2. a longest-common-subsequence match (``difflib``) pairs equal words, in order; a replaced run
   of the same length on both sides is paired one to one (a misheard word keeps its slot);
3. source words left without a time (numbers read out in full, words the recogniser dropped) share
   the interval between their timed neighbours, in proportion to their length;
4. with nothing heard at all, the whole duration is shared that way, which is still better than
   the previous even split by word count.

Pure Python: the service and the tutor's tests use it without the speech models.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher


@dataclass(frozen=True)
class Word:
    text: str
    start_ms: int
    end_ms: int


_NOT_WORD = re.compile(r"[\W_]+", re.UNICODE)


def normalise(word: str) -> str:
    """``"Écosystème,"`` → ``"ecosysteme"``: what two spellings of one spoken word share."""
    decomposed = unicodedata.normalize("NFKD", word.casefold())
    bare = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _NOT_WORD.sub("", bare)


def align(text: str, heard: list[Word], duration_ms: int) -> list[Word]:
    """One timed word per whitespace-separated word of ``text``, in order, within the audio."""
    words = text.split()
    if not words:
        return []
    duration_ms = max(duration_ms, 1)
    heard = [w for w in heard if normalise(w.text)]
    times: list[tuple[int, int] | None] = [None] * len(words)

    keys = [normalise(w) for w in words]
    heard_keys = [normalise(w.text) for w in heard]
    matcher = SequenceMatcher(None, keys, heard_keys, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for offset in range(i2 - i1):
                if keys[i1 + offset]:
                    spoken = heard[j1 + offset]
                    times[i1 + offset] = (spoken.start_ms, spoken.end_ms)

    _keep_increasing(times, duration_ms)
    _share_gaps(words, times, duration_ms)
    _stretch_instants(times, duration_ms)
    return [
        Word(text=word, start_ms=start, end_ms=end)
        for word, (start, end) in zip(words, times, strict=True)  # type: ignore[misc]
    ]


def _keep_increasing(times: list[tuple[int, int] | None], duration_ms: int) -> None:
    """Drop anchors that would make time go backwards (or fall outside the audio)."""
    last_start = -1
    for i, span in enumerate(times):
        if span is None:
            continue
        start, end = max(0, span[0]), min(duration_ms, max(span[0], span[1]))
        if start < last_start or start >= duration_ms:
            times[i] = None
            continue
        times[i] = (start, max(end, start + 1))
        last_start = start


def _share_gaps(words: list[str], times: list[tuple[int, int] | None], duration_ms: int) -> None:
    i = 0
    while i < len(times):
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < len(times) and times[j] is None:
            j += 1
        left = times[i - 1][1] if i > 0 else 0  # type: ignore[index]
        right = times[j][0] if j < len(times) else duration_ms  # type: ignore[index]
        right = max(right, left)
        weights = [len(w) + 1 for w in words[i:j]]
        total = sum(weights)
        cursor = float(left)
        for k, weight in enumerate(weights):
            start = int(cursor)
            cursor += (right - left) * weight / total
            times[i + k] = (start, max(int(cursor), start + 1))
        i = j


def _stretch_instants(times: list[tuple[int, int] | None], duration_ms: int) -> None:
    """A word heard as an instant (no end given) lasts until the next word, or the audio's end."""
    for i, (start, end) in enumerate(times):  # type: ignore[misc]
        if end - start > 1:
            continue
        following = times[i + 1][0] if i + 1 < len(times) else duration_ms  # type: ignore[index]
        times[i] = (start, max(end, following))
