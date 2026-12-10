"""SQLite implementations of issued-item and learner-history stores."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .history import MAX_ATTEMPTS_PER_LEARNER, Attempt, HistorySnapshot
from .state import IssuedQuestion, RecommendationOutcome


class _SQLite:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection


class SQLiteIssuedActivityStore(_SQLite):
    def __init__(self, path: Path, ttl_s: int) -> None:
        super().__init__(path)
        self.ttl_s = ttl_s
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS issued_items (kind TEXT, owner TEXT, item_id TEXT, payload TEXT, expires_at REAL, PRIMARY KEY(kind, owner, item_id))"
            )

    def _put(self, kind: str, owner: str, item_id: str, payload: str) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO issued_items VALUES (?,?,?,?,?)",
                (kind, owner, item_id, payload, time.time() + self.ttl_s),
            )

    def _get(self, kind: str, owner: str, item_id: str) -> str | None:
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM issued_items WHERE expires_at < ?", (time.time(),))
            row = db.execute(
                "SELECT payload FROM issued_items WHERE kind=? AND owner=? AND item_id=?",
                (kind, owner, item_id),
            ).fetchone()
            return str(row["payload"]) if row else None

    def put_question(self, question: IssuedQuestion) -> None:
        self._put("question", question.owner_ref, question.item.item_id, question.model_dump_json())

    def get_question(self, question_id: str, owner_ref: str) -> IssuedQuestion | None:
        payload = self._get("question", owner_ref, question_id)
        return IssuedQuestion.model_validate_json(payload) if payload else None

    def discard_question(self, question_id: str, owner_ref: str) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "DELETE FROM issued_items WHERE kind='question' AND owner=? AND item_id=?",
                (owner_ref, question_id),
            )

    def put_recommendation(self, owner_ref: str, recommendation: RecommendationOutcome) -> None:
        self._put(
            "recommendation",
            owner_ref,
            recommendation.recommendation_id,
            recommendation.model_dump_json(),
        )

    def get_recommendation(
        self, recommendation_id: str, owner_ref: str
    ) -> RecommendationOutcome | None:
        payload = self._get("recommendation", owner_ref, recommendation_id)
        return RecommendationOutcome.model_validate_json(payload) if payload else None


class SQLiteStudentHistory(_SQLite):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS learner_history (id INTEGER PRIMARY KEY AUTOINCREMENT, student_ref TEXT, topic TEXT, competence TEXT, correct INTEGER, score REAL, time_spent_s REAL, errors_json TEXT, observed_at REAL)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_student ON learner_history(student_ref, observed_at)"
            )

    def record(self, student_ref: str, attempt: Attempt) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO learner_history(student_ref,topic,competence,correct,score,time_spent_s,errors_json,observed_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    student_ref,
                    attempt.topic,
                    attempt.competence,
                    int(attempt.correct),
                    attempt.score,
                    attempt.time_spent_s,
                    json.dumps(attempt.observed_errors),
                    attempt.at,
                ),
            )
            db.execute(
                "DELETE FROM learner_history WHERE student_ref=? AND id NOT IN (SELECT id FROM learner_history WHERE student_ref=? ORDER BY observed_at DESC LIMIT ?)",
                (student_ref, student_ref, MAX_ATTEMPTS_PER_LEARNER),
            )

    def _attempts(self, student_ref: str) -> list[Attempt]:
        with closing(self.connect()) as db, db:
            rows = db.execute(
                "SELECT * FROM learner_history WHERE student_ref=? ORDER BY observed_at",
                (student_ref,),
            ).fetchall()
        return [
            Attempt(
                topic=row["topic"],
                competence=row["competence"],
                correct=bool(row["correct"]),
                score=row["score"],
                time_spent_s=row["time_spent_s"],
                observed_errors=json.loads(row["errors_json"]),
                at=row["observed_at"],
            )
            for row in rows
        ]

    def snapshot(
        self, student_ref: str, *, topic: str | None, competence: str | None
    ) -> HistorySnapshot:
        attempts = self._attempts(student_ref)
        scoped = [item for item in attempts if topic is None or item.topic == topic] or attempts
        times = [item.time_spent_s for item in scoped if item.time_spent_s is not None]
        labels = [
            f"{item.competence or item.topic}: {', '.join(item.observed_errors) or 'erreur'}"[:300]
            for item in attempts
            if not item.correct and (competence is None or item.competence == competence)
        ]
        return HistorySnapshot(
            recent_scores=[item.score for item in scoped][-10:],
            avg_time_s=sum(times) / len(times) if times else None,
            error_labels=labels[-5:],
            attempts_total=len(attempts),
        )

    def wrong_on_competence(self, student_ref: str, competence: str | None) -> int:
        return sum(
            1
            for item in self._attempts(student_ref)
            if not item.correct and item.competence == competence
        )
