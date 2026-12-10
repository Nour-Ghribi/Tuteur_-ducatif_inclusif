"""Credential extraction shared by every router.

The browser authenticates with an httpOnly session cookie (unreadable by JavaScript, so an XSS
cannot steal it). Programmatic clients and the tests may still send ``Authorization: Bearer``.

CSRF: the cookie is ``SameSite=Lax`` (not sent on cross-site POSTs), and every state-changing
request authenticated by the cookie must also carry ``X-Requested-With``, a header a cross-site
form cannot set and a cross-origin script can only set after a CORS preflight the API refuses.
"""

# No ``from __future__ import annotations``: FastAPI resolves these annotations at runtime.
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .auth import Authenticator, Principal
from .errors import Forbidden

SESSION_COOKIE = "tutor_session"
CSRF_HEADER = "X-Requested-With"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_bearer = HTTPBearer(auto_error=False)


def session_token(request: Request) -> str | None:
    return request.cookies.get(SESSION_COOKIE) or None


def principal_dependency(authenticator: Authenticator) -> Callable[..., Principal]:
    def current_principal(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> Principal:
        if credentials is not None:
            return authenticator.authenticate(credentials.credentials)
        token = session_token(request)
        if token and request.method not in _SAFE_METHODS and not request.headers.get(CSRF_HEADER):
            raise Forbidden("Missing X-Requested-With header.")
        return authenticator.authenticate(token)

    return current_principal


def set_session_cookie(response: Response, token: str, *, max_age: int, secure: bool) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, *, secure: bool) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=secure, httponly=True, samesite="lax")
