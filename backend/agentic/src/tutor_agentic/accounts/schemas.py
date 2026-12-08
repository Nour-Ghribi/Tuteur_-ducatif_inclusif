"""Request and response models of the accounts API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from ..schemas.common import StrictModel

# Deliberately simple: the real check is that the person can use the address (invitations).
_EMAIL_PATTERN = r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$"
Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=254, pattern=_EMAIL_PATTERN),
    AfterValidator(str.lower),
]
# Length only (NIST SP 800-63B): no composition rules, long passphrases welcome.
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Token = Annotated[
    str, StringConstraints(min_length=20, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
]
Role = Literal["student", "teacher"]


class _CredentialsModel(BaseModel):
    """Like ``StrictModel`` but never strips whitespace: a password is used exactly as typed."""

    model_config = ConfigDict(extra="forbid")


class RegisterRequest(_CredentialsModel):
    email: Email
    password: Password
    display_name: DisplayName
    role: Role
    invitation_token: Token | None = None  # joins the class on sign-up (student only)


class LoginRequest(_CredentialsModel):
    email: Email
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class UserOut(StrictModel):
    id: str
    email: str
    display_name: str
    role: Role
    created_at: datetime


ClassName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class ClassCreate(StrictModel):
    name: ClassName


class ClassUpdate(StrictModel):
    name: ClassName


class StudentMove(StrictModel):
    """Moves a student to another class of the same teacher."""

    class_id: Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


class ClassOut(StrictModel):
    id: str
    name: str
    teacher_name: str
    student_count: int
    created_at: datetime


class StudentOut(StrictModel):
    id: str
    display_name: str
    email: str
    joined_at: datetime


class InvitationCreate(StrictModel):
    email: Email


class InvitationOut(StrictModel):
    id: str
    email: str
    status: Literal["pending", "accepted", "expired"]
    created_at: datetime
    expires_at: datetime


class InvitationCreated(InvitationOut):
    # Shown once to the teacher (to send to the student); only its digest is stored.
    token: str


class PendingInvitationOut(StrictModel):
    """An invitation addressed to the signed-in student, shown in their space."""

    id: str
    class_name: str
    teacher_name: str
    created_at: datetime
    expires_at: datetime


class InvitationPreview(StrictModel):
    class_name: str
    teacher_name: str
    email: str
    status: Literal["pending", "accepted", "expired"]


class ConversationSummary(StrictModel):
    id: str
    title: str
    course_id: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class MessageOut(StrictModel):
    id: int
    kind: Literal["experience", "answer"]
    user_text: str | None
    response: dict[str, Any]
    created_at: datetime


class ConversationDetail(ConversationSummary):
    messages: list[MessageOut] = Field(default_factory=list)
