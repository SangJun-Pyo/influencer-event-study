import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from study.collect.kawz import next_cursor_path, own_posts, parse_date, parse_page
from study.collect.kawz_fetch import collect
from study.structure import HashMismatch, load_kawz_posts

FIX = Path(__file__).parent / "fixtures" / "teapaw"
P1 = (FIX / "page1.html").read_text(encoding="utf-8")
P2 = (FIX / "page2.html").read_text(encoding="utf-8")
PINNED = "2123865468351996294"


def test_parse_date() -> None:
    assert parse_date("Dec 9, 2026 · 12:14 AM UTC") == datetime(2026, 12, 9, 0, 14, tzinfo=UTC)
    assert parse_date("Nov 20, 2026 · 7:46 PM UTC") == datetime(2026, 11, 20, 19, 46, tzinfo=UTC)


def test_parse_page_fields() -> None:
    posts = {p.post_id: p for p in parse_page(P1)}
    pinned = posts[PINNED]
    assert pinned.is_pinned and not pinned.is_retweet
    assert pinned.quoted_handle == "KawzInvests" and pinned.quoted_id == "2049300747401957812"
    assert pinned.quoted_text is not None and pinned.quoted_text.startswith("The five conditions")
    assert pinned.text.startswith("You are living through")
    reply = posts["2130465786565116026"]
    assert reply.reply_to == ("ChairmansLedger", "callebtc") and reply.is_reply
    assert reply.posted_at_utc == datetime(2026, 12, 9, 0, 53, tzinfo=UTC)
    net = posts["2130456057160032258"]
    assert net.cashtags == ("NET",) and net.is_quote and not net.is_reply
    rt = posts["1897671125775138945"]
    assert rt.is_retweet and rt.handle == "elonmusk" and not rt.is_author


def test_pinned_repeats_on_later_pages_and_is_detected() -> None:
    first = parse_page(P2)[0]
    assert first.post_id == PINNED and first.is_pinned
    assert not any(p.is_pinned for p in parse_page(P2)[1:])


def test_cursor_link_ignores_load_newest() -> None:
    nxt = next_cursor_path(P2)
    assert nxt is not None and nxt.startswith("/KawzInvests/with_replies?cursor=")


def test_own_posts_drop_others_retweets_keep_self_retweet_and_dedupe() -> None:
    posts = own_posts([parse_page(P1), parse_page(P2)])
    ids = [p.post_id for p in posts]
    assert ids.count(PINNED) == 1
    assert "1897671125775138945" not in ids  # retweet of @elonmusk
    assert "2128537061422502235" in ids  # the author's own post, retweeted by the author


def _client(calls: list[str]) -> httpx.Client:
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url.raw_path, "ascii"))
        body = P1 if "cursor=" not in str(req.url) else P2
        return httpx.Response(200, content=body.encode("utf-8"))

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="https://teapaw.org")


def _run(out: Path, calls: list[str], since: date = date(2026, 12, 6)) -> dict:
    with _client(calls) as c:
        return collect(out, since, date(2026, 12, 6), client=c, sleep=lambda s: None)


def test_collect_follows_cursor_until_older_than_since(tmp_path: Path) -> None:
    calls: list[str] = []
    m = _run(tmp_path, calls)
    assert len(calls) == 2 and calls[0] == "/KawzInvests/with_replies"
    assert "cursor=" in calls[1]
    assert m["stop_reason"] == "reached since" and m["pages"] == 2
    assert m["oldest_post_utc"] == "2026-12-05T20:58:00+00:00"
    files = {f["path"]: f for f in m["files"]}
    assert files["pages/0001.html"]["cursor"] is None
    assert files["pages/0002.html"]["cursor"] == next_cursor_path(P1).split("cursor=", 1)[1]
    assert m["non_tweet_cards"] == {"pages/0002.html": ["timeline-item show-more Load newest"]}


def test_never_requests_search_or_hashtag(tmp_path: Path) -> None:
    calls: list[str] = []
    _run(tmp_path, calls)
    assert not any("/search" in c or "/hashtag" in c for c in calls)


def test_second_run_reads_pages_from_disk(tmp_path: Path) -> None:
    _run(tmp_path, [])
    calls: list[str] = []
    m = _run(tmp_path, calls)
    assert calls == [] and m["pages"] == 2


def test_timeout_is_retried(tmp_path: Path) -> None:
    n = {"i": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        n["i"] += 1
        if n["i"] == 1:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, content=P2.encode("utf-8"))

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="https://teapaw.org") as c:
        m = collect(tmp_path, date(2026, 12, 6), date(2026, 12, 6), client=c, sleep=lambda s: None)
    assert m["pages"] == 1


def test_rate_limit_is_retried(tmp_path: Path) -> None:
    n = {"i": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        n["i"] += 1
        if n["i"] == 1:
            return httpx.Response(429)
        return httpx.Response(200, content=P2.encode("utf-8"))

    waits: list[float] = []
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="https://teapaw.org") as c:
        m = collect(tmp_path, date(2026, 12, 6), date(2026, 12, 6), client=c, sleep=waits.append)
    assert waits[0] == 30.0 and m["pages"] == 1


def test_load_kawz_posts_window_and_hash_check(tmp_path: Path) -> None:
    # the mock serves page 2 for every cursor, so the walk stops on the repeated cursor
    m = _run(tmp_path, [], since=date(2026, 12, 4))
    assert m["stop_reason"] == "cursor repeated after page 3"
    res = load_kawz_posts(tmp_path)
    ids = [p.post_id for p in res.posts]
    # window 12-04..12-06: Dec 5 reply only (pinned 11-20, Dec 3, Dec 7-9 are outside)
    assert ids == ["2129319447512928438"]
    assert res.excluded["retweet_of_other"] == 1
    assert res.excluded["duplicate"] == 1 + 5  # pinned on page 2, all of page 3
    page = tmp_path / "pages" / "0001.html"
    page.write_bytes(page.read_bytes() + b" ")
    with pytest.raises(HashMismatch):
        load_kawz_posts(tmp_path)


def test_manifest_window(tmp_path: Path) -> None:
    _run(tmp_path, [])
    m = json.loads((tmp_path / "MANIFEST.json").read_text(encoding="utf-8"))
    assert (
        m["since"] == "2026-12-06" and m["source"] == "https://teapaw.org/KawzInvests/with_replies"
    )
