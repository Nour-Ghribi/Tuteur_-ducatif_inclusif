"""Courses, their documents and the passages the tutor retrieves.

Who sees what:

- a teacher manages the courses of their own classes;
- a student reads the courses of the classes they joined (and nothing else);
- a file a student attaches to a conversation is only ever read for that student's conversation.

A course id the database does not know (``demo-bio-101``...) is not a course of this platform:
it keeps going to the configured RAG service, as before courses existed.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..auth import Principal
from ..config import Settings
from ..conversations import make_title
from ..db.database import Database
from ..db.models import (
    ClassMember,
    Conversation,
    Course,
    CourseChunk,
    CourseDocument,
    SchoolClass,
    utc_now,
)
from ..errors import Conflict, InvalidFile, NotFound, PayloadTooLarge
from .extract import CONTENT_TYPES, ExtractionError, extension_of, extract_pages
from .schemas import (
    AttachmentOut,
    CourseCreate,
    CourseDetail,
    CourseOut,
    CourseUpdate,
    DocumentOut,
)
from .text import bm25_rank, split_text

MAX_COURSES_PER_CLASS = 100
MAX_DOCUMENTS_PER_COURSE = 100
MAX_ATTACHMENTS_PER_CONVERSATION = 10


@dataclass(frozen=True)
class Passage:
    document_id: str
    chunk_id: int
    page: int | None
    text: str
    score: float


def _safe_filename(name: str) -> str:
    name = os.path.basename(name.replace("\\", "/")).strip()
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    return name[:255] or "document"


class CourseService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._files = Path(settings.course_files_dir)
        self._course_max = settings.course_max_file_mb * 1024 * 1024
        self._attachment_max = settings.attachment_max_file_mb * 1024 * 1024

    @property
    def course_max_bytes(self) -> int:
        return self._course_max

    @property
    def attachment_max_bytes(self) -> int:
        return self._attachment_max

    # --- courses -------------------------------------------------------------------------------

    def list_courses(self, principal: Principal) -> list[CourseOut]:
        with self._db.session() as session:
            query = (
                select(Course)
                .join(SchoolClass, SchoolClass.id == Course.class_id)
                .order_by(SchoolClass.name, Course.created_at)
            )
            if principal.role == "teacher":
                query = query.where(SchoolClass.teacher_id == principal.subject_ref)
            else:
                query = query.join(ClassMember, ClassMember.class_id == Course.class_id).where(
                    ClassMember.student_id == principal.subject_ref
                )
            return [self._course_out(session, c) for c in session.scalars(query).all()]

    def create_course(self, principal: Principal, class_id: str, body: CourseCreate) -> CourseOut:
        with self._db.session() as session:
            self._own_class(session, principal, class_id)
            count = session.scalar(select(func.count()).where(Course.class_id == class_id))
            if (count or 0) >= MAX_COURSES_PER_CLASS:
                raise Conflict("Too many courses in this class.", code="course_limit")
            course = Course(
                class_id=class_id, title=body.title, description=body.description or None
            )
            session.add(course)
            session.flush()
            return self._course_out(session, course)

    def get_course(self, principal: Principal, course_id: str) -> CourseDetail:
        with self._db.session() as session:
            course = self._readable_course(session, principal, course_id)
            documents = session.scalars(
                select(CourseDocument)
                .where(CourseDocument.course_id == course.id)
                .order_by(CourseDocument.created_at)
            ).all()
            return CourseDetail(
                **self._course_out(session, course).model_dump(),
                documents=[self._document_out(d) for d in documents],
            )

    def update_course(self, principal: Principal, course_id: str, body: CourseUpdate) -> CourseOut:
        with self._db.session() as session:
            course = self._own_course(session, principal, course_id)
            if body.title is not None:
                course.title = body.title
            if "description" in body.model_fields_set:
                course.description = body.description or None
            session.flush()
            return self._course_out(session, course)

    def delete_course(self, principal: Principal, course_id: str) -> None:
        with self._db.session() as session:
            course = self._own_course(session, principal, course_id)
            ids = list(
                session.scalars(
                    select(CourseDocument.id).where(CourseDocument.course_id == course.id)
                )
            )
            session.delete(course)  # documents and passages follow (ON DELETE CASCADE)
        self._remove_files(ids)

    # --- course documents ----------------------------------------------------------------------

    def add_document(
        self, principal: Principal, course_id: str, filename: str, data: bytes
    ) -> DocumentOut:
        self._check_size(data, self._course_max)
        with self._db.session() as session:
            course = self._own_course(session, principal, course_id)
            count = session.scalar(
                select(func.count()).where(CourseDocument.course_id == course.id)
            )
            if (count or 0) >= MAX_DOCUMENTS_PER_COURSE:
                raise Conflict("Too many documents in this course.", code="document_limit")
            document = self._ingest(
                session, filename, data, owner_id=principal.subject_ref, course_id=course.id
            )
            return self._document_out(document)

    def delete_document(self, principal: Principal, course_id: str, document_id: str) -> None:
        with self._db.session() as session:
            self._own_course(session, principal, course_id)
            document = session.get(CourseDocument, document_id)
            if document is None or document.course_id != course_id:
                raise NotFound("Unknown document.")
            session.delete(document)
        self._remove_files([document_id])

    def open_document(self, principal: Principal, document_id: str) -> tuple[Path, DocumentOut]:
        """The stored file, for whoever may read it (404 for everyone else)."""
        with self._db.session() as session:
            document = session.get(CourseDocument, document_id)
            if document is None:
                raise NotFound("Unknown document.")
            if document.course_id is not None:
                self._readable_course(session, principal, document.course_id)
            elif not self._owns_conversation(session, principal, document.conversation_id):
                raise NotFound("Unknown document.")
            out = self._document_out(document)
        path = self._files / document_id
        if not path.is_file():
            raise NotFound("Unknown document.")
        return path, out

    # --- conversation attachments --------------------------------------------------------------

    def attach(
        self,
        principal: Principal,
        filename: str,
        data: bytes,
        *,
        course_id: str,
        conversation_id: str | None,
    ) -> AttachmentOut:
        principal.require_role("student", "teacher")
        self._check_size(data, self._attachment_max)
        with self._db.session() as session:
            self.check_course_access(principal, course_id, session=session)
            if conversation_id is None:
                now = utc_now()
                conversation = Conversation(
                    user_id=principal.subject_ref,
                    title=make_title(_safe_filename(filename), course_id),
                    course_id=course_id,
                    created_at=now,
                    updated_at=now,
                )
                session.add(conversation)
                session.flush()
                conversation_id = conversation.id
            elif not self._owns_conversation(session, principal, conversation_id):
                raise NotFound("Unknown conversation.")
            count = session.scalar(
                select(func.count()).where(CourseDocument.conversation_id == conversation_id)
            )
            if (count or 0) >= MAX_ATTACHMENTS_PER_CONVERSATION:
                raise Conflict("Too many files in this conversation.", code="attachment_limit")
            document = self._ingest(
                session,
                filename,
                data,
                owner_id=principal.subject_ref,
                conversation_id=conversation_id,
            )
            return AttachmentOut(
                conversation_id=conversation_id, document=self._document_out(document)
            )

    def list_attachments(self, principal: Principal, conversation_id: str) -> list[DocumentOut]:
        with self._db.session() as session:
            if not self._owns_conversation(session, principal, conversation_id):
                raise NotFound("Unknown conversation.")
            rows = session.scalars(
                select(CourseDocument)
                .where(CourseDocument.conversation_id == conversation_id)
                .order_by(CourseDocument.created_at)
            ).all()
            return [self._document_out(d) for d in rows]

    def delete_attachment(
        self, principal: Principal, conversation_id: str, document_id: str
    ) -> None:
        with self._db.session() as session:
            if not self._owns_conversation(session, principal, conversation_id):
                raise NotFound("Unknown conversation.")
            document = session.get(CourseDocument, document_id)
            if document is None or document.conversation_id != conversation_id:
                raise NotFound("Unknown document.")
            session.delete(document)
        self._remove_files([document_id])

    # --- access and retrieval (used by the tutor) ----------------------------------------------

    def course_title(self, course_id: str) -> str | None:
        """Title of a platform course (``None`` for other course ids)."""
        with self._db.session() as session:
            course = session.get(Course, course_id)
            return course.title if course is not None else None

    def is_course(self, course_id: str) -> bool:
        with self._db.session() as session:
            return session.get(Course, course_id) is not None

    def check_course_access(
        self, principal: Principal, course_id: str, *, session: Session | None = None
    ) -> None:
        """Raises ``NotFound`` for a platform course the principal may not read; ids that are not
        platform courses (demo corpus, external RAG) are left to the RAG service."""
        if session is None:
            with self._db.session() as own:
                return self.check_course_access(principal, course_id, session=own)
        if session.get(Course, course_id) is not None:
            self._readable_course(session, principal, course_id)
        return None

    def search(
        self,
        query: str,
        *,
        course_id: str | None,
        conversation_id: str | None,
        top_k: int,
    ) -> list[Passage]:
        """Best passages of the course and of the conversation's attachments.

        Callers have checked access already (the tutor service does, before the workflow runs).
        A request with no matching word ("make me a quiz") gets passages spread over the whole
        material, so generic requests work on the course rather than on nothing.
        """
        with self._db.session() as session:
            scopes = []
            if course_id is not None:
                scopes.append(CourseDocument.course_id == course_id)
            if conversation_id is not None:
                scopes.append(CourseDocument.conversation_id == conversation_id)
            if not scopes:
                return []

            rows = session.execute(
                select(CourseChunk.id, CourseChunk.document_id, CourseChunk.page, CourseChunk.text)
                .join(CourseDocument, CourseDocument.id == CourseChunk.document_id)
                .where(or_(*scopes))
                .order_by(CourseDocument.created_at, CourseChunk.ordinal)
            ).all()
        if not rows:
            return []
        scores = bm25_rank(query, [r.text for r in rows])
        ranked = sorted(range(len(rows)), key=lambda i: (-scores[i], i))
        if scores[ranked[0]] <= 0:
            ranked = _spread(len(rows), top_k)  # nothing matches: an overview of the material
        return [
            Passage(rows[i].document_id, rows[i].id, rows[i].page, rows[i].text, scores[i])
            for i in ranked[:top_k]
        ]

    # --- internals -----------------------------------------------------------------------------

    @staticmethod
    def _check_size(data: bytes, limit: int) -> None:
        if len(data) > limit:
            raise PayloadTooLarge()
        if not data:
            raise InvalidFile("The file is empty.", code="empty_file")

    def _ingest(
        self,
        session: Session,
        filename: str,
        data: bytes,
        *,
        owner_id: str,
        course_id: str | None = None,
        conversation_id: str | None = None,
    ) -> CourseDocument:
        filename = _safe_filename(filename)
        extension = extension_of(filename)
        if extension not in CONTENT_TYPES:
            raise InvalidFile("Unsupported file type.", code="unsupported_format")
        try:
            pages = extract_pages(filename, data)
        except ExtractionError as exc:
            raise InvalidFile("The file cannot be read.", code=exc.code) from exc

        document = CourseDocument(
            course_id=course_id,
            conversation_id=conversation_id,
            owner_id=owner_id,
            filename=filename,
            content_type=CONTENT_TYPES[extension],
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            status="ready",
            page_count=sum(1 for p in pages if p.number is not None) or len(pages),
            chunk_count=0,
            created_at=utc_now(),
        )
        session.add(document)
        session.flush()
        ordinal = 0
        for page in pages:
            for text in split_text(page.text):
                session.add(
                    CourseChunk(
                        document_id=document.id, ordinal=ordinal, page=page.number, text=text
                    )
                )
                ordinal += 1
        document.chunk_count = ordinal
        if ordinal == 0:
            # e.g. a scanned PDF: the file is kept, but there is no text to learn from
            document.status = "empty"
            document.error_code = "no_text"
        self._files.mkdir(parents=True, exist_ok=True)
        temporary = self._files / f"{document.id}.part"
        temporary.write_bytes(data)
        temporary.replace(self._files / document.id)
        return document

    def _remove_files(self, document_ids: list[str]) -> None:
        for document_id in document_ids:
            (self._files / document_id).unlink(missing_ok=True)

    def purge_orphan_files(self) -> int:
        """Files whose row is gone (a class, a conversation or an account was deleted)."""
        if not self._files.is_dir():
            return 0
        with self._db.session() as session:
            known = set(session.scalars(select(CourseDocument.id)))
        removed = 0
        for path in self._files.iterdir():
            if path.is_file() and path.name not in known and not path.name.endswith(".part"):
                path.unlink(missing_ok=True)
                removed += 1
        return removed

    @staticmethod
    def _own_class(session: Session, principal: Principal, class_id: str) -> SchoolClass:
        principal.require_role("teacher")
        school_class = session.get(SchoolClass, class_id)
        if school_class is None or school_class.teacher_id != principal.subject_ref:
            raise NotFound("Unknown class.")
        return school_class

    @staticmethod
    def _own_course(session: Session, principal: Principal, course_id: str) -> Course:
        principal.require_role("teacher")
        course = session.get(Course, course_id)
        if course is None or course.school_class.teacher_id != principal.subject_ref:
            raise NotFound("Unknown course.")
        return course

    @staticmethod
    def _readable_course(session: Session, principal: Principal, course_id: str) -> Course:
        course = session.get(Course, course_id)
        if course is not None:
            is_teacher = (
                principal.role == "teacher"
                and course.school_class.teacher_id == principal.subject_ref
            )
            is_member = (
                principal.role == "student"
                and session.get(ClassMember, (course.class_id, principal.subject_ref)) is not None
            )
            if is_teacher or is_member:
                return course
        # Same answer for "missing" and "not yours": course ids of other classes are not confirmed.
        raise NotFound("Unknown course.")

    @staticmethod
    def _owns_conversation(
        session: Session, principal: Principal, conversation_id: str | None
    ) -> bool:
        if conversation_id is None:
            return False
        owner = session.scalar(
            select(Conversation.user_id).where(Conversation.id == conversation_id)
        )
        return owner is not None and owner == principal.subject_ref

    @staticmethod
    def _course_out(session: Session, course: Course) -> CourseOut:
        count = session.scalar(select(func.count()).where(CourseDocument.course_id == course.id))
        return CourseOut(
            id=course.id,
            class_id=course.class_id,
            class_name=course.school_class.name,
            title=course.title,
            description=course.description,
            document_count=count or 0,
            created_at=course.created_at,
        )

    @staticmethod
    def _document_out(document: CourseDocument) -> DocumentOut:
        return DocumentOut(
            id=document.id,
            filename=document.filename,
            content_type=document.content_type,
            size_bytes=document.size_bytes,
            status=document.status,  # type: ignore[arg-type]
            error_code=document.error_code,
            page_count=document.page_count,
            chunk_count=document.chunk_count,
            created_at=document.created_at,
        )


def _spread(total: int, count: int) -> list[int]:
    """``count`` indexes evenly spread over ``range(total)``, in reading order."""
    if count >= total:
        return list(range(total))
    step = total / count
    return sorted({int(i * step) for i in range(count)})
