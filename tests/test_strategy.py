from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from study.eventstudy import EventWindow, analyze_event
from study.strategy import (
    KR_COSTS,
    US_COSTS,
    Costs,
    PriceBook,
    Rule,
    Signal,
    choose_rule,
    close_signals,
    entry_day,
    max_drawdown,
    net_return,
    period_of,
    placebo_means,
    simulate,
    summarize,
)

# Mon 2026-11-23 .. Fri 2026-12-04, Thanksgiving 11-26 closed. EST = UTC-5.
DAYS = [date(2026, 11, d) for d in (23, 24, 25, 27, 30)] + [date(2026, 12, d) for d in (1, 2, 3, 4)]


def _utc(d: int, h: int, m: int = 0, month: int = 11) -> datetime:
    return datetime(2026, month, d, h, m, tzinfo=UTC)


# --- entry time: first Open strictly after the post -------------------------------------


def test_pre_open_post_enters_same_day_open() -> None:
    assert entry_day(_utc(24, 14, 29), DAYS) == date(2026, 11, 24)  # 09:29 ET


def test_post_at_or_after_open_enters_next_day() -> None:
    assert entry_day(_utc(24, 14, 30), DAYS) == date(2026, 11, 25)  # 09:30 ET exactly
    assert entry_day(_utc(24, 18, 0), DAYS) == date(2026, 11, 25)  # 13:00 ET


def test_after_close_post_enters_next_day() -> None:
    assert entry_day(_utc(24, 21, 30), DAYS) == date(2026, 11, 25)  # 16:30 ET
    assert entry_day(_utc(25, 4, 0), DAYS) == date(2026, 11, 25)  # 23:00 ET of 11-24


def test_weekend_and_holiday_post_enters_next_trading_day() -> None:
    assert entry_day(_utc(28, 15), DAYS) == date(2026, 11, 30)  # Saturday
    assert entry_day(_utc(26, 15), DAYS) == date(2026, 11, 27)  # Thanksgiving
    assert entry_day(_utc(4, 22, month=12), DAYS) is None  # after the last day


# --- prices -------------------------------------------------------------------------------


def _frame(opens, closes, adj, vol=None) -> pd.DataFrame:
    idx = pd.to_datetime(DAYS[: len(opens)])
    vol = vol if vol is not None else [100] * len(opens)
    return pd.DataFrame(
        {"Open": opens, "Close": closes, "Adj Close": adj, "Volume": vol}, index=idx
    )


def test_adjusted_open_is_scaled_by_adj_close_over_close() -> None:
    df = _frame([10.0, 21.0], [20.0, 22.0], [10.0, 11.0])
    book = PriceBook({"X": df}, DAYS[:2], index_symbols=set())
    assert book.adj_open["X"][0] == pytest.approx(5.0)  # 10 * 10/20
    assert book.adj_open["X"][1] == pytest.approx(10.5)
    # open-to-close on day 1 with adjusted prices: 11 / 10.5 - 1 (same as raw 22/21 - 1)
    assert book.hold_return("X", 1, 1) == pytest.approx(22.0 / 21.0 - 1)
    # entry day 0 open, exit day 1 close: adjusted only (raw would give 22/10 - 1)
    assert book.hold_return("X", 0, 2) == pytest.approx(11.0 / 5.0 - 1)


def test_zero_volume_or_missing_price_gives_no_trade() -> None:
    df = _frame([10.0, 10.0, 10.0], [10.0, 10.0, 10.0], [10.0, 10.0, 10.0], vol=[100, 0, 100])
    book = PriceBook({"X": df}, DAYS[:3], index_symbols=set())
    assert np.isnan(book.hold_return("X", 1, 1))
    assert np.isnan(book.hold_return("X", 0, 2))
    assert np.isnan(book.hold_return("X", 2, 5))  # beyond data
    assert book.hold_return("X", 0, 3) == pytest.approx(0.0)  # only entry and exit days matter


# --- costs and direction -----------------------------------------------------------------


def test_costs_are_subtracted_once_per_side() -> None:
    assert net_return(0.10, US_COSTS) == pytest.approx(0.10 - 0.0020)
    assert net_return(0.10, Costs(buy_bp=0, sell_bp=25)) == pytest.approx(0.0975)
    assert KR_COSTS.sell_bp == 25 and US_COSTS.buy_bp == 10 and US_COSTS.sell_bp == 10


def _signal(sym: str, t0: date, posted: datetime, ar0: float = 0.0, av0: float = 0.0) -> Signal:
    return Signal(sym, t0, posted, f"{sym}-{t0}", ar0, av0)


def test_short_return_is_positive_when_price_falls() -> None:
    # entry t0+1 open 10 (adj), exit 5 days later at close 9 -> short gross +10%
    n = len(DAYS)
    opens = [10.0] * n
    closes = [10.0] * n
    closes[5] = 9.0
    df = _frame(opens, closes, closes)
    book = PriceBook({"X": df, "^GSPC": _frame(opens, opens, opens)}, DAYS, index_symbols={"^GSPC"})
    sig = _signal("X", DAYS[0], _utc(23, 22), ar0=0.08)
    fade = Rule("R3", hold=5, threshold=0.05, direction=-1)
    t = simulate([sig], [fade], book, "^GSPC", US_COSTS)
    row = t.iloc[0]
    assert row["entry_date"] == DAYS[1].isoformat() and row["exit_date"] == DAYS[5].isoformat()
    assert row["gross"] == pytest.approx(0.10)
    assert row["net"] == pytest.approx(0.098)
    assert row["benchmark"] == pytest.approx(0.0)
    # below the threshold: no trade
    quiet = _signal("X", DAYS[0], _utc(23, 22), ar0=0.01)
    assert simulate([quiet], [fade], book, "^GSPC", US_COSTS).empty


def test_r1_uses_post_time_and_r2_waits_for_close_of_t0() -> None:
    n = len(DAYS)
    px = [10.0 + i for i in range(n)]
    df = _frame(px, px, px)
    book = PriceBook({"X": df, "^GSPC": _frame(px, px, px)}, DAYS, index_symbols={"^GSPC"})
    pre_open = _signal("X", DAYS[1], _utc(24, 13), av0=1.0)  # 08:00 ET -> t0 = entry = 11-24
    r1 = Rule("R1", hold=1, threshold=None, direction=1)
    r2 = Rule("R2", hold=1, threshold=0.5, direction=1)
    t = simulate([pre_open], [r1, r2], book, "^GSPC", US_COSTS).set_index("rule")
    assert t.loc[r1.key, "entry_date"] == DAYS[1].isoformat()
    assert t.loc[r2.key, "entry_date"] == DAYS[2].isoformat()


# --- no look-ahead ------------------------------------------------------------------------


def _series(n: int = 200, seed: int = 3):
    rng = np.random.default_rng(seed)
    mkt = pd.Series(rng.normal(0, 0.01, n))
    stock = 0.001 + 1.2 * mkt + pd.Series(rng.normal(0, 0.01, n))
    vol = pd.Series(rng.integers(1000, 2000, n).astype(float))
    return stock, mkt, vol


def test_close_signals_match_event_study_and_ignore_later_data() -> None:
    w = EventWindow()
    stock, mkt, vol = _series()
    t0 = 150
    ar0, av0 = close_signals(stock, mkt, vol, t0, w)
    res = analyze_event(stock, mkt, vol, t0, w)
    assert ar0 == pytest.approx(res.ar[0]) and av0 == pytest.approx(res.av[0])
    later = stock.copy(), vol.copy()
    later[0].iloc[t0 + 1 :] = 0.5
    later[1].iloc[t0 + 1 :] = 1e9
    assert close_signals(later[0], mkt, later[1], t0, w) == (ar0, av0)


def test_abnormal_volume_baseline_uses_estimation_window_only() -> None:
    w = EventWindow()
    stock, mkt, vol = _series()
    t0 = 150
    _, av0 = close_signals(stock, mkt, vol, t0, w)
    gap = vol.copy()
    gap.iloc[t0 + w.est_end + 1 : t0] = 1e9  # days -20..-1 are not in the baseline
    assert close_signals(stock, mkt, gap, t0, w)[1] == av0
    est = vol.copy()
    est.iloc[t0 + w.est_start] = 1e9
    assert close_signals(stock, mkt, est, t0, w)[1] != av0


# --- train / test split, selection ---------------------------------------------------------


def test_period_is_decided_by_t0() -> None:
    assert period_of(date(2026, 6, 4)) == "train"
    assert period_of(date(2026, 9, 30)) == "train"
    assert period_of(date(2026, 10, 1)) == "test"
    assert period_of(date(2026, 6, 3)) is None


def test_trade_period_follows_t0_not_entry() -> None:
    days = [date(2026, 9, 29), date(2026, 9, 30), date(2026, 10, 1), date(2026, 10, 2)]
    px = [10.0, 10.0, 11.0, 12.0]
    idx = pd.to_datetime(days)
    df = pd.DataFrame({"Open": px, "Close": px, "Adj Close": px, "Volume": [1] * 4}, index=idx)
    book = PriceBook({"X": df, "^GSPC": df}, days, index_symbols={"^GSPC"})
    sig = Signal("X", days[1], datetime(2026, 9, 30, 21, 30, tzinfo=UTC), "k", 0.0, 1.0)
    t = simulate([sig], [Rule("R2", 1, 0.0, 1)], book, "^GSPC", US_COSTS)
    assert t.iloc[0]["entry_date"] == "2026-10-01" and t.iloc[0]["period"] == "train"


def test_choose_rule_looks_at_train_only() -> None:
    summary = pd.DataFrame(
        [
            {"rule": "A", "period": "train", "trades": 20, "mean_net": 0.01},
            {"rule": "A", "period": "test", "trades": 20, "mean_net": 0.50},
            {"rule": "B", "period": "train", "trades": 20, "mean_net": 0.02},
            {"rule": "B", "period": "test", "trades": 20, "mean_net": -0.50},
            {"rule": "C", "period": "train", "trades": 3, "mean_net": 0.90},  # too few trades
        ]
    )
    assert choose_rule(summary, min_trades=10) == "B"


# --- placebo, metrics ---------------------------------------------------------------------


def test_placebo_is_deterministic_for_a_seed() -> None:
    cands = [np.array([0.01, 0.02, -0.03, 0.04]), np.array([0.0, -0.01, 0.05])]
    a = placebo_means(cands, draws=200, seed=7)
    b = placebo_means(cands, draws=200, seed=7)
    c = placebo_means(cands, draws=200, seed=8)
    assert a.shape == (200,)
    assert np.array_equal(a, b) and not np.array_equal(a, c)


def test_max_drawdown_of_compounded_curve() -> None:
    assert max_drawdown(np.array([0.10, -0.50, 0.20])) == pytest.approx(0.5)
    assert max_drawdown(np.array([0.10, 0.10])) == pytest.approx(0.0)


def test_summarize_reports_net_and_benchmark_adjusted() -> None:
    trades = pd.DataFrame(
        {
            "rule": ["A"] * 3,
            "period": ["train"] * 3,
            "direction": [1] * 3,
            "net": [0.02, -0.01, 0.05],
            "benchmark": [0.01, 0.0, 0.01],
            "bench_adj": [0.01, -0.01, 0.04],
            "exit_date": ["2026-07-01", "2026-07-02", "2026-07-03"],
            "entry_date": ["2026-06-30", "2026-07-01", "2026-07-02"],
            "symbol": ["X", "Y", "Z"],
        }
    )
    s = summarize(trades).iloc[0]
    assert s["trades"] == 3
    assert s["mean_net"] == pytest.approx(0.02)
    assert s["median_net"] == pytest.approx(0.02)
    assert s["share_positive"] == pytest.approx(2 / 3)
    assert s["mean_bench_adj"] == pytest.approx(0.04 / 3)
    assert s["sum_net"] == pytest.approx(0.06)
    assert s["compounded"] == pytest.approx(1.02 * 0.99 * 1.05 - 1)
