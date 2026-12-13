"""Figures for the report. PNGs are not hashed (bytes differ across platforms)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

LABELS = {
    "thesis_all": "Thesis (all stances)",
    "thesis_positive": "Thesis, positive",
    "thesis_negative": "Thesis, negative",
    "thesis_mixed": "Thesis, mixed",
    "thesis_positive_high_conf": "Thesis, positive, high confidence",
    "mention_only": "Mention only (no investment view)",
}


MODEL_LABELS = {"sp500": "S&P 500", "krx": "KOSPI/KOSDAQ by listing"}


def figures(caar: pd.DataFrame, out: Path, model: str = "sp500") -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out.mkdir(parents=True, exist_ok=True)
    sp = caar[caar["market"] == model]
    for col, ylabel, fname in (
        ("caar", f"CAAR (market model, {MODEL_LABELS[model]})", "caar_by_group.png"),
        ("aav", "Abnormal log volume", "abnormal_volume_by_group.png"),
    ):
        fig, ax = plt.subplots(figsize=(8, 4.5))
        for g, df in sp.groupby("group", sort=True):
            ax.plot(df["day"], df[col], marker="o", ms=3,
                    label=f"{LABELS.get(g, g)} (n={int(df['n'].iloc[0])})")  # fmt: skip
        ax.axvline(0, color="grey", lw=0.8, ls="--")
        ax.axhline(0, color="grey", lw=0.8)
        ax.set_xlabel("Trading days relative to mention (t0 = first close after post)")
        ax.set_ylabel(ylabel)
        ax.legend(fontsize=7)
        fig.tight_layout()
        fig.savefig(out / fname, dpi=150)
        plt.close(fig)


# Korean glyphs for the disclaimer; matplotlib falls back along this list (figures are not hashed).
_FONTS = ["Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR", "DejaVu Sans"]


def strategy_figure(trades: pd.DataFrame, rule: str | None, source: str, out: Path) -> None:
    """Cumulative (summed) net return of the chosen rule, train vs test, with ^GSPC alongside."""
    import logging

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from study.strategy import DISCLAIMER

    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    out.mkdir(parents=True, exist_ok=True)
    with plt.rc_context({"font.family": _FONTS}):
        fig, axes = plt.subplots(1, 2, figsize=(10, 4.2), sharey=True)
        for ax, period in zip(axes, ("train", "test"), strict=True):
            g = trades[(trades["rule"] == rule) & (trades["period"] == period)] if rule else None
            if g is None or g.empty:
                ax.set_title(f"{period}: no trades")
                continue
            g = g.sort_values(["exit_date", "entry_date", "symbol"], kind="mergesort")
            x = pd.to_datetime(g["exit_date"])
            ax.step(x, g["net"].cumsum(), where="post", label=f"{rule} (net, n={len(g)})")
            bench = g["direction"] * g["benchmark"]
            ax.step(x, bench.cumsum(), where="post", ls="--", label="^GSPC, same days")
            ax.axhline(0, color="grey", lw=0.8)
            ax.set_title(f"{source} - {period}")
            ax.tick_params(axis="x", labelrotation=30, labelsize=7)
            ax.legend(fontsize=7)
        axes[0].set_ylabel("Sum of trade returns (equal weight)")
        fig.suptitle(f"{DISCLAIMER} (hypothetical simulation, costs 10 bp per side)", fontsize=9)
        fig.tight_layout()
        fig.savefig(out / f"equity_{source}.png", dpi=150)
        plt.close(fig)
