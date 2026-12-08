"""Authentication: who is calling, as a ``Principal``.

- ``SessionAuthenticator``: real accounts (``accounts`` package). The credential is the session
  token from the httpOnly cookie set at login; identity, role and classes come from the database.
- ``DevTokenAuthenticator``: a DEVELOPMENT/TEST-ONLY stub mapping configured tokens to
  pseudonymous test identities (used by the automated tests). Refuses to run elsewhere.

Roles are always derived server-side from the validated credential; client-supplied role headers
are never read.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from .config import DevIdentity, Settings
from .errors import AuthenticationRequired, Forbidden

if TYPE_CHECKING:
    from .accounts.service import AccountService

Role = Literal["student", "teacher", "parent", "supervisor"]


class Principal(BaseModel):
    model_config = ConfigDict(frozen=True)

    subject_ref: str  # pseudonymous; never a name or email
    role: Role
    class_ids: frozenset[str] = frozenset()
    # parent/supervisor: the children they follow; teacher (session): the students of their classes
    supervised_student_refs: frozenset[str] = frozenset()
    auth_mode: Literal["dev_stub", "external", "session"]

    def require_role(self, *roles: Role) -> None:
        if self.role not in roles:
            raise Forbidden()

    def require_class(self, class_id: str) -> None:
        if class_id not in self.class_ids:
            raise Forbidden("You are not authorized for this class.")

    def require_student_access(self, student_ref: str) -> None:
        """Guards parent/supervisor access to a specific student's data."""
        if self.role in ("parent", "supervisor"):
            if student_ref not in self.supervised_student_refs:
                raise Forbidden("You are not authorized to access this student's data.")
        elif self.role == "teacher":
            # With real accounts a teacher only reaches the students of their own classes.
            if self.auth_mode == "session" and student_ref not in self.supervised_student_refs:
                raise Forbidden("This student is not in one of your classes.")
        elif self.role == "student":
            if student_ref != self.subject_ref:
                raise Forbidden("Students can only access their own data.")


class Authenticator(Protocol):
    def authenticate(self, bearer_token: str | None) -> Principal: ...


class DevTokenAuthenticator:
    def __init__(self, tokens: dict[str, DevIdentity], *, environment: str) -> None:
        if environment not in ("development", "test"):
            raise RuntimeError("DevTokenAuthenticator is restricted to development/test")
        self._tokens = dict(tokens)

    def authenticate(self, bearer_token: str | None) -> Principal:
        if not bearer_token:
            raise AuthenticationRequired()
        identity = None
        for token, candidate in self._tokens.items():
            # Compare against every entry so timing does not reveal which token matched.
            if secrets.compare_digest(token.encode(), bearer_token.encode()):
                identity = candidate
        if identity is None:
            raise AuthenticationRequired("Invalid credentials.")
        return Principal(
            subject_ref=identity.subject_ref,
            role=identity.role,
            class_ids=frozenset(identity.class_ids),
            supervised_student_refs=frozenset(identity.supervised_student_refs),
            auth_mode="dev_stub",
        )


class SessionAuthenticator:
    def __init__(self, accounts: AccountService) -> None:
        self._accounts = accounts

    def authenticate(self, bearer_token: str | None) -> Principal:
        if not bearer_token:
            raise AuthenticationRequired()
        principal = self._accounts.principal_for(bearer_token)
        if principal is None:
            raise AuthenticationRequired("Your session has expired. Please sign in again.")
        return principal


class ChainAuthenticator:
    """Tries each authenticator in turn; the first that recognises the credential wins."""

    def __init__(self, *authenticators: Authenticator) -> None:
        self._authenticators = authenticators

    def authenticate(self, bearer_token: str | None) -> Principal:
        last: AuthenticationRequired = AuthenticationRequired()
        for authenticator in self._authenticators:
            try:
                return authenticator.authenticate(bearer_token)
            except AuthenticationRequired as exc:
                last = exc
        raise last


class RejectAllAuthenticator:
    """Default when no authentication is configured: every request is refused."""

    def authenticate(self, bearer_token: str | None) -> Principal:
        raise AuthenticationRequired("Authentication is not configured.")


def build_authenticator(
    settings: Settings, accounts: AccountService | None = None
) -> Authenticator:
    chain: list[Authenticator] = []
    if accounts is not None:
        chain.append(SessionAuthenticator(accounts))
    if settings.is_development and settings.dev_auth_tokens:
        chain.append(
            DevTokenAuthenticator(settings.dev_auth_tokens, environment=settings.environment)
        )
    if not chain:
        return RejectAllAuthenticator()
    return chain[0] if len(chain) == 1 else ChainAuthenticator(*chain)
