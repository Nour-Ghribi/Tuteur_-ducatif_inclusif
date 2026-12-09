"""HTTP routes of safety alerts (teacher) and of the parent space (student account)."""

# No ``from __future__ import annotations``: FastAPI resolves these annotations at runtime.
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from ..auth import Authenticator, Principal
from ..errors import InvalidRequest
from ..http_auth import principal_dependency
from ..schemas.requests import ParentReportRequest
from ..schemas.responses import ErrorResponse, TutorResponse
from .service import SafetyService
from .store import AlertRecord

_ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 429)}
Id = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
ParentCode = Annotated[str, StringConstraints(pattern=r"^[0-9]{4,8}$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AlertOut(BaseModel):
    id: str
    student_ref: str
    student_name: str | None
    kind: str
    severity: str
    categories: list[str]
    excerpt: str
    conversation_id: str | None
    created_at: datetime
    seen: bool


class ParentStatus(BaseModel):
    code_set: bool
    locked: bool


class SetParentCode(_Body):
    code: ParentCode
    current_code: ParentCode | None = None


class ParentCodeBody(_Body):
    code: ParentCode


class ParentReportBody(_Body):
    code: ParentCode
    period_start: date
    period_end: date
    language: str | None = Field(None, max_length=10)


def _out(alert: AlertRecord, seen_at: datetime | None) -> AlertOut:
    return AlertOut(
        id=alert.id,
        student_ref=alert.student_ref,
        student_name=alert.student_name,
        kind=alert.kind,
        severity=alert.severity,
        categories=list(alert.categories),
        excerpt=alert.excerpt,
        conversation_id=alert.conversation_id,
        created_at=alert.created_at,
        seen=seen_at is not None,
    )


def create_safety_router(
    safety: SafetyService, tutor, authenticator: Authenticator  # tutor: TutorService
) -> APIRouter:
    router = APIRouter(responses=_ERRORS, tags=["safety"])
    CurrentPrincipal = Annotated[Principal, Depends(principal_dependency(authenticator))]

    # --- teacher -------------------------------------------------------------------------------

    @router.get("/safety/alerts", response_model=list[AlertOut])
    def teacher_alerts(principal: CurrentPrincipal) -> list[AlertOut]:
        """Teacher: the alerts raised by the students of their classes, newest first."""
        return [_out(a, a.teacher_seen_at) for a in safety.teacher_alerts(principal)]

    @router.post("/safety/alerts/{alert_id}/seen", status_code=status.HTTP_204_NO_CONTENT)
    def teacher_seen(alert_id: Id, principal: CurrentPrincipal) -> None:
        safety.teacher_mark_seen(principal, alert_id)

    # --- parent space, inside the student's account ----------------------------------------------

    @router.get("/parent-space", response_model=ParentStatus)
    def parent_status(principal: CurrentPrincipal) -> ParentStatus:
        return ParentStatus(**safety.parent_status(principal))

    @router.put("/parent-space/code", status_code=status.HTTP_204_NO_CONTENT)
    def set_code(body: SetParentCode, principal: CurrentPrincipal) -> None:
        safety.set_parent_code(principal, body.code, body.current_code)

    @router.post("/parent-space/alerts", response_model=list[AlertOut])
    def parent_alerts(body: ParentCodeBody, principal: CurrentPrincipal) -> list[AlertOut]:
        return [_out(a, a.parent_seen_at) for a in safety.parent_alerts(principal, body.code)]

    @router.post(
        "/parent-space/alerts/{alert_id}/seen", status_code=status.HTTP_204_NO_CONTENT
    )
    def parent_seen(alert_id: Id, body: ParentCodeBody, principal: CurrentPrincipal) -> None:
        safety.parent_mark_seen(principal, body.code, alert_id)

    @router.post("/parent-space/report", response_model=TutorResponse)
    def parent_report(body: ParentReportBody, principal: CurrentPrincipal) -> TutorResponse:
        """The child's progress report, as the parent sees it (same report as the parent view)."""
        parent = safety.parent_principal(principal, body.code)
        try:
            request = ParentReportRequest(
                student_ref=principal.subject_ref,
                period_start=body.period_start,
                period_end=body.period_end,
                language=body.language,
            )
        except ValidationError as exc:  # e.g. a period ending in the future
            raise InvalidRequest(exc.errors()[0].get("msg", "Invalid period.")) from None
        return tutor.parent_report(parent, request)

    return router
