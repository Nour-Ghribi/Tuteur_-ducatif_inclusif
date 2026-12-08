"""Speech microservice: read a text aloud and time every word, for karaoke reading.

Students with dyslexia follow the text while it is read: the word being spoken is highlighted.
That only helps if the highlight is on the right word, so the service does not guess timings from
the text: it synthesises the speech, listens to it again, and returns the time of each word.

Environment
-----------
SPEECH_ENGINE           ``kokoro`` (default) or ``fake`` (no model: tests, machines without GPU)
SPEECH_TTS_MODEL        Kokoro checkpoint, default ``hexgrad/Kokoro-82M``
SPEECH_ALIGN_MODEL      Whisper checkpoint for word timings, default ``openai/whisper-small``
SPEECH_DEVICE           ``cuda`` / ``cpu``; default: cuda when available
SPEECH_SERVICE_API_KEY  bearer token expected in the Authorization header (optional)
"""

from __future__ import annotations

import base64
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .align import align
from .engine import (
    VOICES,
    Aligner,
    FakeAligner,
    FakeSynthesizer,
    KokoroSynthesizer,
    Synthesizer,
    UnsupportedLanguageError,
    WhisperAligner,
    elapsed_ms,
    encode,
)

log = logging.getLogger(__name__)


class KaraokeIn(BaseModel):
    text: str = Field(min_length=1, max_length=6000)
    language: str = Field("fr", min_length=2, max_length=10)
    speed: float = Field(1.0, ge=0.5, le=2.0)
    voice: str | None = Field(None, max_length=40)
    timings: bool = True  # False: audio only (no recognition pass)


class WordOut(BaseModel):
    word: str
    start_ms: int
    end_ms: int


class KaraokeOut(BaseModel):
    audio_base64: str
    mime_type: str
    duration_ms: int
    words: list[WordOut]
    voice: str
    tts_model: str
    aligner: str
    elapsed_ms: int


def default_engines() -> tuple[Synthesizer, Aligner]:
    if os.getenv("SPEECH_ENGINE", "kokoro") == "fake":
        return FakeSynthesizer(), FakeAligner()
    device = os.getenv("SPEECH_DEVICE") or None
    return (
        KokoroSynthesizer(os.getenv("SPEECH_TTS_MODEL", "hexgrad/Kokoro-82M"), device),
        WhisperAligner(os.getenv("SPEECH_ALIGN_MODEL", "openai/whisper-small"), device),
    )


def create_app(
    synthesizer: Synthesizer | None = None,
    aligner: Aligner | None = None,
    api_key: str | None = None,
) -> FastAPI:
    if synthesizer is None or aligner is None:
        default_tts, default_aligner = default_engines()
        synthesizer = synthesizer or default_tts
        aligner = aligner or default_aligner
    api_key = os.getenv("SPEECH_SERVICE_API_KEY", "") if api_key is None else api_key

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        for engine in (synthesizer, aligner):
            load = getattr(engine, "load", None)
            if load is None:
                continue
            try:  # at startup, so the first student does not wait for the download
                await run_in_threadpool(load)
            except Exception:
                log.exception("speech model %s could not be loaded", engine.model)
        yield

    def check_auth(request: Request) -> None:
        if not api_key:
            return
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not secrets.compare_digest(token.encode(), api_key.encode()):
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

    app = FastAPI(
        title="Tuteur Speech Service",
        version="1.0.0",
        description="Text to speech with word timings, for karaoke reading.",
        lifespan=lifespan,
    )

    @app.get("/health", tags=["system"])
    def health() -> dict:
        return {"status": "ok", "service": "speech"}

    @app.get("/ready", tags=["system"])
    def ready() -> dict:
        tts, asr = synthesizer.status(), aligner.status()
        loaded = tts["loaded"] and asr["loaded"]
        return {
            "status": "ok" if loaded else "loading",
            "tts": tts,
            "aligner": asr,
            "languages": sorted(VOICES),
        }

    @app.post("/v1/audio/karaoke", response_model=KaraokeOut, tags=["speech"])
    async def karaoke(body: KaraokeIn, _: None = Depends(check_auth)) -> KaraokeOut:
        started = time.perf_counter()
        try:
            speech = await run_in_threadpool(
                synthesizer.synthesize, body.text, body.language, body.speed, body.voice
            )
        except UnsupportedLanguageError as exc:
            raise HTTPException(
                status_code=422, detail=f"language not spoken by this service: {exc}"
            ) from exc
        except Exception as exc:  # model download failure, out of memory...
            raise HTTPException(
                status_code=503, detail=f"synthesis failed: {type(exc).__name__}"
            ) from exc

        words = []
        if body.timings:
            try:
                heard = await run_in_threadpool(aligner.transcribe, speech, body.language)
            except Exception:  # timings from the text alone rather than no audio at all
                log.exception("word timing failed; falling back to text-proportional timings")
                heard = []
            words = [
                WordOut(word=w.text, start_ms=w.start_ms, end_ms=w.end_ms)
                for w in align(body.text, heard, speech.duration_ms)
            ]

        audio, mime_type = await run_in_threadpool(encode, speech)
        return KaraokeOut(
            audio_base64=base64.b64encode(audio).decode("ascii"),
            mime_type=mime_type,
            duration_ms=speech.duration_ms,
            words=words,
            voice=speech.voice,
            tts_model=synthesizer.model,
            aligner=aligner.model,
            elapsed_ms=elapsed_ms(started),
        )

    return app


app = create_app()
