"""Serenity (@aleabitoreddit) post archive: parse trackserenity.com day pages.

The archive labels every card "Serenity", including replies written by other
users. The author is therefore taken from the "Open on X" status URL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from bs4 import BeautifulSoup

AUTHOR = "aleabitoreddit"
BASE_URL = "https://www.trackserenity.com"

_DAY_HREF = re.compile(r"^/posts/(\d{4}-\d{2}-\d{2})$")
_COUNT = re.compile(r"(\d+)\s*$")
_STATUS = re.compile(r"^https://(?:x|twitter)\.com/([^/]+)/status/(\d+)")


@dataclass(frozen=True)
class ArchivePost:
    post_id: str
    handle: str
    posted_at_utc: datetime
    archive_date: date
    text: str
    cashtags: tuple[str, ...]
    quoted_handle: str | None
    quoted_text: str | None

    @property
    def is_author(self) -> bool:
        return self.handle.lower() == AUTHOR

    @property
    def starts_with_mention(self) -> bool:
        return self.text.lstrip().startswith("@")


def parse_index(html: str) -> dict[date, int]:
    """Return {day: post count} from the /posts index page."""
    soup = BeautifulSoup(html, "html.parser")
    days: dict[date, int] = {}
    for a in soup.find_all("a", href=True):
        m = _DAY_HREF.match(str(a["href"]))
        if not m:
            continue
        c = _COUNT.search(a.get_text(strip=True))
        if c is None:
            continue  # prev/next navigation links carry no count
        days[date.fromisoformat(m.group(1))] = int(c.group(1))
    return days


def parse_day(html: str, archive_date: date) -> list[ArchivePost]:
    soup = BeautifulSoup(html, "html.parser")
    posts: list[ArchivePost] = []
    for card in soup.select("article.feed-card"):
        link = next(
            (a for a in card.find_all("a", href=True) if _STATUS.match(str(a["href"]))), None
        )
        if link is None:
            raise ValueError(f"card without status link: {card.get('id')}")
        m = _STATUS.match(str(link["href"]))
        assert m is not None
        handle, post_id = m.group(1), m.group(2)
        time_tag = card.find("time")
        if time_tag is None or not time_tag.get("datetime"):
            raise ValueError(f"card without time: {post_id}")
        posted = datetime.fromisoformat(str(time_tag["datetime"]).replace("Z", "+00:00"))
        p = card.find("p", recursive=False)
        text = p.get_text() if p is not None else ""
        quote = card.find("blockquote")
        q_handle = q_text = None
        if quote is not None:
            strong = quote.find("strong")
            span = quote.find("span")
            q_handle = strong.get_text(strip=True).lstrip("@") if strong else None
            q_text = span.get_text() if span else quote.get_text()
        tags = tuple(
            a.get_text(strip=True).lstrip("$") for a in card.select(".cashtag-row a.cashtag")
        )
        posts.append(
            ArchivePost(
                post_id=post_id,
                handle=handle,
                posted_at_utc=posted,
                archive_date=archive_date,
                text=text,
                cashtags=tags,
                quoted_handle=q_handle,
                quoted_text=q_text,
            )
        )
    return posts
