# XAUUSD -- Rapport par seuil de confiance

> Copie publiée : le nom du courtier et les montants en argent ont été retirés. Les résultats en R sont inchangés.
> Calculé avec les conditions réelles d'un courtier, qui ne sont pas dans ce dépôt.

**Date du run réel : 2026-11-17.** Période de validation : 2023-01-01 → 2026-02-14
(holdout de 9 mois, 2026-02-17 → 2026-11-17, **jamais chargé pour ce rapport**).
384 508 candidats ML labellisés (3 stratégies cœur + hypothèse macro + niveaux),
5 folds walk-forward purgés avec embargo de 2 jours (`pulse.ml.validation`).

Chaque variante ci-dessous (3 familles de modèle × 5 seuils) est enregistrée
dans le registre des essais (`trials`, ids 30-32) et compte dans la correction
du nombre d'essais.

**Le chiffre le plus important de ce rapport** : sur les 384 508 candidats,
seuls **14.3% touchent leur TP avant leur SL** (règle de risque actuelle :
stop = 30% de la mise, TP = 1.67× le stop). À ce ratio, il faudrait un taux
de réussite d'environ 37.5% pour être à l'équilibre brut (avant coûts) -- on
en est loin. C'est la cause racine de toutes les espérances négatives
ci-dessous, pas un problème spécifique à un modèle.

## Verdict, sans détour

**Aucun seuil, pour aucun des 3 modèles, ne clair la barre fixée**
(espérance nette > 0, IC 95 % entièrement au-dessus de zéro, taux de réussite
≥ 45 %, ≥ 100 trades, tout ça en VALIDATION -- jamais sur le holdout).

## logistic_baseline

| seuil | n trades | % TP | espérance R | IC95 R | clears_the_bar |
|---|---|---|---|---|---|
| 0.5 | 18 790 | 31.0% | -0.2592 | [-0.2748, -0.2441] | non |
| 0.6 | 12 522 | 30.4% | -0.2963 | [-0.3147, -0.2777] | non |
| 0.7 | 8 435  | 30.7% | -0.3003 | [-0.3206, -0.2787] | non |
| 0.8 | 6 105  | 30.9% | -0.2860 | [-0.3119, -0.2601] | non |
| 0.9 | 4 775  | 31.2% | -0.2940 | [-0.3243, -0.2638] | non |

Nettement négatif partout, et le taux de réussite (~31%) ne bouge presque pas
avec le seuil -- le modèle discrimine très peu.

## lightgbm_calibrated

| seuil | n trades | % TP | clears_the_bar |
|---|---|---|---|
| 0.5 - 0.9 | **0** | -- | non |

**Aucun trade sélectionné à aucun seuil -- confirmé légitime, pas un bug.**
Diagnostic : la probabilité calibrée (isotonique) de LightGBM, sur l'ensemble
des candidats testés hors échantillon, va de 0.3% à **44.1%** maximum (99.9e
percentile : 42.4%). Le modèle n'atteint jamais 50% de confiance -- ce qui
est honnête, pas défaillant : avec un taux de réussite de base de 14.3%,
aucune combinaison de features trouvée ne rend un candidat réellement plus
probable qu'improbable de toucher son TP. Un modèle mal calibré aurait pu
afficher une fausse confiance au-dessus de 50% ; celui-ci ne le fait pas.

Top 10 features (importance LightGBM, modèle unique ajusté sur toute la
période de validation, à titre informatif) :
1. ctx_minutes_since_macro_event
2. ctx_minutes_until_macro_event
3. ctx_hour_utc
4. h1_adx
5. h4_adx
6. h1_atr
7. h4_rsi
8. d1_adx
9. h4_macd_histogram
10. m15_adx

Note : les 3 features dominantes sont toutes du **contexte temporel/macro**,
pas de la structure de prix -- cohérent avec une espérance nette négative :
le modèle n'a pas trouvé de configuration de prix exploitable, seulement des
corrélations temporelles trop faibles pour être rentables après coûts.

## similar_situations_knn

| seuil | n trades | % TP | espérance R | IC95 R | clears_the_bar |
|---|---|---|---|---|---|
| 0.5 | 16 910 | 19.1% | -0.1717 | [-0.1848, -0.1584] | non |
| 0.6 | 9 183  | 19.5% | -0.1632 | [-0.1813, -0.1450] | non |
| 0.7 | 3 395  | 20.4% | -0.1454 | [-0.1759, -0.1149] | non |
| 0.8 | 1 711  | 20.6% | -0.1551 | [-0.1976, -0.1130] | non |
| 0.9 | 417    | 20.1% | -0.1870 | [-0.2680, -0.0995] | non |

Négatif partout, mais la direction est maintenant cohérente (taux de réussite
qui monte globalement avec le seuil) -- corrigé le 2026-11-17 : le modèle
calculait ses "plus proches voisins" sur des features brutes, non
standardisées (un ADX 0-100 et un booléen 0/1 mélangés sans mise à l'échelle),
ce qui rendait la notion de "voisin" quasiment arbitraire. Même corrigé,
l'espérance reste négative.

## Conclusion

Les 3 familles de modèles, avec les features actuelles (prix + calendrier
macro uniquement, sans actualités/réseaux sociaux),
**ne trouvent pas de configuration rentable après coûts** sur
2023-2026 en validation. Rien n'est maquillé : le résultat est net, cohérent
entre les 3 approches, et la feature-importance suggère que le signal de prix
pur est insuffisant -- le contexte temporel/macro domine sans pour autant
produire une espérance positive.

Le holdout de 9 mois (2026-02-17 → 2026-11-17) reste intact, comme prévu.
