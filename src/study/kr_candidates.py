"""Korean video -> candidate KRX stocks with transcript excerpts, for the labelers.

Rules (Korea plan, 2026-12-10):
- The dictionary is the frozen KRX KIND list (KOSPI + KOSDAQ company names).
- Spacing and Latin case are ignored ("sk 하이닉스" = "SK하이닉스"). Korean
  spellings of Latin prefixes ("에스케이", "엘지", ...) and a short alias table
  ("하닉", "삼전", ...) map to the listed name.
- At each position the longest name wins, so "SK하이닉스" never also yields "SK".
- A name of two characters or fewer (after removing spaces) is a candidate only
  at a word boundary: no Hangul before it, and after it either no Hangul or one
  of the common particles. Such names are often ordinary words ("대상").
- `stopwords` are ordinary words that are also company names and are never
  candidates; the list is fixed from frequencies before labeling and recorded.
- Latin names need Latin boundaries ("tp" inside "http" is not TP). URLs and
  e-mail addresses are ignored. Description lines that repeat in at least 20% of
  a channel's videos (footers, sponsor notes) are removed before matching.
- A candidate is not a label. Labelers read the excerpts and mark false hits
  as role `none`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from study.collect.krx import Listing

# Korean spelling of Latin group prefixes as spoken in auto-generated subtitles
PREFIXES = {
    "SK": "에스케이", "LG": "엘지", "LS": "엘에스", "HD": "에이치디", "CJ": "씨제이",
    "GS": "지에스", "KB": "케이비", "KT": "케이티", "DB": "디비",
}  # fmt: skip
# common short names -> listed name (only applied if the listed name exists)
ALIASES = {
    "하이닉스": "SK하이닉스", "하닉": "SK하이닉스", "삼전": "삼성전자", "한전": "한국전력",
    "현대자동차": "현대차", "네이버": "NAVER", "포스코홀딩스": "POSCO홀딩스",
    "엘지엔솔": "LG에너지솔루션", "LG엔솔": "LG에너지솔루션",
    "두산에너빌": "두산에너빌리티", "한화에어로": "한화에어로스페이스",
    "삼성바이오": "삼성바이오로직스", "삼바": "삼성바이오로직스",
    # auto-subtitle misspellings seen in the frozen panel transcripts (2026-12-12)
    "SK이닉스": "SK하이닉스", "에스카이닉스": "SK하이닉스", "SK하스": "SK하이닉스",
    "SK한스": "SK하이닉스",
}  # fmt: skip
PARTICLES = (
    "이랑", "하고", "에서", "으로", "은", "는", "이", "가", "을", "를", "도", "만", "의", "에",
    "랑", "과", "와", "로",
)  # fmt: skip
SHORT = 2
# Ordinary words that are also listed names, never candidates. Fixed from candidate
# frequencies in the frozen transcripts before labeling (2026-12-12, progress.md):
# 원 (currency), 대상 ("투자 대상"), 사람인 ("사람인데"), 나무가 ("나무가 돼서"),
# 제테마 ("제 테마"), CS (= CES, "CS 윈드"), 이닉스·하스 (fragments of 하이닉스).
STOPWORDS = frozenset({"원", "대상", "사람인", "나무가", "제테마", "CS", "이닉스", "하스"})
_HANGUL = re.compile(r"[가-힣]")
_LATIN = re.compile(r"[A-Za-z0-9]")
_URL = re.compile(r"(?:https?://|www\.)\S+|\S+@\S+\.\S+", re.IGNORECASE)
BOILERPLATE_SHARE = 0.2


def boilerplate_lines(descriptions: list[str], share: float = BOILERPLATE_SHARE) -> set[str]:
    """Lines that repeat in at least `share` of a channel's descriptions (footers, ads)."""
    from collections import Counter

    c: Counter[str] = Counter()
    for d in descriptions:
        c.update({ln.strip() for ln in d.splitlines() if ln.strip()})
    return {ln for ln, n in c.items() if n >= share * len(descriptions) and n > 1}


def clean_description(desc: str, boiler: set[str]) -> str:
    return "\n".join(ln for ln in desc.splitlines() if ln.strip() and ln.strip() not in boiler)


def _key(s: str) -> str:
    return re.sub(r"\s+", "", s).upper()


@dataclass(frozen=True)
class Hit:
    listing: Listing
    surface: str
    start: int
    end: int


class NameMatcher:
    def __init__(self, listings: Iterable[Listing], stopwords: Iterable[str] = STOPWORDS) -> None:
        by_name = {_key(x.name): x for x in listings}
        stop = {_key(s) for s in stopwords}
        forms: dict[str, Listing] = {}
        for k, x in by_name.items():
            if k in stop:
                continue
            forms[k] = x
            for latin, hangul in PREFIXES.items():
                if k.startswith(latin) and len(k) > len(latin):
                    forms.setdefault(hangul + k[len(latin) :], x)
        for alias, target in ALIASES.items():
            if _key(target) in by_name and _key(target) not in stop:
                forms.setdefault(_key(alias), by_name[_key(target)])
        self.forms = forms
        alts = sorted(forms, key=lambda f: (-len(f), f))
        # any whitespace may sit between the characters of a name
        body = "|".join(r"\s*".join(re.escape(ch) for ch in f) for f in alts)
        self._re = re.compile(f"(?:{body})", re.IGNORECASE)

    def _boundary_ok(self, text: str, start: int, end: int) -> bool:
        if start > 0 and _HANGUL.match(text[start - 1]):
            return False
        rest = text[end : end + 3]
        if not rest or not _HANGUL.match(rest[0]):
            return True
        for p in PARTICLES:
            if rest.startswith(p) and (len(rest) == len(p) or not _HANGUL.match(rest[len(p)])):
                return True
        return False

    def find(self, text: str) -> list[Hit]:
        # URLs and e-mail addresses are blanked (same length, so positions stay valid)
        text = _URL.sub(lambda m: " " * len(m.group(0)), text)
        hits = []
        for m in self._re.finditer(text):
            key = _key(m.group(0))
            a, b = m.start(), m.end()
            if _LATIN.match(key[0]) and a > 0 and _LATIN.match(text[a - 1]):
                continue
            if _LATIN.match(key[-1]) and b < len(text) and _LATIN.match(text[b]):
                continue
            if len(key) <= SHORT and not self._boundary_ok(text, a, b):
                continue
            hits.append(Hit(self.forms[key], m.group(0), m.start(), m.end()))
        return hits


def snippets(text: str, hits: list[Hit], width: int = 250, max_n: int = 4) -> list[str]:
    """Excerpts around hits (merged when they overlap), spread over the whole text."""
    spans: list[list[int]] = []
    for h in sorted(hits, key=lambda h: h.start):
        a, b = max(0, h.start - width), min(len(text), h.end + width)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    if len(spans) > max_n == 1:
        spans = spans[:1]
    elif len(spans) > max_n:  # keep first and last, evenly spaced in between
        idx = sorted({round(i * (len(spans) - 1) / (max_n - 1)) for i in range(max_n)})
        spans = [spans[i] for i in idx]
    return [("…" if a > 0 else "") + text[a:b] + ("…" if b < len(text) else "") for a, b in spans]


def labeler_input(
    *,
    post_id: str,
    channel: str,
    posted_at_kst: str,
    live: bool,
    title: str,
    description: str,
    transcript: str | None,
    matcher: NameMatcher,
    width: int = 250,
    max_snippets: int = 4,
) -> dict:
    found: dict[str, dict] = {}

    def cand(h: Hit) -> dict:
        x = h.listing
        return found.setdefault(
            x.code,
            {"name": x.name, "yahoo_symbol": x.yahoo_symbol, "market": x.market,
             "surfaces": [], "in_title": False, "in_description": False,
             "transcript_hits": 0, "snippets": []},
        )  # fmt: skip

    for field, text in (("in_title", title), ("in_description", description)):
        for h in matcher.find(text):
            c = cand(h)
            c[field] = True
            if h.surface not in c["surfaces"]:
                c["surfaces"].append(h.surface)
    by_code: dict[str, list[Hit]] = {}
    for h in matcher.find(transcript or ""):
        by_code.setdefault(h.listing.code, []).append(h)
        c = cand(h)
        c["transcript_hits"] += 1
        if h.surface not in c["surfaces"]:
            c["surfaces"].append(h.surface)
    for code, hs in by_code.items():
        found[code]["snippets"] = snippets(transcript or "", hs, width, max_snippets)
    order = sorted(
        found.values(),
        key=lambda c: (not c["in_title"], -c["transcript_hits"], c["yahoo_symbol"]),
    )
    return {
        "post_id": post_id, "channel": channel, "posted_at_kst": posted_at_kst, "live": live,
        "title": title, "description": description, "has_transcript": transcript is not None,
        "candidates": order,
    }  # fmt: skip


def prepare_batches(
    videos: list, listings: list[Listing], out_dir: Path, batch_size: int = 25
) -> dict[str, int]:
    """One labeler input line per video (oldest first), `batch_size` videos per file.

    Description footers of the channel are removed first. The files are rewritten
    byte-identically for the same inputs.
    """
    from zoneinfo import ZoneInfo

    kst = ZoneInfo("Asia/Seoul")
    matcher = NameMatcher(listings)
    boiler = boilerplate_lines([v.description for v in videos])
    rows = []
    for v in sorted(videos, key=lambda v: (v.posted_at_utc, v.id)):
        rows.append(
            labeler_input(
                post_id=v.id,
                channel=v.channel,
                posted_at_kst=v.posted_at_utc.astimezone(kst).isoformat(),
                live=v.live_status == "was_live",
                title=v.title,
                description=clean_description(v.description, boiler),
                transcript=v.transcript_text,
                matcher=matcher,
            )  # fmt: skip
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("batch_*.jsonl"):
        old.unlink()
    batches = [rows[i : i + batch_size] for i in range(0, len(rows), batch_size)]
    for n, b in enumerate(batches, start=1):
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in b)
        (out_dir / f"batch_{n:02d}.jsonl").write_text(text, encoding="utf-8", newline="\n")
    return {
        "videos": len(rows),
        "batches": len(batches),
        "candidates": sum(len(r["candidates"]) for r in rows),
        "no_transcript": sum(1 for r in rows if not r["has_transcript"]),
    }
