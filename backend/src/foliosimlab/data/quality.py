"""Quality checks on incoming bars. Findings are flagged, never silently fixed."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from foliosimlab.data.ports import Bar

EXTREME_JUMP = Decimal("0.5")  # |close / previous close - 1| above this is flagged


@dataclass(frozen=True)
class QualityIssue:
    key: str  # i18n key: data.quality.<kind>
    instrument_id: str
    day: str  # ISO date
    detail: str = ""


def check_bars(bars: Sequence[Bar], extreme_jump: Decimal = EXTREME_JUMP) -> list[QualityIssue]:
    """Flag non-positive prices, duplicate dates and extreme day-over-day jumps.

    Jumps compare raw closes in date order, so unadjusted splits show up here
    by design; the flag asks for review, it does not reject the row.
    """
    issues: list[QualityIssue] = []
    seen: set[tuple[str, object]] = set()
    prev: Bar | None = None
    for bar in sorted(bars, key=lambda b: (b.instrument_id, b.day)):
        iso = bar.day.isoformat()
        if (bar.instrument_id, bar.day) in seen:
            issues.append(QualityIssue("data.quality.duplicate_date", bar.instrument_id, iso))
            continue
        seen.add((bar.instrument_id, bar.day))
        if bar.close <= 0:
            issues.append(QualityIssue("data.quality.non_positive_price", bar.instrument_id, iso))
        elif (
            prev is not None
            and prev.instrument_id == bar.instrument_id
            and prev.close > 0
            and abs(bar.close / prev.close - 1) > extreme_jump
        ):
            issues.append(
                QualityIssue(
                    "data.quality.extreme_jump",
                    bar.instrument_id,
                    iso,
                    f"{prev.close}->{bar.close}",
                )
            )
        prev = bar
    return issues


def usable_bars(bars: Sequence[Bar]) -> list[Bar]:
    """Bars that may be stored: positive close, first row per (instrument, date)."""
    out: dict[tuple[str, object], Bar] = {}
    for bar in bars:
        if bar.close > 0 and (bar.instrument_id, bar.day) not in out:
            out[(bar.instrument_id, bar.day)] = bar
    return sorted(out.values(), key=lambda b: (b.instrument_id, b.day))
