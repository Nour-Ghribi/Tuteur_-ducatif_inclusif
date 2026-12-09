"""Index des cours déposés dans l'application (enseignants), pour la recherche du module.

L'application garde ses fichiers et leur texte ; ce module en fait des passages (même découpage
que `tuteur ingest` : CHUNK_SIZE / CHUNK_OVERLAP), les vectorise et les range dans la même base,
avec le `course_id` dans les métadonnées. La recherche d'un cours se fait alors avec
`Tutor.search(question, where={"course_id": ...})` : hybride, reformulation et reranker compris.

`sync_course` aligne l'index sur la liste des documents du cours : il indexe ceux qui manquent et
retire ceux que l'enseignant a supprimés. On l'appelle avant de chercher ; un document déjà
indexé ne coûte qu'une lecture des métadonnées.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from tuteur.chunking import chunk_document
from tuteur.ingestion import Document, Page

# (numéro de page ou None pour un format sans pages, texte)
PageText = tuple[int | None, str]


def _pages(pages: Iterable[PageText]) -> list[Page]:
    """Les formats sans pages (Word, texte) deviennent une seule page 0 : ChromaDB n'accepte pas
    de numéro vide, et la page 0 n'est jamais citée (« [p. 0] » est retiré par l'application)."""
    numbered, unnumbered = [], []
    for number, text in pages:
        (unnumbered if number is None else numbered).append((number, text))
    out = [Page(number=n, text=t) for n, t in numbered]
    if unnumbered:
        out.insert(0, Page(number=0, text="\n\n".join(t for _, t in unnumbered)))
    return out


def index_document(store, doc_id: str, source: str, pages: Iterable[PageText], *, course_id: str) -> int:
    """(Ré)indexe un document du cours ; renvoie le nombre de passages."""
    settings = store.settings
    doc = Document(doc_id=doc_id, source=source, pages=_pages(pages))
    chunks = chunk_document(
        doc, settings.chunk_size, settings.chunk_overlap, include_image_descriptions=False
    )
    for chunk in chunks:
        chunk.metadata["course_id"] = course_id
    store.delete_document(doc_id)  # ré-indexation propre si le découpage a changé
    return store.add(chunks) if chunks else 0


def indexed_documents(store, course_id: str) -> set[str]:
    metas = store.collection.get(where={"course_id": course_id}, include=["metadatas"])["metadatas"]
    return {m["doc_id"] for m in metas}


def sync_course(
    store,
    course_id: str,
    documents: Mapping[str, tuple[str, Callable[[], Iterable[PageText]]]],
) -> dict[str, int]:
    """`documents` : doc_id -> (nom du fichier, fonction qui renvoie ses pages).
    Les pages ne sont lues que pour les documents à indexer."""
    present = indexed_documents(store, course_id)
    for doc_id in present - set(documents):
        store.delete_document(doc_id)
    added = {}
    for doc_id in sorted(set(documents) - present):
        source, read_pages = documents[doc_id]
        added[doc_id] = index_document(store, doc_id, source, read_pages(), course_id=course_id)
    return added
