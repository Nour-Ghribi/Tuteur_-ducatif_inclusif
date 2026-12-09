# Module GenAI + RAG : améliorations de décembre

Ces changements viennent de la branche `genai-rag` (Mariem), reportés sur `integration/main`
sans toucher aux adaptations déjà faites ici (langue, niveau scolaire, besoins, descriptions
d'images, chapitres). Détail des mesures : README de la branche `genai-rag`.

## Ce qui change dans le code

| Fichier | Changement |
| --- | --- |
| `src/tuteur/config.py`, `chunking.py` | Passages de **1 200 caractères**, chevauchement 225 (au lieu de 800 / 150). **Réindexer les cours** après la mise à jour. |
| `src/tuteur/rewrite.py`, `prompts/rewrite.v6.yaml` | **Reformulation** de la question par un petit LLM (`REWRITE_MODEL=openai/gpt-oss-20b`) avant la recherche. Jamais montrée à l'élève. |
| `src/tuteur/vectorstore.py` | Recherche avec plusieurs requêtes (question + reformulation, fusion RRF) et **reranker** local (`RERANK_MODEL`, cross-encoder multilingue ~470 Mo). |
| `src/tuteur/generation.py` | `Tutor.search(question, k, where)` : recherche avec reformulation, utilisée par `ask` et `quiz(topic=…)`. Signatures de `ask`, `quiz`, `remediate` inchangées. |
| `src/tuteur/prompts/answer.v6.yaml` | Prompt de réponse v6 = `answer.v4` (langue, niveau scolaire) + consignes de **réponse complète** : toute la liste demandée, pas d'affirmation « le cours ne mentionne rien d'autre », nuances « zéro ou un » gardées. |
| `src/tuteur/evaluation.py`, `cli.py` | `tuteur eval --reformulation`, `--reranker <modèle>`, `--decoupage` ; une réponse est re-jugée si sa référence change. |
| `eval/` | Jeu de test agrandi : **53 questions sur 7 cours** (+ 4 hors cours), 20 reformulées, 6 remédiations ; résultats de décembre. |
| `tests/tuteur/` | Tests de la partie GenAI + RAG remis en UTF-8 (les accents étaient corrompus, ex. `où` → `o├╣`) et chemins corrigés (`parents[2]` : les fichiers de cours n'étaient pas trouvés depuis `tests/tuteur/`). Même correction de chemin dans `test_adaptive_mvp.py`. |

## Résultats mesurés (branche genai-rag, 8–9 décembre)

| Mesure (7 cours) | Avant | Après |
| --- | --- | --- |
| Bon passage dans les 5 envoyés au LLM : référence (53) / élève (20) | 0.96 / 0.85 | **1.00 / 0.95** (reformulation + reranker) |
| Bon passage classé 1er : référence / élève | 0.72 / 0.60 | **0.87 / 0.65** |
| Fidélité au cours des réponses, standard / FALC (v5) | | 0.99 / 0.99 |
| Exactitude des réponses, standard / FALC (v5, références raccourcies) | | 0.95 / 0.96 |
| Questions hors cours refusées | | 100 % (4) |

Juge LLM vérifié à la main sur 15 réponses : 80 % d'accord sur la fidélité (le juge avait raison
dans les 3 désaccords), 64 % sur l'exactitude (juge plus strict).

## Points d'attention pour l'intégration

- **Latence** : le reranker ajoute environ 1,7 s par recherche sur CPU ; `RERANK_MODEL=` (vide) le
  désactive. Il est téléchargé au premier appel (le `warm-up` de `tuteur_backend.py` le charge
  au démarrage).
- **Couche agentique** : `tuteur_backend.py` appelle `tutor.store.search(...)`. Le reranker s'y
  applique déjà ; pour avoir aussi la reformulation, remplacer par
  `self._tutor.search(request.query, k=request.top_k, where={"doc_id": request.course_id})`
  (non modifié ici : code de la couche agentique).
- **Langue** : la reformulation produit une requête en français (les cours évalués sont en
  français) ; à revoir si des cours dans d'autres langues sont indexés.
- **Numéros de prompts** : sur cette branche, `--prompts 4` et `--prompts 5` donnent `answer.v4`
  (langue + niveau) ; sur `genai-rag`, ils donnaient `answer.v3`. Les résultats v1 à v5 de
  `eval/results/` ont été obtenus sur `genai-rag`. À partir de v6, les deux branches concordent.
- **Tests** : l'environnement de test force `QUERY_REWRITE=false` et `RERANK_MODEL=` (conftest),
  pour ne jamais appeler de LLM ni télécharger le reranker en CI.
- **Restant hors de cette branche** : 2 tests de `test_adaptive_mvp.py` demandent
  `models/linucb_demo_v1.json`, absent du dépôt (partie RL).
