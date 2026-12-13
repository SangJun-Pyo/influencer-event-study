"""KRX KIND listed-company lists (KOSPI, KOSDAQ), frozen as downloaded.

Network access lives only in `kind_download`. KIND serves an EUC-KR HTML table
("Excel download"); the raw bytes are saved untouched and parsed on load. The
list is the dictionary for Korean stock names and the evidence for mapping a
label's `yahoo_symbol` (6-digit code + .KS/.KQ) to a listed company.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from html import unescape
from pathlib import Path

from study.collect.frozen import FrozenStore

URL = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13&marketType={}"
MARKETS = {"KOSPI": ("stockMkt", "kospi.html"), "KOSDAQ": ("kosdaqMkt", "kosdaq.html")}
SUFFIX = {"KOSPI": ".KS", "KOSDAQ": ".KQ"}

Fetch = Callable[[str], bytes]


@dataclass(frozen=True)
class Listing:
    name: str
    code: str  # 6 characters (newer codes can contain letters)
    market: str  # KOSPI | KOSDAQ
    sector: str
    listed: str  # YYYY-MM-DD

    @property
    def yahoo_symbol(self) -> str:
        return self.code + SUFFIX[self.market]


def kind_download(market: str) -> bytes:
    import httpx

    url = URL.format(MARKETS[market][0])
    r = httpx.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    r.raise_for_status()
    return r.content


def _cells(row: str) -> list[str]:
    cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)
    return [unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in cells]


def parse_kind_list(data: bytes, market: str) -> list[Listing]:
    rows = [_cells(r) for r in re.findall(r"<tr[^>]*>(.*?)</tr>", data.decode("euc-kr"), re.S)]
    head = rows[0]
    col = {k: head.index(k) for k in ("회사명", "종목코드", "업종", "상장일")}
    return [
        Listing(r[col["회사명"]], r[col["종목코드"]], market, r[col["업종"]], r[col["상장일"]])
        for r in rows[1:]
        if len(r) == len(head)
    ]


def collect_krx(out: Path, fetch: Fetch = kind_download) -> dict:
    store = FrozenStore(out, {"source": "KRX KIND corpList download (searchType=13)"})
    for market, (param, rel) in MARKETS.items():
        if not store.has(rel):
            store.put(rel, fetch(market), url=URL.format(param), market=market)
    return store.save()


def load_krx(raw: Path) -> list[Listing]:
    """Both lists after hash verification, KOSPI first, file order kept."""
    from study.structure import verified_files

    files = verified_files(raw)
    out: list[Listing] = []
    for market, (_, rel) in MARKETS.items():
        out.extend(parse_kind_list(files[rel], market))
    return out
