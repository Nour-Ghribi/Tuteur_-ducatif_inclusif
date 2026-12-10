"""Bridge from agentic answer events to the real A0-A4 LinUCB policy.

Only observed or persisted values are populated. Unknown features stay ``None`` and therefore
activate the checkpoint's missingness indicators. This adapter never trains online.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

from tuteur.adaptive.models import RemediationDecision, StudentState, stable_skill_id
from tuteur.adaptive.policy import LinUCBPolicy, RuleBasedPolicy


class AdaptiveRemediationAdapter:
    def __init__(self, db_path: Path, checkpoint_path: Path) -> None:
        self.db_path = db_path
        self.checkpoint_path = checkpoint_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._policy_error: str | None = None
        try:
            self._policy = LinUCBPolicy.load(checkpoint_path)
        except Exception as exc:
            self._policy = None
            self._policy_error = f"{type(exc).__name__}: {exc}"
        self._fallback = RuleBasedPolicy()
        self._init_db()

    @property
    def readiness(self) -> dict:
        return {
            "mode": "linucb" if self._policy else "rule_based_fallback",
            "checkpoint": str(self.checkpoint_path),
            "policy_version": (
                self._policy.metadata.get("policy_version") if self._policy else self._fallback.version
            ),
            "provenance": "simulation_trained" if self._policy else "rule_based_fallback",
            "fallback_error": self._policy_error,
            "online_training": False,
        }

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _init_db(self) -> None:
        with closing(self._connect()) as db, db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS agentic_attempts (
                  id TEXT PRIMARY KEY, student_ref TEXT NOT NULL, course_id TEXT NOT NULL,
                  skill_id TEXT NOT NULL, score REAL NOT NULL, correct INTEGER NOT NULL,
                  response_time_s REAL, observed_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_attempt_student
                  ON agentic_attempts(student_ref, observed_at);
                CREATE TABLE IF NOT EXISTS remediation_decisions (
                  id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL, student_ref TEXT NOT NULL,
                  skill_id TEXT NOT NULL, strategy_id TEXT NOT NULL, policy_version TEXT NOT NULL,
                  provenance TEXT NOT NULL, used_fallback INTEGER NOT NULL, state_hash TEXT NOT NULL,
                  created_at REAL NOT NULL
                );
                """
            )

    async def observe(
        self,
        *,
        student_ref: str,
        course_id: str,
        competence: str,
        score: float,
        correct: bool,
        response_time_s: float | None,
    ) -> RemediationDecision | None:
        return await asyncio.to_thread(
            self._observe,
            student_ref,
            course_id,
            competence,
            score,
            correct,
            response_time_s,
        )

    def _observe(
        self,
        student_ref: str,
        course_id: str,
        competence: str,
        score: float,
        correct: bool,
        response_time_s: float | None,
    ) -> RemediationDecision | None:
        now = time.time()
        skill_id = stable_skill_id(course_id, competence)
        with closing(self._connect()) as db, db:
            prior = db.execute(
                "SELECT * FROM agentic_attempts WHERE student_ref=? ORDER BY observed_at",
                (student_ref,),
            ).fetchall()
            skill_prior = [row for row in prior if row["skill_id"] == skill_id]
            attempt_id = uuid.uuid4().hex
            db.execute(
                "INSERT INTO agentic_attempts VALUES (?,?,?,?,?,?,?,?)",
                (attempt_id, student_ref, course_id, skill_id, score, int(correct), response_time_s, now),
            )
            if correct:
                return None

            scores = [float(row["score"]) for row in prior] + [score]
            recent = scores[-5:]
            failures = 1
            for row in reversed(prior):
                if row["correct"]:
                    break
                failures += 1
            trend = None
            if len(scores) >= 6:
                trend = sum(scores[-3:]) / 3 - sum(scores[-6:-3]) / 3
            decisions = db.execute(
                "SELECT skill_id FROM remediation_decisions WHERE student_ref=?",
                (student_ref,),
            ).fetchall()
            state = StudentState(
                student_id=student_ref,
                skill_id=skill_id,
                current_attempt_id=attempt_id,
                decision_time=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                prior_answer_count=len(prior),
                recent_accuracy_5_including_current=sum(recent) / len(recent),
                skill_attempt_count_prior=len(skill_prior),
                skill_accuracy_prior=(
                    sum(float(row["score"]) for row in skill_prior) / len(skill_prior)
                    if skill_prior
                    else None
                ),
                consecutive_failures_including_current=failures,
                recent_performance_trend_3v3=trend,
                current_response_time_s=response_time_s,
                time_since_previous_answer_s=(now - float(prior[-1]["observed_at"])) if prior else None,
                authored_question_difficulty=None,
                prior_displayed_remediation_count=len(decisions),
                prior_displayed_skill_remediation_count=sum(
                    row["skill_id"] == skill_id for row in decisions
                ),
                prior_observed_recovery_rate=None,
                student_cold_start=not prior,
                skill_cold_start=not skill_prior,
            )
            used_fallback = False
            try:
                decision = self._policy.recommend(state) if self._policy else self._fallback.recommend(state)
                used_fallback = self._policy is None
            except Exception:
                decision = self._fallback.recommend(state)
                used_fallback = True
            db.execute(
                "INSERT INTO remediation_decisions VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    uuid.uuid4().hex, attempt_id, student_ref, skill_id, decision.strategy_id,
                    decision.policy_version, decision.provenance, int(used_fallback),
                    decision.state_hash, now,
                ),
            )
            return decision
