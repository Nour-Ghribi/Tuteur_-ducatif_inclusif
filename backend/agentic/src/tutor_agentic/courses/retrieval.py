"""Retrieval over the platform's course corpus, in front of the configured RAG service.

The graph asks for passages of ``course_id``. When that id is a course of this platform, the
passages come from its uploaded documents; otherwise the request goes to the RAG service as
before (demo corpus, the team's indexed documents). In both cases the files the learner attached
to the current conversation are searched too.

The conversation is not part of the retrieval contract shared with the RAG service: the tutor
service sets it for the duration of one request (``retrieval_scope``), which asyncio copies into
the tasks the graph starts.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Iterator
from contextvars import ContextVar

from ..integrations.contracts import RetrievalRequest, RetrievalResponse, RetrievedChunk
from ..schemas.common import SourceRef
from .service import CourseService, Passage
from .structure import asked_section
from .text import query_tokens

log = logging.getLogger(__name__)

INDEX_VERSION = "platform-courses-bm25-v1"
VECTOR_INDEX_VERSION = "platform-courses-tuteur-v1"

_conversation: ContextVar[str | None] = ContextVar("retrieval_conversation", default=None)


@contextlib.contextmanager
def retrieval_scope(conversation_id: str | None) -> Iterator[None]:
    token = _conversation.set(conversation_id)
    try:
        yield
    finally:
        _conversation.reset(token)


def _chunk(passage: Passage) -> RetrievedChunk:
    chunk_id = f"{passage.document_id}-c{passage.chunk_id}"
    return RetrievedChunk(
        chunk_id=chunk_id,
        text=passage.text[:4000],
        source=SourceRef(doc_id=passage.document_id, chunk_id=chunk_id, page=passage.page),
        score=max(passage.score, 0.0),
    )


class CourseRetrievalAdapter:
    service = "rag"

    def __init__(self, inner, courses: CourseService) -> None:
        self._inner = inner
        self._courses = courses

    @property
    def wrapped(self):
        """The RAG adapter behind the course corpus (reported by readiness checks)."""
        return self._inner

    async def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
        conversation_id = _conversation.get()
        is_course = await asyncio.to_thread(self._courses.is_course, request.course_id)
        if is_course and self._vector_tutor is not None and self._asks_a_subject(request):
            try:
                found = await asyncio.to_thread(self._vector_search, request)
            except Exception:  # model or index unavailable: the platform's own search answers
                log.warning("vector search failed for course %s", request.course_id, exc_info=True)
                found = []
            if found:
                return await self._with_attachments(
                    RetrievalResponse(chunks=found, index_version=VECTOR_INDEX_VERSION),
                    request,
                    conversation_id,
                )
        if is_course:
            passages = await asyncio.to_thread(
                self._courses.search,
                request.query,
                course_id=request.course_id,
                conversation_id=conversation_id,
                top_k=request.top_k,
            )
            return RetrievalResponse(
                chunks=[_chunk(p) for p in passages], index_version=INDEX_VERSION
            )

        response = await self._inner.retrieve(request)
        return await self._with_attachments(response, request, conversation_id)

    # --- the GenAI module's vector search for platform courses -------------------------------

    @property
    def _vector_tutor(self):
        """The GenAI module's Tutor when it has a real vector store (backend ``tuteur`` with
        chromadb installed); ``None`` otherwise, and the platform's BM25 search is used."""
        tutor = getattr(self._inner, "tutor", None)
        store = getattr(tutor, "store", None)
        return tutor if hasattr(store, "collection") else None

    def _asks_a_subject(self, request: RetrievalRequest) -> bool:
        """Questions on a subject go to the vector search. Requests naming a part of the
        textbook ("quiz sur le chapitre 2") or no subject at all ("fais un quiz") keep the
        platform's search, which knows the outline and spreads passages over the material."""
        if any(part is not None for part in asked_section(request.query)):
            return False
        title = self._courses.course_title(request.course_id) or ""
        return bool(set(query_tokens(request.query)) - set(query_tokens(title)))

    def _vector_search(self, request: RetrievalRequest) -> list[RetrievedChunk]:
        from tuteur.course_index import sync_course  # lazy: heavy imports (chromadb)

        tutor = self._vector_tutor
        sync_course(tutor.store, request.course_id, self._courses.course_files(request.course_id))
        results = tutor.search(request.query, k=request.top_k, where={"course_id": request.course_id})
        chunks = []
        for r in results:
            page = int(r.metadata.get("page") or 0) or None  # page 0 = format without pages
            chunks.append(
                RetrievedChunk(
                    chunk_id=r.id,
                    text=r.text[:4000],
                    source=SourceRef(doc_id=r.metadata["doc_id"], chunk_id=r.id, page=page),
                    score=max(float(r.score), 0.0),
                )
            )
        return chunks

    async def _with_attachments(
        self, response: RetrievalResponse, request: RetrievalRequest, conversation_id: str | None
    ) -> RetrievalResponse:
        if conversation_id is None:
            return response
        attached = await asyncio.to_thread(
            self._courses.search,
            request.query,
            course_id=None,
            conversation_id=conversation_id,
            top_k=request.top_k,
        )
        if not attached:
            return response
        # The learner's own files first: they asked about them in this conversation.
        merged = [_chunk(p) for p in attached] + list(response.chunks)
        return response.model_copy(update={"chunks": merged[: request.top_k]})

    async def aclose(self) -> None:
        if hasattr(self._inner, "aclose"):
            await self._inner.aclose()
