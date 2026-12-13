"""Download the KawzInvests timeline (with replies) from teapaw.org and freeze it.

Pages are followed through the "Load more" cursor link, newest first, until a
page's oldest own post is older than `since`. Each page is saved as
pages/NNNN.html with the cursor that produced it in MANIFEST.json. A rerun reads
saved pages from disk and only fetches pages that are missing, so the chain
stays frozen. robots.txt disallows /search and /hashtag: never requested here.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from datetime import time as dtime
from pathlib import Path

import httpx

from study.collect.frozen import FrozenStore
from study.collect.kawz import (
    BASE_URL,
    TIMELINE_PATH,
    next_cursor_path,
    parse_page,
    unparsed_items,
)

USER_AGENT = "Mozilla/5.0 (compatible; course-research-script/0.1)"
DELAY_SECONDS = 2.0
RETRY_WAITS = (30.0, 120.0, 300.0)
MAX_PAGES = 2000


def make_client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={"User-Agent": USER_AGENT},
        timeout=30.0,
        follow_redirects=True,
    )


def _allowed(path: str) -> bool:
    return path.startswith(TIMELINE_PATH) and "/search" not in path and "/hashtag" not in path


def _fetch(client: httpx.Client, path: str, sleep: Callable[[float], None]) -> bytes:
    if not _allowed(path):
        raise ValueError(f"refusing to fetch outside the timeline: {path}")
    for wait in (*RETRY_WAITS, None):
        try:
            r = client.get(path)
        except httpx.TransportError:
            if wait is None:
                raise
            sleep(wait)
            continue
        if r.status_code in (429, 500, 502, 503, 504) and wait is not None:
            sleep(wait)
            continue
        r.raise_for_status()
        return r.content
    raise AssertionError("unreachable")


def collect(
    out: Path,
    since: date,
    until: date,
    client: httpx.Client,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    store = FrozenStore(
        out,
        {
            "source": BASE_URL + TIMELINE_PATH,
            "since": since.isoformat(),
            "until": until.isoformat(),
        },
    )
    start = datetime.combine(since, dtime(0), tzinfo=UTC)
    path: str | None = TIMELINE_PATH
    cursor: str | None = None
    requested = False
    seen_cursors: set[str] = set()
    skipped: dict[str, list[str]] = {}
    stop_reason = "max_pages"
    oldest: datetime | None = None
    for n in range(1, MAX_PAGES + 1):
        assert path is not None
        rel = f"pages/{n:04d}.html"
        meta = {"url": str(client.base_url.join(path)), "cursor": cursor}
        if store.has(rel):
            html = store.read(rel, **meta).decode("utf-8")
        else:
            if requested:
                sleep(DELAY_SECONDS)
            requested = True
            data = _fetch(client, path, sleep)
            html = data.decode("utf-8")
            if not parse_page(html):
                stop_reason = f"empty page {n} (not saved)"
                break
            store.put(rel, data, **meta)
        posts = [p for p in parse_page(html) if p.is_author and not p.is_retweet]
        if odd := unparsed_items(html):
            skipped[rel] = odd
        dated = [p.posted_at_utc for p in posts if not p.is_pinned]
        if dated:
            oldest = min(dated) if oldest is None else min(oldest, *dated)
        store.state.update(pages=n, oldest_post_utc=oldest.isoformat() if oldest else None)
        if dated and min(dated) < start:
            stop_reason = "reached since"
            break
        nxt = next_cursor_path(html)
        if nxt is None:
            stop_reason = f"no cursor after page {n}"
            break
        if nxt in seen_cursors:
            stop_reason = f"cursor repeated after page {n}"
            break
        seen_cursors.add(nxt)
        path = nxt
        cursor = nxt.split("cursor=", 1)[1]
    store.state["stop_reason"] = stop_reason
    store.state["non_tweet_cards"] = skipped
    return store.save()
