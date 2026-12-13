from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from study.events import KR, US, Event
from study.eventstudy import EventWindow
from study.extensions import (
    ResultCache,
    credibility,
    matched_control,
    posting_slot,
    posting_time_tests,
    wilson,
)

W = EventWindow()
N = 220


def _ev(symbol: str, t: int, stance: str = "positive", hour: int = 18) -> Event:
    posted = datetime(2026, 1, 1, hour, tzinfo=UTC)
    return Event(symbol, date.fromordinal(700000 + t), f"p{symbol}{t}", f"{symbol}#{t}", posted,
                 "thesis", stance, "high")  # fmt: skip


def _setup(shocks: dict[str, dict[int, float]], symbols: list[str]):
    rng = np.random.default_rng(7)
    mkt = pd.Series(rng.normal(0, 0.01, N))
    ret = {"^IDX": mkt}
    vol = {"^IDX": pd.Series(np.full(N, 1.0))}
    for i, s in enumerate(symbols):
        r = mkt + pd.Series(np.random.default_rng(i).normal(0, 0.002, N))
        for t, x in shocks.get(s, {}).items():
            r.iloc[t] += x
        ret[s] = r
        vol[s] = pd.Series(np.full(N, 1000.0))
    days_pos = {date.fromordinal(700000 + t): t for t in range(N)}
    return ResultCache(ret, vol, lambda s: "^IDX", W), days_pos


def test_wilson_matches_the_web_formula() -> None:
    lo, hi = wilson(46, 90)
    assert (round(lo, 3), round(hi, 3)) == (0.410, 0.612)  # Serenity in ADR 0017
    assert np.isnan(wilson(0, 0)[0])


def test_posting_slot_by_local_session() -> None:
    t0 = date(2026, 9, 8)
    assert posting_slot(datetime(2026, 9, 8, 12, tzinfo=UTC), t0, US) == "before_open"  # 08:00 NY
    assert posting_slot(datetime(2026, 9, 8, 15, tzinfo=UTC), t0, US) == "during_session"
    assert posting_slot(datetime(2026, 9, 7, 22, tzinfo=UTC), t0, US) == "after_close"
    assert posting_slot(datetime(2026, 9, 8, 2, tzinfo=UTC), t0, KR) == "during_session"  # 11:00
    assert posting_slot(datetime(2026, 9, 7, 9, tzinfo=UTC), t0, KR) == "after_close"  # 18:00


def test_credibility_counts_direction_and_draws_a_baseline() -> None:
    up = {t: 0.08 for t in (150, 160, 170)}
    cache, days_pos = _setup({"A": up, "B": {150: -0.08}}, ["A", "B"])
    groups = {"thesis_positive": [_ev("A", 150), _ev("A", 170)],
              "thesis_negative": [_ev("B", 150, "negative")]}  # fmt: skip
    df = credibility(groups, cache, days_pos, range(140, 200), {"A": [150, 170], "B": [150]}, [1])
    row = df.set_index("stance").loc["all"]
    assert (row["n"], row["matches"]) == (3, 3)
    assert row["rate"] == 1.0
    assert 0 < row["placebo_baseline"] < 1  # non-event days of the same symbols
    assert row["placebo_n_events"] == 3


def test_matched_control_picks_same_run_up_and_skips_named_stocks() -> None:
    # A rose before t0 and fell after; C rose the same and kept it; B was named by the source
    shocks = {"A": {148: 0.05, 152: -0.06}, "B": {148: 0.05}, "C": {148: 0.05}}
    cache, days_pos = _setup(shocks, ["A", "B", "C", "D", "E", "F", "G"])
    tests, ev = matched_control([_ev("A", 150)], cache, days_pos, ["A", "B", "C", "D", "E", "F", "G"],
                                {"A": [150], "B": [150]})  # fmt: skip
    cal = ev[ev["spec"] == "caliper_2pp"].iloc[0]
    assert cal["controls"] == "C"  # only C is within 2%p, B is excluded
    near = ev[ev["spec"] == "nearest"].iloc[0]
    assert near["controls"].split()[0] == "C" and "B" not in near["controls"].split()
    diff = tests.set_index(["spec", "window"]).loc[("caliper_2pp", "[0,10]"), "diff_mean"]
    assert diff == pytest.approx(-0.06, abs=0.02)


def test_posting_time_needs_five_events_to_compare() -> None:
    cache, days_pos = _setup({}, ["A"])
    evs = [_ev("A", t, hour=22) for t in range(140, 146)]  # after the US close
    df = posting_time_tests(evs, cache, days_pos, US)
    assert set(df["slot"]) == {"after_close", "whole_session_after"}
    assert df["p_welch_vs_during"].isna().all()
