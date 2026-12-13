import numpy as np
import pandas as pd
import pytest

from study.eventstudy import EventWindow
from study.flows import INVESTORS, abnormal_net_buying, flow_tables

W = EventWindow(est_start=-30, est_end=-11, win_start=-2, win_end=3, min_est=10)


def _flows(n: int, spike_at: int | None = None) -> pd.DataFrame:
    """Value 1000 a day; individuals net +10 (1%) every day, +110 (11%) on the spike day."""
    idx = pd.RangeIndex(n)
    indiv = np.full(n, 10.0)
    if spike_at is not None:
        indiv[spike_at] = 110.0
    return pd.DataFrame({"value": 1000.0, "net_indiv": indiv, "net_foreign": -indiv,
                         "net_inst": 0.0}, index=idx)  # fmt: skip


def test_abnormal_net_buying_is_the_ratio_minus_its_estimation_mean() -> None:
    f = _flows(60, spike_at=40)
    a = abnormal_net_buying(f, 40, W)
    assert a is not None
    assert list(a.index) == [-2, -1, 0, 1, 2, 3]
    assert a.loc[0, "net_indiv"] == pytest.approx(0.10)  # 11% - 1%
    assert a.loc[1, "net_indiv"] == pytest.approx(0.0)
    assert a.loc[0, "net_foreign"] == pytest.approx(-0.10)
    assert (a["net_inst"] == 0).all()


def test_zero_value_days_are_missing_not_zero() -> None:
    f = _flows(60)
    f.loc[39, "value"] = 0.0  # a halt inside the window
    assert abnormal_net_buying(f, 40, W) is None  # missing window day: event excluded


def test_short_history_excludes_the_event() -> None:
    assert abnormal_net_buying(_flows(60), 15, W) is None


def test_flow_tables_aggregate_by_day_and_window() -> None:
    days = list(pd.date_range("2026-01-01", periods=60).date)
    flows = {
        "AAA.KS": _flows(60, spike_at=40).set_axis(days),
        "BBB.KQ": _flows(60, 45).set_axis(days),
    }
    events = pd.DataFrame({"symbol": ["AAA.KS", "BBB.KQ", "CCC.KS"],
                           "t0": [days[40].isoformat(), days[45].isoformat(), days[40].isoformat()],
                           "included": [True, True, True]})  # fmt: skip
    by_day, tests, n = flow_tables({"g": events}, flows, days, W, [(0, 0), (-2, -1)])
    assert n == {"g": {"events": 3, "with_flows": 2}}  # CCC has no flow file
    d0 = by_day[(by_day.group == "g") & (by_day.day == 0)].set_index("investor")
    assert d0.loc["net_indiv", "mean"] == pytest.approx(0.10)
    t = tests[(tests.group == "g") & (tests.window == "[0,0]")].set_index("investor")
    assert t.loc["net_indiv", "n"] == 2 and t.loc["net_indiv", "mean"] == pytest.approx(0.10)
    assert set(tests.investor) == set(INVESTORS)
