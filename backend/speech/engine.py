"""Speech engines: text to speech, then speech back to timed words.

``KokoroSynthesizer`` reads the text with Kokoro-82M (Apache-2.0, 24 kHz), a small StyleTTS 2
style model: phonemes (misaki / espeak-ng) go through a text encoder conditioned on a voice style
vector, a duration predictor sets how long each phoneme lasts, and an iSTFTNet decoder produces
the waveform. It speaks French, English, Spanish, Italian and Portuguese here; not Arabic.

``WhisperAligner`` listens to that audio with Whisper (``transformers``, word timestamps from the
cross-attention alignment) so the karaoke follows the real pace of the voice, pauses included,
instead of an even split. ``align.align`` then maps the heard words back onto the source text.

The fake engines (a tone whose length follows the text; nothing heard) let tests and machines
without a GPU run the service.
"""

from __future__ import annotations

import io
import math
import struct
import threading
import time
import wave
from dataclasses import dataclass
from typing import Protocol

from .align import Word

SAMPLE_RATE = 24_000

# language → (Kokoro pipeline code, default voice)
VOICES: dict[str, tuple[str, str]] = {
    "fr": ("f", "ff_siwis"),
    "en": ("a", "af_heart"),
    "es": ("e", "ef_dora"),
    "it": ("i", "if_sara"),
    "pt": ("p", "pf_dora"),
}


class UnsupportedLanguageError(ValueError):
    pass


@dataclass(frozen=True)
class Speech:
    pcm16: bytes  # mono, 16-bit little-endian
    sample_rate: int
    voice: str

    @property
    def duration_ms(self) -> int:
        return len(self.pcm16) // 2 * 1000 // self.sample_rate


class Synthesizer(Protocol):
    model: str

    def status(self) -> dict: ...

    def synthesize(self, text: str, language: str, speed: float, voice: str | None) -> Speech: ...


class Aligner(Protocol):
    model: str

    def status(self) -> dict: ...

    def transcribe(self, speech: Speech, language: str) -> list[Word]: ...


def base_language(language: str) -> str:
    return language.split("-")[0].split("_")[0].lower()


class _Lazy:
    """Loads once, on first use or at startup; one request at a time on the device."""

    def __init__(self, model: str, device: str | None) -> None:
        self.model = model
        self._device = device
        self._lock = threading.Lock()
        self._loaded = False
        self._error: str | None = None

    @property
    def device(self) -> str:
        if self._device is None:
            import torch

            self._device = "cuda" if torch.cuda.is_available() else "cpu"
        return self._device

    def status(self) -> dict:
        return {
            "model": self.model,
            "device": self._device,
            "loaded": self._loaded,
            "error": self._error,
        }

    def load(self) -> None:
        with self._lock:
            self._load_locked()

    def _load_locked(self) -> None:
        if self._loaded:
            return
        try:
            self._load()
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"[:300]
            raise
        self._loaded, self._error = True, None

    def _load(self) -> None:
        raise NotImplementedError


class KokoroSynthesizer(_Lazy):
    def __init__(self, model: str = "hexgrad/Kokoro-82M", device: str | None = None) -> None:
        super().__init__(model, device)
        self._pipelines: dict[str, object] = {}

    def _load(self) -> None:
        self._pipeline("f")  # French first: the tutor's main language

    def _pipeline(self, code: str):
        if code not in self._pipelines:
            from kokoro import KPipeline

            self._pipelines[code] = KPipeline(
                lang_code=code, repo_id=self.model, device=self.device
            )
        return self._pipelines[code]

    def synthesize(self, text: str, language: str, speed: float, voice: str | None) -> Speech:
        import numpy as np

        lang = base_language(language)
        if lang not in VOICES:
            raise UnsupportedLanguageError(lang)
        code, default_voice = VOICES[lang]
        voice = voice or default_voice
        with self._lock:
            self._load_locked()
            pipeline = self._pipeline(code)
            parts = [
                result.audio.detach().cpu().numpy()
                for result in pipeline(text, voice=voice, speed=speed, split_pattern=r"\n+")
                if result.audio is not None
            ]
        audio = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        return Speech(pcm16=pcm, sample_rate=SAMPLE_RATE, voice=voice)


class WhisperAligner(_Lazy):
    def __init__(self, model: str = "openai/whisper-small", device: str | None = None) -> None:
        super().__init__(model, device)
        self._asr = None

    def _load(self) -> None:
        import torch
        from transformers import pipeline

        dtype = torch.float16 if self.device.startswith("cuda") else torch.float32
        self._asr = pipeline(
            "automatic-speech-recognition", model=self.model, torch_dtype=dtype, device=self.device
        )

    def transcribe(self, speech: Speech, language: str) -> list[Word]:
        import numpy as np

        audio = np.frombuffer(speech.pcm16, dtype="<i2").astype(np.float32) / 32768.0
        if not len(audio):
            return []
        # Whisper listens at 16 kHz
        positions = np.arange(0, len(audio), speech.sample_rate / 16_000)
        audio16 = np.interp(positions, np.arange(len(audio)), audio).astype(np.float32)
        with self._lock:
            self._load_locked()
            out = self._asr(  # type: ignore[misc]
                {"raw": audio16, "sampling_rate": 16_000},
                return_timestamps="word",
                chunk_length_s=30,
                batch_size=4,
                generate_kwargs={"language": base_language(language), "task": "transcribe"},
            )
        words: list[Word] = []
        for chunk in out.get("chunks", []):
            start, end = chunk.get("timestamp") or (None, None)
            if start is None:
                continue
            # Whisper often leaves the last word open: it lasts until the audio ends
            end = speech.duration_ms / 1000 if end is None else end
            words.append(Word(chunk["text"].strip(), int(start * 1000), int(end * 1000)))
        return words


class FakeSynthesizer:
    """A soft tone, 60 ms per character: deterministic, no model."""

    model = "fake-tone"

    def status(self) -> dict:
        return {"model": self.model, "device": "cpu", "loaded": True, "error": None}

    def synthesize(self, text: str, language: str, speed: float, voice: str | None) -> Speech:
        if base_language(language) not in VOICES:
            raise UnsupportedLanguageError(language)
        samples = int(len(text) * 0.06 / speed * SAMPLE_RATE)
        tone = (int(3000 * math.sin(2 * math.pi * 220 * n / SAMPLE_RATE)) for n in range(samples))
        return Speech(struct.pack(f"<{samples}h", *tone), SAMPLE_RATE, voice or "fake")


class FakeAligner:
    """Hears nothing: the timings then come from the text alone."""

    model = "none"

    def status(self) -> dict:
        return {"model": self.model, "device": "cpu", "loaded": True, "error": None}

    def transcribe(self, speech: Speech, language: str) -> list[Word]:
        return []


def encode(speech: Speech) -> tuple[bytes, str]:
    """MP3 when libsndfile can write it (a tenth of the size), else WAV."""
    try:
        import numpy as np
        import soundfile

        buffer = io.BytesIO()
        samples = np.frombuffer(speech.pcm16, dtype="<i2")
        soundfile.write(buffer, samples, speech.sample_rate, format="MP3")
        return buffer.getvalue(), "audio/mpeg"
    except Exception:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(speech.sample_rate)
            out.writeframes(speech.pcm16)
        return buffer.getvalue(), "audio/wav"


def elapsed_ms(since: float) -> int:
    return int((time.perf_counter() - since) * 1000)
