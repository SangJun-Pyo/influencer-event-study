"""Post x security labels: Claude drafts + human decisions -> final labels.

- The draft file is frozen once consolidated (row_key = "<post_id>#<n>").
- Human decisions are appended to a JSONL file and never edited. For each row
  the last decision wins.
- `study run`, the web API and the XLSX export all use `final_labels`.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

STANCES = {"positive", "negative", "neutral", "mixed"}
ROLES = {"thesis", "mention", "quote_other", "comparison", "none"}
LISTINGS = {
    "US", "KR", "JP", "TW", "CN", "HK", "SE", "FR", "DE", "UK", "NL",
    "other", "unlisted", "index_etf_commodity", "unknown",
}  # fmt: skip
CONFIDENCES = {"high", "medium", "low"}
EDITABLE = ("stance", "role", "listing", "yahoo_symbol")

COLUMNS = [
    "row_key", "post_id", "symbol_raw", "company", "listing", "yahoo_symbol",
    "stance", "role", "confidence", "reason", "labeler", "decided_at", "note",
]  # fmt: skip


# Korean YouTube sources: source name -> channel handle (raw/youtube/<handle>)
KR_CHANNELS = {"leesemusa": "leesemusaTV", "leeseungjo": "leeseungjotv"}
SOURCES = ("serenity", "kawz", *KR_CHANNELS)


def is_kr(source: str) -> bool:
    return source in KR_CHANNELS


@dataclass(frozen=True)
class LabelFiles:
    """Where one source keeps its label files (all under data/)."""

    draft_dir: Path  # labeler batches (*.jsonl) consolidated into `draft`
    draft: Path  # frozen consolidated draft
    decisions: Path  # append-only decisions
    questions: Path  # rows waiting for the owner
    xlsx: Path  # export (gitignored)
    meta: Path  # frozen Yahoo metadata for this source's symbols


def label_files(data: Path, source: str) -> LabelFiles:
    manual = data / "manual"
    if source == "serenity":  # original layout, kept so frozen hashes stay valid
        return LabelFiles(
            draft_dir=manual / "drafts" / "out",
            draft=manual / "serenity_labels_draft.jsonl",
            decisions=manual / "serenity_review_decisions.jsonl",
            questions=manual / "serenity_review_questions.jsonl",
            xlsx=manual / "serenity_labels.xlsx",
            meta=data / "raw" / "yahoo_meta.json",
        )
    if source == "kawz" or is_kr(source):
        d = manual / source
        meta = (
            data / "raw" / "krx" / "MANIFEST.json"  # KRX list: the listing evidence
            if is_kr(source)
            else data / "raw" / "yahoo_meta_kawz.json"
        )
        return LabelFiles(
            draft_dir=d / "drafts" / "out",
            draft=d / "labels_draft.jsonl",
            decisions=d / "review_decisions.jsonl",
            questions=d / "review_questions.jsonl",
            xlsx=d / "labels.xlsx",
            meta=meta,
        )
    raise ValueError(f"unknown source {source!r}; expected one of {SOURCES}")


def _check(field: str, value: str | None, allowed: set[str]) -> None:
    if value is not None and value not in allowed:
        raise ValueError(f"{field}={value!r} not in {sorted(allowed)}")


def validate_draft(row: dict) -> None:
    _check("stance", row["stance"], STANCES)
    _check("role", row["role"], ROLES)
    _check("listing", row["listing"], LISTINGS)
    _check("confidence", row["confidence"], CONFIDENCES)


def consolidate_drafts(draft_dir: Path, out: Path) -> int:
    """Merge drafts/out/*.jsonl into one file with stable row keys, sorted by post then order."""
    by_post: dict[str, list[dict]] = {}
    for f in sorted(draft_dir.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                validate_draft(row)
                by_post.setdefault(row["post_id"], []).append(row)
    lines = []
    for pid in sorted(by_post, key=lambda p: (len(p), p)):
        for n, row in enumerate(by_post[pid], start=1):
            lines.append(json.dumps({"row_key": f"{pid}#{n}", **row}, ensure_ascii=False))
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(lines)


@dataclass(frozen=True)
class Decision:
    row_key: str
    decided_by: str
    accept: bool = False
    stance: str | None = None
    role: str | None = None
    listing: str | None = None
    yahoo_symbol: str | None = None
    note: str | None = None
    decided_at: str = ""

    def __post_init__(self) -> None:
        _check("stance", self.stance, STANCES)
        _check("role", self.role, ROLES)
        _check("listing", self.listing, LISTINGS)
        if not self.decided_by:
            raise ValueError("decided_by is required")


def append_decision(path: Path, d: Decision) -> Decision:
    if not d.decided_at:
        d = Decision(**{**asdict(d), "decided_at": datetime.now(UTC).isoformat(timespec="seconds")})
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(asdict(d), ensure_ascii=False) + "\n")
    return d


def load_decisions(path: Path) -> list[Decision]:
    if not path.exists():
        return []
    return [
        Decision(**json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def load_drafts(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def final_labels(draft_file: Path, decisions: list[Decision]) -> list[dict]:
    rows = load_drafts(draft_file)
    index = {r["row_key"]: r for r in rows}
    for r in rows:
        r.update(labeler="claude-draft", decided_at=None, note=None)
    for d in decisions:  # file order = time order; last wins
        if d.row_key not in index:
            raise KeyError(f"decision for unknown row {d.row_key}")
        r = index[d.row_key]
        if not d.accept:
            for k in EDITABLE:
                v = getattr(d, k)
                if v is not None:
                    r[k] = v
        r.update(labeler=d.decided_by, decided_at=d.decided_at, note=d.note)
    return rows


def load_questions(path: Path) -> dict[str, str]:
    """row_key -> question for a human (rows Claude could not settle)."""
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            q = json.loads(line)
            out[q["row_key"]] = q["question"]
    return out


def is_human(labeler: str) -> bool:
    return not labeler.startswith("claude")


def review_queue(rows: list[dict], questions: dict[str, str]) -> list[dict]:
    """Rows with an open question and no human decision yet, with the question attached."""
    return [
        {**r, "question": questions[r["row_key"]]}
        for r in rows
        if r["row_key"] in questions and not is_human(r["labeler"])
    ]


def export_xlsx(rows: list[dict], path: Path) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "labels"
    ws.append(COLUMNS)
    for r in rows:
        ws.append([r.get(c) for c in COLUMNS])
    ws.freeze_panes = "A2"
    tmp = path.with_suffix(".tmp.xlsx")
    wb.save(tmp)
    tmp.replace(path)
