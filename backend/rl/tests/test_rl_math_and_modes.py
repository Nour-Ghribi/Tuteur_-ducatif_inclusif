"""LinUCB mathematics against an independent reference + service modes (frozen/online)."""

from __future__ import annotations

import hashlib
import importlib
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from tuteur.adaptive.models import ACTION_IDS, FEATURE_NAMES_19D
from tuteur.adaptive.policy import DisjointLinUCB, LinUCBPolicy

ROOT = Path(__file__).resolve().parents[3]
BASE_CHECKPOINT = ROOT / "models" / "linucb_demo_v1.json"
ACTIVITIES = [
    {"activity_type": "explanation", "difficulty": "easy", "topic": "photosynthese"},
    {"activity_type": "quiz", "difficulty": "medium", "topic": "photosynthese"},
]
FEATURES = {
    "recent_scores": [1.0, 0.0, 0.0],
    "last_outcome": "incorrect",
    "prior_answer_count": 2,
    "skill_attempt_count_prior": 2,
    "skill_accuracy_prior": 0.5,
    "consecutive_failures": 2,
}


# --------------------------------------------------------------------------- mathematics
def reference_scores(model: DisjointLinUCB, x19: np.ndarray, explore: bool) -> np.ndarray:
    """Textbook disjoint LinUCB, computed with linear solves from the raw A and b."""
    x = np.concatenate([x19, [1.0]])
    out = []
    for a in range(len(ACTION_IDS)):
        theta = np.linalg.solve(model.a[a], model.b[a])
        width = np.sqrt(x @ np.linalg.solve(model.a[a], x))
        out.append(theta @ x + (model.exploration * width if explore else 0.0) - model.action_costs[a])
    return np.asarray(out)


def trained_model(n: int = 400, refresh: int = 50) -> tuple[DisjointLinUCB, np.random.Generator]:
    rng = np.random.default_rng(7)
    model = DisjointLinUCB(1.0, 0.8, (0.0, 0.02, 0.05, 0.03, 0.08), refresh_interval=refresh)
    for _ in range(n):
        x = rng.normal(size=19)
        model.update(x, int(rng.integers(0, 5)), float(rng.random() < 0.5))
    return model, rng


def test_initial_state_matches_specification() -> None:
    model = DisjointLinUCB(2.0, 1.0, (0.0,) * 5)
    assert model.a.shape == (5, 20, 20) and model.b.shape == (5, 20)
    assert np.allclose(model.a, 2.0 * np.eye(20)) and not model.b.any()


def test_scores_match_independent_reference_after_many_updates() -> None:
    model, rng = trained_model()
    for _ in range(20):
        x = rng.normal(size=19)
        for explore in (True, False):
            assert np.allclose(model.scores(x, explore), reference_scores(model, x, explore), atol=1e-8)


def test_update_touches_only_chosen_action_with_exact_rank_one_formula() -> None:
    model = DisjointLinUCB(1.0, 1.0, (0.0,) * 5)
    x = np.arange(19, dtype=float) / 19
    before_a, before_b = model.a.copy(), model.b.copy()
    model.update(x, 3, 1.0)
    xi = np.concatenate([x, [1.0]])
    assert np.allclose(model.a[3], before_a[3] + np.outer(xi, xi))
    assert np.allclose(model.b[3], before_b[3] + 1.0 * xi)
    for other in (0, 1, 2, 4):
        assert np.array_equal(model.a[other], before_a[other])
        assert np.array_equal(model.b[other], before_b[other])


def test_cost_is_subtracted_exactly_once() -> None:
    free = DisjointLinUCB(1.0, 0.5, (0.0,) * 5)
    costly = DisjointLinUCB(1.0, 0.5, (0.0, 0.0, 0.0, 0.0, 0.25))
    x = np.ones(19)
    assert np.allclose(free.scores(x) - costly.scores(x), [0, 0, 0, 0, 0.25])


def test_sherman_morrison_inverse_stays_accurate() -> None:
    model, _ = trained_model(n=1500, refresh=100)
    for a in range(5):
        assert np.allclose(model.a_inv[a] @ model.a[a], np.eye(20), atol=1e-8)


def test_selection_is_deterministic_and_rejects_bad_input() -> None:
    policy = LinUCBPolicy.load(BASE_CHECKPOINT)
    vector = np.linspace(0, 1, 19)
    assert policy.model.select(vector) == policy.model.select(vector)
    with pytest.raises(ValueError):
        policy.scaler.transform(np.zeros(18))
    with pytest.raises(ValueError):
        policy.scaler.transform(np.full(19, np.nan))
    with pytest.raises(ValueError):
        policy.model.update(np.zeros(19), 0, 1.5)  # reward outside [0, 1]


def test_checkpoint_contract_and_integrity(tmp_path: Path) -> None:
    policy = LinUCBPolicy.load(BASE_CHECKPOINT)
    assert tuple(policy.metadata["feature_names"]) == FEATURE_NAMES_19D
    assert tuple(policy.metadata["action_ids"]) == ACTION_IDS
    assert policy.metadata["provenance"] == "simulation_trained"
    tampered = tmp_path / "tampered.json"
    tampered.write_text(BASE_CHECKPOINT.read_text(encoding="utf-8").replace("1.0", "1.5", 1))
    with pytest.raises(ValueError):
        LinUCBPolicy.load(tampered)


# --------------------------------------------------------------------------- service modes
def load_service(monkeypatch, tmp_path: Path, mode: str | None, **env: str):
    stale = {
        id(c): c
        for name, c in list(REGISTRY._names_to_collectors.items())  # noqa: SLF001
        if name.startswith("rl_")
    }
    for collector in stale.values():
        REGISTRY.unregister(collector)
    for key in ("RL_LEARNING_MODE", "RL_ALLOW_RULE_FALLBACK", "RL_ONLINE_CHECKPOINT_PATH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RL_STATE_DB_PATH", str(tmp_path / "ledger.sqlite3"))
    monkeypatch.setenv("RL_POLICY_CHECKPOINT", str(env.pop("checkpoint", BASE_CHECKPOINT)))
    if mode:
        monkeypatch.setenv("RL_LEARNING_MODE", mode)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    sys.modules.pop("backend.rl.main", None)
    module = importlib.import_module("backend.rl.main")
    return module, TestClient(module.app)


def recommend(client: TestClient, student: str = "s1") -> dict:
    response = client.post(
        "/v1/recommend",
        json={
            "student_ref": student,
            "course_id": "c1",
            "topic": "photosynthese",
            "features": FEATURES,
            "available_activities": ACTIVITIES,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def outcome(decision: dict, event: str, recovered: bool | None = True, **extra) -> dict:
    return {
        "event_id": event,
        "recommendation_id": decision["recommendation_id"],
        "student_ref": "s1",
        "completed": True,
        "score": 1.0,
        "delivered_strategy_id": decision["delivered_strategy_id"],
        "recovered": recovered,
        "delivery_status": "delivered",
        **extra,
    }


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_default_mode_is_frozen_and_never_modifies_the_policy(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, None)
    ready = client.get("/ready").json()
    assert ready["learning_mode"] == "frozen_inference"
    assert ready["online_learning_enabled"] is False
    assert ready["policy_mode"] == "linucb" and ready["checkpoint_error"] is None
    assert ready["policy_version"] == "linucb-19d-synthetic-v1"
    before = digest(BASE_CHECKPOINT)
    counts = module._policy.model.counts.copy()  # noqa: SLF001
    decision = recommend(client)
    reply = client.post("/v1/outcomes", json=outcome(decision, "e1"))
    assert reply.json()["update_status"] == "frozen"
    assert np.array_equal(module._policy.model.counts, counts)  # noqa: SLF001
    assert digest(BASE_CHECKPOINT) == before
    assert not (tmp_path / "linucb_online.json").exists()
    assert client.get("/ready").json()["ledger"]["policy_updates"] == 0


def test_decision_is_the_loaded_checkpoints_argmax(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "frozen_inference")
    decision = recommend(client)
    scores = decision["action_scores"]
    assert max(scores, key=scores.get) == decision["delivered_strategy_id"]
    assert decision["policy_type"] == "linucb"
    assert decision["policy_provenance"] == "simulation_trained"
    assert decision["proposed_strategy_id"] == decision["delivered_strategy_id"]
    assert set(scores) == set(ACTION_IDS)


def test_missing_checkpoint_is_an_explicit_error_not_a_silent_fallback(monkeypatch, tmp_path) -> None:
    _, client = load_service(monkeypatch, tmp_path, None, checkpoint=str(tmp_path / "absent.json"))
    ready = client.get("/ready").json()
    assert ready["status"] == "degraded" and ready["checkpoint_error"]
    response = client.post(
        "/v1/recommend",
        json={
            "student_ref": "s1",
            "course_id": "c1",
            "topic": "t",
            "features": FEATURES,
            "available_activities": ACTIVITIES,
        },
    )
    assert response.status_code == 503


def test_explicit_fallback_is_labelled_as_rule_based(monkeypatch, tmp_path) -> None:
    _, client = load_service(
        monkeypatch,
        tmp_path,
        None,
        checkpoint=str(tmp_path / "absent.json"),
        RL_ALLOW_RULE_FALLBACK="true",
    )
    decision = recommend(client)
    assert decision["policy_type"] == "rule_based_fallback"
    assert decision["policy_provenance"] == "rule_based_fallback"
    assert decision["fallback_reason"]


def test_online_update_hits_only_delivered_arm_and_never_touches_base(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "experimental_online")
    online = tmp_path / "linucb_online.json"
    base_digest = digest(BASE_CHECKPOINT)
    decision = recommend(client)
    index = ACTION_IDS.index(decision["delivered_strategy_id"])
    before = module._policy.model.b.copy()  # noqa: SLF001
    reply = client.post("/v1/outcomes", json=outcome(decision, "e1", recovered=True)).json()
    assert reply["update_status"] == "updated"
    assert "+online.1" in reply["policy_version"]
    after = module._policy.model.b  # noqa: SLF001
    assert not np.array_equal(before[index], after[index])
    others = [i for i in range(5) if i != index]
    assert np.array_equal(before[others], after[others])
    assert digest(BASE_CHECKPOINT) == base_digest  # versioned base checkpoint untouched
    assert online.exists()
    assert client.get("/ready").json()["ledger"]["policy_updates"] == 1
    # Failure of the retry (r = 0) is a real, valid observation.
    second = recommend(client)
    reply = client.post("/v1/outcomes", json=outcome(second, "e2", recovered=False)).json()
    assert reply["update_status"] == "updated"


def test_online_state_survives_restart(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "experimental_online")
    decision = recommend(client)
    client.post("/v1/outcomes", json=outcome(decision, "e1"))
    counts = module._policy.model.counts.copy()  # noqa: SLF001
    version = module._policy.metadata["policy_version"]  # noqa: SLF001
    module2, client2 = load_service(monkeypatch, tmp_path, "experimental_online")
    assert np.array_equal(module2._policy.model.counts, counts)  # noqa: SLF001
    assert module2._policy.metadata["policy_version"] == version  # noqa: SLF001
    # the ledger also survived: replaying the event is a duplicate, not a second update
    replay = client2.post("/v1/outcomes", json=outcome(decision, "e1")).json()
    assert replay["update_status"] == "duplicate"
    assert np.array_equal(module2._policy.model.counts, counts)  # noqa: SLF001


def test_second_event_for_same_recommendation_cannot_update_twice(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "experimental_online")
    decision = recommend(client)
    assert client.post("/v1/outcomes", json=outcome(decision, "e1")).json()["update_status"] == "updated"
    again = client.post("/v1/outcomes", json=outcome(decision, "e2")).json()
    assert again["update_status"] == "duplicate"
    assert module._policy.model.counts.sum() == int(LinUCBPolicy.load(BASE_CHECKPOINT).model.counts.sum()) + 1  # noqa: SLF001


def test_missing_or_undelivered_reward_is_censored_and_never_a_failure(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "experimental_online")
    counts = module._policy.model.counts.copy()  # noqa: SLF001
    first = recommend(client)
    no_answer = client.post("/v1/outcomes", json=outcome(first, "e1", recovered=None)).json()
    assert no_answer["update_status"] == "censored"
    second = recommend(client)
    undelivered = client.post(
        "/v1/outcomes", json=outcome(second, "e2", recovered=False, delivery_status="not_delivered")
    ).json()
    assert undelivered["update_status"] == "censored"
    assert np.array_equal(module._policy.model.counts, counts)  # noqa: SLF001
    assert client.get("/ready").json()["ledger"]["policy_updates"] == 0


def test_censored_feedback_does_not_block_the_later_real_observation(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "experimental_online")
    decision = recommend(client)
    assert client.post("/v1/outcomes", json=outcome(decision, "button", recovered=None)).json()[
        "update_status"
    ] == "censored"
    real = client.post("/v1/outcomes", json=outcome(decision, "recovery-q1", recovered=True)).json()
    assert real["update_status"] == "updated"
    assert client.get("/ready").json()["ledger"]["policy_updates"] == 1


def test_strategy_mismatch_unknown_and_foreign_student_are_rejected(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "experimental_online")
    counts = module._policy.model.counts.copy()  # noqa: SLF001
    decision = recommend(client)
    other = next(a for a in ACTION_IDS if a != decision["delivered_strategy_id"])
    assert client.post(
        "/v1/outcomes", json=outcome(decision, "e1", delivered_strategy_id=other)
    ).status_code == 409
    assert client.post(
        "/v1/outcomes", json=outcome(decision, "e2", student_ref="intruder")
    ).status_code == 404
    unknown = outcome(decision, "e3", recommendation_id="rec-unknown")
    assert client.post("/v1/outcomes", json=unknown).status_code == 404
    assert np.array_equal(module._policy.model.counts, counts)  # noqa: SLF001


def test_failed_checkpoint_write_leaves_policy_unchanged(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "experimental_online")
    decision = recommend(client)
    counts = module._policy.model.counts.copy()  # noqa: SLF001

    def boom(self, path):
        raise OSError("disk full")

    monkeypatch.setattr(LinUCBPolicy, "save", boom)
    reply = client.post("/v1/outcomes", json=outcome(decision, "e1"))
    assert reply.status_code == 503
    assert np.array_equal(module._policy.model.counts, counts)  # noqa: SLF001
    assert client.get("/ready").json()["ledger"]["policy_updates"] == 0


def test_metrics_expose_policy_strategy_and_updates(monkeypatch, tmp_path) -> None:
    _, client = load_service(monkeypatch, tmp_path, "experimental_online")
    decision = recommend(client)
    client.post("/v1/outcomes", json=outcome(decision, "e1"))
    text = client.get("/metrics").text
    for name in (
        "rl_active_policy_info",
        "rl_strategy_total",
        "rl_policy_updates_total",
        "rl_recommendations_total",
        "rl_outcomes_total",
    ):
        assert name in text


def test_bundled_checkpoint_is_copied_into_the_container_image() -> None:
    dockerfile = (ROOT / "backend" / "rl" / "Dockerfile").read_text(encoding="utf-8")
    # Docker itself is not executed in this suite; the build recipe is checked statically.
    assert "COPY models/ /app/models/" in dockerfile


def test_service_responses_validate_against_the_agentic_contract(monkeypatch, tmp_path) -> None:
    """The real RL service output must parse with the agentic layer's strict models."""
    contracts = pytest.importorskip("tutor_agentic.integrations.contracts")
    _, client = load_service(monkeypatch, tmp_path, "experimental_online")
    decision = recommend(client)
    parsed = contracts.RecommendationServiceResponse.model_validate(decision)
    assert parsed.delivered_strategy_id == decision["delivered_strategy_id"]
    report = contracts.OutcomeReport(
        event_id="recovery-q1",
        recommendation_id=decision["recommendation_id"],
        student_ref="s1",
        completed=True,
        score=1.0,
        delivered_strategy_id=parsed.delivered_strategy_id,
        recovered=True,
    )
    ack = client.post("/v1/outcomes", json=report.model_dump(mode="json"))
    assert ack.status_code == 200
    assert contracts.OutcomeAckResponse.model_validate(ack.json()).update_status == "updated"


def test_frozen_mode_is_greedy_and_online_mode_explores(monkeypatch, tmp_path) -> None:
    module, client = load_service(monkeypatch, tmp_path, "frozen_inference")
    scores = recommend(client)["action_scores"]
    policy = module._policy  # noqa: SLF001
    from backend.rl.policy_bridge import build_student_state
    from backend.rl.schemas import LearnerFeatures

    state = build_student_state(LearnerFeatures(**FEATURES), "s1", "photosynthese")
    greedy = policy.diagnostics(state, explore=False)["scores"]
    assert np.allclose(list(scores.values()), greedy)
    assert policy.recommend(state, explore=False).assignment_mechanism == "linucb_greedy"
    _, online = load_service(monkeypatch, tmp_path / "o", "experimental_online")
    explored = recommend(online)["action_scores"]
    assert not np.allclose(list(explored.values()), greedy)


def test_history_features_come_from_the_ledger_without_inventing_data(monkeypatch, tmp_path) -> None:
    from backend.rl.policy_bridge import build_student_state
    from backend.rl.schemas import LearnerFeatures

    module, client = load_service(monkeypatch, tmp_path, "frozen_inference")
    store = module._store  # noqa: SLF001
    first = recommend(client)
    # nothing displayed yet: counts are 0 and the recovery rate is missing (masked)
    empty = store.student_history("s1", "any")
    assert empty == {"displayed": 0, "displayed_skill": 0, "recovery_rate": None}
    delivered = outcome(first, "delivered-1", recovered=None, completed=False)
    assert client.post("/v1/outcomes", json=delivered).json()["update_status"] == "censored"
    assert store.student_history("s1", "x")["displayed"] == 1
    assert store.student_history("s1", "x")["recovery_rate"] is None  # unobserved != failure
    real = client.post("/v1/outcomes", json=outcome(first, "recovery-1", recovered=True)).json()
    assert real["update_status"] == "frozen"
    stats = store.student_history("s1", "x")
    assert stats["displayed"] == 1 and stats["recovery_rate"] == 1.0
    assert store.student_history("other", "x")["displayed"] == 0  # per student
    state = build_student_state(LearnerFeatures(recent_scores=[0.0]), "s1", "t", history=stats)
    assert state.prior_displayed_remediation_count == 1
    assert state.prior_observed_recovery_rate == 1.0
    assert state.to_vector()[18] == 0.0  # recovery-rate mask: now observed


@pytest.mark.parametrize("empty", ["", "   "])
def test_empty_checkpoint_variable_means_default_checkpoint(monkeypatch, tmp_path, empty) -> None:
    """Regression: compose passes RL_POLICY_CHECKPOINT="" when unset; that must not disable LinUCB."""
    _, client = load_service(monkeypatch, tmp_path, None, checkpoint=empty)
    ready = client.get("/ready").json()
    assert ready["policy_mode"] == "linucb" and ready["status"] == "ok"
    assert ready["checkpoint_error"] is None
    assert recommend(client)["policy_type"] == "linucb"


def test_explicitly_invalid_checkpoint_still_fails_loudly(monkeypatch, tmp_path) -> None:
    _, client = load_service(monkeypatch, tmp_path, None, checkpoint=str(tmp_path / "nope.json"))
    ready = client.get("/ready").json()
    assert ready["status"] == "degraded" and ready["checkpoint_error"]
    response = client.post(
        "/v1/recommend",
        json={
            "student_ref": "s1",
            "course_id": "c1",
            "topic": "t",
            "features": FEATURES,
            "available_activities": ACTIVITIES,
        },
    )
    assert response.status_code == 503
