"""Compare a run's hashes with the submitted ones (`study verify`).

The public course repository has no DataGuide files (ADR 0019: paid data). There `run` skips
both Korean channels with "no frozen KR prices yet", and their expected hashes are reported as
not checked instead of as a mismatch. Every other difference, including a missing Korean table
when the prices are present, is a mismatch.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from study.labels import KR_CHANNELS

NO_KR_PRICES = "no frozen KR prices yet"  # reason written by pipeline.kr_sources_ready
KINDS = ("inputs_sha256", "outputs_sha256")


@dataclass
class Comparison:
    mismatches: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    checked_outputs: int = 0


def is_korean_key(kind: str, name: str) -> bool:
    if kind == "inputs_sha256":
        return name.startswith(tuple(f"{s}_" for s in KR_CHANNELS)) or name.endswith(
            "_kr_dg_manifest"
        )
    return name.startswith(
        (*(f"tables/{s}/" for s in KR_CHANNELS), "tables/compare_sources_kr.csv",
         "tables/strategy_kr/")
    )  # fmt: skip


def korean_prices_absent(run_manifest: dict) -> bool:
    skipped = run_manifest.get("parameters", {}).get("kr_skipped", {})
    return all(skipped.get(s) == NO_KR_PRICES for s in KR_CHANNELS)


def compare_hashes(expected: dict, run_manifest: dict) -> Comparison:
    skip_kr = korean_prices_absent(run_manifest)
    r = Comparison()
    for kind in KINDS:
        got = run_manifest[kind]
        for name, h in expected[kind].items():
            key = f"{kind}:{name}"
            if skip_kr and name not in got and is_korean_key(kind, name):
                r.not_checked.append(key)
            elif got.get(name) != h:
                r.mismatches.append(key)
            elif kind == "outputs_sha256":
                r.checked_outputs += 1
    return r
