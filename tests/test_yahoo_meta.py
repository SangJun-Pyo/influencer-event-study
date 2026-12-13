import json
from pathlib import Path

from study.collect.yahoo_meta import collect_meta


def test_meta_is_frozen_and_missing_symbols_recorded_as_null(tmp_path: Path) -> None:
    out = tmp_path / "meta.json"
    calls: list[str] = []

    def fetch(s: str) -> dict | None:
        calls.append(s)
        return None if s == "SIVE" else {"exchange": "NMS", "quoteType": "EQUITY"}

    collect_meta(out, ["NVDA", "SIVE"], fetch, sleep=lambda s: None)
    collect_meta(out, ["NVDA", "AMD"], fetch, sleep=lambda s: None)
    assert calls == ["NVDA", "SIVE", "AMD"]
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["symbols"]["SIVE"] is None
    assert list(data["symbols"]) == ["AMD", "NVDA", "SIVE"]
