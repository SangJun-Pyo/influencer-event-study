"""Investor net buying around Korean events (DataGuide, 2026-12-12).

For each investor group k (individuals, foreigners, institutions) and trading day t:
    ratio_k,t = net buying_k,t / trading value_t    (원 / 원; missing when value is 0)
    abnormal_k,t = ratio_k,t - mean(ratio_k over the estimation window)
The estimation window and event window are the price event study's own, and the events are
the same included events (same symbols, same day 0). Missing values are never filled: an
event with a missing day in its window, or too little estimation history, is left out.
The three groups need not sum to zero (other investors, rounding), so each is tested alone.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from study.eventstudy import EventWindow, _tests

INVESTORS = ("net_indiv", "net_foreign", "net_inst")


def abnormal_net_buying(flows: pd.DataFrame, t0: int, w: EventWindow) -> pd.DataFrame | None:
    """Rows: event days win_start..win_end; columns: INVESTORS. None if the event is left out."""
    n = len(flows)
    if t0 + w.win_end >= n or t0 + w.est_start < 0:
        return None
    value = flows["value"].to_numpy(dtype=float)
    value = np.where(value > 0, value, np.nan)
    est = slice(t0 + w.est_start, t0 + w.est_end + 1)
    win = slice(t0 + w.win_start, t0 + w.win_end + 1)
    out = {}
    for k in INVESTORS:
        r = flows[k].to_numpy(dtype=float) / value
        e = r[est][~np.isnan(r[est])]
        if len(e) < w.min_est or np.isnan(r[win]).any():
            return None
        out[k] = r[win] - e.mean()
    return pd.DataFrame(out, index=list(range(w.win_start, w.win_end + 1)))


def flow_tables(
    groups: dict[str, pd.DataFrame],
    flows: dict[str, pd.DataFrame],
    day_list: list[date],
    w: EventWindow,
    windows: list[tuple[int, int]],
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """By-day means and window tests of abnormal net buying for each group's included events."""
    by_day, tests, counts = [], [], {}
    idx = pd.Index(day_list)
    pos = {d: i for i, d in enumerate(day_list)}
    for g, ev in groups.items():
        inc = ev[ev["included"]] if len(ev) else ev
        res = []
        for sym, t0 in zip(inc["symbol"], inc["t0"], strict=True):
            f = flows.get(sym)
            d0 = date.fromisoformat(str(t0))
            if f is None or d0 not in pos:
                continue
            a = abnormal_net_buying(f.reindex(idx), pos[d0], w)
            if a is not None:
                res.append(a)
        counts[g] = {"events": len(inc), "with_flows": len(res)}
        if not res:
            continue
        for k in INVESTORS:
            m = np.vstack([a[k].to_numpy() for a in res])
            for j, day in enumerate(res[0].index):
                t = _tests(m[:, j])
                by_day.append({"group": g, "investor": k, "day": int(day), "n": t["n"],
                               "mean": t["mean"], "p_t": t["p_t"]})  # fmt: skip
            for a0, b0 in windows:
                cols = [j for j, d in enumerate(res[0].index) if a0 <= d <= b0]
                t = _tests(m[:, cols].sum(axis=1))
                tests.append({"group": g, "investor": k, "window": f"[{a0},{b0}]", **t})
    return pd.DataFrame(by_day), pd.DataFrame(tests), counts
