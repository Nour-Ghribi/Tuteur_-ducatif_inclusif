"""API models of the course corpus."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import StringConstraints

from ..schemas.common import StrictModel

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class CourseCreate(StrictModel):
    title: Title
    description: Description | None = None


class CourseUpdate(StrictModel):
    title: Title | None = None
    description: Description | None = None


class DocumentOut(StrictModel):
    id: str
    filename: str
    content_type: str
    size_bytes: int
    status: Literal["ready", "empty", "failed"]
    error_code: str | None
    page_count: int
    chunk_count: int
    created_at: datetime


class CourseOut(StrictModel):
    id: str
    class_id: str
    class_name: str
    title: str
    description: str | None
    document_count: int
    created_at: datetime


class CourseDetail(CourseOut):
    documents: list[DocumentOut]


class AttachmentOut(StrictModel):
    """A file attached to a conversation; ``conversation_id`` may be new (first file)."""

    conversation_id: str
    document: DocumentOut
