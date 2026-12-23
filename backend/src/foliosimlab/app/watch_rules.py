"""Watch rules for real depots (#378): each rule on/off, with its threshold if it has one.

Stored as one JSON setting (``watch_rules``). A rule that was never saved uses its default, so a
new rule added later is on with its default threshold. Thresholds are fractions (``0.20`` =
20 %) as ``Decimal`` strings, never floats.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text

SETTING = "watch_rules"


@dataclass(frozen=True)
class RuleSpec:
    default_enabled: bool = True
    default_threshold: Decimal | None = None  # ``None``: the rule has no threshold
    minimum: Decimal = Decimal("0.05")
    maximum: Decimal = Decimal("0.95")


RULES: dict[str, RuleSpec] = {
    "year_end": RuleSpec(),
    "concentration": RuleSpec(default_threshold=Decimal("0.20")),
    "crisis": RuleSpec(default_threshold=Decimal("0.20")),
    "opportunity": RuleSpec(default_threshold=Decimal("0.15")),
}


def _stored(engine: Engine) -> dict[str, Any]:
    with engine.connect() as c:
        raw = c.execute(text("SELECT value FROM setting WHERE key=:k"), {"k": SETTING}).scalar()
    return json.loads(raw) if raw else {}


def get_rules(engine: Engine) -> dict[str, dict[str, Any]]:
    stored = _stored(engine)
    out: dict[str, dict[str, Any]] = {}
    for name, spec in RULES.items():
        item = stored.get(name, {})
        entry: dict[str, Any] = {"enabled": bool(item.get("enabled", spec.default_enabled))}
        if spec.default_threshold is not None:
            entry["threshold"] = str(Decimal(item.get("threshold", spec.default_threshold)))
        out[name] = entry
    return out


def enabled(engine: Engine, name: str) -> bool:
    return bool(get_rules(engine)[name]["enabled"])


def threshold(engine: Engine, name: str) -> Decimal:
    value = get_rules(engine)[name].get("threshold")
    if value is None:
        raise KeyError(name)
    return Decimal(value)


def save_rules(engine: Engine, values: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Validate and store ``values`` (a partial update); ``ValueError`` carries a message key."""
    merged = get_rules(engine)
    for name, item in values.items():
        spec = RULES.get(name)
        if spec is None:
            raise ValueError("watch_rules.unknown_rule")
        entry = merged[name]
        if "enabled" in item:
            if not isinstance(item["enabled"], bool):
                raise ValueError("watch_rules.invalid")
            entry["enabled"] = item["enabled"]
        if "threshold" in item and item["threshold"] is not None:
            if spec.default_threshold is None:
                raise ValueError("watch_rules.no_threshold")
            try:
                value = Decimal(str(item["threshold"]))
            except ArithmeticError:
                raise ValueError("watch_rules.invalid_threshold") from None
            if (
                not value.is_finite()
                or not spec.minimum <= value <= spec.maximum
                or value != value.quantize(Decimal("0.0001"))
            ):
                raise ValueError("watch_rules.invalid_threshold")
            entry["threshold"] = str(value)
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key,value) VALUES (:k,:v) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            ),
            {"k": SETTING, "v": json.dumps(merged, sort_keys=True)},
        )
    return merged
