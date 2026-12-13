"""KawzInvests (@KawzInvests) timeline: parse teapaw.org (Nitter-style) pages.

A page lists `.timeline-item` cards newest first. Retweets carry the original
author's handle and date: retweets of other accounts are dropped by `own_posts`;
a retweet of the author's own post is kept as that post (deduped by id).
The mirror does not mark the pinned post. It repeats as the first card of every
page; it is detected as a first card whose status id is older than the next own
card (X ids grow with time).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from urllib.parse import unquote

from bs4 import BeautifulSoup, Tag

AUTHOR = "KawzInvests"
BASE_URL = "https://teapaw.org"
TIMELINE_PATH = f"/{AUTHOR}/with_replies"

_STATUS = re.compile(r"^/([^/]+)/status/(\d+)")
_CASHTAG_HREF = re.compile(r"^/search\?q=%24([A-Za-z0-9._]+)", re.IGNORECASE)
_DATE_FMT = "%b %d, %Y · %I:%M %p UTC"


@dataclass(frozen=True)
class TimelinePost:
    post_id: str
    handle: str
    posted_at_utc: datetime
    text: str
    cashtags: tuple[str, ...]
    is_retweet: bool
    is_pinned: bool
    reply_to: tuple[str, ...]
    quoted_handle: str | None
    quoted_id: str | None
    quoted_text: str | None

    @property
    def is_author(self) -> bool:
        return self.handle.lower() == AUTHOR.lower()

    @property
    def is_reply(self) -> bool:
        return bool(self.reply_to)

    @property
    def is_quote(self) -> bool:
        return self.quoted_id is not None


def parse_date(title: str) -> datetime:
    """'Dec 9, 2026 · 12:14 AM UTC' -> aware UTC datetime."""
    return datetime.strptime(title.strip(), _DATE_FMT).replace(tzinfo=UTC)


def _own(tag: Tag, selector: str) -> Tag | None:
    """First match of selector inside tag but outside any quoted tweet."""
    for el in tag.select(selector):
        if el.find_parent("div", class_="quote") is None:
            return el
    return None


def _cashtags(content: Tag | None) -> tuple[str, ...]:
    if content is None:
        return ()
    tags: list[str] = []
    for a in content.find_all("a", href=True):
        m = _CASHTAG_HREF.match(str(a["href"]))
        if m:
            sym = unquote(m.group(1)).upper()
            if sym not in tags:
                tags.append(sym)
    return tuple(tags)


def _parse_item(item: Tag) -> TimelinePost:
    link = item.find("a", class_="tweet-link", href=True)
    if link is None:
        raise ValueError("timeline item without tweet-link")
    m = _STATUS.match(str(link["href"]))
    if m is None:
        raise ValueError(f"unexpected tweet-link: {link['href']}")
    handle, post_id = m.group(1), m.group(2)
    date_a = _own(item, ".tweet-date a[title]")
    if date_a is None:
        raise ValueError(f"item without date: {post_id}")
    content = _own(item, ".tweet-content")
    reply = _own(item, ".replying-to")
    reply_to = (
        tuple(a.get_text(strip=True).lstrip("@") for a in reply.find_all("a"))
        if reply is not None
        else ()
    )
    q_handle = q_id = q_text = None
    quote = item.select_one("div.quote")
    if quote is not None:
        ql = quote.find("a", class_="quote-link", href=True)
        qm = _STATUS.match(str(ql["href"])) if ql is not None else None
        if qm is not None:
            q_handle, q_id = qm.group(1), qm.group(2)
        qt = quote.select_one(".quote-text")
        q_text = qt.get_text() if qt is not None else None
    return TimelinePost(
        post_id=post_id,
        handle=handle,
        posted_at_utc=parse_date(str(date_a["title"])),
        text=content.get_text() if content is not None else "",
        cashtags=_cashtags(content),
        is_retweet=_own(item, ".retweet-header") is not None,
        is_pinned=_own(item, ".pinned") is not None,
        reply_to=reply_to,
        quoted_handle=q_handle,
        quoted_id=q_id,
        quoted_text=q_text,
    )


def _is_tweet(item: Tag) -> bool:
    return item.find("a", class_="tweet-link", href=True) is not None


def unparsed_items(html: str) -> list[str]:
    """Timeline cards that are not tweets (e.g. 'more replies' or 'unavailable' boxes)."""
    soup = BeautifulSoup(html, "html.parser")
    return [
        " ".join([*it.get("class", []), it.get_text(" ", strip=True)[:80]]).strip()
        for it in soup.select("div.timeline-item")
        if not _is_tweet(it)
    ]


def parse_page(html: str) -> list[TimelinePost]:
    """Tweets on one page. Non-tweet cards are skipped (see `unparsed_items`)."""
    soup = BeautifulSoup(html, "html.parser")
    posts = [_parse_item(it) for it in soup.select("div.timeline-item") if _is_tweet(it)]
    own = [p for p in posts if not p.is_retweet]
    if len(own) >= 2 and own[0] is posts[0]:
        if int(own[0].post_id) < int(own[1].post_id):
            posts[0] = replace(posts[0], is_pinned=True)
    return posts


def next_cursor_path(html: str) -> str | None:
    """Relative URL of the 'Load more' link, or None at the end of the timeline."""
    soup = BeautifulSoup(html, "html.parser")
    hrefs = [
        str(a["href"]) for a in soup.select("div.show-more a[href]") if "cursor=" in str(a["href"])
    ]
    return hrefs[-1] if hrefs else None


def own_posts(pages: list[list[TimelinePost]]) -> list[TimelinePost]:
    """Author's own posts (replies, quotes, self-retweets kept), deduped by id."""
    seen: set[str] = set()
    out: list[TimelinePost] = []
    for page in pages:
        for p in page:
            if not p.is_author or p.post_id in seen:
                continue
            seen.add(p.post_id)
            out.append(p)
    return out
