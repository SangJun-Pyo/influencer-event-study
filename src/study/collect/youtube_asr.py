"""Transcribe the Korean sample videos on a local GPU (ADR 0018) and freeze the text.

Why: YouTube's caption endpoint blocked our IP (IpBlocked) after a few dozen requests, while
video info requests were never blocked. This downloads only the audio track, transcribes it
with faster-whisper on the local NVIDIA GPU, keeps the text and deletes the audio.

Per channel, into data/raw/youtube/<handle>/asr/ (a FrozenStore of its own):
  transcripts/<id>.json  [{"text", "start", "duration"}], the same shape as the caption files
  MANIFEST.json          sha256 per file, engine and settings, failures, stop reason

The sample is the one the caption collector froze: info/<id>.json in the window, live replays
left out (ADR 0011). Resumable: saved transcripts are never redone.

Polite by design: one download at a time with a random pause, and the run stops at the first
error that looks like rate limiting, so a rerun later resumes where it stopped.
"""

from __future__ import annotations

import json
import os
import queue
import random
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from study.collect.frozen import FrozenStore, dumps

MODEL = "large-v3"
LANGUAGE = "ko"
COMPUTE_TYPE = "float16"
BEAM_SIZE = 5
BATCH_SIZE = 8  # batched inference: about 3-4x faster on one GPU, same model
PAUSE_RANGE = (15.0, 35.0)  # seconds between downloads
AUDIO_FORMAT = "bestaudio[abr<=96]/bestaudio"
# messages that mean "slow down", not "this one video is broken"
RATE_LIMIT_HINTS = ("429", "Too Many Requests", "Sign in to confirm", "rate-limit", "403")
PERMANENT_HINTS = ("Private video", "members-only", "Video unavailable", "removed", "age")


def sample_ids(channel_dir: Path) -> list[str]:
    """In-window, non-live video ids from the frozen info files, oldest first."""
    rows = []
    for p in sorted((channel_dir / "info").glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("live_status") == "was_live":
            continue
        rows.append((d.get("timestamp") or 0, d["id"]))
    return [vid for _, vid in sorted(rows)]


def _add_cuda_dll_dirs() -> None:
    """Windows: the pip NVIDIA wheels keep their DLLs under site-packages/nvidia/*/bin."""
    if sys.platform != "win32":
        return
    import site

    for base in site.getsitepackages():
        for sub in ("cublas", "cudnn"):
            d = Path(base) / "nvidia" / sub / "bin"
            if d.is_dir():
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


def load_model() -> Any:
    _add_cuda_dll_dirs()
    from faster_whisper import BatchedInferencePipeline, WhisperModel

    return BatchedInferencePipeline(WhisperModel(MODEL, device="cuda", compute_type=COMPUTE_TYPE))


def transcribe(model: Any, audio: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    segments, info = model.transcribe(
        str(audio), language=LANGUAGE, beam_size=BEAM_SIZE, vad_filter=True, batch_size=BATCH_SIZE
    )
    rows = [
        {"text": s.text.strip(), "start": round(s.start, 2), "duration": round(s.end - s.start, 2)}
        for s in segments
        if s.text.strip()
    ]
    return rows, {"audio_seconds": round(info.duration, 1)}


def download_audio(video_id: str, folder: Path) -> Path:
    import yt_dlp

    opts = {
        "format": AUDIO_FORMAT,
        "outtmpl": str(folder / f"{video_id}.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 2,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([f"https://www.youtube.com/watch?v={video_id}"])
    found = sorted(folder.glob(f"{video_id}.*"))
    if not found:
        raise FileNotFoundError(f"no audio file for {video_id}")
    return found[0]


def _engine_header() -> dict[str, Any]:
    try:
        from faster_whisper import __version__ as fw
    except Exception:  # noqa: BLE001
        fw = "unknown"
    return {
        "engine": "faster-whisper",
        "engine_version": fw,
        "model": MODEL,
        "language": LANGUAGE,
        "compute_type": COMPUTE_TYPE,
        "beam_size": BEAM_SIZE,
        "batch_size": BATCH_SIZE,
        "vad_filter": True,
        "audio": "downloaded with yt-dlp, deleted after transcription",
    }


def collect(
    channel_dir: Path,
    *,
    limit: int | None = None,
    only: list[str] | None = None,
    model_loader: Callable[[], Any] = load_model,
    downloader: Callable[[str, Path], Path] = download_audio,
    transcriber: Callable[[Any, Path], tuple[list[dict[str, Any]], dict[str, Any]]] = transcribe,
    pause: Callable[[], None] = lambda: time.sleep(random.uniform(*PAUSE_RANGE)),
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    store = FrozenStore(channel_dir / "asr", {"source_info": "../info", **_engine_header()})
    st = store.state
    failures: dict[str, str] = st.setdefault("failures", {})
    st.pop("stopped", None)

    todo = [v for v in (only or sample_ids(channel_dir))
            if not store.has(f"transcripts/{v}.json") and v not in failures]  # fmt: skip
    if limit is not None:
        todo = todo[:limit]
    st["sample"] = len(sample_ids(channel_dir))
    log(f"{channel_dir.name}: {len(todo)} to do")
    if not todo:
        return store.save()

    model = model_loader()
    tmp = Path(tempfile.mkdtemp(prefix="asr_"))
    ready: queue.Queue[tuple[str, Path | None, str | None]] = queue.Queue(maxsize=3)
    stop = threading.Event()

    def fetch_all() -> None:
        for i, vid in enumerate(todo):
            if stop.is_set():
                break
            if i:
                pause()
            try:
                ready.put((vid, downloader(vid, tmp), None))
            except Exception as e:  # noqa: BLE001
                msg = f"{type(e).__name__}: {str(e)[:200]}"
                ready.put((vid, None, msg))
                if any(h in msg for h in RATE_LIMIT_HINTS):
                    break
        ready.put(("", None, None))  # done

    t = threading.Thread(target=fetch_all, daemon=True)
    t.start()
    done = 0
    try:
        while True:
            vid, audio, err = ready.get()
            if not vid:
                break
            if err is not None:
                if any(h in err for h in RATE_LIMIT_HINTS):
                    st["stopped"] = f"download: {err}; rerun later to resume"
                    log(f"stopped at {vid}: {err}")
                    stop.set()
                    break
                if any(h.lower() in err.lower() for h in PERMANENT_HINTS):
                    failures[vid] = err
                log(f"download failed {vid}: {err}")
                store.save()
                continue
            assert audio is not None
            started = time.monotonic()
            rows, meta = transcriber(model, audio)
            audio.unlink(missing_ok=True)
            secs = time.monotonic() - started
            store.put(f"transcripts/{vid}.json", dumps(rows), video_id=vid,
                      seconds_to_transcribe=round(secs, 1), **meta)  # fmt: skip
            done += 1
            log(f"{vid}: {len(rows)} segments, audio {meta['audio_seconds']:.0f}s in {secs:.0f}s "
                f"({done}/{len(todo)})")  # fmt: skip
    finally:
        stop.set()
        t.join(timeout=60)
        shutil.rmtree(tmp, ignore_errors=True)
    return store.save()
