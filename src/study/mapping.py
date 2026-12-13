"""Decide which label rows point to a US exchange-listed common stock.

Rule (US-only sample, decided 2026-12-09):
- A cashtag that Yahoo lists on a US exchange (NYSE/Nasdaq/NYSE American/Arca/Cboe)
  as EQUITY counts as US, including ADRs of foreign companies and companies
  that listed during the sample, provided the company name agrees with the label.
- OTC lines, ETFs and anything Yahoo does not list are excluded.
- Disagreements go to human review instead of being guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

US_EXCHANGES = {"NMS", "NGM", "NCM", "NYQ", "ASE", "PCX", "BTS", "NAS", "NYS"}
OTC_EXCHANGES = {"PNK", "OQX", "OQB", "OTC", "OBB"}
_STOP = {
    "inc", "corp", "corporation", "co", "company", "holdings", "holding", "group", "the",
    "limited", "ltd", "plc", "sa", "ag", "nv", "ab", "oyj", "technology", "technologies",
    "class", "sponsored", "adr", "shares", "common", "stock", "and",
}  # fmt: skip


@dataclass(frozen=True)
class Resolution:
    symbol: str | None
    status: str  # us | us_line_of_foreign | listed_per_yahoo | non_us | etf | otc | no_security
    #            | review_name_mismatch | review_us_not_found


def cashtag_symbol(raw: str) -> str | None:
    m = re.fullmatch(r"\$([A-Za-z][A-Za-z0-9]{0,5}(?:[.\-][A-Za-z])?)", raw.strip())
    return m.group(1).upper().replace(".", "-") if m else None


# Common short names whose legal name shares no word with them.
_ALIASES = {
    "spacex": {"space", "exploration"},
    "tsmc": {"taiwan", "semiconductor"},
    "hynix": {"hynix"},
}
FOREIGN = {"KR", "JP", "TW", "CN", "HK", "SE", "FR", "DE", "UK", "NL", "other"}


def _tokens(s: str | None) -> set[str]:
    words = {t for t in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(t) >= 3} - _STOP
    for w in list(words):
        words |= _ALIASES.get(w, set())
    return words


def names_agree(company: str, meta: dict) -> bool:
    mine = _tokens(company)
    theirs = _tokens(meta.get("longName")) | _tokens(meta.get("shortName"))
    return bool(mine & theirs)


def resolve(row: dict, meta: dict[str, dict | None]) -> Resolution:
    if not row["symbol_raw"]:
        return Resolution(None, "no_security")
    sym = row.get("yahoo_symbol") or cashtag_symbol(row["symbol_raw"])
    info = meta.get(sym) if sym else None
    labeled_us = row["listing"] == "US"
    if info is None:
        if labeled_us:
            return Resolution(None, "review_us_not_found")
        return Resolution(None, "non_us")
    exch, qtype = info.get("exchange"), info.get("quoteType")
    if qtype == "ETF" or row["listing"] == "index_etf_commodity":
        return Resolution(None, "etf")
    if qtype != "EQUITY":
        return Resolution(None, "review_us_not_found" if labeled_us else "non_us")
    if exch in OTC_EXCHANGES:
        return Resolution(None, "otc")
    if exch not in US_EXCHANGES:
        return Resolution(None, "review_us_not_found" if labeled_us else "non_us")
    if labeled_us:
        return Resolution(sym, "us")
    if not names_agree(row.get("company", ""), info):
        # Labeled as a foreign company: the US ticker belongs to someone else.
        if row["listing"] in FOREIGN:
            return Resolution(None, "non_us")
        return Resolution(None, "review_name_mismatch")
    if row["listing"] == "unlisted":
        return Resolution(sym, "listed_per_yahoo")
    return Resolution(sym, "us_line_of_foreign")


# --- Korean sources (Korea plan, 2026-12-10) ---------------------------------------------

_KR_SYMBOL = re.compile(r"([0-9A-Z]{6})\.(KS|KQ)")
_KR_MARKET = {"KS": "KOSPI", "KQ": "KOSDAQ"}


def resolve_kr(row: dict, krx: dict) -> Resolution:
    """A KR-labeled row enters the Korean sample when its code is on the frozen KRX
    list and the suffix matches the listing market (.KS = KOSPI, .KQ = KOSDAQ).

    `krx` maps the 6-character code to a `study.collect.krx.Listing`. Anything that
    does not match goes to human review; other listings are only counted.
    """
    if not row["symbol_raw"]:
        return Resolution(None, "no_security")
    if row["listing"] == "index_etf_commodity":
        return Resolution(None, "etf")
    if row["listing"] != "KR":
        return Resolution(None, "non_kr")
    m = _KR_SYMBOL.fullmatch((row.get("yahoo_symbol") or "").strip().upper())
    if m is None or m.group(1) not in krx:
        return Resolution(None, "review_kr_not_found")
    if krx[m.group(1)].market != _KR_MARKET[m.group(2)]:
        return Resolution(None, "review_market_mismatch")
    return Resolution(m.group(0), "kr")
