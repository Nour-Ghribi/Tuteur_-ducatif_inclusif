"""Client of the guard service (backend/guard, Qwen3Guard)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GuardVerdict:
    safety: str  # Safe | Unsafe | Controversial
    categories: tuple[str, ...] = field(default_factory=tuple)
    model: str | None = None


class Guard(Protocol):
    async def moderate(self, text: str) -> GuardVerdict | None:
        """The verdict, or ``None`` when the guard could not be asked."""
        ...


class NoGuard:
    """No guard service configured: only the built-in distress phrases are checked."""

    async def moderate(self, text: str) -> GuardVerdict | None:
        return None


class HttpGuardClient:
    def __init__(self, base_url: str, *, timeout_s: float, api_key: str | None = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_s
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    async def moderate(self, text: str) -> GuardVerdict | None:
        # Fail-open: a lesson is never refused because the guard is down; the gap is logged.
        # One client per call: a pooled client is bound to the event loop that opened it.
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, timeout=self._timeout, headers=self._headers
            ) as client:
                response = await client.post("/v1/moderate", json={"text": text[:8000]})
            response.raise_for_status()
            body = response.json()
            return GuardVerdict(
                safety=str(body["safety"]),
                categories=tuple(str(c) for c in body.get("categories") or ()),
                model=body.get("model"),
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            logger.warning("guard service unavailable, message not screened: %s", type(exc).__name__)
            return None
