"""Durable, idempotent audit ledger for RL decisions and feedback."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class StoredDecision:
    recommendation_id: str
    student_ref: str
    strategy_id: str
    state_vector: list[float]
    state_hash: str
    policy_version: str
    skill_id: str = ""


class DecisionStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS decisions (
                    recommendation_id TEXT PRIMARY KEY,
                    student_ref TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    state_vector_json TEXT NOT NULL,
                    state_hash TEXT NOT NULL,
                    policy_version TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    skill_id TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    event_id TEXT PRIMARY KEY,
                    recommendation_id TEXT NOT NULL UNIQUE,
                    delivered_strategy_id TEXT NOT NULL,
                    delivery_status TEXT NOT NULL,
                    recovered INTEGER,
                    update_status TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    FOREIGN KEY(recommendation_id) REFERENCES decisions(recommendation_id)
                );
                CREATE TABLE IF NOT EXISTS policy_updates (
                    event_id TEXT PRIMARY KEY,
                    recommendation_id TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    reward REAL NOT NULL CHECK(reward >= 0 AND reward <= 1),
                    policy_version TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(decisions)")}
            if "skill_id" not in columns:  # ledger created by an earlier version
                db.execute("ALTER TABLE decisions ADD COLUMN skill_id TEXT NOT NULL DEFAULT ''")

    def record_decision(self, decision: StoredDecision) -> None:
        with self._lock, self._connect() as db:
            db.execute(
                """INSERT INTO decisions (recommendation_id, student_ref, strategy_id,
                   state_vector_json, state_hash, policy_version, created_at, skill_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    decision.recommendation_id,
                    decision.student_ref,
                    decision.strategy_id,
                    json.dumps(decision.state_vector, separators=(",", ":")),
                    decision.state_hash,
                    decision.policy_version,
                    datetime.now(UTC).isoformat(),
                    decision.skill_id,
                ),
            )

    def get_decision(self, recommendation_id: str) -> StoredDecision | None:
        with self._lock, self._connect() as db:
            row = db.execute(
                "SELECT * FROM decisions WHERE recommendation_id = ?", (recommendation_id,)
            ).fetchone()
        if row is None:
            return None
        return StoredDecision(
            recommendation_id=row["recommendation_id"],
            student_ref=row["student_ref"],
            strategy_id=row["strategy_id"],
            state_vector=json.loads(row["state_vector_json"]),
            state_hash=row["state_hash"],
            policy_version=row["policy_version"],
        )

    def begin_feedback(
        self,
        *,
        event_id: str,
        recommendation_id: str,
        delivered_strategy_id: str,
        delivery_status: str,
        recovered: bool | None,
        update_status: str,
    ) -> bool:
        """Insert once. Returns False for a repeated event or recommendation.

        A *censored* feedback (no observed recovery attempt) never blocks the later, real
        observation for the same recommendation: it is superseded by the first non-censored
        event. Any other repeat is a duplicate.
        """
        with self._lock, self._connect() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                if update_status != "censored":
                    superseded = db.execute(
                        "UPDATE feedback SET event_id=?, delivered_strategy_id=?, "
                        "delivery_status=?, recovered=?, update_status=?, received_at=? "
                        "WHERE recommendation_id=? AND update_status='censored' "
                        "AND NOT EXISTS (SELECT 1 FROM feedback WHERE event_id=?)",
                        (
                            event_id,
                            delivered_strategy_id,
                            delivery_status,
                            None if recovered is None else int(recovered),
                            update_status,
                            datetime.now(UTC).isoformat(),
                            recommendation_id,
                            event_id,
                        ),
                    )
                    if superseded.rowcount == 1:
                        db.execute("COMMIT")
                        return True
                db.execute(
                    """INSERT INTO feedback VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        event_id,
                        recommendation_id,
                        delivered_strategy_id,
                        delivery_status,
                        None if recovered is None else int(recovered),
                        update_status,
                        datetime.now(UTC).isoformat(),
                    ),
                )
                db.execute("COMMIT")
                return True
            except sqlite3.IntegrityError:
                db.execute("ROLLBACK")
                return False

    def finalize_update(
        self,
        event_id: str,
        recommendation_id: str,
        strategy_id: str,
        reward: float,
        policy_version: str,
    ) -> None:
        """Atomically mark the feedback as applied and record the policy update."""
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "UPDATE feedback SET update_status='updated' WHERE event_id=?", (event_id,)
                )
                db.execute(
                    "INSERT INTO policy_updates VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        event_id,
                        recommendation_id,
                        strategy_id,
                        reward,
                        policy_version,
                        datetime.now(UTC).isoformat(),
                    ),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def mark_feedback(self, event_id: str, update_status: str) -> None:
        with self._lock, self._connect() as db:
            db.execute(
                "UPDATE feedback SET update_status=? WHERE event_id=?", (update_status, event_id)
            )

    def record_update(
        self,
        event_id: str,
        recommendation_id: str,
        strategy_id: str,
        reward: float,
        policy_version: str,
    ) -> None:
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT INTO policy_updates VALUES (?, ?, ?, ?, ?, ?)",
                (
                    event_id,
                    recommendation_id,
                    strategy_id,
                    reward,
                    policy_version,
                    datetime.now(UTC).isoformat(),
                ),
            )

    def student_history(self, student_ref: str, skill_id: str) -> dict[str, float | int | None]:
        """Facts the ledger really knows about this student *before* a new decision.

        displayed: remediations whose delivery was reported; recovery_rate: mean of observed
        retry outcomes only (censored events are never counted as failures).
        """
        with self._lock, self._connect() as db:
            rows = db.execute(
                """SELECT d.skill_id AS skill_id, f.recovered AS recovered
                   FROM feedback f JOIN decisions d USING (recommendation_id)
                   WHERE d.student_ref = ? AND f.delivery_status = 'delivered'
                     AND f.update_status IN ('censored','pending','updated','frozen')""",
                (student_ref,),
            ).fetchall()
        observed = [r["recovered"] for r in rows if r["recovered"] is not None]
        return {
            "displayed": len(rows),
            "displayed_skill": sum(1 for r in rows if r["skill_id"] == skill_id),
            "recovery_rate": (sum(observed) / len(observed)) if observed else None,
        }

    def counts(self) -> dict[str, int]:
        with self._lock, self._connect() as db:
            return {
                table: int(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in ("decisions", "feedback", "policy_updates")
            } | {
                "pending_feedback": int(
                    db.execute(
                        "SELECT COUNT(*) FROM feedback WHERE update_status='pending'"
                    ).fetchone()[0]
                )
            }
