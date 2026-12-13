"""Download YouTube video metadata and Korean transcripts for one channel and freeze them.

Steps per channel (all resumable; saved files are never fetched again):
1. listing/<tab>.json: video ids of the `videos` and `streams` tabs, newest first
   (yt-dlp flat playlist, saved once).
2. info/<id>.json: per-video yt-dlp extract trimmed to the fields below. The exact
   upload `timestamp` needs a per-video extract. A tab walk stops after
   STOP_AFTER_OLD consecutive videos uploaded before `since`. Out-of-window videos
   are recorded in MANIFEST.json (`out_of_window`) so a rerun does not re-extract them.
3. transcripts/<id>.json: youtube-transcript-api segments (text, start, duration),
   Korean, auto-generated allowed. "No transcript" is recorded in
   `transcript_failures`, not raised.

The window is by UTC upload day, the same rule as the X sources.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from study.collect.frozen import FrozenStore, dumps

DELAY_SECONDS = 1.5
STOP_AFTER_OLD = 5
TABS = ("videos", "streams")
LANGS = ["ko"]
INFO_FIELDS = (
    "id",
    "title",
    "description",
    "timestamp",
    "upload_date",
    "duration",
    "view_count",
    "channel",
    "webpage_url",
    "tags",
    # kept to tell live replays apart; `release_timestamp` is the broadcast start
    "live_status",
    "was_live",
    "release_timestamp",
)
# a failure of these kinds means the video has no usable Korean transcript
PERMANENT_TRANSCRIPT_ERRORS = {
    "NoTranscriptFound",
    "TranscriptsDisabled",
    "VideoUnavailable",
    "VideoUnplayable",
    "AgeRestricted",
    "InvalidVideoId",
}
MAX_RETRYABLE_IN_A_ROW = 3

ListTab = Callable[[str, str], list[str]]
VideoInfo = Callable[[str], dict[str, Any]]
FetchTranscript = Callable[[str], tuple[list[dict[str, Any]], dict[str, Any]]]


def _ydl_opts(**extra: Any) -> dict[str, Any]:
    return {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        # without this YouTube serves machine-translated English titles
        "extractor_args": {"youtube": {"lang": ["ko"]}},
        "http_headers": {"Accept-Language": "ko-KR,ko;q=0.9"},
        **extra,
    }


def ytdlp_list_tab(handle: str, tab: str) -> list[str]:
    import yt_dlp

    url = f"https://www.youtube.com/@{handle}/{tab}"
    with yt_dlp.YoutubeDL(_ydl_opts(extract_flat="in_playlist")) as ydl:
        try:
            r = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as e:
            if "does not have a" in str(e):  # channel has no such tab
                return []
            raise
    return [e["id"] for e in (r or {}).get("entries") or [] if e and e.get("id")]


def ytdlp_video_info(video_id: str) -> dict[str, Any]:
    import yt_dlp

    with yt_dlp.YoutubeDL(_ydl_opts()) as ydl:
        r = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    return dict(r or {})


def api_fetch_transcript(video_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from youtube_transcript_api import YouTubeTranscriptApi

    t = YouTubeTranscriptApi().fetch(video_id, languages=LANGS)
    meta = {"language_code": t.language_code, "is_generated": t.is_generated}
    return t.to_raw_data(), meta


def trim_info(info: dict[str, Any]) -> dict[str, Any]:
    return {k: info.get(k) for k in INFO_FIELDS}


def _day(ts: int) -> date:
    return datetime.fromtimestamp(ts, UTC).date()


def collect(
    out: Path,
    handle: str,
    since: date,
    until: date,
    list_tab: ListTab = ytdlp_list_tab,
    video_info: VideoInfo = ytdlp_video_info,
    fetch_transcript: FetchTranscript = api_fetch_transcript,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
    delay: float = DELAY_SECONDS,
    skip_live: bool = True,
    retry_info_failures: bool = True,
    max_retryable: int = MAX_RETRYABLE_IN_A_ROW,
) -> dict:
    store = FrozenStore(
        out,
        {
            "source": f"https://www.youtube.com/@{handle}",
            "channel_handle": handle,
            "since": since.isoformat(),
            "until": until.isoformat(),
            "window_rule": "UTC upload day of yt-dlp `timestamp`",
            "transcript_languages": LANGS,
        },
    )
    st = store.state
    out_of_window: dict[str, Any] = st.setdefault("out_of_window", {})
    info_failures: dict[str, str] = st.setdefault("info_failures", {})
    tr_failures: dict[str, str] = st.setdefault("transcript_failures", {})
    if retry_info_failures:
        info_failures.clear()  # retried every run unless asked not to (e.g. members-only videos)
    busy = False

    def pause() -> None:
        nonlocal busy
        if busy:
            sleep(delay)
        busy = True

    # 1-2. listings and per-video info
    in_window: list[str] = []
    for tab in TABS:
        rel = f"listing/{tab}.json"
        url = f"https://www.youtube.com/@{handle}/{tab}"
        if store.has(rel):
            ids = json.loads(store.read(rel, url=url))["ids"]
        else:
            pause()
            ids = list_tab(handle, tab)
            store.put(rel, dumps({"tab": tab, "url": url, "ids": ids}), url=url)
        old_run = 0
        for vid in ids:
            if vid in in_window:
                continue
            irel = f"info/{vid}.json"
            if store.has(irel):
                ts = json.loads(store.read(irel, url=f"youtube:{vid}"))["timestamp"]
            elif vid in out_of_window:
                ts = out_of_window[vid]["timestamp"]
            elif vid in info_failures:  # kept from an earlier run: not asked again
                continue
            else:
                pause()
                try:
                    info = trim_info(video_info(vid))
                except Exception as e:  # members-only, private, removed ...
                    info_failures[vid] = f"{type(e).__name__}: {str(e)[:200]}"
                    store.save()
                    continue
                ts = info["timestamp"]
                if ts is not None and since <= _day(ts) <= until:
                    store.put(irel, dumps(info), url=info["webpage_url"])
                    log(f"info {tab} {vid} {_day(ts)}")
                else:
                    out_of_window[vid] = {
                        "tab": tab,
                        "timestamp": ts,
                        "live_status": info["live_status"],
                    }
                    store.save()
            if ts is None:  # upcoming stream: not yet uploaded
                continue
            if _day(ts) < since:
                old_run += 1
                if old_run >= STOP_AFTER_OLD:
                    break
                continue
            old_run = 0
            if _day(ts) <= until:
                in_window.append(vid)
    st["in_window"] = len(in_window)

    # 3. transcripts (live replays are out of the Korean sample: ADR 0011)
    retryable_in_a_row = 0
    skipped_live = 0
    for vid in in_window:
        if skip_live:
            info = json.loads(store.read(f"info/{vid}.json", url=f"youtube:{vid}"))
            if info.get("live_status") == "was_live":
                skipped_live += 1
                continue
        trel = f"transcripts/{vid}.json"
        if store.has(trel):
            store.read(trel, video_id=vid)
            continue
        if vid in tr_failures:
            continue
        pause()
        try:
            segments, meta = fetch_transcript(vid)
        except Exception as e:
            name = type(e).__name__
            if name in PERMANENT_TRANSCRIPT_ERRORS:
                tr_failures[vid] = name
                store.save()
                log(f"no transcript {vid}: {name}")
                continue
            retryable_in_a_row += 1
            log(f"transcript error {vid}: {name} {str(e)[:120]}")
            if retryable_in_a_row >= max_retryable:
                st["stopped"] = f"transcripts: {name} x{retryable_in_a_row}; rerun to resume"
                st["transcripts_skipped_live"] = skipped_live
                return store.save()
            continue
        retryable_in_a_row = 0
        rows = [
            {"text": s["text"], "start": s["start"], "duration": s["duration"]} for s in segments
        ]
        store.put(trel, dumps(rows), video_id=vid, **meta)
        log(f"transcript {vid} segments={len(rows)}")
    st.pop("stopped", None)
    st["transcripts_skipped_live"] = skipped_live
    return store.save()
