"""Conversation memory: every exchange of a user with the tutor, so it can be found again later.

``TutorService`` appends one entry per exchange (what the user sent, the validated UI the tutor
returned) and gives the conversation id back in the response; the browser sends it with the next
message to continue the same conversation. The SQL implementation lives in ``db.stores``; the
in-memory one is used when no database is configured (tests).
"""

from __future__ import annotations

import uuid
from typing import Any, Literal, Protocol

from .errors import NotFound

ExchangeKind = Literal["experience", "answer"]
TITLE_MAX = 120


def make_title(text: str | None, fallback: str) -> str:
    title = " ".join((text or "").split())
    if not title:
        return fallback[:TITLE_MAX]
    return title if len(title) <= TITLE_MAX else title[: TITLE_MAX - 1].rstrip() + "…"


class ConversationLog(Protocol):
    def check(self, owner_ref: str, conversation_id: str) -> None:
        """Raises ``NotFound`` unless the conversation exists and belongs to ``owner_ref``."""
        ...

    def append(
        self,
        owner_ref: str,
        conversation_id: str | None,
        *,
        kind: ExchangeKind,
        course_id: str,
        user_text: str | None,
        request: dict[str, Any],
        response: dict[str, Any],
    ) -> str:
        """Adds one exchange and returns the conversation id (a new one when ``None``).

        Raises ``NotFound`` when ``conversation_id`` does not belong to ``owner_ref``.
        """
        ...


class InMemoryConversationLog:
    def __init__(self) -> None:
        self._owners: dict[str, str] = {}
        self.entries: dict[str, list[dict[str, Any]]] = {}

    def check(self, owner_ref: str, conversation_id: str) -> None:
        if self._owners.get(conversation_id) != owner_ref:
            raise NotFound("Unknown conversation.")

    def append(
        self,
        owner_ref: str,
        conversation_id: str | None,
        *,
        kind: ExchangeKind,
        course_id: str,
        user_text: str | None,
        request: dict[str, Any],
        response: dict[str, Any],
    ) -> str:
        if conversation_id is None:
            conversation_id = uuid.uuid4().hex
            self._owners[conversation_id] = owner_ref
        elif self._owners.get(conversation_id) != owner_ref:
            raise NotFound("Unknown conversation.")
        self.entries.setdefault(conversation_id, []).append(
            {"kind": kind, "course_id": course_id, "user_text": user_text, "response": response}
        )
        return conversation_id
