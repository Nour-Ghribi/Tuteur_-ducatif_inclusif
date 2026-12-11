"""Cours déposés dans l'application : indexation par le module et recherche limitée au cours."""

import uuid

import chromadb
import pytest

from tuteur.config import Settings
from tuteur.course_index import index_document, indexed_documents, sync_course
from tuteur.generation import Tutor
from tuteur.llm import LLM
from tuteur.vectorstore import VectorStore

pytestmark = pytest.mark.real_models

BIOLOGIE = [
    (1, "La photosynthèse permet aux plantes de fabriquer leur matière organique."),
    (2, "La chlorophylle capte la lumière du soleil dans les chloroplastes des feuilles."),
]
WEB = [(1, "Un document WSDL décrit les opérations d'un service web et leurs messages.")]


@pytest.fixture
def store():
    settings = Settings(collection=f"test-{uuid.uuid4().hex[:8]}", chunk_size=300, chunk_overlap=50,
                        query_rewrite=False, rerank_model="")
    return VectorStore(settings, client=chromadb.EphemeralClient())


def _reader(pages):
    calls = []

    def read():
        calls.append(1)
        return pages

    read.calls = calls
    return read


def test_sync_indexes_new_documents_once_and_drops_removed_ones(store):
    bio, web = _reader(BIOLOGIE), _reader(WEB)
    added = sync_course(store, "cours-a", {"doc-bio": ("bio.pdf", bio), "doc-web": ("web.pdf", web)})
    assert added == {"doc-bio": 2, "doc-web": 1}
    assert indexed_documents(store, "cours-a") == {"doc-bio", "doc-web"}

    # déjà indexés : les fichiers ne sont pas relus
    assert sync_course(store, "cours-a", {"doc-bio": ("bio.pdf", bio), "doc-web": ("web.pdf", web)}) == {}
    assert len(bio.calls) == len(web.calls) == 1

    # l'enseignant a retiré un document
    sync_course(store, "cours-a", {"doc-bio": ("bio.pdf", bio)})
    assert indexed_documents(store, "cours-a") == {"doc-bio"}


def test_search_stays_inside_the_course(store):
    index_document(store, "doc-bio", "bio.pdf", BIOLOGIE, course_id="cours-a")
    index_document(store, "doc-web", "web.pdf", WEB, course_id="cours-b")
    tutor = Tutor(store=store, llm=LLM.__new__(LLM))  # pas d'appel au LLM ici
    hits = tutor.search("Que capte la chlorophylle ?", k=3, where={"course_id": "cours-a"})
    assert hits and {h.metadata["doc_id"] for h in hits} == {"doc-bio"}
    assert hits[0].metadata["page"] == 2
    assert all(h.metadata["course_id"] == "cours-a" for h in hits)


def test_formats_without_pages_become_page_zero(store):
    count = index_document(store, "doc-txt", "notes.txt", [(None, "Le stroma"), (None, "Le thylakoïde")],
                           course_id="cours-a")
    assert count == 1
    hit = store.search("stroma", k=1, where={"course_id": "cours-a"})[0]
    assert hit.metadata["page"] == 0 and "thylakoïde" in hit.text
