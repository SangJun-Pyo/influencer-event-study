"""Freeze transcripts read from YouTube's own transcript panel (ADR 0018, addendum).

The caption API and the audio download were both blocked for our IP. The transcript panel on
the YouTube site still showed the text, so each video's panel was read in the team member's
browser and saved as a browser download `yt_transcript_<id>.json`:

    {"video_id", "url", "title", "fetched_at", "method", "segments": [{"t": "1:02", "text"}]}

`import_downloads` checks each file against the frozen video info, converts it to the shape of
the caption files ([{"text", "start", "duration"}], seconds), and freezes it under
data/raw/youtube/<channel>/panel/ with its own MANIFEST (sha256 of the converted file and of
the original download). The panel shows whole seconds only, so `start` is whole seconds and
`duration` runs to the next line (the last line gets 0).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from study.collect.frozen import FrozenStore, dumps

_TIME = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})$")


def parse_time(t: str) -> int:
    m = _TIME.match(t.strip())
    if not m:
        raise ValueError(f"not a panel timestamp: {t!r}")
    h, mnt, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mnt * 60 + s


def to_rows(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    starts = [parse_time(s["t"]) for s in segments]
    rows = []
    for i, s in enumerate(segments):
        text = (s.get("text") or "").strip()
        if not text:
            continue
        nxt = starts[i + 1] if i + 1 < len(starts) else starts[i]
        gap = float(max(0, nxt - starts[i]))
        rows.append({"text": text, "start": float(starts[i]), "duration": gap})
    return rows


def _channel_of(base: Path, video_id: str) -> str | None:
    for ch in sorted(p.name for p in base.iterdir() if p.is_dir()):
        if (base / ch / "info" / f"{video_id}.json").exists():
            return ch
    return None


def import_downloads(downloads: Path, base: Path, log: Any = print) -> dict[str, Any]:
    """Freeze every yt_transcript_<id>.json in `downloads` into base/<channel>/panel."""
    stores: dict[str, FrozenStore] = {}
    report: dict[str, Any] = {"imported": 0, "already": 0, "unknown_video": [], "bad_file": []}
    for f in sorted(downloads.glob("yt_transcript_*.json")):
        raw = f.read_bytes()
        try:
            d = json.loads(raw.decode("utf-8"))
            vid = d["video_id"]
            rows = to_rows(d["segments"])
        except (ValueError, KeyError, TypeError) as e:
            report["bad_file"].append(f"{f.name}: {type(e).__name__}: {e}")
            continue
        if f.stem != f"yt_transcript_{vid}":
            report["bad_file"].append(f"{f.name}: file name does not match video_id {vid}")
            continue
        ch = _channel_of(base, vid)
        if ch is None:
            report["unknown_video"].append(vid)
            continue
        store = stores.get(ch) or stores.setdefault(ch, FrozenStore(
            base / ch / "panel",
            {"source": "YouTube transcript panel, read in the browser (ADR 0018)",
             "shape": "text, start (whole seconds), duration (to the next line)"},
        ))  # fmt: skip
        rel = f"transcripts/{vid}.json"
        if store.has(rel):
            report["already"] += 1
            continue
        if not rows:
            report["bad_file"].append(f"{f.name}: no text")
            continue
        store.put(rel, dumps(rows), video_id=vid, title=d.get("title"),
                  fetched_at=d.get("fetched_at"), method=d.get("method"),
                  download_sha256=hashlib.sha256(raw).hexdigest())  # fmt: skip
        report["imported"] += 1
    for ch, store in stores.items():
        m = store.save()
        report[f"{ch}_files"] = len(m["files"])
    log(json.dumps(report, ensure_ascii=False))
    return report
