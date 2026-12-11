"""Tests de bout en bout du RAG (vrai modèle d'embedding, Chroma en mémoire, LLM simulé)."""

import json
import uuid
from pathlib import Path

import chromadb
import pytest

from tuteur.chunking import chunk_document
from tuteur.config import Settings
from tuteur.generation import Tutor
from tuteur.ingestion import load_document
from tuteur.llm import LLM
from tuteur.vectorstore import VectorStore

pytestmark = pytest.mark.real_models

COURS = Path(__file__).parents[2] / "data" / "raw" / "photosynthese.md"


@pytest.fixture(scope="module")
def store():
    # query_rewrite=False : les tests n'appellent jamais de vrai LLM, quel que soit le .env.
    settings = Settings(collection=f"test-{uuid.uuid4().hex[:8]}", chunk_size=300, chunk_overlap=50,
                        query_rewrite=False, rerank_model="")
    s = VectorStore(settings, client=chromadb.EphemeralClient())
    doc = load_document(COURS)
    s.add(chunk_document(doc, settings.chunk_size, settings.chunk_overlap))
    return s


@pytest.mark.parametrize(
    "question, expected",
    [
        ("Pourquoi les feuilles sont-elles vertes ?", "chlorophylle"),
        ("Par où le CO2 entre-t-il dans la feuille ?", "stomates"),
        ("Quelle est la différence avec la respiration ?", "respiration"),
        ("Qu'est-ce que la plante produit ?", "glucose"),
    ],
)
def test_retrieval_finds_relevant_passage(store, question, expected):
    top = store.search(question, k=2)
    assert any(expected in r.text.lower() for r in top), [r.text[:80] for r in top]


@pytest.mark.parametrize("mode", ["dense", "hybride"])
def test_both_search_modes_find_stomates(store, mode):
    top = store.search("Par où le CO2 entre-t-il dans la feuille ?", k=3, mode=mode)
    assert len(top) == 3 and any("stomates" in r.text for r in top)


def test_hybrid_index_follows_new_chunks(store):
    from tuteur.chunking import Chunk

    store.search("chlorophylle", mode="hybride")  # construit l'index BM25
    store.add([Chunk(id="extra-p1-c0", text="Le xylème transporte la sève brute.",
                     metadata={"doc_id": "extra", "source": "extra.md", "page": 1, "has_images": False})])
    assert store.search("xylème", k=1, mode="hybride")[0].id == "extra-p1-c0"
    store.delete_document("extra")


def test_reingest_is_idempotent(store):
    before = store.collection.count()
    store.add(chunk_document(load_document(COURS), 300, 50))
    assert store.collection.count() == before


class FakeLLM(LLM):
    """Remplace le LLM : renvoie un quiz valide et garde les prompts reçus."""

    def __init__(self):
        self.prompts = []

    def chat(self, system, user, json_mode=False):
        self.prompts.append((system, user))
        item = {"type": "vrai_faux", "question": "La chlorophylle est verte.", "choices": ["Vrai", "Faux"],
                    "answer": "Vrai", "explanation": "Elle réfléchit le vert.", "difficulty": "facile",
                    "competence": "chlorophylle", "source_pages": [1]}
        return json.dumps({"items": [item]})


def test_quiz_pipeline_with_fake_llm(store):
    llm = FakeLLM()
    quiz = Tutor(store=store, llm=llm).quiz(topic="chlorophylle", n=1, reading_level="simplifie")
    assert quiz.items[0].answer == "Vrai"
    system, user = llm.prompts[0]
    assert "FALC" in system  # la consigne d'accessibilité est bien injectée
    assert "chlorophylle" in user.lower()  # le contexte RAG est bien passé au LLM


class RewriteLLM(LLM):
    """Faux LLM de reformulation : renvoie des mots du cours et compte ses appels."""

    def __init__(self):
        self.model = "fake"
        self.calls = []

    def chat(self, system, user, json_mode=False):
        self.calls.append(user)
        return "  chlorophylle\n pigment vert  "


def test_search_fuses_extra_queries(store):
    fused = store.search("le truc vert dans les feuilles", k=3, extra_queries=["chlorophylle pigment"])
    assert len(fused) == 3
    assert any("chlorophylle" in r.text.lower() for r in fused)


def test_tutor_rewrites_only_when_enabled_and_once_per_question(store):
    llm = RewriteLLM()
    Tutor(store=store, llm=llm, rewriter=llm).search("le truc vert ?")
    assert llm.calls == []  # désactivé : aucun appel LLM pendant la recherche

    original = store.settings
    store.settings = original.model_copy(update={"query_rewrite": True})
    try:
        tutor = Tutor(store=store, llm=llm, rewriter=llm)
        tutor.search("le truc vert ?")
        tutor.search("le truc vert ?")
        assert len(llm.calls) == 1 and "le truc vert ?" in llm.calls[0]
        assert tutor._rewrites["le truc vert ?"] == "chlorophylle pigment vert"
    finally:
        store.settings = original


def test_rewrite_prompt_only_from_snapshot_6():
    from tuteur.prompts import load_prompt

    assert load_prompt("rewrite", 6).tag == "rewrite@v6"
    with pytest.raises(ValueError):
        load_prompt("rewrite", 5)  # les snapshots v1 à v5 cherchent sans reformulation


class BrokenLLM(LLM):
    def __init__(self):
        self.model = "broken"

    def chat(self, system, user, json_mode=False):
        raise RuntimeError("quota épuisé")


def test_search_still_works_when_rewriting_fails(store):
    original = store.settings
    store.settings = original.model_copy(update={"query_rewrite": True})
    try:
        tutor = Tutor(store=store, llm=BrokenLLM(), rewriter=BrokenLLM())
        assert len(tutor.search("Pourquoi les feuilles sont-elles vertes ?", k=3)) == 3
        assert tutor._rewrites == {}  # l'échec n'est pas mémorisé : on réessaiera à la prochaine question
    finally:
        store.settings = original


class FakeReranker:
    """Remplace le cross-encoder : préfère les passages qui parlent de respiration."""

    def predict(self, pairs):
        return [1.0 if "respiration" in text.lower() else 0.0 for _, text in pairs]


def test_rerank_reorders_candidates(store):
    original = store.settings
    store.settings = original.model_copy(update={"rerank_model": "fake"})
    store.__dict__["_reranker"] = FakeReranker()
    try:
        results = store.search("Qu'est-ce que la plante produit ?", k=2)
        assert len(results) == 2
        assert "respiration" in results[0].text.lower()  # remonté par le reranker
    finally:
        store.settings = original
        del store.__dict__["_reranker"]
