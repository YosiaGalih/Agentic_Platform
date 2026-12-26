"""What a run measured, and whether it passed (docs/phase-6/DESIGN.md section 5.5)."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

# The 95th percentile each request must stay within, in milliseconds.
TARGETS_MS: Mapping[str, int] = {
    "order_confirm": 500,
    "kopi_menu": 300,
    "report_daily": 1000,
    "report_31_days": 3000,
    "overview": 3000,
    "recommendations": 3000,
}


@dataclass(frozen=True)
class Failure:
    """A request that did not get the answer it should: an HTTP status or a transport error."""

    name: str
    what: str


@dataclass
class Measurements:
    """Milliseconds per request name, of the requests that succeeded, and those that did not."""

    samples: dict[str, list[float]] = field(default_factory=dict)
    failures: list[Failure] = field(default_factory=list)


@dataclass(frozen=True)
class Row:
    name: str
    count: int
    median_ms: float | None
    p95_ms: float | None
    max_ms: float | None
    target_ms: int | None
    met: bool | None  # None: no target


@dataclass(frozen=True)
class Summary:
    passed: bool
    reasons: list[str]
    rows: list[Row]

    def to_json(self, facts: Mapping[str, Any]) -> str:
        return json.dumps({"facts": dict(facts), **asdict(self)}, indent=2, default=str)


def _rank(samples: Sequence[float], percent: int) -> float:
    if not samples:
        raise ValueError("no samples")
    return sorted(samples)[(percent * len(samples) + 99) // 100 - 1]


def p95(samples: Sequence[float]) -> float:
    """The smallest sample that at least 95 % of them do not exceed (nearest rank)."""
    return _rank(samples, 95)


def _row(name: str, samples: Sequence[float]) -> Row:
    target = TARGETS_MS.get(name)
    if not samples:
        return Row(name, 0, None, None, None, target, None if target is None else False)
    high = p95(samples)
    return Row(
        name=name,
        count=len(samples),
        median_ms=_rank(samples, 50),
        p95_ms=high,
        max_ms=max(samples),
        target_ms=target,
        met=None if target is None else high <= target,
    )


def summarize(run: Measurements, *, stock_matches: bool) -> Summary:
    """The verdict: every target measured and met, not one failed request, and a stock ledger that adds up.
    A refused request (409, 429) fails the run as a server error does: refusals are quick, so counting them
    as samples would make a broken run look fast."""
    names = [*TARGETS_MS, *sorted(set(run.samples) - set(TARGETS_MS))]
    rows = [_row(name, run.samples.get(name, [])) for name in names]
    reasons = []
    for row in rows:
        if row.met is False:
            reasons.append(
                f"{row.name}: not measured"
                if row.p95_ms is None
                else f"{row.name}: p95 {row.p95_ms:.0f} ms is above {row.target_ms} ms"
            )
    for (name, what), count in Counter((failure.name, failure.what) for failure in run.failures).items():
        reasons.append(f"{name}: {what} ({count} {'time' if count == 1 else 'times'})")
    if not stock_matches:
        reasons.append("kopi-verify-stock found a balance that disagrees with its movements")
    return Summary(passed=not reasons, reasons=reasons, rows=rows)


def _ms(value: float | None) -> str:
    return "-" if value is None else f"{value:.0f}"


def render_markdown(summary: Summary, facts: Mapping[str, Any]) -> str:
    lines = ["# Laporan uji beban", ""]
    if summary.passed:
        lines += ["**Lulus.** Semua sasaran tercapai, tidak ada permintaan gagal, dan stok cocok.", ""]
    else:
        lines += ["**Tidak lulus:**", "", *(f"- {reason}" for reason in summary.reasons), ""]
    lines += [
        "| Permintaan | Jumlah | Median (ms) | p95 (ms) | Maks (ms) | Sasaran p95 (ms) | Tercapai |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for row in summary.rows:
        met = "-" if row.met is None else "ya" if row.met else "tidak"
        lines.append(
            f"| {row.name} | {row.count} | {_ms(row.median_ms)} | {_ms(row.p95_ms)} | {_ms(row.max_ms)} "
            f"| {'-' if row.target_ms is None else row.target_ms} | {met} |"
        )
    if facts:
        lines += [
            "",
            "| Fakta | Nilai |",
            "|---|---|",
            *(f"| {key} | {value} |" for key, value in facts.items()),
        ]
    return "\n".join(lines) + "\n"
