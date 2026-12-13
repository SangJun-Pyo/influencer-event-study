from pathlib import Path

import pytest

from study.collect.krx import Listing, collect_krx, load_krx, parse_kind_list
from study.structure import HashMismatch

HEADER = "<tr><th>회사명</th><th>시장구분</th><th>종목코드</th><th>업종</th><th>상장일</th></tr>"


def _page(*rows: tuple[str, str, str, str, str]) -> bytes:
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<html><body><table>{HEADER}{body}</table></body></html>".encode("euc-kr")


KOSPI = _page(
    ("삼성전자", "유가", "005930", "통신 및 방송 장비 제조업", "1975-06-11"),
    ("대상", "유가", "001680", "기타 식품 제조업", "1994-07-29"),
)
KOSDAQ = _page(("알테오젠", "코스닥", "196170", "자연과학 연구개발업", "2014-12-12"))


def test_parse_kind_list_reads_euc_kr_table_by_header_names() -> None:
    rows = parse_kind_list(KOSPI, "KOSPI")
    assert rows == [
        Listing("삼성전자", "005930", "KOSPI", "통신 및 방송 장비 제조업", "1975-06-11"),
        Listing("대상", "001680", "KOSPI", "기타 식품 제조업", "1994-07-29"),
    ]
    assert rows[0].yahoo_symbol == "005930.KS"
    assert parse_kind_list(KOSDAQ, "KOSDAQ")[0].yahoo_symbol == "196170.KQ"


def test_collect_is_frozen_and_load_verifies_hashes(tmp_path: Path) -> None:
    calls: list[str] = []

    def fetch(market: str) -> bytes:
        calls.append(market)
        return KOSPI if market == "KOSPI" else KOSDAQ

    collect_krx(tmp_path, fetch)
    collect_krx(tmp_path, fetch)  # second run fetches nothing
    assert calls == ["KOSPI", "KOSDAQ"]
    listings = load_krx(tmp_path)
    assert [x.code for x in listings] == ["005930", "001680", "196170"]

    (tmp_path / "kosdaq.html").write_bytes(KOSPI)
    with pytest.raises(HashMismatch):
        load_krx(tmp_path)
