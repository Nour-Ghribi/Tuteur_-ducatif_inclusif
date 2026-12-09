"""Reformulation de la question avant la recherche (query rewriting).

Une question d'élève (« le truc vert qui attrape le soleil ») partage peu de mots avec le cours
(« chlorophylle ») : BM25 ne trouve rien et les embeddings hésitent. Le LLM réécrit la question
avec le vocabulaire technique probable, puis on cherche avec les deux versions et on fusionne
les classements (RRF). La reformulation ne sert qu'à chercher : elle n'est jamais montrée à
l'élève, et la réponse reste construite uniquement à partir des passages trouvés.
"""

from tuteur.llm import LLM
from tuteur.prompts import load_prompt

MAX_CHARS = 300


def rewrite_available() -> bool:
    """La reformulation n'existe qu'à partir du snapshot v6 : rejouer v1 à v5 cherche sans elle."""
    try:
        load_prompt("rewrite")
    except ValueError:
        return False
    return True


def rewrite_query(llm: LLM, question: str) -> str:
    prompt = load_prompt("rewrite")
    system, user = prompt.render("standard", question=question)
    text = " ".join(llm.chat(system, user).split())  # une seule ligne, espaces normalisés
    return text[:MAX_CHARS]
