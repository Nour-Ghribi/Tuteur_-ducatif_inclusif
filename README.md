# Tuteur éducatif inclusif — module GenAI + RAG

Premier module du projet : transformer un cours (PDF, TXT, MD) en base RAG, puis générer
réponses, quiz et remédiations adaptés — avec un niveau de lecture **simplifié (FALC)** pour l'inclusion.

```
Cours (PDF/texte) ──► ingestion.py ──► chunking.py ──► vectorstore.py ──► generation.py ──► Quiz / Réponse / Remédiation
                      texte + images    passages       embeddings E5      prompts YAML        (JSON validé Pydantic)
                                        + n° de page   + ChromaDB         + LLM
```

| Fichier | Rôle |
|---|---|
| `src/tuteur/ingestion.py` | Extraction texte + images par page (PyMuPDF). Images → `data/images/` (pour le futur module Inclusion). |
| `src/tuteur/chunking.py` | Découpage par paragraphes/phrases avec chevauchement ; chaque chunk garde sa page. |
| `src/tuteur/vectorstore.py` | Embeddings `multilingual-e5-small` (bon en français, tourne sur CPU) + ChromaDB persistant. |
| `src/tuteur/llm.py` | Client unique pour **toute API compatible OpenAI** (Ollama, Groq, Gemini, OpenAI). Sortie JSON validée + 1 relance si invalide. Trace latence/tokens (→ MLflow plus tard). |
| `src/tuteur/prompts/*.yaml` | Prompts **versionnés** (`name@vN`) — exigence MLOps du sujet. |
| `src/tuteur/schemas.py` | Formats Quiz / QuizItem / Remédiation, avec règles (QCM = 4 choix, réponse ∈ choix…). |
| `src/tuteur/generation.py` | `Tutor.ask()`, `Tutor.quiz()`, `Tutor.remediate()`. |
| `src/tuteur/cli.py` | Commande `tuteur`. |
| `src/tuteur/rewrite.py` | Reformulation de la question par un petit LLM avant la recherche (prompt `rewrite.v6.yaml`). |
| `src/tuteur/pipeline.py` | Pipeline batch pour Airflow (branche `mlops`) : mêmes étapes et même manifeste `registry/rag/latest.json` que le pipeline simulé, avec le vrai code. DAG prêt à copier : `integration/airflow/rag_pipeline.py` ; mode d'emploi : `docs/INTEGRATION_MLOPS.md`. |

## Installation

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/Mac : source .venv/bin/activate)
pip install -e ".[dev]"
copy .env.example .env          # puis choisir le LLM dans .env
```

> **Windows :** si le chemin du projet est très long, `chromadb` échoue avec « DLL load failed … filename too long ».
> Créer alors le venv dans un chemin court (`python -m venv C:\Users\<moi>\.venvs\tuteur`).
> Pour économiser ~2 Go : `pip install torch --index-url https://download.pytorch.org/whl/cpu` avant le reste.

**Choix du LLM** (dans `.env`) — tout passe par l'API compatible OpenAI, on change juste 3 variables :
- **Ollama** (local, gratuit) : installer depuis ollama.com puis `ollama pull qwen2.5:7b` (tient dans 8 Go de VRAM).
- **Groq** ou **Gemini** : clé API gratuite, aucun GPU nécessaire.

## Utilisation

```bash
tuteur ingest data/raw/photosynthese.md mon_cours.pdf   # indexer
tuteur docs                                              # lister (doc_id)
tuteur search "pourquoi les feuilles sont vertes"        # tester le retrieval, sans LLM
tuteur ask "C'est quoi la chlorophylle ?" --niveau simplifie
tuteur quiz --topic "photosynthèse" -n 5 --difficulte facile -o quiz.json
tuteur quiz --doc <doc_id> --pages 3-5 -n 8             # quiz sur un chapitre
tuteur remediate "Que rejette la photosynthèse ?" "du CO2" "du dioxygène"
```

## Tests

```bash
pytest
```
Les tests n'ont pas besoin de LLM : le retrieval est testé avec le vrai modèle d'embedding,
la génération avec un LLM simulé.

## Évaluation

Jeu de référence : `eval/reference.jsonl` (53 questions sur 7 cours + 4 hors cours), `eval/paraphrases.jsonl`
(20 questions reformulées comme un élève) et `eval/remediation.jsonl` (6 erreurs d'élève).
Les cours SOA (`data/raw/soa/`, PDF du professeur) ne sont pas dans le dépôt : les indexer avec `tuteur ingest`.
Les résultats v1 à v5 ci-dessous ont été obtenus sur la première version du jeu (16 questions, 2 cours, passages de 800).

```bash
tuteur eval --prompts 1                 # évalue les prompts v1 (juge léger par défaut)
tuteur eval --prompts 2
tuteur eval --compare eval/results/prompts-v1-leger.json eval/results/prompts-v2-leger.json
tuteur eval --juge ragas                # métriques RAGAS officielles (≈3 appels juge / réponse)
```

- **Juge léger** (défaut) : 1 appel par réponse, critères RAGAS (part des affirmations supportées
  par le contexte, pertinence, exactitude vs référence). Tient dans les quotas gratuits Groq.
- **Juge** configurable à part (`EVAL_JUDGE_*` dans `.env`) : on utilise `qwen/qwen3.8-27b`,
  d'une autre famille que le générateur `gpt-oss-120b` (limite l'auto-complaisance du juge).
- Chaque étape est mise en cache dans `eval/runs/<label>/` : relancer reprend là où ça s'est arrêté.
- Prompts versionnés : `src/tuteur/prompts/<nom>.v<N>.yaml` ; `PROMPT_VERSION` ou `--prompts` pour figer une version.

**Résultats v1 → v2** (générateur gpt-oss-120b, juge qwen3.8-27b, 26/10/2026) :

| | v1 | v2 |
|---|---|---|
| Fidélité au cours — standard | 0.93 | **0.99** |
| Fidélité au cours — simplifié (FALC) | 0.70 | **0.95** |
| Longueur moyenne — simplifié | 144 mots | **38 mots** |
| Mots par phrase — simplifié | 9.8 | **7.3** |
| Refus des questions hors cours | 100 % | 100 % |
| Exercices de remédiation quasi identiques à la question | 50 % | 25 % |
| Retrieval hit@1 / hit@5 | 0.56 / 0.94 | 0.56 / 0.94 |

### Recherche dense vs hybride (BM25 + embeddings, fusion RRF)

`SEARCH_MODE=hybride` (défaut) ou `dense` ; `tuteur search "..." --recherche dense` pour comparer.
`eval/paraphrases.jsonl` : 10 questions reformulées avec peu de mots du cours (comme un élève),
pour vérifier que BM25 n'avantage pas seulement les questions écrites avec le vocabulaire du cours.

| | dense | hybride |
|---|---|---|
| hit@1 — questions de référence (16) | 0.56 | **0.75** |
| hit@5 — questions de référence | 0.94 | **1.00** |
| hit@1 — questions reformulées (10) | **0.80** | 0.70 |
| hit@5 — questions reformulées | 1.00 | 1.00 |
| Mode standard (prompts v2) : fidélité / pertinence / exactitude | 0.99 / 0.94 / 0.94 | **1.00 / 1.00 / 1.00** |

Le LLM reçoit les 5 premiers passages : c'est hit@5 qui compte le plus, et seul l'hybride atteint 1.0
partout. La question « combien de quiz par chapitre » (passage p. 4 au rang 6 en dense) est maintenant résolue.
Mode simplifié en hybride : pas encore évalué (quota journalier Groq atteint).

### Citations

Problème observé : « [p. 8] » pour un PDF de 4 pages (le numéro de section « 8. Valeur ajoutée » pris
pour une page), et des pages citées qui ne contiennent pas l'information.

- **Garde-fou** (`src/tuteur/citations.py`) : toute page citée qui n'est pas celle d'un passage fourni
  est retirée avant affichage ; `tuteur ask` signale les citations retirées.
- **Prompt `answer.v3`** : chaque passage a un en-tête `=== PASSAGE i — page N ===` séparé du texte,
  et la consigne précise que les numéros présents dans le texte ne sont jamais des pages.
- **Métriques** (sur la réponse brute, avant garde-fou) : `citation_rate`, `citation_validity`
  (page citée ∈ passages fournis), `citation_hit_pdf` (la page citée contient l'information — PDF seulement).

| Recherche hybride | v2 | v3 |
|---|---|---|
| Citations valides — standard / simplifié | 0.95 / 0.97 | **1.00 / 1.00** |
| Bonne page citée (PDF) — standard / simplifié | 0.83 / 0.67 | 0.83 / **1.00** |
| Fidélité — standard / simplifié | 1.00 / 0.83 | 0.99 / **0.90** |

Attention au bruit : avec 16 questions et une génération à température 0.3, deux runs du **même**
prompt varient (ex. remédiation : 25 % → 0 % de quasi-doublons alors que son prompt n'a pas changé).
Seuls les écarts nets et cohérents sont à interpréter.

### Taille des passages : 1 200 caractères

`tuteur eval --decoupage 300 400 600 800 1000 1200 --cours <cours…>` découpe et indexe les cours à
chaque taille (chevauchement gardé à 150/800 de la taille), puis mesure la recherche seule : pas
de LLM, pas de quota. Recherche hybride.

**7 cours (photosynthèse, sujet du projet, 5 cours SOA : services web, XML, SOA, SOAP, WSDL),
53 questions de référence et 20 reformulées, 8/12/2026** (`eval/results/chunk-sizes.json`) :

| Taille | Passages | hit@5 référence | hit@1 référence | hit@5 reformulées | hit@1 reformulées | MRR reformulées |
|---|---|---|---|---|---|---|
| 300 | 384 | 0.89 | 0.55 | 0.50 | 0.15 | 0.28 |
| 400 | 280 | 0.87 | 0.64 | 0.60 | 0.25 | 0.36 |
| 600 | 193 | 0.94 | 0.64 | 0.70 | 0.40 | 0.49 |
| 800 | 166 | 0.96 | 0.66 | 0.75 | 0.45 | 0.56 |
| 1000 | 149 | 0.96 | 0.72 | 0.85 | 0.35 | 0.56 |
| **1200** | 140 | **0.96** | **0.72** | **0.85** | **0.60** | **0.69** |

- **Choix : 1 200 caractères, chevauchement 225** (`CHUNK_SIZE` / `CHUNK_OVERLAP`). C'est la taille la
  meilleure ou à égalité sur toutes les mesures, et l'écart est net sur les questions d'élève
  (bon passage premier : 0.45 à 800, 0.60 à 1 200).
- **Le premier test (2 petits cours, 19 passages, `chunk-sizes-2cours.json`) avait retenu 800** : tout
  était à 1.00 à partir de 800, car les 5 passages envoyés couvraient jusqu'à 45 % du corpus. Avec
  140 passages, ils n'en couvrent que 4 % : la mesure départage enfin les tailles.
- **Ce qui reste raté, même à 1 200** : 2 questions de référence sur 53 (les 4 types d'opérations
  WSDL, les 4 dérivations de types XML : l'information est répartie sur plusieurs pages) et 3
  reformulées sur 20 (questions d'élève sans aucun mot du cours).
- Le LLM reçoit environ 5 × 1 000 caractères au lieu de 5 × 600 : un peu plus de tokens par réponse.

### Reformulation de la question avant la recherche (prompts v6)

Les questions d'élève partagent peu de mots avec le cours (« le truc vert qui attrape le soleil »).
Avant de chercher, un petit LLM (`REWRITE_MODEL=openai/gpt-oss-20b`) réécrit la question avec le
vocabulaire technique (« chlorophylle pigment photosynthèse ») ; on cherche avec les deux versions
et on fusionne les classements (RRF). La reformulation n'est jamais montrée à l'élève : la réponse
reste construite à partir des passages. `QUERY_REWRITE=true` par défaut ; les snapshots v1 à v5
cherchent sans elle ; si l'appel échoue (quota, réseau), la recherche se fait sans reformulation.

`tuteur eval --reformulation`, 8/12/2026, 7 cours, recherche hybride, passages de 1 200 :

| | Sans | Avec |
|---|---|---|
| hit@1 / hit@5 / MRR, référence (53) | 0.72 / 0.96 / 0.82 | **0.75 / 0.96 / 0.84** |
| hit@1 / hit@5 / MRR, reformulées (20) | 0.60 / 0.85 / 0.69 | **0.65 / 0.90 / 0.73** |

- **Gain modeste mais jamais négatif** : 1 à 2 questions de plus trouvées sur chaque mesure.
- **Ce qu'il a fallu corriger** : la première version du prompt donnait des reformulations en
  anglais et ajoutait des termes hors cours (Delta Lake, Datadog, microservices), sans aucun gain.
  Consignes ajoutées : en français, 12 mots maximum, seulement la notion demandée, aucun nom
  d'outil. L'exemple du prompt vient d'un sujet absent des cours évalués : un premier essai avec
  un exemple tiré du jeu de test donnait un gain gonflé (reformulées hit@1 0.70 au lieu de 0.65).
- **Coût** : un appel court au petit modèle par question, avant la recherche.
- **Limite** : le prompt a été ajusté une fois sur ce même jeu de test ; un jeu tenu à l'écart
  confirmerait le gain.

### Reranker : reclasser les meilleurs passages

Après la recherche hybride, un **cross-encoder** local (`RERANK_MODEL=cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`,
multilingue, ~470 Mo, sur CPU) relit les 20 meilleurs passages avec la question et les reclasse.
Plus précis que la comparaison d'embeddings (il lit la question et le passage ensemble), mais trop
lent pour tout le cours : d'où ce second tri.

`tuteur eval --reranker <modèle>`, 8/12/2026, 7 cours, sans appel LLM (reformulations en cache) :

| | Base | + Reformulation | + Reranker | **Les deux** |
|---|---|---|---|---|
| Référence (53) : hit@1 / hit@5 / MRR | 0.72 / 0.96 / 0.82 | 0.75 / 0.96 / 0.84 | 0.85 / 1.00 / 0.91 | **0.87 / 1.00 / 0.93** |
| Reformulées (20) : hit@1 / hit@5 / MRR | 0.60 / 0.85 / 0.69 | 0.65 / 0.90 / 0.73 | 0.50 / 0.85 / 0.65 | **0.65 / 0.95 / 0.77** |

- **Les deux ensemble : meilleur sur toutes les mesures.** Les 2 questions de référence que la
  recherche ratait (types d'opérations WSDL, dérivations de types XML) sont maintenant trouvées.
- **Le reranker seul fait reculer les questions d'élève** (hit@1 0.60 → 0.50) : il lisait la question
  d'élève, sans les mots du cours. Il lit maintenant la question **suivie de sa reformulation**.
- **Coût** : environ 1,7 s de plus par recherche sur CPU (56 ms → 1,7 s), mesuré sur une question.
  `RERANK_MODEL=` (vide) le désactive.
- **Limite** : deux façons de faire lire la question au reranker ont été essayées sur ce jeu de test
  et la meilleure retenue ; un jeu tenu à l'écart confirmerait le gain.

### Évaluation complète sur le jeu agrandi (v5, passages de 1 200)

`tuteur eval --prompts 5 --recherche hybride --label prompts-v5-hybride-1200`, 8/12/2026 :
7 cours, 53 questions + 4 hors cours, 20 reformulées, 6 remédiations ; réponses générées et
jugées en standard et en FALC (`eval/results/prompts-v5-hybride-1200-leger.json`).

| | Ancien jeu (16 q., 2 cours) | **Jeu agrandi (53 q., 7 cours)** |
|---|---|---|
| Fidélité au cours, standard / FALC | 1.00 / 1.00 | **0.99 / 0.99** |
| Pertinence, standard / FALC | 1.00 / 1.00 | 0.96 / 0.95 |
| Exactitude vs référence, standard / FALC | 1.00 / 1.00 | 0.91 / 0.92, **0.95 / 0.96** après les références raccourcies (9/12) |
| Refus des questions hors cours | 100 % (2) | **100 % (4)**, dont « Qu'est-ce que REST ? » |
| Bonne page citée (PDF) | 0.67 / 0.83 (6 questions) | **0.93 / 0.93** (43 questions) |
| Recherche : hit@5 référence / reformulées | 1.00 / 1.00 | 0.96 / 0.85 |
| Remédiations : exercices quasi identiques | 25 % (4 cas) | 0 % (6 cas) |

Ce que montrent les réponses qui perdent des points :

- **Le tuteur reste fidèle même quand il se trompe.** Fidélité 0.99 : presque rien d'inventé.
- **Quand la recherche rate, il refuse au lieu d'inventer.** Les 2 questions dont le bon passage
  n'est pas trouvé (types d'opérations WSDL, dérivations de types XML) donnent « le cours n'en
  parle pas » ou une réponse partielle : c'est l'essentiel de la baisse d'exactitude.
- **Réponses incomplètes** (exactitude 0.5) : la réponse est juste mais oublie une partie de la
  référence (ex. Header SOAP optionnel, sans « premier fils de Envelope »).
- **Confusion entre deux listes du cours** (soa-01) : les « 4 propriétés du service » mélangées
  avec d'autres caractéristiques (« sans état », « faiblement couplé ») citées sur la même page.
- **Une simplification FALC qui perd une nuance** (wsdl-02) : « zéro ou un message en entrée »
  devient « un message d'entrée ».
- **Bonne page** : avec 43 questions PDF au lieu de 6, la mesure devient fiable (0.93).

### Le juge est-il fiable ? Vérification humaine

15 réponses sur les cours SOA (10 jugées parfaites par le juge, 5 pénalisées, standard et FALC
mélangés) notées à la main, sans voir les notes du juge (`eval/runs/judge-check/`), 8/12/2026.

- **Fidélité au cours : accord sur 12 réponses sur 15 (80 %).** Moyennes : humain 0.97, juge 0.93.
- **Dans les 3 désaccords, la relecture du cours donne raison au juge** : deux affirmations fausses
  qu'un lecteur laisse passer (« le cours ne mentionne aucune autre façon de dériver un type
  simple », alors qu'il en liste quatre ; « chaque opération possède un message d'entrée », alors
  que le cours dit « zéro ou un »), et une réponse hors sujet mais fidèle, que le juge a bien
  pénalisée en exactitude et non en fidélité.
- Le juge n'est donc pas complaisant ; il est plutôt plus strict qu'un humain sur les détails.
- **Exactitude : accord sur 9 réponses sur 14 (64 %)**, le juge étant toujours le plus strict. Sur
  3 désaccords il a clairement raison (réponses incomplètes ou fausses) ; sur 2, il pénalise une
  réponse juste parce que la **réponse de référence contient plus que ce que la question demande**
  (« premier fils de Envelope », « interfaces décrites en XML »). Leçon : écrire des réponses de
  référence limitées à la question, sinon l'exactitude est sous-estimée.
- Limites : 15 réponses, une seule personne.

### Snapshot v6 : prêt à évaluer

- **Prompt de réponse v6** (`answer.v6.yaml`) contre les défauts relevés par le juge et la
  vérification humaine : donner tous les éléments d'une liste, reprendre la liste exacte que nomme
  la question, ne jamais affirmer que « le cours ne mentionne rien d'autre », garder les nuances
  de quantité (« zéro ou un »). Avec la reformulation (`rewrite.v6`) et le reranker.
- **13 réponses de référence raccourcies** à ce que la question demande (ex. « Header
  obligatoire ? » → « Non, elle est optionnelle », sans « premier fils de Envelope »). Une réponse
  dont la référence change est re-jugée, sans être régénérée.

Pour comparer à jeu égal (le quota du générateur est à peu près celui d'une journée) :

```bash
RERANK_MODEL= tuteur eval --prompts 5 --recherche hybride --label prompts-v5-hybride-1200   # re-juge v5 (13 références changées, sans générer)
tuteur eval --prompts 6 --recherche hybride --label prompts-v6-hybride-1200                # nouvelles réponses v6
tuteur eval --compare eval/results/prompts-v5-hybride-1200-leger.json eval/results/prompts-v6-hybride-1200-leger.json
```

### Mode simplifié sans exemples inventés (snapshot v4)

La consigne « termine par un exemple concret » (styles v2) poussait le modèle à inventer des exemples
hors cours (« une vache mange de l'herbe et reçoit du dioxygène »). `styles.v4` : simplifier = dire la
même chose avec des mots plus simples ; un exemple seulement s'il est dans le cours.
`--prompts 4` = answer v3 + styles v4 (le label d'un run suit le numéro de snapshot).

| Recherche hybride, mode simplifié | v3 | v4 |
|---|---|---|
| Fidélité au cours | 0.90 | **1.00** |
| Affirmations non supportées (16 questions) | 7 | **0** |
| Pertinence / exactitude | 1.00 / 1.00 | 0.97 / 0.97 |
| Longueur moyenne | 34 mots | **20 mots** |
| Mots par phrase / score Kandel-Moles | 6.8 / 83 | 9.1 / 77 |

Contrepartie : en reprenant les phrases du cours, les phrases s'allongent un peu (toujours sous la
limite de 12 mots). Une réponse est jugée partielle : « pourquoi la photosynthèse est importante pour
les animaux » répond dioxygène mais oublie les chaînes alimentaires.

**Snapshot v5** (`styles.v5` : « simplifier, ce n'est pas couper », donner tous les éléments du cours) :
pertinence / exactitude simplifié 0.97 → **1.00**, fidélité toujours 1.00, 19 mots en moyenne.
photo-09 répond maintenant dioxygène **et** nourriture des herbivores puis des carnivores.
La « bonne page (PDF) » baisse (standard 1.00 → 0.67) alors que le prompt standard n'a pas changé :
c'est du bruit (6 questions PDF), comme la remédiation (0 % → 25 % de quasi-doublons, prompt identique).

## Prochaines étapes (GenAI / RAG)

1. **Jeu de test** : passer de 16 à ~50 questions pour que les écarts de 1 question ne pèsent plus 6 %.
2. **Remédiation** : la similarité d'embeddings capte mal « un autre angle » ; ajouter un critère au juge.
3. **MLflow** : logger chaque `eval/results/*.json` (params = prompts/modèles, metrics = scores).
4. **Mini-jeux** : ajouter un prompt + schéma (ex. « associer les paires », « texte à trous »).
5. **Multimodal / Inclusion** : décrire les images de `data/images/` (BLIP/LLaVA) et indexer
   ces descriptions comme chunks → le RAG « voit » les schémas.
6. **API** : exposer `Tutor` via FastAPI (le module RL appellera `quiz(difficulty=...)`).
