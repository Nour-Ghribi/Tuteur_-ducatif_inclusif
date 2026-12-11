"""Tests d'intégration légers des endpoints FastAPI."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert {"service", "environment"} <= response.json().keys()


def test_swagger_ui_is_available() -> None:
    response = client.get("/docs")

    assert response.status_code == 200
    assert "swagger-ui" in response.text.lower()


def test_prometheus_metrics_are_available() -> None:
    client.get("/health")
    response = client.get("/metrics")

    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    assert "http_requests_total" in response.text
    assert "http_request_duration_seconds_bucket" in response.text
    assert 'endpoint="/health"' in response.text


def test_validated_artifacts_is_non_blocking_without_batch_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("VALIDATION_MANIFEST_PATH", str(tmp_path / "missing.json"))
    response = client.get("/artifacts/validated")

    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"
    # No batch run means provenance is unknown, not falsely labelled as a simulation.
    assert response.json()["is_simulated"] is None


# The simulated endpoints (/generate-quiz, /student-answer, /next-activity) were replaced on
# 2026-11-26 by the tutor API mounted under /api/v1 (agentic layer, tested in backend/agentic).
# These tests only check that it is mounted in this app, behind authentication, with strict inputs.

FETCH = {"X-Requested-With": "fetch"}


def test_tutor_api_is_mounted_and_needs_a_session() -> None:
    assert client.get("/api/v1/auth/me").status_code == 401
    response = client.post(
        "/api/v1/tutor/experiences",
        json={"message": "Explique", "course_id": "demo-bio-101"},
        headers=FETCH,
    )
    assert response.status_code == 401


def test_unknown_fields_are_rejected() -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "eleve@example.org",
            "password": "une phrase facile a retenir",
            "display_name": "eleve",
            "role": "student",
            "unexpected": True,
        },
        headers=FETCH,
    )
    assert response.status_code == 422
