"""Passages and lexical search for the course corpus.

The split mirrors the RAG module (``src/tuteur/chunking.py``): paragraphs grouped up to
``size`` characters, long paragraphs cut on sentence ends, ``overlap`` characters carried to the
next passage. Search is Okapi BM25 over accent-folded tokens, which needs no model and no index
server, so a class's corpus works the moment it is uploaded, whatever backend generates.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

CHUNK_SIZE = 800
CHUNK_OVERLAP = 150

_STOPWORDS = frozenset(
    [
        "a",
        "au",
        "aux",
        "avec",
        "ce",
        "ces",
        "dans",
        "de",
        "des",
        "du",
        "elle",
        "en",
        "et",
        "eux",
        "il",
        "ils",
        "je",
        "la",
        "le",
        "les",
        "leur",
        "lui",
        "ma",
        "mais",
        "me",
        "meme",
        "mes",
        "moi",
        "mon",
        "ne",
        "nos",
        "notre",
        "nous",
        "on",
        "ou",
        "par",
        "pas",
        "pour",
        "qu",
        "que",
        "qui",
        "sa",
        "se",
        "ses",
        "son",
        "sur",
        "ta",
        "te",
        "tes",
        "toi",
        "ton",
        "tu",
        "un",
        "une",
        "vos",
        "votre",
        "vous",
        "c",
        "d",
        "j",
        "l",
        "m",
        "n",
        "s",
        "t",
        "y",
        "est",
        "sont",
        "etre",
        "fait",
        "faire",
        "fais",
        "moi",
        "peux",
        "comment",
        "quoi",
        "quel",
        "quelle",
        "quels",
        "quelles",
        "explique",
        "expliquer",
        "cours",
        "chapitre",
        "the",
        "of",
        "and",
        "to",
        "in",
        "is",
        "are",
        "for",
        "on",
        "with",
        "as",
        "by",
        "an",
        "be",
        "this",
        "that",
        "it",
        "what",
        "how",
    ]
)


# Words that ask for a format or an action, not for a subject: "fais une carte mentale",
# "make me a quiz", "donne-moi des flashcards". A query is cleared of them before searching, so
# "carte mentale" does not pull the passages about genetic maps.
_INSTRUCTION_WORDS = frozenset(
    [
        "carte",
        "cartes",
        "mentale",
        "mentales",
        "mind",
        "map",
        "maps",
        "quiz",
        "quizz",
        "qcm",
        "questions",
        "question",
        "flashcard",
        "flashcards",
        "fiche",
        "fiches",
        "revision",
        "reviser",
        "resume",
        "resumer",
        "synthese",
        "notion",
        "notions",
        "cle",
        "cles",
        "cles",
        "concept",
        "concepts",
        "explication",
        "expliquer",
        "explique",
        "etape",
        "etapes",
        "comparaison",
        "comparer",
        "compare",
        "tableau",
        "exercice",
        "exercices",
        "entrainement",
        "entrainer",
        "donne",
        "donner",
        "genere",
        "generer",
        "cree",
        "creer",
        "propose",
        "proposer",
        "veux",
        "voudrais",
        "aimerais",
        "aide",
        "aider",
        "plait",
        "stp",
        "svp",
        "simple",
        "simplement",
        "plus",
        "moins",
        "encore",
        "autre",
        "nouveau",
        "nouvelle",
        "make",
        "give",
        "create",
        "generate",
        "want",
        "please",
        "me",
        "some",
        "summary",
        "steps",
        "step",
        "explain",
        "explanation",
        "card",
        "cards",
        "key",
        "ideas",
        "test",
        "vrai",
        "faux",
    ]
)


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", fold(text)) if len(t) > 1 and t not in _STOPWORDS]


def query_tokens(text: str) -> list[str]:
    """The subject words of a learner's request (format and action words removed)."""
    return [t for t in tokenize(text) if t not in _INSTRUCTION_WORDS]


def is_generic_request(text: str) -> bool:
    """True when the request names a format but no subject ("Fais une carte mentale")."""
    return not query_tokens(text)


def split_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text)
    pieces: list[str] = []
    for paragraph in (p.strip() for p in re.split(r"\n\s*\n", text)):
        if not paragraph:
            continue
        if len(paragraph) <= size:
            pieces.append(paragraph)
            continue
        for sentence in re.split(r"(?<=[.!?;:])\s+", paragraph):
            while len(sentence) > size:  # a "sentence" with no punctuation at all
                pieces.append(sentence[:size])
                sentence = sentence[size - overlap :]
            if sentence:
                pieces.append(sentence)

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + len(piece) + 1 > size:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            current = f"{tail} {piece}".strip() if len(tail) + len(piece) < size else piece
        else:
            current = f"{current}\n{piece}" if current else piece
    if current:
        chunks.append(current)
    return chunks


def bm25_rank(query: str, documents: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    """BM25 score of every document for ``query`` (0 when no query term occurs)."""
    terms = set(query_tokens(query))
    tokenized = [tokenize(d) for d in documents]
    if not terms or not tokenized:
        return [0.0] * len(documents)
    average = sum(len(t) for t in tokenized) / len(tokenized) or 1.0
    frequency = Counter(term for tokens in tokenized for term in set(tokens) if term in terms)
    n = len(tokenized)
    scores = []
    for tokens in tokenized:
        counts = Counter(tokens)
        score = 0.0
        for term in terms:
            tf = counts.get(term, 0)
            if not tf:
                continue
            idf = math.log(1 + (n - frequency[term] + 0.5) / (frequency[term] + 0.5))
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(tokens) / average))
        scores.append(score)
    return scores
