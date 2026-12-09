"""HTTP routes of the course corpus (mounted under ``/api/v1``)."""

# No ``from __future__ import annotations``: FastAPI resolves these annotations at runtime.
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Path, UploadFile, status
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from ..auth import Authenticator, Principal
from ..errors import PayloadTooLarge
from ..http_auth import principal_dependency
from ..schemas.responses import ErrorResponse
from .schemas import AttachmentOut, CourseCreate, CourseDetail, CourseOut, CourseUpdate, DocumentOut
from .service import CourseService

_ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 413, 422)}
Id = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
FormId = Annotated[str, Form(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]


async def _read(upload: UploadFile, limit: int) -> tuple[str, bytes]:
    data = await upload.read(limit + 1)  # one byte more tells "too large" without reading it all
    if len(data) > limit:
        raise PayloadTooLarge()
    return upload.filename or "document", data


def create_courses_router(courses: CourseService, authenticator: Authenticator) -> APIRouter:
    router = APIRouter(responses=_ERRORS, tags=["courses"])
    CurrentPrincipal = Annotated[Principal, Depends(principal_dependency(authenticator))]

    @router.get("/courses", response_model=list[CourseOut])
    def list_courses(principal: CurrentPrincipal) -> list[CourseOut]:
        """Teacher: the courses of their classes. Student: the courses of the classes they joined."""
        return courses.list_courses(principal)

    @router.post(
        "/classes/{class_id}/courses", response_model=CourseOut, status_code=status.HTTP_201_CREATED
    )
    def create_course(class_id: Id, body: CourseCreate, principal: CurrentPrincipal) -> CourseOut:
        return courses.create_course(principal, class_id, body)

    @router.get("/courses/{course_id}", response_model=CourseDetail)
    def get_course(course_id: Id, principal: CurrentPrincipal) -> CourseDetail:
        return courses.get_course(principal, course_id)

    @router.patch("/courses/{course_id}", response_model=CourseOut)
    def update_course(course_id: Id, body: CourseUpdate, principal: CurrentPrincipal) -> CourseOut:
        return courses.update_course(principal, course_id, body)

    @router.delete("/courses/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_course(course_id: Id, principal: CurrentPrincipal) -> None:
        courses.delete_course(principal, course_id)

    @router.post(
        "/courses/{course_id}/documents",
        response_model=DocumentOut,
        status_code=status.HTTP_201_CREATED,
    )
    async def add_document(
        course_id: Id, principal: CurrentPrincipal, file: Annotated[UploadFile, File()]
    ) -> DocumentOut:
        filename, data = await _read(file, courses.course_max_bytes)
        return await run_in_threadpool(courses.add_document, principal, course_id, filename, data)

    @router.delete(
        "/courses/{course_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT
    )
    def delete_document(course_id: Id, document_id: Id, principal: CurrentPrincipal) -> None:
        courses.delete_document(principal, course_id, document_id)

    @router.get("/documents/{document_id}/file", response_class=FileResponse)
    def download(document_id: Id, principal: CurrentPrincipal) -> FileResponse:
        path, document = courses.open_document(principal, document_id)
        disposition = "inline" if document.content_type == "application/pdf" else "attachment"
        return FileResponse(
            path,
            media_type=document.content_type,
            headers={
                "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(document.filename)}",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox",
                "Cache-Control": "private, no-store",
            },
        )

    # --- files a learner adds to a conversation ------------------------------------------------

    @router.post("/attachments", response_model=AttachmentOut, status_code=status.HTTP_201_CREATED)
    async def attach(
        principal: CurrentPrincipal,
        file: Annotated[UploadFile, File()],
        course_id: FormId,
        conversation_id: Annotated[
            str | None, Form(max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
        ] = None,
    ) -> AttachmentOut:
        """Adds a file to a conversation (a new one when ``conversation_id`` is omitted); the
        tutor then retrieves from it too, for this conversation only."""
        filename, data = await _read(file, courses.attachment_max_bytes)
        return await run_in_threadpool(
            lambda: courses.attach(
                principal, filename, data, course_id=course_id, conversation_id=conversation_id
            )
        )

    @router.get("/conversations/{conversation_id}/attachments", response_model=list[DocumentOut])
    def list_attachments(conversation_id: Id, principal: CurrentPrincipal) -> list[DocumentOut]:
        return courses.list_attachments(principal, conversation_id)

    @router.delete(
        "/conversations/{conversation_id}/attachments/{document_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def delete_attachment(
        conversation_id: Id, document_id: Id, principal: CurrentPrincipal
    ) -> None:
        courses.delete_attachment(principal, conversation_id, document_id)

    return router
