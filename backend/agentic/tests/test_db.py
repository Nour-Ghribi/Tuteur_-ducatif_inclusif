"""Database layer: migrations match the models, and the durable stores behave like the in-memory
ones they replace."""

from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from tutor_agentic.db import Base, Database
from tutor_agentic.db.stores import SqlIssuedActivityStore, SqlProfileStore, SqlStudentHistory
from tutor_agentic.history import Attempt, InMemoryStudentHistory
from tutor_agentic.profiles.models import StudentProfile
from tutor_agentic.schemas.common import ActivityType, Difficulty
from tutor_agentic.state import RecommendationOutcome


def migrated() -> Database:
    db = Database("sqlite://")
    db.migrate()
    return db


def test_the_migrations_create_exactly_the_models():
    db = migrated()
    with db.engine.connect() as connection:
        diff = compare_metadata(
            MigrationContext.configure(connection, opts={"compare_type": True}), Base.metadata
        )
    assert diff == [], (
        "models changed without a migration: python -m tutor_agentic.db revision -m ..."
    )


def test_migrating_twice_is_harmless():
    db = migrated()
    db.migrate()


def test_sql_history_matches_the_in_memory_history():
    sql, memory = SqlStudentHistory(migrated()), InMemoryStudentHistory()
    attempts = [
        Attempt(topic="t1", competence="c1", correct=False, score=0.0, observed_errors=["e1"]),
        Attempt(topic="t1", competence="c1", correct=True, score=1.0, time_spent_s=12),
        Attempt(topic="t2", competence="c2", correct=False, score=0.5, time_spent_s=30),
    ]
    for attempt in attempts:
        sql.record("s1", attempt)
        memory.record("s1", attempt)
    for topic, competence in [(None, None), ("t1", "c1"), ("t2", None)]:
        got = sql.snapshot("s1", topic=topic, competence=competence)
        want = memory.snapshot("s1", topic=topic, competence=competence)
        # SQLite stores timestamps at microsecond precision: compare that field approximately.
        assert abs(got.last_attempt_at - want.last_attempt_at) < 1e-3
        assert got.model_copy(update={"last_attempt_at": None}) == want.model_copy(
            update={"last_attempt_at": None}
        )
    assert sql.wrong_on_competence("s1", "c1") == memory.wrong_on_competence("s1", "c1") == 1
    assert sql.snapshot("someone-else", topic=None, competence=None).attempts_total == 0


def test_sql_issued_items_are_per_owner_and_expire():
    store = SqlIssuedActivityStore(migrated(), ttl_s=3600)
    rec = RecommendationOutcome(
        recommendation_id="r1",
        activity_type=next(iter(ActivityType)),
        difficulty=next(iter(Difficulty)),
        topic="t",
        proposed_strategy_id="A1_simplified_explanation",
        delivered_strategy_id="A1_simplified_explanation",
        policy_type="linucb",
        policy_provenance="simulation_trained",
        state_hash="test-state",
    )
    store.put_recommendation("s1", rec)
    assert store.get_recommendation("r1", "s1") == rec
    assert store.get_recommendation("r1", "s2") is None

    expired = SqlIssuedActivityStore(migrated(), ttl_s=-1)
    expired.put_recommendation("s1", rec)
    assert expired.get_recommendation("r1", "s1") is None


def test_sql_profiles_round_trip():
    store = SqlProfileStore(migrated())
    profile = StudentProfile(subject_ref="s1", language_preference="ar")
    store.save(profile)
    assert store.get("s1") == profile
    store.delete("s1")
    assert store.get("s1") is None
