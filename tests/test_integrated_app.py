from fastapi.testclient import TestClient
from tutor_agentic.config import DevIdentity, Settings

from app.main import create_app

TOKEN = "student-test-token-1234567890"


def _client() -> TestClient:
    settings = Settings(
        environment="test",
        allow_mocks=True,
        genai_backend="mock",
        dev_auth_tokens={
            TOKEN: DevIdentity(subject_ref="student-test", role="student")
        },
    )
    return TestClient(create_app(settings))


def test_health_readiness_and_metrics_contracts():
    with _client() as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["mode"] == "demo"

        readiness = client.get("/ready")
        assert readiness.status_code == 200
        assert readiness.json()["using_mocks"] is True
        adaptive = readiness.json()["dependencies"]["adaptive"]
        assert adaptive["mode"] == "mock"
        assert adaptive["learning_records"] == "mock"

        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        assert "http_requests_total" in metrics.text


def test_agentic_router_is_mounted_and_authenticated():
    with _client() as client:
        anonymous = client.get("/api/v1/tutor/progress")
        assert anonymous.status_code == 401

        response = client.get(
            "/api/v1/tutor/progress", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        assert response.status_code == 200
        assert response.json()["workflow"] == "progress"
