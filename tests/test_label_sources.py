import json
from pathlib import Path

import pytest

import study.__main__ as cli
from study.labels import (
    Decision,
    append_decision,
    final_labels,
    label_files,
    load_decisions,
)


def test_serenity_paths_are_unchanged(tmp_path: Path) -> None:
    f = label_files(tmp_path, "serenity")
    m = tmp_path / "manual"
    assert f.draft == m / "serenity_labels_draft.jsonl"
    assert f.decisions == m / "serenity_review_decisions.jsonl"
    assert f.questions == m / "serenity_review_questions.jsonl"
    assert f.xlsx == m / "serenity_labels.xlsx"
    assert f.meta == tmp_path / "raw" / "yahoo_meta.json"


def test_kawz_paths_live_in_their_own_folder(tmp_path: Path) -> None:
    f = label_files(tmp_path, "kawz")
    k = tmp_path / "manual" / "kawz"
    assert f.draft_dir == k / "drafts" / "out"
    assert f.draft == k / "labels_draft.jsonl"
    assert f.decisions == k / "review_decisions.jsonl"
    assert f.questions == k / "review_questions.jsonl"
    assert f.xlsx == k / "labels.xlsx"
    assert f.meta == tmp_path / "raw" / "yahoo_meta_kawz.json"


def test_korean_channels_use_the_krx_list_as_listing_evidence(tmp_path: Path) -> None:
    from study.labels import KR_CHANNELS, is_kr

    assert KR_CHANNELS == {"leesemusa": "leesemusaTV", "leeseungjo": "leeseungjotv"}
    f = label_files(tmp_path, "leesemusa")
    d = tmp_path / "manual" / "leesemusa"
    assert f.draft_dir == d / "drafts" / "out"
    assert f.draft == d / "labels_draft.jsonl"
    assert f.meta == tmp_path / "raw" / "krx" / "MANIFEST.json"
    assert is_kr("leeseungjo") and not is_kr("kawz")


def test_unknown_source_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        label_files(tmp_path, "nobody")


def _row(pid: str, sym: str, ysym: str | None) -> dict:
    return {
        "post_id": pid, "symbol_raw": sym, "company": sym.strip("$"), "listing": "unlisted",
        "yahoo_symbol": ysym, "stance": "positive", "role": "thesis",
        "confidence": "high", "reason": "r",
    }  # fmt: skip


@pytest.fixture
def kawz_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    out = tmp_path / "manual" / "kawz" / "drafts" / "out"
    out.mkdir(parents=True)
    rows = [_row("20", "$NOK", None), _row("3", "TSMC", None), _row("20", "$AMD", "AMD")]
    (out / "batch_01.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )
    monkeypatch.setattr(cli, "DATA", tmp_path)
    return tmp_path


def test_consolidate_kawz_writes_its_own_draft_and_is_frozen(kawz_data: Path) -> None:
    cli.main(["labels", "consolidate", "--source", "kawz"])
    f = label_files(kawz_data, "kawz")
    keys = [json.loads(x)["row_key"] for x in f.draft.read_text(encoding="utf-8").splitlines()]
    assert keys == ["3#1", "20#1", "20#2"]
    assert not label_files(kawz_data, "serenity").draft.exists()
    with pytest.raises(SystemExit):
        cli.main(["labels", "consolidate", "--source", "kawz"])


def test_kawz_decisions_and_export_use_kawz_files(kawz_data: Path) -> None:
    cli.main(["labels", "consolidate", "--source", "kawz"])
    f = label_files(kawz_data, "kawz")
    append_decision(f.decisions, Decision(row_key="3#1", decided_by="claude-review",
                                          yahoo_symbol="TSM"))  # fmt: skip
    cli.main(["labels", "export", "--source", "kawz"])
    assert f.xlsx.exists()
    final = {r["row_key"]: r for r in final_labels(f.draft, load_decisions(f.decisions))}
    assert final["3#1"]["yahoo_symbol"] == "TSM"


def test_meta_symbols_include_decision_fixes(kawz_data: Path) -> None:
    cli.main(["labels", "consolidate", "--source", "kawz"])
    f = label_files(kawz_data, "kawz")
    append_decision(f.decisions, Decision(row_key="3#1", decided_by="claude-review",
                                          yahoo_symbol="TSM"))  # fmt: skip
    assert cli._label_symbols("kawz") == {"NOK", "AMD", "TSM"}
