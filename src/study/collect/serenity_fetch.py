"""Download trackserenity.com archive pages and freeze them on disk.

Network access lives only here. Analysis (`study run`) reads the saved files.
Re-running never re-downloads a file that is already saved, so a collected
snapshot stays frozen.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from study.collect.serenity import BASE_URL, parse_day, parse_index

USER_AGENT = "Mozilla/5.0 (compatible; course-research-script/0.1)"
DELAY_SECONDS = 2.0


def make_client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={"User-Agent": USER_AGENT},
        timeout=30.0,
        follow_redirects=True,
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fetch(client: httpx.Client, path: str) -> bytes:
    r = client.get(path)
    r.raise_for_status()
    return r.content


def _write(out: Path, rel: str, data: bytes) -> None:
    dest = out / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)


def collect(
    out: Path,
    since: date,
    until: date,
    client: httpx.Client,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "MANIFEST.json"
    old = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else None
    entries: dict[str, dict] = {f["path"]: f for f in old["files"]} if old else {}
    state: dict = {"count_mismatches": [], "days_in_index_range": None}
    requested = False

    def save() -> dict:
        manifest = {
            "source": BASE_URL,
            "since": since.isoformat(),
            "until": until.isoformat(),
            **state,
            "files": [entries[k] for k in sorted(entries)],
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return manifest

    def get(rel: str, path: str) -> bytes:
        nonlocal requested
        dest = out / rel
        if dest.exists():
            data = dest.read_bytes()
            if rel not in entries:  # saved by an interrupted run before its manifest write
                entries[rel] = {
                    "path": rel,
                    "url": str(client.base_url.join(path)),
                    "fetched_at_utc": None,
                    "sha256": _sha256(data),
                    "bytes": len(data),
                }
            return data
        if requested:  # be polite between requests
            sleep(DELAY_SECONDS)
        requested = True
        data = _fetch(client, path)
        _write(out, rel, data)
        entries[rel] = {
            "path": rel,
            "url": str(client.base_url.join(path)),
            "fetched_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "sha256": _sha256(data),
            "bytes": len(data),
        }
        save()  # record each file as soon as it is on disk
        return data

    index = parse_index(get("index.html", "/posts").decode("utf-8"))
    days = sorted(d for d in index if since <= d <= until)
    state["days_in_index_range"] = len(days)
    for day in days:
        rel = f"days/{day.isoformat()}.html"
        html = get(rel, f"/posts/{day.isoformat()}").decode("utf-8")
        n = len(parse_day(html, day))
        if n != index[day]:
            state["count_mismatches"].append(
                {"day": day.isoformat(), "index": index[day], "page": n}
            )
    return save()
