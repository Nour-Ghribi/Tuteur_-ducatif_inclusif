"""Generation of the formats the GenAI module does not provide yet, plus grading and intent
classification. All of them reuse the GenAI module's LLM client (``llm.structured``: JSON mode,
Pydantic validation and one corrective retry), so model choice, keys and tracing stay in one place.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from ..integrations.contracts import ContextPassage, GenerationRequest, TopicAggregate
from ..schemas.content import (
    ComparisonContent,
    ConceptCardsContent,
    ConceptMapContent,
    EducationalContent,
    GenerationTask,
    ReportSummaryContent,
    StepsContent,
    VideoLessonContent,
    VisualSummaryContent,
)
from .loader import load_ext_prompt

TASK_SCHEMA: dict[GenerationTask, tuple[str, type[BaseModel]]] = {
    GenerationTask.CONCEPT_MAP: ("concept_map", ConceptMapContent),
    GenerationTask.STEPS: ("steps", StepsContent),
    GenerationTask.COMPARISON: ("comparison", ComparisonContent),
    GenerationTask.CONCEPT_CARDS: ("concept_cards", ConceptCardsContent),
    GenerationTask.VISUAL_SUMMARY: ("visual_summary", VisualSummaryContent),
    GenerationTask.VIDEO_LESSON: ("video_lesson", VideoLessonContent),
}


class GradeResult(BaseModel):
    is_correct: bool
    score: float = Field(ge=0, le=1)
    observed_errors: list[str] = Field(default_factory=list, max_length=10)
    rationale: str | None = None


class IntentResult(BaseModel):
    intent: str
    confidence: float = Field(ge=0, le=1)


def format_passages(passages: list[ContextPassage]) -> str:
    """Same passage header as the GenAI module's ``answer.v3``: the page is outside the course text."""
    return "\n\n".join(
        f"=== PASSAGE {i} — page {p.page or '?'} ===\n{p.text}" for i, p in enumerate(passages, 1)
    )


def _reading_level(request: GenerationRequest) -> str:
    return "simplifie" if request.preferences.reading_level == "simplified" else "standard"


def generate_format(llm: Any, request: GenerationRequest) -> tuple[EducationalContent, str]:
    """Returns (content, prompt tag). ``llm`` is the GenAI module's ``LLM`` instance."""
    name, schema = TASK_SCHEMA[request.task]
    prompt = load_ext_prompt(name)
    system, user = prompt.render(
        _reading_level(request),
        language=request.preferences.language or "fr",
        school_level=request.preferences.school_level or "middle",
        needs=request.preferences.needs,
        context=format_passages(request.context),
        topic=request.topic,
        request=request.learner_request or request.topic,
        n=str(request.n_items or 6),
    )
    if request.critic_feedback:
        user += "\n\nCorrige ces problèmes détectés à la relecture : " + ", ".join(
            request.critic_feedback
        )
    content = llm.structured(system, user, schema)
    language = request.preferences.language or "fr"
    if wrong_language(learner_text(content), language) or wrong_language(
        learner_text(content, only="alt_text"), language, min_hits=3
    ):
        # The course is often in English: the model then tends to answer in it. One retry, told so.
        user += (
            "\n\nTa réponse précédente n'était pas dans la langue de l'élève. Réécris tout le "
            f"texte lu par l'élève dans la langue « {language} » (seul image_prompt reste en "
            "anglais)."
        )
        content = llm.structured(system, user, schema)
    return content, prompt.tag


# Function words only: course terms (WSDL, binding, portType) stay in the course's language and
# must not count. Words shared by both languages (a, en, on, or, as) are left out.
_FUNCTION_WORDS = {
    "fr": frozenset(
        [
            "le",
            "la",
            "les",
            "des",
            "du",
            "un",
            "une",
            "et",
            "est",
            "sont",
            "qui",
            "que",
            "dans",
            "pour",
            "avec",
            "sur",
            "par",
            "au",
            "aux",
            "ce",
            "cette",
            "ces",
            "de",
            "il",
            "elle",
            "ils",
            "elles",
            "son",
            "sa",
            "ses",
            "leur",
            "leurs",
            "ne",
            "pas",
            "plus",
            "entre",
            "chaque",
        ]
    ),
    "en": frozenset(
        [
            "the",
            "an",
            "and",
            "is",
            "are",
            "of",
            "to",
            "in",
            "for",
            "with",
            "by",
            "that",
            "which",
            "this",
            "these",
            "from",
            "it",
            "its",
            "be",
            "their",
            "each",
            "between",
            "into",
        ]
    ),
}
_ARABIC = re.compile(r"[؀-ۿ]")
_LETTERS = re.compile(r"[^\W\d_]")
_WORDS = re.compile(r"[a-zàâäçéèêëîïôöûùüÿœ]+")
_NOT_FOR_LEARNER = {"image_prompt", "kind"}


def learner_text(content: BaseModel, only: str | None = None) -> str:
    """Every string the learner reads (the diffusion prompt is in English by design), or only the
    fields named ``only``: alt texts tend to be copied from the English diffusion prompt."""
    out: list[str] = []

    def walk(value: Any, key: str | None = None) -> None:
        if key in _NOT_FOR_LEARNER:
            return
        if isinstance(value, str):
            if only is None or key == only:
                out.append(value)
        elif isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(content.model_dump(mode="json"))
    return " ".join(out)


def wrong_language(text: str, language: str, min_hits: int = 5) -> bool:
    """True only when the text is clearly in another language than the learner's."""
    lang = language.split("-")[0].lower()
    letters = _LETTERS.findall(text)
    if len(letters) < 40:
        return False
    arabic_share = len(_ARABIC.findall(text)) / len(letters)
    if lang == "ar":
        return arabic_share < 0.3
    if lang not in _FUNCTION_WORDS:
        return False
    if arabic_share > 0.5:
        return True
    words = _WORDS.findall(text.lower())
    own = sum(w in _FUNCTION_WORDS[lang] for w in words)
    other = max(
        sum(w in words_ for w in words) for code, words_ in _FUNCTION_WORDS.items() if code != lang
    )
    return other >= min_hits and other > 2 * own


def summarize_report(
    llm: Any, aggregates: list[TopicAggregate], period: str
) -> tuple[EducationalContent, str]:
    prompt = load_ext_prompt("report_summary")
    table = json.dumps([a.model_dump() for a in aggregates], ensure_ascii=False)
    system, user = prompt.render("standard", period=period, aggregates=table)
    return llm.structured(system, user, ReportSummaryContent), prompt.tag


def grade_answer(llm: Any, question: str, reference: str, answer: str) -> GradeResult:
    prompt = load_ext_prompt("grade")
    system, user = prompt.render("standard", question=question, reference=reference, answer=answer)
    return llm.structured(system, user, GradeResult)


def classify_intent(llm: Any, message: str, allowed: list[str]) -> IntentResult:
    prompt = load_ext_prompt("intent")
    system, user = prompt.render("standard", intents=", ".join(allowed), message=message)
    return llm.structured(system, user, IntentResult)
