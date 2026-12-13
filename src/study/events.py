"""Mentions -> events with an event day t0 on the source market's trading calendar.

- t0 = the trading day whose close is the first close after the post
  (US: post before 16:00 New York time on a trading day -> that day; KR: before
  15:30 Seoul time; otherwise the next trading day). The trading calendar is the
  list of dates in the frozen market index file, so no external calendar is needed.
- First-mention rule: a mention of a symbol starts a new event only when the
  same source did not mention that symbol (in any role) in the previous
  `gap_days` trading days. This keeps event windows from overlapping and
  isolates fresh attention.
"""

from __future__ import annotations

import bisect
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
CLOSE = time(16, 0)


@dataclass(frozen=True)
class Market:
    """Where a source's stocks trade: local time zone and regular-session times."""

    name: str
    tz: ZoneInfo
    open: time
    close: time


US = Market("US", NY, time(9, 30), CLOSE)
KR = Market("KR", ZoneInfo("Asia/Seoul"), time(9, 0), time(15, 30))
KR_INDEX = {".KS": "^KS11", ".KQ": "^KQ11"}  # KOSPI, KOSDAQ


def market_index(symbol: str) -> str:
    """Korean market-model index by listing market (Yahoo suffix)."""
    for suffix, index in KR_INDEX.items():
        if symbol.endswith(suffix):
            return index
    raise ValueError(f"not a KRX symbol: {symbol!r}")


@dataclass(frozen=True)
class Mention:
    post_id: str
    symbol: str
    posted_at_utc: datetime
    role: str
    stance: str
    confidence: str
    row_key: str


@dataclass(frozen=True)
class Event:
    symbol: str
    t0: date
    post_id: str
    row_key: str
    posted_at_utc: datetime
    role: str
    stance: str
    confidence: str


def event_day(ts: datetime, days: list[date], market: Market = US) -> date | None:
    local = ts.astimezone(market.tz)
    d = local.date()
    i = bisect.bisect_left(days, d)
    if i < len(days) and days[i] == d and local.time() < market.close:
        return d
    j = bisect.bisect_right(days, d)
    return days[j] if j < len(days) else None


def build_events(
    mentions: list[Mention], days: list[date], gap_days: int, market: Market = US
) -> tuple[list[Event], Counter[str]]:
    excluded: Counter[str] = Counter()
    pos = {d: i for i, d in enumerate(days)}
    ordered = sorted(mentions, key=lambda m: (m.posted_at_utc, m.row_key))
    last_seen: dict[str, int] = {}  # symbol -> trading-day index of latest mention
    taken: set[tuple[str, date]] = set()
    events: list[Event] = []
    for m in ordered:
        t0 = event_day(m.posted_at_utc, days, market)
        if t0 is None:
            excluded["after_price_data"] += 1
            continue
        i = pos[t0]
        prev = last_seen.get(m.symbol)
        last_seen[m.symbol] = i
        if (m.symbol, t0) in taken:
            excluded["same_event_day"] += 1
            continue
        if prev is not None and i - prev <= gap_days:
            excluded["repeat_within_gap"] += 1
            continue
        taken.add((m.symbol, t0))
        events.append(
            Event(m.symbol, t0, m.post_id, m.row_key, m.posted_at_utc, m.role, m.stance,
                  m.confidence)
        )  # fmt: skip
    return events, excluded
