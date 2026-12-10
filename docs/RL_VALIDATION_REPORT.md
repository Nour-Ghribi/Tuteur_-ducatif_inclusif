# Rapport de validation RL

## Audit initial et corrections

| Gravité | Anomalie initiale | Conséquence | Correction |
|---|---|---|---|
| critique | recommandation après génération | la décision RL n'influençait pas la remédiation | ordre LangGraph inversé et stratégie injectée dans GenAI |
| critique | `/v1/outcomes` en mémoire avec TODO | aucun apprentissage ni redémarrage fiable | ledger SQLite, update LinUCB, checkpoint atomique |
| élevée | exception LinUCB avalée | fallback silencieux | 503 strict par défaut, fallback opt-in et tracé |
| élevée | compteur de tous les échecs | contexte scientifiquement faux | arrêt au dernier succès |
| élevée | checkpoint Docker vide | rule-based actif par défaut | chemin 19D monté et readiness enrichi |
| élevée | identité A0–A4 perdue dans un mapping activité/difficulté | autre remédiation potentiellement livrée | champs proposed/delivered et propagation exacte |
| moyenne | préférences/accessibilité mélangées au contexte RL | risque de pénalisation | séparation complète, besoins uniquement côté génération |
| moyenne | matrices seulement mises à jour par Sherman–Morrison | dérive numérique à long terme | `A`, `A⁻¹`, Cholesky périodique |
| moyenne | package RL non installable en editable | CI/dev bloqués | découverte setuptools explicitée |

## Anomalies supplémentaires corrigées lors de la reprise

| Gravité | Anomalie | Correction | Test |
|---|---|---|---|
| critique | la réponse à la question de récupération n'était jamais reliée à la recommandation (le bouton envoyait `{completed}` sans score : tout feedback était censuré) | lien serveur question→recommandation, récompense automatique à la correction | `test_retry_answer_is_the_reward_of_the_original_recommendation` (A0–A4 × r∈{0,1}) |
| critique | boucle infinie du graphe si le RL est indisponible pendant une remédiation | routage `after_content` corrigé | `test_unavailable_rl_never_yields_an_unattributed_remediation` |
| élevée | double génération GenAI dans le flux « nouvel exercice » (routage après recommandation) | `after_recommendation` limité à la remédiation | `test_exercise_flow_generates_content_exactly_once` |
| élevée | `current_response_time_s` recevait le temps **moyen** historique | temps de la réponse courante, sinon masqué | `test_decision_time_features_*`, `test_response_time_is_masked_*` |
| élevée | un feedback « terminé » sans score bloquait la vraie récompense ultérieure | un événement censuré est remplacé par le premier non censuré | `test_censored_feedback_does_not_block_*` |
| élevée | le mode online écrasait le checkpoint de base versionné | fichier online séparé | `test_online_update_hits_only_delivered_arm_and_never_touches_base` |
| moyenne | mise à jour non atomique (mémoire/fichier/ledger) | copie → sauvegarde → ledger transactionnel → substitution | `test_failed_checkpoint_write_leaves_policy_unchanged` |
| moyenne | remédiation possible sans stratégie RL (mock) | refus au niveau du graphe | idem |
| moyenne | exploration UCB active en mode gelé, dominée par l'incertitude en cold start | glouton hors modes online | `test_frozen_mode_is_greedy_and_online_mode_explores` |
| faible | IC95 normaux sur 5 seeds | Student-t + différences appariées | `scripts/benchmark_rl_policies.py` |
| moyenne | une réponse correcte à la récupération déclenchait une décision RL jamais récompensée | pas de décision RL après une récupération réussie (une récupération échouée ouvre une nouvelle remédiation) | `test_correct_retry_does_not_trigger_a_new_rl_decision` |
| moyenne | features d'historique jamais alimentées | `time_since_previous_answer_s` (horodatage de la dernière tentative) ; remédiations affichées et taux de récupération observé depuis le ledger RL (événement « affiché » censuré, taux = observations non censurées uniquement) | `test_history_features_come_from_the_ledger_*` |
| moyenne | diagnostics RL (version, scores, raison de fallback) exposés à tout client | masqués sauf `TUTOR_RL_DIAGNOSTICS=true` ; la stratégie, le type et la provenance restent visibles | `test_policy_internals_are_hidden_*` |
| faible | `request_recommendation=false` pouvait empêcher la remédiation | RL exécuté, carte masquée | `test_opting_out_of_the_card_*` |

Un test hérité a été modifié pour une évolution légitime du contrat : `test_tuteur_adapter::test_loop` envoyait du texte libre à la question de récupération A1, désormais vrai/faux ; il répond maintenant par option et vérifie une correction déterministe (score 1.0, sans appel LLM de notation).

## Preuves exécutées (machine locale Windows, Python 3.11, sans Docker)

Les résultats exacts finaux sont donnés dans le rapport de session (voir aussi la section « Tests » ci-dessous) :

- `python -m pytest backend/rl -q` (depuis la racine du dépôt) : service RL, mathématiques LinUCB, modes, ledger, contrat agentic ;
- `cd backend/agentic; python -m pytest -q` : orchestration, intégration RL, non-régression ;
- `python -m pytest tests/tuteur -q` et `python -m pytest tests -q --ignore=tests/tuteur` ;
- `ruff check` sur les périmètres de la CI ; `tsc --noEmit`, `vitest run`, `vite build` côté frontend ;
- `python scripts/e2e_rl_platform.py` : parcours réel (service RL uvicorn, GenAI/RAG simulés), écrit `results/rl_e2e_evidence.json`.

`results/rl_e2e_evidence.json` contient les scores des cinq actions, la stratégie livrée, l'état du ledger et les versions de politique avant/après. GenAI/RAG y sont des **mocks explicites** (`simulated=true`) ; ce n'est pas une validation avec un fournisseur LLM réel.

## État validé

- checkpoint JSON signé : SHA-256 fichier `0c03099eb7eba5ca7a65c01687e488a6f01e8199c1e2e7caf761ea2c2f181a35` (non modifié) ;
- schémas 19D, ordre A0–A4 et paramètres finis contrôlés au chargement ;
- online learning désactivé par défaut mais réellement opérationnel en mode expérimental ;
- métriques Prometheus : recommandations, distribution des stratégies, statuts de feedback, mises à jour, fallbacks, erreurs, latence, politique active (`rl_active_policy_info`) ;
- interface React compatible, diagnostic opt-in ;
- mocks explicitement étiquetés ; fournisseur LLM externe non testé.

## Limites

- Le checkpoint est synthétique ; efficacité éducative réelle, équité, sécurité de l'exploration et effets causaux non établis. Le benchmark est « dans la distribution » du simulateur d'entraînement.
- **Non traité dans cette livraison (limitations documentées, sans développement supplémentaire)** :
  1. *Cold start / UCB excessif* : l'écart-type d'entraînement des indicateurs de cold start est minuscule, donc leur z-score est très grand à l'inférence ; piste non validée : écrêter les z-scores ou plafonner le bonus. Non implémentée ni testée.
  2. *Réconciliation après arrêt brutal* : une ligne `pending` (visible dans `/ready`) peut subsister ; la mise à jour est atomique pour les échecs applicatifs (testé) mais il n'y a pas de rejeu automatique après un arrêt du processus.
  3. *E2E A0–A4* : les cinq stratégies sont vérifiées par les tests d'intégration agentic (service RL simulé, GenAI simulé) ; le script e2e live n'a parcouru que A3 et A2 en conditions réelles de score.
  4. *Confidentialité de `/ready`* : expose encore le chemin du checkpoint et le type d'erreur de chargement ; à restreindre (réseau interne / authentification) avant exposition publique.
- Cold start : les contextes sans historique sont quasi absents de l'entraînement synthétique (`prior ~ Poisson(8)`) ; en mode online les bonus d'exploration dominent alors (scores ≈ 16 contre ≈ 0,7 dans l'exécution e2e).
- Feature toujours masquée : `authored_question_difficulty` (questions générées sans difficulté auteur). Les remédiations affichées et le taux de récupération ne couvrent que ce que le ledger RL a observé (pas l'historique antérieur à son installation). L'historique de compétence est borné aux 10 dernières notes conservées par la couche agentic.
- Une réponse correcte à une question ordinaire (hors récupération) peut encore produire une carte « activité suivante » (fonctionnalité de la plateforme existante, non rattachée à une remédiation).
- Réconciliation opérateur nécessaire pour d'éventuelles lignes `pending` après un arrêt brutal.
- Docker n'a pas été exécuté (indisponible) : build de l'image, volume du checkpoint et `curl /ready` de la CI sont à valider sur la CI distante. Aucun test avec un vrai fournisseur LLM ni navigateur (captures non produites).
