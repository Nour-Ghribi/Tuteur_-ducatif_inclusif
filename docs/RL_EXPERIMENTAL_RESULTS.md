# Résultats expérimentaux RL

## Nouveau benchmark plateforme 19D

Commande exécutée :

```powershell
python scripts/benchmark_rl_policies.py
```

Protocole : cinq seeds fixées `[3101, 3102, 3103, 3104, 3105]` (disjointes des seeds d'entraînement 20261120 / évaluation du checkpoint 20261220), 2 000 contextes par seed (10 000 au total), mêmes contextes pour toutes les politiques d'une seed, checkpoint `linucb-19d-synthetic-v1`, LinUCB en sélection **gloutonne** (`explore=False`, comme en mode gelé). Les intervalles sont des IC95 de Student (t à 4 ddl = 2,776) sur les cinq moyennes de seed ; la version initiale utilisait 1,96, trop optimiste pour n=5.

| Politique | Récompense attendue moyenne [IC95] | Récupération synthétique observée [IC95] | Regret moyen [IC95] |
|---|---:|---:|---:|
| LinUCB | 0.5788 [0.5765, 0.5810] | 0.6091 [0.6029, 0.6153] | 0.0253 [0.0245, 0.0262] |
| Rule-based | 0.5618 [0.5606, 0.5629] | 0.5933 [0.5835, 0.6031] | 0.0424 [0.0419, 0.0428] |
| Random | 0.5120 [0.5094, 0.5146] | 0.5434 [0.5324, 0.5544] | 0.0921 [0.0902, 0.0940] |

Différences appariées (même seed, mêmes contextes) de récompense attendue : LinUCB − Rule-based = +0.0170 [0.0159, 0.0181] ; LinUCB − Random = +0.0668 [0.0647, 0.0689].

**Limite majeure** : le simulateur d'évaluation appartient à la même famille hypothétique que celui qui a entraîné le checkpoint (évaluation « dans la distribution », donc optimiste). `rule_based` répliqué dans le simulateur est la règle de la plateforme. Ces chiffres montrent que le moteur apprend dans son monde simulé ; ils ne mesurent aucun effet sur des élèves.

Le rapport machine complet est `results/rl_19d_multiseed.json`. Ces résultats mesurent exclusivement le simulateur hypothétique et ne permettent aucune conclusion sur de vrais élèves.

## Résultats historiques vérifiés

Les rapports M1–M6 locaux (dossier `rl/` de l'ancien projet, M6 terminé : 4 540 unités expérimentales, 10 seeds, pool étudiant-disjoint EdNet rangs 6 501–8 000) documentent EdNet-KT3, des modèles de récupération (logistique/GRU) et des politiques LinUCB, Epsilon-Greedy, NeuralLinUCB et FUG. Le contrat de recherche utilise 118 variables, ou 150 avec représentation GRU, contre 19 ici. Les checkpoints ne sont donc pas convertis artificiellement. Le rapport M6 n'établit pas une supériorité générale de FUG et ne met pas en évidence un gain du GRU suffisant pour remplacer LinUCB dans la plateforme.

Epsilon-Greedy, NeuralLinUCB et FUG sont exclus du nouveau tableau faute d'implémentation/checkpoint plateforme 19D validé sous les mêmes conditions. Cette exclusion est explicite dans le JSON.

L'ancien projet n'a jamais persisté de checkpoint LinUCB entraîné sur EdNet (`rl/docs/integration/retraining_decision.md`) : le checkpoint de la plateforme est entraîné depuis zéro sur le simulateur 19D hypothétique de `tuteur.adaptive.synthetic`. Il ne provient pas d'EdNet. Statut des composants : LinUCB 19D = opérationnel (données synthétiques) ; apprentissage online = opérationnel, expérimental, désactivé par défaut ; GRU, NeuralLinUCB, FUG, Epsilon-Greedy 118D/150D = recherche historique, non intégrés ; aucune supériorité statistique de FUG sur LinUCB n'est revendiquée (M5/M6 : résultat inconclusif).
