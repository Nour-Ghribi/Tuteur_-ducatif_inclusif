"""Screening of student messages, safety alerts, and the parent space of a student's account.

A student's message is screened before the tutor answers (guard model + distress phrases). A
flagged message gets a caring reply instead of a lesson and, unless it was only a jailbreak
attempt, an alert that the teachers of the student's classes and the parents see.

Parents have no account of their own: the parent space lives in the child's account, behind a
parent code (4 to 8 digits, hashed like a password, locked for a while after repeated mistakes).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from ..accounts.security import hash_password, verify_password
from ..auth import Principal
from ..errors import Conflict, Forbidden, NotFound, TooManyRequests
from .disclosure import is_distress
from .guard import Guard, HttpGuardClient, NoGuard
from .messages import reply_for
from .policy import ALLOW, Assessment, assess
from .store import (
    AlertRecord,
    InMemorySafetyStore,
    PinRecord,
    SafetyStore,
    SqlSafetyStore,
    _now,
    new_alert_id,
)

logger = logging.getLogger(__name__)

MAX_PIN_FAILURES = 5
PIN_LOCK = timedelta(minutes=15)


class WrongParentCode(Forbidden):
    code = "wrong_parent_code"
    public_message = "The parent code is not correct."


class ParentCodeLocked(TooManyRequests):
    code = "parent_code_locked"
    public_message = "Too many wrong codes. Try again in 15 minutes."


class SafetyService:
    def __init__(
        self,
        *,
        guard: Guard | None = None,
        store: SafetyStore | None = None,
        helpline: str | None = None,
    ) -> None:
        self._guard: Guard = guard or NoGuard()
        self._store: SafetyStore = store or InMemorySafetyStore()
        self._helpline = helpline

    @classmethod
    def from_settings(cls, settings: Any, database: Any = None) -> SafetyService:
        guard: Guard = NoGuard()
        if url := getattr(settings, "guard_service_url", None):
            key = getattr(settings, "service_api_key", None)
            guard = HttpGuardClient(
                str(url),
                timeout_s=settings.guard_timeout_s,
                api_key=key.get_secret_value() if key else None,
            )
        store: SafetyStore = SqlSafetyStore(database) if database is not None else InMemorySafetyStore()
        return cls(guard=guard, store=store, helpline=getattr(settings, "safety_helpline", None))

    # --- screening -------------------------------------------------------------------------------

    async def screen(self, message: str | None) -> Assessment:
        if not message or not message.strip():
            return ALLOW
        distress = await asyncio.to_thread(is_distress, message)
        verdict = await self._guard.moderate(message)
        return assess(verdict, distress)

    def reply(self, assessment: Assessment, language: str | None) -> str:
        return reply_for(assessment, language, self._helpline)

    def record(
        self,
        student_ref: str,
        assessment: Assessment,
        message: str,
        conversation_id: str | None,
    ) -> AlertRecord | None:
        if assessment.action != "alert":
            return None
        alert = AlertRecord(
            id=new_alert_id(),
            student_ref=student_ref,
            kind=assessment.kind or "harmful_request",
            severity=assessment.severity or "medium",
            categories=assessment.categories,
            source=assessment.source,
            excerpt=" ".join(message.split())[:300],
            conversation_id=conversation_id,
            created_at=_now(),
        )
        self._store.add_alert(alert)
        # Never log the message itself: it may be a child describing abuse.
        logger.warning(
            "safety alert %s: kind=%s severity=%s source=%s",
            alert.id, alert.kind, alert.severity, alert.source,
        )
        return alert

    # --- teacher -----------------------------------------------------------------------------------

    def teacher_alerts(self, principal: Principal) -> list[AlertRecord]:
        principal.require_role("teacher")
        return self._store.alerts_for(principal.supervised_student_refs)

    def teacher_mark_seen(self, principal: Principal, alert_id: str) -> None:
        principal.require_role("teacher")
        alert = self._store.get_alert(alert_id)
        if alert is None or alert.student_ref not in principal.supervised_student_refs:
            raise NotFound()
        self._store.mark_seen(alert_id, "teacher")

    # --- parent space (inside the student's account) ------------------------------------------------

    def parent_status(self, principal: Principal) -> dict[str, bool]:
        principal.require_role("student")
        record = self._store.get_pin(principal.subject_ref)
        locked = bool(record and record.locked_until and record.locked_until > _now())
        return {"code_set": record is not None, "locked": locked}

    def set_parent_code(self, principal: Principal, code: str, current_code: str | None) -> None:
        principal.require_role("student")
        if self._store.get_pin(principal.subject_ref) is not None:
            if current_code is None:
                raise Conflict("A parent code is already set.", code="parent_code_set")
            self._check_code(principal, current_code)
        self._store.put_pin(principal.subject_ref, PinRecord(hash_password(code)))

    def parent_alerts(self, principal: Principal, code: str) -> list[AlertRecord]:
        self._check_code(principal, code)
        return self._store.alerts_for([principal.subject_ref])

    def parent_mark_seen(self, principal: Principal, code: str, alert_id: str) -> None:
        self._check_code(principal, code)
        alert = self._store.get_alert(alert_id)
        if alert is None or alert.student_ref != principal.subject_ref:
            raise NotFound()
        self._store.mark_seen(alert_id, "parent")

    def parent_principal(self, principal: Principal, code: str) -> Principal:
        """The parent's identity for the progress report of this child, after the code check."""
        self._check_code(principal, code)
        return Principal(
            subject_ref=f"parent-of-{principal.subject_ref}"[:64],
            role="parent",
            supervised_student_refs=frozenset({principal.subject_ref}),
            auth_mode=principal.auth_mode,
        )

    def _check_code(self, principal: Principal, code: str) -> None:
        principal.require_role("student")
        ref = principal.subject_ref
        record = self._store.get_pin(ref)
        if record is None:
            raise NotFound("No parent code has been set.")
        now = _now()
        if record.locked_until and record.locked_until > now:
            raise ParentCodeLocked()
        if verify_password(code, record.pin_hash):
            if record.failed_attempts or record.locked_until:
                self._store.put_pin(ref, PinRecord(record.pin_hash))
            return
        failures = record.failed_attempts + 1
        if failures >= MAX_PIN_FAILURES:
            self._store.put_pin(ref, PinRecord(record.pin_hash, 0, now + PIN_LOCK))
            raise ParentCodeLocked()
        self._store.put_pin(ref, PinRecord(record.pin_hash, failures))
        raise WrongParentCode()
