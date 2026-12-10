"""In-process adapters over the GenAI + RAG module (``tuteur``), owned by the GenAI/RAG teammates.

The module is a Python library, not a service, so these adapters call ``Tutor`` directly (in a
worker thread, behind the same timeout/retry wrapper as the HTTP adapters). Nothing of the module is
reimplemented: retrieval is ``Tutor.store.search``, generation is ``Tutor.ask/quiz/remediate`` and
the added formats reuse ``Tutor.llm.structured``. When the teammates expose an HTTP service, switch
``TUTOR_GENAI_BACKEND=http``; the graph does not change.

Generation always works on the passages the graph retrieved (``request.context``): the course
chosen by the student, plus the files attached to the conversation. ``Tutor.ask/quiz/remediate``
get them through a small read-only store, so they never search outside that course. Without
``chromadb`` (not installable everywhere), the Tutor is built with the LLM only: classes' courses
still work, only the module's own indexed documents are unavailable.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pydantic import ValidationError

from ..assets import AssetRegistry
from ..config import Settings
from ..errors import AdapterError, AdapterRejected, AdapterTimeout, AdapterUnavailable
from ..genai_ext import classify_intent, generate_format, grade_answer, summarize_report
from ..schemas.common import SourceRef
from ..schemas.content import (
    ExplanationContent,
    FlashcardsContent,
    GenerationTask,
    QuizContent,
    RemediationContent,
    Section,
)
from .base import ResilientAdapter
from .contracts import (
    AnswerEvaluationRequest,
    AnswerEvaluationResponse,
    ContextPassage,
    GenerationRequest,
    GenerationResponse,
    IntentClassificationRequest,
    IntentClassificationResponse,
    RetrievalRequest,
    RetrievalResponse,
    RetrievedChunk,
)
from .convert import DIFFICULTY_TO_FR, cut, question_for, to_flashcard, to_quiz_item

log = logging.getLogger(__name__)

# Tasks for which the module searches its own store (``Tutor.ask/quiz/remediate``).
_MODULE_RAG_TASKS = (
    GenerationTask.QUIZ,
    GenerationTask.FLASHCARDS,
    GenerationTask.EXPLANATION,
    GenerationTask.REMEDIATION,
)

FORMAT_TASKS = (
    GenerationTask.CONCEPT_MAP,
    GenerationTask.STEPS,
    GenerationTask.COMPARISON,
    GenerationTask.CONCEPT_CARDS,
    GenerationTask.VISUAL_SUMMARY,
    GenerationTask.VIDEO_LESSON,
)


def _translate(service: str, operation: str, exc: Exception) -> AdapterError:
    if isinstance(exc, ValueError):  # e.g. Tutor.quiz: "Aucun passage trouvé"
        return AdapterRejected(service, operation, "request rejected by the GenAI module")
    if type(exc).__name__ == "APITimeoutError" or isinstance(exc, TimeoutError):
        return AdapterTimeout(service, operation, "LLM timeout")
    return AdapterUnavailable(service, operation, type(exc).__name__)


# Passages of files without pages (.txt, .docx, .md) are shown to the model as "page 0".
_PAGE_ZERO = re.compile(r"\s*[\[【]\s*(?:p\.?|pages?)\s*0\s*[\]】]", re.IGNORECASE)


def _without_page_zero(text: str) -> str:
    """Drops "[p. 0]": the passage had no page, and a student must not see a page that is not."""
    return _PAGE_ZERO.sub("", text)


@dataclass
class _Hit:
    """Same fields as ``tuteur.vectorstore.SearchResult``, which ``format_context`` reads."""

    id: str
    text: str
    metadata: dict
    score: float


@dataclass
class PassageStore:
    """Read-only stand-in for the module's ``VectorStore``, serving already-retrieved passages.

    The passages come ranked from the graph's retrieval step, so ``search`` returns them as they
    are: the module then writes from the course material and nothing else.
    """

    passages: list[ContextPassage]
    settings: Any = field(default_factory=lambda: SimpleNamespace(top_k=5, embedding_model="none"))

    def _hits(self, k: int | None = None) -> list[_Hit]:
        hits = [
            _Hit(p.passage_id, p.text, {"page": p.page or 0, "source": "cours"}, 1.0)
            for p in self.passages
        ]
        return hits[:k] if k else hits

    def search(self, query: str, k: int | None = None, **_: Any) -> list[_Hit]:
        return self._hits(k)

    def get_pages(self, doc_id: str, pages: list[int]) -> list[_Hit]:
        return self._hits()


class _TuteurAdapter(ResilientAdapter):
    def __init__(self, tutor: Any, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._tutor = tutor

    @property
    def tutor(self) -> Any:
        """The GenAI module's Tutor (the course corpus uses its vector search)."""
        return self._tutor

    async def _in_thread(self, operation: str, fn: Callable[[], Any]) -> Any:
        async def call() -> Any:
            try:
                return await asyncio.to_thread(fn)
            except (AdapterError, ValidationError):
                raise
            except Exception as exc:
                raise _translate(self.service, operation, exc) from exc

        return await self._invoke(operation, call)


class TuteurRetrievalAdapter(_TuteurAdapter):
    service = "rag"

    def __init__(self, tutor: Any, assets: AssetRegistry, images_dir: Path, **kwargs: Any) -> None:
        super().__init__(tutor, **kwargs)
        self._assets = assets
        self._images_dir = images_dir

    async def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
        return await self._in_thread("retrieve", lambda: self._search(request))

    def _search(self, request: RetrievalRequest) -> RetrievalResponse:
        if isinstance(self._tutor.store, PassageStore):  # no vector store on this machine
            return RetrievalResponse(chunks=[], index_version="none")
        # course_id is the indexed document id (see `tuteur docs`).
        results = self._tutor.store.search(
            request.query, k=request.top_k, where={"doc_id": request.course_id}
        )
        chunks = []
        for r in results:
            doc_id, page = r.metadata["doc_id"], int(r.metadata["page"])
            chunks.append(
                RetrievedChunk(
                    chunk_id=r.id,
                    text=r.text,
                    source=SourceRef(doc_id=doc_id, chunk_id=r.id, page=page),
                    score=max(float(r.score), 0.0),
                    image_refs=self._image_refs(doc_id, page)
                    if r.metadata.get("has_images")
                    else [],
                )
            )
        return RetrievalResponse(
            chunks=chunks, index_version=self._tutor.store.settings.embedding_model
        )

    def _image_refs(self, doc_id: str, page: int) -> list[str]:
        files = sorted((self._images_dir / doc_id).glob(f"p{page}_img*.png"))
        return [self._assets.register(f).asset_id for f in files[:3]]


class TuteurGenerationAdapter(_TuteurAdapter):
    service = "genai"

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        return await self._in_thread("generate", lambda: self._generate(request))

    def _generate(self, request: GenerationRequest) -> GenerationResponse:
        tutor, task = self._tutor_for(request), request.task
        level = "simplifie" if request.preferences.reading_level == "simplified" else "standard"
        difficulty = DIFFICULTY_TO_FR[request.difficulty] if request.difficulty else "moyen"
        title = cut(request.topic, 200)
        pages: list[int] = []
        invalid: list[int] = []
        prompt_version: str | None = None

        # Language and school level from the request preferences
        lang = request.preferences.language or "fr"
        # school_level comes from the request context field if present, else default
        school_level = getattr(request.preferences, "school_level", "middle") or "middle"
        needs = tuple(request.preferences.needs)

        if task is GenerationTask.QUIZ:
            quiz = tutor.quiz(
                topic=request.topic,
                n=request.n_items or 5,
                difficulty=difficulty,
                types=("qcm", "vrai_faux"),
                reading_level=level,
                language=lang,
                school_level=school_level,
                needs=needs,
            )
            items = [to_quiz_item(i, f"q{n}") for n, i in enumerate(quiz.items, 1)]
            content = QuizContent(title=title, items=items)
            pages = sorted({p for i in items for p in i.source_pages})
        elif task is GenerationTask.FLASHCARDS:
            quiz = tutor.quiz(
                topic=request.topic,
                n=request.n_items or 8,
                difficulty=difficulty,
                types=("flashcard",),
                reading_level=level,
                language=lang,
                school_level=school_level,
                needs=needs,
            )
            content = FlashcardsContent(title=title, cards=[to_flashcard(i) for i in quiz.items])
            pages = sorted({p for i in quiz.items for p in i.source_pages})
        elif task is GenerationTask.EXPLANATION:
            answer = tutor.ask(
                question_for(request.topic, request.learner_request),
                reading_level=level,
                language=lang,
                school_level=school_level,
                needs=needs,
            )
            text = _without_page_zero(answer.text)
            paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()] or [text.strip()]
            content = ExplanationContent(
                title=title, sections=[Section(body=cut(p, 4000)) for p in paragraphs[:12]]
            )
            pages, invalid, prompt_version = (
                list(answer.context_pages),
                list(answer.invalid_citations),
                answer.prompt,
            )
        elif task is GenerationTask.REMEDIATION and request.remediation:
            r = request.remediation
            if not r.strategy_id:
                raise ValueError("RL strategy is required for adaptive remediation")
            rem = tutor.adaptive_remediate(
                strategy_id=r.strategy_id,
                question=r.question,
                student_answer=r.student_answer,
                correct_answer=r.correct_answer,
                competence=request.topic,
                history=r.history or None,
                reading_level=level,
                language=lang,
                school_level=school_level,
                needs=needs,
            )
            payload = rem.model_dump()
            explanation_parts = []
            for key in (
                "hint", "guiding_question", "explanation", "example_problem",
                "summary", "common_error", "conclusion",
            ):
                if value := payload.get(key):
                    explanation_parts.append(str(value))
            for key in ("key_points", "steps", "scaffold_steps"):
                explanation_parts.extend(str(value) for value in payload.get(key, []))
            content = RemediationContent(
                diagnostic=cut(rem.diagnostic, 1000) if rem.diagnostic else None,
                explanation=cut(_without_page_zero("\n\n".join(explanation_parts)), 4000),
                exercise=QuizContent(
                    title=title, items=[to_quiz_item(rem.retry_question, "r1")]
                ),
                strategy_id=r.strategy_id,
            )
            pages = sorted(set(rem.source_pages + rem.retry_question.source_pages))
        elif task is GenerationTask.REPORT_SUMMARY:
            content, prompt_version = summarize_report(
                tutor.llm, request.report_aggregates or [], request.report_period or ""
            )
        elif task in FORMAT_TASKS:
            content, prompt_version = generate_format(tutor.llm, request)
            pages = sorted({p.page for p in request.context if p.page})
        else:
            raise ValueError(f"unsupported task {task}")
        return GenerationResponse(
            content=content,
            prompt_version=prompt_version,
            model_id=getattr(tutor.llm, "model", None),
            pages_used=[p for p in pages if p],
            invalid_citations=invalid,
        )

    def _tutor_for(self, request: GenerationRequest) -> Any:
        """A Tutor that reads only this request's passages (same LLM client).

        The added formats and report summaries already take ``request.context`` directly.
        """
        if not request.context or request.task not in _MODULE_RAG_TASKS:
            return self._tutor
        from tuteur.generation import Tutor

        store = PassageStore(list(request.context))
        store.settings = SimpleNamespace(
            top_k=len(request.context), embedding_model="retrieved-passages"
        )
        return Tutor(store=store, llm=self._tutor.llm)


class TuteurAnswerEvaluationAdapter(_TuteurAdapter):
    """LLM grader for open answers (the GenAI module has no grader of its own yet)."""

    service = "genai"

    async def evaluate(self, request: AnswerEvaluationRequest) -> AnswerEvaluationResponse:
        def run() -> AnswerEvaluationResponse:
            g = grade_answer(
                self._tutor.llm,
                request.question_prompt,
                request.reference_answer,
                request.student_answer,
            )
            return AnswerEvaluationResponse(
                is_correct=g.is_correct,
                score=g.score,
                observed_errors=[cut(e, 300) for e in g.observed_errors],
                rationale=cut(g.rationale, 2000) if g.rationale else None,
                model_id=getattr(self._tutor.llm, "model", None),
            )

        return await self._in_thread("evaluate_answer", run)


class TuteurIntentClassifierAdapter(_TuteurAdapter):
    service = "genai"

    async def classify(self, request: IntentClassificationRequest) -> IntentClassificationResponse:
        def run() -> IntentClassificationResponse:
            r = classify_intent(self._tutor.llm, request.message, request.allowed_intents)
            return IntentClassificationResponse(intent=r.intent, confidence=r.confidence)

        return await self._in_thread("classify_intent", run)


def build_tutor(settings: Settings) -> Any:
    """Constructs the GenAI module's ``Tutor`` (needs ``pip install -e .`` of the repo root)."""
    from tuteur.generation import Tutor  # lazy: heavy imports (chromadb, sentence-transformers)
    from tuteur.llm import LLM

    try:
        tutor = Tutor()
    except (ImportError, OSError) as exc:  # chromadb / sentence-transformers missing or blocked
        log.warning(
            "GenAI module without its vector store (%s): only the platform's courses are searched",
            exc,
        )
        tutor = Tutor(store=PassageStore([]), llm=LLM())
    # The module's client retries 8 times with no timeout: fine for a CLI, but it would hang a request.
    tutor.llm.client = tutor.llm.client.with_options(
        timeout=settings.genai_timeout_s, max_retries=2
    )
    with contextlib.suppress(Exception):  # load the embedding model before the first request
        tutor.store.search("warm-up", k=1)
    return tutor
