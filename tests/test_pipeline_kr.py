"""Korean source through the pipeline on synthetic data: KRX mapping, 15:30 KST t0,
KOSPI/KOSDAQ market model by listing market, KR costs in the simulation."""

import json
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from study.collect.frozen import FrozenStore, dumps
from study.collect.krx import collect_krx
from study.events import KR
from study.pipeline import (
    KR_INDEXES,
    KR_MARKETS,
    _market_data,
    analyze_source,
    kr_sources_ready,
    strategy_for_source,
)
from study.strategy import KR_COSTS

KST = ZoneInfo("Asia/Seoul")
HEADER = "<tr><th>회사명</th><th>시장구분</th><th>종목코드</th><th>업종</th><th>상장일</th></tr>"
DAYS = pd.bdate_range("2026-01-05", periods=230)


def _kind(rows: list[tuple[str, str]]) -> bytes:
    body = "".join(f"<tr><td>{n}</td><td>x</td><td>{c}</td><td>s</td><td>2000-01-01</td></tr>"
                   for n, c in rows)  # fmt: skip
    return f"<table>{HEADER}{body}</table>".encode("euc-kr")


def _prices() -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(1)
    ks = rng.normal(0, 0.01, len(DAYS))
    kq = rng.normal(0, 0.015, len(DAYS))
    stock_ks = 1.0 * ks + rng.normal(0, 0.002, len(DAYS))
    stock_kq = 2.0 * kq + rng.normal(0, 0.002, len(DAYS))  # beta 2 vs KOSDAQ only

    def frame(r: np.ndarray) -> pd.DataFrame:
        px = 100 * np.cumprod(1 + r)
        return pd.DataFrame(
            {"Open": px, "High": px, "Low": px, "Close": px, "Adj Close": px,
             "Volume": np.full(len(px), 1000.0)}, index=DAYS,
        )  # fmt: skip

    return {"^KS11": frame(ks), "^KQ11": frame(kq), "005930.KS": frame(stock_ks),
            "196170.KQ": frame(stock_kq)}  # fmt: skip


@pytest.fixture
def data(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    collect_krx(
        d / "raw" / "krx",
        lambda m: _kind([("삼성전자", "005930")] if m == "KOSPI" else [("알테오젠", "196170")]),
    )
    store = FrozenStore(d / "raw" / "youtube" / "leesemusaTV", {"channel_handle": "leesemusaTV"})
    t0_day = DAYS[150].date()
    after_close = datetime.combine(t0_day, time(16, 0), KST)  # -> next trading day
    pre_open = datetime.combine(t0_day, time(8, 20), KST)  # -> same day
    vids = (("v1", after_close, None), ("v2", pre_open, None), ("v3", pre_open, "was_live"))
    for vid, ts, live in vids:
        info = {"id": vid, "title": vid, "description": "", "channel": "채널",
                "timestamp": int(ts.timestamp()) + 3600, "live_status": live,
                "release_timestamp": int(ts.timestamp()) if live else None,
                "duration": 3600, "webpage_url": "u"}  # fmt: skip
        if not live:
            info["timestamp"] = int(ts.timestamp())
        store.put(f"info/{vid}.json", dumps(info))
    m = d / "manual" / "leesemusa"
    m.mkdir(parents=True)
    rows = [
        {"row_key": "v1#1", "post_id": "v1", "symbol_raw": "삼성전자", "company": "삼성전자",
         "listing": "KR", "yahoo_symbol": "005930.KS", "stance": "positive", "role": "thesis",
         "confidence": "high", "reason": ""},
        {"row_key": "v2#1", "post_id": "v2", "symbol_raw": "알테오젠", "company": "알테오젠",
         "listing": "KR", "yahoo_symbol": "196170.KQ", "stance": "positive", "role": "thesis",
         "confidence": "high", "reason": ""},
        {"row_key": "v2#2", "post_id": "v2", "symbol_raw": "엔비디아", "company": "NVIDIA",
         "listing": "US", "yahoo_symbol": "NVDA", "stance": "positive", "role": "mention",
         "confidence": "high", "reason": ""},
    ]  # fmt: skip
    (m / "review_decisions.jsonl").write_text("", encoding="utf-8")
    (m / "labels_draft.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    return d


def test_kr_source_runs_with_listing_market_model(data: Path, tmp_path: Path) -> None:
    md = _market_data(_prices(), KR, "^KS11", KR_INDEXES, KR_MARKETS, KR_COSTS)
    r = analyze_source(data, "leesemusa", md, tmp_path / "tables")
    c = r["counts"]
    assert c["market"] == "KR"
    assert c["mapping_status"] == {"kr": 2, "non_kr": 1}
    assert c["posts_excluded"] == {"live_replay": 1}  # v3 is a live replay (ADR 0011)
    ev = pd.read_csv(tmp_path / "tables" / "events" / "thesis_positive.csv").set_index("symbol")
    assert ev.loc["005930.KS", "t0"] == DAYS[151].date().isoformat()  # posted after 15:30
    assert ev.loc["196170.KQ", "t0"] == DAYS[150].date().isoformat()  # uploaded 08:20, before the open
    assert ev["included"].all()
    assert ev.loc["196170.KQ", "beta"] == pytest.approx(2.0, abs=0.1)  # KOSDAQ model
    assert ev.loc["005930.KS", "beta"] == pytest.approx(1.0, abs=0.1)  # KOSPI model

    trades, summary, info = strategy_for_source("leesemusa", r, md)
    assert len(trades) and set(trades["symbol"]) <= {"005930.KS", "196170.KQ"}
    r1 = trades[(trades["rule"] == "R1_h1") & (trades["symbol"] == "196170.KQ")].iloc[0]
    assert r1["entry_date"] == DAYS[150].date().isoformat()  # uploaded before the 09:00 open
    assert r1["net"] == pytest.approx(r1["gross"] - 0.0025)


def test_kr_sources_without_labels_are_skipped_and_reported(data: Path) -> None:
    ready, skipped = kr_sources_ready(data)
    assert ready == []  # no prices/kr_dg yet
    assert skipped == {"leesemusa": "no frozen KR prices yet",
                       "leeseungjo": "no frozen labels yet"}  # fmt: skip


def test_kr_host_only_robustness_group_drops_staff_opinions(data: Path, tmp_path: Path) -> None:
    # ADR 0010 addendum: channel staff count as thesis, tagged [R-staff]; a robustness
    # group keeps only the host's own opinions.
    d = {"row_key": "v2#1", "decided_by": "claude-review", "accept": True,
         "note": "[R-staff] 연구원 의견", "decided_at": "2026-12-12T00:00:00+00:00"}  # fmt: skip
    (data / "manual" / "leesemusa" / "review_decisions.jsonl").write_text(
        json.dumps(d, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    md = _market_data(_prices(), KR, "^KS11", KR_INDEXES, KR_MARKETS, KR_COSTS)
    r = analyze_source(data, "leesemusa", md, tmp_path / "tables")
    c = r["counts"]["groups"]
    assert c[f"thesis_positive__{md.main_model}"]["events"] == 2  # staff still in the main sample
    assert c[f"robust_host_only_positive__{md.main_model}"]["events"] == 1
    host = pd.read_csv(tmp_path / "tables" / "events" / "robust_host_only_positive.csv")
    assert list(host["symbol"]) == ["005930.KS"]
