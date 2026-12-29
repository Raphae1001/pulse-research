# Pre-backtest verification — XAUUSD (2026-11-07)

Two checks requested before the real backtest. **Check 1 initially failed; fixed and now
passes.** Check 2 passes. The real backtest has been run — see
[docs/xauusd_backtest_report.md](xauusd_backtest_report.md).

## Update (2026-11-07, after the fix)

Root cause confirmed and fixed: `csv_importer.py` now localizes histdata.com timestamps with
real `America/New_York` DST rules instead of a fixed EST offset. Deleted and
re-imported all 1.21M CSV-sourced M1 rows for XAUUSD, then discovered and fixed a second bug while
rebuilding the derived timeframes: `aggregate_range` only ever upserted freshly-computed buckets
and never deleted ones whose underlying M1 data had moved — leaving ~13k stale M5 bars (and
proportionally many on M15/H1/H4/D1) at the old, wrong timestamps. Also found
and fixed a third bug while building the backtest runner: `signals.mid_ohlc` produced `NaN` for
any bid-only (ask=None) bar — i.e. nearly the entire 2023–mid-2026 CSV-covered range — so every
strategy silently generated zero signals there; now falls back to the bid price when ask isn't
observed.

Re-ran check 1 after the fix: **best shift = 0, median deviation = $0.00** (was $5.45). Gate passes.

## Check 1 — CSV vs Dukascopy consistency (July–Oct 2026 overlap, 102,023 compared minutes)

| shift (min added to CSV ts) | n | mean \|diff\| | median \|diff\| | p95 \|diff\| | max \|diff\| |
|---|---|---|---|---|---|
| -60 | 101,963 | 0.47616 | **0.00000** | 2.76090 | 47.82900 |
| -2 | 102,021 | 7.45656 | 5.38000 | 21.23000 | 99.04000 |
| -1 | 102,022 | 7.49509 | 5.42000 | 21.33985 | 100.21000 |
| **0** | 102,023 | 7.49899 | **5.45000** | 21.45810 | 100.75000 |
| +1 | 102,023 | 7.62374 | 5.50000 | 21.61000 | 100.31000 |
| +2 | 102,023 | 7.71401 | 5.58000 | 21.72000 | 102.40000 |
| +60 | 102,023 | 11.22103 | 8.37000 | 30.63000 | 120.16000 |

- Mean signed diff at shift=0 (CSV − Dukascopy): **+0.10961** (negligible — the bug is not a signed bias, it's alignment).
- **Best shift: −60 minutes**, with median deviation collapsing from **$5.45 → $0.00**.
- Gate (best shift = 0 **and** median < $0.30): **FAIL** — best shift is −60min, not 0.

### Diagnosis

This is not noise. A clean, nearly-exact match appears exactly at a 1-hour shift, which is the
signature of a DST bug, not random cross-source disagreement. `csv_importer.py` currently assumes
histdata.com timestamps are constant EST (UTC−5, no DST) year-round
(`HISTDATA_UTC_OFFSET = timedelta(hours=5)`, per their FAQ). July–October is Northern-hemisphere
summer: if the exchange-time convention histdata.com actually uses for this instrument *does*
observe DST (EDT = UTC−4) in summer, our fixed +5h conversion would land every summer timestamp
one hour **too early relative to true local time → one hour too late relative to UTC** —
exactly the direction and size of the gap measured here (CSV needs to be shifted **back** 60min to
line up with Dukascopy/true UTC).

This means every CSV-sourced bar from spring-to-fall DST periods across 2023–2026 is likely
mistimed by exactly one hour, while winter months (when EST and the fixed assumption agree) are
probably fine — consistent with the earlier acceptance of this source being based on an
all-year-blended statistic that averaged a correct half of the year against a wrong half.

### Follow-up: per-month breakdown (requested 2026-11-07)

Ran the same shift search separately on each of the 4 overlap files instead of pooled, to rule out
one bad file skewing the pooled result:

| month | n | median @ shift=0 | median @ shift=-60 | best shift |
|---|---|---|---|---|
| 2026-07 | 13,799 | $5.28 | **$0.00** | -60min |
| 2026-08 | 29,279 | $6.74 | **$0.00** | -60min |
| 2026-09 | 28,947 | $6.55 | **$0.00** | -60min |
| 2026-10 | 29,998 | $3.36 (mean $5.18) | **$0.00** (mean $1.64) | -60min |

All four independent months show the identical signature — this rules out a single corrupted file
and confirms the bug is systematic across the whole tested window.

### Root cause, confirmed

Re-checked histdata.com's own FAQ directly: *"The timezone of all data is: Eastern Standard Time
(EST) time-zone WITHOUT Day Light Savings adjustments."* — i.e. they claim a **constant UTC-5**
offset year-round, which is exactly what `csv_importer.HISTDATA_UTC_OFFSET = timedelta(hours=5)`
implements.

July–October 2026 is entirely inside US Daylight Saving Time (DST starts 2026-03-08, ends
2026-11-01). If histdata.com's files are, in practice, timestamped in **actual US Eastern local
time** (EST in winter, EDT = UTC-4 in summer) rather than the constant EST their FAQ describes —
a discrepancy several other users of this free dataset have reported for other instrument/period
combinations — then our fixed +5h conversion is correct in winter and exactly 1 hour off in summer,
in the direction and magnitude measured here. Dukascopy's own M1 feed is UTC-timestamped (the
standard, widely-relied-on assumption for that source), so the far more likely explanation is on
the free CSV side, not Dukascopy's.

**Practical implication**: this would affect every CSV-sourced bar during US DST months
(roughly mid-March through early November) across 2023–2026 — the large majority of the calendar
year — while winter months (mid-Nov–early March) are likely correctly timed already. This has not
been verified for winter months directly (no Dukascopy data exists for any winter 2023–2025 period
to cross-check against), so it remains a strong, well-corroborated hypothesis rather than a fully
proven fact for every month.

The fix is described in the update at the top of this document.

## Check 2 — Missing minutes & incomplete-bar signal suppression

### Missing minutes by year and source (full 2023–2026 range)

| year | expected | dukascopy | csv | missing | missing % |
|---|---|---|---|---|---|
| 2023 | 374,400 | 0 | 308,752 | 67,805 | 18.110% |
| 2024 | 377,280 | 0 | 355,592 | 25,035 | 6.636% |
| 2025 | 375,840 | 0 | 353,951 | 25,206 | 6.707% |
| 2026 | 318,240 | 132,480 | 192,166 | 17,104 | 5.375% |

2023 is the outlier (18.1% vs ~6-7% for 2024-2026) — worth a closer look before trusting that year
equally, independent of the DST question above.

### Missing % by UTC hour

Concentrated almost entirely around the Friday-evening/weekend-reopen boundary, as already flagged
as a known simplification in `quality.py`'s docstring (weekends excluded by calendar date, not by
real market hours, so the few hours either side of the real close/reopen show up as "missing"
even though the market was legitimately shut):

| hour | missing % | hour | missing % |
|---|---|---|---|
| 00 | 6.4% | 12 | 7.2% |
| 01–09 | 1.3–1.6% | 13 | 6.1% |
| 10 | 3.0% | 14 | 7.6% |
| 11 | 7.0% | 15–20 | 6.2–9.8% |
| | | **21** | **15.9%** |
| | | **22** | **87.3%** |
| | | **23** | **24.0%** |

### Incomplete-bar flagging (M5 <4/5, M15 <12/15 underlying M1 minutes) — implemented and run

New code: `pulse.marketdata.completeness` (bar-completeness detection, reusable for live trading
later, not just this check) + wired into `evaluate_candidates_with_risk`/`run_strategy_with_risk`
(`pulse/strategy/backtest.py`) as a new `incomplete_bars` parameter — any candidate on a flagged bar
is rejected with reason `"incomplete_bar"` *before* any other check, so it never consumes a daily
slot. Counted via `rejection_counts_by_reason`.

Ran the real signal generators (all 3 strategies) over the full XAUUSD 2023–2026 history, both on
M5/H1 and M15/H4 trigger/filter pairs:

| trigger/filter | real bars | incomplete (among real bars) | raw signals (3 strategies) | discarded for incomplete bar |
|---|---|---|---|---|
| M5 / H1 | 268,674 | 66 (0.025%) | 6,144 | **0** |
| M15 / H4 | 89,565 | 32 (0.036%) | 2,254 | **0** |

Most of the "missing M1 minutes" from check 2's first half manifest as **fully absent** M5/M15
buckets (clean gaps, excluded from the trigger series entirely, mostly the weekend-boundary hours
above) rather than **partially-filled** ones — so very few real aggregate bars are
"incomplete-but-present" in the first place, and none of those few happen to coincide with any
strategy's trigger condition in this history. Gate 2 passes cleanly; this is a real, reusable
safeguard now in place regardless.
