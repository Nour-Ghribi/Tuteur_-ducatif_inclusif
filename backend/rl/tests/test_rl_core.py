from __future__ import annotations

import concurrent.futures
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from backend.rl.policy_bridge import build_student_state
from backend.rl.schemas import LearnerFeatures
from backend.rl.store import DecisionStore, StoredDecision
from tuteur.adaptive.models import ACTION_IDS, StudentState
from tuteur.adaptive.policy import LinUCBPolicy


ROOT = Path(__file__).resolve().parents[3]


def state() -> StudentState:
    return StudentState(
        student_id="student",
        skill_id="skill",
        current_attempt_id="attempt",
        decision_time=datetime.now(UTC),
        prior_answer_count=3,
        recent_accuracy_5_including_current=0.25,
        skill_attempt_count_prior=2,
        skill_accuracy_prior=0.5,
        consecutive_failures_including_current=2,
        prior_displayed_remediation_count=0,
        prior_displayed_skill_remediation_count=0,
        student_cold_start=False,
        skill_cold_start=False,
    )


def test_checkpoint_loads_and_scores_all_actions() -> None:
    policy = LinUCBPolicy.load(ROOT / "models" / "linucb_demo_v1.json")
    diagnostics = policy.diagnostics(state())
    assert set(diagnostics) == {"estimated_recovery", "uncertainty", "scores"}
    assert all(len(values) == len(ACTION_IDS) for values in diagnostics.values())
    assert np.isfinite(np.asarray(list(diagnostics.values()))).all()


def test_online_update_changes_only_selected_arm_and_roundtrips(tmp_path: Path) -> None:
    policy = LinUCBPolicy.load(ROOT / "models" / "linucb_demo_v1.json")
    vector = state().to_vector()
    action = ACTION_IDS[2]
    before = policy.model.b.copy()
    policy.update(vector, action, 1.0)
    assert not np.array_equal(before[2], policy.model.b[2])
    assert np.array_equal(before[[0, 1, 3, 4]], policy.model.b[[0, 1, 3, 4]])
    path = policy.save(tmp_path / "online.json")
    restored = LinUCBPolicy.load(path)
    assert np.allclose(restored.model.a, policy.model.a)
    assert np.allclose(restored.model.b, policy.model.b)
    assert restored.recommend(state()).strategy_id == policy.recommend(state()).strategy_id


def test_true_consecutive_failures_stop_at_last_success() -> None:
    built = build_student_state(
        LearnerFeatures(recent_scores=[0.0, 0.0, 1.0, 0.0], last_outcome="incorrect"),
        "student",
        "topic",
    )
    assert built.consecutive_failures_including_current == 1


def test_missing_values_have_explicit_masks() -> None:
    built = build_student_state(
        LearnerFeatures(recent_scores=[0.0], last_outcome="incorrect"), "student", "topic"
    )
    vector = built.to_vector()
    assert vector.shape == (19,)
    assert vector[14:].tolist() == [1.0, 1.0, 1.0, 1.0, 1.0]


def test_feedback_is_idempotent_under_concurrency(tmp_path: Path) -> None:
    store = DecisionStore(tmp_path / "ledger.sqlite3")
    store.record_decision(
        StoredDecision("rec", "student", ACTION_IDS[0], [0.0] * 19, "hash", "v1")
    )

    def insert(_: int) -> bool:
        return store.begin_feedback(
            event_id="event",
            recommendation_id="rec",
            delivered_strategy_id=ACTION_IDS[0],
            delivery_status="delivered",
            recovered=True,
            update_status="updated",
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(insert, range(16)))
    assert sum(results) == 1
    assert store.counts()["feedback"] == 1


def test_missing_feedback_is_censorable_not_failure(tmp_path: Path) -> None:
    store = DecisionStore(tmp_path / "ledger.sqlite3")
    store.record_decision(
        StoredDecision("rec", "student", ACTION_IDS[0], [0.0] * 19, "hash", "v1")
    )
    assert store.begin_feedback(
        event_id="event",
        recommendation_id="rec",
        delivered_strategy_id=ACTION_IDS[0],
        delivery_status="interrupted",
        recovered=None,
        update_status="censored",
    )
    assert store.counts()["policy_updates"] == 0
