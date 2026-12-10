"""Database-backed implementations of the agentic stores' Protocols.

Same behaviour as the in-memory stores (``history``, ``store``, ``profiles.store``,
``conversations``), but shared by every worker process and kept across restarts.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select

from ..conversations import ExchangeKind, make_title
from ..errors import NotFound
from ..history import MAX_ATTEMPTS_PER_LEARNER, Attempt, HistorySnapshot, summarize
from ..profiles.models import StudentProfile
from ..state import IssuedQuestion, RecommendationOutcome
from .database import Database
from .models import Conversation, IssuedItem, LearningAttempt, Message, StoredProfile, utc_now


class SqlStudentHistory:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(self, student_ref: str, attempt: Attempt) -> None:
        with self._db.session() as session:
            session.add(
                LearningAttempt(
                    subject_ref=student_ref,
                    topic=attempt.topic[:200],
                    competence=attempt.competence[:200] if attempt.competence else None,
                    correct=attempt.correct,
                    score=attempt.score,
                    time_spent_s=attempt.time_spent_s,
                    observed_errors_json=json.dumps(attempt.observed_errors, ensure_ascii=False),
                    at=datetime.fromtimestamp(attempt.at, UTC),
                )
            )

    def _recent(self, student_ref: str) -> list[Attempt]:
        with self._db.session() as session:
            rows = session.scalars(
                select(LearningAttempt)
                .where(LearningAttempt.subject_ref == student_ref)
                .order_by(LearningAttempt.id.desc())
                .limit(MAX_ATTEMPTS_PER_LEARNER)
            ).all()
        return [
            Attempt(
                topic=row.topic,
                competence=row.competence,
                correct=row.correct,
                score=row.score,
                time_spent_s=row.time_spent_s,
                observed_errors=json.loads(row.observed_errors_json),
                # SQLite returns naive datetimes that were stored as UTC.
                at=(row.at if row.at.tzinfo else row.at.replace(tzinfo=UTC)).timestamp(),
            )
            for row in reversed(rows)
        ]

    def snapshot(
        self, student_ref: str, *, topic: str | None, competence: str | None
    ) -> HistorySnapshot:
        return summarize(self._recent(student_ref), topic=topic, competence=competence)

    def wrong_on_competence(self, student_ref: str, competence: str | None) -> int:
        return sum(
            1 for a in self._recent(student_ref) if not a.correct and a.competence == competence
        )


class SqlIssuedActivityStore:
    """Answer keys and recommendations, keyed by owner: a learner only reaches their own items."""

    def __init__(self, db: Database, ttl_s: int = 3600) -> None:
        self._db = db
        self._ttl = timedelta(seconds=ttl_s)

    def _put(self, kind: str, owner_ref: str, item_id: str, payload: str) -> None:
        now = utc_now()
        with self._db.session() as session:
            session.execute(delete(IssuedItem).where(IssuedItem.expires_at < now))
            session.merge(
                IssuedItem(
                    kind=kind,
                    owner_ref=owner_ref,
                    item_id=item_id,
                    payload_json=payload,
                    expires_at=now + self._ttl,
                )
            )

    def _get(self, kind: str, owner_ref: str, item_id: str) -> str | None:
        with self._db.session() as session:
            row = session.get(IssuedItem, (kind, owner_ref, item_id))
            if row is None or row.expires_at < utc_now():
                return None
            return row.payload_json

    def put_question(self, question: IssuedQuestion) -> None:
        self._put("q", question.owner_ref, question.item.item_id, question.model_dump_json())

    def get_question(self, question_id: str, owner_ref: str) -> IssuedQuestion | None:
        payload = self._get("q", owner_ref, question_id)
        return IssuedQuestion.model_validate_json(payload) if payload else None

    def discard_question(self, question_id: str, owner_ref: str) -> None:
        with self._db.session() as session:
            session.execute(
                delete(IssuedItem).where(
                    IssuedItem.kind == "q",
                    IssuedItem.owner_ref == owner_ref,
                    IssuedItem.item_id == question_id,
                )
            )

    def put_recommendation(self, owner_ref: str, recommendation: RecommendationOutcome) -> None:
        self._put(
            "r", owner_ref, recommendation.recommendation_id, recommendation.model_dump_json()
        )

    def get_recommendation(
        self, recommendation_id: str, owner_ref: str
    ) -> RecommendationOutcome | None:
        payload = self._get("r", owner_ref, recommendation_id)
        return RecommendationOutcome.model_validate_json(payload) if payload else None


class SqlProfileStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self, subject_ref: str) -> StudentProfile | None:
        with self._db.session() as session:
            row = session.get(StoredProfile, subject_ref)
            return StudentProfile.model_validate_json(row.payload_json) if row else None

    def save(self, profile: StudentProfile) -> None:
        with self._db.session() as session:
            session.merge(
                StoredProfile(
                    subject_ref=profile.subject_ref,
                    payload_json=profile.model_dump_json(),
                    updated_at=utc_now(),
                )
            )

    def delete(self, subject_ref: str) -> None:
        with self._db.session() as session:
            session.execute(delete(StoredProfile).where(StoredProfile.subject_ref == subject_ref))


class SqlConversationLog:
    """Conversations belong to ``users.id``, which is the principal's ``subject_ref``."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def check(self, owner_ref: str, conversation_id: str) -> None:
        with self._db.session() as session:
            owner = session.scalar(
                select(Conversation.user_id).where(Conversation.id == conversation_id)
            )
        if owner != owner_ref:
            raise NotFound("Unknown conversation.")

    def append(
        self,
        owner_ref: str,
        conversation_id: str | None,
        *,
        kind: ExchangeKind,
        course_id: str,
        user_text: str | None,
        request: dict[str, Any],
        response: dict[str, Any],
    ) -> str:
        now = utc_now()
        with self._db.session() as session:
            if conversation_id is None:
                conversation = Conversation(
                    user_id=owner_ref,
                    title=make_title(user_text, course_id),
                    course_id=course_id,
                    created_at=now,
                    updated_at=now,
                )
                session.add(conversation)
                session.flush()
            else:
                conversation = session.get(Conversation, conversation_id)
                if conversation is None or conversation.user_id != owner_ref:
                    raise NotFound("Unknown conversation.")
                conversation.updated_at = now
                if user_text and not conversation.messages:
                    # started by attaching a file: the first question is a better title
                    conversation.title = make_title(user_text, course_id)
            session.add(
                Message(
                    conversation_id=conversation.id,
                    kind=kind,
                    user_text=user_text,
                    request_json=json.dumps(request, ensure_ascii=False, default=str),
                    response_json=json.dumps(response, ensure_ascii=False, default=str),
                    created_at=now,
                )
            )
            return conversation.id


def count_messages(db: Database, conversation_ids: list[str]) -> dict[str, int]:
    if not conversation_ids:
        return {}
    with db.session() as session:
        rows = session.execute(
            select(Message.conversation_id, func.count(Message.id))
            .where(Message.conversation_id.in_(conversation_ids))
            .group_by(Message.conversation_id)
        ).all()
    return {cid: n for cid, n in rows}


__all__ = [
    "SqlConversationLog",
    "SqlIssuedActivityStore",
    "SqlProfileStore",
    "SqlStudentHistory",
    "count_messages",
]
