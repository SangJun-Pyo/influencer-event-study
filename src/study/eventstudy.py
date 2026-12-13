"""Market-model event study: abnormal returns, abnormal volume, tests.

All series are aligned on one trading calendar and indexed by position, so
`t0` is the integer position of the event day. Missing values are never
filled: an event whose event window has a missing return is excluded, and an
event with too little estimation history is excluded (both are counted).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import stats


@dataclass(frozen=True)
class EventWindow:
    est_start: int = -120
    est_end: int = -21
    win_start: int = -5
    win_end: int = 10
    min_est: int = 60


@dataclass
class EventResult:
    ok: bool
    reason: str = ""
    alpha: float = float("nan")
    beta: float = float("nan")
    sigma: float = float("nan")
    n_est: int = 0
    ar: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))
    av: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))


def analyze_event(
    stock_ret: pd.Series,
    mkt_ret: pd.Series,
    volume: pd.Series,
    t0: int,
    w: EventWindow,
) -> EventResult:
    n = len(stock_ret)
    if t0 + w.win_end >= n:
        return EventResult(False, "window_beyond_data")
    if t0 + w.est_start < 0:
        return EventResult(False, "short_estimation")
    est = slice(t0 + w.est_start, t0 + w.est_end + 1)
    y = stock_ret.iloc[est].to_numpy(dtype=float)
    x = mkt_ret.iloc[est].to_numpy(dtype=float)
    ok = ~(np.isnan(y) | np.isnan(x))
    if ok.sum() < w.min_est:
        return EventResult(False, "short_estimation")
    beta, alpha = np.polyfit(x[ok], y[ok], 1)
    resid = y[ok] - (alpha + beta * x[ok])
    sigma = float(np.sqrt((resid**2).sum() / (ok.sum() - 2)))

    win = slice(t0 + w.win_start, t0 + w.win_end + 1)
    rel = range(w.win_start, w.win_end + 1)
    yw = stock_ret.iloc[win].to_numpy(dtype=float)
    xw = mkt_ret.iloc[win].to_numpy(dtype=float)
    if np.isnan(yw).any() or np.isnan(xw).any():
        return EventResult(False, "missing_window")
    ar = pd.Series(yw - (alpha + beta * xw), index=list(rel))

    lv = np.log1p(volume.to_numpy(dtype=float))
    lv_est = lv[est][~np.isnan(lv[est])]
    av = pd.Series(lv[win] - lv_est.mean(), index=list(rel))
    return EventResult(True, "", float(alpha), float(beta), sigma, int(ok.sum()), ar, av)


@dataclass
class Aggregate:
    n: int
    aar: pd.Series
    caar: pd.Series
    aav: pd.Series
    car_tests: pd.DataFrame
    av_tests: pd.DataFrame


def _tests(values: np.ndarray) -> dict:
    n = len(values)
    mean = float(np.mean(values)) if n else float("nan")
    if n < 2:
        return {"n": n, "mean": mean, "median": mean, "t": float("nan"), "p_t": float("nan"),
                "p_wilcoxon": float("nan"), "share_positive": float("nan")}  # fmt: skip
    sd = float(np.std(values, ddof=1))
    t = mean / (sd / np.sqrt(n)) if sd > 0 else float("nan")
    p_t = float(2 * stats.t.sf(abs(t), n - 1)) if sd > 0 else float("nan")
    p_w = float(stats.wilcoxon(values).pvalue) if np.any(values != 0) else float("nan")
    return {
        "n": n,
        "mean": mean,
        "median": float(np.median(values)),
        "t": float(t),
        "p_t": p_t,
        "p_wilcoxon": p_w,
        "share_positive": float(np.mean(values > 0)),
    }


def aggregate(results: list[EventResult], windows: list[tuple[int, int]]) -> Aggregate:
    good = [r for r in results if r.ok]
    if not good:
        empty = pd.Series(dtype=float)
        return Aggregate(0, empty, empty, empty, pd.DataFrame(), pd.DataFrame())
    ar = pd.DataFrame([r.ar for r in good])
    av = pd.DataFrame([r.av for r in good])
    aar = ar.mean()
    car_rows, av_rows = {}, {}
    for a, b in windows:
        key = f"[{a},{b}]"
        car_rows[key] = _tests(ar.loc[:, a:b].sum(axis=1).to_numpy())
        av_rows[key] = _tests(av.loc[:, a:b].mean(axis=1).to_numpy())
    return Aggregate(
        n=len(good),
        aar=aar,
        caar=aar.cumsum(),
        aav=av.mean(),
        car_tests=pd.DataFrame(car_rows).T,
        av_tests=pd.DataFrame(av_rows).T,
    )
