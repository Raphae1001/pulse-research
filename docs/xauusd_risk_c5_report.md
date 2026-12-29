# Controle du nouveau cadre de risque "mise" -- XAUUSD (2023-01-01 to 2026-02-09)

> Copie publiée : le nom du courtier et les montants en argent ont été retirés. Les résultats en R sont inchangés.
> Calculé avec les conditions réelles d'un courtier, qui ne sont pas dans ce dépôt.

- **Periode de validation uniquement** -- le holdout de 9 mois (2026-02-12 to 2026-11-12) n'est ni charge ni evalue ici ; ceci n'est PAS une tentative de Porte A, seulement un controle diagnostique de l'effet du nouveau cadre de risque sur le rejet/spread/reussite/esperance/Monte-Carlo.
- Stop = 30% de la marge, TP = 1.67x le stop, taille = toujours la taille minimale du courtier.
- Seuil Monte Carlo: perte cumulee >= un montant fixe sur 300 trades resample avec remise depuis l'echantillon observe.
- 15 essais reels au total pour XAUUSD (ecrits ce run) -- chaque strategie ci-dessous en ajoute un, meme sans toucher au holdout.

## trend_pullback

- Candidats bruts: 44887
- Rejetes: 42925 (95.6%)
  - position_already_open: 24215
  - max_positions_per_day: 12871
  - daily_loss_paused: 5463
  - macro_blackout: 238
  - outside_trading_hours: 112
  - insufficient_time_before_close: 16
  - incomplete_bar: 10
- Trades executes: 1962

- Taux de reussite (net apres couts): 43.2%
- Esperance nette (apres taxe): -0.1671R
- Part du spread en R: 0.1008R/trade
- Probabilite Monte Carlo de perdre ce montant sur 300 trades: 99.9%

## breakout_retest

- Candidats bruts: 12808
- Rejetes: 10927 (85.3%)
  - position_already_open: 5416
  - max_positions_per_day: 2934
  - daily_loss_paused: 2493
  - macro_blackout: 55
  - outside_trading_hours: 25
  - insufficient_time_before_close: 3
  - incomplete_bar: 1
- Trades executes: 1881

- Taux de reussite (net apres couts): 42.7%
- Esperance nette (apres taxe): -0.1788R
- Part du spread en R: 0.1009R/trade
- Probabilite Monte Carlo de perdre ce montant sur 300 trades: 99.9%

## volatility_expansion

- Candidats bruts: 2882
- Rejetes: 1137 (39.5%)
  - position_already_open: 797
  - daily_loss_paused: 190
  - max_positions_per_day: 100
  - macro_blackout: 27
  - outside_trading_hours: 10
  - insufficient_time_before_close: 7
  - incomplete_bar: 6
- Trades executes: 1745

- Taux de reussite (net apres couts): 41.7%
- Esperance nette (apres taxe): -0.1595R
- Part du spread en R: 0.1004R/trade
- Probabilite Monte Carlo de perdre ce montant sur 300 trades: 100.0%

