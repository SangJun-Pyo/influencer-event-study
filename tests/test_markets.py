"""Korean market rules: t0 by the 15:30 KST close, entry by the 09:00 KST open,
market-model index by listing market. US defaults are covered by the other tests."""

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from study.events import KR, US, Mention, build_events, event_day, market_index
from study.strategy import KR_COSTS, PriceBook, Rule, Signal, entry_day, simulate

# Mon 2026-09-21 .. Thu 09-24 (Chuseok holidays from 09-24 in this toy calendar), Mon 09-28
DAYS = [date(2026, 9, d) for d in (21, 22, 23, 28, 29)]


def _kst(d: int, h: int, m: int = 0) -> datetime:
    return (
        datetime(2026, 9, d, h - 9, m, tzinfo=UTC)
        if h >= 9
        else datetime(2026, 9, d - 1, h + 15, m, tzinfo=UTC)
    )


def test_kr_event_day_uses_1530_kst_close() -> None:
    assert event_day(_kst(21, 15, 29), DAYS, KR) == date(2026, 9, 21)
    assert event_day(_kst(21, 15, 30), DAYS, KR) == date(2026, 9, 22)
    assert event_day(_kst(23, 20), DAYS, KR) == date(2026, 9, 28)  # holidays skipped
    assert event_day(_kst(22, 8), DAYS, KR) == date(2026, 9, 22)  # morning broadcast
    # the same instant is a different US event day
    assert event_day(_kst(21, 15, 30), DAYS, US) == date(2026, 9, 21)


def test_kr_entry_is_first_0900_kst_open_after_the_post() -> None:
    assert entry_day(_kst(22, 8, 59), DAYS, KR) == date(2026, 9, 22)
    assert entry_day(_kst(22, 9, 0), DAYS, KR) == date(2026, 9, 23)


def test_build_events_with_kr_market() -> None:
    m = Mention("v1", "005930.KS", _kst(21, 16), "thesis", "positive", "high", "v1#1")
    (e,), _ = build_events([m], DAYS, 15, KR)
    assert e.t0 == date(2026, 9, 22)


def test_market_index_by_listing_suffix() -> None:
    assert market_index("005930.KS") == "^KS11"
    assert market_index("196170.KQ") == "^KQ11"
    with pytest.raises(ValueError):
        market_index("NVDA")


def test_simulate_uses_each_symbols_own_benchmark_and_kr_costs() -> None:
    idx = pd.to_datetime(DAYS)

    def frame(px: list[float]) -> pd.DataFrame:
        return pd.DataFrame(
            {"Open": px, "Close": px, "Adj Close": px, "Volume": [100] * len(px)}, index=idx
        )

    book = PriceBook(
        {"A.KQ": frame([10, 11, 11, 11, 11]), "^KS11": frame([1, 1, 1, 1, 1]),
         "^KQ11": frame([1, 2, 2, 2, 2])},
        DAYS, index_symbols={"^KS11", "^KQ11"},
    )  # fmt: skip
    sig = Signal("A.KQ", DAYS[0], _kst(21, 8), "A#1", 0.0, 0.0)
    t = simulate([sig], [Rule("R1", 2, None, 1)], book, market_index, KR_COSTS, KR)
    row = t.iloc[0]
    assert row["entry_date"] == "2026-09-21"
    assert row["gross"] == pytest.approx(0.10)
    assert row["net"] == pytest.approx(0.10 - 0.0025)
    assert row["benchmark"] == pytest.approx(1.0)  # KOSDAQ, not KOSPI
