# Architecture RL finale

## Périmètre

La politique principale est un bandit contextuel LinUCB disjoint. Le checkpoint fourni a été entraîné dans un simulateur hypothétique : il démontre le fonctionnement logiciel, pas une efficacité sur des élèves. Les modèles M1–M6 sur EdNet restent des artefacts de recherche séparés car leur contexte 118D/150D n'est pas compatible avec le contrat plateforme 19D.

```mermaid
flowchart LR
  UI[React] --> API[FastAPI]
  API --> G[LangGraph]
  G -->|historique pseudonymisé| RL[Service RL]
  RL -->|A0–A4 + diagnostics| G
  G --> RAG[RAG cours]
  RAG --> GEN[GenAI]
  GEN -->|remédiation + question de récupération| G
  G --> UI
  API --> DB[(Historique application)]
  RL --> LEDGER[(Ledger SQLite RL)]
  RL --> CKPT[(Checkpoint versionné)]
  RL --> PROM[Prometheus / logs]
```

## Contrat 19D

L'ordre est figé par `student-state-vector-19d-v1` :

1. nombre de réponses antérieures ;
2. exactitude récente sur cinq réponses, réponse courante incluse ;
3. tentatives antérieures sur la compétence ;
4. exactitude antérieure sur la compétence ;
5. échecs consécutifs, échec courant inclus ;
6. tendance des trois dernières réponses contre les trois précédentes ;
7. temps de réponse courant ;
8. temps depuis la réponse précédente ;
9. difficulté auteur ;
10. remédiations antérieures affichées ;
11. remédiations antérieures sur la compétence ;
12. taux de récupération antérieur observé ;
13. cold start élève ;
14. cold start compétence ;
15–19. cinq masques de valeurs manquantes pour 6–9 et 12.

Les valeurs inconnues sont encodées par zéro uniquement avec leur masque explicite. Les préférences d'accessibilité restent des contraintes de génération et n'entrent pas dans le score RL.

## LinUCB

Chaque action `a` possède `A_a`, `A_a⁻¹`, `b_a` et un compteur. Initialement `A_a = λI`, `b_a = 0`. Pour le vecteur standardisé `x` avec intercept :

`θ_a = solve(A_a, b_a)`

`score(a) = θ_aᵀx + α sqrt(xᵀ A_a⁻¹ x) - coût(a)`

La mise à jour valide est `A_a ← A_a + xxᵀ`, `b_a ← b_a + r x`. Sherman–Morrison est utilisé entre des recalculs périodiques par factorisation de Cholesky ; aucune inversion explicite n'est nécessaire. Les coûts `[0.01, 0.01, 0.03, 0.02, 0.03]` ne sont soustraits que lors de la sélection.

## Actions stables

| ID | Stratégie | Sortie structurée |
|---|---|---|
| A0 | Indice guidé | indice + question guidée |
| A1 | Explication simplifiée | explication + points clés |
| A2 | Exemple résolu | problème + étapes + conclusion |
| A3 | QCM étayé | étapes d'étayage + QCM |
| A4 | Révision ciblée | synthèse + points clés + erreur fréquente |

Chaque sortie contient une question de récupération distincte, déterministement évaluable et ancrée dans les pages récupérées.

