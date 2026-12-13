"""Download daily prices from Yahoo Finance (via yfinance) and freeze them as CSV.

Network access lives only here. Each symbol becomes one CSV with both the raw
close and the adjusted close, which are kept in separate columns and never mixed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd

SOURCE = "Yahoo Finance via yfinance (auto_adjust=False)"
COLUMNS = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]

Downloader = Callable[[str, date, date], pd.DataFrame]


def yahoo_download(symbol: str, start: date, end_inclusive: date) -> pd.DataFrame:
    import yfinance as yf

    df = yf.download(
        symbol,
        start=start.isoformat(),
        end=(pd.Timestamp(end_inclusive) + pd.Timedelta(days=1)).date().isoformat(),
        auto_adjust=False,
        actions=False,
        progress=False,
        threads=False,
        multi_level_index=False,
    )
    return df


def _file_name(symbol: str) -> str:
    return symbol.replace("^", "IDX_").replace("/", "_") + ".csv"


def collect_prices(
    out: Path,
    symbols: Iterable[str],
    start: date,
    end_inclusive: date,
    download: Downloader = yahoo_download,
) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "MANIFEST.json"
    old = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    files = {f["symbol"]: f for f in old.get("files", [])}
    failed = dict(old.get("failed", {}))

    for sym in sorted(set(symbols)):
        if sym in files and (out / files[sym]["path"]).exists():
            continue  # frozen
        df = download(sym, start, end_inclusive)
        if df is None or df.empty or not set(COLUMNS) <= set(df.columns):
            failed[sym] = "no data"
            continue
        df = df[COLUMNS].copy()
        df.index = pd.to_datetime(df.index).date
        df.index.name = "date"
        df = df.dropna(how="all")
        data = df.to_csv(float_format="%.6f", lineterminator="\n").encode("utf-8")
        rel = _file_name(sym)
        (out / rel).write_bytes(data)
        failed.pop(sym, None)
        files[sym] = {
            "symbol": sym,
            "path": rel,
            "rows": len(df),
            "first": str(df.index.min()),
            "last": str(df.index.max()),
            "fetched_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        _save(manifest_path, start, end_inclusive, files, failed)
    return _save(manifest_path, start, end_inclusive, files, failed)


def _save(path: Path, start: date, end: date, files: dict, failed: dict) -> dict:
    manifest = {
        "source": SOURCE,
        "start": start.isoformat(),
        "end_inclusive": end.isoformat(),
        "files": [files[k] for k in sorted(files)],
        "failed": dict(sorted(failed.items())),
    }
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest
