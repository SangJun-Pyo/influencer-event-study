"""Command line: `uv run python -m study <command>`.

collect  : network. Download raw sources into data/raw (run by the team, not needed to grade).
run      : offline. Rebuild every table and figure from frozen files in data/.
verify   : offline. Compare input and output hashes with data/expected_hashes.json.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from study.labels import KR_CHANNELS, SOURCES, LabelFiles, is_kr, label_files

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"


def _collect_serenity(args: argparse.Namespace) -> None:
    from study.collect.serenity_fetch import collect, make_client

    out = DATA / "raw" / "serenity" / "trackserenity"
    with make_client() as client:
        m = collect(out, date.fromisoformat(args.since), date.fromisoformat(args.until), client)
    print(
        json.dumps(
            {k: m[k] for k in ("since", "until", "days_in_index_range", "count_mismatches")},
            ensure_ascii=False,
        )
    )
    print(f"files: {len(m['files'])} -> {out}")


def _collect_kawz(args: argparse.Namespace) -> None:
    from study.collect.kawz_fetch import collect, make_client

    out = DATA / "raw" / "kawz" / "teapaw"
    with make_client() as client:
        m = collect(out, date.fromisoformat(args.since), date.fromisoformat(args.until), client)
    keys = ("since", "until", "pages", "oldest_post_utc", "stop_reason")
    print(json.dumps({k: m.get(k) for k in keys}, ensure_ascii=False))
    print(f"files: {len(m['files'])} -> {out}")


def _collect_youtube(args: argparse.Namespace) -> None:
    from study.collect.youtube_fetch import collect

    handle = args.channel.lstrip("@")
    out = DATA / "raw" / "youtube" / handle
    m = collect(
        out, handle, date.fromisoformat(args.since), date.fromisoformat(args.until),
        delay=args.delay, skip_live=not args.include_live,
        retry_info_failures=not args.keep_info_failures, max_retryable=args.stop_after,
    )  # fmt: skip
    keys = ("since", "until", "in_window", "transcript_failures", "info_failures")
    print(json.dumps({k: m.get(k) for k in keys}, ensure_ascii=False))
    print(f"files: {len(m['files'])} -> {out}")


def _collect_youtube_asr(args: argparse.Namespace) -> None:
    from study.collect.youtube_asr import collect

    out = DATA / "raw" / "youtube" / args.channel.lstrip("@")
    if not (out / "info").is_dir():
        raise SystemExit(f"no frozen video info under {out}: run `collect youtube` first")
    only = [v.strip() for v in args.only.split(",")] if args.only else None
    m = collect(out, limit=args.limit, only=only)
    keys = ("sample", "failures", "stopped")
    print(json.dumps({k: m.get(k) for k in keys}, ensure_ascii=False))
    print(f"files: {len(m['files'])} -> {out / 'asr'}")


def _collect_youtube_panel(args: argparse.Namespace) -> None:
    from study.collect.youtube_panel import import_downloads

    import_downloads(Path(args.downloads), DATA / "raw" / "youtube")


def _collect_krx(args: argparse.Namespace) -> None:
    from study.collect.krx import collect_krx, load_krx

    out = DATA / "raw" / "krx"
    collect_krx(out)
    rows = load_krx(out)
    by_market: dict[str, int] = {}
    for x in rows:
        by_market[x.market] = by_market.get(x.market, 0) + 1
    print(json.dumps(by_market, ensure_ascii=False), f"-> {out}")


def _files(source: str = "serenity") -> LabelFiles:
    return label_files(DATA, source)


def _label_symbols(source: str) -> set[str]:
    """Every Yahoo symbol a draft or a decision points to (decisions can fix yahoo_symbol)."""
    from study.labels import final_labels, load_decisions, load_drafts
    from study.mapping import cashtag_symbol

    f = _files(source)
    rows = load_drafts(f.draft) + final_labels(f.draft, load_decisions(f.decisions))
    syms: set[str] = set()
    for r in rows:
        for s in (r.get("yahoo_symbol"), cashtag_symbol(r["symbol_raw"])):
            if s:
                syms.add(s)
    return syms


def _collect_meta(args: argparse.Namespace) -> None:
    from study.collect.yahoo_meta import collect_meta

    if is_kr(args.label_source):
        raise SystemExit("Korean sources use the frozen KRX list (collect krx), not Yahoo meta")
    out = _files(args.label_source).meta
    m = collect_meta(out, _label_symbols(args.label_source))
    found = sum(1 for v in m["symbols"].values() if v)
    print(f"symbols: {len(m['symbols'])}, found on Yahoo: {found} -> {out}")


PRICES_US = DATA / "prices" / "us"
MARKET_SYMBOLS = ("^GSPC", "SPY", "QQQ")
PRICES_KR = DATA / "prices" / "kr"  # Yahoo, shared by the Korean channels (kept for comparison)
PRICES_KR_DG = DATA / "prices" / "kr_dg"  # DataGuide: the official Korean prices (2026-12-12)
FLOWS_KR_DG = DATA / "flows" / "kr_dg"  # DataGuide investor net buying (2026-12-12)
RAW_DATAGUIDE = DATA / "raw" / "dataguide"  # licensed exports, git-ignored (ADR 0006)
KR_MARKET_SYMBOLS = ("^KS11", "^KQ11")


def _kr_symbols(source: str) -> set[str]:
    from study.collect.krx import load_krx
    from study.labels import final_labels, load_decisions
    from study.mapping import resolve_kr

    f = _files(source)
    krx = {x.code: x for x in load_krx(DATA / "raw" / "krx")}
    rows = final_labels(f.draft, load_decisions(f.decisions))
    return {s for r in rows if (s := resolve_kr(r, krx).symbol)}


def prices_dir(source: str) -> Path:
    """Serenity's frozen prices stay in prices/us (untouched). A later source only adds
    the symbols that are not there yet, in its own folder with its own MANIFEST."""
    return PRICES_US if source == "serenity" else DATA / "prices" / f"us_{source}"


def _us_symbols(source: str = "serenity") -> set[str]:
    import json as _json

    from study.labels import final_labels, load_decisions
    from study.mapping import resolve

    f = _files(source)
    meta = _json.loads(f.meta.read_text(encoding="utf-8"))["symbols"]
    rows = final_labels(f.draft, load_decisions(f.decisions))
    return {s for r in rows if (s := resolve(r, meta).symbol)}


def _collect_prices(args: argparse.Namespace) -> None:
    from study.collect.prices_yahoo import collect_prices

    source = args.label_source
    if is_kr(source):
        syms = _kr_symbols(source) | set(KR_MARKET_SYMBOLS)
        m = collect_prices(
            PRICES_KR, syms, date.fromisoformat(args.start), date.fromisoformat(args.end)
        )
        print(f"saved: {len(m['files'])}, failed: {m['failed']} -> {PRICES_KR}")
        return
    out = prices_dir(source)
    if source == "serenity":
        syms = _us_symbols() | set(MARKET_SYMBOLS)
    else:
        base = json.loads((PRICES_US / "MANIFEST.json").read_text(encoding="utf-8"))
        known = {f["symbol"] for f in base["files"]} | set(base.get("failed", {}))
        syms = _us_symbols(source) - known
    m = collect_prices(out, syms, date.fromisoformat(args.start), date.fromisoformat(args.end))
    print(f"saved: {len(m['files'])}, failed: {m['failed']} -> {out}")


def _collect_dataguide(args: argparse.Namespace) -> None:
    from study.collect.dataguide import build_kr_flows, build_kr_prices
    from study.collect.krx import load_krx

    krx = {x.code: x.market for x in load_krx(DATA / "raw" / "krx")}
    m = build_kr_prices(RAW_DATAGUIDE, PRICES_KR_DG, krx)
    print(f"saved: {len(m['files'])} files from {len(m['inputs'])} exports -> {PRICES_KR_DG}")
    f = build_kr_flows(RAW_DATAGUIDE, FLOWS_KR_DG, krx)
    print(f"saved: {len(f['files'])} files from {len(f['inputs'])} exports -> {FLOWS_KR_DG}")


def _labels_consolidate(args: argparse.Namespace) -> None:
    from study.labels import consolidate_drafts

    f = _files(args.label_source)
    if f.draft.exists() and not args.force:
        raise SystemExit(f"{f.draft} exists (frozen). Use --force to rebuild.")
    n = consolidate_drafts(f.draft_dir, f.draft)
    print(f"rows: {n} -> {f.draft}")


def _labels_prepare(args: argparse.Namespace) -> None:
    from study.collect.krx import load_krx
    from study.kr_candidates import prepare_batches
    from study.structure import load_videos, regular_videos

    source = args.label_source
    if not is_kr(source):
        raise SystemExit("labels prepare is for the Korean YouTube sources")
    raw = DATA / "raw" / "youtube" / KR_CHANNELS[source]
    manifest = json.loads((raw / "MANIFEST.json").read_text(encoding="utf-8"))
    if "stopped" in manifest and not args.allow_incomplete:
        raise SystemExit(f"collection incomplete ({manifest['stopped']}); rerun collect first")
    out = _files(source).draft_dir.parent / "in"
    videos, n_live = regular_videos(load_videos(raw))  # ADR 0011
    n = prepare_batches(videos, load_krx(DATA / "raw" / "krx"), out, args.batch_size)
    print(json.dumps({**n, "excluded_live": n_live}), f"-> {out}")


def _labels_export(args: argparse.Namespace) -> None:
    from study.labels import export_xlsx, final_labels, load_decisions

    f = _files(args.label_source)
    rows = final_labels(f.draft, load_decisions(f.decisions))
    export_xlsx(rows, f.xlsx)
    print(f"rows: {len(rows)} -> {f.xlsx}")


OUTPUTS = ROOT / "outputs"
EXPECTED = DATA / "expected_hashes.json"


def _run(args: argparse.Namespace) -> None:
    from study.pipeline import run

    m = run(DATA, OUTPUTS)
    for source, c in m["counts"].items():
        print(
            f"[{source}] posts {c['posts_author']}, US mentions {c['us_mentions']},"
            f" events {c['events']}"
        )
        for g, v in c["groups"].items():
            print(
                f"  {g}: events {v['events']}, included {v['included']}, excluded {v['excluded']}"
            )
    for source, info in m["strategy"].items():
        print(f"[{source}] hypothetical strategy: chosen on train = {info['chosen_rule']}")
    print(f"-> {OUTPUTS}")


def _verify(args: argparse.Namespace) -> None:
    run_manifest = json.loads((OUTPUTS / "run_manifest.json").read_text(encoding="utf-8"))
    if args.freeze:
        keep = {k: run_manifest[k] for k in ("inputs_sha256", "outputs_sha256")}
        EXPECTED.write_text(json.dumps(keep, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"expected hashes written -> {EXPECTED}")
        return
    from study.verify import compare_hashes

    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    r = compare_hashes(expected, run_manifest)
    if r.mismatches:
        raise SystemExit("MISMATCH: " + ", ".join(r.mismatches))
    if r.not_checked:
        n_kr = sum(k.startswith("outputs_sha256:") for k in r.not_checked)
        print(
            f"OK: all checked inputs and {r.checked_outputs} output tables match the submitted"
            f" hashes. Korean part not run: DataGuide prices are not in this repository"
            f" (README), {n_kr} Korean tables not checked"
        )
        return
    print(f"OK: all inputs and {r.checked_outputs} output tables match the submitted hashes")


def _source_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--source", dest="label_source", choices=SOURCES, default="serenity")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="study")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("collect", help="download raw sources (network)")
    csub = c.add_subparsers(dest="source", required=True)
    s = csub.add_parser("serenity", help="trackserenity.com day pages")
    s.add_argument("--since", required=True, help="YYYY-MM-DD (UTC archive day)")
    s.add_argument("--until", required=True, help="YYYY-MM-DD (UTC archive day, inclusive)")
    s.set_defaults(func=_collect_serenity)
    k = csub.add_parser("kawz", help="teapaw.org KawzInvests timeline pages (with replies)")
    k.add_argument("--since", required=True, help="YYYY-MM-DD (UTC, inclusive)")
    k.add_argument("--until", required=True, help="YYYY-MM-DD (UTC, inclusive)")
    k.set_defaults(func=_collect_kawz)
    y = csub.add_parser("youtube", help="YouTube channel video info + Korean transcripts")
    y.add_argument("--channel", required=True, help="channel handle, e.g. leesemusaTV")
    y.add_argument("--since", required=True, help="YYYY-MM-DD (UTC upload day, inclusive)")
    y.add_argument("--until", required=True, help="YYYY-MM-DD (UTC upload day, inclusive)")
    y.add_argument("--delay", type=float, default=1.5, help="seconds between requests")
    y.add_argument(
        "--include-live", action="store_true",
        help="also fetch live-replay transcripts (excluded from the sample by default, ADR 0011)",
    )  # fmt: skip
    y.add_argument(
        "--keep-info-failures", action="store_true",
        help="do not ask again for videos whose info failed before (e.g. members-only)",
    )  # fmt: skip
    y.add_argument(
        "--stop-after", type=int, default=3,
        help="stop after this many possibly temporary transcript errors in a row (IpBlocked ...)",
    )  # fmt: skip
    y.set_defaults(func=_collect_youtube)
    ya = csub.add_parser(
        "youtube-asr",
        help="transcribe the sample on a local NVIDIA GPU (ADR 0018; `uv sync --group asr`)",
    )  # fmt: skip
    ya.add_argument("--channel", required=True, help="channel handle, e.g. leesemusaTV")
    ya.add_argument("--limit", type=int, default=None, help="at most this many videos this run")
    ya.add_argument("--only", default=None, help="comma-separated video ids (e.g. a test video)")
    ya.set_defaults(func=_collect_youtube_asr)
    yp = csub.add_parser(
        "youtube-panel", help="freeze transcripts saved from YouTube's transcript panel (ADR 0018)"
    )
    yp.add_argument("--downloads", required=True, help="folder with yt_transcript_<id>.json files")
    yp.set_defaults(func=_collect_youtube_panel)
    kx = csub.add_parser("krx", help="KRX KIND listed-company lists (KOSPI, KOSDAQ)")
    kx.set_defaults(func=_collect_krx)
    m = csub.add_parser("meta", help="Yahoo listing metadata for every labeled symbol")
    _source_arg(m)
    m.set_defaults(func=_collect_meta)
    pr = csub.add_parser("prices", help="Yahoo daily prices for every US symbol + market indexes")
    pr.add_argument("--start", required=True, help="YYYY-MM-DD")
    pr.add_argument("--end", required=True, help="YYYY-MM-DD (inclusive)")
    _source_arg(pr)
    pr.set_defaults(func=_collect_prices)
    dg = csub.add_parser(
        "dataguide", help="freeze data/raw/dataguide exports as Korean price CSVs (offline)"
    )
    dg.set_defaults(func=_collect_dataguide)

    r = sub.add_parser("run", help="rebuild all tables and figures from frozen data (offline)")
    r.set_defaults(func=_run)
    v = sub.add_parser("verify", help="compare run hashes with data/expected_hashes.json")
    v.add_argument("--freeze", action="store_true", help="write expected hashes from this run")
    v.set_defaults(func=_verify)

    lab = sub.add_parser("labels", help="label files")
    lsub = lab.add_subparsers(dest="action", required=True)
    lc = lsub.add_parser("consolidate", help="merge draft batches into the frozen draft file")
    lc.add_argument("--force", action="store_true")
    _source_arg(lc)
    lc.set_defaults(func=_labels_consolidate)
    lp = lsub.add_parser("prepare", help="Korean sources: labeler input batches (candidates)")
    lp.add_argument("--batch-size", type=int, default=25)
    lp.add_argument("--allow-incomplete", action="store_true")
    _source_arg(lp)
    lp.set_defaults(func=_labels_prepare)
    le = lsub.add_parser("export", help="write the final labels XLSX")
    _source_arg(le)
    le.set_defaults(func=_labels_export)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
