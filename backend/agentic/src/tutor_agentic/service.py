"""Application layer: authorization, input resolution, graph invocation, persistence of issued
activities and learner history, and workflow telemetry. HTTP routes stay thin and call only this class.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from pathlib import Path
from typing import Any

from .assets import Asset
from .audio import make_tts_from_settings
from .auth import Principal
from .config import Settings, get_settings
from .conversations import ConversationLog, ExchangeKind, InMemoryConversationLog
from .engagement import EngagementService
from .errors import AdapterError, NotFound, TutorError, WorkflowTimeout
from .graph import GraphDependencies, build_tutor_graph, ui_planner
from .history import Attempt, InMemoryStudentHistory, StudentHistoryStore
from .integrations import AdapterSet, build_adapters
from .integrations.contracts import OutcomeReport
from .profiles import (
    SCHOOL_LEVEL_DIFFICULTY,
    InMemoryProfileStore,
    ProfileStore,
    SQLiteProfileStore,
    merge_with_request,
)
from .profiles.models import StudentProfile
from .reporting import ParentReportService, export_pdf
from .routing import IntentRouter
from .safety import SafetyService
from .schemas.common import AccessibilityPreferences, Difficulty, Workflow
from .schemas.content import GenerationTask
from .schemas.requests import (
    ActivityOutcome,
    AnswerSubmission,
    ExperienceRequest,
    ParentReportRequest,
    RecommendationRequest,
    TeacherReportRequest,
)
from .schemas.responses import OutcomeAck, ResponseStatus, TutorResponse
from .schemas.ui import CalloutBlock, UIMeta, UISpec
from .state import IssuedQuestion, TutorState
from .store import InMemoryIssuedActivityStore, IssuedActivityStore
from .telemetry import WORKFLOW_COMPLETED, Telemetry, request_id_var

logger = logging.getLogger(__name__)


class TutorService:
    def __init__(
        self,
        *,
        settings: Settings,
        adapters: AdapterSet,
        telemetry: Telemetry,
        store: IssuedActivityStore | None = None,
        history: StudentHistoryStore | None = None,
        profiles: ProfileStore | None = None,
        engagement: EngagementService | None = None,
        tts=None,              # TTSAdapter | None
        parent_reports: ParentReportService | None = None,
        conversations: ConversationLog | None = None,
        database: Any = None,  # db.Database when accounts are enabled
        courses: Any = None,  # courses.CourseService when accounts are enabled
        safety: SafetyService | None = None,
    ) -> None:
        self._settings = settings
        self._safety = safety or SafetyService()
        self._database = database
        self._courses = courses
        self._conversations: ConversationLog = conversations or InMemoryConversationLog()
        self._adapters = adapters
        self._telemetry = telemetry
        self._store = store or InMemoryIssuedActivityStore(ttl_s=settings.issued_item_ttl_s)
        self._history = history or InMemoryStudentHistory()
        self._profiles: ProfileStore = profiles or InMemoryProfileStore()
        ledger_path = getattr(settings, "ledger_db_path", None)
        self._engagement = engagement or EngagementService(ledger_path)
        self._parent_reports = parent_reports or ParentReportService(
            ledger_path=ledger_path,
            llm=None,   # LLM injected via from_settings when tuteur backend is active
        )
        router = IntentRouter(adapters.intent_classifier, settings.intent_classifier_min_confidence)
        self._graph = build_tutor_graph(
            GraphDependencies(
                adapters=adapters,
                intent_router=router,
                settings=settings,
                telemetry=telemetry,
                tts=tts,
            )
        )

    @classmethod
    def from_settings(
        cls, settings: Settings | None = None, telemetry: Telemetry | None = None, tutor: Any = None
    ) -> TutorService:
        settings = settings or get_settings()
        telemetry = telemetry or Telemetry()
        durable: dict[str, Any] = {}
        database = None
        courses = None
        if url := settings.effective_database_url:
            from .db import Database
            from .db.stores import (
                SqlConversationLog,
                SqlIssuedActivityStore,
                SqlProfileStore,
                SqlStudentHistory,
            )

            database = Database(url)
            database.migrate()
            from .courses import CourseService

            courses = CourseService(database, settings)
            durable = {
                "store": SqlIssuedActivityStore(database, ttl_s=settings.issued_item_ttl_s),
                "history": SqlStudentHistory(database),
                "conversations": SqlConversationLog(database),
            }
        # Profiles: the application database first, else the legacy SQLite file, else in-memory
        profile_db = getattr(settings, "profile_db_path", None)
        profiles: ProfileStore
        if database is not None:
            profiles = SqlProfileStore(database)
        elif profile_db:
            profiles = SQLiteProfileStore(profile_db)
        else:
            profiles = InMemoryProfileStore()
        ledger_db = getattr(settings, "ledger_db_path", None)
        tts = make_tts_from_settings(settings)
        # Build ParentReportService — wire LLM if tuteur backend is active
        llm_for_reports = None
        if settings.genai_backend == "tuteur":
            try:
                from tuteur.generation import Tutor as _T
                _tutor_inst = _T()
                llm_for_reports = _tutor_inst.llm
            except Exception:
                pass
        parent_reports = ParentReportService(
            ledger_path=ledger_db,
            llm=llm_for_reports,
        )
        adapters = build_adapters(settings, telemetry, tutor=tutor)
        if courses is not None:
            # The platform's course corpus first; other course ids still go to the RAG service.
            from .courses import CourseRetrievalAdapter

            adapters.retrieval = CourseRetrievalAdapter(adapters.retrieval, courses)
        return cls(
            settings=settings,
            adapters=adapters,
            telemetry=telemetry,
            profiles=profiles,
            engagement=EngagementService(ledger_db),
            tts=tts,
            parent_reports=parent_reports,
            database=database,
            courses=courses,
            safety=SafetyService.from_settings(settings, database),
            **durable,
        )

    @property
    def graph(self):
        return self._graph

    @property
    def courses(self):
        """The course corpus service (``courses.CourseService``), or ``None`` without a database."""
        return self._courses

    @property
    def database(self):
        """The application database (``db.Database``), or ``None`` when running without one."""
        return self._database

    @property
    def safety(self) -> SafetyService:
        """Message screening, safety alerts and the parent space."""
        return self._safety

    @property
    def profiles(self) -> ProfileStore:
        return self._profiles

    # --- profile helpers -----------------------------------------------------------------------

    def _load_profile(self, subject_ref: str | None) -> StudentProfile | None:
        if subject_ref is None:
            return None
        return self._profiles.get(subject_ref)

    def _merge_preferences(
        self, profile: StudentProfile | None, request_prefs: AccessibilityPreferences
    ) -> AccessibilityPreferences:
        """Merges server-side profile preferences with per-request client preferences.

        Client preferences can tighten (turn more things on) but cannot disable
        what a declared need requires (e.g. a dyslexic student's simplified_language
        stays True even if the client sends simplified_language=False).
        """
        if profile is None:
            return request_prefs
        merged_dict = merge_with_request(
            profile.rendering_preferences,
            request_prefs.model_dump(),
        )
        return AccessibilityPreferences(**merged_dict)

    def _profile_state_extras(self, profile: StudentProfile | None) -> dict:
        """Extracts profile fields that go into TutorState."""
        if profile is None:
            return {}
        return {
            "school_level": profile.school_level,
            "age_group": profile.age_group,
            "cognitive_need": profile.cognitive_need,
            "vision_need": profile.vision_need,
            "hearing_need": profile.hearing_need,
            "student_language": profile.language_preference,
        }

    def _baseline_difficulty(self, profile: StudentProfile | None) -> Difficulty | None:
        if profile is None:
            return None
        raw = SCHOOL_LEVEL_DIFFICULTY.get(profile.school_level, "medium")
        return Difficulty(raw)

    # --- use cases -----------------------------------------------------------------------------

    async def create_experience(
        self, principal: Principal, request: ExperienceRequest
    ) -> TutorResponse:
        principal.require_role("student", "teacher")
        self._conversations_check(principal, request.conversation_id)
        self._course_check(principal, request.course_id)
        request = self._with_course_topic(request)
        student_ref = principal.subject_ref if principal.role == "student" else None
        profile = self._load_profile(student_ref)

        # Merge profile preferences with client's per-request preferences
        merged_prefs = self._merge_preferences(profile, request.preferences)
        request = request.model_copy(update={"preferences": merged_prefs})

        # Use profile language as fallback when the request carries no language
        if request.language is None and profile is not None:
            request = request.model_copy(
                update={"language": profile.language_preference}
            )

        if student_ref is not None and (flagged := await self._screen(student_ref, request)):
            return self._remember(
                principal,
                request.conversation_id,
                "experience",
                course_id=request.course_id,
                user_text=request.message,
                request=request.model_dump(mode="json", exclude={"conversation_id"}),
                response=flagged,
            )

        with self._retrieval_scope(request.conversation_id):
            state = await self._run(
                Workflow.EXPERIENCE,
                principal,
                experience=request,
                student_ref=student_ref,
                history=self._snapshot(student_ref, request.topic, None),
                **self._profile_state_extras(profile),
            )
        self._persist(state, principal, request.course_id)
        return self._remember(
            principal,
            request.conversation_id,
            "experience",
            course_id=request.course_id,
            user_text=request.message,
            request=request.model_dump(mode="json", exclude={"conversation_id"}),
            response=self._response(state),
        )

    async def submit_answer(
        self, principal: Principal, submission: AnswerSubmission
    ) -> TutorResponse:
        principal.require_role("student")
        self._conversations_check(principal, submission.conversation_id)
        issued = self._store.get_question(submission.question_id, principal.subject_ref)
        if issued is None:
            raise NotFound("Unknown or expired question.")

        profile = self._load_profile(principal.subject_ref)
        merged_prefs = self._merge_preferences(profile, submission.preferences)
        submission = submission.model_copy(update={"preferences": merged_prefs})

        competence = issued.item.skill
        prior_wrong = self._history.wrong_on_competence(principal.subject_ref, competence)
        with self._retrieval_scope(submission.conversation_id):
            state = await self._run(
                Workflow.ANSWER,
                principal,
                answer_submission=submission,
                issued_question=issued,
                student_ref=principal.subject_ref,
                history=self._snapshot(principal.subject_ref, issued.topic, competence),
                evidence_count=prior_wrong + 1,
                **self._profile_state_extras(profile),
            )
        evaluation = state.get("evaluation")
        if evaluation is not None:
            self._store.discard_question(submission.question_id, principal.subject_ref)
            self._history.record(
                principal.subject_ref,
                Attempt(
                    topic=issued.topic,
                    competence=competence,
                    correct=evaluation.is_correct,
                    score=evaluation.score,
                    time_spent_s=submission.time_spent_s,
                    observed_errors=evaluation.observed_errors,
                ),
            )
            # Run engagement + badge evaluation after each graded answer
            self._engagement.run_after_session(principal.subject_ref)
            await self._report_recovery(principal, issued, evaluation, submission.time_spent_s)
        self._persist(state, principal, issued.course_id)
        await self._report_delivery(principal, state)
        return self._remember(
            principal,
            submission.conversation_id,
            "answer",
            course_id=issued.course_id,
            user_text=submission.answer.text,
            request=submission.model_dump(mode="json", exclude={"conversation_id"}),
            response=self._response(state),
        )

    async def recommend_next(
        self, principal: Principal, request: RecommendationRequest
    ) -> TutorResponse:
        principal.require_role("student")
        self._course_check(principal, request.course_id)
        profile = self._load_profile(principal.subject_ref)
        merged_prefs = self._merge_preferences(profile, request.preferences)
        request = request.model_copy(update={"preferences": merged_prefs})

        state = await self._run(
            Workflow.LEARNING_PATH,
            principal,
            recommendation_request=request,
            student_ref=principal.subject_ref,
            history=self._snapshot(principal.subject_ref, request.topic, None),
            **self._profile_state_extras(profile),
        )
        self._persist(state, principal, request.course_id)
        return self._response(state)

    async def _report_recovery(
        self, principal: Principal, issued: IssuedQuestion, evaluation, time_spent_s: float | None
    ) -> None:
        """Reward signal: the graded retry question of an RL remediation (r = 1 if correct).

        The event id is derived from the question id, so a replay cannot update the policy twice.
        A failure of the RL service never blocks the learner's feedback: it is logged and the
        reward stays unobserved (never turned into a failure).
        """
        if issued.recovery_for_recommendation_id is None or issued.recovery_strategy_id is None:
            return
        try:
            await self._adapters.recommendation.report_outcome(
                OutcomeReport(
                    event_id=f"recovery-{issued.item.item_id}"[:64],
                    recommendation_id=issued.recovery_for_recommendation_id,
                    student_ref=principal.subject_ref,
                    completed=True,
                    score=evaluation.score,
                    time_spent_s=time_spent_s,
                    delivered_strategy_id=issued.recovery_strategy_id,
                    recovered=evaluation.is_correct,
                    delivery_status="delivered",
                )
            )
        except AdapterError:
            logger.warning("rl_reward_report_failed", exc_info=True)

    async def record_outcome(
        self, principal: Principal, recommendation_id: str, outcome: ActivityOutcome
    ) -> OutcomeAck:
        """Forwards the activity outcome to the RL service (reward signal); no training here."""
        principal.require_role("student")
        recommendation = self._store.get_recommendation(
            recommendation_id, principal.subject_ref
        )
        if recommendation is None:
            raise NotFound("Unknown or expired recommendation.")
        ack = await self._adapters.recommendation.report_outcome(
            OutcomeReport(
                event_id=f"out-{uuid.uuid4().hex[:20]}",
                recommendation_id=recommendation_id,
                student_ref=principal.subject_ref,
                completed=outcome.completed,
                score=outcome.score,
                time_spent_s=outcome.time_spent_s,
                delivered_strategy_id=recommendation.delivered_strategy_id,
                # Never derived here: the only reward is the graded retry question of the
                # remediation (see _report_recovery); a self-reported activity is not it.
                recovered=None,
                delivery_status="delivered" if outcome.completed else "interrupted",
            )
        )
        return OutcomeAck(
            recommendation_id=recommendation_id, accepted=ack.accepted, simulated=ack.simulated
        )

    async def teacher_report(
        self, principal: Principal, request: TeacherReportRequest
    ) -> TutorResponse:
        principal.require_role("teacher")
        principal.require_class(request.class_id)
        state = await self._run(Workflow.TEACHER_REPORT, principal, report_request=request)
        return self._response(state)

    def parent_report(
        self, principal: Principal, request: ParentReportRequest
    ) -> TutorResponse:
        """Generate a progress report for a single student (parent/supervisor view).

        Access control: the caller must be parent/supervisor authorized for this
        student_ref, or a teacher. Students cannot access this endpoint.
        """
        principal.require_role("parent", "supervisor", "teacher")
        principal.require_student_access(request.student_ref)

        # Resolve language: request → student profile → "fr"
        language = request.language
        if not language:
            profile = self._profiles.get(request.student_ref)
            language = profile.language_preference if profile else "fr"

        return self._parent_reports.generate(
            student_ref=request.student_ref,
            period_start=str(request.period_start),
            period_end=str(request.period_end),
            language=language or "fr",
        )

    def export_parent_report_pdf(
        self, principal: Principal, report_id: str
    ) -> Path:
        """Export a previously generated parent report as a PDF asset.

        Returns the Path to a temporary PDF file. The caller must serve it
        and delete it after the response is sent.
        """
        principal.require_role("parent", "supervisor", "teacher")
        record = self._parent_reports.get_record(report_id)
        if record is None:
            raise NotFound("Report not found or expired.")
        # Authorization: re-check the caller can access this student
        principal.require_student_access(record.student_ref)
        return export_pdf(record)

    def progress(self, principal: Principal) -> TutorResponse:
        """The learner's own progress: history snapshot + engagement scores + badges."""
        principal.require_role("student")
        ref = principal.subject_ref
        snapshot = self._history.snapshot(ref, topic=None, competence=None)

        # Engagement scores (from ledger if available, else empty)
        eng_snapshot = self._engagement.latest_snapshot(ref)
        badges = self._engagement.earned_badges(ref)

        blocks = ui_planner.progress_blocks(snapshot, eng_snapshot, badges)
        spec = UISpec(blocks=blocks, meta=UIMeta())
        return TutorResponse(
            request_id=uuid.uuid4().hex,
            workflow=Workflow.PROGRESS,
            intent=Workflow.PROGRESS.value,
            status=ResponseStatus.OK,
            ui=spec,
        )

    def asset(self, principal: Principal, asset_id: str) -> Asset:
        if self._adapters.assets is None or (asset := self._adapters.assets.get(asset_id)) is None:
            raise NotFound("Unknown asset.")
        return asset

    def readiness(self) -> dict[str, Any]:
        modes = self._adapters.modes()
        return {
            "environment": self._settings.environment,
            "adapters": modes,
            "using_mocks": any(m == "mock" for m in modes.values()),
        }

    async def aclose(self) -> None:
        await self._adapters.aclose()

    # --- internals -----------------------------------------------------------------------------

    def _course_check(self, principal: Principal, course_id: str) -> None:
        """A platform course is only used by its class (students who joined, their teacher)."""
        if self._courses is not None:
            self._courses.check_course_access(principal, course_id)

    def _with_course_topic(self, request: ExperienceRequest) -> ExperienceRequest:
        """A request without a subject ("quiz", "fais une carte mentale") on a class course.

        It continues the conversation: its subject is the last one the student named ("… sur le
        premier chapitre"). In a new conversation, the subject is the course itself.
        """
        if self._courses is None or request.topic:
            return request
        from .courses.text import is_generic_request

        if not is_generic_request(request.message):
            return request
        subject = None
        if request.conversation_id is not None:
            subject = self._courses.previous_subject(request.conversation_id)
        subject = subject or self._courses.course_title(request.course_id)
        return request.model_copy(update={"topic": subject[:200]}) if subject else request

    def _retrieval_scope(self, conversation_id: str | None):
        """Lets retrieval search the files attached to this conversation (already checked)."""
        if self._courses is None:
            return contextlib.nullcontext()
        from .courses import retrieval_scope

        return retrieval_scope(conversation_id)

    def _conversations_check(self, principal: Principal, conversation_id: str | None) -> None:
        """Rejects someone else's conversation id before any work is done."""
        if conversation_id is not None:
            self._conversations.check(principal.subject_ref, conversation_id)

    def _remember(
        self,
        principal: Principal,
        conversation_id: str | None,
        kind: ExchangeKind,
        *,
        course_id: str,
        user_text: str | None,
        request: dict[str, Any],
        response: TutorResponse,
    ) -> TutorResponse:
        """Appends the exchange to the caller's conversation memory; returns the response with
        the conversation id the browser must send to continue the same conversation."""
        conversation_id = self._conversations.append(
            principal.subject_ref,
            conversation_id,
            kind=kind,
            course_id=course_id,
            user_text=user_text,
            request=request,
            response=response.model_dump(mode="json", exclude={"conversation_id"}),
        )
        return response.model_copy(update={"conversation_id": conversation_id})

    async def _screen(self, student_ref: str, request: ExperienceRequest) -> TutorResponse | None:
        """A student's message is screened before any lesson is made. Flagged: a caring reply in
        place of the lesson, and an alert to the student's teachers and parents."""
        assessment = await self._safety.screen(request.message)
        if not assessment.flagged:
            return None
        self._safety.record(student_ref, assessment, request.message or "", request.conversation_id)
        tone = "info" if assessment.kind == "distress" else "warning"
        response = TutorResponse(
            request_id=uuid.uuid4().hex,
            workflow=Workflow.EXPERIENCE,
            intent="safety",
            status=ResponseStatus.OK,
            ui=UISpec(
                blocks=[
                    CalloutBlock(
                        tone=tone,
                        message_code=f"safety.{assessment.kind}",
                        text=self._safety.reply(assessment, request.language),
                    )
                ],
                meta=UIMeta(language=request.language),
            ),
        )
        return response

    def _snapshot(self, student_ref: str | None, topic: str | None, competence: str | None):
        if student_ref is None:
            return None
        return self._history.snapshot(student_ref, topic=topic, competence=competence)

    async def _run(self, workflow: Workflow, principal: Principal, **inputs: Any) -> TutorState:
        request_id = uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        initial: TutorState = {
            "request_id": request_id,
            "workflow": workflow,
            "actor_role": principal.role,
            "warnings": [],
            "errors": [],
            "simulated_services": [],
            **{k: v for k, v in inputs.items() if v is not None},
        }
        try:
            async with asyncio.timeout(self._settings.graph_timeout_s):
                state: TutorState = await self._graph.ainvoke(initial)
        except TimeoutError as exc:
            self._emit_completed(workflow, "timeout", started, None)
            raise WorkflowTimeout(request_id=request_id) from exc
        except TutorError as exc:
            exc.request_id = request_id
            self._emit_completed(workflow, "error", started, None)
            raise
        finally:
            request_id_var.reset(token)
        self._emit_completed(workflow, state["status"].value, started, state)
        return state

    def _emit_completed(
        self, workflow: Workflow, outcome: str, started: float, state: TutorState | None
    ) -> None:
        state = state or {}
        intent = state.get("intent")
        verification = state.get("verification")
        self._telemetry.emit(
            WORKFLOW_COMPLETED,
            workflow=workflow.value,
            outcome=outcome,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            intent=intent.intent.value if intent else None,
            intent_source=intent.source if intent else None,
            generation_attempts=state.get("generation_attempts"),
            verification_passed=verification.passed if verification else None,
            error_codes=",".join(sorted({e.code for e in state.get("errors", [])})) or None,
            simulated=bool(state.get("simulated_services")),
        )

    def _persist(self, state: TutorState, principal: Principal, course_id: str) -> None:
        if principal.role != "student":
            return
        topic = state["plan"].topic if state.get("plan") else ""
        rec = self._delivered_remediation(state)
        link = rec.recommendation_id if rec is not None else None
        for item in state.get("issued_questions", []):
            self._store.put_question(
                IssuedQuestion(
                    item=item,
                    owner_ref=principal.subject_ref,
                    course_id=course_id,
                    topic=topic,
                    recovery_for_recommendation_id=link,
                    recovery_strategy_id=rec.delivered_strategy_id if link and rec else None,
                )
            )
        if (decided := state.get("recommendation")) is not None:
            self._store.put_recommendation(principal.subject_ref, decided)

    @staticmethod
    def _delivered_remediation(state: TutorState):
        """The RL decision whose strategy was really written into the remediation, else None."""
        rec = state.get("recommendation")
        plan = state.get("plan")
        generation = state.get("generation")
        if (
            rec is not None
            and plan is not None
            and plan.task is GenerationTask.REMEDIATION
            and generation is not None
            and getattr(generation.content, "strategy_id", None) == rec.delivered_strategy_id
        ):
            return rec
        return None

    async def _report_delivery(self, principal: Principal, state: TutorState) -> None:
        """Tell the RL ledger the remediation was displayed (outcome still unobserved).

        This feeds the "displayed remediation" history features. It is a censored event: the
        later graded retry supersedes it.
        """
        rec = self._delivered_remediation(state)
        if rec is None:
            return
        try:
            await self._adapters.recommendation.report_outcome(
                OutcomeReport(
                    event_id=f"delivered-{rec.recommendation_id}"[:64],
                    recommendation_id=rec.recommendation_id,
                    student_ref=principal.subject_ref,
                    completed=False,
                    delivered_strategy_id=rec.delivered_strategy_id,
                    recovered=None,
                    delivery_status="delivered",
                )
            )
        except AdapterError:
            logger.warning("rl_delivery_report_failed", exc_info=True)

    @staticmethod
    def _response(state: TutorState) -> TutorResponse:
        intent = state.get("intent")
        return TutorResponse(
            request_id=state["request_id"],
            workflow=state["workflow"],
            intent=intent.intent.value if intent else state["workflow"].value,
            status=state["status"],
            ui=state["ui"],
        )
