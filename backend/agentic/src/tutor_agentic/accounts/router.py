"""Accounts API, mounted by the application next to the tutor router (prefix ``/api/v1``).

POST   /auth/register                     sign up (student or teacher), opens a session
POST   /auth/login                        opens a session (httpOnly cookie)
POST   /auth/logout                       closes it
GET    /auth/me                           the signed-in user
DELETE /auth/me                           deletes the account and its data

GET    /classes                           teacher: own classes; student: joined classes
POST   /classes                           teacher: create a class
GET    /classes/{id}/students             teacher
DELETE /classes/{id}/students/{sid}       teacher: remove a student from the class
GET    /classes/{id}/invitations          teacher
POST   /classes/{id}/invitations          teacher: invite a student by email
DELETE /classes/{id}/invitations/{iid}    teacher: revoke a pending invitation
GET    /invitations/{token}               public: what the invitation link joins
POST   /invitations/{token}/accept        student: join the class

GET    /conversations                     the caller's conversation history
GET    /conversations/{id}                one conversation with its exchanges
DELETE /conversations/{id}
"""

# No ``from __future__ import annotations``: FastAPI resolves these annotations at runtime.
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response, status

from ..auth import Authenticator, Principal
from ..config import Settings
from ..http_auth import (
    clear_session_cookie,
    principal_dependency,
    session_token,
    set_session_cookie,
)
from ..schemas.responses import ErrorResponse
from .schemas import (
    ClassCreate,
    ClassUpdate,
    StudentMove,
    ClassOut,
    ConversationDetail,
    ConversationSummary,
    InvitationCreate,
    InvitationCreated,
    InvitationOut,
    InvitationPreview,
    PendingInvitationOut,
    LoginRequest,
    RegisterRequest,
    StudentOut,
    Token,
    UserOut,
)
from .service import AccountService

_ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 429)}
Id = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


def _client_ip(request: Request) -> str:
    # Behind a reverse proxy, run uvicorn with --proxy-headers so this is the real client.
    return request.client.host if request.client else "unknown"


def create_accounts_router(
    accounts: AccountService, authenticator: Authenticator, settings: Settings
) -> APIRouter:
    router = APIRouter(responses=_ERRORS)
    CurrentPrincipal = Annotated[Principal, Depends(principal_dependency(authenticator))]
    secure = settings.secure_cookies

    def open_session(response: Response, token: str) -> None:
        set_session_cookie(response, token, max_age=accounts.session_ttl_s, secure=secure)
        response.headers["Cache-Control"] = "no-store"

    # --- authentication --------------------------------------------------------------------------

    @router.post(
        "/auth/register",
        response_model=UserOut,
        status_code=status.HTTP_201_CREATED,
        tags=["auth"],
    )
    def register(body: RegisterRequest, request: Request, response: Response) -> UserOut:
        user, token = accounts.register(body, _client_ip(request))
        open_session(response, token)
        return user

    @router.post("/auth/login", response_model=UserOut, tags=["auth"])
    def login(body: LoginRequest, request: Request, response: Response) -> UserOut:
        user, token = accounts.login(body, _client_ip(request))
        open_session(response, token)
        return user

    @router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
    def logout(request: Request, response: Response) -> None:
        accounts.logout(session_token(request))
        clear_session_cookie(response, secure=secure)

    @router.get("/auth/me", response_model=UserOut, tags=["auth"])
    def me(principal: CurrentPrincipal) -> UserOut:
        return accounts.me(principal)

    @router.delete("/auth/me", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
    def delete_me(principal: CurrentPrincipal, response: Response) -> None:
        accounts.delete_account(principal)
        clear_session_cookie(response, secure=secure)

    # --- classes -------------------------------------------------------------------------------

    @router.get("/classes", response_model=list[ClassOut], tags=["classes"])
    def list_classes(principal: CurrentPrincipal) -> list[ClassOut]:
        return accounts.list_classes(principal)

    @router.post(
        "/classes",
        response_model=ClassOut,
        status_code=status.HTTP_201_CREATED,
        tags=["classes"],
    )
    def create_class(body: ClassCreate, principal: CurrentPrincipal) -> ClassOut:
        return accounts.create_class(principal, body.name)

    @router.patch("/classes/{class_id}", response_model=ClassOut, tags=["classes"])
    def rename_class(class_id: Id, body: ClassUpdate, principal: CurrentPrincipal) -> ClassOut:
        return accounts.rename_class(principal, class_id, body.name)

    @router.delete(
        "/classes/{class_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["classes"]
    )
    def delete_class(class_id: Id, principal: CurrentPrincipal) -> None:
        accounts.delete_class(principal, class_id)

    @router.post(
        "/classes/{class_id}/students/{student_id}/move",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["classes"],
    )
    def move_student(
        class_id: Id, student_id: Id, body: StudentMove, principal: CurrentPrincipal
    ) -> None:
        accounts.move_student(principal, class_id, student_id, body.class_id)

    @router.get("/classes/{class_id}/students", response_model=list[StudentOut], tags=["classes"])
    def class_students(class_id: Id, principal: CurrentPrincipal) -> list[StudentOut]:
        return accounts.class_students(principal, class_id)

    @router.delete(
        "/classes/{class_id}/students/{student_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["classes"],
    )
    def remove_student(class_id: Id, student_id: Id, principal: CurrentPrincipal) -> None:
        accounts.remove_student(principal, class_id, student_id)

    @router.get(
        "/classes/{class_id}/invitations", response_model=list[InvitationOut], tags=["classes"]
    )
    def list_invitations(class_id: Id, principal: CurrentPrincipal) -> list[InvitationOut]:
        return accounts.list_invitations(principal, class_id)

    @router.post(
        "/classes/{class_id}/invitations",
        response_model=InvitationCreated,
        status_code=status.HTTP_201_CREATED,
        tags=["classes"],
    )
    def invite(
        class_id: Id, body: InvitationCreate, principal: CurrentPrincipal, response: Response
    ) -> InvitationCreated:
        response.headers["Cache-Control"] = "no-store"
        return accounts.invite(principal, class_id, body.email)

    @router.delete(
        "/classes/{class_id}/invitations/{invitation_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["classes"],
    )
    def revoke_invitation(class_id: Id, invitation_id: Id, principal: CurrentPrincipal) -> None:
        accounts.revoke_invitation(principal, class_id, invitation_id)

    @router.get("/me/invitations", response_model=list[PendingInvitationOut], tags=["classes"])
    def my_invitations(principal: CurrentPrincipal) -> list[PendingInvitationOut]:
        return accounts.my_invitations(principal)

    @router.post("/me/invitations/{invitation_id}/accept", response_model=ClassOut, tags=["classes"])
    def accept_my_invitation(invitation_id: Id, principal: CurrentPrincipal) -> ClassOut:
        return accounts.accept_my_invitation(principal, invitation_id)

    @router.delete(
        "/me/invitations/{invitation_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["classes"],
    )
    def decline_my_invitation(invitation_id: Id, principal: CurrentPrincipal) -> None:
        accounts.decline_my_invitation(principal, invitation_id)

    @router.get("/invitations/{token}", response_model=InvitationPreview, tags=["classes"])
    def preview_invitation(token: Annotated[Token, Path()]) -> InvitationPreview:
        return accounts.preview_invitation(token)

    @router.post("/invitations/{token}/accept", response_model=ClassOut, tags=["classes"])
    def accept_invitation(token: Annotated[Token, Path()], principal: CurrentPrincipal) -> ClassOut:
        return accounts.accept_invitation(principal, token)

    # --- conversation history ------------------------------------------------------------------

    @router.get("/conversations", response_model=list[ConversationSummary], tags=["history"])
    def list_conversations(principal: CurrentPrincipal) -> list[ConversationSummary]:
        return accounts.list_conversations(principal)

    @router.get(
        "/conversations/{conversation_id}", response_model=ConversationDetail, tags=["history"]
    )
    def get_conversation(conversation_id: Id, principal: CurrentPrincipal) -> ConversationDetail:
        return accounts.get_conversation(principal, conversation_id)

    @router.delete(
        "/conversations/{conversation_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["history"],
    )
    def delete_conversation(conversation_id: Id, principal: CurrentPrincipal) -> None:
        accounts.delete_conversation(principal, conversation_id)

    return router
