import json
import shutil
from datetime import date
from pathlib import Path

import httpx
import pytest

from study.collect.serenity_fetch import collect
from study.structure import HashMismatch, load_serenity_posts

FIX = Path(__file__).parent / "fixtures" / "trackserenity"


@pytest.fixture
def raw(tmp_path: Path) -> Path:
    index = (FIX / "index.html").read_bytes()
    day = (FIX / "2026-11-30.html").read_bytes()

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=index if req.url.path == "/posts" else day)

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="https://x") as c:
        collect(tmp_path, date(2026, 11, 30), date(2026, 11, 30), client=c, sleep=lambda s: None)
    return tmp_path


def test_only_author_posts_are_kept_and_others_counted(raw: Path) -> None:
    res = load_serenity_posts(raw)
    assert all(p.is_author for p in res.posts)
    assert res.excluded["other_author"] >= 1
    assert len(res.posts) + res.excluded["other_author"] == 24


def test_posts_sorted_by_time_then_id(raw: Path) -> None:
    posts = load_serenity_posts(raw).posts
    keys = [(p.posted_at_utc, p.post_id) for p in posts]
    assert keys == sorted(keys)


def test_duplicate_post_on_two_days_is_kept_once(raw: Path) -> None:
    shutil.copy(raw / "days" / "2026-11-30.html", raw / "days" / "2026-12-01.html")
    m = json.loads((raw / "MANIFEST.json").read_text(encoding="utf-8"))
    src = next(f for f in m["files"] if f["path"] == "days/2026-11-30.html")
    m["files"].append({**src, "path": "days/2026-12-01.html"})
    (raw / "MANIFEST.json").write_text(json.dumps(m), encoding="utf-8")
    res = load_serenity_posts(raw)
    assert len({p.post_id for p in res.posts}) == len(res.posts)
    assert res.excluded["duplicate"] == 24


def test_modified_raw_file_is_rejected(raw: Path) -> None:
    f = raw / "days" / "2026-11-30.html"
    f.write_bytes(f.read_bytes() + b" ")
    with pytest.raises(HashMismatch, match="2026-11-30"):
        load_serenity_posts(raw)
