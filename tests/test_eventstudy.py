import numpy as np
import pandas as pd
import pytest

from study.eventstudy import EventWindow, aggregate, analyze_event

W = EventWindow(est_start=-120, est_end=-21, win_start=-5, win_end=10, min_est=60)


def _market(n: int = 200, seed: int = 1) -> pd.Series:
    rng = np.random.default_rng(seed)
    return pd.Series(rng.normal(0.0005, 0.01, n))


def _stock(mkt: pd.Series, alpha: float, beta: float, t0: int, shock: float, seed: int = 2):
    rng = np.random.default_rng(seed)
    r = alpha + beta * mkt + rng.normal(0, 0.002, len(mkt))
    r.iloc[t0] += shock
    return r


def test_market_model_recovers_beta_and_isolates_shock() -> None:
    mkt = _market()
    t0 = 150
    stock = _stock(mkt, 0.0002, 1.5, t0, shock=0.05)
    vol = pd.Series(np.full(len(mkt), 1000.0))
    res = analyze_event(stock, mkt, vol, t0, W)
    assert res.ok
    assert res.beta == pytest.approx(1.5, abs=0.05)
    assert res.ar[0] == pytest.approx(0.05, abs=0.01)
    assert abs(res.ar[3]) < 0.01
    assert list(res.ar.index) == list(range(-5, 11))


def test_volume_spike_gives_positive_abnormal_volume() -> None:
    mkt = _market()
    t0 = 150
    vol = pd.Series(np.full(len(mkt), 1000.0))
    vol.iloc[t0] = 5000.0
    res = analyze_event(_stock(mkt, 0, 1, t0, 0), mkt, vol, t0, W)
    assert res.av[0] == pytest.approx(np.log(5001) - np.log(1001), abs=1e-9)
    assert res.av[1] == pytest.approx(0.0, abs=1e-9)


def test_missing_window_return_excludes_event_without_filling() -> None:
    mkt = _market()
    stock = _stock(mkt, 0, 1, 150, 0)
    stock.iloc[152] = np.nan
    res = analyze_event(stock, mkt, pd.Series(np.ones(len(mkt))), 150, W)
    assert not res.ok and res.reason == "missing_window"


def test_short_estimation_history_is_excluded() -> None:
    mkt = _market()
    stock = _stock(mkt, 0, 1, 150, 0)
    stock.iloc[:110] = np.nan  # only ~20 estimation days left
    res = analyze_event(stock, mkt, pd.Series(np.ones(len(mkt))), 150, W)
    assert not res.ok and res.reason == "short_estimation"


def test_event_too_close_to_data_end_is_excluded() -> None:
    mkt = _market()
    res = analyze_event(_stock(mkt, 0, 1, 195, 0), mkt, pd.Series(np.ones(200)), 195, W)
    assert not res.ok and res.reason == "window_beyond_data"


def test_aggregate_tests_car_across_events() -> None:
    mkt = _market(300)
    results = []
    for k in range(30):
        stock = _stock(mkt, 0, 1, 200, shock=0.03, seed=100 + k)
        results.append(analyze_event(stock, mkt, pd.Series(np.ones(300)), 200, W))
    agg = aggregate(results, windows=[(0, 0), (-5, -1)])
    day0 = agg.car_tests.loc["[0,0]"]
    assert day0["n"] == 30
    assert day0["mean"] == pytest.approx(0.03, abs=0.005)
    assert day0["p_t"] < 0.001 and day0["p_wilcoxon"] < 0.001
    pre = agg.car_tests.loc["[-5,-1]"]
    assert pre["p_t"] > 0.01
    assert list(agg.caar.index) == list(range(-5, 11))


def test_zero_volume_day_is_missing_not_a_price() -> None:
    from study.pipeline import returns_and_volume

    days = pd.DatetimeIndex(
        pd.to_datetime(["2026-06-04", "2026-06-05", "2026-06-08", "2026-06-09"])
    )
    stock = pd.DataFrame(
        {"Adj Close": [1.0, 1.1, 39.0, 39.0], "Volume": [100, 100, 500, 0]}, index=days
    )
    idx = pd.DataFrame({"Adj Close": [10.0, 10.1, 10.2, 10.3], "Volume": [0, 0, 0, 0]}, index=days)
    ret, vol = returns_and_volume({"X": stock, "^GSPC": idx}, days, {"^GSPC"})
    assert np.isnan(ret["X"].iloc[3]) and np.isnan(vol["X"].iloc[3])
    assert ret["X"].iloc[2] == pytest.approx(39.0 / 1.1 - 1)
    assert ret["^GSPC"].iloc[3] == pytest.approx(10.3 / 10.2 - 1)  # index volume is not used
