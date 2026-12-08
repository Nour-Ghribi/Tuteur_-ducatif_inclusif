"""Accounts use cases: sign-up, login, sessions, classes, invitations and conversation history.

Authorization rules:
- anyone can sign up as a student or a teacher; a student who signs up through an invitation
  joins the teacher's class in the same transaction;
- an invitation names one email address: only the account with that address can accept it;
- a teacher sees only their own classes and the students in them; a student sees only their
  own conversations. Ids from the URL are always checked against the caller.
"""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import Principal
from ..config import Settings
from ..db.database import Database
from ..db.models import (
    AuthSession,
    ClassMember,
    Conversation,
    Invitation,
    IssuedItem,
    LearningAttempt,
    SchoolClass,
    StoredProfile,
    User,
    utc_now,
)
from ..db.stores import count_messages
from ..errors import AuthenticationRequired, Conflict, Forbidden, NotFound, TooManyRequests
from .schemas import (
    ClassOut,
    ConversationDetail,
    ConversationSummary,
    InvitationCreated,
    InvitationOut,
    InvitationPreview,
    LoginRequest,
    PendingInvitationOut,
    MessageOut,
    RegisterRequest,
    StudentOut,
    UserOut,
)
from .security import (
    SlidingWindowLimiter,
    burn_password_check,
    hash_password,
    new_token,
    token_digest,
    verify_password,
)

LOGIN_FAILED = "Invalid email or password."
SESSION_TOUCH_INTERVAL = timedelta(minutes=5)
MAX_CONVERSATIONS_LISTED = 200
MAX_CLASSES_PER_TEACHER = 100
MAX_PENDING_INVITATIONS_PER_CLASS = 500


def _user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,  # type: ignore[arg-type]
        created_at=user.created_at,
    )


def _invitation_status(invitation: Invitation) -> str:
    if invitation.accepted_at is not None:
        return "accepted"
    return "expired" if invitation.expires_at < utc_now() else "pending"


class AccountService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._session_ttl = timedelta(hours=settings.session_ttl_hours)
        self._invitation_ttl = timedelta(days=settings.invitation_ttl_days)
        self._login_by_email = SlidingWindowLimiter(limit=10, window_s=15 * 60)
        self._login_by_ip = SlidingWindowLimiter(limit=50, window_s=15 * 60)
        self._register_by_ip = SlidingWindowLimiter(limit=20, window_s=60 * 60)

    @property
    def session_ttl_s(self) -> int:
        return int(self._session_ttl.total_seconds())

    # --- sign-up, login, sessions --------------------------------------------------------------

    def register(self, request: RegisterRequest, client_ip: str) -> tuple[UserOut, str]:
        if not self._register_by_ip.allow(client_ip):
            raise TooManyRequests()
        if request.invitation_token and request.role != "student":
            raise Forbidden("Only students can accept a class invitation.")
        password_hash = hash_password(request.password)
        try:
            with self._db.session() as session:
                invitation = None
                if request.invitation_token:
                    invitation = self._usable_invitation(session, request.invitation_token)
                    if invitation.email != request.email:
                        raise Forbidden("This invitation was sent to another email address.")
                user = User(
                    email=request.email,
                    password_hash=password_hash,
                    display_name=request.display_name,
                    role=request.role,
                    last_login_at=utc_now(),
                )
                session.add(user)
                session.flush()  # raises IntegrityError now if the email is taken
                if invitation is not None:
                    self._join(session, invitation, user)
                token = self._open_session(session, user)
                return _user_out(user), token
        except IntegrityError as exc:
            raise Conflict("An account already exists for this email.", code="email_taken") from exc

    def login(self, request: LoginRequest, client_ip: str) -> tuple[UserOut, str]:
        if not (self._login_by_ip.allow(client_ip) and self._login_by_email.allow(request.email)):
            raise TooManyRequests()
        with self._db.session() as session:
            user = session.scalar(select(User).where(User.email == request.email))
            if user is None:
                burn_password_check(request.password)
                raise AuthenticationRequired(LOGIN_FAILED)
            if not verify_password(request.password, user.password_hash):
                raise AuthenticationRequired(LOGIN_FAILED)
            user.last_login_at = utc_now()
            # housekeeping: this user's expired sessions
            session.execute(
                delete(AuthSession).where(
                    AuthSession.user_id == user.id, AuthSession.expires_at < utc_now()
                )
            )
            token = self._open_session(session, user)
            self._login_by_email.reset(request.email)
            return _user_out(user), token

    def logout(self, token: str | None) -> None:
        if not token:
            return
        with self._db.session() as session:
            session.execute(
                delete(AuthSession).where(AuthSession.token_digest == token_digest(token))
            )

    def principal_for(self, token: str) -> Principal | None:
        """The identity behind a session token, or ``None`` if unknown or expired."""
        now = utc_now()
        with self._db.session() as session:
            auth = session.get(AuthSession, token_digest(token))
            if auth is None:
                return None
            if auth.expires_at < now:
                session.delete(auth)
                return None
            if now - auth.last_seen_at > SESSION_TOUCH_INTERVAL:
                auth.last_seen_at = now
            user = auth.user
            if user.role == "teacher":
                class_ids = session.scalars(
                    select(SchoolClass.id).where(SchoolClass.teacher_id == user.id)
                ).all()
                student_refs = session.scalars(
                    select(ClassMember.student_id)
                    .join(SchoolClass, SchoolClass.id == ClassMember.class_id)
                    .where(SchoolClass.teacher_id == user.id)
                ).all()
            else:
                class_ids = session.scalars(
                    select(ClassMember.class_id).where(ClassMember.student_id == user.id)
                ).all()
                student_refs = []
            return Principal(
                subject_ref=user.id,
                role=user.role,  # type: ignore[arg-type]
                class_ids=frozenset(class_ids),
                supervised_student_refs=frozenset(student_refs),
                auth_mode="session",
            )

    def me(self, principal: Principal) -> UserOut:
        with self._db.session() as session:
            user = session.get(User, principal.subject_ref)
            if user is None:
                raise AuthenticationRequired()
            return _user_out(user)

    def _open_session(self, session: Session, user: User) -> str:
        token = new_token()
        now = utc_now()
        session.add(
            AuthSession(
                token_digest=token_digest(token),
                user_id=user.id,
                created_at=now,
                last_seen_at=now,
                expires_at=now + self._session_ttl,
            )
        )
        return token

    # --- classes and invitations ---------------------------------------------------------------

    def create_class(self, principal: Principal, name: str) -> ClassOut:
        principal.require_role("teacher")
        with self._db.session() as session:
            count = session.scalar(
                select(func.count()).where(SchoolClass.teacher_id == principal.subject_ref)
            )
            if (count or 0) >= MAX_CLASSES_PER_TEACHER:
                raise Conflict("Too many classes.", code="class_limit")
            school_class = SchoolClass(name=name, teacher_id=principal.subject_ref)
            session.add(school_class)
            session.flush()
            return self._class_out(session, school_class)

    def list_classes(self, principal: Principal) -> list[ClassOut]:
        with self._db.session() as session:
            query = select(SchoolClass).order_by(SchoolClass.created_at)
            if principal.role == "teacher":
                query = query.where(SchoolClass.teacher_id == principal.subject_ref)
            else:
                query = query.join(ClassMember, ClassMember.class_id == SchoolClass.id).where(
                    ClassMember.student_id == principal.subject_ref
                )
            return [self._class_out(session, c) for c in session.scalars(query).all()]

    def rename_class(self, principal: Principal, class_id: str, name: str) -> ClassOut:
        with self._db.session() as session:
            school_class = self._own_class(session, principal, class_id)
            school_class.name = name
            session.flush()
            return self._class_out(session, school_class)

    def delete_class(self, principal: Principal, class_id: str) -> None:
        """Deletes the class, its memberships and its invitations; student accounts are kept."""
        with self._db.session() as session:
            school_class = self._own_class(session, principal, class_id)
            session.execute(delete(Invitation).where(Invitation.class_id == class_id))
            session.execute(delete(ClassMember).where(ClassMember.class_id == class_id))
            session.delete(school_class)

    def move_student(
        self, principal: Principal, class_id: str, student_id: str, target_class_id: str
    ) -> None:
        """Moves a student between two classes of the same teacher, in one transaction."""
        with self._db.session() as session:
            self._own_class(session, principal, class_id)
            self._own_class(session, principal, target_class_id)
            membership = session.get(ClassMember, (class_id, student_id))
            if membership is None:
                raise NotFound("Unknown student.")
            if target_class_id == class_id:
                return
            if session.get(ClassMember, (target_class_id, student_id)) is None:
                session.add(ClassMember(class_id=target_class_id, student_id=student_id))
            session.delete(membership)

    def class_students(self, principal: Principal, class_id: str) -> list[StudentOut]:
        with self._db.session() as session:
            self._own_class(session, principal, class_id)
            members = session.scalars(
                select(ClassMember)
                .where(ClassMember.class_id == class_id)
                .order_by(ClassMember.joined_at)
            ).all()
            return [
                StudentOut(
                    id=m.student.id,
                    display_name=m.student.display_name,
                    email=m.student.email,
                    joined_at=m.joined_at,
                )
                for m in members
            ]

    def remove_student(self, principal: Principal, class_id: str, student_id: str) -> None:
        with self._db.session() as session:
            self._own_class(session, principal, class_id)
            session.execute(
                delete(ClassMember).where(
                    ClassMember.class_id == class_id, ClassMember.student_id == student_id
                )
            )

    def invite(self, principal: Principal, class_id: str, email: str) -> InvitationCreated:
        with self._db.session() as session:
            self._own_class(session, principal, class_id)
            pending = session.scalar(
                select(func.count()).where(
                    Invitation.class_id == class_id,
                    Invitation.accepted_at.is_(None),
                    Invitation.expires_at > utc_now(),
                )
            )
            if (pending or 0) >= MAX_PENDING_INVITATIONS_PER_CLASS:
                raise Conflict("Too many pending invitations.", code="invitation_limit")
            already = session.scalar(
                select(ClassMember)
                .join(User, User.id == ClassMember.student_id)
                .where(ClassMember.class_id == class_id, User.email == email)
            )
            if already is not None:
                raise Conflict("This student is already in the class.", code="already_member")
            token = new_token()
            now = utc_now()
            invitation = Invitation(
                class_id=class_id,
                email=email,
                token_digest=token_digest(token),
                created_by=principal.subject_ref,
                created_at=now,
                expires_at=now + self._invitation_ttl,
            )
            session.add(invitation)
            session.flush()
            return InvitationCreated(**self._invitation_out(invitation).model_dump(), token=token)

    def list_invitations(self, principal: Principal, class_id: str) -> list[InvitationOut]:
        with self._db.session() as session:
            self._own_class(session, principal, class_id)
            rows = session.scalars(
                select(Invitation)
                .where(Invitation.class_id == class_id)
                .order_by(Invitation.created_at.desc())
            ).all()
            return [self._invitation_out(i) for i in rows]

    def revoke_invitation(self, principal: Principal, class_id: str, invitation_id: str) -> None:
        with self._db.session() as session:
            self._own_class(session, principal, class_id)
            session.execute(
                delete(Invitation).where(
                    Invitation.id == invitation_id,
                    Invitation.class_id == class_id,
                    Invitation.accepted_at.is_(None),
                )
            )

    def preview_invitation(self, token: str) -> InvitationPreview:
        """Public: lets the sign-up page say which class the link joins."""
        with self._db.session() as session:
            invitation = session.scalar(
                select(Invitation).where(Invitation.token_digest == token_digest(token))
            )
            if invitation is None:
                raise NotFound("Unknown invitation.")
            return InvitationPreview(
                class_name=invitation.school_class.name,
                teacher_name=invitation.school_class.teacher.display_name,
                email=invitation.email,
                status=_invitation_status(invitation),  # type: ignore[arg-type]
            )

    def accept_invitation(self, principal: Principal, token: str) -> ClassOut:
        principal.require_role("student")
        with self._db.session() as session:
            invitation = self._usable_invitation(session, token)
            user = session.get(User, principal.subject_ref)
            if user is None or invitation.email != user.email:
                raise Forbidden("This invitation was sent to another email address.")
            self._join(session, invitation, user)
            return self._class_out(session, invitation.school_class)

    # --- the student's own invitations (no link needed) ------------------------------------------

    def my_invitations(self, principal: Principal) -> list[PendingInvitationOut]:
        """Pending invitations addressed to the student's email, for classes not joined yet."""
        principal.require_role("student")
        with self._db.session() as session:
            user = session.get(User, principal.subject_ref)
            if user is None:
                return []
            joined = select(ClassMember.class_id).where(ClassMember.student_id == user.id)
            rows = session.scalars(
                select(Invitation)
                .where(
                    Invitation.email == user.email,
                    Invitation.accepted_at.is_(None),
                    Invitation.expires_at > utc_now(),
                    Invitation.class_id.not_in(joined),
                )
                .order_by(Invitation.created_at.desc())
            ).all()
            seen: set[str] = set()  # one entry per class, the most recent invitation
            result = []
            for invitation in rows:
                if invitation.class_id in seen:
                    continue
                seen.add(invitation.class_id)
                result.append(
                    PendingInvitationOut(
                        id=invitation.id,
                        class_name=invitation.school_class.name,
                        teacher_name=invitation.school_class.teacher.display_name,
                        created_at=invitation.created_at,
                        expires_at=invitation.expires_at,
                    )
                )
            return result

    def accept_my_invitation(self, principal: Principal, invitation_id: str) -> ClassOut:
        principal.require_role("student")
        with self._db.session() as session:
            invitation, user = self._my_invitation(session, principal, invitation_id)
            self._join(session, invitation, user)
            return self._class_out(session, invitation.school_class)

    def decline_my_invitation(self, principal: Principal, invitation_id: str) -> None:
        """Declining removes the invitation: the teacher no longer sees it as pending."""
        principal.require_role("student")
        with self._db.session() as session:
            invitation, _ = self._my_invitation(session, principal, invitation_id)
            session.delete(invitation)

    @staticmethod
    def _my_invitation(
        session: Session, principal: Principal, invitation_id: str
    ) -> tuple[Invitation, User]:
        user = session.get(User, principal.subject_ref)
        invitation = session.get(Invitation, invitation_id)
        # Same answer for "missing" and "addressed to someone else".
        if user is None or invitation is None or invitation.email != user.email:
            raise NotFound("Unknown invitation.")
        status = _invitation_status(invitation)
        if status == "accepted":
            raise Conflict("This invitation has already been used.", code="invitation_used")
        if status == "expired":
            raise Conflict("This invitation has expired.", code="invitation_expired")
        return invitation, user

    def _usable_invitation(self, session: Session, token: str) -> Invitation:
        invitation = session.scalar(
            select(Invitation).where(Invitation.token_digest == token_digest(token))
        )
        if invitation is None:
            raise NotFound("Unknown invitation.")
        status = _invitation_status(invitation)
        if status == "accepted":
            raise Conflict("This invitation has already been used.", code="invitation_used")
        if status == "expired":
            raise Conflict("This invitation has expired.", code="invitation_expired")
        return invitation

    @staticmethod
    def _join(session: Session, invitation: Invitation, user: User) -> None:
        if session.get(ClassMember, (invitation.class_id, user.id)) is None:
            session.add(ClassMember(class_id=invitation.class_id, student_id=user.id))
        invitation.accepted_at = utc_now()
        invitation.accepted_by = user.id

    @staticmethod
    def _own_class(session: Session, principal: Principal, class_id: str) -> SchoolClass:
        principal.require_role("teacher")
        school_class = session.get(SchoolClass, class_id)
        # Same answer for "missing" and "someone else's": ids of other classes are not confirmed.
        if school_class is None or school_class.teacher_id != principal.subject_ref:
            raise NotFound("Unknown class.")
        return school_class

    @staticmethod
    def _class_out(session: Session, school_class: SchoolClass) -> ClassOut:
        count = session.scalar(select(func.count()).where(ClassMember.class_id == school_class.id))
        return ClassOut(
            id=school_class.id,
            name=school_class.name,
            teacher_name=school_class.teacher.display_name,
            student_count=count or 0,
            created_at=school_class.created_at,
        )

    @staticmethod
    def _invitation_out(invitation: Invitation) -> InvitationOut:
        return InvitationOut(
            id=invitation.id,
            email=invitation.email,
            status=_invitation_status(invitation),  # type: ignore[arg-type]
            created_at=invitation.created_at,
            expires_at=invitation.expires_at,
        )

    # --- conversation history ------------------------------------------------------------------

    def list_conversations(self, principal: Principal) -> list[ConversationSummary]:
        with self._db.session() as session:
            rows = session.scalars(
                select(Conversation)
                .where(Conversation.user_id == principal.subject_ref)
                .order_by(Conversation.updated_at.desc())
                .limit(MAX_CONVERSATIONS_LISTED)
            ).all()
        counts = count_messages(self._db, [c.id for c in rows])
        return [self._summary(c, counts.get(c.id, 0)) for c in rows]

    def get_conversation(self, principal: Principal, conversation_id: str) -> ConversationDetail:
        with self._db.session() as session:
            conversation = self._own_conversation(session, principal, conversation_id)
            messages = [
                MessageOut(
                    id=m.id,
                    kind=m.kind,  # type: ignore[arg-type]
                    user_text=m.user_text,
                    response=json.loads(m.response_json),
                    created_at=m.created_at,
                )
                for m in conversation.messages
            ]
            return ConversationDetail(
                **self._summary(conversation, len(messages)).model_dump(), messages=messages
            )

    def delete_conversation(self, principal: Principal, conversation_id: str) -> None:
        with self._db.session() as session:
            session.delete(self._own_conversation(session, principal, conversation_id))

    @staticmethod
    def _own_conversation(
        session: Session, principal: Principal, conversation_id: str
    ) -> Conversation:
        conversation = session.get(Conversation, conversation_id)
        if conversation is None or conversation.user_id != principal.subject_ref:
            raise NotFound("Unknown conversation.")
        return conversation

    @staticmethod
    def _summary(conversation: Conversation, message_count: int) -> ConversationSummary:
        return ConversationSummary(
            id=conversation.id,
            title=conversation.title,
            course_id=conversation.course_id,
            message_count=message_count,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
        )

    # --- account deletion ----------------------------------------------------------------------

    def delete_account(self, principal: Principal) -> None:
        """Removes the user and all their data held in this database.

        Sessions, classes, memberships, invitations and conversations go by foreign-key cascade;
        the learning stores are keyed by ``subject_ref`` (no foreign key, they predate accounts)
        and are deleted explicitly.
        """
        ref = principal.subject_ref
        with self._db.session() as session:
            session.execute(delete(LearningAttempt).where(LearningAttempt.subject_ref == ref))
            session.execute(delete(IssuedItem).where(IssuedItem.owner_ref == ref))
            session.execute(delete(StoredProfile).where(StoredProfile.subject_ref == ref))
            session.execute(delete(User).where(User.id == ref))
