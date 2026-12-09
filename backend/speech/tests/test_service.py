"""The speech service: word timings put back on the source text, and its HTTP contract."""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from backend.speech.align import Word, align, normalise
from backend.speech.engine import FakeAligner, FakeSynthesizer, Speech
from backend.speech.main import create_app


def _spans(words: list[Word]) -> list[tuple[str, int, int]]:
    return [(w.text, w.start_ms, w.end_ms) for w in words]


# --- alignment ---------------------------------------------------------------------------------


def test_normalise_ignores_case_accents_and_punctuation():
    assert normalise("Écosystème,") == "ecosysteme"
    assert normalise("«") == ""


def test_heard_words_time_the_source_words_as_written():
    heard = [Word("la", 0, 200), Word("photosynthese", 250, 900), Word("produit", 950, 1300)]
    timed = align("La photosynthèse produit…", heard, 1500)
    assert _spans(timed) == [
        ("La", 0, 200),
        ("photosynthèse", 250, 900),
        ("produit…", 950, 1300),
    ]


def test_a_word_read_differently_shares_its_neighbours_gap():
    # "15" is read "quinze", the recogniser also splits it: no direct match
    heard = [
        Word("il", 0, 100),
        Word("y", 120, 200),
        Word("a", 210, 300),
        Word("quinze", 300, 700),
        Word("ans", 700, 900),
    ]
    timed = align("il y a 15 ans", heard, 1000)
    assert [w.text for w in timed] == ["il", "y", "a", "15", "ans"]
    assert timed[3].start_ms >= timed[2].end_ms
    assert timed[3].end_ms <= timed[4].start_ms


def test_a_misheard_word_keeps_its_slot():
    heard = [Word("les", 0, 200), Word("mytochondries", 200, 800), Word("respirent", 800, 1200)]
    timed = align("les mitochondries respirent", heard, 1300)
    assert timed[1].start_ms == 200 and timed[1].end_ms == 800


def test_without_anything_heard_longer_words_last_longer():
    timed = align("a photosynthese b", [], 2000)
    assert timed[0].start_ms == 0 and timed[-1].end_ms == 2000
    durations = [w.end_ms - w.start_ms for w in timed]
    assert durations[1] > 5 * durations[0]


def test_times_never_go_backwards():
    heard = [Word("un", 500, 600), Word("deux", 100, 200), Word("trois", 700, 800)]
    timed = align("un deux trois", heard, 1000)
    starts = [w.start_ms for w in timed]
    assert starts == sorted(starts)
    assert all(w.end_ms > w.start_ms for w in timed)


def test_a_word_heard_as_an_instant_lasts_until_the_next_one():
    heard = [Word("du", 0, 200), Word("dioxygene", 300, 300)]
    timed = align("du dioxygène.", heard, 1200)
    assert (timed[1].start_ms, timed[1].end_ms) == (300, 1200)


def test_empty_text_has_no_words():
    assert align("   ", [Word("x", 0, 1)], 100) == []


# --- HTTP contract -------------------------------------------------------------------------------


class _EchoAligner(FakeAligner):
    """Hears the text perfectly, one word every 300 ms."""

    model = "echo"

    def __init__(self) -> None:
        self.text = ""

    def transcribe(self, speech: Speech, language: str) -> list[Word]:
        return [Word(w.lower(), i * 300, i * 300 + 250) for i, w in enumerate(self.text.split())]


class _Recorder(FakeSynthesizer):
    def __init__(self, aligner: _EchoAligner) -> None:
        self.aligner = aligner

    def synthesize(self, text, language, speed, voice):
        self.aligner.text = text
        return super().synthesize(text, language, speed, voice)


@pytest.fixture
def client() -> TestClient:
    aligner = _EchoAligner()
    return TestClient(create_app(_Recorder(aligner), aligner, api_key=""))


def test_karaoke_returns_playable_audio_and_one_timing_per_word(client):
    response = client.post(
        "/v1/audio/karaoke", json={"text": "Le cœur pompe le sang.", "language": "fr"}
    )
    assert response.status_code == 200
    body = response.json()
    audio = base64.b64decode(body["audio_base64"])
    assert body["mime_type"] in {"audio/mpeg", "audio/wav"}
    if body["mime_type"] == "audio/wav":
        assert audio[:4] == b"RIFF"
    assert [w["word"] for w in body["words"]] == ["Le", "cœur", "pompe", "le", "sang."]
    assert body["words"][2] == {"word": "pompe", "start_ms": 600, "end_ms": 850}
    assert body["duration_ms"] > 0


def test_slower_speech_is_longer(client):
    text = {"text": "La cellule est l'unité du vivant.", "language": "fr"}
    normal = client.post("/v1/audio/karaoke", json=text).json()
    slow = client.post("/v1/audio/karaoke", json={**text, "speed": 0.7}).json()
    assert slow["duration_ms"] > normal["duration_ms"]


def test_audio_only_skips_the_timings(client):
    body = client.post("/v1/audio/karaoke", json={"text": "Bonjour", "timings": False}).json()
    assert body["words"] == []


def test_a_language_without_a_voice_is_refused(client):
    response = client.post("/v1/audio/karaoke", json={"text": "مرحبا", "language": "ar"})
    assert response.status_code == 422
    assert "ar" in response.json()["detail"]


def test_api_key_is_checked():
    secured = TestClient(create_app(FakeSynthesizer(), FakeAligner(), api_key="s3cret"))
    assert secured.post("/v1/audio/karaoke", json={"text": "x"}).status_code == 401
    ok = secured.post(
        "/v1/audio/karaoke",
        json={"text": "Bonjour"},
        headers={"Authorization": "Bearer s3cret"},
    )
    assert ok.status_code == 200


def test_ready_reports_both_models(client):
    body = client.get("/ready").json()
    assert body["status"] == "ok"
    assert body["tts"]["model"] == "fake-tone"
    assert "fr" in body["languages"]
