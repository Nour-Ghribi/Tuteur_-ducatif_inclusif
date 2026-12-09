"""Exports real backend responses (mock services, simulated data) and the UI JSON Schema.

The frontend tests parse these files with the TypeScript (zod) schema and render every block, so a
change to ``schemas/ui.py`` that is not mirrored in ``frontend/src/ui-schema`` fails the frontend tests.

    python scripts/export_ui_fixtures.py ../../frontend/src/ui-schema/__fixtures__
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

from tutor_agentic.auth import Principal
from tutor_agentic.config import Settings
from tutor_agentic.integrations.contracts import RetrievalResponse
from tutor_agentic.integrations.mocks import (
    FaultInjector,
    MockContentGenerationAdapter,
    MockRetrievalAdapter,
)
from tutor_agentic.schemas.common import AccessibilityPreferences, PresentationFormat
from tutor_agentic.schemas.requests import (
    AnswerSubmission,
    ExperienceRequest,
    RecommendationRequest,
    StudentAnswer,
    TeacherReportRequest,
)
from tutor_agentic.schemas.ui import UISpec
from tutor_agentic.service import TutorService
from tutor_agentic.telemetry import NoopSink, Telemetry

COURSE = "demo-bio-101"
TOPIC = "photosynthèse"
STUDENT = Principal(subject_ref="student-dev-1", role="student", auth_mode="dev_stub")
TEACHER = Principal(
    subject_ref="teacher-dev-1",
    role="teacher",
    class_ids=frozenset({"class-demo-a"}),
    auth_mode="dev_stub",
)


class FixtureIllustrator:
    """Stands in for the diffusion service: a plain PNG, no GPU."""

    async def illustrate(self, prompt: str, *, seed: int | None = None, audience: str = "teen"):
        import io

        from PIL import Image

        from tutor_agentic.integrations.diffusion import Illustration

        buffer = io.BytesIO()
        Image.new("RGB", (64, 64), (40, 140, 80)).save(buffer, format="PNG")
        return Illustration(png=buffer.getvalue(), model="fixture", seed=seed or 0, steps=1, elapsed_ms=1)


class FixtureSpeech:
    """Stands in for the speech service: silent bytes, one word every 300 ms."""

    def synthesize(self, text, speed=None, karaoke=False, language=None):
        from tutor_agentic.audio import TTSResult, WordTimestamp

        words = text.split()[:400]
        return TTSResult(
            audio_bytes=b"ID3fixture",
            duration_ms=300 * len(words),
            word_timestamps=[WordTimestamp(w, 300 * i, 300 * i + 280) for i, w in enumerate(words)]
            if karaoke
            else [],
            mime_type="audio/mpeg",
        )


def media_service(images_dir: Path) -> TutorService:
    from tutor_agentic.assets import AssetRegistry

    settings = Settings(_env_file=None, environment="test", images_dir=images_dir)
    adapters = TutorService.from_settings(settings, Telemetry(NoopSink()))._adapters
    adapters.assets = adapters.assets or AssetRegistry()
    adapters.image_generator = FixtureIllustrator()
    return TutorService(
        settings=settings, adapters=adapters, telemetry=Telemetry(NoopSink()), tts=FixtureSpeech()
    )


class ImageRetrieval(MockRetrievalAdapter):
    async def retrieve(self, request):
        response = await super().retrieve(request)
        for chunk in response.chunks[:1]:
            chunk.image_refs = ["img-demo-figure-1"]
        return RetrievalResponse(**response.model_dump())


def new_service() -> TutorService:
    return TutorService.from_settings(
        Settings(_env_file=None, environment="test"), Telemetry(NoopSink())
    )


async def build() -> dict[str, object]:
    out: dict[str, object] = {}
    service = new_service()

    def ask(message: str, fmt: PresentationFormat | None = None, **prefs) -> ExperienceRequest:
        return ExperienceRequest(
            message=message,
            course_id=COURSE,
            topic=TOPIC,
            requested_format=fmt,
            preferences=AccessibilityPreferences(**prefs),
        )

    for name, message in {
        "explanation": "Explique-moi ce chapitre simplement",
        "quiz": "Génère cinq questions",
        "flashcards": "Donne-moi des flashcards",
        "concept_map": "Fais une carte mentale",
        "steps": "Guide-moi étape par étape",
        "concept_cards": "Montre-moi les notions clés",
        "comparison": "Compare ces notions",
    }.items():
        out[name] = await service.create_experience(STUDENT, ask(message))

    quiz = out["quiz"]
    question_id = quiz.ui.blocks[0].questions[0].question_id
    out["remediation"] = await service.submit_answer(
        STUDENT,
        AnswerSubmission(question_id=question_id, answer=StudentAnswer(selected_option_id="b")),
    )
    out["recommendation"] = await service.recommend_next(
        STUDENT, RecommendationRequest(course_id=COURSE, topic=TOPIC)
    )
    out["progress"] = service.progress(STUDENT)
    out["teacher_report"] = await service.teacher_report(
        TEACHER,
        TeacherReportRequest(
            class_id="class-demo-a", period_start=date(2026, 9, 1), period_end=date(2026, 10, 1)
        ),
    )
    out["no_course_content"] = await service.create_experience(
        STUDENT, ExperienceRequest(message="Explain", course_id="unknown-course")
    )

    with_images = new_service()
    with_images._adapters.retrieval = ImageRetrieval(
        policy=with_images._adapters.retrieval._policy,
        telemetry=with_images._adapters.retrieval._telemetry,
    )
    out["explanation_with_image"] = await with_images.create_experience(STUDENT, ask("Explique"))

    with tempfile.TemporaryDirectory() as media_dir:
        media = media_service(Path(media_dir))
        out["video_lesson"] = await media.create_experience(
            STUDENT, ask("Fais-moi une vidéo", PresentationFormat.VIDEO_LESSON)
        )
        out["explanation_with_audio"] = await media.create_experience(
            STUDENT, ask("Explique", audio_enabled=True, karaoke_mode=True)
        )

    broken = new_service()
    broken._adapters.generation = MockContentGenerationAdapter(
        faults=FaultInjector("unavailable"),
        policy=broken._adapters.generation._policy,
        telemetry=broken._adapters.generation._telemetry,
    )
    out["fallback"] = await broken.create_experience(STUDENT, ask("Explique"))
    out["engagement_and_media"] = engagement_and_media(out["progress"])
    return out


def engagement_and_media(progress):
    """Blocks no mock response carries: engagement and badges need the learner ledger with
    sessions, the video needs the MP4 renderer, and badge_toast is not emitted yet. They are
    built from the backend's own models (so validated by the same schema) on top of a real
    progress response, so the frontend still parses and renders every block type."""
    from tutor_agentic.schemas import ui

    badge = ui.BadgeView(
        badge_id="curious_explorer", label="Explorateur curieux", icon="compass",
        tier="bronze", earned_at="2026-12-01",
    )
    blocks = [
        ui.BadgeToastBlock(badges=[badge]),
        ui.EngagementBlock(
            axes=[
                ui.EngagementAxisView(label_code="curiosity", score=0.8, tier="high"),
                ui.EngagementAxisView(label_code="persistence", score=0.5, tier="medium"),
                ui.EngagementAxisView(label_code="autonomy", score=0.2, tier="low"),
            ],
            sessions_used=4,
        ),
        ui.BadgeShelfBlock(badges=[badge]),
        ui.VideoBlock(
            asset_id="vid-demo-summary-1", duration_s=42.0, slide_count=5, topic=TOPIC
        ),
    ]
    return progress.model_copy(
        update={"ui": progress.ui.model_copy(update={"blocks": [*progress.ui.blocks, *blocks]})}
    )


def main(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    responses = asyncio.run(build())
    for name, response in responses.items():
        (target / f"{name}.json").write_text(
            json.dumps(response.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    (target / "ui-spec.schema.json").write_text(
        json.dumps(UISpec.model_json_schema(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"{len(responses)} responses + schema written to {target}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("fixtures"))
