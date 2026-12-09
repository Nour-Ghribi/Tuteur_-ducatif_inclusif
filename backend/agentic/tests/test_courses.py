"""Courses: teachers upload the corpus of a class, its students study from it, and the tutor
retrieves from it (plus the files a learner attaches to a conversation), through the HTTP API."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tutor_agentic.config import Settings
from tutor_agentic.courses import CourseService
from tutor_agentic.courses.extract import ExtractionError, extract_pages
from tutor_agentic.courses.structure import asked_section, in_section, outline
from tutor_agentic.courses.text import bm25_rank, is_generic_request, query_tokens, split_text
from tutor_agentic.db.database import Database
from tutor_agentic.dev_server import create_dev_app

from .fake_tutor import FakeLLM

PASSWORD = "correct horse battery staple"
API = "/api/v1"

PHOTOSYNTHESIS = (
    "La photosynthèse permet aux plantes de fabriquer leur matière organique.\n\n"
    "La chlorophylle capte la lumière du soleil dans les chloroplastes des feuilles.\n\n"
    "Les plantes absorbent le dioxyde de carbone et rejettent du dioxygène."
)


def make_pdf(pages: list[str]) -> bytes:
    """A small valid PDF whose pages carry ``pages`` as text (Helvetica, one line each)."""
    objects: list[bytes] = []
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    font = 3 + 2 * len(pages)
    for i, text in enumerate(pages):
        content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


def make_docx(paragraphs: list[str]) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return out.getvalue()


# --- extraction and search units -----------------------------------------------------------------


def test_text_is_extracted_from_pdf_docx_and_plain_text():
    pdf = extract_pages("cours.pdf", make_pdf(["Premiere page sur les cellules", "Deuxieme page"]))
    assert [(p.number, p.text) for p in pdf] == [
        (1, "Premiere page sur les cellules"),
        (2, "Deuxieme page"),
    ]
    docx = extract_pages("cours.docx", make_docx(["Titre", "La mitose divise la cellule."]))
    assert docx[0].text == "Titre\n\nLa mitose divise la cellule."
    assert extract_pages("notes.md", "# Résumé\n\nÉté".encode()).pop().text == "# Résumé\n\nÉté"
    assert extract_pages("ancien.txt", "café".encode("cp1252")).pop().text == "café"


@pytest.mark.parametrize(
    ("filename", "data", "code"),
    [
        ("virus.exe", b"MZ...", "unsupported_format"),
        ("faux.pdf", b"<html>pas un pdf</html>", "not_a_pdf"),
        ("faux.docx", b"%PDF-1.4", "not_a_docx"),
        ("binaire.txt", b"\x00\x01\x02", "not_a_text_file"),
        ("casse.docx", b"PK\x03\x04 truncated", "unreadable_file"),
    ],
)
def test_files_are_checked_against_their_type(filename, data, code):
    with pytest.raises(ExtractionError) as error:
        extract_pages(filename, data)
    assert error.value.code == code


def test_passages_and_ranking():
    long_text = "\n\n".join(f"Paragraphe {i}. " + "mot " * 60 for i in range(10))
    chunks = split_text(long_text, size=400, overlap=50)
    assert len(chunks) > 3 and all(len(c) <= 450 for c in chunks)
    scores = bm25_rank("Qu'est-ce que la CHLOROPHYLLE ?", PHOTOSYNTHESIS.split("\n\n"))
    assert scores.index(max(scores)) == 1  # accents and case folded, stop words ignored


# --- HTTP ------------------------------------------------------------------------------------------


@pytest.fixture
def make_app(tmp_path: Path) -> Callable[..., TestClient]:
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=f"sqlite:///{(tmp_path / 'tutor.sqlite3').as_posix()}",
        course_files_dir=tmp_path / "files",
        course_max_file_mb=1,
        attachment_max_file_mb=1,
    )
    app = create_dev_app(settings)

    def factory() -> TestClient:
        client = TestClient(app)
        client.headers.update({"X-Requested-With": "fetch"})
        return client

    factory.files_dir = tmp_path / "files"  # type: ignore[attr-defined]
    factory.settings = settings  # type: ignore[attr-defined]
    factory.courses = CourseService(Database(settings.database_url), settings)  # type: ignore[attr-defined]
    return factory


def register(client: TestClient, email: str, role: str = "student") -> dict:
    body = {"email": email, "password": PASSWORD, "display_name": email.split("@")[0], "role": role}
    response = client.post(f"{API}/auth/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def upload(client: TestClient, path: str, filename: str, data: bytes, **form):
    return client.post(f"{API}{path}", files={"file": (filename, data)}, data=form)


@pytest.fixture
def setup(make_app):
    """A teacher with a class and a course, a student in that class and one outside it."""
    teacher = make_app()
    register(teacher, "prof@example.org", "teacher")
    school_class = teacher.post(f"{API}/classes", json={"name": "5e A"}).json()
    course = teacher.post(
        f"{API}/classes/{school_class['id']}/courses",
        json={"title": "La photosynthèse", "description": "Chapitre 3"},
    ).json()

    student = make_app()
    register(student, "lea@example.org")
    teacher.post(
        f"{API}/classes/{school_class['id']}/invitations", json={"email": "lea@example.org"}
    )
    invitation = student.get(f"{API}/me/invitations").json()[0]
    student.post(f"{API}/me/invitations/{invitation['id']}/accept")

    outsider = make_app()
    register(outsider, "max@example.org")
    return teacher, student, outsider, school_class, course


def test_a_teacher_builds_a_course_from_documents(setup):
    teacher, _, _, _school_class, course = setup
    assert course["title"] == "La photosynthèse" and course["class_name"] == "5e A"

    txt = upload(
        teacher, f"/courses/{course['id']}/documents", "notes.txt", PHOTOSYNTHESIS.encode()
    )
    pdf = upload(
        teacher,
        f"/courses/{course['id']}/documents",
        "chap3.pdf",
        make_pdf(["Les stomates", "Le xyleme"]),
    )
    docx = upload(
        teacher, f"/courses/{course['id']}/documents", "fiche.docx", make_docx(["Le phloeme"])
    )
    assert [r.status_code for r in (txt, pdf, docx)] == [201, 201, 201]
    assert txt.json()["status"] == "ready" and txt.json()["chunk_count"] == 1
    assert pdf.json()["page_count"] == 2 and pdf.json()["chunk_count"] == 2

    detail = teacher.get(f"{API}/courses/{course['id']}").json()
    assert [d["filename"] for d in detail["documents"]] == ["notes.txt", "chap3.pdf", "fiche.docx"]
    assert teacher.get(f"{API}/courses").json()[0]["document_count"] == 3

    renamed = teacher.patch(f"{API}/courses/{course['id']}", json={"title": "Photosynthèse"})
    assert (
        renamed.json()["title"] == "Photosynthèse" and renamed.json()["description"] == "Chapitre 3"
    )


def test_uploads_are_validated(setup, make_app):
    teacher, _, _, _, course = setup
    path = f"/courses/{course['id']}/documents"
    unsupported = upload(teacher, path, "photo.exe", b"MZ")
    assert unsupported.status_code == 422
    assert unsupported.json()["error"]["code"] == "unsupported_format"
    assert upload(teacher, path, "faux.pdf", b"hello").json()["error"]["code"] == "not_a_pdf"
    too_big = upload(teacher, path, "gros.txt", b"a" * (1024 * 1024 + 1))
    assert too_big.status_code == 413 and too_big.json()["error"]["code"] == "file_too_large"
    scanned = upload(teacher, path, "scan.pdf", make_pdf([""]))
    assert scanned.json()["status"] == "empty" and scanned.json()["error_code"] == "no_text"
    # the stored name cannot escape the file store
    sneaky = upload(teacher, path, "../../etc/passwd.txt", b"root")
    assert sneaky.json()["filename"] == "passwd.txt"
    assert not any(p.name == "passwd.txt" for p in make_app.files_dir.iterdir())


def test_students_of_the_class_read_its_courses_and_no_one_else(setup):
    teacher, student, outsider, _, course = setup
    document = upload(
        teacher, f"/courses/{course['id']}/documents", "notes.txt", PHOTOSYNTHESIS.encode()
    ).json()

    assert [c["title"] for c in student.get(f"{API}/courses").json()] == ["La photosynthèse"]
    assert student.get(f"{API}/courses/{course['id']}").status_code == 200
    file = student.get(f"{API}/documents/{document['id']}/file")
    assert file.status_code == 200 and file.content == PHOTOSYNTHESIS.encode()
    assert file.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in file.headers["content-disposition"]

    assert outsider.get(f"{API}/courses").json() == []
    for path in (f"/courses/{course['id']}", f"/documents/{document['id']}/file"):
        assert outsider.get(f"{API}{path}").status_code == 404
    # students cannot change a course
    assert student.patch(f"{API}/courses/{course['id']}", json={"title": "x"}).status_code == 403
    assert upload(student, f"/courses/{course['id']}/documents", "x.txt", b"x").status_code == 403
    # a student account cannot create courses either
    assert (
        outsider.post(f"{API}/classes/{setup[3]['id']}/courses", json={"title": "x"}).status_code
        == 403
    )


def _sources(response) -> set[str]:
    body = response.json()
    return {s["doc_id"] for s in body["ui"]["meta"]["sources"]}


def test_the_tutor_answers_from_the_course_of_the_class(setup):
    teacher, student, outsider, _, course = setup
    notes = upload(
        teacher, f"/courses/{course['id']}/documents", "notes.txt", PHOTOSYNTHESIS.encode()
    ).json()
    other = upload(
        teacher,
        f"/courses/{course['id']}/documents",
        "volcans.txt",
        b"Les volcans rejettent de la lave et des cendres.",
    ).json()

    answer = student.post(
        f"{API}/tutor/experiences",
        json={"message": "Explique-moi la chlorophylle", "course_id": course["id"]},
    )
    assert answer.status_code == 200, answer.text
    assert notes["id"] in _sources(answer)
    assert answer.json()["ui"]["meta"]["grounding"] != "not_applicable"
    assert json.dumps(answer.json()).count(other["id"]) <= json.dumps(answer.json()).count(
        notes["id"]
    )

    # a student of another class cannot use the course, even by guessing its id
    refused = outsider.post(
        f"{API}/tutor/experiences", json={"message": "Explique", "course_id": course["id"]}
    )
    assert refused.status_code == 404


def test_a_format_alone_works_on_the_file_attached_to_the_conversation(setup):
    """"Vidéo explicative" with no question: the attached file, not the class course."""
    from tutor_agentic.courses.text import is_generic_request

    assert is_generic_request("Vidéo explicative") and is_generic_request("Image résumée")

    teacher, student, _, _, course = setup
    upload(teacher, f"/courses/{course['id']}/documents", "notes.txt", PHOTOSYNTHESIS.encode())
    attached = upload(
        student,
        "/attachments",
        "genetique.txt",
        "La cellule-œuf rétablit la diploïdie avec 2n = 46 chromosomes. "
        "La nidation a lieu au septième jour dans l'endomètre.".encode(),
        course_id=course["id"],
    ).json()

    for message in ("Vidéo explicative", "Fais une carte mentale"):
        answer = student.post(
            f"{API}/tutor/experiences",
            json={
                "message": message,
                "course_id": course["id"],
                "conversation_id": attached["conversation_id"],
            },
        )
        assert answer.status_code == 200, answer.text
        assert _sources(answer) == {attached["document"]["id"]}, message


def test_files_a_student_attaches_are_used_for_that_conversation_only(setup):
    _, student, outsider, _, course = setup
    attached = upload(
        student,
        "/attachments",
        "mes_notes.txt",
        b"Le cycle de Calvin fixe le carbone.",
        course_id=course["id"],
    )
    assert attached.status_code == 201, attached.text
    conversation_id = attached.json()["conversation_id"]
    document_id = attached.json()["document"]["id"]

    answer = student.post(
        f"{API}/tutor/experiences",
        json={
            "message": "Explique le cycle de Calvin",
            "course_id": course["id"],
            "conversation_id": conversation_id,
        },
    )
    assert answer.status_code == 200 and answer.json()["conversation_id"] == conversation_id
    assert document_id in _sources(answer)
    # the conversation took the first question as its title
    titles = [c["title"] for c in student.get(f"{API}/conversations").json()]
    assert titles == ["Explique le cycle de Calvin"]

    # attachments also work with the demo corpus (a course id the platform does not own)
    demo = upload(
        student,
        "/attachments",
        "demo.txt",
        b"La mitochondrie produit de l'energie.",
        course_id="demo-bio-101",
    ).json()
    demo_answer = student.post(
        f"{API}/tutor/experiences",
        json={
            "message": "Explique la mitochondrie",
            "course_id": "demo-bio-101",
            "conversation_id": demo["conversation_id"],
        },
    )
    assert demo["document"]["id"] in _sources(demo_answer)

    # private: nobody else lists, downloads or deletes them, or uses the conversation
    assert outsider.get(f"{API}/conversations/{conversation_id}/attachments").status_code == 404
    assert outsider.get(f"{API}/documents/{document_id}/file").status_code == 404
    assert (
        outsider.delete(
            f"{API}/conversations/{conversation_id}/attachments/{document_id}"
        ).status_code
        == 404
    )
    assert (
        upload(
            outsider,
            "/attachments",
            "x.txt",
            b"x",
            course_id=course["id"],
            conversation_id=conversation_id,
        ).status_code
        == 404
    )
    assert [
        d["id"] for d in student.get(f"{API}/conversations/{conversation_id}/attachments").json()
    ] == [document_id]
    assert (
        student.delete(
            f"{API}/conversations/{conversation_id}/attachments/{document_id}"
        ).status_code
        == 204
    )


def test_deleting_removes_the_stored_files(setup, make_app):
    teacher, student, _, school_class, course = setup
    document = upload(
        teacher, f"/courses/{course['id']}/documents", "notes.txt", PHOTOSYNTHESIS.encode()
    ).json()
    files = make_app.files_dir
    assert (files / document["id"]).is_file()
    assert (
        teacher.delete(f"{API}/courses/{course['id']}/documents/{document['id']}").status_code
        == 204
    )
    assert not (files / document["id"]).exists()

    again = upload(
        teacher, f"/courses/{course['id']}/documents", "notes.txt", PHOTOSYNTHESIS.encode()
    ).json()
    assert teacher.delete(f"{API}/courses/{course['id']}").status_code == 204
    assert not (files / again["id"]).exists()
    assert student.get(f"{API}/courses").json() == []

    # deleting a class drops its courses; files left behind are purged at the next start
    second = teacher.post(
        f"{API}/classes/{school_class['id']}/courses", json={"title": "Autre"}
    ).json()
    kept = upload(teacher, f"/courses/{second['id']}/documents", "a.txt", b"texte").json()
    assert teacher.delete(f"{API}/classes/{school_class['id']}").status_code == 204
    assert (files / kept["id"]).is_file()
    from tutor_agentic.courses import CourseService
    from tutor_agentic.db import Database

    settings = make_app.settings
    service = CourseService(Database(settings.database_url), settings)
    assert service.purge_orphan_files() == 1
    assert not (files / kept["id"]).exists()


# --- requests without a subject, and generation from the course passages only --------------


def test_format_words_are_not_searched_for():
    assert query_tokens("Fais-moi une carte mentale") == []
    assert is_generic_request("Donne-moi un quiz s'il te plaît")
    assert query_tokens("Une carte mentale sur la méiose") == ["meiose"]
    # "carte" asked as a format must not rank the passage about genetic maps first
    scores = bm25_rank("Fais une carte mentale", ["La carte génétique de Morgan.", "La méiose."])
    assert scores == [0.0, 0.0]


def _blocks(body) -> list[dict]:
    found: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if "type" in node:
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(body["ui"]["blocks"])
    return found


def test_a_request_without_a_subject_is_about_the_chosen_course(setup):
    teacher, student, _, _, course = setup
    upload(teacher, f"/courses/{course['id']}/documents", "notes.txt", PHOTOSYNTHESIS.encode())

    answer = student.post(
        f"{API}/tutor/experiences",
        json={
            "message": "Fais une carte mentale",
            "course_id": course["id"],
            "requested_format": "concept_map",
        },
    )
    assert answer.status_code == 200, answer.text
    text = json.dumps(_blocks(answer.json()), ensure_ascii=False)
    assert "La photosynthèse" in text  # the course title is the subject
    assert "Fais une carte mentale" not in text


class _PassageLLM(FakeLLM):
    """Records what the module sends to the model; answers citing page 2."""

    def chat(self, system: str, user: str) -> str:
        self.calls.append((system, user, "chat"))
        return "La chlorophylle capte la lumière [p. 2]. Le stroma est cité [p. 0]."


async def test_the_module_writes_from_the_course_passages_only(adapter_kwargs):
    from tutor_agentic.integrations.contracts import (
        ContextPassage,
        GenerationPreferences,
        GenerationRequest,
    )
    from tutor_agentic.integrations.tuteur_backend import PassageStore, TuteurGenerationAdapter
    from tutor_agentic.schemas.content import GenerationTask

    pytest.importorskip("tuteur.generation")
    from tuteur.generation import Tutor

    llm = _PassageLLM()
    # the shared Tutor has no store of its own (no chromadb): only the request's passages exist
    adapter = TuteurGenerationAdapter(Tutor(store=PassageStore([]), llm=llm), **adapter_kwargs)
    request = GenerationRequest(
        task=GenerationTask.EXPLANATION,
        topic="La photosynthèse",
        learner_request="Explique la chlorophylle",
        context=[
            ContextPassage(passage_id="p1", page=2, text="La chlorophylle capte la lumière."),
            ContextPassage(passage_id="p2", page=None, text="Notes de l'élève : le stroma."),
        ],
        preferences=GenerationPreferences(),
    )
    response = await adapter.generate(request)

    _, prompt, _ = llm.calls[0]
    assert "La chlorophylle capte la lumière." in prompt and "le stroma" in prompt
    assert response.pages_used == [2]
    text = json.dumps(response.content.model_dump(), ensure_ascii=False)
    assert "[p. 2]" in text and "[p. 0]" not in text  # pageless files show no fake page
    assert response.model_id == "fake-llm"


# --- textbooks: chapters, front matter, and requests that continue the conversation ---------

# One page per section, as in a printed textbook (plain ASCII: the test PDF uses a base font).
TEXTBOOK = [
    "SCIENCES DE LA VIE ET DE LA TERRE. Manuel de 4e annee, Centre National Pedagogique.",
    "Tous droits reserves. Remerciements aux evaluateurs et aux inspecteurs du programme.",
    "PREFACE. Ce manuel est concu comme un outil d'apprentissage destine a l'eleve.",
    "Theme 1 REPRODUCTION HUMAINE. Chapitre 1 La fonction reproductrice chez l'homme.",
    "Le testicule produit les spermatozoides dans les tubes seminiferes par la spermatogenese.",
    "La testosterone, secretee par les cellules de Leydig, entretient les caracteres sexuels.",
    "Theme 1 Chapitre 2 La fonction reproductrice chez la femme et le cycle ovarien.",
    "L'ovaire libere un ovocyte a chaque cycle ; les follicules secretent les oestrogenes.",
    "Comme on l'a vu au Chapitre 1, les hormones controlent les gonades.",
    "Theme 2 GENETIQUE. Chapitre 1 Le brassage de l'information genetique.",
    "Le crossing-over pendant la meiose separe des genes lies et produit des recombines.",
]


def test_the_outline_of_a_textbook_is_read_from_its_headings():
    places = outline(TEXTBOOK)
    assert [p.front for p in places[:4]] == [True, True, True, False]
    assert [(p.theme, p.chapter) for p in places[3:]] == [
        (1, 1),
        (1, 1),
        (1, 1),
        (1, 2),
        (1, 2),
        (1, 2),  # "as seen in Chapitre 1" does not go back to chapter 1
        (2, 1),
        (2, 1),
    ]
    assert asked_section("juste le premier chapitre stp") == (None, 1)
    assert asked_section("quiz sur le chap. 2") == (None, 2)
    assert asked_section("flashcards du thème 2, chapitre 1") == (2, 1)
    assert asked_section("Fais un quiz") == (None, None)
    # "the first chapter" of a textbook is chapter 1 of its first theme
    assert in_section(places, None, 1) == [3, 4, 5]
    assert in_section(places, 2, 1) == [9, 10]


def _textbook_course(teacher, course):
    upload(teacher, f"/courses/{course['id']}/documents", "manuel.pdf", make_pdf(TEXTBOOK))


def _texts(passages) -> str:
    return " ".join(p.text for p in passages)


def test_a_chapter_is_searched_alone_and_the_cover_never(setup, make_app):
    teacher, _, _, _, course = setup
    _textbook_course(teacher, course)
    service = make_app.courses

    chapter = service.search(
        "Fais un quiz sur le premier chapitre",
        course_id=course["id"],
        conversation_id=None,
        top_k=5,
    )
    assert "testicule" in _texts(chapter) and "ovaire" not in _texts(chapter)
    assert "PREFACE" not in _texts(chapter)

    overview = service.search(
        "La photosynthèse", course_id=course["id"], conversation_id=None, top_k=20
    )  # only the course title: an overview of the lessons
    assert "Tous droits" not in _texts(overview) and "PREFACE" not in _texts(overview)
    assert "crossing-over" in _texts(overview)


def test_a_request_without_subject_continues_the_conversation(setup, make_app):
    teacher, student, _, _, course = setup
    _textbook_course(teacher, course)
    first = student.post(
        f"{API}/tutor/experiences",
        json={"message": "Explique le premier chapitre du thème 2", "course_id": course["id"]},
    ).json()
    service = make_app.courses
    assert service.previous_subject(first["conversation_id"]) == (
        "Explique le premier chapitre du thème 2"
    )

    quiz = student.post(
        f"{API}/tutor/experiences",
        json={
            "message": "Quiz",
            "requested_format": "quiz",
            "course_id": course["id"],
            "conversation_id": first["conversation_id"],
        },
    )
    assert quiz.status_code == 200, quiz.text
    text = json.dumps(quiz.json()["ui"], ensure_ascii=False)
    assert "crossing-over" in text or "meiose" in text
    assert "testicule" not in text


# --- the GenAI module's vector search for platform courses ----------------------------------


class _Hit:
    def __init__(self, doc_id: str, page: int, text: str) -> None:
        self.id, self.text, self.score = f"{doc_id}-p{page}-c0", text, 0.9
        self.metadata = {"doc_id": doc_id, "page": page}


class _VectorTutor:
    """Stands for the module's Tutor with a real vector store (``store.collection`` exists)."""

    def __init__(self, fail: bool = False) -> None:
        self.store = type("Store", (), {"collection": object()})()
        self.fail = fail
        self.searches: list[tuple[str, dict]] = []

    def search(self, question: str, k: int | None = None, where: dict | None = None):
        if self.fail:
            raise RuntimeError("index unavailable")
        self.searches.append((question, where))
        return [_Hit("doc-indexed", 2, "La chlorophylle capte la lumière."),
                _Hit("doc-txt", 0, "Notes sans pages.")]


class _Inner:
    def __init__(self, tutor) -> None:
        self.tutor = tutor


@pytest.fixture
def synced(monkeypatch):
    pytest.importorskip("tuteur.course_index")
    import tuteur.course_index

    calls: list[tuple[str, dict]] = []

    def fake_sync(store, course_id, documents):
        calls.append((course_id, {d: (name, read()) for d, (name, read) in documents.items()}))
        return {}

    monkeypatch.setattr(tuteur.course_index, "sync_course", fake_sync)
    return calls


async def test_subject_questions_use_the_module_vector_search(setup, make_app, synced):
    from tutor_agentic.courses import CourseRetrievalAdapter
    from tutor_agentic.integrations.contracts import RetrievalRequest

    teacher, _, _, _, course = setup
    notes = upload(
        teacher, f"/courses/{course['id']}/documents", "notes.txt", PHOTOSYNTHESIS.encode()
    ).json()
    tutor = _VectorTutor()
    adapter = CourseRetrievalAdapter(_Inner(tutor), make_app.courses)

    response = await adapter.retrieve(
        RetrievalRequest(query="Que capte la chlorophylle ?", course_id=course["id"], top_k=5)
    )
    assert response.index_version == "platform-courses-tuteur-v1"
    assert tutor.searches == [("Que capte la chlorophylle ?", {"course_id": course["id"]})]
    # the course's files were handed to the module's index, with their text
    (course_id, documents), = synced
    assert course_id == course["id"] and documents[notes["id"]][0] == "notes.txt"
    assert "chlorophylle" in documents[notes["id"]][1][0][1]
    assert [c.source.page for c in response.chunks] == [2, None]  # page 0 = no page


async def test_chapters_overviews_and_failures_keep_the_platform_search(setup, make_app, synced):
    from tutor_agentic.courses import CourseRetrievalAdapter
    from tutor_agentic.integrations.contracts import RetrievalRequest

    teacher, _, _, _, course = setup
    _textbook_course(teacher, course)
    tutor = _VectorTutor()
    adapter = CourseRetrievalAdapter(_Inner(tutor), make_app.courses)

    for query in ("Fais un quiz sur le premier chapitre", "La photosynthèse"):  # part / title only
        response = await adapter.retrieve(
            RetrievalRequest(query=query, course_id=course["id"], top_k=5)
        )
        assert response.index_version == "platform-courses-bm25-v1"
    assert tutor.searches == []

    broken = CourseRetrievalAdapter(_Inner(_VectorTutor(fail=True)), make_app.courses)
    response = await broken.retrieve(
        RetrievalRequest(query="Que produit le testicule ?", course_id=course["id"], top_k=5)
    )
    assert response.index_version == "platform-courses-bm25-v1"
    assert "testicule" in " ".join(c.text for c in response.chunks)
