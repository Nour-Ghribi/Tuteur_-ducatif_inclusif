"""Diffusion microservice: text-to-image generation for educational visuals.

The agentic tutor calls it to illustrate visual summaries (and, later, video scenes). It is a
separate service because it needs a GPU and heavy dependencies (PyTorch, diffusers) that the API
must not carry; it runs in Docker, next to the RL service.

Environment
-----------
DIFFUSION_ENGINE           ``diffusers`` (default) or ``fake`` (no model: tests, machines without GPU)
DIFFUSION_MODEL            Hugging Face checkpoint, default ``stabilityai/sd-turbo``
DIFFUSION_DEVICE           ``cuda`` / ``cpu``; default: cuda when available
DIFFUSION_DEFAULT_STEPS    denoising steps when the request gives none (default 4: SD-Turbo)
DIFFUSION_DEFAULT_GUIDANCE classifier-free guidance scale (default 0.0: SD-Turbo is trained
                           without it; use ~7.5 with classic SD 1.5 / 2.1 checkpoints)
DIFFUSION_SERVICE_API_KEY  bearer token expected in the Authorization header (optional)
"""

from __future__ import annotations

import base64
import logging
import os
import random
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator

from .engine import DiffusersEngine, Engine, FakeEngine, ImageRequest

log = logging.getLogger(__name__)


class GenerationIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=1000)
    negative_prompt: str | None = Field(None, max_length=500)
    width: int = Field(512, ge=256, le=1024)
    height: int = Field(512, ge=256, le=1024)
    steps: int | None = Field(None, ge=1, le=50)
    guidance: float | None = Field(None, ge=0.0, le=15.0)
    seed: int | None = Field(None, ge=0, le=2**32 - 1)

    @field_validator("width", "height")
    @classmethod
    def _multiple_of_64(cls, value: int) -> int:
        if value % 64:
            raise ValueError(
                "must be a multiple of 64 (the VAE downsamples by 8, the U-Net by 8)"
            )
        return value


class GenerationOut(BaseModel):
    image_base64: str
    mime_type: str = "image/png"
    model: str
    seed: int
    steps: int
    width: int
    height: int
    elapsed_ms: int


def default_engine() -> Engine:
    if os.getenv("DIFFUSION_ENGINE", "diffusers") == "fake":
        return FakeEngine()
    return DiffusersEngine(
        os.getenv("DIFFUSION_MODEL", "stabilityai/sd-turbo"),
        os.getenv("DIFFUSION_DEVICE") or None,
    )


def create_app(engine: Engine | None = None, api_key: str | None = None) -> FastAPI:
    engine = engine or default_engine()
    api_key = os.getenv("DIFFUSION_SERVICE_API_KEY", "") if api_key is None else api_key
    default_steps = int(os.getenv("DIFFUSION_DEFAULT_STEPS", "4"))
    default_guidance = float(os.getenv("DIFFUSION_DEFAULT_GUIDANCE", "0.0"))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if isinstance(engine, DiffusersEngine):
            try:  # load at startup so the first request does not pay for it
                await run_in_threadpool(engine.load)
            except Exception:
                log.exception("diffusion model %s could not be loaded", engine.model)
        yield

    def check_auth(request: Request) -> None:
        if not api_key:
            return
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not secrets.compare_digest(token.encode(), api_key.encode()):
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

    app = FastAPI(
        title="Tuteur Diffusion Service",
        version="1.0.0",
        description="Text-to-image latent diffusion for educational visuals.",
        lifespan=lifespan,
    )

    @app.get("/health", tags=["system"])
    def health() -> dict:
        return {"status": "ok", "service": "diffusion"}

    @app.get("/ready", tags=["system"])
    def ready() -> dict:
        status = engine.status()
        return {"status": "ok" if status["loaded"] else "loading", **status}

    @app.post(
        "/v1/images/generations", response_model=GenerationOut, tags=["diffusion"]
    )
    async def generate(
        body: GenerationIn, _: None = Depends(check_auth)
    ) -> GenerationOut:
        request = ImageRequest(
            prompt=body.prompt,
            negative_prompt=body.negative_prompt,
            width=body.width,
            height=body.height,
            steps=body.steps or default_steps,
            guidance=default_guidance if body.guidance is None else body.guidance,
            seed=random.randrange(2**32) if body.seed is None else body.seed,
        )
        try:
            image = await run_in_threadpool(engine.generate, request)
        except Exception as exc:  # out of memory, model download failure...
            raise HTTPException(
                status_code=503, detail=f"generation failed: {type(exc).__name__}"
            ) from exc
        return GenerationOut(
            image_base64=base64.b64encode(image.png).decode("ascii"),
            model=image.model,
            seed=image.seed,
            steps=image.steps,
            width=request.width,
            height=request.height,
            elapsed_ms=image.elapsed_ms,
        )

    return app


app = create_app()
