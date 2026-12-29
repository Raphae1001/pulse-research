# XAUUSD -- Test final unique sur le holdout

> Copie publiée : le nom du courtier et les montants en argent ont été retirés. Les résultats en R sont inchangés.
> Calculé avec les conditions réelles d'un courtier, qui ne sont pas dans ce dépôt.

**3e et dernière utilisation du holdout de 9 mois** (2026-02-17 → 2026-11-17).
Aucune règle n'a changé
après avoir vu un résultat.

## Modèle choisi, avant de regarder le holdout

Choisi uniquement sur les résultats de validation (voir
[xauusd_threshold_report.md](xauusd_threshold_report.md)) : **similar_situations_knn
(k=25), seuil = 0.7** -- la meilleure (moins mauvaise) espérance nette des
15 combinaisons modèle × seuil testées en validation (-0,1454 R), bien
qu'aucune n'ait passé la barre. Le modèle a été ré-entraîné sur **toute** la
période de validation (2023-01-01 → 2026-02-14, 384 508 candidats), puis
appliqué **une seule fois** aux 40 229 candidats du holdout, jamais vus
avant.

## Résultat

| | |
|---|---|
| n trades (seuil ≥ 0.7) | 488 |
| taux de réussite | 30.5% |
| espérance nette | **-0.0464 R** |
| IC 95% | [-0.134, +0.044] -- **traverse zéro** |
| clears_the_bar | **NON** |

Par régime : range (n=153, -0.0658 R), trend (n=335, -0.0375 R) -- négatif
dans les deux.

## Interprétation, sans détour

L'espérance est légèrement négative, mais l'intervalle de confiance à 95%
traverse zéro : on ne peut même pas affirmer avec confiance qu'elle est
négative, encore moins positive. Le résultat sur le holdout est **moins
mauvais** que sur la période de validation pour ce même modèle/seuil
(-0.0464 R contre -0.1454 R), ce qui est plausiblement du bruit d'échantillon
(488 trades sur 9 mois) plutôt qu'une vraie amélioration -- la variabilité
période par période était déjà visible dans la ventilation par année de
la validation.

**Aucun modèle n'est promu.** Ce test ne change rien à la conclusion de
la validation : avec les features actuelles (prix + calendrier macro), PULSE n'a
pas encore trouvé de configuration rentable après coûts sur XAUUSD.

## Ce que ce test n'est PAS

Ce backtest sur holdout, même unique et jamais retouché, **n'est pas la
preuve finale**. **Le vrai test final
sera le paper trading live sur Capital.com** -- les conditions réelles
(latence, exécution, spread observé en direct) ne sont testées que là, pas
ici. Ce test clôt proprement l'usage du holdout (3 utilisations,
jamais une 4e), pas la recherche de stratégie elle-même.

Enregistré dans le registre des essais : `trials` id 32
(`ml_similar_situations_knn`), `test_metrics` rempli.
