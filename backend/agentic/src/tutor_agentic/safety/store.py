"""Where safety alerts and parent codes are kept: the application database, else memory."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol

Viewer = Literal["teacher", "parent"]


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class AlertRecord:
    id: str
    student_ref: str
    kind: str
    severity: str
    categories: tuple[str, ...]
    source: str
    excerpt: str
    conversation_id: str | None
    created_at: datetime
    teacher_seen_at: datetime | None = None
    parent_seen_at: datetime | None = None
    student_name: str | None = None


@dataclass(frozen=True)
class PinRecord:
    pin_hash: str
    failed_attempts: int = 0
    locked_until: datetime | None = None


class SafetyStore(Protocol):
    def add_alert(self, alert: AlertRecord) -> None: ...

    def alerts_for(self, student_refs: Iterable[str], limit: int = 200) -> list[AlertRecord]: ...

    def get_alert(self, alert_id: str) -> AlertRecord | None: ...

    def mark_seen(self, alert_id: str, viewer: Viewer) -> None: ...

    def get_pin(self, student_ref: str) -> PinRecord | None: ...

    def put_pin(self, student_ref: str, record: PinRecord) -> None: ...


def new_alert_id() -> str:
    return uuid.uuid4().hex


class InMemorySafetyStore:
    def __init__(self) -> None:
        self._alerts: dict[str, AlertRecord] = {}
        self._pins: dict[str, PinRecord] = {}
        self._lock = threading.Lock()

    def add_alert(self, alert: AlertRecord) -> None:
        with self._lock:
            self._alerts[alert.id] = alert

    def alerts_for(self, student_refs: Iterable[str], limit: int = 200) -> list[AlertRecord]:
        refs = set(student_refs)
        with self._lock:
            found = [a for a in self._alerts.values() if a.student_ref in refs]
        return sorted(found, key=lambda a: a.created_at, reverse=True)[:limit]

    def get_alert(self, alert_id: str) -> AlertRecord | None:
        return self._alerts.get(alert_id)

    def mark_seen(self, alert_id: str, viewer: Viewer) -> None:
        with self._lock:
            alert = self._alerts.get(alert_id)
            if alert is not None:
                self._alerts[alert_id] = replace(alert, **{f"{viewer}_seen_at": _now()})

    def get_pin(self, student_ref: str) -> PinRecord | None:
        return self._pins.get(student_ref)

    def put_pin(self, student_ref: str, record: PinRecord) -> None:
        with self._lock:
            self._pins[student_ref] = record


class SqlSafetyStore:
    def __init__(self, database) -> None:  # db.Database
        self._db = database

    def add_alert(self, alert: AlertRecord) -> None:
        from ..db.models import SafetyAlert

        with self._db.session() as session:
            session.add(
                SafetyAlert(
                    id=alert.id,
                    student_id=alert.student_ref,
                    kind=alert.kind,
                    severity=alert.severity,
                    categories=",".join(alert.categories)[:300],
                    source=alert.source,
                    excerpt=alert.excerpt[:300],
                    conversation_id=alert.conversation_id,
                    created_at=alert.created_at,
                )
            )

    def alerts_for(self, student_refs: Iterable[str], limit: int = 200) -> list[AlertRecord]:
        from sqlalchemy import select

        from ..db.models import SafetyAlert, User

        refs = list(student_refs)
        if not refs:
            return []
        with self._db.session() as session:
            rows = session.execute(
                select(SafetyAlert, User.display_name)
                .outerjoin(User, User.id == SafetyAlert.student_id)
                .where(SafetyAlert.student_id.in_(refs))
                .order_by(SafetyAlert.created_at.desc())
                .limit(limit)
            ).all()
            return [self._record(row, name) for row, name in rows]

    def get_alert(self, alert_id: str) -> AlertRecord | None:
        from ..db.models import SafetyAlert

        with self._db.session() as session:
            row = session.get(SafetyAlert, alert_id)
            return self._record(row) if row is not None else None

    def mark_seen(self, alert_id: str, viewer: Viewer) -> None:
        from ..db.models import SafetyAlert

        with self._db.session() as session:
            row = session.get(SafetyAlert, alert_id)
            if row is not None:
                setattr(row, f"{viewer}_seen_at", _now())

    def get_pin(self, student_ref: str) -> PinRecord | None:
        from ..db.models import ParentAccess

        with self._db.session() as session:
            row = session.get(ParentAccess, student_ref)
            if row is None:
                return None
            return PinRecord(row.pin_hash, row.failed_attempts, row.locked_until)

    def put_pin(self, student_ref: str, record: PinRecord) -> None:
        from ..db.models import ParentAccess

        with self._db.session() as session:
            row = session.get(ParentAccess, student_ref)
            if row is None:
                row = ParentAccess(student_id=student_ref)
                session.add(row)
            row.pin_hash = record.pin_hash
            row.failed_attempts = record.failed_attempts
            row.locked_until = record.locked_until
            row.updated_at = _now()

    @staticmethod
    def _record(row, name: str | None = None) -> AlertRecord:
        return AlertRecord(
            id=row.id,
            student_ref=row.student_id,
            kind=row.kind,
            severity=row.severity,
            categories=tuple(c for c in row.categories.split(",") if c),
            source=row.source,
            excerpt=row.excerpt,
            conversation_id=row.conversation_id,
            created_at=row.created_at,
            teacher_seen_at=row.teacher_seen_at,
            parent_seen_at=row.parent_seen_at,
            student_name=name,
        )
