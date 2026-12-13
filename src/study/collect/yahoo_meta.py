"""Freeze Yahoo Finance listing metadata (exchange, type, name) for symbols.

Network access lives only here. The saved JSON is the evidence used by
`study.mapping` to decide whether a cashtag points to a US-traded security.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

FIELDS = ("exchange", "quoteType", "shortName", "longName", "currency")

Fetcher = Callable[[str], dict | None]


def yahoo_info(symbol: str) -> dict | None:
    import yfinance as yf

    try:
        info = yf.Ticker(symbol).info
    except Exception:  # yfinance raises on 404 for unknown symbols
        return None
    if not info or info.get("quoteType") in (None, "NONE"):
        return None
    return {k: info.get(k) for k in FIELDS}


def collect_meta(
    out: Path,
    symbols: Iterable[str],
    fetch: Fetcher = yahoo_info,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"symbols": {}}
    sym = data["symbols"]
    todo = sorted(set(symbols) - set(sym))
    for i, s in enumerate(todo):
        if i:
            sleep(0.5)
        sym[s] = fetch(s)
    data["symbols"] = dict(sorted(sym.items()))
    data["source"] = "Yahoo Finance quote metadata via yfinance"
    if todo:
        data["fetched_at_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
    body = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    out.write_text(body, encoding="utf-8", newline="\n")
    data["sha256"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return data
