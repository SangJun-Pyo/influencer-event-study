from datetime import UTC, date, datetime

from study.events import Mention, build_events, event_day

# Mon 2026-11-23 .. Fri 2026-12-04, with Thanksgiving 11-26 closed.
DAYS = [date(2026, 11, d) for d in (23, 24, 25, 27, 30)] + [date(2026, 12, d) for d in (1, 2, 3, 4)]


def test_post_before_close_maps_to_same_day() -> None:
    # 15:59 ET = 20:59 UTC (EST, UTC-5)
    assert event_day(datetime(2026, 11, 24, 20, 59, tzinfo=UTC), DAYS) == date(2026, 11, 24)


def test_post_after_close_maps_to_next_trading_day() -> None:
    assert event_day(datetime(2026, 11, 24, 21, 0, tzinfo=UTC), DAYS) == date(2026, 11, 25)


def test_holiday_and_weekend_roll_forward() -> None:
    thanksgiving = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
    assert event_day(thanksgiving, DAYS) == date(2026, 11, 27)
    saturday = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
    assert event_day(saturday, DAYS) == date(2026, 11, 30)


def test_after_last_known_day_is_none() -> None:
    assert event_day(datetime(2026, 12, 5, 15, 0, tzinfo=UTC), DAYS) is None


def _m(pid: str, sym: str, ts: datetime, role: str = "thesis", stance: str = "positive") -> Mention:
    return Mention(
        post_id=pid,
        symbol=sym,
        posted_at_utc=ts,
        role=role,
        stance=stance,
        confidence="high",
        row_key=f"{pid}#1",
    )


def test_first_mention_filter_drops_repeat_within_window() -> None:
    ms = [
        _m("1", "NVDA", datetime(2026, 11, 23, 15, tzinfo=UTC)),
        _m("2", "NVDA", datetime(2026, 11, 25, 15, tzinfo=UTC)),  # 2 trading days later
        _m("3", "AMD", datetime(2026, 11, 25, 15, tzinfo=UTC)),
    ]
    ev, excl = build_events(ms, DAYS, gap_days=3)
    assert [(e.symbol, e.t0) for e in ev] == [
        ("NVDA", date(2026, 11, 23)),
        ("AMD", date(2026, 11, 25)),
    ]
    assert excl["repeat_within_gap"] == 1


def test_any_role_mention_counts_as_prior_attention() -> None:
    ms = [
        _m("1", "NVDA", datetime(2026, 11, 23, 15, tzinfo=UTC), role="mention", stance="neutral"),
        _m("2", "NVDA", datetime(2026, 11, 24, 15, tzinfo=UTC)),
    ]
    ev, _ = build_events(ms, DAYS, gap_days=3)
    # The thesis on 11-24 follows a mention 1 day earlier: not a first mention.
    assert [e.t0 for e in ev if e.role == "thesis"] == []


def test_same_day_same_symbol_collapses_to_one_event() -> None:
    ms = [
        _m("1", "NVDA", datetime(2026, 11, 23, 14, tzinfo=UTC)),
        _m("2", "NVDA", datetime(2026, 11, 23, 15, tzinfo=UTC), stance="negative"),
    ]
    ev, excl = build_events(ms, DAYS, gap_days=3)
    assert len(ev) == 1 and ev[0].post_id == "1"
    assert excl["same_event_day"] == 1


def test_mention_after_sample_end_is_excluded() -> None:
    ev, excl = build_events([_m("1", "NVDA", datetime(2026, 12, 6, tzinfo=UTC))], DAYS, 3)
    assert ev == [] and excl["after_price_data"] == 1
