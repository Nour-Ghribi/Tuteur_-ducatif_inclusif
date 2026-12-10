"""Métriques Prometheus de l'API FastAPI."""

import time
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.routing import Match

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Nombre total de requêtes HTTP reçues.",
    labelnames=("method", "endpoint", "status"),
)

HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "Durée des requêtes HTTP en secondes.",
    labelnames=("method", "endpoint"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

ADAPTER_CALLS = Counter(
    "tutor_adapter_calls_total",
    "Adapter calls by bounded technical labels.",
    ("service", "operation", "outcome"),
)
ADAPTER_DURATION = Histogram(
    "tutor_adapter_duration_seconds",
    "Adapter call latency.",
    ("service", "operation"),
)
WORKFLOWS = Counter(
    "tutor_workflows_total",
    "Tutor workflows by result.",
    ("workflow", "outcome", "simulated"),
)
WORKFLOW_DURATION = Histogram(
    "tutor_workflow_duration_seconds", "Tutor workflow latency.", ("workflow",)
)
VERIFICATIONS = Counter(
    "tutor_verifications_total", "Structured output verification results.", ("workflow", "passed")
)
ADAPTIVE_DECISIONS = Counter(
    "tutor_adaptive_decisions_total",
    "Adaptive remediation decisions by stable strategy and provenance.",
    ("strategy", "provenance"),
)
ADAPTIVE_DURATION = Histogram(
    "tutor_adaptive_inference_duration_seconds", "Adaptive policy inference latency."
)


class PrometheusTelemetrySink:
    """Consumes safe agentic events without recording learner content or identifiers."""

    def emit(self, event) -> None:
        attributes = event.attributes
        if event.name == "tutor.adapter.call":
            service = str(attributes.get("service") or "unknown")
            operation = str(attributes.get("operation") or "unknown")
            outcome = str(attributes.get("outcome") or "unknown")
            ADAPTER_CALLS.labels(service, operation, outcome).inc()
            ADAPTER_DURATION.labels(service, operation).observe(
                float(attributes.get("latency_ms") or 0) / 1000
            )
        elif event.name == "tutor.workflow.completed":
            workflow = str(attributes.get("workflow") or "unknown")
            WORKFLOWS.labels(
                workflow,
                str(attributes.get("outcome") or "unknown"),
                str(bool(attributes.get("simulated"))).lower(),
            ).inc()
            WORKFLOW_DURATION.labels(workflow).observe(
                float(attributes.get("latency_ms") or 0) / 1000
            )
        elif event.name == "tutor.verification.result":
            VERIFICATIONS.labels(
                str(attributes.get("workflow") or "unknown"),
                str(bool(attributes.get("passed"))).lower(),
            ).inc()
        elif event.name == "tutor.adaptive.decision":
            ADAPTIVE_DECISIONS.labels(
                str(attributes.get("strategy") or "unknown"),
                str(attributes.get("provenance") or "unknown"),
            ).inc()
            ADAPTIVE_DURATION.observe(float(attributes.get("latency_ms") or 0) / 1000)

        # Event spans contain only bounded operational metadata; request/student content is absent.
        try:
            from opentelemetry import trace

            with trace.get_tracer("tuteur.events").start_as_current_span(event.name) as span:
                for key, value in attributes.items():
                    if value is not None:
                        span.set_attribute(key, value)
        except Exception:
            pass


def _route_template(request: Request) -> str:
    """Retourne le chemin déclaré plutôt qu'une URL pouvant créer trop de labels."""
    for route in request.app.routes:
        match, _ = route.matches(request.scope)
        if match is Match.FULL:
            return getattr(route, "path", "unknown")
    return "unmatched"


async def observe_request(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Mesure le volume, le statut et la durée des requêtes applicatives."""
    endpoint = _route_template(request)
    started_at = time.perf_counter()
    status_code = 500

    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        if endpoint != "/metrics":
            elapsed_seconds = time.perf_counter() - started_at
            HTTP_REQUESTS.labels(
                method=request.method,
                endpoint=endpoint,
                status=str(status_code),
            ).inc()
            HTTP_REQUEST_DURATION.labels(
                method=request.method,
                endpoint=endpoint,
            ).observe(elapsed_seconds)


def prometheus_metrics() -> Response:
    """Expose le registre Prometheus au format texte standard."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
