"""HTTP contract for the RL recommendation service.

Mirrors tutor_agentic.integrations.contracts exactly so the agentic layer
can call this service when TUTOR_RL_SERVICE_URL is set.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Shared primitives
# ---------------------------------------------------------------------------

Identifier = str  # 1-64 chars, [A-Za-z0-9_.:-]+
Difficulty = Literal["easy", "medium", "hard"]
ActivityType = Literal["quiz", "exercise", "flashcards", "explanation", "revision", "mini_game"]
StrategyId = Literal[
    "A0_guided_hint",
    "A1_simplified_explanation",
    "A2_worked_example",
    "A3_scaffolded_mcq",
    "A4_targeted_revision",
]


# ---------------------------------------------------------------------------
# /v1/recommend
# ---------------------------------------------------------------------------

class LearnerFeatures(BaseModel):
    recent_scores: list[float] = Field(default_factory=list, max_length=20)
    avg_time_s: float | None = Field(None, ge=0)
    level: Difficulty | None = None
    last_outcome: Literal["correct", "incorrect", "skipped"] | None = None
    declared_needs: list[str] = Field(default_factory=list, max_length=20)
    prior_answer_count: int | None = Field(None, ge=0)
    skill_attempt_count_prior: int | None = Field(None, ge=0)
    skill_accuracy_prior: float | None = Field(None, ge=0, le=1)
    consecutive_failures: int | None = Field(None, ge=0)
    recent_performance_trend: float | None = Field(None, ge=-1, le=1)
    current_response_time_s: float | None = Field(None, ge=0)
    time_since_previous_answer_s: float | None = Field(None, ge=0)
    authored_question_difficulty: float | None = Field(None, ge=0, le=1)
    prior_displayed_remediation_count: int | None = Field(None, ge=0)
    prior_displayed_skill_remediation_count: int | None = Field(None, ge=0)
    prior_observed_recovery_rate: float | None = Field(None, ge=0, le=1)


class ActivityOption(BaseModel):
    activity_type: ActivityType
    difficulty: Difficulty
    topic: str = Field(min_length=1, max_length=200)


class RecommendationRequest(BaseModel):
    student_ref: Identifier
    course_id: Identifier
    topic: str = Field(min_length=1, max_length=200)
    features: LearnerFeatures
    available_activities: list[ActivityOption] = Field(min_length=1, max_length=50)


class RecommendationResponse(BaseModel):
    recommendation_id: Identifier
    activity_type: ActivityType
    difficulty: Difficulty
    topic: str
    policy_version: str | None = None
    rationale: str | None = None
    simulated: bool = False
    proposed_strategy_id: StrategyId
    delivered_strategy_id: StrategyId
    substitution_reason: str | None = None
    policy_type: Literal["linucb", "rule_based_fallback"]
    policy_provenance: Literal["simulation_trained", "rule_based_fallback"]
    fallback_reason: str | None = None
    state_hash: str
    action_scores: dict[StrategyId, float] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# /v1/outcomes
# ---------------------------------------------------------------------------

class OutcomeRequest(BaseModel):
    event_id: Identifier
    recommendation_id: Identifier
    student_ref: Identifier
    completed: bool
    score: float | None = Field(None, ge=0, le=1)
    time_spent_s: float | None = Field(None, ge=0)
    delivered_strategy_id: StrategyId
    recovered: bool | None = None
    delivery_status: Literal["delivered", "not_delivered", "interrupted"] = "delivered"


class OutcomeResponse(BaseModel):
    accepted: bool
    simulated: bool = False
    duplicate: bool = False
    update_status: Literal[
        "updated", "frozen", "censored", "duplicate", "rejected"
    ] = "frozen"
    policy_version: str | None = None
