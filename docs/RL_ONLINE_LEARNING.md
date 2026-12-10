# Apprentissage online contrôlé

## Modes

| Mode | Inférence | Mise à jour |
|---|---|---|
| `synthetic_demo` | simulation | non destinée aux élèves |
| `offline_evaluation` | jeux figés | aucune interaction réelle |
| `frozen_inference` | checkpoint | jamais (défaut) |
| `experimental_online` | checkpoint mutable | feedback valide uniquement |
| `controlled_production` | checkpoint mutable | réservé à un protocole approuvé |

L'apprentissage est désactivé par défaut. Son activation ne constitue ni une autorisation d'expérimentation humaine ni une preuve d'efficacité.

## Récompense retenue

`r = 1` si la question de récupération associée est réussie, `r = 0` si elle est répondue et échouée. Une interruption, une non-livraison, une activité incomplète ou un résultat absent est **censuré**, jamais converti en zéro. Le temps, l'engagement et la satisfaction sont journalisables mais ne prouvent pas une acquisition.

Les coûts pédagogiques influencent déjà `score(a)` et ne sont donc pas soustraits une deuxième fois dans `r`. Cela évite le double comptage.

## Qui produit la récompense

La **seule** source de récompense est la réponse corrigée à la question de récupération de la remédiation choisie par le RL. À l'émission, cette question est liée (côté serveur) à `recommendation_id` et à l'action effectivement écrite par GenAI ; elle n'est liée que si `content.strategy_id == delivered_strategy_id`. Quand l'élève y répond, `TutorService` envoie `OutcomeReport(event_id="recovery-<question_id>", recovered=is_correct)`. Une question à tentative unique ne peut donc pas produire deux récompenses.

- Pas de réponse → aucun événement → récompense non observée (pas un échec).
- Génération échouée ou stratégie écrite ≠ stratégie décidée → aucun lien → aucune mise à jour.
- Le bouton « terminé » de la carte n'a jamais d'effet sur la politique : `recovered` y est toujours `None` (censuré). Un feedback censuré ne bloque pas la vraie observation ultérieure (il est remplacé par le premier événement non censuré).
- Une panne du service RL pendant ce rapport ne bloque pas la correction pour l'élève ; elle est journalisée et la récompense reste non observée.

## Historique utilisé comme contexte

À chaque remédiation affichée, la couche agentic envoie un événement `delivered-<recommendation_id>` (censuré, outcome inconnu) ; la vraie récompense le remplace ensuite. Le ledger fournit alors, pour les décisions suivantes du même élève, le nombre de remédiations affichées (total et par compétence) et le taux de récupération moyen **des seules observations non censurées** (absent, donc masqué, tant qu'aucune n'est observée). Une valeur envoyée explicitement par la requête prime sur le ledger.

## Exploration

L'exploration (bonus `α·sqrt(xᵀA⁻¹x)`) n'est active qu'en modes `experimental_online` et `controlled_production`. En modes gelés la décision est gloutonne (`linucb_greedy`), cohérente avec le benchmark : un bonus d'incertitude n'a de sens que si un retour peut réduire cette incertitude.

## Garanties

- le vecteur 19D exact est enregistré avec l'action et le hash d'état lors de la décision ;
- le feedback doit correspondre au même élève, à la même recommandation et à l'action livrée ;
- `event_id` et `recommendation_id` sont uniques ;
- SQLite utilise WAL, `BEGIN IMMEDIATE` et un verrou de processus ;
- un doublon est accepté comme doublon sans deuxième mise à jour ;
- les matrices, compteurs, scaler et métadonnées sont sauvegardés atomiquement ;
- le checkpoint online est un fichier **séparé** (`RL_ONLINE_CHECKPOINT_PATH`, par défaut `data/rl/linucb_online.json`) : le checkpoint de base versionné n'est jamais réécrit (testé par empreinte SHA-256) ;
- la mise à jour est appliquée à une copie, sauvegardée, enregistrée dans le ledger (`feedback`→`updated` + `policy_updates` dans une même transaction), puis seulement substituée en mémoire : un échec d'écriture laisse politique, fichier et ledger inchangés (HTTP 503, feedback `rejected`) ;
- le checkpoint online existant est prioritaire au redémarrage ;
- chaque mise à jour incrémente `policy_version` (`+online.N`) et est auditée.

Un arrêt brutal du processus entre la réservation (`pending`) et la finalisation laisse une ligne `pending` visible dans `/ready` (`ledger.pending_feedback`) ; elle ne peut pas être appliquée deux fois. Une procédure opérateur de réconciliation reste nécessaire avant toute production contrôlée.

## Test

```powershell
python -m pytest backend/rl -q
python -m pytest backend/agentic/tests/test_rl_integration.py -q
```

Les tests vérifient : scores contre une implémentation de référence indépendante (`np.linalg.solve`), forme rank-1 exacte de la mise à jour, coût soustrait une fois, mode gelé sans écriture, mise à jour du seul bras livré, redémarrage, rejeu idempotent, événement concurrent, censure, non-livraison, refus d'une stratégie différente (409), élève étranger (404), échec d'écriture atomique, et le lien récupération→récompense de bout en bout pour A0–A4.

