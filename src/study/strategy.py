"""Rule-based hypothetical trading simulation on mention events (가상 시뮬레이션, 투자 권유 아님).

This is the course's "algorithm" step. Nothing here trades; it replays the frozen
price files. ADR 0009: study outputs may say 수익률, every table and figure carries
the disclaimer, and no person or channel is ranked.

Rules (signal = positive thesis first-mention events of the main sample):
- Entry must be implementable: the first regular-session Open strictly after the
  post (`entry_day`). A post before 09:30 New York time on a trading day enters at
  that day's Open; a post at or after 09:30, after the close or on a closed day
  enters at the next trading day's Open.
- R1: long at the entry Open, hold `hold` trading days, exit at the Close of the
  last day (hold=1 is open-to-close of the entry day).
- R2: like R1, but only when day-0 abnormal volume > threshold. Abnormal volume is
  log(1+volume_t0) minus the estimation-window mean, both known at the close of t0,
  so entry is the Open of t0+1.
- R3 (hypothetical short, "fade"): short at the Open of t0+1 when the day-0
  abnormal return > threshold, cover at the Close after `hold` days.
- Prices: adjusted throughout. The adjusted Open is Open x (Adj Close / Close) of
  the same day, so entry and exit both use the Adj Close scale; raw and adjusted
  prices are never mixed. Days with zero volume, or a missing or non-positive
  price, cannot be entry or exit days (the trade is skipped, nothing is filled).
- Costs: per side, subtracted from the simple trade return (buy + sell, once each,
  for longs and shorts alike).
- Period: by t0 (train 2026-06-04..2026-09-30, test 2026-10-01..end). The rule is
  chosen on train only; test is out-of-sample.
"""

from __future__ import annotations

import bisect
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

import numpy as np
import pandas as pd
from scipy import stats

from study.events import US, Market
from study.eventstudy import EventWindow

DISCLAIMER = "가상 시뮬레이션, 투자 권유 아님"
PERIODS: dict[str, tuple[date, date | None]] = {
    "train": (date(2026, 6, 4), date(2026, 9, 30)),
    "test": (date(2026, 10, 1), None),
}
MIN_TRAIN_TRADES = 20  # a rule picked on a handful of trades says little
PLACEBO_DRAWS = 1000
PLACEBO_SEED = 20261210
PLACEBO_EXCLUDE = (-5, 10)  # days around any thesis post on the symbol: not "non-event"


@dataclass(frozen=True)
class Costs:
    buy_bp: float
    sell_bp: float

    @property
    def round_trip(self) -> float:
        return (self.buy_bp + self.sell_bp) / 1e4


US_COSTS = Costs(buy_bp=10.0, sell_bp=10.0)
KR_COSTS = Costs(buy_bp=0.0, sell_bp=25.0)  # tax + fee on the sell side (for later KR sources)


@dataclass(frozen=True)
class Rule:
    name: str  # R1 | R2 | R3
    hold: int
    threshold: float | None
    direction: int  # +1 long, -1 short

    @property
    def key(self) -> str:
        if self.name == "R1":
            return f"R1_h{self.hold}"
        var = "av" if self.name == "R2" else "ar"
        return f"{self.name}_h{self.hold}_{var}{self.threshold:g}"

    @property
    def waits_for_close(self) -> bool:
        return self.name in ("R2", "R3")


HOLDS = (1, 5, 10)
RULES: list[Rule] = (
    [Rule("R1", h, None, 1) for h in HOLDS]
    + [Rule("R2", h, thr, 1) for h in HOLDS for thr in (0.0, 0.25, 0.5, 1.0)]
    + [Rule("R3", 5, thr, -1) for thr in (0.02, 0.05, 0.10)]
)


@dataclass(frozen=True)
class Signal:
    symbol: str
    t0: date
    posted_at_utc: datetime
    key: str  # event row_key
    ar0: float  # day-0 abnormal return (market model, estimation window only)
    av0: float  # day-0 abnormal log volume (estimation-window baseline)


def entry_day(ts: datetime, days: list[date], market: Market = US) -> date | None:
    """First trading day whose regular-session Open is strictly after `ts`."""
    local = ts.astimezone(market.tz)
    d = local.date()
    i = bisect.bisect_left(days, d)
    if i < len(days) and days[i] == d and local.time() < market.open:
        return d
    j = bisect.bisect_right(days, d)
    return days[j] if j < len(days) else None


def period_of(t0: date) -> str | None:
    for name, (a, b) in PERIODS.items():
        if t0 >= a and (b is None or t0 <= b):
            return name
    return None


def net_return(gross: float, costs: Costs) -> float:
    return gross - costs.round_trip


def close_signals(
    stock_ret: pd.Series, mkt_ret: pd.Series, volume: pd.Series, t0: int, w: EventWindow
) -> tuple[float, float]:
    """(day-0 abnormal return, day-0 abnormal log volume) from data up to the close of t0.

    The series are cut at t0 before anything is computed, so later data cannot leak in.
    Same formulas as `eventstudy.analyze_event`.
    """
    s = stock_ret.iloc[: t0 + 1].to_numpy(dtype=float)
    m = mkt_ret.iloc[: t0 + 1].to_numpy(dtype=float)
    v = np.log1p(volume.iloc[: t0 + 1].to_numpy(dtype=float))
    if t0 + w.est_start < 0:
        return float("nan"), float("nan")
    est = slice(t0 + w.est_start, t0 + w.est_end + 1)
    y, x = s[est], m[est]
    ok = ~(np.isnan(y) | np.isnan(x))
    if ok.sum() < w.min_est:
        return float("nan"), float("nan")
    beta, alpha = np.polyfit(x[ok], y[ok], 1)
    ar0 = float(s[t0] - (alpha + beta * m[t0]))
    lv_est = v[est][~np.isnan(v[est])]
    av0 = float(v[t0] - lv_est.mean())
    return ar0, av0


class PriceBook:
    """Adjusted open/close arrays on one trading calendar (position = day index)."""

    def __init__(
        self, prices: dict[str, pd.DataFrame], days: list[date], index_symbols: set[str]
    ) -> None:
        self.days = days
        self.pos = {d: i for i, d in enumerate(days)}
        idx = pd.DatetimeIndex(pd.to_datetime(days))
        self.adj_open: dict[str, np.ndarray] = {}
        self.adj_close: dict[str, np.ndarray] = {}
        self.valid: dict[str, np.ndarray] = {}
        for sym, df in prices.items():
            df = df.reindex(idx)
            o, c, a = (df[k].to_numpy(dtype=float) for k in ("Open", "Close", "Adj Close"))
            ok = (o > 0) & (c > 0) & (a > 0)
            if sym not in index_symbols:
                ok &= df["Volume"].to_numpy(dtype=float) > 0
            with np.errstate(invalid="ignore", divide="ignore"):
                self.adj_open[sym] = o * a / c
            self.adj_close[sym] = a
            self.valid[sym] = ok

    def hold_returns(self, sym: str, hold: int) -> np.ndarray:
        """Gross long return for an entry at each day's Open, exit at Close hold-1 days later."""
        n = len(self.days)
        out = np.full(n, np.nan)
        if sym not in self.valid or hold > n:
            return out
        e = np.arange(n - hold + 1)
        x = e + hold - 1
        ok = self.valid[sym][e] & self.valid[sym][x]
        r = self.adj_close[sym][x] / self.adj_open[sym][e] - 1
        out[e] = np.where(ok, r, np.nan)
        return out

    def hold_return(self, sym: str, entry: int, hold: int) -> float:
        if entry < 0 or entry + hold - 1 >= len(self.days) or sym not in self.valid:
            return float("nan")
        x = entry + hold - 1
        if not (self.valid[sym][entry] and self.valid[sym][x]):
            return float("nan")
        return float(self.adj_close[sym][x] / self.adj_open[sym][entry] - 1)


def _entry_index(sig: Signal, rule: Rule, book: PriceBook, market: Market) -> int | None:
    if rule.waits_for_close:
        return book.pos[sig.t0] + 1
    d = entry_day(sig.posted_at_utc, book.days, market)
    return None if d is None else book.pos[d]


def _triggered(sig: Signal, rule: Rule) -> bool:
    if rule.name == "R1":
        return True
    assert rule.threshold is not None
    value = sig.av0 if rule.name == "R2" else sig.ar0
    return bool(np.isfinite(value) and value > rule.threshold)


def simulate(
    signals: list[Signal],
    rules: list[Rule],
    book: PriceBook,
    bench: str | Callable[[str], str],
    costs: Costs,
    market: Market = US,
) -> pd.DataFrame:
    """One row per trade. Skipped trades are counted in `.attrs["skipped"]`.

    `bench` is one index for every symbol, or a function symbol -> index (KR: the
    index of the symbol's listing market).
    """
    bench_of = bench if callable(bench) else (lambda _s, b=bench: b)
    rows, skipped = [], Counter[str]()
    for rule in rules:
        for sig in signals:
            if not _triggered(sig, rule):
                continue
            period = period_of(sig.t0)
            e = _entry_index(sig, rule, book, market)
            if period is None or e is None or e + rule.hold - 1 >= len(book.days):
                skipped["beyond_data"] += 1
                continue
            gross_long = book.hold_return(sig.symbol, e, rule.hold)
            bench_ret = book.hold_return(bench_of(sig.symbol), e, rule.hold)
            if np.isnan(gross_long) or np.isnan(bench_ret):
                skipped["no_price"] += 1
                continue
            gross = rule.direction * gross_long
            net = net_return(gross, costs)
            rows.append(
                {"rule": rule.key, "rule_name": rule.name, "hold": rule.hold,
                 "threshold": rule.threshold, "direction": rule.direction,
                 "symbol": sig.symbol, "event": sig.key, "t0": sig.t0.isoformat(),
                 "posted_at_utc": sig.posted_at_utc.isoformat(), "period": period,
                 "entry_date": book.days[e].isoformat(),
                 "exit_date": book.days[e + rule.hold - 1].isoformat(),
                 "ar0": sig.ar0, "av0": sig.av0, "gross": gross, "net": net,
                 "benchmark": bench_ret, "bench_adj": net - rule.direction * bench_ret}
            )  # fmt: skip
    df = pd.DataFrame(rows)
    df.attrs["skipped"] = dict(skipped)
    return df


def max_drawdown(returns: np.ndarray) -> float:
    """Largest peak-to-trough fall of the compounded curve prod(1 + r), starting at 1."""
    eq = np.concatenate([[1.0], np.cumprod(1 + np.asarray(returns, dtype=float))])
    peak = np.maximum.accumulate(eq)
    return float(np.max(1 - eq / peak))


def _ordered(trades: pd.DataFrame) -> pd.DataFrame:
    return trades.sort_values(["exit_date", "entry_date", "symbol"], kind="mergesort")


def summarize(trades: pd.DataFrame) -> pd.DataFrame:
    """Metrics per rule x period. The curves take trades in exit-date order, equal weight."""
    rows = []
    for (rule, period), g in trades.groupby(["rule", "period"], sort=True):
        r = _ordered(g)["net"].to_numpy(dtype=float)
        n = len(r)
        sd = float(np.std(r, ddof=1)) if n > 1 else float("nan")
        t = float(np.mean(r) / (sd / np.sqrt(n))) if n > 1 and sd > 0 else float("nan")
        rows.append(
            {"rule": rule, "period": period, "trades": n,
             "mean_net": float(np.mean(r)), "median_net": float(np.median(r)),
             "share_positive": float(np.mean(r > 0)),
             "mean_benchmark": float(g["benchmark"].mean()),
             "mean_bench_adj": float(g["bench_adj"].mean()),
             "t_net": t, "p_t_net": float(2 * stats.t.sf(abs(t), n - 1)) if np.isfinite(t)
             else float("nan"),
             "sum_net": float(r.sum()), "compounded": float(np.prod(1 + r) - 1),
             "max_drawdown": max_drawdown(r)}
        )  # fmt: skip
    return pd.DataFrame(rows)


def choose_rule(summary: pd.DataFrame, min_trades: int = MIN_TRAIN_TRADES) -> str | None:
    """Highest train mean net return among rules with enough train trades. Test is not read."""
    train = summary[(summary["period"] == "train") & (summary["trades"] >= min_trades)]
    if train.empty:
        return None
    best = train.sort_values(["mean_net", "rule"], ascending=[False, True], kind="mergesort")
    return str(best.iloc[0]["rule"])


def placebo_means(candidates: list[np.ndarray], draws: int, seed: int | list[int]) -> np.ndarray:
    """Mean trade return of `draws` random portfolios: one draw per trade from its candidates."""
    rng = np.random.default_rng(seed)
    cols = [rng.choice(c, size=draws) for c in candidates]
    return np.column_stack(cols).mean(axis=1)


def placebo_candidates(
    trades: pd.DataFrame,
    book: PriceBook,
    blocked: dict[str, set[int]],
    period: str,
    costs: Costs,
) -> list[np.ndarray]:
    """Per trade: net returns of the same symbol, hold and direction entered on non-event days.

    Non-event day: inside the same period, with valid entry and exit prices, and not within
    PLACEBO_EXCLUDE trading days of any thesis post (any stance) on that symbol by the source.
    """
    a, b = PERIODS[period]
    in_period = np.array([d >= a and (b is None or d <= b) for d in book.days])
    cache: dict[tuple[str, int, int], np.ndarray] = {}
    out = []
    for sym, hold, direction in trades[["symbol", "hold", "direction"]].itertuples(index=False):
        k = (sym, int(hold), int(direction))
        if k not in cache:
            r = direction * book.hold_returns(sym, int(hold)) - costs.round_trip
            ok = in_period & np.isfinite(r)
            for i in blocked.get(sym, ()):
                ok[i] = False
            cache[k] = r[ok]
        out.append(cache[k])  # may be empty: the caller drops that trade from the comparison
    return out


def blocked_days(t0_positions: dict[str, list[int]], n: int) -> dict[str, set[int]]:
    lo, hi = PLACEBO_EXCLUDE
    return {
        s: {i + k for i in pos for k in range(lo, hi + 1) if 0 <= i + k < n}
        for s, pos in t0_positions.items()
    }
