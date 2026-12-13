import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from study.collect.frozen import FrozenStore, dumps
from study.collect.youtube_panel import import_downloads, parse_time, to_rows
from study.structure import load_videos


def test_parse_time() -> None:
    assert parse_time("0:06") == 6
    assert parse_time("23:19") == 23 * 60 + 19
    assert parse_time("1:02:03") == 3723
    with pytest.raises(ValueError):
        parse_time("6초")


def test_rows_run_to_the_next_line_and_drop_empty_text() -> None:
    rows = to_rows([{"t": "0:05", "text": "[음악]"}, {"t": "0:06", "text": " "}, {"t": "0:08", "text": "안녕하세요."}])
    assert rows == [
        {"text": "[음악]", "start": 5.0, "duration": 1.0},
        {"text": "안녕하세요.", "start": 8.0, "duration": 0.0},
    ]


def _channel(base: Path, ch: str, vid: str, caption: str | None = None) -> Path:
    store = FrozenStore(base / ch, {"channel_handle": ch})
    info = {"id": vid, "channel": ch, "title": "t", "description": "", "duration": 60,
            "timestamp": int(datetime(2026, 7, 1, tzinfo=UTC).timestamp()), "live_status": "not_live",
            "release_timestamp": None}
    store.put(f"info/{vid}.json", dumps(info))
    if caption is not None:
        store.put(f"transcripts/{vid}.json", dumps([{"text": caption, "start": 0.0, "duration": 1.0}]))
    return base / ch


def _download(folder: Path, vid: str, text: str, name: str | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    d = {"video_id": vid, "url": f"https://www.youtube.com/watch?v={vid}", "title": "제목",
         "fetched_at": "2026-12-11T12:00:00Z", "method": "youtube transcript panel (browser)",
         "segments": [{"t": "0:01", "text": text}, {"t": "0:04", "text": "끝"}]}
    (folder / (name or f"yt_transcript_{vid}.json")).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def test_import_freezes_per_channel_and_is_idempotent(tmp_path: Path) -> None:
    base = tmp_path / "youtube"
    _channel(base, "chanA", "v1")
    _channel(base, "chanB", "v2")
    dl = tmp_path / "dl"
    _download(dl, "v1", "삼성전자")
    _download(dl, "v2", "하이닉스")
    _download(dl, "zzz", "모르는 영상")
    _download(dl, "v1", "x", name="yt_transcript_other.json")  # name does not match the id
    r = import_downloads(dl, base, log=lambda s: None)
    assert r["imported"] == 2 and r["unknown_video"] == ["zzz"] and len(r["bad_file"]) == 1
    rows = json.loads((base / "chanA" / "panel" / "transcripts" / "v1.json").read_text(encoding="utf-8"))
    assert rows[0] == {"text": "삼성전자", "start": 1.0, "duration": 3.0}
    m = json.loads((base / "chanA" / "panel" / "MANIFEST.json").read_text(encoding="utf-8"))
    assert m["files"][0]["video_id"] == "v1" and len(m["files"][0]["download_sha256"]) == 64
    again = import_downloads(dl, base, log=lambda s: None)
    assert again["imported"] == 0 and again["already"] == 2


def test_load_videos_prefers_the_panel_and_says_which(tmp_path: Path) -> None:
    base = tmp_path / "youtube"
    raw = _channel(base, "chan", "v1", caption="자막 API 문장")
    [v] = load_videos(raw)
    assert v.transcript_text == "자막 API 문장" and v.transcript_source == "captions"
    _download(tmp_path / "dl", "v1", "패널 문장")
    import_downloads(tmp_path / "dl", base, log=lambda s: None)
    [v] = load_videos(raw)
    assert v.transcript_text == "패널 문장 끝" and v.transcript_source == "panel"
