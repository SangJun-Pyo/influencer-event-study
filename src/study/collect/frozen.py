"""A folder of raw files plus MANIFEST.json (SHA-256 per file), written as files land.

Shared by the KawzInvests and YouTube collectors. A file already on disk is never
fetched again; one saved by an interrupted run (before its manifest write) is
hashed and recorded on the next run.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class FrozenStore:
    def __init__(self, out: Path, header: dict[str, Any]) -> None:
        self.out = out
        out.mkdir(parents=True, exist_ok=True)
        self.path = out / "MANIFEST.json"
        old = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.entries: dict[str, dict[str, Any]] = {f["path"]: f for f in old.get("files", [])}
        # state carried across runs (e.g. failures, out-of-window ids); header wins
        self.state: dict[str, Any] = {
            k: v for k, v in old.items() if k != "files" and k not in header
        }
        self.header = header

    def has(self, rel: str) -> bool:
        return (self.out / rel).exists()

    def read(self, rel: str, **meta: Any) -> bytes:
        """Read a saved file; record it if an interrupted run left it unlisted."""
        data = (self.out / rel).read_bytes()
        if rel not in self.entries:
            self.entries[rel] = {
                "path": rel,
                **meta,
                "fetched_at_utc": None,
                "sha256": sha256(data),
                "bytes": len(data),
            }
        return data

    def put(self, rel: str, data: bytes, **meta: Any) -> None:
        if self.has(rel):
            raise FileExistsError(f"frozen file exists: {rel}")
        dest = self.out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(dest)
        self.entries[rel] = {
            "path": rel,
            **meta,
            "fetched_at_utc": now_utc(),
            "sha256": sha256(data),
            "bytes": len(data),
        }
        self.save()

    def save(self) -> dict[str, Any]:
        manifest = {
            **self.header,
            **self.state,
            "files": [self.entries[k] for k in sorted(self.entries)],
        }
        self.path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return manifest


def dumps(obj: Any) -> bytes:
    """Stable JSON bytes for files we write from API results."""
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
