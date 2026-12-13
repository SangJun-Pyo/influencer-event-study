import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from study.collect.youtube_fetch import collect, trim_info
from study.structure import HashMismatch, load_videos


def _ts(y: int, m: int, d: int, h: int = 12) -> int:
    return int(datetime(y, m, d, h, tzinfo=UTC).timestamp())


# newest first, like a channel tab
VIDEOS = {
    "new1": _ts(2026, 12, 8),  # after the window
    "in1": _ts(2026, 12, 6, 23),  # last UTC day of the window
    "in2": _ts(2026, 9, 1),
    "notr": _ts(2026, 7, 1),  # no transcript
    "in3": _ts(2026, 6, 4, 0),  # first day
    "old1": _ts(2026, 6, 3, 23),
    "old2": _ts(2026, 5, 1),
    "old3": _ts(2026, 4, 1),
    "old4": _ts(2026, 3, 1),
    "old5": _ts(2026, 2, 1),
    "old6": _ts(2026, 1, 1),  # never extracted: walk stops after 5 old in a row
}
STREAMS = {"upcoming": None, "live1": _ts(2026, 10, 10), "in2": VIDEOS["in2"]}


class NoTranscriptFound(Exception):
    pass


class RequestBlocked(Exception):
    pass


class Fake:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.blocked = False

    def list_tab(self, handle: str, tab: str) -> list[str]:
        self.calls.append(f"list:{tab}")
        return list(VIDEOS if tab == "videos" else STREAMS)

    def video_info(self, vid: str) -> dict[str, Any]:
        self.calls.append(f"info:{vid}")
        ts = {**VIDEOS, **STREAMS}[vid]
        return {
            "id": vid,
            "title": f"제목 {vid}",
            "description": "설명",
            "timestamp": ts,
            "upload_date": None,
            "duration": 600,
            "view_count": 1,
            "channel": "채널",
            "webpage_url": f"https://www.youtube.com/watch?v={vid}",
            "tags": ["주식"],
            "live_status": "was_live" if vid == "live1" else "not_live",
            # a live replay's `timestamp` is the end of the broadcast; this is the start
            "release_timestamp": ts - 3600 if vid == "live1" else None,
            "formats": ["dropped"],
        }

    def transcript(self, vid: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        self.calls.append(f"tr:{vid}")
        if self.blocked:
            raise RequestBlocked("ip blocked")
        if vid == "notr":
            raise NoTranscriptFound(vid)
        segs = [
            {"text": "삼성전자", "start": 0.0, "duration": 1.5},
            {"text": "매수", "start": 1.5, "duration": 1.0},
        ]
        return segs, {"language_code": "ko", "is_generated": True}


def _run(out: Path, fake: Fake) -> dict:
    return collect(
        out,
        "chan",
        date(2026, 6, 4),
        date(2026, 12, 6),
        list_tab=fake.list_tab,
        video_info=fake.video_info,
        fetch_transcript=fake.transcript,
        sleep=lambda s: None,
        log=lambda s: None,
    )


def test_in_window_videos_saved_and_old_tail_not_extracted(tmp_path: Path) -> None:
    fake = Fake()
    m = _run(tmp_path, fake)
    saved = sorted(p.stem for p in (tmp_path / "info").glob("*.json"))
    assert saved == ["in1", "in2", "in3", "live1", "notr"]
    assert m["in_window"] == 5
    assert "info:old6" not in fake.calls
    assert fake.calls.count("info:in2") == 1  # seen in both tabs, extracted once
    assert set(m["out_of_window"]) == {"new1", "old1", "old2", "old3", "old4", "old5", "upcoming"}


def test_info_is_trimmed(tmp_path: Path) -> None:
    _run(tmp_path, Fake())
    info = json.loads((tmp_path / "info" / "in1.json").read_text(encoding="utf-8"))
    assert "formats" not in info
    assert info["timestamp"] == VIDEOS["in1"] and info["title"] == "제목 in1"
    assert set(info) == set(trim_info({}))


def test_missing_transcript_is_recorded_not_raised(tmp_path: Path) -> None:
    m = _run(tmp_path, Fake())
    assert m["transcript_failures"] == {"notr": "NoTranscriptFound"}
    seg = json.loads((tmp_path / "transcripts" / "in1.json").read_text(encoding="utf-8"))
    assert seg[0] == {"text": "삼성전자", "start": 0.0, "duration": 1.5}


def test_manifest_hashes_and_second_run_fetches_nothing(tmp_path: Path) -> None:
    _run(tmp_path, Fake())
    fake = Fake()
    m = _run(tmp_path, fake)
    assert fake.calls == []
    paths = {f["path"] for f in m["files"]}
    assert "listing/videos.json" in paths and "transcripts/in3.json" in paths
    entry = next(f for f in m["files"] if f["path"] == "transcripts/in1.json")
    assert entry["is_generated"] is True and len(entry["sha256"]) == 64


def test_blocked_transcripts_stop_and_resume(tmp_path: Path) -> None:
    fake = Fake()
    fake.blocked = True
    m = _run(tmp_path, fake)
    assert "stopped" in m and not (tmp_path / "transcripts").exists()
    m = _run(tmp_path, Fake())
    assert "stopped" not in m
    assert len(list((tmp_path / "transcripts").glob("*.json"))) == 3  # live1 skipped


def test_load_videos_joins_transcript_and_verifies_hashes(tmp_path: Path) -> None:
    _run(tmp_path, Fake())
    vids = load_videos(tmp_path)
    assert [v.id for v in vids] == ["in3", "notr", "in2", "live1", "in1"]
    v = vids[0]
    assert v.posted_at_utc == datetime(2026, 6, 4, 0, tzinfo=UTC)
    assert v.transcript_text == "삼성전자 매수"
    assert vids[1].transcript_text is None
    live = next(x for x in vids if x.id == "live1")  # broadcast start, not its end
    assert live.posted_at_utc == datetime(2026, 10, 10, 11, tzinfo=UTC)
    (tmp_path / "transcripts" / "in1.json").write_text("[]", encoding="utf-8")
    with pytest.raises(HashMismatch):
        load_videos(tmp_path)


def test_delay_is_used_between_requests(tmp_path):
    from datetime import date

    from study.collect.youtube_fetch import collect

    slept: list[float] = []
    collect(
        tmp_path, "ch", date(2026, 6, 4), date(2026, 12, 6),
        list_tab=lambda h, t: ["a"] if t == "videos" else [],
        video_info=lambda v: {"id": v, "timestamp": 1785000000, "webpage_url": "u",
                              "live_status": None},
        fetch_transcript=lambda v: ([{"text": "x", "start": 0.0, "duration": 1.0}],
                                    {"language_code": "ko", "is_generated": True}),
        sleep=slept.append, log=lambda s: None, delay=9.0,
    )  # fmt: skip
    assert len(slept) >= 3 and set(slept) == {9.0}  # streams tab, info, transcript


def test_live_replays_get_no_transcript_by_default(tmp_path: Path) -> None:
    fake = Fake()
    m = _run(tmp_path, fake)
    assert "tr:live1" not in fake.calls
    assert not (tmp_path / "transcripts" / "live1.json").exists()
    assert (tmp_path / "info" / "live1.json").exists()  # info is still frozen
    assert m["transcripts_skipped_live"] == 1


def test_include_live_fetches_live_transcripts(tmp_path: Path) -> None:
    fake = Fake()
    collect(
        tmp_path, "chan", date(2026, 6, 4), date(2026, 12, 6),
        list_tab=fake.list_tab, video_info=fake.video_info, fetch_transcript=fake.transcript,
        sleep=lambda s: None, log=lambda s: None, skip_live=False,
    )  # fmt: skip
    assert (tmp_path / "transcripts" / "live1.json").exists()


def test_regular_videos_drops_live_replays(tmp_path: Path) -> None:
    from study.structure import load_videos, regular_videos

    _run(tmp_path, Fake())
    kept, n_live = regular_videos(load_videos(tmp_path))
    assert "live1" not in [v.id for v in kept] and n_live == 1
    assert len(kept) == 4


def test_stop_after_one_blocked_request(tmp_path: Path) -> None:
    fake = Fake()
    fake.blocked = True
    m = collect(
        tmp_path, "chan", date(2026, 6, 4), date(2026, 12, 6),
        list_tab=fake.list_tab, video_info=fake.video_info, fetch_transcript=fake.transcript,
        sleep=lambda s: None, log=lambda s: None, max_retryable=1,
    )  # fmt: skip
    assert "x1" in m["stopped"]
    assert sum(c.startswith("tr:") for c in fake.calls) == 1  # no second blocked request


class MembersOnly(Exception):
    pass


def test_kept_info_failures_are_not_asked_again(tmp_path: Path) -> None:
    fake = Fake()
    original = fake.video_info

    def info(vid: str) -> dict[str, Any]:
        if vid == "in2":
            raise MembersOnly("members only")
        return original(vid)

    run = dict(list_tab=fake.list_tab, fetch_transcript=fake.transcript,
               sleep=lambda s: None, log=lambda s: None)  # fmt: skip
    m = collect(tmp_path, "chan", date(2026, 6, 4), date(2026, 12, 6), video_info=info, **run)
    assert "in2" in m["info_failures"]
    fake.calls.clear()
    m = collect(tmp_path, "chan", date(2026, 6, 4), date(2026, 12, 6), video_info=info,
                retry_info_failures=False, **run)  # fmt: skip
    assert "info:in2" not in fake.calls and "in2" in m["info_failures"]
