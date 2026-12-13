import hashlib
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from study.collect.serenity_fetch import collect

FIX = Path(__file__).parent / "fixtures" / "trackserenity"


def _transport(calls: list[str]) -> httpx.MockTransport:
    index = (FIX / "index.html").read_bytes()
    day = (FIX / "2026-11-30.html").read_bytes()

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path == "/posts":
            return httpx.Response(200, content=index)
        if req.url.path.startswith("/posts/"):
            return httpx.Response(200, content=day)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _run(out: Path, calls: list[str]) -> dict:
    with httpx.Client(transport=_transport(calls), base_url="https://www.trackserenity.com") as c:
        return collect(
            out, since=date(2026, 11, 29), until=date(2026, 11, 30), client=c, sleep=lambda s: None
        )


def test_collect_saves_index_and_days_in_range(tmp_path: Path) -> None:
    calls: list[str] = []
    _run(tmp_path, calls)
    assert calls == ["/posts", "/posts/2026-11-29", "/posts/2026-11-30"]
    assert (tmp_path / "index.html").exists()
    assert (tmp_path / "days" / "2026-11-30.html").exists()


def test_manifest_records_sha256_of_each_file(tmp_path: Path) -> None:
    _run(tmp_path, [])
    m = json.loads((tmp_path / "MANIFEST.json").read_text(encoding="utf-8"))
    assert m["since"] == "2026-11-29" and m["until"] == "2026-11-30"
    files = {f["path"]: f for f in m["files"]}
    f = files["days/2026-11-30.html"]
    data = (tmp_path / "days" / "2026-11-30.html").read_bytes()
    assert f["sha256"] == hashlib.sha256(data).hexdigest()
    assert f["url"] == "https://www.trackserenity.com/posts/2026-11-30"


def test_second_run_skips_existing_days(tmp_path: Path) -> None:
    _run(tmp_path, [])
    calls: list[str] = []
    _run(tmp_path, calls)
    assert calls == []  # frozen: index and days already on disk


def test_count_mismatch_is_recorded(tmp_path: Path) -> None:
    # The fixture serves the 11-30 page (24 posts) for 11-29, whose index count is 10.
    _run(tmp_path, [])
    m = json.loads((tmp_path / "MANIFEST.json").read_text(encoding="utf-8"))
    assert m["count_mismatches"] == [{"day": "2026-11-29", "index": 10, "page": 24}]


def test_http_error_aborts_without_saving(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="https://x") as c:
        with pytest.raises(httpx.HTTPStatusError):
            collect(
                tmp_path, date(2026, 11, 29), date(2026, 11, 30), client=c, sleep=lambda s: None
            )
    assert not (tmp_path / "index.html").exists()


def test_interrupted_run_keeps_hashes_of_saved_files(tmp_path: Path) -> None:
    index = (FIX / "index.html").read_bytes()
    day = (FIX / "2026-11-30.html").read_bytes()

    def flaky(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/posts":
            return httpx.Response(200, content=index)
        if req.url.path == "/posts/2026-11-29":
            return httpx.Response(200, content=day)
        return httpx.Response(500)

    with httpx.Client(transport=httpx.MockTransport(flaky), base_url="https://x") as c:
        with pytest.raises(httpx.HTTPStatusError):
            collect(
                tmp_path, date(2026, 11, 29), date(2026, 11, 30), client=c, sleep=lambda s: None
            )
    m = json.loads((tmp_path / "MANIFEST.json").read_text(encoding="utf-8"))
    assert {f["path"] for f in m["files"]} == {"index.html", "days/2026-11-29.html"}
