from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from tuteur.adaptive.policy import LinUCBPolicy


ROOT = Path(__file__).resolve().parents[3]


def test_online_api_updates_once_and_persists(monkeypatch, tmp_path: Path) -> None:
    checkpoint = tmp_path / "online.json"
    shutil.copy2(ROOT / "models" / "linucb_demo_v1.json", checkpoint)
    monkeypatch.setenv("RL_POLICY_CHECKPOINT", str(checkpoint))
    monkeypatch.setenv("RL_ONLINE_CHECKPOINT_PATH", str(checkpoint))
    monkeypatch.setenv("RL_STATE_DB_PATH", str(tmp_path / "ledger.sqlite3"))
    monkeypatch.setenv("RL_LEARNING_MODE", "experimental_online")
    monkeypatch.setenv("RL_ALLOW_RULE_FALLBACK", "false")

    from backend.rl.main import app

    client = TestClient(app)
    ready = client.get("/ready").json()
    assert ready["policy_mode"] == "linucb"
    assert ready["online_learning_enabled"] is True

    recommendation = client.post(
        "/v1/recommend",
        json={
            "student_ref": "student-1",
            "course_id": "course-1",
            "topic": "photosynthese",
            "features": {
                "recent_scores": [1.0, 0.0, 0.0],
                "last_outcome": "incorrect",
                "prior_answer_count": 2,
                "skill_attempt_count_prior": 2,
                "skill_accuracy_prior": 0.5,
                "consecutive_failures": 2,
            },
            "available_activities": [
                {"activity_type": "explanation", "difficulty": "easy", "topic": "photosynthese"},
                {"activity_type": "exercise", "difficulty": "easy", "topic": "photosynthese"},
                {"activity_type": "quiz", "difficulty": "medium", "topic": "photosynthese"},
                {"activity_type": "revision", "difficulty": "hard", "topic": "photosynthese"},
            ],
        },
    )
    assert recommendation.status_code == 200, recommendation.text
    decision = recommendation.json()
    assert decision["policy_type"] == "linucb"
    before = LinUCBPolicy.load(checkpoint).model.counts.sum()
    payload = {
        "event_id": "event-1",
        "recommendation_id": decision["recommendation_id"],
        "student_ref": "student-1",
        "completed": True,
        "score": 1.0,
        "delivered_strategy_id": decision["delivered_strategy_id"],
        "recovered": True,
        "delivery_status": "delivered",
    }
    first = client.post("/v1/outcomes", json=payload)
    assert first.status_code == 200
    assert first.json()["update_status"] == "updated"
    assert LinUCBPolicy.load(checkpoint).model.counts.sum() == before + 1

    duplicate = client.post("/v1/outcomes", json=payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["update_status"] == "duplicate"
    assert LinUCBPolicy.load(checkpoint).model.counts.sum() == before + 1
