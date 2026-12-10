"""The learner reads the visual summary and the video in their own language, even when the course
is in English, and abstract subjects are drawn with objects rather than screens or documents."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tutor_agentic.genai_ext.formats import generate_format, learner_text, wrong_language
from tutor_agentic.genai_ext.loader import load_ext_prompt
from tutor_agentic.schemas.content import GenerationTask, VisualSummaryContent

ENGLISH = {
    "kind": "visual_summary",
    "title": "WSDL Architecture Overview",
    "key_points": [
        {
            "label": "WSDL Elements",
            "detail": "Defines the types, the messages and the bindings of a service in an XML schema.",
        },
        {
            "label": "Abstract vs Concrete",
            "detail": "Separates the abstract operations from the concrete protocol bindings.",
        },
        {
            "label": "Endpoint Definition",
            "detail": "Ports combine the bindings with network addresses to expose the service.",
        },
    ],
    "image_prompt": "two plugs connecting to a socket",
    "alt_text": "Two plugs connecting to a socket, the link between a service and its clients.",
}
FRENCH = {
    **ENGLISH,
    "title": "L'architecture du WSDL",
    "key_points": [
        {
            "label": "Éléments WSDL",
            "detail": "Le WSDL définit les types, les messages et les bindings d'un service dans un schéma XML.",
        },
        {
            "label": "Abstrait et concret",
            "detail": "Il sépare les opérations abstraites des bindings concrets vers un protocole.",
        },
        {
            "label": "Les ports",
            "detail": "Un port associe un binding à une adresse réseau pour exposer le service.",
        },
    ],
    "alt_text": "Deux prises qui se branchent sur une même prise murale, comme un service et ses clients.",
}


def _content(data: dict) -> VisualSummaryContent:
    return VisualSummaryContent.model_validate(data)


def test_english_text_is_detected_for_a_french_learner():
    assert wrong_language(learner_text(_content(ENGLISH)), "fr")
    assert not wrong_language(learner_text(_content(FRENCH)), "fr")


def test_course_terms_in_english_do_not_count_against_french():
    text = "Le binding relie le portType à SOAP et HTTP ; le service expose ses ports et son endpoint WSDL."
    assert not wrong_language(text, "fr")


def test_the_diffusion_prompt_is_not_part_of_what_the_learner_reads():
    assert "plugs connecting" not in learner_text(_content(FRENCH))


def test_arabic_is_expected_in_arabic_script():
    assert wrong_language(learner_text(_content(FRENCH)), "ar")
    assert not wrong_language(
        "يصف ملف WSDL خدمة الويب: الأنواع والرسائل والروابط والمنافذ التي تعرض الخدمة للعملاء.",
        "ar",
    )


def test_short_or_unknown_language_texts_are_left_alone():
    assert not wrong_language("WSDL", "fr")
    assert not wrong_language(learner_text(_content(ENGLISH)), "de")


class _LLM:
    def __init__(self, *answers: dict) -> None:
        self.answers = list(answers)
        self.users: list[str] = []

    def structured(self, system, user, schema, retries: int = 1):
        self.users.append(user)
        return schema.model_validate(self.answers.pop(0))


def _request(language: str = "fr"):
    return SimpleNamespace(
        task=GenerationTask.VISUAL_SUMMARY,
        preferences=SimpleNamespace(
            language=language, reading_level="standard", school_level="university", needs=()
        ),
        context=[],
        topic="WSDL",
        learner_request="Fais-moi une image résumée du WSDL",
        n_items=None,
        critic_feedback=[],
    )


def test_an_answer_in_the_wrong_language_is_asked_again_once():
    llm = _LLM(ENGLISH, FRENCH)
    content, tag = generate_format(llm, _request())
    assert content.title == "L'architecture du WSDL" and len(llm.users) == 2
    assert "langue de l'élève" in llm.users[1]
    assert tag == "visual_summary@v3"


def test_an_answer_in_the_right_language_is_not_asked_again():
    llm = _LLM(FRENCH)
    generate_format(llm, _request())
    assert len(llm.users) == 1


@pytest.mark.parametrize("name", ["visual_summary", "video_lesson"])
def test_prompts_name_the_learners_language(name):
    system, user = load_ext_prompt(name).render(language="fr", school_level="university")
    assert "{language}" not in system + user
    assert "EN CETTE LANGUE" in system


def test_alt_texts_copied_from_the_english_prompt_are_caught():
    scenes_alt = (
        "XML file with brackets above a stack of books. Interlocking gears of various sizes in a line. "
        "Bridge linking a gear to a pipe with a boat on it. Robotic arm assembling the tags into a file."
    )
    data = {**FRENCH, "alt_text": scenes_alt[:290]}
    content = _content(data)
    assert not wrong_language(learner_text(content), "fr")  # the rest is French...
    assert wrong_language(learner_text(content, only="alt_text"), "fr", min_hits=3)  # ...not this
    llm = _LLM(data, FRENCH)
    generate_format(llm, _request())
    assert len(llm.users) == 2
