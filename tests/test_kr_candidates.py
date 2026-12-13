from study.collect.krx import Listing
from study.kr_candidates import NameMatcher, labeler_input, snippets

L = [
    Listing("삼성전자", "005930", "KOSPI", "", ""),
    Listing("SK하이닉스", "000660", "KOSPI", "", ""),
    Listing("SK", "034730", "KOSPI", "", ""),
    Listing("대상", "001680", "KOSPI", "", ""),
    Listing("한국전력", "015760", "KOSPI", "", ""),
    Listing("알테오젠", "196170", "KOSDAQ", "", ""),
    Listing("원", "999990", "KOSDAQ", "", ""),
]
M = NameMatcher(L, stopwords={"원"})


def names(text: str) -> list[str]:
    return [h.listing.name for h in M.find(text)]


def test_spacing_and_case_do_not_matter_and_longest_name_wins() -> None:
    assert names("sk 하이닉스랑 삼성 전자") == ["SK하이닉스", "삼성전자"]
    assert names("SK하이닉스") == ["SK하이닉스"]  # not also "SK"


def test_korean_spelling_of_latin_prefix_and_aliases() -> None:
    assert names("에스케이하이닉스, 하이닉스, 하닉") == ["SK하이닉스"] * 3
    assert names("삼전 그리고 한전") == ["삼성전자", "한국전력"]


def test_short_names_need_a_word_boundary_or_particle() -> None:
    assert names("투자 대상으로 보면") == ["대상"]  # particle: kept, the labeler decides
    assert names("대상그룹") == []  # followed by Hangul that is not a particle
    assert names("평가대상") == []  # preceded by Hangul
    assert names("SK가 오른다") == ["SK"]
    assert names("만 원 정도") == []  # stopword


def test_hit_keeps_surface_text_and_position() -> None:
    (h,) = M.find("어제 알테 오젠 샀어요")
    assert h.surface == "알테 오젠"
    assert "어제 알테 오젠 샀어요"[h.start : h.end] == "알테 오젠"


def test_snippets_merge_close_hits_and_cap_count() -> None:
    text = "가" * 100 + "삼성전자" + "나" * 10 + "삼성전자" + "다" * 1000 + "삼성전자" + "라" * 100
    hits = [h for h in M.find(text) if h.listing.code == "005930"]
    sn = snippets(text, hits, width=20, max_n=5)
    assert len(sn) == 2  # first two hits are within one window
    assert sn[0].startswith("…") and "삼성전자" in sn[0]
    assert len(snippets(text, hits, width=20, max_n=1)) == 1


def test_labeler_input_lists_candidates_from_title_description_and_transcript() -> None:
    row = labeler_input(
        post_id="vid1", channel="채널", posted_at_kst="2026-07-01T08:30:00+09:00",
        live=True, title="삼성전자 급등!", description="알테오젠도 봅니다",
        transcript="오늘은 삼성 전자 이야기. 하닉도.", matcher=M,
    )  # fmt: skip
    cands = {c["yahoo_symbol"]: c for c in row["candidates"]}
    assert set(cands) == {"005930.KS", "196170.KQ", "000660.KS"}
    assert cands["005930.KS"]["in_title"] is True
    assert cands["005930.KS"]["transcript_hits"] == 1
    assert cands["196170.KQ"]["in_description"] is True and cands["196170.KQ"]["snippets"] == []
    assert row["has_transcript"] is True


def test_latin_names_need_latin_boundaries_and_urls_are_ignored() -> None:
    m = NameMatcher(
        [Listing("TP", "007980", "KOSPI", "", ""), Listing("NAVER", "035420", "KOSPI", "", "")]
    )
    assert [h.listing.name for h in m.find("http://cafe.naver.com 그리고 HTTP")] == []
    assert [h.listing.name for h in m.find("네이버 말고 NAVER가, tp는")] == ["NAVER", "NAVER", "TP"]


def test_channel_boilerplate_lines_are_removed() -> None:
    from study.kr_candidates import boilerplate_lines, clean_description

    descs = [f"영상 {i} 삼성전자\n* 샘표식품 지분 공시 경험\n" for i in range(9)] + ["다른 영상"]
    boiler = boilerplate_lines(descs, share=0.2)
    assert boiler == {"* 샘표식품 지분 공시 경험"}
    assert clean_description(descs[0], boiler) == "영상 0 삼성전자"


def test_prepare_batches_writes_deterministic_labeler_inputs(tmp_path) -> None:
    import json
    from datetime import UTC, datetime

    from study.kr_candidates import prepare_batches
    from study.structure import Video

    def v(i: int, title: str, desc: str, tr: str | None) -> Video:
        return Video(f"v{i}", "채널", datetime(2026, 7, i, 6, tzinfo=UTC), title,
                     desc, tr, 600, "was_live" if i == 1 else "not_live")  # fmt: skip

    footer = "* 샘표식품 지분 공시 경험"
    vids = [v(i, f"영상 {i}", f"알테오젠 {i}편\n{footer}", "삼성전자 좋다" if i != 3 else None)
            for i in (3, 1, 2)]  # fmt: skip
    n = prepare_batches(vids, L, tmp_path, batch_size=2)
    assert n == {"videos": 3, "batches": 2, "candidates": 5, "no_transcript": 1}
    first = [json.loads(x) for x in (tmp_path / "batch_01.jsonl").read_text("utf-8").splitlines()]
    assert [r["post_id"] for r in first] == ["v1", "v2"]
    assert first[0]["posted_at_kst"] == "2026-07-01T15:00:00+09:00" and first[0]["live"] is True
    assert footer not in first[0]["description"]
    before = (tmp_path / "batch_01.jsonl").read_bytes()
    prepare_batches(vids, L, tmp_path, batch_size=2)
    assert (tmp_path / "batch_01.jsonl").read_bytes() == before


def test_default_stopwords_and_subtitle_misspellings_of_hynix() -> None:
    from study.kr_candidates import STOPWORDS

    listings = [
        *L,
        Listing("이닉스", "452400", "KOSDAQ", "", ""),
        Listing("하스", "450330", "KOSDAQ", "", ""),
        Listing("사람인", "143240", "KOSDAQ", "", ""),
        Listing("CS", "065770", "KOSDAQ", "", ""),
    ]
    m = NameMatcher(listings)  # default stopwords
    assert {"원", "대상", "사람인", "나무가", "제테마", "CS", "이닉스", "하스"} <= STOPWORDS

    def found(text: str) -> list[str]:
        return [h.listing.name for h in m.find(text)]

    assert found("투자 대상으로 보면 사람인데 CS 행사") == []
    # auto-subtitle spellings of SK하이닉스 map to it, the fragments alone are not candidates
    assert found("SK이닉스, 에스카이닉스, SK 하스, SK한스") == ["SK하이닉스"] * 4
    assert found("이닉스 하스") == []
