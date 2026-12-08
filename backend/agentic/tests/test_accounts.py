"""Accounts, sessions, classes, invitations and conversation memory, through the HTTP API.

Every test runs the real application wiring (``create_dev_app``) on a fresh SQLite file, with the
mock tutor services: no network, no model.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tutor_agentic.config import Settings
from tutor_agentic.db import Database
from tutor_agentic.db.models import AuthSession, User
from tutor_agentic.dev_server import create_dev_app
from tutor_agentic.http_auth import SESSION_COOKIE

PASSWORD = "correct horse battery staple"
CSRF = {"X-Requested-With": "fetch"}


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'tutor.sqlite3').as_posix()}"


@pytest.fixture
def make_app(db_url: str) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        settings = Settings(_env_file=None, environment="test", database_url=db_url)
        client = TestClient(create_dev_app(settings))
        client.headers.update(CSRF)
        return client

    return factory


@pytest.fixture
def client(make_app) -> TestClient:
    return make_app()


def register(
    client: TestClient,
    email: str,
    role: str = "student",
    name: str = "Test",
    invitation_token: str | None = None,
):
    body = {"email": email, "password": PASSWORD, "display_name": name, "role": role}
    if invitation_token:
        body["invitation_token"] = invitation_token
    return client.post("/api/v1/auth/register", json=body)


def ask(client: TestClient, conversation_id: str | None = None, message: str = "Explique"):
    body = {"message": message, "course_id": "demo-bio-101", "topic": "photosynthèse"}
    if conversation_id:
        body["conversation_id"] = conversation_id
    return client.post("/api/v1/tutor/experiences", json=body)


# --- sign-up, login, sessions --------------------------------------------------------------------


def test_register_opens_an_httponly_session_and_never_stores_the_password(client, db_url):
    response = register(client, "Alice@Example.org", name="Alice")
    assert response.status_code == 201
    assert response.json()["email"] == "alice@example.org"  # normalised
    cookie = response.headers["set-cookie"]
    assert f"{SESSION_COOKIE}=" in cookie
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower()

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.json()["display_name"] == "Alice"

    db = Database(db_url)
    with db.session() as session:
        user = session.scalar(select(User))
        stored = session.scalar(select(AuthSession))
    assert PASSWORD not in user.password_hash and user.password_hash.startswith("scrypt$")
    token = client.cookies[SESSION_COOKIE]
    assert stored.token_digest != token  # only the digest is stored


def test_the_same_email_cannot_register_twice(client):
    assert register(client, "bob@example.org").status_code == 201
    again = register(client, "BOB@example.org")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "email_taken"


def test_short_passwords_are_refused(client):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "c@example.org",
            "password": "short",
            "display_name": "C",
            "role": "student",
        },
    )
    assert response.status_code == 422


def test_login_failure_does_not_reveal_whether_the_email_exists(client):
    register(client, "dana@example.org")
    client.cookies.clear()
    wrong_password = client.post(
        "/api/v1/auth/login", json={"email": "dana@example.org", "password": "nope-nope-nope"}
    )
    unknown_email = client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.org", "password": "nope-nope-nope"}
    )
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json()["error"]["message"] == unknown_email.json()["error"]["message"]


def test_login_then_logout_ends_the_session(client):
    register(client, "erin@example.org")
    client.cookies.clear()
    assert client.get("/api/v1/auth/me").status_code == 401
    login = client.post(
        "/api/v1/auth/login", json={"email": "erin@example.org", "password": PASSWORD}
    )
    assert login.status_code == 200
    token = client.cookies[SESSION_COOKIE]
    assert client.get("/api/v1/auth/me").status_code == 200

    assert client.post("/api/v1/auth/logout").status_code == 204
    # the server-side session is gone: replaying the old cookie no longer works
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/api/v1/auth/me").status_code == 401


def test_repeated_failed_logins_are_throttled(client):
    register(client, "frank@example.org")
    client.cookies.clear()
    codes = [
        client.post(
            "/api/v1/auth/login", json={"email": "frank@example.org", "password": "wrong-password"}
        ).status_code
        for _ in range(11)
    ]
    assert codes[:10] == [401] * 10
    assert codes[10] == 429


def test_expired_sessions_are_refused(client, db_url):
    register(client, "gina@example.org")
    db = Database(db_url)
    with db.session() as session:
        auth = session.scalar(select(AuthSession))
        auth.expires_at = auth.created_at - timedelta(seconds=1)
    assert client.get("/api/v1/auth/me").status_code == 401


def test_cookie_authenticated_writes_need_the_csrf_header(client):
    register(client, "hugo@example.org", role="teacher")
    without_header = client.post(
        "/api/v1/classes", json={"name": "6e B"}, headers={"X-Requested-With": ""}
    )
    assert without_header.status_code == 403
    assert client.post("/api/v1/classes", json={"name": "6e B"}).status_code == 201


def test_sessions_survive_a_server_restart(make_app):
    first = make_app()
    register(first, "ines@example.org")
    cookie = first.cookies[SESSION_COOKIE]

    restarted = make_app()  # a new process on the same database
    restarted.cookies.set(SESSION_COOKIE, cookie)
    assert restarted.get("/api/v1/auth/me").json()["email"] == "ines@example.org"


# --- classes and invitations ---------------------------------------------------------------------


@pytest.fixture
def teacher_with_class(make_app):
    teacher = make_app()
    register(teacher, "prof@example.org", role="teacher", name="Mme Prof")
    school_class = teacher.post("/api/v1/classes", json={"name": "5e A"}).json()
    return teacher, school_class


def test_a_student_joins_a_class_by_signing_up_through_the_invitation(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    invitation = teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "Lea@Example.org"}
    ).json()
    assert invitation["status"] == "pending" and invitation["email"] == "lea@example.org"

    student = make_app()
    preview = student.get(f"/api/v1/invitations/{invitation['token']}").json()
    assert preview == {
        "class_name": "5e A",
        "teacher_name": "Mme Prof",
        "email": "lea@example.org",
        "status": "pending",
    }
    assert (
        register(student, "lea@example.org", invitation_token=invitation["token"]).status_code
        == 201
    )
    assert [c["name"] for c in student.get("/api/v1/classes").json()] == ["5e A"]

    students = teacher.get(f"/api/v1/classes/{school_class['id']}/students").json()
    assert [s["email"] for s in students] == ["lea@example.org"]
    statuses = [
        i["status"] for i in teacher.get(f"/api/v1/classes/{school_class['id']}/invitations").json()
    ]
    assert statuses == ["accepted"]


def test_an_existing_student_accepts_an_invitation(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    student = make_app()
    register(student, "max@example.org")
    token = teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "max@example.org"}
    ).json()["token"]
    accepted = student.post(f"/api/v1/invitations/{token}/accept")
    assert accepted.status_code == 200 and accepted.json()["student_count"] == 1
    # single use
    assert (
        student.post(f"/api/v1/invitations/{token}/accept").json()["error"]["code"]
        == "invitation_used"
    )


def test_an_invitation_only_works_for_the_invited_email(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    token = teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "nina@example.org"}
    ).json()["token"]
    intruder = make_app()
    assert register(intruder, "someone@example.org", invitation_token=token).status_code == 403
    assert register(intruder, "someone2@example.org").status_code == 201
    assert intruder.post(f"/api/v1/invitations/{token}/accept").status_code == 403


def test_teachers_only_see_their_own_classes(teacher_with_class, make_app):
    _, school_class = teacher_with_class
    other_teacher = make_app()
    register(other_teacher, "other@example.org", role="teacher")
    assert other_teacher.get("/api/v1/classes").json() == []
    for path in ("students", "invitations"):
        assert other_teacher.get(f"/api/v1/classes/{school_class['id']}/{path}").status_code == 404
    invite = other_teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "x@example.org"}
    )
    assert invite.status_code == 404


def _student_in(teacher: TestClient, make_app, class_id: str, email: str) -> tuple[TestClient, str]:
    token = teacher.post(f"/api/v1/classes/{class_id}/invitations", json={"email": email}).json()[
        "token"
    ]
    student = make_app()
    user = register(student, email, invitation_token=token).json()
    return student, user["id"]


def test_a_teacher_renames_a_class(teacher_with_class):
    teacher, school_class = teacher_with_class
    renamed = teacher.patch(f"/api/v1/classes/{school_class['id']}", json={"name": "  5e B  "})
    assert renamed.status_code == 200 and renamed.json()["name"] == "5e B"
    assert [c["name"] for c in teacher.get("/api/v1/classes").json()] == ["5e B"]
    assert (
        teacher.patch(f"/api/v1/classes/{school_class['id']}", json={"name": " "}).status_code
        == 422
    )


def test_deleting_a_class_keeps_the_student_accounts(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    student, _ = _student_in(teacher, make_app, school_class["id"], "lea@example.org")
    pending = teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "max@example.org"}
    ).json()["token"]

    assert teacher.delete(f"/api/v1/classes/{school_class['id']}").status_code == 204
    assert teacher.get("/api/v1/classes").json() == []
    assert teacher.get(f"/api/v1/classes/{school_class['id']}/students").status_code == 404
    # the student still has an account, but no class; the pending link no longer works
    assert student.get("/api/v1/auth/me").status_code == 200
    assert student.get("/api/v1/classes").json() == []
    assert student.get(f"/api/v1/invitations/{pending}").status_code == 404


def test_a_teacher_moves_a_student_to_another_of_their_classes(teacher_with_class, make_app):
    teacher, first = teacher_with_class
    second = teacher.post("/api/v1/classes", json={"name": "5e B"}).json()
    student, student_id = _student_in(teacher, make_app, first["id"], "lea@example.org")

    moved = teacher.post(
        f"/api/v1/classes/{first['id']}/students/{student_id}/move", json={"class_id": second["id"]}
    )
    assert moved.status_code == 204
    assert teacher.get(f"/api/v1/classes/{first['id']}/students").json() == []
    assert [s["id"] for s in teacher.get(f"/api/v1/classes/{second['id']}/students").json()] == [
        student_id
    ]
    assert [c["name"] for c in student.get("/api/v1/classes").json()] == ["5e B"]


def test_class_changes_are_limited_to_the_teachers_own_classes(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    _, student_id = _student_in(teacher, make_app, school_class["id"], "lea@example.org")
    other = make_app()
    register(other, "other@example.org", role="teacher")
    their_class = other.post("/api/v1/classes", json={"name": "Autre"}).json()
    class_path = f"/api/v1/classes/{school_class['id']}"

    assert other.patch(class_path, json={"name": "pris"}).status_code == 404
    assert other.delete(class_path).status_code == 404
    # neither out of someone else's class, nor into it
    assert (
        other.post(
            f"{class_path}/students/{student_id}/move", json={"class_id": their_class["id"]}
        ).status_code
        == 404
    )
    assert (
        teacher.post(
            f"{class_path}/students/{student_id}/move", json={"class_id": their_class["id"]}
        ).status_code
        == 404
    )
    assert teacher.get(f"{class_path}/students").json()[0]["id"] == student_id
    assert teacher.get("/api/v1/classes").json()[0]["name"] == "5e A"

    student = make_app()
    register(student, "eleve@example.org")
    assert student.patch(class_path, json={"name": "x"}).status_code in (403, 404)
    assert student.delete(class_path).status_code in (403, 404)


def test_a_signed_in_student_sees_and_accepts_an_invitation_without_the_link(
    teacher_with_class, make_app
):
    teacher, school_class = teacher_with_class
    student = make_app()
    register(student, "lea@example.org")
    assert student.get("/api/v1/me/invitations").json() == []
    teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "LEA@example.org"}
    )

    inbox = student.get("/api/v1/me/invitations").json()
    assert [(i["class_name"], i["teacher_name"]) for i in inbox] == [("5e A", "Mme Prof")]
    assert "token" not in inbox[0] and "email" not in inbox[0]

    joined = student.post(f"/api/v1/me/invitations/{inbox[0]['id']}/accept")
    assert joined.status_code == 200 and joined.json()["name"] == "5e A"
    assert student.get("/api/v1/me/invitations").json() == []
    assert [c["name"] for c in student.get("/api/v1/classes").json()] == ["5e A"]
    statuses = teacher.get(f"/api/v1/classes/{school_class['id']}/invitations").json()
    assert [i["status"] for i in statuses] == ["accepted"]


def test_a_student_declines_an_invitation(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    student = make_app()
    register(student, "lea@example.org")
    teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "lea@example.org"}
    )
    invitation_id = student.get("/api/v1/me/invitations").json()[0]["id"]
    assert student.delete(f"/api/v1/me/invitations/{invitation_id}").status_code == 204
    assert student.get("/api/v1/me/invitations").json() == []
    assert student.get("/api/v1/classes").json() == []
    assert teacher.get(f"/api/v1/classes/{school_class['id']}/invitations").json() == []


def test_only_the_invited_student_sees_or_uses_an_invitation(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "lea@example.org"}
    )
    lea = make_app()
    register(lea, "lea@example.org")
    invitation_id = lea.get("/api/v1/me/invitations").json()[0]["id"]

    other = make_app()
    register(other, "max@example.org")
    assert other.get("/api/v1/me/invitations").json() == []
    assert other.post(f"/api/v1/me/invitations/{invitation_id}/accept").status_code == 404
    assert other.delete(f"/api/v1/me/invitations/{invitation_id}").status_code == 404
    # teachers have no inbox
    assert teacher.get("/api/v1/me/invitations").status_code == 403
    assert lea.get("/api/v1/me/invitations").json()[0]["id"] == invitation_id


def test_students_cannot_create_classes_or_invite(client):
    register(client, "oscar@example.org")
    assert client.post("/api/v1/classes", json={"name": "hack"}).status_code == 403


def test_the_teacher_report_is_limited_to_the_teachers_own_classes(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    period = {"period_start": "2026-01-01", "period_end": "2026-01-31"}
    own = teacher.post("/api/v1/teacher/reports", json={"class_id": school_class["id"], **period})
    assert own.status_code == 200
    other = teacher.post("/api/v1/teacher/reports", json={"class_id": "someone-else", **period})
    assert other.status_code == 403


def test_a_teacher_cannot_read_a_report_on_a_student_outside_their_classes(
    teacher_with_class, make_app
):
    teacher, _ = teacher_with_class
    stranger = make_app()
    stranger_id = register(stranger, "paul@example.org").json()["id"]
    response = teacher.post(
        "/api/v1/parent/reports",
        json={"student_ref": stranger_id, "period_start": "2026-01-01", "period_end": "2026-01-31"},
    )
    assert response.status_code == 403


# --- conversation memory ---------------------------------------------------------------------------


def test_exchanges_are_saved_and_can_be_reopened(client):
    register(client, "quinn@example.org")
    first = ask(client, message="Explique la photosynthèse").json()
    conversation_id = first["conversation_id"]
    assert conversation_id
    second = ask(client, conversation_id, message="Fais-moi un quiz").json()
    assert second["conversation_id"] == conversation_id

    summaries = client.get("/api/v1/conversations").json()
    assert len(summaries) == 1
    assert summaries[0]["title"] == "Explique la photosynthèse"
    assert summaries[0]["message_count"] == 2

    detail = client.get(f"/api/v1/conversations/{conversation_id}").json()
    assert [m["user_text"] for m in detail["messages"]] == [
        "Explique la photosynthèse",
        "Fais-moi un quiz",
    ]
    assert detail["messages"][0]["response"]["ui"] == first["ui"]


def test_answers_are_saved_in_the_same_conversation_without_answer_keys(client):
    register(client, "rita@example.org")
    quiz = client.post(
        "/api/v1/tutor/experiences",
        json={
            "message": "Un quiz",
            "course_id": "demo-bio-101",
            "topic": "photosynthèse",
            "requested_format": "quiz",
        },
    ).json()
    conversation_id = quiz["conversation_id"]
    question = next(b for b in quiz["ui"]["blocks"] if b["type"] == "quiz")["questions"][0]
    answer = client.post(
        "/api/v1/tutor/answers",
        json={
            "question_id": question["question_id"],
            "answer": {"selected_option_id": question["options"][0]["option_id"]},
            "conversation_id": conversation_id,
        },
    )
    assert answer.status_code == 200 and answer.json()["conversation_id"] == conversation_id
    detail = client.get(f"/api/v1/conversations/{conversation_id}").json()
    assert [m["kind"] for m in detail["messages"]] == ["experience", "answer"]
    assert "correct_option_id" not in str(detail["messages"][0]["response"])


def test_conversations_are_private(client, make_app):
    register(client, "sam@example.org")
    conversation_id = ask(client).json()["conversation_id"]

    other = make_app()
    register(other, "tess@example.org")
    assert other.get("/api/v1/conversations").json() == []
    assert other.get(f"/api/v1/conversations/{conversation_id}").status_code == 404
    assert other.delete(f"/api/v1/conversations/{conversation_id}").status_code == 404
    # cannot write into someone else's conversation either
    assert ask(other, conversation_id).status_code == 404


def test_conversations_and_learning_history_survive_a_restart(make_app):
    first = make_app()
    register(first, "uma@example.org")
    conversation_id = ask(first).json()["conversation_id"]
    cookie = first.cookies[SESSION_COOKIE]

    restarted = make_app()
    restarted.cookies.set(SESSION_COOKIE, cookie)
    assert [c["id"] for c in restarted.get("/api/v1/conversations").json()] == [conversation_id]
    assert ask(restarted, conversation_id).json()["conversation_id"] == conversation_id


def test_a_conversation_can_be_deleted(client):
    register(client, "vic@example.org")
    conversation_id = ask(client).json()["conversation_id"]
    assert client.delete(f"/api/v1/conversations/{conversation_id}").status_code == 204
    assert client.get("/api/v1/conversations").json() == []


def test_deleting_the_account_removes_its_data(client, db_url):
    register(client, "wes@example.org")
    ask(client)
    assert client.delete("/api/v1/auth/me").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401
    db = Database(db_url)
    with db.session() as session:
        assert session.scalar(select(User)) is None


def test_a_teacher_only_reads_the_profiles_of_their_own_students(teacher_with_class, make_app):
    teacher, school_class = teacher_with_class
    profile = {
        "age_group": "middle",
        "school_level": "middle",
        "cognitive_need": "dyslexia",
        "vision_need": "none",
        "hearing_need": "none",
        "language_preference": "fr",
    }
    stranger = make_app()
    stranger_id = register(stranger, "yan@example.org").json()["id"]
    assert stranger.post("/api/v1/profile", json=profile).status_code == 201
    assert teacher.get(f"/api/v1/students/{stranger_id}/profile").status_code == 403

    token = teacher.post(
        f"/api/v1/classes/{school_class['id']}/invitations", json={"email": "yan@example.org"}
    ).json()["token"]
    assert stranger.post(f"/api/v1/invitations/{token}/accept").status_code == 200
    # the teacher's next request sees the new member
    assert teacher.get(f"/api/v1/students/{stranger_id}/profile").status_code == 200


def test_profiles_survive_a_restart(make_app):
    first = make_app()
    register(first, "zoe@example.org")
    first.post(
        "/api/v1/profile",
        json={"age_group": "high", "school_level": "high", "language_preference": "ar"},
    )
    restarted = make_app()
    restarted.cookies.set(SESSION_COOKIE, first.cookies[SESSION_COOKIE])
    assert restarted.get("/api/v1/profile").json()["language_preference"] == "ar"
