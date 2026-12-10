"""Bridges the agentic contract (LearnerFeatures + ActivityOption list) to the
LinUCB AdaptiveTutorService which works with StudentState + SQL history.

The RL service receives per-request feature snapshots (no DB access from
here); it maps them directly to the LinUCB context vector so the policy can
score available arms without needing the student's full history in this
process.  The SQLite history remains in the agentic/MLOps service; this
service is stateless for recommendations.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from .schemas import (
    ActivityOption,
    LearnerFeatures,
    RecommendationResponse,
)

from tuteur.adaptive.models import ACTION_IDS, StudentState, stable_skill_id

# Map agentic difficulty strings to tuteur difficulty floats
_DIFF_VALUE: dict[str, float] = {"easy": 0.0, "medium": 0.5, "hard": 1.0}
_DIFF_FROM_FLOAT: list[tuple[float, str]] = [
    (0.33, "easy"),
    (0.66, "medium"),
    (1.01, "hard"),
]


def _difficulty_from_score(score: float | None) -> str:
    if score is None:
        return "medium"
    for threshold, label in _DIFF_FROM_FLOAT:
        if score < threshold:
            return label
    return "hard"


def _choose_rule_based(
    features: LearnerFeatures,
    available: list[ActivityOption],
    student_ref: str,
    topic: str,
) -> RecommendationResponse:
    """Fallback rule-based policy used when no LinUCB checkpoint is loaded.

    Rules (mirrors RuleBasedPolicy from adaptive/policy.py but operates on
    the agentic LearnerFeatures instead of the full StudentState):
      - Cold start (no scores)         → explanation, easy
      - Last outcome incorrect         → remediation activity (exercise easy)
      - Recent mean score < 0.5        → exercise, easy
      - Recent mean score 0.5–0.75     → quiz, medium
      - Recent mean score > 0.75       → quiz or exercise, hard
    """
    scores = features.recent_scores
    mean = sum(scores) / len(scores) if scores else None
    last = features.last_outcome

    if not scores:
        target_type, target_diff = "explanation", "easy"
    elif last == "incorrect" or (mean is not None and mean < 0.5):
        target_type, target_diff = "exercise", "easy"
    elif mean is not None and mean < 0.75:
        target_type, target_diff = "quiz", "medium"
    else:
        target_type, target_diff = "quiz", "hard"

    # Pick the best matching option from the available catalog.
    # Exact match first, then relax difficulty, then relax type.
    candidate = (
        _exact(available, target_type, target_diff)
        or _relax_diff(available, target_type)
        or _relax_type(available, target_diff)
        or available[0]
    )

    state = build_student_state(features, student_ref, topic)
    from tuteur.adaptive.policy import RuleBasedPolicy

    decision = RuleBasedPolicy().recommend(state)
    return RecommendationResponse(
        recommendation_id=f"rec-{uuid.uuid4().hex[:12]}",
        activity_type=candidate.activity_type,
        difficulty=candidate.difficulty,
        topic=candidate.topic,
        policy_version="rule-based-v1",
        rationale=f"Rule: scores={[round(s,2) for s in scores[-3:]]}, last={last}",
        simulated=False,
        proposed_strategy_id=decision.strategy_id,
        delivered_strategy_id=decision.strategy_id,
        policy_type="rule_based_fallback",
        policy_provenance="rule_based_fallback",
        fallback_reason="LinUCB checkpoint unavailable or invalid",
        state_hash=decision.state_hash,
        action_scores={},
    )


def _exact(opts: list[ActivityOption], typ: str, diff: str) -> ActivityOption | None:
    return next((o for o in opts if o.activity_type == typ and o.difficulty == diff), None)


def _relax_diff(opts: list[ActivityOption], typ: str) -> ActivityOption | None:
    return next((o for o in opts if o.activity_type == typ), None)


def _relax_type(opts: list[ActivityOption], diff: str) -> ActivityOption | None:
    return next((o for o in opts if o.difficulty == diff), None)


def recommend(
    features: LearnerFeatures,
    available: list[ActivityOption],
    student_ref: str,
    topic: str,
    linucb_policy=None,
    allow_fallback: bool = False,
    state: StudentState | None = None,
    explore: bool = True,
) -> RecommendationResponse:
    """Entry point called by the FastAPI handler.

    If a LinUCB policy checkpoint is provided and loaded, it is used.
    Otherwise falls back to rule-based.
    """
    if linucb_policy is None:
        if allow_fallback:
            return _choose_rule_based(features, available, student_ref, topic)
        raise RuntimeError("LinUCB is required but no valid checkpoint is loaded")
    try:
        return _linucb_recommend(
            linucb_policy, features, available, student_ref, topic, state=state, explore=explore
        )
    except Exception as exc:
        if not allow_fallback:
            raise
        response = _choose_rule_based(features, available, student_ref, topic)
        return response.model_copy(update={"fallback_reason": f"{type(exc).__name__}: {exc}"})


def _first(*values):
    """First value that is not None (the request wins over the ledger, then the default)."""
    return next((v for v in values if v is not None), None)


def build_student_state(
    features: LearnerFeatures,
    student_ref: str,
    topic: str,
    history: dict | None = None,
) -> StudentState:
    """Build the versioned 19D state using only information known at decision time."""
    import numpy as np

    scores = list(features.recent_scores)
    n_including_current = len(scores)
    has_current = features.last_outcome in {"correct", "incorrect", "skipped"}
    inferred_prior = max(0, n_including_current - int(has_current))
    prior_count = features.prior_answer_count
    if prior_count is None:
        prior_count = inferred_prior
    skill_prior = features.skill_attempt_count_prior
    if skill_prior is None:
        skill_prior = inferred_prior
    prior_scores = scores[:-1] if has_current and scores else scores
    skill_accuracy = features.skill_accuracy_prior
    if skill_prior == 0:
        skill_accuracy = None
    elif skill_accuracy is None:
        skill_accuracy = float(np.mean(prior_scores)) if prior_scores else 0.5
    recent = scores[-5:]
    recent_accuracy = float(np.mean(recent)) if recent else 0.0

    if features.consecutive_failures is not None:
        consecutive = max(1, features.consecutive_failures)
    else:
        consecutive = 0
        for score in reversed(scores):
            if score >= 0.5:
                break
            consecutive += 1
        consecutive = max(1, consecutive)

    trend = features.recent_performance_trend
    if trend is None and len(scores) >= 6:
        trend = float(np.mean(scores[-3:]) - np.mean(scores[-6:-3]))

    ledger = history or {}
    return StudentState(
        student_id=student_ref,
        skill_id=stable_skill_id("agentic", topic),
        current_attempt_id=f"req-{uuid.uuid4().hex[:12]}",
        decision_time=datetime.now(UTC),
        prior_answer_count=prior_count,
        recent_accuracy_5_including_current=recent_accuracy,
        skill_attempt_count_prior=skill_prior,
        skill_accuracy_prior=skill_accuracy,
        consecutive_failures_including_current=consecutive,
        recent_performance_trend_3v3=trend,
        current_response_time_s=features.current_response_time_s,
        time_since_previous_answer_s=features.time_since_previous_answer_s,
        authored_question_difficulty=features.authored_question_difficulty,
        prior_displayed_remediation_count=_first(
            features.prior_displayed_remediation_count, ledger.get("displayed"), 0
        ),
        prior_displayed_skill_remediation_count=_first(
            features.prior_displayed_skill_remediation_count, ledger.get("displayed_skill"), 0
        ),
        prior_observed_recovery_rate=_first(
            features.prior_observed_recovery_rate, ledger.get("recovery_rate"), None
        ),
        student_cold_start=prior_count == 0,
        skill_cold_start=skill_prior == 0,
    )


def _linucb_recommend(
    policy,
    features: LearnerFeatures,
    available: list[ActivityOption],
    student_ref: str,
    topic: str,
    state: StudentState | None = None,
    explore: bool = True,
) -> RecommendationResponse:
    """Call the LinUCB policy with a synthetic StudentState built from the
    agentic LearnerFeatures.  Only the fields that map cleanly are populated;
    missing fields use cold-start safe defaults.
    """
    state = state or build_student_state(features, student_ref, topic)

    decision = policy.recommend(state, explore=explore)
    diagnostics = policy.diagnostics(state, explore=explore)

    # Map the LinUCB strategy id to an activity type + difficulty.
    strategy_map = {
        "A0_guided_hint": ("exercise", "easy"),
        "A1_simplified_explanation": ("explanation", "easy"),
        "A2_worked_example": ("explanation", "medium"),
        "A3_scaffolded_mcq": ("quiz", "medium"),
        "A4_targeted_revision": ("revision", "hard"),
    }
    act_type, diff = strategy_map.get(decision.strategy_id, ("quiz", "medium"))

    candidate = (
        _exact(available, act_type, diff)
        or _relax_diff(available, act_type)
        or _relax_type(available, diff)
        or available[0]
    )

    return RecommendationResponse(
        recommendation_id=f"rec-{uuid.uuid4().hex[:12]}",
        activity_type=candidate.activity_type,
        difficulty=candidate.difficulty,
        topic=candidate.topic,
        policy_version=decision.policy_version,
        rationale=decision.reason,
        simulated=False,
        proposed_strategy_id=decision.strategy_id,
        delivered_strategy_id=decision.strategy_id,
        policy_type="linucb",
        policy_provenance=decision.provenance,
        state_hash=decision.state_hash,
        action_scores=dict(zip(ACTION_IDS, diagnostics["scores"], strict=True)),
    )
