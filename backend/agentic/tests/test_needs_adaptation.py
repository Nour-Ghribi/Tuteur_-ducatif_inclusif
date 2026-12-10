"""The needs a student declared at sign-up (dyslexia, ADHD, autism, vision, hearing) shape both
what the LLM is asked to write and how the page is laid out."""

from __future__ import annotations

import pytest

from tutor_agentic.genai_ext.loader import load_ext_prompt
from tutor_agentic.graph import ui_planner
from tutor_agentic.graph.nodes import learner_needs
from tutor_agentic.integrations.mocks import MockContentGenerationAdapter
from tutor_agentic.profiles import needs_to_preferences
from tutor_agentic.profiles.models import (
    AgeGroup,
    CognitiveNeed,
    HearingNeed,
    SchoolLevel,
    StudentProfile,
    VisionNeed,
)
from tutor_agentic.profiles.store import InMemoryProfileStore
from tutor_agentic.schemas.requests import ExperienceRequest
from tutor_agentic.service import TutorService


def test_declared_needs_become_prompt_instruction_keys():
    state = {
        "cognitive_need": CognitiveNeed.DYSLEXIA,
        "vision_need": VisionNeed.DEUTERANOPIA,
        "hearing_need": HearingNeed.DEAF,
    }
    assert learner_needs(state) == ["dyslexia", "color_vision", "hearing"]
    assert learner_needs({"vision_need": VisionNeed.BLIND}) == ["blind"]
    assert learner_needs({"cognitive_need": CognitiveNeed.NONE}) == []
    assert learner_needs({}) == []


@pytest.mark.parametrize(
    ("needs", "layout", "reading_aid"),
    [
        ([], "standard", False),
        (["adhd"], "step_by_step", False),
        (["add"], "step_by_step", False),
        (["autism"], "predictable", False),
        (["autism", "adhd"], "step_by_step", False),
        (["dyslexia"], "standard", True),
        (["dyslexia", "adhd"], "step_by_step", True),
    ],
)
def test_the_agent_lays_the_page_out_for_the_declared_needs(needs, layout, reading_aid):
    presentation = ui_planner.presentation_for(needs)
    assert (presentation.layout, presentation.reading_aid) == (layout, reading_aid)


def test_each_need_adds_its_own_instructions_to_the_prompt():
    prompt = load_ext_prompt("steps")
    plain, _ = prompt.render(school_level="primary")
    autistic, _ = prompt.render(school_level="primary", needs=["autism"])
    adhd, _ = prompt.render(school_level="middle", needs=["adhd", "dyslexia"])
    blind, _ = prompt.render(school_level="high", needs=["blind"])
    assert "Besoins déclarés" not in plain
    # autism: literal language, the child's "Pense à … comme à …" comparisons are withdrawn
    assert "littéral" in autistic and "remplace celle du niveau" in autistic
    assert "Objectif" in adhd and "dyslexique" in adhd
    assert "regarde" in blind and "décris en mots" in blind


class SpyGeneration(MockContentGenerationAdapter):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        return await super().generate(request)


@pytest.fixture
def service_for(make_adapters, adapter_kwargs, telemetry, settings):
    def factory(profile: StudentProfile | None) -> tuple[TutorService, SpyGeneration]:
        spy = SpyGeneration(**adapter_kwargs)
        profiles = InMemoryProfileStore()
        if profile is not None:
            profiles.save(profile)
        service = TutorService(
            settings=settings,
            adapters=make_adapters(generation=spy),
            telemetry=telemetry,
            profiles=profiles,
        )
        return service, spy

    return factory


def _profile(student, **needs) -> StudentProfile:
    profile = StudentProfile(
        subject_ref=student.subject_ref,
        age_group=AgeGroup.CHILD,
        school_level=SchoolLevel.PRIMARY,
        **needs,
    )
    return profile.model_copy(update={"rendering_preferences": needs_to_preferences(profile)})


async def test_an_adhd_student_gets_steps_and_the_needs_reach_the_llm(service_for, student):
    service, spy = service_for(
        _profile(student, cognitive_need=CognitiveNeed.ADHD, vision_need=VisionNeed.PROTANOPIA)
    )
    response = await service.create_experience(
        student, ExperienceRequest(message="Explique la photosynthèse", course_id="demo-bio-101")
    )
    assert response.ui.meta.presentation.layout == "step_by_step"
    assert spy.requests[0].preferences.needs == ["adhd", "color_vision"]
    assert spy.requests[0].preferences.school_level == "primary"


async def test_a_dyslexic_student_gets_the_reading_aid(service_for, student):
    service, spy = service_for(_profile(student, cognitive_need=CognitiveNeed.DYSLEXIA))
    response = await service.create_experience(
        student, ExperienceRequest(message="Explique la photosynthèse", course_id="demo-bio-101")
    )
    assert response.ui.meta.presentation.reading_aid
    assert response.ui.meta.presentation.layout == "standard"
    assert spy.requests[0].preferences.reading_level == "simplified"  # from the profile


async def test_without_declared_needs_nothing_changes(service_for, student):
    service, spy = service_for(None)
    response = await service.create_experience(
        student, ExperienceRequest(message="Explique la photosynthèse", course_id="demo-bio-101")
    )
    assert response.ui.meta.presentation.layout == "standard"
    assert not response.ui.meta.presentation.reading_aid
    assert spy.requests[0].preferences.needs == []
