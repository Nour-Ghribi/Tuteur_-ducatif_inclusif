"""LangGraph nodes. Each returns a partial state update; none raises on dependency failure.

Only routing (intent), the critic loop and recovery make decisions; the other nodes are plain
service calls wrapped with typed error handling.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from ..config import Settings
from ..errors import AdapterError
from ..history import RECURRING_THRESHOLD, HistorySnapshot
from ..inclusion import adapt_png
from ..integrations.contracts import (
    ActivityOption,
    AnswerEvaluationRequest,
    ColorAdaptationRequest,
    ContextPassage,
    GenerationPreferences,
    GenerationRequest,
    ImageDescriptionRequest,
    LearnerFeatures,
    LearningSummariesRequest,
    RecommendationServiceRequest,
    RemediationInput,
    RetrievalRequest,
)
from ..integrations.convert import question_for
from ..integrations.diffusion import audience_for
from ..integrations.registry import AdapterSet
from ..routing.intents import DEFAULT_ITEM_COUNT, INTENT_TO_TASK, Intent
from ..routing.router import IntentRouter
from ..schemas import ui
from ..schemas.common import (
    AccessibilityPreferences,
    ActivityType,
    ColorVisionDeficiency,
    Difficulty,
    Workflow,
)
from ..schemas.content import GenerationTask, QuizItem, ReportSummaryContent
from ..schemas.responses import ResponseStatus
from ..state import (
    AnswerEvaluation,
    GenerationOutcome,
    NodeError,
    RecommendationOutcome,
    TutorState,
    WorkflowPlan,
    has_fatal_error,
)
from ..telemetry import VERIFICATION_RESULT, Telemetry
from . import ui_planner
from .verification import verify

# Lazy import annotation to avoid circular at module load
if TYPE_CHECKING:
    from ..audio import SpeechServiceTTS, TTSAdapter

Update = dict[str, Any]
MAX_IMAGES = 2

# Fatal error -> localizable reason shown in the fallback block.
REASON_BY_NODE = {
    "generate_content": "generation_unavailable",
    "verify_content": "content_verification_failed",
    "recommend_activity": "recommendation_unavailable",
    "load_report_data": "report_data_unavailable",
}

log = logging.getLogger(__name__)


@dataclass
class GraphDependencies:
    adapters: AdapterSet
    intent_router: IntentRouter
    settings: Settings
    telemetry: Telemetry
    tts: TTSAdapter | SpeechServiceTTS | None = None  # optional read-aloud (karaoke)


def _language(state: TutorState) -> str:
    """Resolved language: request field → profile preference → default 'fr'."""
    # 1. Explicit language on the current request
    for key in ("experience", "answer_submission", "recommendation_request", "report_request"):
        if (request := state.get(key)) is not None and request.language:
            return request.language
    # 2. Language stored in state from the student profile
    if lang := state.get("student_language"):
        return lang
    # 3. Hard default
    return "fr"


# The tone of a level when only the age group is known (e.g. a child: primary).
_LEVEL_FOR_AGE = {
    "child": "primary",
    "middle": "middle",
    "high": "high",
    "university": "university",
    "adult": "adult_learning",
}


def _school_level(state: TutorState) -> str:
    """Resolved school level for prompt tone, from TutorState (loaded from profile): the
    declared school level, else the one of the student's age group, else middle."""
    if sl := state.get("school_level"):
        return sl.value if hasattr(sl, "value") else str(sl)
    if age := state.get("age_group"):
        return _LEVEL_FOR_AGE.get(age.value if hasattr(age, "value") else str(age), "middle")
    return "middle"


def _value(field) -> str | None:
    return field.value if hasattr(field, "value") else (str(field) if field else None)


def learner_needs(state: TutorState) -> list[str]:
    """The needs the student declared in their profile, as prompt instruction keys."""
    needs: list[str] = []
    cognitive = _value(state.get("cognitive_need"))
    if cognitive and cognitive != "none":
        needs.append(cognitive)
    vision = _value(state.get("vision_need"))
    if vision in ("low_vision", "blind"):
        needs.append(vision)
    elif vision in ("protanopia", "deuteranopia", "tritanopia"):
        needs.append("color_vision")
    hearing = _value(state.get("hearing_need"))
    if hearing and hearing != "none":
        needs.append("hearing")
    return needs


def _listens_first(state: TutorState) -> bool:
    experience = state.get("experience")
    reader = bool(experience and experience.preferences.screen_reader_optimized)
    return reader or _value(state.get("vision_need")) == "blind"


def _audience(state: TutorState) -> str:
    """Who the illustrations are drawn for (child / teen / adult), from the student's profile."""
    age = state.get("age_group")
    return audience_for(age.value if hasattr(age, "value") else age, _school_level(state))


def _baseline_difficulty(state: TutorState) -> Difficulty | None:
    """Default difficulty from the student's school level (overridden by RL later).

    primary/middle → easy   high/university/adult_learning → medium
    Returns None when no school_level is set so the RL policy is not constrained.
    """
    from ..profiles.defaults import SCHOOL_LEVEL_DIFFICULTY
    sl = _school_level(state)
    raw = SCHOOL_LEVEL_DIFFICULTY.get(sl)  # type: ignore[arg-type]
    if raw is None:
        return None
    try:
        return Difficulty(raw)
    except ValueError:
        return None


def _preferences(state: TutorState) -> AccessibilityPreferences:
    for key in ("experience", "answer_submission", "recommendation_request"):
        if (request := state.get(key)) is not None:
            return request.preferences
    return AccessibilityPreferences()


def _course_id(state: TutorState) -> str:
    if (issued := state.get("issued_question")) is not None:
        return issued.course_id
    for key in ("experience", "recommendation_request"):
        if (request := state.get(key)) is not None:
            return request.course_id
    report = state["report_request"]
    return report.course_id or report.class_id


def _option_text(item: QuizItem, option_id: str | None) -> str:
    return next((o.text for o in item.options if o.option_id == option_id), "")


def default_activity_catalog(topic: str) -> list[ActivityOption]:
    # Phase 3: replaced by the activities actually available for the course.
    return [
        ActivityOption(activity_type=a, difficulty=d, topic=topic)
        for a in ActivityType
        for d in Difficulty
    ]


class TutorNodes:
    def __init__(self, deps: GraphDependencies) -> None:
        self._deps = deps
        self._adapters = deps.adapters

    # --- entry ---------------------------------------------------------------------------------

    async def intake(self, state: TutorState) -> Update:
        workflow = state["workflow"]
        if workflow is Workflow.TEACHER_REPORT and state.get("actor_role") != "teacher":
            # Defence in depth: the application layer already enforces this.
            return {"errors": [NodeError(node="intake", code="forbidden", fatal=True)]}
        if workflow is not Workflow.EXPERIENCE:
            return {}
        request = state["experience"]
        decision = await self._deps.intent_router.decide(request.message, request.requested_format)
        return {"intent": decision, "warnings": [decision.warning] if decision.warning else []}

    def plan_experience(self, state: TutorState) -> Update:
        request = state["experience"]
        intent = state["intent"].intent
        task = INTENT_TO_TASK[intent]
        n_items = None
        if intent is Intent.NEW_EXERCISE:
            n_items = 1
        elif task in DEFAULT_ITEM_COUNT:
            n_items = state["intent"].n_items or DEFAULT_ITEM_COUNT[task]
        topic = request.topic or request.message[:200]
        # The query mirrors what the GenAI module searches for, so page checks see the same passages.
        if task in (GenerationTask.QUIZ, GenerationTask.FLASHCARDS):
            query = topic
        elif task is GenerationTask.EXPLANATION:
            query = question_for(topic, request.message)
        else:
            query = " ".join(filter(None, [request.topic, request.message]))
        plan = WorkflowPlan(
            task=task,
            topic=topic,
            retrieval_query=query[:2000],
            needs_retrieval=True,
            needs_recommendation=request.adaptive
            and (intent is Intent.NEW_EXERCISE or request.previous_activity is not None),
            n_items=n_items,
            difficulty=_baseline_difficulty(state),
        )
        return {"plan": plan, "generation_attempts": 0}

    # --- adapter nodes -------------------------------------------------------------------------

    async def retrieve_context(self, state: TutorState) -> Update:
        plan = state["plan"]
        top_k = min(20, max(self._deps.settings.rag_top_k, plan.n_items or 0))
        try:
            response = await self._adapters.retrieval.retrieve(
                RetrievalRequest(
                    query=plan.retrieval_query,
                    course_id=_course_id(state),
                    top_k=top_k,
                    language=_language(state),
                )
            )
        except AdapterError as exc:
            return {
                "context": [],
                "retrieval_status": "unavailable",
                "warnings": ["retrieval_unavailable"],
                "errors": [NodeError(node="retrieve_context", code=exc.code, service=exc.service)],
            }
        update: Update = {
            "context": response.chunks,
            "retrieval_status": "ok" if response.chunks else "empty",
            "simulated_services": ["rag"] if response.simulated else [],
        }
        if not response.chunks:
            update["warnings"] = ["no_context_found"]
        return update

    async def generate_content(self, state: TutorState) -> Update:
        plan = state["plan"]
        attempts = state.get("generation_attempts", 0) + 1
        if plan.needs_retrieval and state.get("retrieval_status") == "empty":
            # Nothing in the course: do not let a model answer from its own knowledge.
            return {"generation": None, "generation_attempts": attempts}

        previous = state.get("verification")
        prefs = _preferences(state)
        experience = state.get("experience")
        report = state.get("report_data")
        period = state.get("report_request")
        request = GenerationRequest(
            task=plan.task,
            topic=plan.topic,
            learner_request=experience.message if experience else None,
            context=[
                ContextPassage(passage_id=c.chunk_id, page=c.source.page, text=c.text)
                for c in state.get("context", [])
            ],
            report_aggregates=report.topics if report else None,
            report_period=f"{period.period_start} → {period.period_end}" if period else None,
            preferences=GenerationPreferences(
                reading_level="simplified" if prefs.simplified_language else "standard",
                max_segment_chars=400 if prefs.short_segments else 1200,
                language=_language(state),
                school_level=_school_level(state),
                needs=learner_needs(state),
            ),
            n_items=plan.n_items,
            difficulty=plan.difficulty,
            remediation=state.get("remediation_input")
            if plan.task is GenerationTask.REMEDIATION
            else None,
            critic_feedback=previous.issues if previous and not previous.passed else [],
        )
        if (
            plan.task is GenerationTask.REMEDIATION
            and (request.remediation is None or not request.remediation.strategy_id)
        ):
            # No RL decision, no adaptive remediation: never invent an unattributed strategy.
            return {
                "generation": None,
                "generation_attempts": attempts,
                "warnings": ["remediation_requires_rl_strategy"],
                "errors": [
                    NodeError(
                        node="generate_content",
                        code="rl_strategy_missing",
                        service="rl",
                        fatal=state["workflow"] is not Workflow.ANSWER,
                    )
                ],
            }
        try:
            response = await self._adapters.generation.generate(request)
        except AdapterError as exc:
            return {
                "generation": None,
                "generation_attempts": attempts,
                "warnings": ["generation_unavailable"],
                "errors": [
                    NodeError(
                        node="generate_content",
                        code=exc.code,
                        service=exc.service,
                        # A failed remediation still leaves useful answer feedback.
                        fatal=state["workflow"] is not Workflow.ANSWER,
                    )
                ],
            }
        return {
            "generation": GenerationOutcome(
                content=response.content,
                prompt_version=response.prompt_version,
                model_id=response.model_id,
                pages_used=response.pages_used,
                invalid_citations=response.invalid_citations,
            ),
            "generation_attempts": attempts,
            "simulated_services": ["genai"] if response.simulated else [],
        }

    def verify_content(self, state: TutorState) -> Update:
        plan = state["plan"]
        generation = state["generation"]
        attempts = state.get("generation_attempts", 1)
        context_pages = (
            {c.source.page for c in state.get("context", []) if c.source.page}
            if state.get("retrieval_status") == "ok"
            else None
        )
        report = verify(
            plan,
            generation.content,
            context_pages=context_pages,
            invalid_citations=generation.invalid_citations
            if plan.task is GenerationTask.EXPLANATION
            else None,
        )
        self._deps.telemetry.emit(
            VERIFICATION_RESULT,
            workflow=state["workflow"].value,
            task=plan.task.value if plan.task else None,
            passed=report.passed,
            attempt=attempts,
            checks=",".join(report.checks_run),
            issues=",".join(report.issues) or None,
            notes=",".join(report.notes) or None,
        )
        update: Update = {"verification": report}
        if not report.passed and attempts >= self._deps.settings.max_generation_attempts:
            update |= {
                "generation": None,
                "warnings": ["content_verification_failed"],
                "errors": [
                    NodeError(
                        node="verify_content",
                        code="content_verification_failed",
                        fatal=state["workflow"] is not Workflow.ANSWER,
                    )
                ],
            }
        return update

    async def evaluate_answer(self, state: TutorState) -> Update:
        issued = state["issued_question"]
        item = issued.item
        submission = state["answer_submission"]
        answer = submission.answer

        def invalid(code: str) -> Update:
            return {"errors": [NodeError(node="evaluate_answer", code=code, fatal=True)]}

        if item.item_type in ("mcq", "true_false"):
            if answer.selected_option_id is None:
                return invalid("invalid_answer_format")
            correct = answer.selected_option_id == item.correct_option_id
            evaluation = AnswerEvaluation(
                question_id=item.item_id,
                is_correct=correct,
                score=1.0 if correct else 0.0,
                observed_errors=[] if correct else ["selected_incorrect_option"],
                method="answer_key",
            )
            simulated: list[str] = []
            student_text = _option_text(item, answer.selected_option_id)
            correct_text = _option_text(item, item.correct_option_id)
        else:
            if answer.text is None:
                return invalid("invalid_answer_format")
            try:
                result = await self._adapters.evaluation.evaluate(
                    AnswerEvaluationRequest(
                        question_prompt=item.prompt,
                        reference_answer=item.reference_answer,
                        student_answer=answer.text,
                        language=submission.language or _language(state),
                    )
                )
            except AdapterError as exc:
                return {
                    "errors": [
                        NodeError(
                            node="evaluate_answer",
                            code="evaluation_unavailable",
                            service=exc.service,
                            fatal=True,
                        )
                    ]
                }
            evaluation = AnswerEvaluation(
                question_id=item.item_id,
                is_correct=result.is_correct,
                score=result.score,
                observed_errors=result.observed_errors,
                method="genai_evaluator",
            )
            simulated = ["genai"] if result.simulated else []
            student_text, correct_text = answer.text, item.reference_answer or ""

        wrong = not evaluation.is_correct
        update: Update = {
            "evaluation": evaluation,
            "plan": WorkflowPlan(
                task=GenerationTask.REMEDIATION if wrong else None,
                topic=issued.topic,
                # Same string the GenAI module searches for in remediate().
                retrieval_query=f"{item.prompt} {correct_text}"[:2000],
                needs_retrieval=wrong,
                # A wrong answer always needs the RL decision first: it selects the remediation
                # strategy that GenAI then writes (RL -> retrieval -> generation).
                # A recovered retry closes the loop: no new RL decision (it would never be
                # rewarded and would distort the decision counters).
                needs_recommendation=(
                    submission.request_recommendation
                    and issued.recovery_for_recommendation_id is None
                )
                or wrong,
                show_recommendation=submission.request_recommendation,
                n_items=1 if wrong else None,
            ),
            "generation_attempts": 0,
            "simulated_services": simulated,
        }
        if wrong:
            history = state.get("history") or HistorySnapshot()
            update["remediation_input"] = RemediationInput(
                question=item.prompt,
                student_answer=student_text or "(aucune réponse)",
                correct_answer=correct_text or item.prompt,
                history=history.error_labels[:5],
            )
        return update

    async def recommend_activity(self, state: TutorState) -> Update:
        workflow = state["workflow"]
        fatal = workflow is Workflow.LEARNING_PATH
        student_ref = state.get("student_ref")
        if not student_ref:
            return {
                "recommendation": None,
                "warnings": ["recommendation_requires_learner"],
                "errors": [
                    NodeError(node="recommend_activity", code="missing_learner", fatal=fatal)
                ],
            }

        history = state.get("history") or HistorySnapshot()
        evaluation = state.get("evaluation")
        if workflow is Workflow.LEARNING_PATH:
            topic = state["recommendation_request"].topic
            last = None
        else:
            topic = state["plan"].topic
            previous = state["experience"].previous_activity if "experience" in state else None
            last = (
                ("correct" if evaluation.is_correct else "incorrect")
                if evaluation
                else (previous.outcome if previous else None)
            )
        scores = [*history.recent_scores, *([evaluation.score] if evaluation else [])][-10:]

        consecutive_failures = 0
        for score in reversed(scores):
            if score >= 0.5:
                break
            consecutive_failures += 1
        prior_scores = scores[:-1] if evaluation else scores
        trend = None
        if len(scores) >= 6:
            trend = sum(scores[-3:]) / 3 - sum(scores[-6:-3]) / 3

        features = LearnerFeatures(
            recent_scores=scores,
            avg_time_s=history.avg_time_s,
            last_outcome=last,
            # Accessibility preferences are generation constraints, never policy penalties.
            declared_needs=[],
            prior_answer_count=history.attempts_total,
            skill_attempt_count_prior=len(prior_scores),
            skill_accuracy_prior=(sum(prior_scores) / len(prior_scores)) if prior_scores else None,
            consecutive_failures=consecutive_failures,
            recent_performance_trend=trend,
            # Time of the answer being remediated; unknown (masked) when not measured. The
            # historical average is a different quantity and must not stand in for it.
            time_since_previous_answer_s=(
                max(0.0, time.time() - history.last_attempt_at)
                if history.last_attempt_at is not None
                else None
            ),
            current_response_time_s=(
                submission.time_spent_s
                if (submission := state.get("answer_submission")) is not None
                else None
            ),
        )

        catalog = default_activity_catalog(topic[:200])
        try:
            response = await self._adapters.recommendation.recommend(
                RecommendationServiceRequest(
                    student_ref=student_ref,
                    course_id=_course_id(state),
                    topic=topic[:200],
                    features=features,
                    available_activities=catalog,
                )
            )
        except AdapterError as exc:
            return {
                "recommendation": None,
                "warnings": ["recommendation_unavailable"],
                "errors": [
                    NodeError(
                        node="recommend_activity", code=exc.code, service=exc.service, fatal=fatal
                    )
                ],
            }

        offered = {(o.activity_type, o.difficulty, o.topic) for o in catalog}
        if (response.activity_type, response.difficulty, response.topic) not in offered:
            return {
                "recommendation": None,
                "warnings": ["recommendation_not_available"],
                "errors": [
                    NodeError(
                        node="recommend_activity",
                        code="recommendation_not_available",
                        service="rl",
                        fatal=fatal,
                    )
                ],
            }
        recommendation = RecommendationOutcome(
                recommendation_id=response.recommendation_id,
                activity_type=response.activity_type,
                difficulty=response.difficulty,
                topic=response.topic,
                rationale=response.rationale,
                policy_version=response.policy_version,
                proposed_strategy_id=response.proposed_strategy_id,
                delivered_strategy_id=response.delivered_strategy_id,
                policy_type=response.policy_type,
                policy_provenance=response.policy_provenance,
                fallback_reason=response.fallback_reason,
                state_hash=response.state_hash,
                action_scores=response.action_scores,
            )
        result: Update = {
            "recommendation": recommendation,
            "simulated_services": ["rl"] if response.simulated else [],
        }
        if remediation := state.get("remediation_input"):
            result["remediation_input"] = remediation.model_copy(
                update={"strategy_id": response.delivered_strategy_id}
            )
        return result

    async def load_report_data(self, state: TutorState) -> Update:
        request = state["report_request"]
        try:
            data = await self._adapters.learning_records.summaries(
                LearningSummariesRequest(
                    class_id=request.class_id,
                    course_id=request.course_id,
                    period_start=request.period_start,
                    period_end=request.period_end,
                )
            )
        except AdapterError as exc:
            return {
                "errors": [
                    NodeError(
                        node="load_report_data", code=exc.code, service=exc.service, fatal=True
                    )
                ]
            }
        plan = WorkflowPlan(
            task=GenerationTask.REPORT_SUMMARY if data.topics else None,
            topic=request.course_id or request.class_id,
            retrieval_query="",
            needs_retrieval=False,
        )
        return {
            "report_data": data,
            "plan": plan,
            "generation_attempts": 0,
            "simulated_services": ["learning_records"] if data.simulated else [],
        }

    # --- inclusion -----------------------------------------------------------------------------

    async def attach_images(self, state: TutorState) -> Update:
        """Course figures from the retrieved pages, always with alt text; colour-adapted on request.

        Skipped when the learner declared reduced visual complexity. A missing description becomes
        an explicit placeholder, never an invented caption.
        """
        if state["workflow"] is not Workflow.EXPERIENCE or not state.get("generation"):
            return {}
        prefs = state["experience"].preferences
        if prefs.reduced_visual_complexity:
            return {}
        refs = list(dict.fromkeys(r for c in state.get("context", []) for r in c.image_refs))[
            :MAX_IMAGES
        ]
        blocks: list[ui.UIBlock] = []
        warnings: list[str] = []
        simulated: list[str] = []
        inclusion = self._adapters.inclusion
        for ref in refs:
            asset_id, adapted = ref, False
            if prefs.color_vision is not ColorVisionDeficiency.NONE:
                try:
                    result = await inclusion.adapt_colors(
                        ColorAdaptationRequest(image_ref=ref, deficiency=prefs.color_vision)
                    )
                    asset_id, adapted = result.adapted_image_ref, True
                    if result.simulated:
                        simulated.append("inclusion")
                except AdapterError:
                    warnings.append("color_adaptation_failed")
            try:
                described = await inclusion.describe_image(
                    ImageDescriptionRequest(
                        image_ref=ref,
                        language=_language(state),
                        detail="long" if prefs.screen_reader_optimized else "short",
                    )
                )
                blocks.append(
                    ui.ImageBlock(
                        asset_id=asset_id,
                        alt_text=described.alt_text,
                        long_description=described.long_description
                        if prefs.screen_reader_optimized
                        else None,
                        adapted=adapted,
                    )
                )
                if described.simulated:
                    simulated.append("inclusion")
            except AdapterError:
                warnings.append("image_description_unavailable")
                blocks.append(
                    ui.ImageBlock(
                        asset_id=asset_id, description_source="placeholder", adapted=adapted
                    )
                )
        return {"image_blocks": blocks, "warnings": warnings, "simulated_services": simulated}

    # --- visual summary (diffusion) ------------------------------------------------------------

    async def generate_visual(self, state: TutorState) -> Update:
        """Paints the illustration of a visual summary and composes the summary picture.

        The diffusion service paints the scene described by the generated ``image_prompt``; the
        title and key points are written by the platform (diffusion models write text badly).
        Without the service, or when it fails, the picture is drawn without illustration and the
        key points stay on the page as text.
        """
        from ..schemas.content import VisualSummaryContent

        generation = state.get("generation")
        if generation is None or has_fatal_error(state):
            return {}
        content = generation.content
        if not isinstance(content, VisualSummaryContent):
            return {}
        illustration, warnings, credit = None, [], None
        generator = self._adapters.image_generator
        if generator is not None:
            # same prompt, same seed: a summary asked twice gets the same picture
            seed = int.from_bytes(hashlib.sha256(content.image_prompt.encode()).digest()[:4], "big")
            try:
                illustration = await generator.illustrate(
                    content.image_prompt, seed=seed, audience=_audience(state)
                )
                deficiency = _preferences(state).color_vision  # drawn for the declared colour vision
                if deficiency is not ColorVisionDeficiency.NONE:
                    illustration = replace(
                        illustration, png=await asyncio.to_thread(adapt_png, illustration.png, deficiency)
                    )
                credit = f"Illustration : IA ({illustration.model}), à vérifier avec ton cours"
            except AdapterError:
                warnings.append("illustration_unavailable")
        try:
            block = await asyncio.to_thread(
                self._render_visual,
                content,
                illustration.png if illustration else None,
                _language(state),
                credit,
            )
        except Exception:  # the key points are still on the page as text
            return {"warnings": [*warnings, "visual_generation_failed"]}
        return {"visual_block": block, "warnings": warnings} if block else {"warnings": warnings}

    # --- explanatory video (diffusion + speech) ------------------------------------------------

    async def generate_lesson(self, state: TutorState) -> Update:
        """Turns a generated video lesson into scenes the browser plays in order.

        Each scene gets its illustration from the diffusion service and its narration, timed word
        by word, from the speech service; both run concurrently for all scenes (each service
        queues its own GPU work). A scene whose media failed keeps its text, and the transcript
        planned by plan_ui stays under the player.
        """
        from ..schemas.content import VideoLessonContent

        generation = state.get("generation")
        if generation is None or has_fatal_error(state):
            return {}
        content = generation.content
        if not isinstance(content, VideoLessonContent):
            return {}
        assets = self._deps.adapters.assets
        if assets is None:
            return {"warnings": ["video_generation_failed"]}
        language = _language(state)
        speed = getattr(_preferences(state), "audio_speed", 1.0) or 1.0
        audience = _audience(state)  # drawing style for the learner's age
        results = await asyncio.gather(
            *(
                self._lesson_scene(scene, language, speed, audience, _preferences(state).color_vision)
                for scene in content.scenes
            )
        )
        scenes = [scene for scene, _, _ in results]
        warnings = []
        if self._adapters.image_generator is not None and any(not ok for _, ok, _ in results):
            warnings.append("illustration_unavailable")
        if self._deps.tts is None or any(not ok for _, _, ok in results):
            warnings.append("narration_unavailable")
        credit = (
            "Illustrations : IA, à vérifier avec ton cours"
            if any(s.image_asset_id for s in scenes)
            else None
        )
        video_id, video_ms = await self._lesson_video(content.title, scenes, language, credit)
        block = ui.VideoLessonBlock(
            title=content.title,
            scenes=scenes,
            language=language,
            credit=credit,
            video_asset_id=video_id,
            video_duration_ms=video_ms,
        )
        return {"lesson_block": block, "warnings": warnings}

    async def _lesson_video(self, title: str, scenes, language: str, credit: str | None):
        """The scenes as one MP4 (to play, slow down and download); (None, 0) when it cannot be
        made: the browser then plays the scenes one after the other."""
        from ..video.lesson_mp4 import (
            SceneMedia,
            VideoRenderUnavailable,
            Word,
            can_render,
            render_lesson_mp4,
        )

        if not can_render(language) or not any(s.image_asset_id or s.audio_asset_id for s in scenes):
            return None, 0
        assets = self._deps.adapters.assets

        def file(asset_id):
            asset = assets.get(asset_id) if asset_id else None
            return asset.path if asset else None

        media = [
            SceneMedia(
                heading=s.heading,
                narration=s.narration,
                image=file(s.image_asset_id),
                audio=file(s.audio_asset_id),
                duration_ms=s.duration_ms,
                words=[Word(w.word, w.start_ms, w.end_ms) for w in s.word_timestamps],
            )
            for s in scenes
        ]
        directory = self._deps.settings.images_dir / "lessons"
        try:
            path, duration_ms = await asyncio.wait_for(
                asyncio.to_thread(render_lesson_mp4, title, media, directory, credit=credit),
                timeout=self._deps.settings.video_render_timeout_s,
            )
        except (VideoRenderUnavailable, OSError, ValueError, TimeoutError):
            log.warning("lesson video not rendered, scenes played instead", exc_info=True)
            return None, 0
        return assets.register(path).asset_id, duration_ms

    async def _lesson_scene(
        self, scene, language: str, speed: float, audience: str, color_vision=ColorVisionDeficiency.NONE
    ):
        """One scene's media; returns (view, illustration ok, narration ok)."""
        image_id, image_ok = None, True
        audio_id, duration_ms, words, audio_ok = None, 0, [], True
        assets = self._deps.adapters.assets
        lessons_dir = self._deps.settings.images_dir / "lessons"

        async def paint():
            nonlocal image_id, image_ok
            generator = self._adapters.image_generator
            if generator is None:
                return
            seed = int.from_bytes(hashlib.sha256(scene.image_prompt.encode()).digest()[:4], "big")
            try:
                illustration = await generator.illustrate(
                    scene.image_prompt, seed=seed, audience=audience
                )
            except AdapterError as exc:
                log.warning("scene illustration failed: %s", exc)
                image_ok = False
                return
            from ..visual import annotate, save

            picture = await asyncio.to_thread(adapt_png, illustration.png, color_vision)
            png = await asyncio.to_thread(annotate, picture, scene.labels, language=language)
            path = await asyncio.to_thread(save, png, lessons_dir)
            image_id = assets.register(path).asset_id

        async def narrate():
            nonlocal audio_id, duration_ms, words, audio_ok
            if self._deps.tts is None:
                return
            try:
                result = await asyncio.to_thread(
                    self._deps.tts.synthesize,
                    scene.narration,
                    speed=speed,
                    karaoke=True,
                    language=language,
                )
            except Exception:
                log.warning("scene narration failed", exc_info=True)
                audio_ok = False
                return
            suffix = ".wav" if result.mime_type == "audio/wav" else ".mp3"
            digest = hashlib.sha256(result.audio_bytes).hexdigest()[:20]
            path = lessons_dir / f"narration-{digest}{suffix}"
            lessons_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(result.audio_bytes)
            audio_id = assets.register(path).asset_id
            duration_ms = result.duration_ms
            words = [
                ui.WordTimestampView(word=w.word[:100], start_ms=w.start_ms, end_ms=w.end_ms)
                for w in result.word_timestamps[:400]
            ]

        await asyncio.gather(paint(), narrate())
        view = ui.VideoSceneView(
            heading=scene.heading,
            narration=scene.narration,
            image_asset_id=image_id,
            alt_text=_with_labels(scene.alt_text, scene.labels if image_id else ()),
            audio_asset_id=audio_id,
            duration_ms=duration_ms,
            word_timestamps=words,
        )
        return view, image_ok, audio_ok

    def _render_visual(self, content, illustration: bytes | None, language: str, credit):
        from ..visual import annotate, compose, save

        assets = self._deps.adapters.assets
        if assets is None:
            return None
        if illustration:  # the figure's labels, written by the platform
            illustration = annotate(illustration, content.labels, language=language)
        png = compose(content, illustration, language=language, credit=credit)
        path = save(png, self._deps.settings.images_dir / "visual_summaries")
        details = "\n".join(f"{p.label} : {p.detail}" for p in content.key_points)
        named = _label_list(content.labels) if illustration else ""
        return ui.ImageBlock(
            asset_id=assets.register(path).asset_id,
            alt_text=content.alt_text,
            long_description="\n".join(filter(None, (content.title, details, named)))[:2000],
        )

    # --- audio (Step 7) -----------------------------------------------------------------------

    async def generate_audio(self, state: TutorState) -> Update:
        """Generate TTS audio for the response blocks, if the student's profile requests it.

        Runs only when:
          1. A speech backend is configured (TUTOR_SPEECH_SERVICE_URL or TUTOR_TTS_MODEL).
          2. The student's preferences have audio_enabled=True (from profile).
          3. The workflow produced content (not a fallback).

        The audio asset is registered in AssetRegistry and an AudioBlock is added
        to the state; plan_ui inserts it at the top of the response.
        """
        if self._deps.tts is None:
            return {}

        # Check audio preference — stored in rendering_preferences via profile
        prefs = _preferences(state)
        audio_enabled = getattr(prefs, "audio_enabled", False)
        if not audio_enabled:
            return {}

        # Only generate audio when we have real content blocks
        ui_blocks = state.get("ui_blocks") or []
        if not ui_blocks or state.get("fallback_used"):
            return {}
        generation = state.get("generation")
        if generation is not None and generation.content.kind == "video_lesson":
            return {}  # its scenes are narrated already

        # Extract plain text from UI blocks
        from ..audio import extract_text_for_tts
        text = extract_text_for_tts(ui_blocks)
        if not text:
            return {}

        # Determine speed from preferences
        speed = getattr(prefs, "audio_speed", 1.0) or 1.0
        karaoke = getattr(prefs, "karaoke_mode", False)

        try:
            result = await asyncio.to_thread(
                self._deps.tts.synthesize,
                text,
                speed=speed,
                karaoke=karaoke,
                language=_language(state),
            )
        except Exception:
            log.warning("audio generation failed", exc_info=True)
            return {"warnings": ["audio_generation_failed"]}

        # Register the audio as an asset
        assets = self._deps.adapters.assets
        if assets is None:
            return {"warnings": ["audio_generation_failed"]}

        import tempfile
        suffix = ".wav" if result.mime_type == "audio/wav" else ".mp3"
        with tempfile.NamedTemporaryFile(
            suffix=suffix, delete=False, dir=str(self._deps.settings.images_dir)
        ) as f:
            f.write(result.audio_bytes)
            audio_path = f.name

        from pathlib import Path as _Path
        asset = assets.register(_Path(audio_path))

        timestamps = [
            ui.WordTimestampView(
                word=w.word[:100],
                start_ms=w.start_ms,
                end_ms=w.end_ms,
            )
            for w in result.word_timestamps
        ]

        audio_block = ui.AudioBlock(
            asset_id=asset.asset_id,
            duration_ms=result.duration_ms,
            word_timestamps=timestamps,
            speed=speed,
            language=_language(state),
        )
        return {"audio_block": audio_block}

    # --- video (Step 10) -----------------------------------------------------------------------

    async def generate_video(self, state: TutorState) -> Update:
        """Generate a short summary video from the response content.

        Runs only when:
          1. TUTOR_VIDEO_ENABLED=true in settings.
          2. The workflow produced ExplanationContent (video summaries are for explanations).
          3. No fatal error in the state.

        The video is built in a thread (CPU-bound), registered as an asset,
        and a VideoBlock is prepended to the response after the audio block.
        """
        if not self._deps.settings.video_enabled:
            return {}

        generation = state.get("generation")
        if generation is None or has_fatal_error(state):
            return {}

        content = generation.content
        # Only generate videos for explanation-type content
        if getattr(content, "kind", None) not in ("explanation", "steps", "concept_cards", "flashcards"):
            return {}

        plan = state.get("plan")
        topic = plan.topic if plan else ""

        try:
            video_block = await asyncio.to_thread(
                self._render_video, content, topic
            )
            if video_block is None:
                return {}
            return {"video_block": video_block}
        except ImportError:
            # Pillow or moviepy not installed — skip silently
            return {"warnings": ["video_unavailable"]}
        except Exception:
            return {"warnings": ["video_generation_failed"]}

    def _render_video(self, content, topic: str):
        """CPU-bound: build slides + render MP4. Called in a thread."""
        import tempfile
        from pathlib import Path as _Path

        from ..video import render_slides_to_mp4, script_from_content

        slides = script_from_content(content, topic)
        max_slides = self._deps.settings.video_max_slides
        slides = slides[:max_slides]

        # Write to a temp file in the images directory
        images_dir = self._deps.settings.images_dir
        images_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            suffix=".mp4", delete=False, dir=str(images_dir)
        ) as f:
            video_path = _Path(f.name)

        render_slides_to_mp4(slides, video_path)

        # Register as asset
        assets = self._deps.adapters.assets
        if assets is None:
            video_path.unlink(missing_ok=True)
            return None

        asset = assets.register(video_path)
        total_s = sum(s.duration_s for s in slides)

        return ui.VideoBlock(
            asset_id=asset.asset_id,
            duration_s=round(total_s, 1),
            slide_count=len(slides),
            topic=topic[:200] or "Résumé",
        )

    def plan_ui(self, state: TutorState) -> Update:
        workflow = state["workflow"]
        generation = state.get("generation")
        content = generation.content if generation else None
        if content is not None:
            # Issued question ids must be unique across requests and learners.
            content = ui_planner.with_unique_item_ids(content, state["request_id"][:16])
        evidence = (
            "recurring" if state.get("evidence_count", 1) >= RECURRING_THRESHOLD else "single"
        )
        blocks: list[ui.UIBlock] = []

        if workflow is Workflow.ANSWER:
            blocks.append(
                ui_planner.feedback_block(state["evaluation"], state["issued_question"].item)
            )
        if workflow is Workflow.TEACHER_REPORT:
            blocks.extend(ui_planner.report_blocks(state["report_data"]))
            if isinstance(content, ReportSummaryContent):
                blocks.extend(ui_planner.content_blocks(content))
        elif content is not None:
            blocks.extend(ui_planner.content_blocks(content, evidence=evidence))
            # Figures follow the title: they belong to the content they illustrate.
            at = 1 if blocks and blocks[0].type == "heading" else 0
            blocks[at:at] = state.get("image_blocks", [])
        elif workflow is Workflow.EXPERIENCE and not has_fatal_error(state):
            blocks.append(ui.CalloutBlock(tone="info", message_code="no_course_content"))
        plan = state.get("plan")
        if (rec := state.get("recommendation")) is not None and (
            plan is None or plan.show_recommendation
        ):
            blocks.append(
                ui_planner.recommendation_block(rec, self._deps.settings.rl_diagnostics)
            )

        if not blocks:
            blocks = [ui.FallbackBlock(reason_code="nothing_to_display")]
        # Audio, video and the summary picture are produced after this node, in parallel:
        # ``finalize`` puts them first.
        return {"ui_blocks": blocks, "issued_questions": ui_planner.issued_items(content)}

    def recover(self, state: TutorState) -> Update:
        fatal = next((e for e in state.get("errors", []) if e.fatal), None)
        reason = "internal_error"
        if fatal is not None:
            reason = REASON_BY_NODE.get(fatal.node, fatal.code)
        return {
            "ui_blocks": [ui.FallbackBlock(reason_code=reason)],
            "fallback_used": True,
            "issued_questions": [],
        }

    def finalize(self, state: TutorState) -> Update:
        generation = state.get("generation")
        verification = state.get("verification")
        notes = verification.notes if verification else []
        warnings = list(dict.fromkeys([*state.get("warnings", []), *notes]))[:20]
        fallback_used = state.get("fallback_used", False)
        context = state.get("context", [])

        if state["workflow"] in (Workflow.EXPERIENCE, Workflow.ANSWER) and generation:
            grounding = "context_provided" if context else "no_context"
        else:
            grounding = "not_applicable"
        meta = {
            "language": _language(state),
            "grounding": grounding,
            "sources": [c.source.model_dump() for c in context][:20] if generation else [],
            "verification": verification.model_dump() if verification else None,
            "simulated": bool(state.get("simulated_services")),
            "simulated_services": sorted(set(state.get("simulated_services", []))),
            "fallback_used": fallback_used,
            "warnings": warnings,
            "prompt_version": generation.prompt_version if generation else None,
            "model_id": generation.model_id if generation else None,
            "presentation": ui_planner.presentation_for(learner_needs(state)).model_dump(),
        }
        blocks = state.get("ui_blocks") or [ui.FallbackBlock(reason_code="internal_error")]
        if not fallback_used:  # media made in parallel after plan_ui go first
            media = [
                state.get(k) for k in ("lesson_block", "visual_block", "video_block", "audio_block")
            ]
            if _listens_first(state):  # blind / screen reader: the narration comes first
                media = [media[3], *media[:3]]
            blocks = [*(m for m in media if m is not None), *blocks]
        try:
            # Full re-validation from plain data: nothing unvalidated reaches the client.
            spec = ui.UISpec.model_validate(
                {"blocks": [b.model_dump(mode="json") for b in blocks], "meta": meta}
            )
        except ValidationError:
            fallback_used = True
            meta |= {"fallback_used": True, "warnings": [*warnings, "ui_validation_failed"][:20]}
            spec = ui.UISpec.model_validate(
                {
                    "blocks": [{"type": "fallback", "reason_code": "ui_validation_failed"}],
                    "meta": meta,
                }
            )

        if has_fatal_error(state) or fallback_used:
            status = ResponseStatus.FAILED
        elif state.get("warnings") or state.get("errors"):  # verification notes do not degrade
            status = ResponseStatus.DEGRADED
        else:
            status = ResponseStatus.OK
        update: Update = {"ui": spec, "status": status}
        if fallback_used:
            update["issued_questions"] = []
        return update


def _label_list(labels) -> str:
    """The figure's annotations as one sentence, for screen readers (they are drawn on the image)."""
    names = ", ".join(label.text for label in labels)
    return f"Annotations : {names}." if names else ""


def _with_labels(alt_text: str, labels) -> str:
    named = _label_list(labels)
    return f"{alt_text} {named}"[:300] if named else alt_text
