"""`study run`: frozen inputs -> every table and figure. No network access.

Stages and what each one counts (all counts go to outputs/run_manifest.json):
1. verify input hashes (raw archive, prices, label files)
2. posts -> final labels (draft + decisions) -> US mapping -> mentions
3. mentions -> events (first-mention rule, event day t0)
4. events -> market-model event study per group
5. tables (CSV, fixed rounding) and figures (PNG, not hashed)
"""

from __future__ import annotations

import hashlib
import json
import platform
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from importlib import metadata
from pathlib import Path

import numpy as np
import pandas as pd

from study.collect.krx import load_krx
from study.events import KR, US, Event, Market, Mention, build_events, event_day, market_index
from study.eventstudy import EventWindow, aggregate, analyze_event
from study.extensions import (
    CRED_SEED,
    MATCH_GROUP,
    ResultCache,
    credibility,
    matched_control,
    posting_time_tests,
    sample_positions,
    video_views,
    views_tables,
)
from study.flows import flow_tables
from study.labels import KR_CHANNELS, final_labels, is_kr, label_files, load_decisions
from study.labels import SOURCES as ALL_SOURCES
from study.mapping import resolve, resolve_kr
from study.strategy import (
    DISCLAIMER,
    KR_COSTS,
    MIN_TRAIN_TRADES,
    PERIODS,
    PLACEBO_DRAWS,
    PLACEBO_EXCLUDE,
    PLACEBO_SEED,
    RULES,
    US_COSTS,
    Costs,
    PriceBook,
    Signal,
    blocked_days,
    choose_rule,
    close_signals,
    placebo_candidates,
    placebo_means,
    simulate,
    summarize,
)
from study.structure import (
    KawzLoadResult,
    LoadResult,
    load_kawz_posts,
    load_serenity_posts,
    load_videos,
    regular_videos,
    verified_files,
)

WINDOW = EventWindow()
GAP_DAYS = (
    15  # main: no earlier thesis on the symbol within 15 trading days (windows never overlap)
)
STRICT_GAP_DAYS = 20  # robustness: no mention of any role within 20 trading days
CAR_WINDOWS = [(-5, -1), (0, 0), (0, 1), (0, 5), (0, 10), (-1, 1)]
MARKETS = {"sp500": "^GSPC", "qqq": "QQQ"}
# Korean market model: the index of the stock's listing market (KOSPI or KOSDAQ)
KR_MARKETS: dict[str, Callable[[str], str]] = {"krx": market_index}
KR_INDEXES = {"^KS11", "^KQ11"}
DECIMALS = 8


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_prices(prices_dir: Path) -> dict[str, pd.DataFrame]:
    files = verified_files(prices_dir)
    manifest = json.loads((prices_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    out = {}
    for f in manifest["files"]:
        df = pd.read_csv(prices_dir / f["path"], index_col="date", parse_dates=["date"])
        assert f["path"] in files
        out[f["symbol"]] = df
    return out


def mentions_from_labels(
    rows: list[dict], meta: dict, posts: dict, resolver: Callable = resolve
) -> tuple[list[Mention], Counter]:
    status: Counter[str] = Counter()
    ms = []
    for r in rows:
        res = resolver(r, meta)
        status[res.status] += 1
        if res.symbol is None:
            continue
        p = posts[r["post_id"]]
        ms.append(
            Mention(r["post_id"], res.symbol, p.posted_at_utc, r["role"], r["stance"],
                    r["confidence"], r["row_key"])
        )  # fmt: skip
    return ms, status


def returns_and_volume(
    prices: dict[str, pd.DataFrame], days: pd.DatetimeIndex, index_symbols: set[str]
) -> tuple[dict[str, pd.Series], dict[str, pd.Series]]:
    """Daily simple returns from adjusted closes on the market calendar.

    Missing days stay NaN (no filling). For stocks, a day with zero volume had
    no trading (halt, stale vendor price), so its close is treated as missing.
    """
    ret, vol = {}, {}
    for sym, df in prices.items():
        adj = df["Adj Close"].reindex(days)
        v = df["Volume"].reindex(days)
        if sym not in index_symbols:
            adj = adj.mask(v == 0)
            v = v.mask(v == 0)
        ret[sym] = adj / adj.shift(1) - 1
        vol[sym] = v
    return ret, vol


def _index_of(mkt: str | Callable[[str], str], symbol: str) -> str:
    return mkt(symbol) if callable(mkt) else mkt


def study_group(
    events: list[Event], ret, vol, mkt: str | Callable[[str], str], days_pos
) -> tuple[list, pd.DataFrame, list]:
    results, rows, pairs = [], [], []
    for e in events:
        if e.symbol not in ret:
            res_ok, reason, res = False, "no_price_file", None
        else:
            m = ret[_index_of(mkt, e.symbol)]
            res = analyze_event(ret[e.symbol], m, vol[e.symbol], days_pos[e.t0], WINDOW)
            res_ok, reason = res.ok, res.reason
        if res_ok:
            results.append(res)
            pairs.append((e, res))
        rows.append(
            {**asdict(e), "posted_at_utc": e.posted_at_utc.isoformat(), "t0": e.t0.isoformat(),
             "included": res_ok, "exclusion": reason,
             "beta": res.beta if res_ok else np.nan,
             "car_0_1": float(res.ar.loc[0:1].sum()) if res_ok else np.nan,
             "car_m5_m1": float(res.ar.loc[-5:-1].sum()) if res_ok else np.nan,
             "av_0": float(res.av.loc[0]) if res_ok else np.nan}
        )  # fmt: skip
    return results, pd.DataFrame(rows), pairs


def _write_csv(df: pd.DataFrame, path: Path, index: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.round(DECIMALS).to_csv(path, index=index, lineterminator="\n", float_format=f"%.{DECIMALS}f")


SOURCES = ("serenity", "kawz")  # US sources
# Investor net buying (DataGuide flows) for these groups of the Korean sources
FLOW_GROUPS = ("thesis_all", "thesis_positive", "thesis_negative", "robust_host_only_positive",
               "mention_only")  # fmt: skip
KR_PRICE_DIR = "kr_dg"  # DataGuide official prices (2026-12-12); prices/kr = Yahoo, kept
PRICE_DIRS = ("us", "us_kawz")  # us: Serenity's frozen set; us_kawz: symbols only Kawz needs


@dataclass
class MarketData:
    """Everything one market's analysis needs: calendar, returns, models, costs."""

    market: Market
    models: dict  # model name -> index symbol, or function symbol -> index
    ret: dict
    vol: dict
    day_list: list
    days_pos: dict
    book: PriceBook
    costs: Costs

    @property
    def main_model(self) -> str:
        return next(iter(self.models))


@dataclass
class VideoLoad:
    posts: list
    excluded: Counter


def _source_inputs(
    data: Path, source: str
) -> tuple[dict[str, Path], LoadResult | KawzLoadResult | VideoLoad]:
    """Label files + raw archive manifest of one source, and its verified own posts."""
    lf = label_files(data, source)
    files = {"draft": lf.draft, "decisions": lf.decisions, "meta": lf.meta}
    loaded: LoadResult | KawzLoadResult | VideoLoad
    if is_kr(source):
        raw = data / "raw" / "youtube" / KR_CHANNELS[source]
        videos, n_live = regular_videos(load_videos(raw))  # live replays out (ADR 0011)
        loaded = VideoLoad(videos, Counter({"live_replay": n_live} if n_live else {}))
    elif source == "serenity":
        raw = data / "raw" / "serenity" / "trackserenity"
        loaded = load_serenity_posts(raw)
    else:
        raw = data / "raw" / "kawz" / "teapaw"
        loaded = load_kawz_posts(raw)  # replies and quotes count as own posts, as for Serenity
    files["raw_manifest"] = raw / "MANIFEST.json"
    return files, loaded


def analyze_source(data: Path, source: str, md: MarketData, tables: Path) -> dict:
    """Stages 2-4 for one source with the same rules for every source."""
    ret, vol, day_list, days_pos = md.ret, md.vol, md.day_list, md.days_pos
    mk = md.market
    files, loaded = _source_inputs(data, source)
    lf = label_files(data, source)
    rows = final_labels(lf.draft, load_decisions(lf.decisions))
    if is_kr(source):
        krx = {x.code: x for x in load_krx(lf.meta.parent)}
        post_obj = {v.id: v for v in loaded.posts}
        mentions, map_status = mentions_from_labels(rows, krx, post_obj, resolve_kr)
    else:
        meta = json.loads(lf.meta.read_text(encoding="utf-8"))["symbols"]
        post_obj = {p.post_id: p for p in loaded.posts}
        mentions, map_status = mentions_from_labels(rows, meta, post_obj)

    thesis_m = [m for m in mentions if m.role == "thesis"]
    mention_m = [m for m in mentions if m.role == "mention"]
    # Main sample: thesis events, no earlier thesis on the symbol within GAP_DAYS.
    events, ev_excl = build_events(thesis_m, day_list, GAP_DAYS, mk)
    # Robustness: strict fresh attention (no mention of any role in 20 days) and
    # every thesis day (overlapping windows allowed).
    strict, _ = build_events(mentions, day_list, STRICT_GAP_DAYS, mk)
    every, _ = build_events(thesis_m, day_list, 0, mk)
    mention_ev, _ = build_events(mention_m, day_list, GAP_DAYS, mk)

    def stance(evs: list[Event], s: str) -> list[Event]:
        return [e for e in evs if e.stance == s]

    groups = {
        "thesis_all": events,
        "thesis_positive": stance(events, "positive"),
        "thesis_negative": stance(events, "negative"),
        "thesis_mixed": stance(events, "mixed"),
        "thesis_positive_high_conf": [e for e in stance(events, "positive")
                                      if e.confidence == "high"],
        "robust_strict_fresh_positive": stance([e for e in strict if e.role == "thesis"],
                                               "positive"),
        "robust_every_thesis_day_positive": stance(every, "positive"),
        "mention_only": mention_ev,
    }  # fmt: skip
    if is_kr(source):
        # ADR 0010 addendum: channel staff opinions count as thesis ([R-staff]); this
        # robustness group keeps the host's own opinions only (first-mention rule rerun).
        staff = {r["row_key"] for r in rows if (r.get("note") or "").startswith("[R-staff]")}
        host_ev, _ = build_events([m for m in thesis_m if m.row_key not in staff],
                                  day_list, GAP_DAYS, mk)  # fmt: skip
        groups["robust_host_only_positive"] = stance(host_ev, "positive")

    car_all, av_all, caar_all, counts = [], [], [], {}
    main_pairs: list = []
    main_events: dict[str, pd.DataFrame] = {}  # group -> events table (main model)
    main = md.main_model
    for mkt_name, mkt in md.models.items():
        for g, evs in groups.items():
            if mkt_name != main and g not in ("thesis_all", "thesis_positive"):
                continue  # QQQ is a robustness check for the main groups only
            results, ev_df, pairs = study_group(evs, ret, vol, mkt, days_pos)
            if g == "thesis_positive" and mkt_name == main:
                main_pairs = pairs
            name = f"{g}__{mkt_name}"
            counts[name] = {
                "events": len(evs),
                "included": int(ev_df["included"].sum()) if len(ev_df) else 0,
                "excluded": dict(Counter(ev_df.loc[~ev_df["included"], "exclusion"]))
                if len(ev_df)
                else {},
            }
            if mkt_name == main:
                _write_csv(ev_df, tables / "events" / f"{g}.csv", index=False)
                main_events[g] = ev_df
            agg = aggregate(results, CAR_WINDOWS)
            if agg.n == 0:
                continue
            car_all.append(agg.car_tests.assign(group=g, market=mkt_name))
            av_all.append(agg.av_tests.assign(group=g, market=mkt_name))
            caar_all.append(
                pd.DataFrame({"day": agg.caar.index, "aar": agg.aar.values,
                              "caar": agg.caar.values, "aav": agg.aav.values,
                              "group": g, "market": mkt_name, "n": agg.n})
            )  # fmt: skip

    car = pd.concat(car_all).rename_axis("window")
    _write_csv(car, tables / "car_tests.csv")
    _write_csv(pd.concat(av_all).rename_axis("window"), tables / "abnormal_volume_tests.csv")
    caar = pd.concat(caar_all, ignore_index=True)
    _write_csv(caar, tables / "caar_by_day.csv", index=False)

    # Every thesis day of the source on a symbol: not a "non-event" day for the placebo.
    # (Any-role mentions are too dense: for often-named symbols no day would be left.)
    thesis_pos: dict[str, list[int]] = {}
    for m in thesis_m:
        t0 = event_day(m.posted_at_utc, day_list, mk)
        if t0 is not None:
            thesis_pos.setdefault(m.symbol, []).append(days_pos[t0])

    # Every mention (any role) of the source: matched controls must not be named around t0
    mention_pos: dict[str, list[int]] = {}
    for m in mentions:
        t0 = event_day(m.posted_at_utc, day_list, mk)
        if t0 is not None:
            mention_pos.setdefault(m.symbol, []).append(days_pos[t0])

    return {
        "inputs": {k: _sha(p) for k, p in files.items()},
        "group_events": groups,
        "mention_pos": mention_pos,
        "car": car,
        "caar": caar,
        "groups": list(groups),
        "main_pairs": main_pairs,
        "main_events": main_events,
        "thesis_pos": thesis_pos,
        "counts": {
            "market": mk.name,
            "posts_author": len(loaded.posts),
            "posts_excluded": dict(loaded.excluded),
            "label_rows": len(rows),
            "mapping_status": dict(sorted(map_status.items())),
            "us_mentions": len(mentions),
            "events": len(events),
            "event_exclusions": dict(ev_excl),
            "groups": counts,
        },
    }


def compare_sources(results: dict[str, dict], models: dict = MARKETS) -> pd.DataFrame:
    """Same group x market x window for every source side by side (no ranking, group view)."""
    cols = {"n": "n", "mean": "mean_car", "p_t": "p_t", "p_wilcoxon": "p_wilcoxon"}
    order_g = list(dict.fromkeys(g for r in results.values() for g in r["groups"]))
    order_w = [f"[{a},{b}]" for a, b in CAR_WINDOWS]
    frames = []
    for src, r in results.items():
        df = r["car"].reset_index()[["group", "market", "window", *cols]]
        df = df.rename(columns={k: f"{v}_{src}" for k, v in cols.items()})
        frames.append(df.set_index(["group", "market", "window"]))
    out = pd.concat(frames, axis=1, join="outer").reset_index()
    out["_g"] = out["group"].map(order_g.index)
    out["_m"] = out["market"].map(list(models).index)
    out["_w"] = out["window"].map(order_w.index)
    out = out.sort_values(["_m", "_g", "_w"]).drop(columns=["_g", "_m", "_w"])
    return out.reset_index(drop=True)


def strategy_for_source(
    source: str, r: dict, md: MarketData
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Trades + summary (all rules, both periods) + placebo for one source."""
    ret, vol, book, days_pos, costs = md.ret, md.vol, md.book, md.days_pos, md.costs
    mkt = md.models[md.main_model]
    signals = []
    for e, res in r["main_pairs"]:
        m = ret[_index_of(mkt, e.symbol)]
        ar0, av0 = close_signals(ret[e.symbol], m, vol[e.symbol], days_pos[e.t0], WINDOW)
        assert abs(ar0 - res.ar[0]) < 1e-12 and abs(av0 - res.av[0]) < 1e-12
        signals.append(Signal(e.symbol, e.t0, e.posted_at_utc, e.row_key, ar0, av0))
    trades = simulate(signals, RULES, book, mkt, costs, md.market)
    skipped = trades.attrs.get("skipped", {})
    summary = summarize(trades)
    blocked = blocked_days(r["thesis_pos"], len(book.days))
    src_i = ALL_SOURCES.index(source)  # US sources keep seeds 0 and 1
    rule_keys = [x.key for x in RULES]
    plc = []
    for row in summary.itertuples(index=False):
        sub = trades[(trades["rule"] == row.rule) & (trades["period"] == row.period)]
        cands = placebo_candidates(sub, book, blocked, row.period, costs)
        seed = [PLACEBO_SEED, src_i, rule_keys.index(row.rule), list(PERIODS).index(row.period)]
        has = np.array([len(c) > 0 for c in cands], dtype=bool)
        actual = float(sub["net"].to_numpy()[has].mean()) if has.any() else float("nan")
        if not has.any():
            plc.append({"placebo_trades": 0})
            continue
        means = placebo_means([c for c in cands if len(c)], PLACEBO_DRAWS, seed)
        plc.append(
            {"placebo_trades": int(has.sum()), "placebo_actual_mean": actual,
             "placebo_mean": float(means.mean()),
             "placebo_p05": float(np.quantile(means, 0.05)),
             "placebo_p95": float(np.quantile(means, 0.95)),
             "placebo_percentile": float(100 * np.mean(means <= actual))}
        )  # fmt: skip
    summary = pd.concat([summary, pd.DataFrame(plc)], axis=1)
    order = {k: i for i, k in enumerate(rule_keys)} | {p: i for i, p in enumerate(PERIODS)}
    summary = summary.sort_values(["period", "rule"], key=lambda s: s.map(order))
    summary = summary.reset_index(drop=True)
    info = {"signals": len(signals), "skipped": skipped,
            "chosen_rule": choose_rule(summary)}  # fmt: skip
    return trades, summary, info


def _labelled(df: pd.DataFrame, source: str, costs: Costs, last_day: date) -> pd.DataFrame:
    out = df.copy()
    out.insert(0, "source", source)
    if "period" in out.columns:
        out["period_start"] = out["period"].map(lambda p: PERIODS[p][0].isoformat())
        out["period_end"] = out["period"].map(lambda p: (PERIODS[p][1] or last_day).isoformat())
    out["cost_buy_bp"] = costs.buy_bp
    out["cost_sell_bp"] = costs.sell_bp
    out["note"] = DISCLAIMER
    return out


def _market_data(
    prices: dict[str, pd.DataFrame], market: Market, calendar: str, indexes: set[str],
    models: dict, costs: Costs,
) -> MarketData:  # fmt: skip
    days = pd.DatetimeIndex(prices[calendar].index).sort_values()
    day_list = [d.date() for d in days]
    ret, vol = returns_and_volume(prices, days, indexes)
    return MarketData(
        market=market, models=models, ret=ret, vol=vol, day_list=day_list,
        days_pos={d: i for i, d in enumerate(day_list)},
        book=PriceBook(prices, day_list, indexes), costs=costs,
    )  # fmt: skip


def _strategy_tables(strat_trades: list, strat_summary: list, strat_info: dict, st: Path) -> None:
    trades_all = pd.concat(strat_trades, ignore_index=True)
    summary_all = pd.concat(strat_summary, ignore_index=True)
    _write_csv(trades_all, st / "trades.csv", index=False)
    _write_csv(summary_all, st / "summary.csv", index=False)
    sel = []
    for source, info in strat_info.items():
        s = summary_all[(summary_all["source"] == source)
                        & (summary_all["rule"] == info["chosen_rule"])]  # fmt: skip
        sel.append(s.assign(chosen_on=f"train mean_net, trades >= {MIN_TRAIN_TRADES}"))
    _write_csv(pd.concat(sel, ignore_index=True), st / "selection.csv", index=False)


def _result_cache(md: MarketData) -> ResultCache:
    model = md.models[md.main_model]
    return ResultCache(md.ret, md.vol, lambda s: _index_of(model, s), WINDOW)


def extension_tables(
    data: Path, source: str, r: dict, md: MarketData, cache: ResultCache, tables: Path
) -> None:
    """Follow-up analyses (2026-12-13, `extensions.py`): new tables only."""
    groups, days_pos = r["group_events"], md.days_pos
    positions = sample_positions(md.day_list, WINDOW)
    seed = [CRED_SEED, *source.encode()]
    cred = credibility(groups, cache, days_pos, positions, r["thesis_pos"], seed)
    _write_csv(cred, tables / "credibility.csv", index=False)
    index_syms = set(KR_INDEXES) | set(MARKETS.values())
    universe = sorted(s for s in md.ret if s not in index_syms)
    tests, ev = matched_control(groups[MATCH_GROUP], cache, days_pos, universe, r["mention_pos"])
    _write_csv(tests, tables / "matched_control_tests.csv", index=False)
    _write_csv(ev, tables / "events" / "matched_control.csv", index=False)
    pt = posting_time_tests(groups[MATCH_GROUP], cache, days_pos, md.market)
    _write_csv(pt, tables / "posting_time_tests.csv", index=False)
    if is_kr(source):
        views = video_views(data / "raw" / "youtube" / KR_CHANNELS[source])
        vt, vr = views_tables(groups[MATCH_GROUP], cache, days_pos, views)
        _write_csv(vt, tables / "views_tests.csv", index=False)
        _write_csv(vr, tables / "views_regression.csv", index=False)


def kr_sources_ready(data: Path) -> tuple[list[str], dict[str, str]]:
    """Korean sources with frozen labels; the others are reported as skipped, not run."""
    ready, skipped = [], {}
    for source in KR_CHANNELS:
        if not label_files(data, source).draft.exists():
            skipped[source] = "no frozen labels yet"
        elif not (data / "prices" / KR_PRICE_DIR / "MANIFEST.json").exists():
            skipped[source] = "no frozen KR prices yet"
        else:
            ready.append(source)
    return ready, skipped


def run(data: Path, out: Path) -> dict:
    prices: dict[str, pd.DataFrame] = {}
    inputs: dict[str, str] = {}
    for d in PRICE_DIRS:
        pdir = data / "prices" / d
        part = load_prices(pdir)
        overlap = set(part) & set(prices)
        if overlap:
            raise ValueError(f"symbols frozen twice: {sorted(overlap)}")
        prices.update(part)
        key = "prices_manifest" if d == "us" else f"prices_{d}_manifest"
        inputs[key] = _sha(pdir / "MANIFEST.json")
    us = _market_data(prices, US, "^GSPC", set(MARKETS.values()), MARKETS, US_COSTS)

    from study.report import figures, strategy_figure

    tables = out / "tables"
    results: dict[str, dict] = {}
    strat_info: dict[str, dict] = {}

    caches: dict[str, ResultCache] = {}

    def one_source(source: str, md: MarketData, trades_l: list, summary_l: list) -> None:
        r = analyze_source(data, source, md, tables / source)
        cache = caches.setdefault(md.market.name, _result_cache(md))
        extension_tables(data, source, r, md, cache, tables / source)
        prefix = "" if source == "serenity" else f"{source}_"  # Serenity keys kept as before
        inputs.update({f"{prefix}{k}": h for k, h in r["inputs"].items()})
        figures(r["caar"], out / "figures" / source, md.main_model)
        results[source] = r
        trades, summary, info = strategy_for_source(source, r, md)
        trades_l.append(_labelled(trades, source, md.costs, md.day_list[-1]))
        summary_l.append(_labelled(summary, source, md.costs, md.day_list[-1]))
        strat_info[source] = info
        strategy_figure(trades, info["chosen_rule"], source, out / "figures" / "strategy")

    us_trades: list = []
    us_summary: list = []
    for source in SOURCES:
        one_source(source, us, us_trades, us_summary)
    _write_csv(
        compare_sources({s: results[s] for s in SOURCES}), tables / "compare_sources.csv",
        index=False,
    )  # fmt: skip
    _strategy_tables(us_trades, us_summary, {s: strat_info[s] for s in SOURCES},
                     tables / "strategy")  # fmt: skip

    # Korean sources: own calendar (KOSPI index days), KOSPI/KOSDAQ market model, KR costs
    kr_ready, kr_skipped = kr_sources_ready(data)
    if kr_ready:
        kdir = data / "prices" / KR_PRICE_DIR
        kr_prices = load_prices(kdir)
        inputs[f"prices_{KR_PRICE_DIR}_manifest"] = _sha(kdir / "MANIFEST.json")
        kr = _market_data(kr_prices, KR, "^KS11", KR_INDEXES, KR_MARKETS, KR_COSTS)
        kr_trades: list = []
        kr_summary: list = []
        for source in kr_ready:
            one_source(source, kr, kr_trades, kr_summary)
        _write_csv(
            compare_sources({s: results[s] for s in kr_ready}, KR_MARKETS),
            tables / "compare_sources_kr.csv", index=False,
        )  # fmt: skip
        _strategy_tables(kr_trades, kr_summary, {s: strat_info[s] for s in kr_ready},
                         tables / "strategy_kr")  # fmt: skip
        fdir = data / "flows" / KR_PRICE_DIR
        if (fdir / "MANIFEST.json").exists():
            inputs[f"flows_{KR_PRICE_DIR}_manifest"] = _sha(fdir / "MANIFEST.json")
            flows = load_prices(fdir)  # same MANIFEST format and hash check
            for source in kr_ready:
                ev = {g: results[source]["main_events"][g] for g in FLOW_GROUPS
                      if g in results[source]["main_events"]}  # fmt: skip
                by_day, tests, n = flow_tables(ev, flows, kr.day_list, WINDOW, CAR_WINDOWS)
                _write_csv(by_day, tables / source / "flows_by_day.csv", index=False)
                _write_csv(tests, tables / source / "flows_tests.csv", index=False)
                results[source]["counts"]["flows"] = n

    outputs = {
        str(p.relative_to(out)).replace("\\", "/"): _sha(p) for p in sorted(tables.rglob("*.csv"))
    }
    manifest = {
        "inputs_sha256": inputs,
        "outputs_sha256": outputs,
        "counts": {s: r["counts"] for s, r in results.items()},
        "strategy": strat_info,
        "parameters": {
            "window": asdict(WINDOW),
            "gap_days": GAP_DAYS,
            "car_windows": CAR_WINDOWS,
            "markets": MARKETS,
            "markets_kr": {"krx": dict(sorted({".KS": "^KS11", ".KQ": "^KQ11"}.items()))},
            "kr_skipped": kr_skipped,
            "strategy": {
                "rules": [asdict(x) | {"key": x.key} for x in RULES],
                "periods": {
                    k: [a.isoformat(), b.isoformat() if b else None]
                    for k, (a, b) in PERIODS.items()
                },
                "costs_bp": asdict(US_COSTS),
                "costs_bp_kr": asdict(KR_COSTS),
                "min_train_trades": MIN_TRAIN_TRADES,
                "placebo": {
                    "draws": PLACEBO_DRAWS,
                    "seed": PLACEBO_SEED,
                    "exclude_days_around_thesis_posts": list(PLACEBO_EXCLUDE),
                },
                "note": DISCLAIMER,
            },
        },  # fmt: skip
        "environment": {
            "python": platform.python_version(),
            "pandas": metadata.version("pandas"),
            "numpy": metadata.version("numpy"),
            "scipy": metadata.version("scipy"),
        },
    }
    (out / "run_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest
