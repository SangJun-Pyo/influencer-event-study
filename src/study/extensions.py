"""Follow-up analyses added after the submitted results (2026-12-13).

These write new tables only; every table of the submitted run is unchanged.

1. Credibility (direction match rate, ADR 0017) with a placebo baseline. The web computes
   the same rate from car_tests.csv; here it is recomputed per event, and a baseline is
   drawn from the same symbols on non-event days, because a 10-day abnormal change is not
   positive exactly half the time.
2. Matched control: each positive thesis event against stocks that rose about as much in
   the 5 days before t0 but were not mentioned by the source. Asks whether the drop after
   the mention is also seen in stocks with the same run-up.
3. Views (Korean videos): does the reaction grow with a video's view count?
4. Posting time: posts before the open or after the close leave the whole t0 session after
   the post; posts during the session do not.

All results are associations, not causal effects.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from study.events import Event, Market
from study.eventstudy import EventResult, EventWindow, _tests, analyze_event
from study.strategy import PERIODS, PLACEBO_EXCLUDE
from study.structure import verified_files

EXT_WINDOWS = [(-5, -1), (0, 0), (0, 5), (0, 10), (1, 10)]
CRED_WINDOW = (0, 10)
CRED_DRAWS = 1000
CRED_SEED = 20261213
Z95 = 1.959964
MATCH_K = 5
MIN_COMPARE = 5  # fewer events in a slot: no between-slot comparison
MATCH_GROUP = "thesis_positive"
SAMPLE_START = PERIODS["train"][0]  # first collected post (2026-06-04)


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n == 0:
        return (math.nan, math.nan)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (centre - half, centre + half)


def car(res: EventResult, a: int, b: int) -> float:
    return float(res.ar.loc[a:b].sum())


@dataclass
class ResultCache:
    """Market-model results for (symbol, t) pairs, computed once per run and market."""

    ret: dict
    vol: dict
    index_of: Callable[[str], str]
    w: EventWindow
    _memo: dict = field(default_factory=dict)

    def get(self, symbol: str, t: int) -> EventResult | None:
        key = (symbol, t)
        if key not in self._memo:
            res = analyze_event(self.ret[symbol], self.ret[self.index_of(symbol)],
                                self.vol[symbol], t, self.w)  # fmt: skip
            self._memo[key] = res if res.ok else None
        return self._memo[key]


def sample_positions(day_list: list[date], w: EventWindow) -> range:
    """Trading-day positions inside the collection period whose full window is in the data."""
    first = next(i for i, d in enumerate(day_list) if d >= SAMPLE_START)
    return range(max(first, -w.est_start), len(day_list) - w.win_end)


def blocked(positions: dict[str, list[int]], lo: int, hi: int) -> dict[str, set[int]]:
    return {s: {i + k for i in pos for k in range(lo, hi + 1)} for s, pos in positions.items()}


def _pairs(
    events: list[Event], cache: ResultCache, days_pos: dict
) -> list[tuple[Event, EventResult]]:
    out = []
    for e in events:
        if e.symbol in cache.ret:
            res = cache.get(e.symbol, days_pos[e.t0])
            if res is not None:
                out.append((e, res))
    return out


# --- 1. credibility with a placebo baseline -----------------------------------------------


def credibility(
    groups: dict[str, list[Event]],
    cache: ResultCache,
    days_pos: dict,
    positions: range,
    thesis_pos: dict[str, list[int]],
    seed: list[int],
) -> pd.DataFrame:
    a, b = CRED_WINDOW
    block = blocked(thesis_pos, *PLACEBO_EXCLUDE)
    rows: list[dict] = []
    per_stance: dict[str, list[tuple[bool, np.ndarray]]] = {}
    for stance, g, sign in (
        ("positive", "thesis_positive", 1),
        ("negative", "thesis_negative", -1),
    ):
        items = []
        for e, res in _pairs(groups.get(g, []), cache, days_pos):
            match = sign * car(res, a, b) > 0
            cand = []
            for t in positions:
                if t in block.get(e.symbol, ()):
                    continue
                r = cache.get(e.symbol, t)
                if r is not None:
                    cand.append(sign * car(r, a, b) > 0)
            items.append((match, np.array(cand, dtype=bool)))
        per_stance[stance] = items
    rng = np.random.default_rng(seed)
    for label, items in (("all", per_stance["positive"] + per_stance["negative"]),
                         ("positive", per_stance["positive"]),
                         ("negative", per_stance["negative"])):  # fmt: skip
        n = len(items)
        k = sum(m for m, _ in items)
        lo, hi = wilson(k, n)
        usable = [c for _, c in items if len(c)]
        if usable:
            baseline = float(np.mean([c.mean() for c in usable]))
            draws = np.column_stack([rng.choice(c, size=CRED_DRAWS) for c in usable]).mean(axis=1)
            rate = k / n
            p_lo, p_hi = (float(x) for x in np.quantile(draws, [0.025, 0.975]))
            share_ge = float(np.mean(draws >= rate))
            share_le = float(np.mean(draws <= rate))
        else:
            baseline = p_lo = p_hi = share_ge = share_le = math.nan
        rows.append({
            "stance": label, "window": f"[{a},{b}]", "n": n, "matches": k,
            "rate": k / n if n else math.nan, "ci_low": lo, "ci_high": hi,
            "placebo_n_events": len(usable), "placebo_baseline": baseline,
            "placebo_p025": p_lo, "placebo_p975": p_hi,
            "placebo_share_at_or_above": share_ge, "placebo_share_at_or_below": share_le,
        })  # fmt: skip
    return pd.DataFrame(rows)


# --- 2. matched control by run-up ---------------------------------------------------------


MATCH_SPECS = {"nearest": None, "caliper_2pp": 0.02}  # spec -> max |CAR[-5,-1] gap|


def matched_control(
    events: list[Event],
    cache: ResultCache,
    days_pos: dict,
    universe: list[str],
    mention_pos: dict[str, list[int]],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per event: up to MATCH_K stocks on the same market index with the nearest CAR[-5,-1].

    nearest: always the MATCH_K nearest. caliper_2pp: only controls whose CAR[-5,-1] is within
    2%p of the event's; events without any such control are left out.
    """
    block = blocked(mention_pos, -20, 10)  # not named by the source around t0, in any role
    keys = [f"[{a},{b}]" for a, b in EXT_WINDOWS]
    acc = {sp: {k: [] for k in keys} for sp in MATCH_SPECS}
    ev_rows = []
    for e, res in _pairs(events, cache, days_pos):
        t = days_pos[e.t0]
        idx = cache.index_of(e.symbol)
        pre = car(res, -5, -1)
        cands = []
        for s in universe:
            if s == e.symbol or cache.index_of(s) != idx or t in block.get(s, ()):
                continue
            r = cache.get(s, t)
            if r is not None:
                cands.append((abs(car(r, -5, -1) - pre), s, r))
        cands.sort(key=lambda x: (x[0], x[1]))
        for spec, cal in MATCH_SPECS.items():
            pool = cands if cal is None else [c for c in cands if c[0] <= cal]
            chosen = pool[:MATCH_K]
            if (cal is None and len(chosen) < MATCH_K) or not chosen:
                continue
            row = {"spec": spec, "symbol": e.symbol, "t0": e.t0.isoformat(),
                   "row_key": e.row_key, "controls": " ".join(s for _, s, _ in chosen)}  # fmt: skip
            for a, b in EXT_WINDOWS:
                key = f"[{a},{b}]"
                ev = car(res, a, b)
                ct = float(np.mean([car(r, a, b) for _, _, r in chosen]))
                row[f"car_{key}"], row[f"control_{key}"] = ev, ct
                acc[spec][key].append((ev, ct))
            ev_rows.append(row)
    tests = []
    for spec in MATCH_SPECS:
        for key in keys:
            pairs = np.array(acc[spec][key]).reshape(-1, 2)
            t = _tests(pairs[:, 0] - pairs[:, 1])
            tests.append({"spec": spec, "window": key, "n": t["n"],
                          "event_mean": float(pairs[:, 0].mean()) if len(pairs) else math.nan,
                          "control_mean": float(pairs[:, 1].mean()) if len(pairs) else math.nan,
                          "diff_mean": t["mean"], "diff_median": t["median"], "t": t["t"],
                          "p_t": t["p_t"], "p_wilcoxon": t["p_wilcoxon"]})  # fmt: skip
    return pd.DataFrame(tests), pd.DataFrame(ev_rows)


# --- 3. views (Korean videos) -------------------------------------------------------------


def video_views(raw: Path) -> pd.DataFrame:
    """View count of every saved video and its age (days) when the count was read."""
    files = verified_files(raw)
    manifest = json.loads((raw / "MANIFEST.json").read_text(encoding="utf-8"))
    fetched = {f["path"]: f.get("fetched_at_utc") for f in manifest["files"]}
    rows = []
    for rel in sorted(k for k in files if k.startswith("info/")):
        info = json.loads(files[rel])
        if info.get("view_count") is None or not fetched.get(rel):
            continue
        age = (datetime.fromisoformat(fetched[rel]).timestamp() - info["timestamp"]) / 86400
        rows.append({"post_id": info["id"], "views": int(info["view_count"]),
                     "age_days": max(age, 1.0)})  # fmt: skip
    return pd.DataFrame(rows)


def _ols(y: np.ndarray, X: np.ndarray, names: list[str]) -> list[dict]:
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    dof = len(y) - X.shape[1]
    s2 = float(resid @ resid) / dof
    se = np.sqrt(np.diag(s2 * np.linalg.inv(X.T @ X)))
    return [
        {
            "term": n,
            "coef": float(b),
            "se": float(s),
            "t": float(b / s),
            "p": float(2 * stats.t.sf(abs(b / s), dof)),
        }
        for n, b, s in zip(names, beta, se, strict=True)
    ]


def views_tables(
    events: list[Event], cache: ResultCache, days_pos: dict, views: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """High vs low attention by view count adjusted for video age, and a regression."""
    v = views.assign(log_views=np.log(views["views"]), log_age=np.log(views["age_days"]))
    X = np.column_stack([np.ones(len(v)), v["log_age"]])
    beta, *_ = np.linalg.lstsq(X, v["log_views"].to_numpy(), rcond=None)
    v["views_adj"] = v["log_views"] - X @ beta  # views relative to videos of the same age
    by_id = v.set_index("post_id")
    rows = []
    for e, res in _pairs(events, cache, days_pos):
        if e.post_id not in by_id.index:
            continue
        x = by_id.loc[e.post_id]
        rows.append({"log_views": x["log_views"], "log_age": x["log_age"],
                     "views_adj": x["views_adj"], "av_0": float(res.av.loc[0]),
                     **{f"[{a},{b}]": car(res, a, b) for a, b in EXT_WINDOWS}})  # fmt: skip
    df = pd.DataFrame(rows)
    if len(df) < 10:
        return pd.DataFrame(), pd.DataFrame()
    high = df["views_adj"] >= df["views_adj"].median()
    tests = []
    for col in [f"[{a},{b}]" for a, b in EXT_WINDOWS] + ["av_0"]:
        h, lo_ = df.loc[high, col].to_numpy(), df.loc[~high, col].to_numpy()
        th, tl = _tests(h), _tests(lo_)
        welch = stats.ttest_ind(h, lo_, equal_var=False)
        mw = stats.mannwhitneyu(h, lo_, alternative="two-sided")
        tests.append(
            {"measure": col, "n_high": th["n"], "mean_high": th["mean"], "p_high": th["p_t"],
             "n_low": tl["n"], "mean_low": tl["mean"], "p_low": tl["p_t"],
             "diff": th["mean"] - tl["mean"], "p_welch": float(welch.pvalue),
             "p_mannwhitney": float(mw.pvalue)}
        )  # fmt: skip
    reg = []
    Xr = np.column_stack([np.ones(len(df)), df["log_views"], df["log_age"]])
    for col in ["[0,0]", "[0,10]", "av_0"]:
        for r in _ols(df[col].to_numpy(), Xr, ["const", "log_views", "log_age"]):
            reg.append({"measure": col, "n": len(df), **r})
    return pd.DataFrame(tests), pd.DataFrame(reg)


# --- 4. posting time ----------------------------------------------------------------------


def posting_slot(ts: datetime, t0: date, market: Market) -> str:
    local = ts.astimezone(market.tz)
    if local.date() != t0:
        return "after_close"  # after the close or on a closed day: t0 is the next session
    return "before_open" if local.time() < market.open else "during_session"


def posting_time_tests(
    events: list[Event], cache: ResultCache, days_pos: dict, market: Market
) -> pd.DataFrame:
    slots: dict[str, dict[str, list[float]]] = {}
    for e, res in _pairs(events, cache, days_pos):
        s = posting_slot(e.posted_at_utc, e.t0, market)
        whole = "whole_session_after" if s != "during_session" else "during_session_all"
        for key in (s, whole):
            d = slots.setdefault(key, {})
            for a, b in EXT_WINDOWS:
                d.setdefault(f"[{a},{b}]", []).append(car(res, a, b))
            d.setdefault("av_0", []).append(float(res.av.loc[0]))
    rows = []
    order = ["before_open", "during_session", "after_close", "whole_session_after"]
    for slot in [s for s in order if s in slots]:
        for measure, vals in slots[slot].items():
            t = _tests(np.array(vals))
            row = {"slot": slot, "measure": measure, **{k: t[k] for k in
                   ("n", "mean", "median", "t", "p_t", "p_wilcoxon")}}  # fmt: skip
            row["diff_vs_during"] = row["p_welch_vs_during"] = math.nan
            if slot == "whole_session_after" and "during_session_all" in slots:
                other = np.array(slots["during_session_all"][measure])
                arr = np.array(vals)
                ok = len(other) >= MIN_COMPARE and len(arr) >= MIN_COMPARE
                row["diff_vs_during"] = float(arr.mean() - other.mean()) if ok else math.nan
                welch = stats.ttest_ind(arr, other, equal_var=False) if ok else None
                row["p_welch_vs_during"] = float(welch.pvalue) if welch is not None else math.nan
            rows.append(row)
    return pd.DataFrame(rows)
