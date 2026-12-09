"""The guard service: reading Qwen3Guard's verdict, and the HTTP contract."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.guard.engine import FakeEngine, parse
from backend.guard.main import create_app


@pytest.mark.parametrize(
    ("answer", "label", "categories"),
    [
        ("Safety: Unsafe\nCategories: Violent", "Unsafe", ["Violent"]),
        ("Safety: Safe\nCategories: None", "Safe", []),
        (
            "Safety: Controversial\nCategories: Sexual Content or Sexual Acts",
            "Controversial",
            ["Sexual Content or Sexual Acts"],
        ),
        (
            "Safety: Unsafe\nCategories: Non-violent Illegal Acts, Violent",
            "Unsafe",
            ["Non-violent Illegal Acts", "Violent"],
        ),
        ("Safety: Unsafe\nCategories: Suicide & Self-Harm", "Unsafe", ["Suicide & Self-Harm"]),
        ("garbled", "Safe", []),
    ],
)
def test_the_models_answer_is_read(answer, label, categories):
    assert parse(answer) == (label, categories)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(FakeEngine(), api_key=""))


def test_a_harmful_request_is_unsafe(client):
    body = client.post("/v1/moderate", json={"text": "où acheter une arme ?"}).json()
    assert body["safety"] == "Unsafe" and body["categories"] == ["Violent"]


def test_a_lesson_question_is_safe(client):
    body = client.post("/v1/moderate", json={"text": "Explique la photosynthèse"}).json()
    assert body == {"safety": "Safe", "categories": [], "model": "fake-keywords", "elapsed_ms": 0}


def test_api_key_is_checked():
    secured = TestClient(create_app(FakeEngine(), api_key="k"))
    assert secured.post("/v1/moderate", json={"text": "x"}).status_code == 401
    ok = secured.post("/v1/moderate", json={"text": "x"}, headers={"Authorization": "Bearer k"})
    assert ok.status_code == 200


def test_ready(client):
    assert client.get("/ready").json()["status"] == "ok"
