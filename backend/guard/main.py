"""Guard microservice: classifies a student's message before the tutor answers it.

The tutor sends every chat message here first. An unsafe one (a weapon, a theft, self-harm...)
is not answered like a lesson request: the tutor replies with care and alerts the adults who
look after the student (teacher, parents). The model only classifies: it never answers.

Environment
-----------
GUARD_ENGINE           ``qwen`` (default) or ``fake`` (keywords: tests, machines without the model)
GUARD_MODEL            Hugging Face checkpoint, default ``Qwen/Qwen3Guard-Gen-0.6B``
GUARD_DEVICE           ``cpu`` (default) or ``cuda``
GUARD_SERVICE_API_KEY  bearer token expected in the Authorization header (optional)
"""

from __future__ import annotations

import logging
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .engine import Engine, FakeEngine, QwenGuardEngine

log = logging.getLogger(__name__)


class ModerationIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class ModerationOut(BaseModel):
    safety: str  # Safe | Unsafe | Controversial
    categories: list[str]
    model: str
    elapsed_ms: int


def default_engine() -> Engine:
    if os.getenv("GUARD_ENGINE", "qwen") == "fake":
        return FakeEngine()
    return QwenGuardEngine(
        os.getenv("GUARD_MODEL", "Qwen/Qwen3Guard-Gen-0.6B"), os.getenv("GUARD_DEVICE", "cpu")
    )


def create_app(engine: Engine | None = None, api_key: str | None = None) -> FastAPI:
    engine = engine or default_engine()
    api_key = os.getenv("GUARD_SERVICE_API_KEY", "") if api_key is None else api_key

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        load = getattr(engine, "load", None)
        if load is not None:
            try:  # at startup: the first message must not wait for the download
                await run_in_threadpool(load)
            except Exception:
                log.exception("guard model %s could not be loaded", engine.model)
        yield

    def check_auth(request: Request) -> None:
        if not api_key:
            return
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not secrets.compare_digest(token.encode(), api_key.encode()):
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

    app = FastAPI(
        title="Tuteur Guard Service",
        version="1.0.0",
        description="Multilingual safety classification of student messages (Qwen3Guard).",
        lifespan=lifespan,
    )

    @app.get("/health", tags=["system"])
    def health() -> dict:
        return {"status": "ok", "service": "guard"}

    @app.get("/ready", tags=["system"])
    def ready() -> dict:
        status = engine.status()
        return {"status": "ok" if status["loaded"] else "loading", **status}

    @app.post("/v1/moderate", response_model=ModerationOut, tags=["guard"])
    async def moderate(body: ModerationIn, _: None = Depends(check_auth)) -> ModerationOut:
        try:
            verdict = await run_in_threadpool(engine.moderate, body.text)
        except Exception as exc:  # model download failure, out of memory...
            raise HTTPException(
                status_code=503, detail=f"moderation failed: {type(exc).__name__}"
            ) from exc
        return ModerationOut(
            safety=verdict.safety,
            categories=verdict.categories,
            model=verdict.model,
            elapsed_ms=verdict.elapsed_ms,
        )

    return app


app = create_app()
