"""Explanatory videos: scenes illustrated by diffusion and narrated with karaoke timings."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from tutor_agentic.assets import AssetRegistry
from tutor_agentic.audio import TTSResult, WordTimestamp
from tutor_agentic.config import Settings
from tutor_agentic.errors import AdapterUnavailable
from tutor_agentic.integrations.diffusion import Illustration
from tutor_agentic.profiles.models import AgeGroup, SchoolLevel, StudentProfile
from tutor_agentic.profiles.store import InMemoryProfileStore
from tutor_agentic.routing.intents import Intent
from tutor_agentic.routing.router import IntentRouter
from tutor_agentic.schemas.common import AccessibilityPreferences, PresentationFormat
from tutor_agentic.schemas.requests import ExperienceRequest
from tutor_agentic.service import TutorService
from tutor_agentic.video import lesson_mp4


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), (20, 140, 60)).save(buffer, format="PNG")
    return buffer.getvalue()


class FakeGenerator:
    def __init__(self, fail: bool = False) -> None:
        self.prompts: list[str] = []
        self.audiences: list[str] = []
        self._fail = fail

    async def illustrate(
        self, prompt: str, *, seed: int | None = None, audience: str = "teen"
    ) -> Illustration:
        self.prompts.append(prompt)
        self.audiences.append(audience)
        if self._fail:
            raise AdapterUnavailable("diffusion", "illustrate", "down")
        return Illustration(png=_png(), model="sd-turbo", seed=seed or 0, steps=4, elapsed_ms=900)


class FakeSpeech:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self._fail = fail

    def synthesize(self, text, speed=None, karaoke=False, language=None) -> TTSResult:
        self.calls.append({"text": text, "karaoke": karaoke, "language": language, "speed": speed})
        if self._fail:
            raise ConnectionError("speech service down")
        words = text.split()
        return TTSResult(
            audio_bytes=b"ID3" + text.encode(),
            duration_ms=250 * len(words),
            word_timestamps=[WordTimestamp(w, 250 * i, 250 * i + 200) for i, w in enumerate(words)],
            mime_type="audio/mpeg",
        )


_REAL_RENDER = lesson_mp4.render_lesson_mp4


@pytest.fixture(autouse=True)
def rendered(monkeypatch, tmp_path: Path) -> list:
    """The MP4 render, faked here (ffmpeg is slow to start); the ``real_render`` tests run it."""
    calls: list = []

    def fake(title, scenes, directory, *, credit=None):
        calls.append({"title": title, "scenes": scenes, "credit": credit})
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "lesson-fake.mp4"
        path.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return path, 1234

    monkeypatch.setattr(lesson_mp4, "render_lesson_mp4", fake)
    return calls


@pytest.fixture
def real_render(monkeypatch) -> None:
    if lesson_mp4.shutil.which("ffmpeg") is None:
        pytest.importorskip("imageio_ffmpeg")
    monkeypatch.setattr(lesson_mp4, "render_lesson_mp4", _REAL_RENDER)


@pytest.fixture
def lesson_service(make_adapters, telemetry, settings: Settings, tmp_path: Path):
    def factory(generator=None, speech=None, profile=None) -> TutorService:
        profiles = InMemoryProfileStore()
        if profile is not None:
            profiles.save(profile)
        return TutorService(
            settings=settings.model_copy(update={"images_dir": tmp_path}),
            adapters=make_adapters(assets=AssetRegistry(), image_generator=generator),
            telemetry=telemetry,
            tts=speech,
            profiles=profiles,
        )

    return factory


def _request(**preferences) -> ExperienceRequest:
    return ExperienceRequest(
        message="La photosynthèse",
        course_id="demo-bio-101",
        requested_format=PresentationFormat.VIDEO_LESSON,
        preferences=AccessibilityPreferences(**preferences),
    )


@pytest.mark.parametrize(
    "message",
    [
        "Fais-moi une vidéo sur la photosynthèse",
        "Explique la respiration en vidéo",
        "make a video about cells",
    ],
)
async def test_videos_are_recognised(message):
    decision = await IntentRouter().decide(message, None)
    assert decision.intent is Intent.VIDEO_LESSON


async def test_the_scenes_become_one_mp4_to_play_and_download(lesson_service, student, rendered):
    service = lesson_service(FakeGenerator(), FakeSpeech())
    response = await service.create_experience(student, _request())

    lesson = response.ui.blocks[0]
    video = service._adapters.assets.get(lesson.video_asset_id)
    assert video.content_type == "video/mp4" and lesson.video_duration_ms == 1234
    (call,) = rendered
    assert call["title"] == lesson.title and call["credit"] == lesson.credit
    for media, scene in zip(call["scenes"], lesson.scenes, strict=True):
        assert media.heading == scene.heading and media.narration == scene.narration
        assert media.image.is_file() and media.audio.is_file()  # the files of the scene
        assert [w.text for w in media.words] == scene.narration.split()


async def test_without_the_mp4_the_scenes_are_played_one_by_one(
    lesson_service, student, monkeypatch
):
    def broken(*_, **__):
        raise lesson_mp4.VideoRenderUnavailable("ffmpeg not found")

    monkeypatch.setattr(lesson_mp4, "render_lesson_mp4", broken)
    response = await lesson_service(FakeGenerator(), FakeSpeech()).create_experience(
        student, _request()
    )
    lesson = response.ui.blocks[0]
    assert lesson.video_asset_id is None and lesson.scenes[0].audio_asset_id


async def test_a_script_that_needs_shaping_keeps_the_scene_player(rendered):
    from tutor_agentic.video.lesson_mp4 import can_render

    assert can_render("fr") and can_render("en-GB") and not can_render("ar")


def _wav(seconds: float) -> bytes:
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        out.writeframes(b"\x00\x00" * int(24000 * seconds))
    return buffer.getvalue()


class WavSpeech(FakeSpeech):
    def synthesize(self, text, speed=None, karaoke=False, language=None) -> TTSResult:
        words = text.split()[:6]
        return TTSResult(
            audio_bytes=_wav(1.2),
            duration_ms=1200,
            word_timestamps=[WordTimestamp(w, 200 * i, 200 * i + 180) for i, w in enumerate(words)],
            mime_type="audio/wav",
        )


async def test_a_real_mp4_with_sound_and_burned_subtitles(lesson_service, student, real_render):
    service = lesson_service(FakeGenerator(), WavSpeech())
    lesson = (await service.create_experience(student, _request())).ui.blocks[0]

    video = service._adapters.assets.get(lesson.video_asset_id)
    data = video.path.read_bytes()
    assert data[4:8] == b"ftyp" and b"avc1" in data and b"mp4a" in data  # H.264 + AAC
    expected = 2500 + len(lesson.scenes) * (1200 + 700)  # title card, then narration + pause
    assert abs(lesson.video_duration_ms - expected) < 100


async def test_every_scene_gets_its_illustration_and_timed_narration(lesson_service, student):
    generator, speech = FakeGenerator(), FakeSpeech()
    service = lesson_service(generator, speech)
    response = await service.create_experience(student, _request(audio_speed=0.8))

    lesson = response.ui.blocks[0]
    assert lesson.type == "video_lesson"
    assert len(lesson.scenes) >= 2 and lesson.credit
    assert len(generator.prompts) == len(lesson.scenes) == len(speech.calls)
    for scene, call in zip(lesson.scenes, speech.calls, strict=True):
        assert scene.image_asset_id and scene.audio_asset_id
        assert call["text"] == scene.narration and call["karaoke"] and call["speed"] == 0.8
        assert len(scene.word_timestamps) == len(scene.narration.split())
        assert scene.duration_ms > 0
        image = service._adapters.assets.get(scene.image_asset_id)
        audio = service._adapters.assets.get(scene.audio_asset_id)
        assert image.content_type == "image/png" and audio.content_type == "audio/mpeg"

    # the transcript stays under the player
    transcript = response.ui.blocks[1]
    assert transcript.type == "steps"
    assert [s.detail for s in transcript.steps] == [s.narration for s in lesson.scenes]
    assert not response.ui.meta.warnings or "narration_unavailable" not in response.ui.meta.warnings


async def test_the_scenes_are_not_read_a_second_time(lesson_service, student):
    speech = FakeSpeech()
    response = await lesson_service(FakeGenerator(), speech).create_experience(
        student, _request(audio_enabled=True, karaoke_mode=True)
    )
    assert all(block.type != "audio" for block in response.ui.blocks)
    assert len(speech.calls) == len(response.ui.blocks[0].scenes)


async def test_without_media_services_the_lesson_is_still_readable(lesson_service, student):
    broken = lesson_service(FakeGenerator(fail=True), FakeSpeech(fail=True))
    failing = await broken.create_experience(
        student, _request()
    )
    lesson = failing.ui.blocks[0]
    assert lesson.type == "video_lesson"
    assert all(s.image_asset_id is None and s.audio_asset_id is None for s in lesson.scenes)
    assert all(s.narration for s in lesson.scenes)
    assert {"illustration_unavailable", "narration_unavailable"} <= set(failing.ui.meta.warnings)

    unconfigured = await lesson_service().create_experience(student, _request())
    assert unconfigured.ui.blocks[0].type == "video_lesson"
    assert "illustration_unavailable" not in unconfigured.ui.meta.warnings
    assert "narration_unavailable" in unconfigured.ui.meta.warnings


# --- what the diffusion model is asked to draw -------------------------------------------------


def test_words_that_make_the_model_write_text_are_removed():
    from tutor_agentic.integrations.diffusion import safe_prompt

    prompt = safe_prompt("Schematic diagram of a seminiferous tubule, labeled, infographic")
    assert prompt.startswith("a seminiferous tubule")
    for word in ("schematic", "diagram", "labeled", "infographic", "no text"):
        assert word not in prompt.lower()


def test_people_are_always_drawn_as_clothed_adults():
    from tutor_agentic.integrations.diffusion import safe_prompt

    assert "fully clothed" in safe_prompt("a teenage boy body during puberty")
    assert "fully clothed" not in safe_prompt("a sperm cell swimming towards an egg cell")


# --- drawing style for the learner's age -------------------------------------------------------


@pytest.mark.parametrize(
    ("age_group", "school_level", "audience"),
    [
        (AgeGroup.CHILD, SchoolLevel.PRIMARY, "child"),
        (AgeGroup.HIGH, SchoolLevel.HIGH, "teen"),
        (AgeGroup.ADULT, SchoolLevel.ADULT_LEARNING, "adult"),
    ],
)
async def test_scenes_are_drawn_for_the_learners_age(
    lesson_service, student, age_group, school_level, audience
):
    generator = FakeGenerator()
    profile = StudentProfile(
        subject_ref=student.subject_ref, age_group=age_group, school_level=school_level
    )
    await lesson_service(generator, FakeSpeech(), profile).create_experience(student, _request())
    assert generator.audiences and set(generator.audiences) == {audience}


async def test_without_a_profile_the_style_is_the_teenage_one(lesson_service, student):
    generator = FakeGenerator()
    await lesson_service(generator, FakeSpeech()).create_experience(student, _request())
    assert set(generator.audiences) == {"teen"}


def test_each_age_has_its_own_style_and_the_model_cannot_override_it():
    from tutor_agentic.integrations.diffusion import safe_prompt

    prompt = "a heart pumping blood, clean flat educational illustration, soft colors"
    child, teen, adult = (safe_prompt(prompt, a) for a in ("child", "teen", "adult"))
    assert "cartoon" in child and "smiling face" in child
    assert "flat educational" in teen
    assert "medical and scientific illustration" in adult and "flat" not in adult
    assert len({child, teen, adult}) == 3


def test_an_organ_is_not_mistaken_for_a_person():
    from tutor_agentic.integrations.diffusion import safe_prompt

    assert "fully clothed" not in safe_prompt("the human heart pumping blood")
    assert "fully clothed" in safe_prompt("the human body during exercise")


# --- the tone of the generation prompts follows the learner ---------------------------------------


def test_the_prompt_level_follows_the_school_level_then_the_age_group():
    from tutor_agentic.graph.nodes import _school_level

    assert _school_level({"school_level": SchoolLevel.HIGH, "age_group": AgeGroup.CHILD}) == "high"
    assert _school_level({"age_group": AgeGroup.CHILD}) == "primary"
    assert _school_level({"age_group": AgeGroup.ADULT}) == "adult_learning"
    assert _school_level({}) == "middle"


def test_a_child_gets_gentle_explanations_with_comparisons_from_their_world():
    from tutor_agentic.genai_ext.loader import load_ext_prompt

    prompt = load_ext_prompt("steps")
    child, _ = prompt.render(school_level="primary", language="fr")
    teen, _ = prompt.render(school_level="high", language="fr")
    adult, _ = prompt.render(school_level="adult_learning", language="fr")
    assert "Pense à … comme à …" in child and "doux" in child and "l'essentiel" in child
    assert "Pense à" not in teen and "examen" in teen
    assert "infantilisant" in adult
