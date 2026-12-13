import json
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook

from study.collect.dataguide import build_kr_prices, read_dataguide
from study.pipeline import load_prices

DAYS = ["2025-10-01", "2025-10-02", "2025-10-10"]


def _sheet(path: Path, item_code: str, item_name: str, cols: dict[str, list]) -> None:
    """A DataGuide 6 time-series sheet: 14 header rows, then one row per date."""
    wb = Workbook()
    ws = wb.active
    codes = list(cols)
    head = [
        ["Refresh", "Last Updated: 2026-12-12 12:50:02"],
        ["달력기준"],
        ["코드 포트폴리오", None, "원"],
        ["아이템 포트폴리오"],
        ["출력주기", "일간", "원화"],
        ["비영업일", "제외", "오름차순"],
        ["주말포함", "제외"],
        ["기간", "20251001", "20261208"],
        ["코드", *codes],
        ["코드명", *[f"name{c}" for c in codes]],
        ["유형", *["SSC"] * len(codes)],
        ["아이템코드", *[item_code] * len(codes)],
        ["아이템명", *[item_name] * len(codes)],
        ["집계주기", *["일간"] * len(codes)],
    ]
    for row in head:
        ws.append(row)
    for i, d in enumerate(DAYS):
        ws.append([pd.Timestamp(d).to_pydatetime(), *[cols[c][i] for c in codes]])
    wb.save(path)


@pytest.fixture
def raw(tmp_path: Path) -> Path:
    r = tmp_path / "dataguide"
    r.mkdir()
    # A005930: a 2-for-1 adjustment before day 3 (raw close halves, adjusted does not).
    # A999990: listed on day 2 (blank before), KOSDAQ.
    _sheet(
        r / "dataguide_adjclose_x.xlsx",
        "S410000700",
        "수정주가(원)",
        {"A005930": [50, 55, 56], "A999990": [None, 10, 11]},
    )
    _sheet(
        r / "dataguide_close_x.xlsx",
        "S41000060F",
        "종가(원)",
        {"A005930": [100, 110, 56], "A999990": [None, 10, 11]},
    )
    _sheet(
        r / "dataguide_adjopen_x.xlsx",
        "S410000650",
        "수정시가(원)",
        {"A005930": [49, 54, 57], "A999990": [None, 9, 10]},
    )
    _sheet(
        r / "dataguide_volume_x.xlsx",
        "S41000080F",
        "거래량(주)",
        {"A005930": [1000, 2000, 0], "A999990": [None, 50, 60]},
    )
    _sheet(r / "dataguide_index_x.xlsx", "I31000040F", "종가지수(포인트)",
           {"I.001": [3000, 3030, 3060], "I.201": [800, 808, 816]})  # fmt: skip
    return r


def test_read_dataguide_parses_header_and_dates(raw: Path) -> None:
    s = read_dataguide(raw / "dataguide_adjclose_x.xlsx")
    assert s.item_code == "S410000700" and s.item_name == "수정주가(원)"
    assert s.updated == "2026-12-12 12:50:02"
    assert list(s.data.columns) == ["A005930", "A999990"]
    assert [d.isoformat() for d in s.data.index] == DAYS
    assert pd.isna(s.data.loc[s.data.index[0], "A999990"])


def test_build_kr_prices_writes_yahoo_shaped_files(raw: Path, tmp_path: Path) -> None:
    out = tmp_path / "kr_dg"
    m = build_kr_prices(raw, out, {"005930": "KOSPI", "999990": "KOSDAQ"})
    assert m["source"].startswith("DataGuide")
    assert {f["symbol"] for f in m["files"]} == {"005930.KS", "999990.KQ", "^KS11", "^KQ11"}
    assert sorted(i["item_code"] for i in m["inputs"]) == sorted(
        ["S410000700", "S41000060F", "S410000650", "S41000080F", "I31000040F"]
    )

    p = load_prices(out)  # MANIFEST hashes verify
    s = p["005930.KS"]
    assert list(s.columns) == ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
    assert list(s["Adj Close"]) == [50, 55, 56] and list(s["Close"]) == [100, 110, 56]
    # raw Open = adjusted open x close / adjusted close, so Open x (Adj Close / Close) is the
    # adjusted open again (strategy.py convention); raw and adjusted are never mixed.
    assert (s["Open"] * s["Adj Close"] / s["Close"]).round(6).tolist() == [49, 54, 57]
    assert s["Volume"].tolist() == [1000, 2000, 0]
    k = p["999990.KQ"]
    assert [d.date().isoformat() for d in k.index] == DAYS[1:]  # no row before listing
    idx = p["^KS11"]
    assert idx["Close"].tolist() == idx["Adj Close"].tolist() == [3000, 3030, 3060]
    assert p["^KQ11"]["Close"].tolist() == [800, 808, 816]


def test_build_kr_prices_refuses_a_code_missing_from_krx(raw: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="999990"):
        build_kr_prices(raw, tmp_path / "out", {"005930": "KOSPI"})


def test_build_kr_prices_is_byte_stable(raw: Path, tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    krx = {"005930": "KOSPI", "999990": "KOSDAQ"}
    build_kr_prices(raw, a, krx)
    build_kr_prices(raw, b, krx)
    for f in a.iterdir():
        assert f.read_bytes() == (b / f.name).read_bytes(), f.name
    assert json.loads((a / "MANIFEST.json").read_text(encoding="utf-8"))["start"] == "2025-10-01"


def test_a_supplementary_export_adds_codes(raw: Path, tmp_path: Path) -> None:
    for item, code, name in [
        ("adjclose", "S410000700", "수정주가(원)"),
        ("close", "S41000060F", "종가(원)"),
        ("adjopen", "S410000650", "수정시가(원)"),
        ("volume", "S41000080F", "거래량(주)"),
    ]:
        _sheet(raw / f"dataguide_{item}_extra.xlsx", code, name, {"A0126Z0": [5, 6, 7]})
    m = build_kr_prices(
        raw, tmp_path / "o", {"005930": "KOSPI", "999990": "KOSDAQ", "0126Z0": "KOSPI"}
    )
    assert "0126Z0.KS" in {f["symbol"] for f in m["files"]}
    assert len(m["inputs"]) == 9
    assert load_prices(tmp_path / "o")["0126Z0.KS"]["Adj Close"].tolist() == [5, 6, 7]


def test_the_same_code_exported_twice_is_refused(raw: Path, tmp_path: Path) -> None:
    _sheet(
        raw / "dataguide_adjclose_dup.xlsx", "S410000700", "수정주가(원)", {"A005930": [1, 2, 3]}
    )
    with pytest.raises(ValueError, match="exported twice"):
        build_kr_prices(raw, tmp_path / "o", {"005930": "KOSPI", "999990": "KOSDAQ"})


def test_index_open_export_fills_the_index_open(raw: Path, tmp_path: Path) -> None:
    _sheet(raw / "dataguide_index_open_x.xlsx", "I31000030F", "시가지수(포인트)",
           {"I.001": [2990, 3020, 3050], "I.201": [790, 800, 810]})  # fmt: skip
    p = load_prices(build_kr_prices(raw, tmp_path / "o", {"005930": "KOSPI", "999990": "KOSDAQ"})
                    and tmp_path / "o")  # fmt: skip
    assert p["^KS11"]["Open"].tolist() == [2990, 3020, 3050]
    assert p["^KQ11"]["Open"].tolist() == [790, 800, 810]


def test_build_kr_flows_writes_value_and_net_buying(raw: Path, tmp_path: Path) -> None:
    from study.collect.dataguide import build_kr_flows

    for item, code, vals in [("value", "S410000900", [1000, 2000, 3000]),
                             ("net_indiv", "CI20083020", [10, -20, 30]),
                             ("net_foreign", "CI20113020", [-5, 15, -25]),
                             ("net_inst", "CI20003020", [-5, 5, -5])]:  # fmt: skip
        _sheet(raw / f"dataguide_{item}_x.xlsx", code, item,
               {"A005930": vals, "A999990": [None, *vals[1:]]})  # fmt: skip
    m = build_kr_flows(raw, tmp_path / "f", {"005930": "KOSPI", "999990": "KOSDAQ"})
    assert {f["symbol"] for f in m["files"]} == {"005930.KS", "999990.KQ"}
    f = load_prices(tmp_path / "f")
    assert list(f["005930.KS"].columns) == ["value", "net_indiv", "net_foreign", "net_inst"]
    assert f["005930.KS"]["net_indiv"].tolist() == [10, -20, 30]
    assert len(f["999990.KQ"]) == 2  # no row before listing
