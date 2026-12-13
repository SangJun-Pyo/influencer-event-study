"""Frozen raw files -> one clean table of posts.

Every raw file is checked against MANIFEST.json before it is read, so a run
can only use the snapshot that was collected and submitted.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from study.collect.kawz import TimelinePost, parse_page
from study.collect.serenity import ArchivePost, parse_day


class HashMismatch(RuntimeError):
    pass


@dataclass
class LoadResult:
    posts: list[ArchivePost]
    excluded: Counter[str] = field(default_factory=Counter)


def verified_files(raw: Path) -> dict[str, bytes]:
    """Read every file listed in MANIFEST.json, refusing any changed or missing file."""
    manifest = json.loads((raw / "MANIFEST.json").read_text(encoding="utf-8"))
    out: dict[str, bytes] = {}
    for f in manifest["files"]:
        path = raw / f["path"]
        if not path.exists():
            raise HashMismatch(f"missing raw file: {f['path']}")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != f["sha256"]:
            raise HashMismatch(f"raw file changed since collection: {f['path']}")
        out[f["path"]] = data
    return out


def load_serenity_posts(raw: Path) -> LoadResult:
    files = verified_files(raw)
    res = LoadResult(posts=[])
    seen: set[str] = set()
    for rel in sorted(k for k in files if k.startswith("days/")):
        day = date.fromisoformat(Path(rel).stem)
        for p in parse_day(files[rel].decode("utf-8"), day):
            if p.post_id in seen:
                res.excluded["duplicate"] += 1
                continue
            seen.add(p.post_id)
            if not p.is_author:
                res.excluded["other_author"] += 1
                continue
            res.posts.append(p)
    res.posts.sort(key=lambda p: (p.posted_at_utc, p.post_id))
    return res


@dataclass
class KawzLoadResult:
    posts: list[TimelinePost]
    excluded: Counter[str] = field(default_factory=Counter)


def load_kawz_posts(raw: Path) -> KawzLoadResult:
    """KawzInvests own posts in the window (same rule as `kawz.own_posts`).

    Replies, quotes and self-retweets are kept and flagged; retweets of other
    accounts are dropped. The window is MANIFEST since..until by UTC day. The
    pinned post repeats on every page and is deduped by id.
    """
    files = verified_files(raw)
    manifest = json.loads((raw / "MANIFEST.json").read_text(encoding="utf-8"))
    since = date.fromisoformat(manifest["since"])
    until = date.fromisoformat(manifest["until"])
    res = KawzLoadResult(posts=[])
    seen: set[str] = set()
    kept: list[TimelinePost] = []
    for rel in sorted(k for k in files if k.startswith("pages/")):
        for p in parse_page(files[rel].decode("utf-8")):
            if not p.is_author:
                res.excluded["retweet_of_other" if p.is_retweet else "other_author"] += 1
                continue
            if p.post_id in seen:
                res.excluded["duplicate"] += 1
                continue
            seen.add(p.post_id)
            if not since <= p.posted_at_utc.date() <= until:
                res.excluded["outside_window"] += 1
                continue
            kept.append(p)
    kept.sort(key=lambda p: (p.posted_at_utc, int(p.post_id)))
    res.posts = kept
    return res


@dataclass(frozen=True)
class Video:
    id: str
    channel: str
    posted_at_utc: datetime
    title: str
    description: str
    transcript_text: str | None  # None: no Korean transcript (see MANIFEST failures)
    duration: int | None
    live_status: str | None
    # where transcript_text came from: "panel" (YouTube transcript panel, ADR 0018),
    # "captions" (caption API), or None
    transcript_source: str | None = None


def video_posted_at(info: dict) -> datetime:
    """First public moment: broadcast start for a live replay, else the upload time.

    yt-dlp's `timestamp` of a live replay is when the broadcast ended.
    """
    ts = info["timestamp"]
    if info.get("live_status") == "was_live" and info.get("release_timestamp"):
        ts = info["release_timestamp"]
    return datetime.fromtimestamp(ts, UTC)


def regular_videos(videos: list[Video]) -> tuple[list[Video], int]:
    """Drop live replays (ADR 0011: the Korean sample is regular uploads only); also the count."""
    kept = [v for v in videos if v.live_status != "was_live"]
    return kept, len(videos) - len(kept)


def load_videos(raw: Path) -> list[Video]:
    """Every saved in-window video of one channel, after hash verification, oldest first."""
    files = verified_files(raw)
    # ADR 0018: transcripts read from YouTube's transcript panel win over the caption API, so
    # one source is used wherever the panel has the video
    panel = verified_files(raw / "panel") if (raw / "panel" / "MANIFEST.json").exists() else {}
    videos: list[Video] = []
    for rel in sorted(k for k in files if k.startswith("info/")):
        info = json.loads(files[rel])
        key = f"transcripts/{info['id']}.json"
        t, source = (panel[key], "panel") if key in panel else (files.get(key), "captions")
        text = " ".join(s["text"] for s in json.loads(t)) if t is not None else None
        videos.append(
            Video(
                id=info["id"],
                channel=info["channel"],
                posted_at_utc=video_posted_at(info),
                title=info["title"],
                description=info.get("description") or "",
                transcript_text=text,
                duration=info.get("duration"),
                live_status=info.get("live_status"),
                transcript_source=source if t is not None else None,
            )
        )
    videos.sort(key=lambda v: (v.posted_at_utc, v.id))
    return videos
