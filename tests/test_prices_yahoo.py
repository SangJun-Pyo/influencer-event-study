import hashlib
import json
from datetime import date
from pathlib import Path

import pandas as pd

from study.collect.prices_yahoo import collect_prices


def _fake(calls: list[str]):
    def download(sym: str, start: date, end: date) -> pd.DataFrame:
        calls.append(sym)
        if sym == "GONE":
            return pd.DataFrame()
        idx = pd.to_datetime(["2026-12-07", "2026-12-08"])
        return pd.DataFrame(
            {
                "Open": [1.0, 2.0],
                "High": [1.5, 2.5],
                "Low": [0.5, 1.5],
                "Close": [1.2, 2.2],
                "Adj Close": [1.1, 2.1],
                "Volume": [100, 200],
            },
            index=idx,
        )

    return download


def test_prices_saved_with_raw_and_adjusted_close_separately(tmp_path: Path) -> None:
    collect_prices(tmp_path, ["NVDA"], date(2026, 12, 1), date(2026, 12, 8), _fake([]))
    df = pd.read_csv(tmp_path / "NVDA.csv", index_col="date")
    assert list(df.columns) == ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
    assert df.loc["2026-12-08", "Close"] == 2.2
    assert df.loc["2026-12-08", "Adj Close"] == 2.1


def test_manifest_hash_and_failed_symbols(tmp_path: Path) -> None:
    m = collect_prices(tmp_path, ["^GSPC", "GONE"], date(2026, 12, 1), date(2026, 12, 8), _fake([]))
    f = m["files"][0]
    assert f["path"] == "IDX_GSPC.csv"
    assert f["sha256"] == hashlib.sha256((tmp_path / "IDX_GSPC.csv").read_bytes()).hexdigest()
    assert m["failed"] == {"GONE": "no data"}
    assert json.loads((tmp_path / "MANIFEST.json").read_text(encoding="utf-8")) == m


def test_existing_symbols_are_not_downloaded_again(tmp_path: Path) -> None:
    collect_prices(tmp_path, ["NVDA"], date(2026, 12, 1), date(2026, 12, 8), _fake([]))
    calls: list[str] = []
    collect_prices(tmp_path, ["NVDA", "AMD"], date(2026, 12, 1), date(2026, 12, 8), _fake(calls))
    assert calls == ["AMD"]
