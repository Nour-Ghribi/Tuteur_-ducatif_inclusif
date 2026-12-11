"""RL recommendation microservice.

Exposes the LinUCB adaptive policy (or rule-based fallback) over HTTP so the
agentic layer can call it via TUTOR_RL_SERVICE_URL=http://rl:8001.

Endpoints
---------
POST /v1/recommend   RecommendationRequest  → RecommendationResponse
POST /v1/outcomes    OutcomeRequest         → OutcomeResponse
GET  /health                               → {"status": "ok", ...}
GET  /ready                                → {"status": "ok"|"degraded", ...}

Environment
-----------
RL_POLICY_CHECKPOINT   path to LinUCB .pkl checkpoint (optional)
RL_SERVICE_API_KEY     bearer token expected in Authorization header (optional)
RL_HOST                bind host (default 0.0.0.0)
RL_PORT                bind port (default 8001)
"""
from __future__ import annotations

import copy
import os
import secrets
import threading
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from tuteur.adaptive.models import stable_skill_id

from .policy_bridge import build_student_state, recommend
from .schemas import (
    OutcomeRequest,
    OutcomeResponse,
    RecommendationRequest,
    RecommendationResponse,
)
from .store import DecisionStore, StoredDecision

# ---------------------------------------------------------------------------
# Policy loading (optional — falls back to rule-based if not configured)
# ---------------------------------------------------------------------------

_DEFAULT_CHECKPOINT = Path(__file__).resolve().parents[2] / "models" / "linucb_demo_v1.json"
# An empty value (e.g. compose's "${RL_POLICY_CHECKPOINT:-}") means "not set": use the default.
# A non-empty but invalid path is NOT replaced: it fails explicitly at load time.
_CHECKPOINT = os.getenv("RL_POLICY_CHECKPOINT", "").strip() or str(_DEFAULT_CHECKPOINT)
_LEARNING_MODE = os.getenv("RL_LEARNING_MODE", "frozen_inference")
_VALID_MODES = {
    "synthetic_demo",
    "offline_evaluation",
    "frozen_inference",
    "experimental_online",
    "controlled_production",
}
if _LEARNING_MODE not in _VALID_MODES:
    raise RuntimeError(f"Invalid RL_LEARNING_MODE: {_LEARNING_MODE}")
_ALLOW_FALLBACK = os.getenv("RL_ALLOW_RULE_FALLBACK", "false").lower() == "true"
_ONLINE_ENABLED = _LEARNING_MODE in {"experimental_online", "controlled_production"}
_STATE_DB = os.getenv("RL_STATE_DB_PATH", "data/rl/decisions.sqlite3")
# Online updates never overwrite the versioned base checkpoint: they go to a separate file.
_ONLINE_CHECKPOINT = os.getenv(
    "RL_ONLINE_CHECKPOINT_PATH", str(Path(_STATE_DB).parent / "linucb_online.json")
)
_LOAD_CHECKPOINT = (
    _ONLINE_CHECKPOINT
    if _ONLINE_ENABLED and Path(_ONLINE_CHECKPOINT).is_file()
    else _CHECKPOINT
)
_policy = None
_policy_error: str | None = None
_policy_lock = threading.RLock()
_store = DecisionStore(_STATE_DB)

if _LOAD_CHECKPOINT:
    try:
        from tuteur.adaptive.policy import LinUCBPolicy
        _policy = LinUCBPolicy.load(Path(_LOAD_CHECKPOINT))
    except Exception as exc:
        _policy_error = f"{type(exc).__name__}: {exc}"

# ---------------------------------------------------------------------------
# Auth (optional shared secret)
# ---------------------------------------------------------------------------

_API_KEY = os.getenv("RL_SERVICE_API_KEY", "")


def _check_auth(request: Request) -> None:
    if not _API_KEY:
        return
    header = request.headers.get("Authorization", "")
    token = header.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(token.encode(), _API_KEY.encode()):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


RECOMMENDATIONS = Counter("rl_recommendations_total", "RL recommendations", ["policy"])
STRATEGIES = Counter("rl_strategy_total", "Delivered strategies", ["strategy"])
OUTCOMES = Counter("rl_outcomes_total", "RL feedback events", ["status"])
UPDATES = Counter("rl_policy_updates_total", "Applied online policy updates")
FALLBACKS = Counter("rl_fallbacks_total", "Rule-based fallback decisions")
ERRORS = Counter("rl_errors_total", "RL errors", ["kind"])
LATENCY = Histogram("rl_recommendation_seconds", "RL recommendation latency")
POLICY_INFO = Gauge(
    "rl_active_policy_info", "Active policy (value 1)", ["policy_version", "mode", "provenance"]
)


def _publish_policy_info() -> None:
    POLICY_INFO.clear()
    if _policy is not None:
        POLICY_INFO.labels(
            str(_policy.metadata.get("policy_version")),
            _LEARNING_MODE,
            str(_policy.metadata.get("provenance")),
        ).set(1)


_publish_policy_info()
if _policy_error:
    ERRORS.labels("checkpoint_load").inc()

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Tuteur RL Service",
    version="1.0.0",
    description="LinUCB adaptive recommendation service for the inclusive educational tutor.",
)


@app.get("/health", tags=["system"])
def health() -> dict:
    return {"status": "ok", "service": "rl"}


@app.get("/ready", tags=["system"])
def ready() -> dict:
    mode = "linucb" if _policy is not None else "rule-based"
    return {
        "status": "ok" if _policy is not None or _ALLOW_FALLBACK else "degraded",
        "policy_mode": mode,
        "learning_mode": _LEARNING_MODE,
        "online_learning_enabled": _ONLINE_ENABLED,
        "fallback_allowed": _ALLOW_FALLBACK,
        "policy_version": _policy.metadata.get("policy_version") if _policy else None,
        "provenance": _policy.metadata.get("provenance") if _policy else None,
        "checkpoint": _LOAD_CHECKPOINT or None,
        "checkpoint_error": _policy_error,
        "ledger": _store.counts(),
    }


@app.get("/metrics", include_in_schema=False)
def metrics() -> PlainTextResponse:
    return PlainTextResponse(generate_latest().decode(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/recommend", response_model=RecommendationResponse, tags=["rl"])
async def post_recommend(body: RecommendationRequest, request: Request) -> RecommendationResponse:
    _check_auth(request)
    skill_id = stable_skill_id("agentic", body.topic)
    state = build_student_state(
        body.features,
        body.student_ref,
        body.topic,
        history=_store.student_history(body.student_ref, skill_id),
    )
    try:
        with LATENCY.time(), _policy_lock:
            response = recommend(
                features=body.features,
                available=body.available_activities,
                student_ref=body.student_ref,
                topic=body.topic,
                linucb_policy=_policy,
                allow_fallback=_ALLOW_FALLBACK,
                state=state,
                # The uncertainty bonus only pays off when feedback can update the policy.
                explore=_ONLINE_ENABLED,
            )
    except Exception as exc:
        ERRORS.labels("recommend").inc()
        raise HTTPException(status_code=503, detail=f"RL policy unavailable: {exc}") from exc
    _store.record_decision(
        StoredDecision(
            recommendation_id=response.recommendation_id,
            student_ref=body.student_ref,
            strategy_id=response.delivered_strategy_id,
            state_vector=state.to_vector().tolist(),
            state_hash=response.state_hash,
            policy_version=response.policy_version or "unknown",
            skill_id=skill_id,
        )
    )
    RECOMMENDATIONS.labels(response.policy_type).inc()
    STRATEGIES.labels(response.delivered_strategy_id).inc()
    if response.policy_type == "rule_based_fallback":
        FALLBACKS.inc()
    return response


@app.post("/v1/outcomes", response_model=OutcomeResponse, tags=["rl"])
async def post_outcome(body: OutcomeRequest, request: Request) -> OutcomeResponse:
    """Persist feedback and update once in an explicitly online learning mode."""
    _check_auth(request)
    decision = _store.get_decision(body.recommendation_id)
    if decision is None or decision.student_ref != body.student_ref:
        raise HTTPException(status_code=404, detail="Unknown recommendation")
    if body.delivered_strategy_id != decision.strategy_id:
        raise HTTPException(status_code=409, detail="Delivered strategy differs from decision")

    censored = (
        body.delivery_status != "delivered"
        or not body.completed
        or body.recovered is None
    )
    intended_status = "censored" if censored else ("pending" if _ONLINE_ENABLED else "frozen")
    inserted = _store.begin_feedback(
        event_id=body.event_id,
        recommendation_id=body.recommendation_id,
        delivered_strategy_id=body.delivered_strategy_id,
        delivery_status=body.delivery_status,
        recovered=body.recovered,
        update_status=intended_status,
    )
    if not inserted:
        OUTCOMES.labels("duplicate").inc()
        return OutcomeResponse(
            accepted=True,
            duplicate=True,
            update_status="duplicate",
            policy_version=decision.policy_version,
        )

    version = decision.policy_version
    status = intended_status
    if intended_status == "pending":
        status = "updated"
        version = _apply_online_update(body, decision)
    OUTCOMES.labels(status).inc()
    return OutcomeResponse(accepted=True, update_status=status, policy_version=version)


def _apply_online_update(body: OutcomeRequest, decision: StoredDecision) -> str:
    """Update the matrix of the delivered action once, atomically.

    The update is applied to a copy that is persisted first and only then swapped in, so a
    failing save can never leave memory, checkpoint and ledger out of step.
    """
    global _policy
    try:
        if _policy is None:
            raise RuntimeError("Online update requires a loaded LinUCB policy")
        with _policy_lock:
            candidate = copy.deepcopy(_policy)
            candidate.update(
                np.asarray(decision.state_vector, dtype=float),
                decision.strategy_id,
                float(body.recovered),
            )
            candidate.save(_ONLINE_CHECKPOINT)
            version = str(candidate.metadata["policy_version"])
            _store.finalize_update(
                body.event_id,
                body.recommendation_id,
                decision.strategy_id,
                float(body.recovered),
                version,
            )
            _policy = candidate
            _publish_policy_info()
    except Exception as exc:
        ERRORS.labels("online_update").inc()
        _store.mark_feedback(body.event_id, "rejected")
        raise HTTPException(status_code=503, detail=f"Online update failed: {exc}") from exc
    UPDATES.inc()
    return version


# ---------------------------------------------------------------------------
# Dev entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "backend.rl.main:app",
        host=os.getenv("RL_HOST", "0.0.0.0"),
        port=int(os.getenv("RL_PORT", "8001")),
        reload=False,
    )
