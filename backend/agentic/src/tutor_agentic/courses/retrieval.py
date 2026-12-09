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
from collections.abc import Iterator
from contextvars import ContextVar

from ..integrations.contracts import RetrievalRequest, RetrievalResponse, RetrievedChunk
from ..schemas.common import SourceRef
from .service import CourseService, Passage

INDEX_VERSION = "platform-courses-bm25-v1"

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
