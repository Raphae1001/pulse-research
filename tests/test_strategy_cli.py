from datetime import UTC, date, datetime

import pandas as pd

from pulse.strategy.cli import months_before, split_candidates
from pulse.strategy.signals import CandidateSignal


def test_months_before_handles_a_plain_month_subtraction():
    assert months_before(date(2026, 11, 3), 9) == date(2026, 2, 3)


def test_months_before_clamps_the_day_into_a_shorter_month():
    # 2026-03-31 minus 1 month: February 2026 has only 28 days.
    assert months_before(date(2026, 3, 31), 1) == date(2026, 2, 28)


def test_months_before_crosses_a_year_boundary():
    assert months_before(date(2024, 2, 3), 9) == date(2023, 5, 3)


def _candidate(ts: pd.Timestamp) -> CandidateSignal:
    return CandidateSignal(
        ts=ts, strategy="trend_pullback", direction="long",
        entry_price=100.0, stop_distance=1.0, reason="test",
    )


def test_split_candidates_drops_the_embargo_gap_from_both_sides():
    test_start = date(2024, 6, 1)
    before_embargo = pd.Timestamp(datetime(2024, 5, 28, tzinfo=UTC))  # > 2 days before
    inside_embargo = pd.Timestamp(datetime(2024, 5, 30, 12, tzinfo=UTC))  # within 2-day embargo
    at_test_start = pd.Timestamp(datetime(2024, 6, 1, tzinfo=UTC))
    after_test_start = pd.Timestamp(datetime(2024, 6, 5, tzinfo=UTC))

    candidates = [
        _candidate(before_embargo),
        _candidate(inside_embargo),
        _candidate(at_test_start),
        _candidate(after_test_start),
    ]

    validation, test = split_candidates(candidates, test_start=test_start, embargo_days=2)

    assert [c.ts for c in validation] == [before_embargo]
    assert [c.ts for c in test] == [at_test_start, after_test_start]


def test_split_candidates_with_no_candidates_in_range():
    validation, test = split_candidates([], test_start=date(2024, 6, 1), embargo_days=2)
    assert validation == []
    assert test == []
