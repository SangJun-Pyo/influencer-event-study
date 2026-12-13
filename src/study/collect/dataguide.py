"""Read DataGuide 6 time-series exports and freeze them as Yahoo-shaped price CSVs.

DataGuide (FnGuide) is the official source for the Korean results (상준, 2026-12-12).
The exports are licensed: they stay in `data/raw/dataguide/` (git-ignored, ADR 0006);
the derived CSVs go to `data/prices/kr_dg/` in the private repository only.

Each export is one sheet: 14 header rows (Refresh, settings, 코드, 코드명, 유형,
아이템코드, 아이템명, 집계주기), then one row per trading day, one column per code.

Columns written, as in the Yahoo files so the pipeline needs no second reader:
- Adj Close = 수정주가, Close = 종가 (raw), Volume = 거래량
- Open = 수정시가 x 종가 / 수정주가: the raw-scale open, so that strategy.py's
  Open x (Adj Close / Close) is 수정시가 again. Raw and adjusted are not mixed.
- High, Low: not exported (unused by the study), left empty.
- Indexes: Close = Adj Close = 종가지수, Open = 시가지수 when that export is present.
Rows before a listing (blank in every item) are not written. Nothing is filled in.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

SOURCE = "DataGuide 6 (FnGuide) time series: 수정주가, 수정시가, 종가, 거래량, 종가지수"
COLUMNS = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
ITEMS = {"adjclose": "S410000700", "adjopen": "S410000650", "close": "S41000060F",
         "volume": "S41000080F", "index": "I31000040F"}  # fmt: skip
# Investor flows (원), for the net-buying analysis: kept apart from the prices (data/flows/kr_dg)
FLOW_ITEMS = {"value": "S410000900", "net_indiv": "CI20083020", "net_foreign": "CI20113020",
              "net_inst": "CI20003020"}  # fmt: skip
INDEX_OPEN = "시가지수(포인트)"  # matched by item name: the index open, for the strategy benchmark
INDEXES = {"I.001": "^KS11", "I.201": "^KQ11"}
SUFFIX = {"KOSPI": ".KS", "KOSDAQ": ".KQ"}


@dataclass(frozen=True)
class Sheet:
    path: Path
    item_code: str
    item_name: str
    updated: str
    data: pd.DataFrame  # index: date, columns: codes as exported (A005930, I.001)
    parts: tuple[Path, ...] = ()  # every export file merged into this sheet


def read_dataguide(path: Path) -> Sheet:
    raw = pd.read_excel(path, header=None)
    labels = raw[0].astype(str).str.strip()

    def row(name: str) -> int:
        hits = labels.index[labels == name]
        if len(hits) != 1:
            raise ValueError(f"{path.name}: header row {name!r} not found once")
        return int(hits[0])

    code_row = raw.iloc[row("코드"), 1:]
    cols = list(code_row.index[code_row.notna()])  # header cells can reach past the last code
    codes = [str(c).strip() for c in code_row[cols]]
    items = {str(x).strip() for x in raw.loc[row("아이템코드"), cols]}
    if len(items) != 1:
        raise ValueError(f"{path.name}: one item per file expected, got {sorted(items)}")
    name = str(raw.loc[row("아이템명"), cols[0]]).strip()
    updated = str(raw.iloc[0, 1]).replace("Last Updated:", "").strip()
    body = raw.iloc[row("집계주기") + 1 :]
    data = body[cols].apply(pd.to_numeric, errors="raise")
    data.columns = codes
    data.index = pd.to_datetime(body[0]).dt.date
    data.index.name = "date"
    if data.index.has_duplicates or not data.index.is_monotonic_increasing:
        raise ValueError(f"{path.name}: dates must be unique and ascending")
    return Sheet(path, items.pop(), name, updated, data, (path,))


def _merge(key: str, a: Sheet, b: Sheet) -> Sheet:
    """Two exports of one item for different codes (a supplementary download): same dates."""
    if list(a.data.index) != list(b.data.index):
        raise ValueError(f"{key}: {a.path.name} and {b.path.name} have different dates")
    dup = set(a.data.columns) & set(b.data.columns)
    if dup:
        raise ValueError(f"{key}: codes exported twice: {sorted(dup)}")
    data = pd.concat([a.data, b.data], axis=1)
    return Sheet(a.path, a.item_code, a.item_name, a.updated, data, (*a.parts, *b.parts))


def _sheets(raw_dir: Path, required: dict[str, str] = ITEMS) -> dict[str, Sheet]:
    known = {**ITEMS, **FLOW_ITEMS}
    out: dict[str, Sheet] = {}
    for p in sorted(raw_dir.glob("dataguide_*.xlsx")):
        s = read_dataguide(p)
        key = next((k for k, v in known.items() if v == s.item_code), None)
        if s.item_name == INDEX_OPEN:
            key = "index_open"
        if key is None:
            continue  # market cap: not used
        out[key] = _merge(key, out[key], s) if key in out else s
    missing = sorted(set(required) - set(out))
    if missing:
        raise ValueError(f"DataGuide exports missing: {missing}")
    return out


def _csv(df: pd.DataFrame) -> bytes:
    return df.to_csv(float_format="%.6f", lineterminator="\n").encode("utf-8")


def build_kr_prices(raw_dir: Path, out: Path, krx_market: dict[str, str]) -> dict:
    """Write one CSV per code (named like the Yahoo symbol) and both indexes, plus MANIFEST.json.

    `krx_market` maps the 6-digit code to KOSPI/KOSDAQ (frozen KRX list) for the suffix.
    """
    sh = _sheets(raw_dir)
    adj, cl, op, vol = (sh[k].data for k in ("adjclose", "close", "adjopen", "volume"))
    grid = (list(adj.columns), list(adj.index))
    for k in ("close", "adjopen", "volume"):
        if (list(sh[k].data.columns), list(sh[k].data.index)) != grid:
            raise ValueError(f"{sh[k].path.name}: codes or dates differ from the 수정주가 file")
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for code in adj.columns:
        bare = code.removeprefix("A")
        if bare not in krx_market:
            raise ValueError(f"{code}: not on the frozen KRX list")
        sym = bare + SUFFIX[krx_market[bare]]
        df = pd.DataFrame({"Open": op[code] * cl[code] / adj[code], "High": float("nan"),
                           "Low": float("nan"), "Close": cl[code], "Adj Close": adj[code],
                           "Volume": vol[code]})[COLUMNS]  # fmt: skip
        df = df[adj[code].notna()]
        files.append(_write(out, sym, df))
    ix = sh["index"].data
    ix_open = sh["index_open"].data if "index_open" in sh else None
    if ix_open is not None and list(ix_open.index) != list(ix.index):
        raise ValueError("index open and index close exports have different dates")
    for code, sym in INDEXES.items():
        s = ix[code]
        nan = float("nan")
        o = ix_open[code] if ix_open is not None else nan
        df = pd.DataFrame({"Open": o, "High": nan, "Low": nan, "Close": s, "Adj Close": s,
                           "Volume": nan})[COLUMNS]  # fmt: skip
        files.append(_write(out, sym, df[s.notna()]))
    manifest: dict = {
        "source": SOURCE,
        "start": str(adj.index.min()),
        "end_inclusive": str(adj.index.max()),
        "inputs": [{"file": p.name, "item_code": s.item_code, "item_name": s.item_name,
                    "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                   for s in sh.values() for p in s.parts],
        "files": sorted(files, key=lambda f: f["symbol"]),
        "failed": {},
    }  # fmt: skip
    manifest["inputs"].sort(key=lambda i: i["file"])
    (out / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest


def _write(out: Path, sym: str, df: pd.DataFrame) -> dict:
    data = _csv(df)
    rel = sym.replace("^", "IDX_") + ".csv"
    (out / rel).write_bytes(data)
    return {"symbol": sym, "path": rel, "rows": len(df), "first": str(df.index.min()),
            "last": str(df.index.max()), "sha256": hashlib.sha256(data).hexdigest()}  # fmt: skip


def build_kr_flows(raw_dir: Path, out: Path, krx_market: dict[str, str]) -> dict:
    """One CSV per code: trading value and the net buying of individuals, foreigners and
    institutions (원), same dates as the prices; rows before a listing are not written."""
    sh = _sheets(raw_dir, FLOW_ITEMS)
    val = sh["value"].data
    grid = (list(val.columns), list(val.index))
    for k in FLOW_ITEMS:
        if (list(sh[k].data.columns), list(sh[k].data.index)) != grid:
            raise ValueError(f"{sh[k].path.name}: codes or dates differ from the 거래대금 file")
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for code in val.columns:
        bare = code.removeprefix("A")
        if bare not in krx_market:
            raise ValueError(f"{code}: not on the frozen KRX list")
        df = pd.DataFrame({k: sh[k].data[code] for k in FLOW_ITEMS})
        files.append(_write(out, bare + SUFFIX[krx_market[bare]], df[val[code].notna()]))
    manifest: dict = {
        "source": "DataGuide 6 (FnGuide) time series: 거래대금, 개인·외국인총합계·기관 순매수대금",
        "start": str(val.index.min()), "end_inclusive": str(val.index.max()),
        "inputs": sorted([{"file": p.name, "item_code": s.item_code, "item_name": s.item_name,
                           "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                          for k, s in sh.items() if k in FLOW_ITEMS for p in s.parts],
                         key=lambda i: i["file"]),
        "files": sorted(files, key=lambda f: f["symbol"]),
        "failed": {},
    }  # fmt: skip
    (out / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest
