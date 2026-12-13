import json
from pathlib import Path
from typing import Any

from study.collect.youtube_asr import collect, sample_ids


def _info(d: Path, vid: str, ts: int, live: bool = False) -> None:
    (d / "info").mkdir(parents=True, exist_ok=True)
    (d / "info" / f"{vid}.json").write_text(json.dumps({
        "id": vid, "timestamp": ts, "live_status": "was_live" if live else "not_live",
    }), encoding="utf-8")


class Fake:
    def __init__(self, fail: dict[str, str] | None = None) -> None:
        self.downloads: list[str] = []
        self.fail = fail or {}
        self.models = 0

    def model(self) -> object:
        self.models += 1
        return object()

    def download(self, vid: str, folder: Path) -> Path:
        self.downloads.append(vid)
        if vid in self.fail:
            raise RuntimeError(self.fail[vid])
        p = folder / f"{vid}.webm"
        p.write_bytes(b"audio")
        return p

    def transcribe(self, model: object, audio: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        assert audio.exists()
        return [{"text": "삼성전자 매수", "start": 0.0, "duration": 2.0}], {"audio_seconds": 60.0}


def _run(d: Path, fake: Fake, **kw: Any) -> dict[str, Any]:
    return collect(d, model_loader=fake.model, downloader=fake.download,
                   transcriber=fake.transcribe, pause=lambda: None, log=lambda s: None, **kw)


def test_sample_is_in_window_info_without_live_oldest_first(tmp_path: Path) -> None:
    _info(tmp_path, "b", 200)
    _info(tmp_path, "a", 100)
    _info(tmp_path, "live", 150, live=True)
    assert sample_ids(tmp_path) == ["a", "b"]


def test_transcribes_saves_hashes_deletes_audio_and_resumes(tmp_path: Path) -> None:
    for i, v in enumerate(["a", "b"]):
        _info(tmp_path, v, i)
    fake = Fake()
    m = _run(tmp_path, fake)
    rows = json.loads((tmp_path / "asr" / "transcripts" / "a.json").read_text(encoding="utf-8"))
    assert rows == [{"text": "삼성전자 매수", "start": 0.0, "duration": 2.0}]
    entry = next(f for f in m["files"] if f["path"] == "transcripts/a.json")
    assert len(entry["sha256"]) == 64 and entry["audio_seconds"] == 60.0
    assert m["engine"] == "faster-whisper" and m["model"] == "large-v3"
    assert not list(tmp_path.rglob("*.webm"))  # audio is not kept
    again = Fake()
    _run(tmp_path, again)
    assert again.downloads == [] and again.models == 0  # nothing to do: no model load


def test_rate_limit_stops_the_run_and_a_rerun_resumes(tmp_path: Path) -> None:
    for i, v in enumerate(["a", "b", "c"]):
        _info(tmp_path, v, i)
    m = _run(tmp_path, Fake(fail={"b": "HTTP Error 429: Too Many Requests"}))
    assert "stopped" in m and "429" in m["stopped"]
    assert (tmp_path / "asr" / "transcripts" / "a.json").exists()
    assert not (tmp_path / "asr" / "transcripts" / "c.json").exists()
    fake = Fake()
    m = _run(tmp_path, fake)
    assert "stopped" not in m and fake.downloads == ["b", "c"]


def test_permanent_failure_is_recorded_and_skipped_later(tmp_path: Path) -> None:
    _info(tmp_path, "a", 0)
    _info(tmp_path, "b", 1)
    m = _run(tmp_path, Fake(fail={"a": "ERROR: Private video"}))
    assert "a" in m["failures"] and (tmp_path / "asr" / "transcripts" / "b.json").exists()
    fake = Fake()
    _run(tmp_path, fake)
    assert fake.downloads == []


def test_limit_and_only(tmp_path: Path) -> None:
    for i, v in enumerate(["a", "b", "c"]):
        _info(tmp_path, v, i)
    fake = Fake()
    _run(tmp_path, fake, only=["c"])
    assert fake.downloads == ["c"]
    fake = Fake()
    _run(tmp_path, fake, limit=1)
    assert fake.downloads == ["a"]
