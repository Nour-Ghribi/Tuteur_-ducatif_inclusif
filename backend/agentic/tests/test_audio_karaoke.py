"""Read-aloud with karaoke: the speech service's word timings reach the student's response."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx

from tutor_agentic.assets import AssetRegistry
from tutor_agentic.audio import SpeechServiceTTS, TTSAdapter, TTSResult, WordTimestamp
from tutor_agentic.audio.tts import make_tts_from_settings
from tutor_agentic.config import Settings
from tutor_agentic.schemas.common import AccessibilityPreferences
from tutor_agentic.schemas.requests import ExperienceRequest
from tutor_agentic.service import TutorService

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "


class FakeSpeech:
    def __init__(self, fail: Exception | None = None) -> None:
        self.calls: list[dict] = []
        self._fail = fail

    def synthesize(self, text, speed=None, karaoke=False, language=None) -> TTSResult:
        self.calls.append({"text": text, "speed": speed, "karaoke": karaoke, "language": language})
        if self._fail:
            raise self._fail
        words = text.split()
        return TTSResult(
            audio_bytes=WAV,
            duration_ms=300 * len(words),
            word_timestamps=[WordTimestamp(w, 300 * i, 300 * i + 250) for i, w in enumerate(words)]
            if karaoke
            else [],
            model_id="kokoro+whisper",
            mime_type="audio/wav",
        )


def _service(make_adapters, telemetry, settings: Settings, tmp_path: Path, tts) -> TutorService:
    return TutorService(
        settings=settings.model_copy(update={"images_dir": tmp_path}),
        adapters=make_adapters(assets=AssetRegistry()),
        telemetry=telemetry,
        tts=tts,
    )


def _request(**preferences) -> ExperienceRequest:
    return ExperienceRequest(
        message="Explique la photosynthèse",
        course_id="demo-bio-101",
        preferences=AccessibilityPreferences(**preferences),
    )


async def test_a_dyslexic_student_gets_the_audio_first_with_word_timings(
    make_adapters, telemetry, settings, tmp_path, student
):
    speech = FakeSpeech()
    service = _service(make_adapters, telemetry, settings, tmp_path, speech)
    response = await service.create_experience(
        student, _request(audio_enabled=True, karaoke_mode=True, audio_speed=0.8)
    )
    audio = response.ui.blocks[0]
    assert audio.type == "audio"
    assert audio.speed == 0.8 and audio.language
    assert len(audio.word_timestamps) == len(speech.calls[0]["text"].split())
    assert audio.word_timestamps[1].start_ms == 300
    call = speech.calls[0]
    assert call["karaoke"] is True and call["speed"] == 0.8
    assert call["language"] == audio.language

    asset = service._adapters.assets.get(audio.asset_id)
    assert asset is not None
    assert asset.path.suffix == ".wav" and asset.content_type == "audio/wav"


async def test_no_audio_unless_the_profile_asks_for_it(
    make_adapters, telemetry, settings, tmp_path, student
):
    speech = FakeSpeech()
    service = _service(make_adapters, telemetry, settings, tmp_path, speech)
    response = await service.create_experience(student, _request())
    assert all(block.type != "audio" for block in response.ui.blocks)
    assert speech.calls == []


async def test_a_speech_failure_keeps_the_text_answer(
    make_adapters, telemetry, settings, tmp_path, student
):
    speech = FakeSpeech(fail=httpx.ConnectError("speech service down"))
    service = _service(make_adapters, telemetry, settings, tmp_path, speech)
    response = await service.create_experience(student, _request(audio_enabled=True))
    assert all(block.type != "audio" for block in response.ui.blocks)
    assert response.ui.blocks
    assert "audio_generation_failed" in response.ui.meta.warnings


# --- the speech service client -----------------------------------------------------------------


def test_the_client_sends_text_language_and_speed_and_reads_the_timings():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "audio_base64": base64.b64encode(b"ID3audio").decode(),
                "mime_type": "audio/mpeg",
                "duration_ms": 900,
                "words": [{"word": "Bonjour.", "start_ms": 40, "end_ms": 610}],
                "voice": "ff_siwis",
                "tts_model": "hexgrad/Kokoro-82M",
                "aligner": "openai/whisper-small",
                "elapsed_ms": 1200,
            },
        )

    client = SpeechServiceTTS("http://speech:8003/", api_key="k")
    client._client = httpx.Client(
        base_url="http://speech:8003",
        headers={"Authorization": "Bearer k"},
        transport=httpx.MockTransport(handler),
    )
    result = client.synthesize("Bonjour.", speed=3.0, karaoke=True, language="fr")
    assert seen["url"] == "http://speech:8003/v1/audio/karaoke"
    assert seen["auth"] == "Bearer k"
    assert seen["body"] == {"text": "Bonjour.", "language": "fr", "speed": 2.0, "timings": True}
    assert result.audio_bytes == b"ID3audio" and result.mime_type == "audio/mpeg"
    assert result.word_timestamps == [WordTimestamp("Bonjour.", 40, 610)]
    assert result.duration_ms == 900


def test_the_speech_service_is_preferred_to_a_plain_tts(settings: Settings):
    both = settings.model_copy(
        update={"speech_service_url": "http://speech:8003", "tts_model": "tts-1"}
    )
    assert isinstance(make_tts_from_settings(both), SpeechServiceTTS)
    plain = settings.model_copy(update={"speech_service_url": None, "tts_model": "tts-1"})
    assert isinstance(make_tts_from_settings(plain), TTSAdapter)
    none = settings.model_copy(update={"speech_service_url": None, "tts_model": ""})
    assert make_tts_from_settings(none) is None


def test_generated_media_are_served_with_their_type(tmp_path: Path):
    registry = AssetRegistry()
    for name, expected in [
        ("a.mp3", "audio/mpeg"),
        ("a.wav", "audio/wav"),
        ("v.mp4", "video/mp4"),
        ("i.png", "image/png"),
        ("j.jpg", "image/jpeg"),
    ]:
        assert registry.register(tmp_path / name).content_type == expected
