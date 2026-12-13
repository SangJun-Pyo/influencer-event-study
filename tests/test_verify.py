"""`study verify`: Korean tables are reported as not checked, not as a mismatch, only when the
run skipped every Korean channel because the DataGuide prices are absent (public repository,
ADR 0019). Any other difference is still a mismatch."""

from study.verify import compare_hashes

NO_KR_PRICES = "no frozen KR prices yet"

EXPECTED = {
    "inputs_sha256": {
        "raw_manifest": "a",
        "kawz_draft": "b",
        "prices_manifest": "c",
        "leesemusa_draft": "d",
        "leeseungjo_raw_manifest": "e",
        "prices_kr_dg_manifest": "f",
        "flows_kr_dg_manifest": "g",
    },
    "outputs_sha256": {
        "tables/serenity/car_tests.csv": "1",
        "tables/compare_sources.csv": "2",
        "tables/strategy/trades.csv": "3",
        "tables/leesemusa/car_tests.csv": "4",
        "tables/leeseungjo/flows_tests.csv": "5",
        "tables/compare_sources_kr.csv": "6",
        "tables/strategy_kr/trades.csv": "7",
    },
}
US_INPUTS = {"raw_manifest": "a", "kawz_draft": "b", "prices_manifest": "c"}
US_OUTPUTS = {
    "tables/serenity/car_tests.csv": "1",
    "tables/compare_sources.csv": "2",
    "tables/strategy/trades.csv": "3",
}


def _manifest(inputs: dict, outputs: dict, kr_skipped: dict) -> dict:
    return {
        "inputs_sha256": inputs,
        "outputs_sha256": outputs,
        "parameters": {"kr_skipped": kr_skipped},
    }


def test_full_run_matches() -> None:
    m = _manifest(EXPECTED["inputs_sha256"], EXPECTED["outputs_sha256"], {})
    r = compare_hashes(EXPECTED, m)
    assert r.mismatches == [] and r.not_checked == []
    assert r.checked_outputs == 7


def test_public_repo_without_dataguide_checks_the_us_part_only() -> None:
    skipped = {"leesemusa": NO_KR_PRICES, "leeseungjo": NO_KR_PRICES}
    r = compare_hashes(EXPECTED, _manifest(US_INPUTS, US_OUTPUTS, skipped))
    assert r.mismatches == []
    assert r.checked_outputs == 3
    assert len(r.not_checked) == 8  # 4 Korean inputs + 4 Korean tables
    assert "outputs_sha256:tables/compare_sources_kr.csv" in r.not_checked


def test_us_difference_is_still_a_mismatch_without_dataguide() -> None:
    skipped = {"leesemusa": NO_KR_PRICES, "leeseungjo": NO_KR_PRICES}
    outputs = US_OUTPUTS | {"tables/serenity/car_tests.csv": "changed"}
    r = compare_hashes(EXPECTED, _manifest(US_INPUTS, outputs, skipped))
    assert r.mismatches == ["outputs_sha256:tables/serenity/car_tests.csv"]


def test_missing_korean_tables_for_another_reason_are_a_mismatch() -> None:
    skipped = {"leesemusa": "no frozen labels yet", "leeseungjo": NO_KR_PRICES}
    r = compare_hashes(EXPECTED, _manifest(US_INPUTS, US_OUTPUTS, skipped))
    assert r.not_checked == []
    assert "outputs_sha256:tables/leesemusa/car_tests.csv" in r.mismatches


def test_korean_run_with_a_changed_table_is_a_mismatch() -> None:
    outputs = EXPECTED["outputs_sha256"] | {"tables/strategy_kr/trades.csv": "changed"}
    r = compare_hashes(EXPECTED, _manifest(EXPECTED["inputs_sha256"], outputs, {}))
    assert r.mismatches == ["outputs_sha256:tables/strategy_kr/trades.csv"]
