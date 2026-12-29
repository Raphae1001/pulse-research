# Pré-enregistrement du protocole (avant tout calcul)

> Copie publiée : le nom du courtier et des libellés internes ont été retirés, et une phrase reformulée.
> Les règles du protocole sont inchangées. L'historique du dépôt privé, qui porte la date d'origine, n'est pas publié.

Écrit et commité le 2026-11-18, **avant** de lancer la moindre variante.
Aucune règle ci-dessous ne changera après avoir vu un résultat. Si une règle
doit changer, ce sera un nouveau document, jamais une modification
silencieuse de celui-ci.

## Variantes exactes, enregistrées avant test

### F.3 — 4 variantes de sortie (stop inchangé : 30% de la mise)

| Nom | Règle |
|---|---|
| `TP_1_67` | TP = 1.67× le stop (déjà utilisé dans les tests précédents) |
| `TP_2_00` | TP = 2.00× le stop |
| `TP_2_50` | TP = 2.50× le stop |
| `STOP_SUIVEUR` | Pas de TP fixe. Dès que le prix atteint +1R en faveur, le stop est remonté au prix d'entrée (breakeven). Sortie si le prix retombe sur ce stop remonté, sinon à la durée max (48 barres M5, inchangé). |

`STOP_SUIVEUR` est le même mécanisme que l'alerte "remonte ton stop au prix
d'entrée à +1R" prévue dans l'application -- ce test dit directement si cette règle
améliore l'espérance avant de la construire comme alerte live.

### F.4 — feature de spread horaire

Le spread observé par heure (`ctx_spread`, déjà dans `pulse.ml.context`,
agrégé par heure UTC) est une **feature**, pas une règle codée à la main :
inclus dans les 4 variantes ci-dessus, pas une variante séparée.

### F.2 — multi-instruments : **bloqué, pas dans ce lot**

Entraîner une version XAUUSD+NSXUSD avec l'instrument comme feature demande
les specs réelles du contrat du courtier pour NSXUSD (taille minimale, marge,
spread, horaires) -- la configuration du courtier ne contient que XAUUSD.
Sans ça, le stop/TP en $ pour NSXUSD serait une invention, pas une mesure --
contraire à la règle du projet : ne jamais inventer une information
manquante. **Les specs réelles NSXUSD sont nécessaires pour lancer F.2.**
Si/quand elles arrivent, F.2 sera un **nouveau lot**, avec sa propre
correction -- jamais ajouté après coup à celui-ci.

### Total du lot actuel

4 variantes de sortie × 3 familles de modèle (logistique, LightGBM, KNN,
inchangées) = **12 essais**. Chacun enregistré dans `trials`
qu'il passe ou non le critère.

## Schéma de validation

Walk-forward purgé avec embargo (`pulse.ml.validation`, inchangé) sur **2015-01-01 → 2026-02-16** (import histdata.com 2015-2022 en
cours, 2023-2026-02-16 déjà en base). Résultats ventilés par année.

Le **holdout 2026-02-17 → 2026-11-17 est consommé** (3e et dernière
utilisation) : il peut être montré à titre informatif dans un
rapport, mais **ne sert à aucune décision de sélection ou de promotion**
dans ce lot.

## Critère de réussite, chiffré, décidé maintenant

Un essai "passe" si **TOUTES** ces conditions sont vraies, sur la période de
validation 2015→2026-02-16 :

1. Espérance nette > 0
2. IC 95% **après correction de Bonferroni pour 12 essais**
   (seuil α = 0.05/12 ≈ 0.00417, donc IC à ~99.58%) exclut zéro (borne basse > 0)
3. Taux de réussite ≥ 45%
4. ≥ 300 trades
5. Espérance positive sur ≥ 60% des années couvertes par cet essai

## Règle d'arrêt

Si aucun des 12 essais ne passe les 5 conditions : je le dis sans
maquiller, je ne rajoute pas d'essai pour "sauver" le résultat, et je
propose 2-3 pistes (sans les lancer) : autre horizon de temps, filtre de
régime, instrument différent une fois les specs NSXUSD en main, ou paper
live seul comme seule validation restante.
