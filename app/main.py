"""Canonical FastAPI application for the tutor and its operational endpoints."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from tutor_agentic.api import mount_tutor_api
from tutor_agentic.config import Settings, get_settings
from tutor_agentic.service import TutorService
from tutor_agentic.telemetry import Telemetry

from app.artifact_registry import get_validated_artifacts
from app.metrics import PrometheusTelemetrySink, observe_request, prometheus_metrics
from app.mock_services import choose_mock_activity, correct_mock_answer, generate_mock_quiz
from app.schemas import NextActivityRequest, QuizRequest, StudentAnswerRequest
from app.telemetry import configure_opentelemetry

APP_NAME = os.getenv("APP_NAME", "Tuteur éducatif inclusif API")


def _dependency_report(settings: Settings, service: TutorService) -> dict[str, Any]:
    service_status = service.readiness()
    modes = service_status["adapters"]
    chroma_path = Path(os.getenv("CHROMA_DIR", "data/chroma"))
    sqlite_path = Path(
        os.getenv("TUTOR_ADAPTIVE_DB_PATH", os.getenv("ADAPTIVE_DB_PATH", "data/adaptive_tutor.sqlite3"))
    )
    return {
        "adapters": modes,
        "chroma": {
            "configured": settings.genai_backend == "tuteur",
            "path": str(chroma_path),
            "persistent": True,
            "available": chroma_path.exists() if settings.genai_backend == "tuteur" else None,
        },
        "sqlite": {"path": str(sqlite_path), "persistent": True},
        "adaptive": {
            "mode": modes.get("recommendation", "disabled"),
            "learning_records": modes.get("learning_records", "disabled"),
            "ledger_path": str(settings.ledger_db_path) if settings.ledger_db_path else None,
        },
        "database": {
            "configured": bool(settings.effective_database_url),
            "url_scheme": (
                settings.effective_database_url.split(":", 1)[0]
                if settings.effective_database_url
                else None
            ),
        },
        "llm": {
            "mode": "local-or-explicit-external" if settings.genai_backend == "tuteur" else "mock",
            "base_url": os.getenv("LLM_BASE_URL", "") if settings.genai_backend == "tuteur" else None,
            "model": os.getenv("LLM_MODEL", "") if settings.genai_backend == "tuteur" else None,
        },
    }


def create_app(settings: Settings | None = None, tutor: Any = None) -> FastAPI:
    settings = settings or get_settings()
    service = TutorService.from_settings(
        settings, telemetry=Telemetry(PrometheusTelemetrySink()), tutor=tutor
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await service.aclose()

    app = FastAPI(
        title=APP_NAME,
        version="0.2.0",
        description="Local-first inclusive tutor with explicit real and demo modes.",
        lifespan=lifespan,
    )
    app.state.tutor_service = service
    app.middleware("http")(observe_request)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    mount_tutor_api(app, service, settings, prefix="/api/v1")

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": APP_NAME,
            "environment": settings.environment,
            "mode": "real" if settings.genai_backend == "tuteur" else "demo",
        }

    @app.get("/ready", tags=["system"])
    async def ready(response: Response) -> dict[str, Any]:
        report = _dependency_report(settings, service)
        if settings.genai_backend == "tuteur":
            base_url = os.getenv("LLM_BASE_URL", "").rstrip("/")
            try:
                async with httpx.AsyncClient(timeout=2.0) as client:
                    probe = await client.get(f"{base_url}/models")
                report["llm"]["available"] = probe.is_success
                report["llm"]["status_code"] = probe.status_code
            except httpx.HTTPError as exc:
                report["llm"]["available"] = False
                report["llm"]["error"] = type(exc).__name__
        using_mocks = any(mode == "mock" for mode in report["adapters"].values())
        dependency_down = report["llm"].get("available") is False
        ready_status = (
            "not_ready"
            if dependency_down
            else "degraded"
            if using_mocks and settings.genai_backend == "tuteur"
            else "ready"
        )
        if ready_status == "not_ready":
            response.status_code = 503
        return {"status": ready_status, "using_mocks": using_mocks, "dependencies": report}

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return prometheus_metrics()

    @app.get("/artifacts/validated", tags=["mlops"])
    async def validated_artifacts() -> dict[str, Any]:
        return get_validated_artifacts()

    # Backward-compatible deterministic endpoints are isolated and explicitly labelled demo.
    @app.post("/api/v1/demo/generate-quiz", tags=["demo"])
    async def demo_quiz(request: QuizRequest):
        return generate_mock_quiz(request)

    @app.post("/api/v1/demo/student-answer", tags=["demo"])
    async def demo_answer(request: StudentAnswerRequest):
        return correct_mock_answer(request)

    @app.post("/api/v1/demo/next-activity", tags=["demo"])
    async def demo_next(request: NextActivityRequest):
        return choose_mock_activity(request)

    configure_opentelemetry(app)
    return app


app = create_app()
