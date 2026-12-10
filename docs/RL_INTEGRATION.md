# Intégration RL, LangGraph, GenAI et RAG

## Parcours réel

1. FastAPI récupère la question émise côté serveur et évalue la réponse.
2. En cas d'échec, l'historique connu à cet instant produit le contexte 19D sans donnée future.
3. LangGraph appelle `/v1/recommend` **avant** de générer la remédiation.
4. Le service valide le checkpoint, calcule les cinq scores et renvoie l'action A0–A4 exacte.
5. LangGraph place `delivered_strategy_id` dans `RemediationInput.strategy_id`.
6. Le RAG fournit les passages du cours et `Tutor.adaptive_remediate` utilise le prompt propre à l'action.
7. React affiche le contenu et la question de récupération. Le mode `VITE_RL_DIAGNOSTICS=true` expose séparément la stratégie, la politique, la version, la provenance, les scores et le fallback.
8. La question de récupération est liée côté serveur à `recommendation_id`. Quand l'élève y répond, la couche agentic envoie automatiquement `OutcomeReport(recovered=is_correct)` à `/v1/outcomes` : c'est la récompense (voir `RL_ONLINE_LEARNING.md`).

Si le service RL est indisponible, aucune remédiation « sans stratégie » n'est fabriquée : le nœud de génération refuse (`rl_strategy_missing`), l'élève conserve la correction de sa réponse et le statut est dégradé. Un élève qui refuse la carte de recommandation (`request_recommendation=false`) déclenche quand même la décision RL, sans afficher la carte.

L'action proposée, l'action livrée et la raison d'une substitution ont des champs distincts. Aucune substitution silencieuse n'est autorisée. Un checkpoint manquant produit un HTTP 503 par défaut ; le fallback rule-based exige `RL_ALLOW_RULE_FALLBACK=true` et est identifié comme tel dans le contrat et l'interface.

## Lancement local

```powershell
Copy-Item .env.example .env
docker compose up --build rl api frontend
Invoke-RestMethod http://localhost:8001/ready
```

**Périmètre** : les adaptations de `compose.yaml` (volumes/variables du conteneur RL) et du scrape Prometheus du service RL (`/metrics`, port 8001) relèvent de l'infrastructure et ne font pas partie de ce commit ; le conteneur fonctionne avec les valeurs par défaut de l'image (checkpoint copié dans `/app/models`). Exposer `/metrics` à Prometheus reste à faire par l'équipe MLOps.

Le endpoint `/ready` doit indiquer `policy_mode=linucb`, `provenance=simulation_trained`, le checkpoint chargé et `online_learning_enabled=false` en configuration par défaut. Docker n'était pas disponible dans l'environnement de validation actuel ; les commandes restent à exécuter sur une machine Docker.

Parcours complet automatisé (service RL réel via uvicorn en mode expérimental, GenAI/RAG simulés) :

```powershell
python scripts/e2e_rl_platform.py   # écrit results/rl_e2e_evidence.json
```

Pour une validation sans fournisseur externe, utiliser `TUTOR_GENAI_BACKEND=mock` et `TUTOR_ALLOW_MOCKS=true`. Cela valide l'orchestration mais pas une connexion LLM réelle.

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `RL_POLICY_CHECKPOINT` | checkpoint 19D fourni | modèle de base |
| `RL_LEARNING_MODE` | `frozen_inference` | mode d'exécution |
| `RL_ALLOW_RULE_FALLBACK` | `false` | fallback explicite |
| `RL_STATE_DB_PATH` | ledger SQLite | décisions/feedbacks |
| `RL_ONLINE_CHECKPOINT_PATH` | `data/rl/linucb_online.json` | état online (jamais le checkpoint de base) |
| `VITE_RL_DIAGNOSTICS` | désactivé | affichage des détails (côté React) |
| `TUTOR_RL_DIAGNOSTICS` | `false` | envoi par l'API de la version, des scores et de la raison de fallback ; sinon seuls stratégie, type et provenance sont renvoyés |

