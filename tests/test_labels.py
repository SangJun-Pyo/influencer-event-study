import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from study.labels import (
    Decision,
    append_decision,
    consolidate_drafts,
    export_xlsx,
    final_labels,
    load_decisions,
    review_queue,
)


def _draft(post_id: str, sym: str, conf: str = "high", listing: str = "US", **kw) -> dict:
    row = {
        "post_id": post_id,
        "symbol_raw": sym,
        "company": sym.strip("$"),
        "listing": listing,
        "yahoo_symbol": sym.strip("$") if listing == "US" else None,
        "stance": "positive",
        "role": "thesis",
        "confidence": conf,
        "reason": "근거",
    }
    row.update(kw)
    return row


@pytest.fixture
def drafts(tmp_path: Path) -> Path:
    d = tmp_path / "out"
    d.mkdir()
    lines = [_draft("2", "$AMD"), _draft("1", "$NVDA"), _draft("1", "$SIVE", "low", "SE")]
    (d / "batch_01.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8"
    )
    out = tmp_path / "serenity_labels_draft.jsonl"
    consolidate_drafts(d, out)
    return out


def test_consolidate_assigns_stable_row_keys(drafts: Path) -> None:
    rows = [json.loads(x) for x in drafts.read_text(encoding="utf-8").splitlines()]
    assert [r["row_key"] for r in rows] == ["1#1", "1#2", "2#1"]


def test_decisions_are_appended_and_last_one_wins(drafts: Path, tmp_path: Path) -> None:
    dec = tmp_path / "decisions.jsonl"
    append_decision(dec, Decision(row_key="1#2", decided_by="sangjun", stance="mixed"))
    append_decision(dec, Decision(row_key="1#2", decided_by="sangjun", stance="negative"))
    assert len(dec.read_text(encoding="utf-8").splitlines()) == 2
    final = {r["row_key"]: r for r in final_labels(drafts, load_decisions(dec))}
    assert final["1#2"]["stance"] == "negative"
    assert final["1#2"]["labeler"] == "sangjun"
    assert final["1#1"]["labeler"] == "claude-draft"


def test_accept_keeps_draft_values_but_marks_human(drafts: Path, tmp_path: Path) -> None:
    dec = tmp_path / "decisions.jsonl"
    append_decision(dec, Decision(row_key="1#2", decided_by="sangjun", accept=True))
    final = {r["row_key"]: r for r in final_labels(drafts, load_decisions(dec))}
    assert final["1#2"]["stance"] == "positive"
    assert final["1#2"]["labeler"] == "sangjun"


def test_unknown_row_key_is_rejected(drafts: Path, tmp_path: Path) -> None:
    dec = tmp_path / "decisions.jsonl"
    append_decision(dec, Decision(row_key="9#9", decided_by="x", accept=True))
    with pytest.raises(KeyError):
        final_labels(drafts, load_decisions(dec))


def test_review_queue_is_open_questions_without_human_decision(
    drafts: Path, tmp_path: Path
) -> None:
    q = {"1#2": "이걸 매수 의견으로 볼까요?"}
    dec = tmp_path / "decisions.jsonl"
    # Claude's provisional fallback keeps the row in the queue.
    append_decision(dec, Decision(row_key="1#2", decided_by="claude-review", role="mention"))
    queue = review_queue(final_labels(drafts, load_decisions(dec)), q)
    assert [(r["row_key"], r["role"], r["question"]) for r in queue] == [
        ("1#2", "mention", "이걸 매수 의견으로 볼까요?")
    ]
    append_decision(dec, Decision(row_key="1#2", decided_by="sangjun", accept=True))
    assert review_queue(final_labels(drafts, load_decisions(dec)), q) == []


def test_invalid_values_are_refused() -> None:
    with pytest.raises(ValueError):
        Decision(row_key="1#1", decided_by="x", stance="bullish")


def test_xlsx_reflects_final_labels(drafts: Path, tmp_path: Path) -> None:
    dec = tmp_path / "decisions.jsonl"
    append_decision(dec, Decision(row_key="1#2", decided_by="sangjun", stance="negative"))
    xlsx = tmp_path / "labels.xlsx"
    export_xlsx(final_labels(drafts, load_decisions(dec)), xlsx)
    ws = load_workbook(xlsx).active
    header = [c.value for c in ws[1]]
    rows = [dict(zip(header, [c.value for c in r], strict=True)) for r in ws.iter_rows(min_row=2)]
    assert {r["row_key"]: r["stance"] for r in rows}["1#2"] == "negative"
