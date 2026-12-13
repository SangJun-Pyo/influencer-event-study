from datetime import UTC, date, datetime
from pathlib import Path

from study.collect.serenity import AUTHOR, parse_day, parse_index

FIX = Path(__file__).parent / "fixtures" / "trackserenity"


def _day() -> str:
    return (FIX / "2026-11-30.html").read_text(encoding="utf-8")


def test_index_lists_all_days_with_counts() -> None:
    days = parse_index((FIX / "index.html").read_text(encoding="utf-8"))
    assert len(days) == 167
    assert days[date(2026, 11, 30)] == 24
    assert min(days) == date(2025, 11, 2)


def test_day_page_parses_every_card() -> None:
    posts = parse_day(_day(), date(2026, 11, 30))
    assert len(posts) == 24
    assert len({p.post_id for p in posts}) == 24


def test_post_fields_from_markup() -> None:
    posts = {p.post_id: p for p in parse_day(_day(), date(2026, 11, 30))}
    p = posts["2127450340866011285"]
    assert p.handle == AUTHOR
    assert p.posted_at_utc == datetime(2026, 11, 30, 17, 11, 2, tzinfo=UTC)
    assert p.cashtags == ("NVDA",)
    assert "Jensen's anime revenge arc" in p.text  # HTML entities decoded
    assert p.quoted_handle is None


def test_quote_is_separated_from_own_text() -> None:
    posts = {p.post_id: p for p in parse_day(_day(), date(2026, 11, 30))}
    q = posts["2127266845942329831"]
    assert q.quoted_handle == "elonmusk"
    assert "heard this" in (q.quoted_text or "")
    assert "heard this" not in q.text


def test_author_comes_from_status_url_not_header() -> None:
    # The archive labels every card "Serenity", but this one is a reply by another user.
    posts = {p.post_id: p for p in parse_day(_day(), date(2026, 11, 30))}
    other = posts["2127271296169869446"]
    assert other.handle == "rsiyyds"
    assert not other.is_author
    assert posts["2127450340866011285"].is_author
