from study.mapping import cashtag_symbol, resolve

META = {
    "NVDA": {"exchange": "NMS", "quoteType": "EQUITY", "shortName": "NVIDIA Corporation",
             "longName": "NVIDIA Corporation"},
    "TSM": {"exchange": "NYQ", "quoteType": "EQUITY", "shortName": "Taiwan Semiconductor Manufactur",
            "longName": "Taiwan Semiconductor Manufacturing Company Limited"},
    "SPCX": {"exchange": "NMS", "quoteType": "EQUITY", "shortName": "Space Exploration Technologies ",
             "longName": "Space Exploration Technologies Corp."},
    "QQQ": {"exchange": "NGM", "quoteType": "ETF", "shortName": "Invesco QQQ Trust, Series 1",
            "longName": "Invesco QQQ Trust"},
    "FOO": {"exchange": "PNK", "quoteType": "EQUITY", "shortName": "Foo Holdings ADR",
            "longName": "Foo Holdings"},
    "SOI": None,
}  # fmt: skip


def row(sym: str, company: str, listing: str, yahoo: str | None = None) -> dict:
    return {"symbol_raw": sym, "company": company, "listing": listing, "yahoo_symbol": yahoo}


def test_cashtag_symbol_normalizes() -> None:
    assert cashtag_symbol("$nvda") == "NVDA"
    assert cashtag_symbol("$BRK.B") == "BRK-B"
    assert cashtag_symbol("Kioxia") is None


def test_us_row_confirmed_by_exchange() -> None:
    r = resolve(row("$NVDA", "NVIDIA", "US", "NVDA"), META)
    assert (r.symbol, r.status) == ("NVDA", "us")


def test_foreign_company_with_us_line_and_matching_name_becomes_us() -> None:
    r = resolve(row("$TSM", "Taiwan Semiconductor Manufacturing", "TW"), META)
    assert (r.symbol, r.status) == ("TSM", "us_line_of_foreign")


def test_unlisted_label_but_listed_on_yahoo_becomes_us() -> None:
    r = resolve(row("$SPCX", "SpaceX (Space Exploration Technologies)", "unlisted"), META)
    assert (r.symbol, r.status) == ("SPCX", "listed_per_yahoo")


def test_name_mismatch_goes_to_review() -> None:
    r = resolve(row("$NVDA", "Some Other Co", "unlisted"), META)
    assert r.symbol is None and r.status == "review_name_mismatch"


def test_us_label_without_yahoo_listing_goes_to_review() -> None:
    r = resolve(row("$SOI", "Soitec", "US", "SOI"), META)
    assert r.symbol is None and r.status == "review_us_not_found"


def test_foreign_without_us_line_is_excluded() -> None:
    r = resolve(row("$SOI", "Soitec", "FR"), META)
    assert r.symbol is None and r.status == "non_us"


def test_etf_and_otc_are_excluded() -> None:
    assert resolve(row("$QQQ", "Invesco QQQ", "index_etf_commodity"), META).status == "etf"
    assert resolve(row("$FOO", "Foo Holdings", "US", "FOO"), META).status == "otc"


def test_no_symbol_row() -> None:
    assert resolve(row("", "", "unknown"), META).status == "no_security"


def test_known_aliases_match_legal_names() -> None:
    assert resolve(row("$SPCX", "SpaceX", "unlisted"), META).status == "listed_per_yahoo"
    assert resolve(row("$TSM", "TSMC", "TW"), META).symbol == "TSM"


def test_foreign_label_with_different_us_company_stays_foreign() -> None:
    # $ATS in the text means AT&S (Austria); Yahoo's ATS is a different US company.
    r = resolve(row("$NVDA", "AT&S Austria", "other"), META)
    assert (r.symbol, r.status) == (None, "non_us")


def test_unknown_label_with_us_listing_goes_to_review() -> None:
    r = resolve(row("$NVDA", "unclear name", "unknown"), META)
    assert r.status == "review_name_mismatch"


# --- Korean sources -----------------------------------------------------------------------

from study.collect.krx import Listing  # noqa: E402
from study.mapping import resolve_kr  # noqa: E402

KRX = {
    "005930": Listing("삼성전자", "005930", "KOSPI", "", ""),
    "196170": Listing("알테오젠", "196170", "KOSDAQ", "", ""),
}


def _kr(listing: str, ys: str | None, raw: str = "삼성전자") -> dict:
    return {"symbol_raw": raw, "company": raw, "listing": listing, "yahoo_symbol": ys}


def _rk(row: dict) -> tuple[str | None, str]:
    r = resolve_kr(row, KRX)
    return r.symbol, r.status


def test_kr_listed_code_with_matching_market_is_in_the_sample() -> None:
    assert _rk(_kr("KR", "005930.KS")) == ("005930.KS", "kr")
    assert _rk(_kr("KR", "196170.KQ")) == ("196170.KQ", "kr")


def test_kr_wrong_market_suffix_or_unknown_code_goes_to_review() -> None:
    assert _rk(_kr("KR", "196170.KS")) == (None, "review_market_mismatch")
    assert _rk(_kr("KR", "123456.KS")) == (None, "review_kr_not_found")
    assert _rk(_kr("KR", None)) == (None, "review_kr_not_found")


def test_kr_other_listings_are_counted_not_analyzed() -> None:
    assert _rk(_kr("US", "NVDA")) == (None, "non_kr")
    assert _rk(_kr("index_etf_commodity", None)) == (None, "etf")
    assert _rk(_kr("unknown", None, raw="")) == (None, "no_security")
