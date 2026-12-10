"""RL -> LangGraph -> GenAI -> learner -> reward: the contract of the RL integration.

All services are offline mocks (results flagged simulated); what is verified here is the
orchestration: order of calls, exact strategy identity, and reward attribution.
"""

from __future__ import annotations

import pytest

from tutor_agentic.errors import AdapterUnavailable, NotFound
from tutor_agentic.integrations.mocks import (
    MockContentGenerationAdapter,
    MockRecommendationAdapter,
)
from tutor_agentic.schemas.common import PresentationFormat
from tutor_agentic.schemas.requests import (
    AnswerSubmission,
    ExperienceRequest,
    StudentAnswer,
)

STRATEGIES = (
    "A0_guided_hint",
    "A1_simplified_explanation",
    "A2_worked_example",
    "A3_scaffolded_mcq",
    "A4_targeted_revision",
)


class ChosenStrategyRL(MockRecommendationAdapter):
    """An RL service that picks a fixed strategy and records the call order."""

    def __init__(self, strategy: str, events: list[str], **kwargs) -> None:
        super().__init__(**kwargs)
        self.strategy = strategy
        self.events = events
        self.requests = []

    async def recommend(self, request):
        self.events.append("rl")
        self.requests.append(request)
        response = await super().recommend(request)
        return response.model_copy(
            update={
                "proposed_strategy_id": self.strategy,
                "delivered_strategy_id": self.strategy,
                "policy_type": "linucb",
                "policy_provenance": "simulation_trained",
                "fallback_reason": None,
                "simulated": False,
                "state_hash": "state-hash",
                "action_scores": {s: float(i) for i, s in enumerate(STRATEGIES)},
            }
        )


class OrderedGenAI(MockContentGenerationAdapter):
    def __init__(self, events: list[str], strategy_override: str | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.events = events
        self.strategy_override = strategy_override

    async def generate(self, request):
        self.events.append(f"genai:{request.task.value}")
        response = await super().generate(request)
        if self.strategy_override and request.remediation:
            response.content.strategy_id = self.strategy_override
        return response


async def issue_quiz(service, student) -> str:
    response = await service.create_experience(
        student,
        ExperienceRequest(
            message="Quiz me",
            course_id="demo-bio-101",
            topic="photosynthèse",
            requested_format=PresentationFormat.QUIZ,
        ),
    )
    return response.ui.blocks[0].questions[0].question_id


def wrong(question_id: str) -> AnswerSubmission:
    return AnswerSubmission(question_id=question_id, answer=StudentAnswer(selected_option_id="b"))


@pytest.fixture
def build(make_service, settings, student, adapter_kwargs):
    async def _build(strategy: str, **genai):
        events: list[str] = []
        rl = ChosenStrategyRL(strategy, events, **adapter_kwargs)
        generator = OrderedGenAI(events, **genai, **adapter_kwargs)
        service = make_service(
            settings_override=settings.model_copy(update={"rl_diagnostics": True}),
            recommendation=rl,
            generation=generator,
        )
        question_id = await issue_quiz(service, student)
        events.clear()
        return service, rl, generator, events, question_id

    return _build


def rewards(rl) -> list:
    """Graded-retry events only (the delivery event is a separate, censored report)."""
    return [o for o in rl.outcomes if o.event_id.startswith("recovery-")]


def deliveries(rl) -> list:
    return [o for o in rl.outcomes if o.event_id.startswith("delivered-")]


@pytest.mark.parametrize("strategy", STRATEGIES)
async def test_rl_decision_precedes_genai_and_strategy_is_preserved(build, student, strategy):
    service, rl, generator, events, question_id = await build(strategy)
    response = await service.submit_answer(student, wrong(question_id))

    # 1. order: the RL decision comes before the remediation is written
    assert events == ["rl", "genai:remediation"]
    # 2. the contextual features reached the RL service without accessibility penalties
    assert rl.requests[0].features.declared_needs == []
    # 3. exact identity travels RL -> GenAI request -> content -> UI card
    assert generator.requests[-1].remediation.strategy_id == strategy
    card = response.ui.blocks[-1]
    assert card.type == "recommendation_card"
    assert card.strategy_id == strategy and card.policy_type == "linucb"
    assert card.action_scores and card.policy_provenance == "simulation_trained"
    # 4. a retrieval question is offered
    assert any(b.type == "quiz" for b in response.ui.blocks)


async def test_unavailable_rl_never_yields_an_unattributed_remediation(
    make_service, student, adapter_kwargs
):
    events: list[str] = []

    class Down(ChosenStrategyRL):
        async def recommend(self, request):
            self.events.append("rl")
            raise AdapterUnavailable("rl", "recommend", "down")

    generator = OrderedGenAI(events, **adapter_kwargs)
    service = make_service(
        recommendation=Down("A1_simplified_explanation", events, **adapter_kwargs),
        generation=generator,
    )
    question_id = await issue_quiz(service, student)
    events.clear()
    response = await service.submit_answer(student, wrong(question_id))
    # the learner still gets the answer feedback, but no RL-less remediation is fabricated
    assert response.ui.blocks[0].type == "quiz_feedback"
    assert all(r.remediation is None or r.remediation.strategy_id for r in generator.requests)
    assert not any(b.type == "recommendation_card" for b in response.ui.blocks)


@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize(("option", "recovered"), [("a", True), ("b", False)])
async def test_retry_answer_is_the_reward_of_the_original_recommendation(
    build, student, strategy, option, recovered
):
    service, rl, _, _, question_id = await build(strategy)
    first = await service.submit_answer(student, wrong(question_id))
    recommendation_id = first.ui.blocks[-1].recommendation_id
    retry = next(b for b in first.ui.blocks if b.type == "quiz").questions[0]

    graded = await service.submit_answer(
        student,
        AnswerSubmission(
            question_id=retry.question_id,
            answer=StudentAnswer(selected_option_id=option),
            time_spent_s=12,
        ),
    )
    assert graded.ui.blocks[0].is_correct is recovered
    # a failed retry legitimately opens a new remediation (new recommendation, new delivery)
    own = [d for d in deliveries(rl) if d.recommendation_id == recommendation_id]
    assert len(own) == 1 and own[0].recovered is None
    assert own[0].completed is False  # displayed, outcome unobserved
    reports = rewards(rl)
    assert len(reports) == 1
    report = reports[0]
    assert report.recommendation_id == recommendation_id
    assert report.delivered_strategy_id == strategy
    assert report.recovered is recovered and report.completed
    assert report.delivery_status == "delivered"
    assert report.event_id == f"recovery-{retry.question_id}"

    # single attempt: replaying the same question cannot produce a second reward
    with pytest.raises(NotFound):
        await service.submit_answer(
            student,
            AnswerSubmission(
                question_id=retry.question_id, answer=StudentAnswer(selected_option_id=option)
            ),
        )
    assert len(rewards(rl)) == 1


async def test_no_answer_to_the_retry_means_no_reward_at_all(build, student):
    service, rl, *_ , question_id = await build("A2_worked_example")
    await service.submit_answer(student, wrong(question_id))
    assert rewards(rl) == []  # missing observation is not a failure


async def test_self_reported_completion_never_creates_a_reward(build, student):
    service, rl, *_, question_id = await build("A3_scaffolded_mcq")
    first = await service.submit_answer(student, wrong(question_id))
    from tutor_agentic.schemas.requests import ActivityOutcome

    await service.record_outcome(
        student, first.ui.blocks[-1].recommendation_id, ActivityOutcome(completed=True, score=1.0)
    )
    assert rewards(rl) == []
    assert next(o for o in rl.outcomes if o.event_id.startswith('out-')).recovered is None


async def test_undelivered_strategy_is_not_attributed(build, student):
    """GenAI wrote A2 although RL chose A4: the A4 arm must not receive the reward."""
    service, rl, *_, question_id = await build(
        "A4_targeted_revision", strategy_override="A2_worked_example"
    )
    first = await service.submit_answer(student, wrong(question_id))
    retry = next(b for b in first.ui.blocks if b.type == "quiz").questions[0]
    await service.submit_answer(
        student,
        AnswerSubmission(
            question_id=retry.question_id, answer=StudentAnswer(selected_option_id="a")
        ),
    )
    assert rl.outcomes == []  # not delivered as chosen: neither delivery nor reward


async def test_decision_time_features_use_only_what_is_known_before_the_decision(build, student):
    service, rl, *_, question_id = await build("A1_simplified_explanation")
    await service.submit_answer(
        student,
        AnswerSubmission(
            question_id=question_id,
            answer=StudentAnswer(selected_option_id="b"),
            time_spent_s=12,
        ),
    )
    features = rl.requests[0].features
    assert features.current_response_time_s == 12  # the answer being remediated, not an average
    assert features.skill_attempt_count_prior == 0 and features.skill_accuracy_prior is None
    assert features.consecutive_failures == 1
    assert features.prior_answer_count == 0  # cold start: the current attempt is not "prior"
    assert features.declared_needs == []  # accessibility is a generation constraint only


async def test_response_time_is_masked_when_not_measured(build, student):
    service, rl, *_, question_id = await build("A1_simplified_explanation")
    await service.submit_answer(student, wrong(question_id))
    assert rl.requests[0].features.current_response_time_s is None


async def test_exercise_flow_generates_content_exactly_once(
    make_service, student, adapter_kwargs
):
    """Regression: the recommendation routing used to send the graph back to GenAI."""
    from tutor_agentic.schemas.requests import PreviousActivity

    generator = MockContentGenerationAdapter(**adapter_kwargs)
    rl = MockRecommendationAdapter(**adapter_kwargs)
    response = await make_service(recommendation=rl, generation=generator).create_experience(
        student,
        ExperienceRequest(
            message="Give me another exercise because I got the previous one wrong.",
            course_id="demo-bio-101",
            topic="photosynthèse",
            previous_activity=PreviousActivity(activity_id="q-old", outcome="incorrect"),
        ),
    )
    assert len(generator.requests) == 1 and rl.calls == 1
    assert [b.type for b in response.ui.blocks] == ["quiz", "recommendation_card"]


async def test_opting_out_of_the_card_still_runs_rl_before_remediation(build, student):
    service, _rl, generator, events, question_id = await build("A4_targeted_revision")
    response = await service.submit_answer(
        student,
        AnswerSubmission(
            question_id=question_id,
            answer=StudentAnswer(selected_option_id="b"),
            request_recommendation=False,
        ),
    )
    assert events == ["rl", "genai:remediation"]
    assert generator.requests[-1].remediation.strategy_id == "A4_targeted_revision"
    assert not any(b.type == "recommendation_card" for b in response.ui.blocks)
    assert any(b.type == "quiz" for b in response.ui.blocks)


async def test_policy_internals_are_hidden_unless_diagnostics_are_enabled(
    make_service, student, adapter_kwargs
):
    events: list[str] = []
    rl = ChosenStrategyRL("A2_worked_example", events, **adapter_kwargs)
    service = make_service(recommendation=rl)  # default settings: diagnostics off
    question_id = await issue_quiz(service, student)
    card = (await service.submit_answer(student, wrong(question_id))).ui.blocks[-1]
    assert card.strategy_id == "A2_worked_example" and card.policy_type == "linucb"
    assert card.action_scores == {} and card.policy_version is None
    assert card.fallback_reason is None


async def test_correct_retry_does_not_trigger_a_new_rl_decision(build, student):
    service, rl, *_, question_id = await build("A1_simplified_explanation")
    first = await service.submit_answer(student, wrong(question_id))
    retry = next(b for b in first.ui.blocks if b.type == "quiz").questions[0]
    assert len(rl.requests) == 1
    done = await service.submit_answer(
        student,
        AnswerSubmission(question_id=retry.question_id, answer=StudentAnswer(selected_option_id="a")),
    )
    assert len(rl.requests) == 1  # no unrewarded decision after a recovered retry
    assert not any(b.type == "recommendation_card" for b in done.ui.blocks)
