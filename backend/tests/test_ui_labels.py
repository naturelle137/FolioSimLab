"""Every ledger type, field, decision kind and reason the backend emits has a UI label (#210)."""

import json
import re
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.core.events import EVENT_TYPES, LedgerEvent
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.decisions import explain

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "backend" / "src" / "foliosimlab"
BASE = {f.name for f in fields(LedgerEvent)}
EVENT_FIELDS = {f.name for c in EVENT_TYPES.values() for f in fields(c)} - BASE
# Dividends are booked under their own decision kind.
ACTION_KINDS = {k.value for k in CorporateActionKind} - {"dividend"}


def reasons() -> set[str]:
    engine = (SOURCES / "sim" / "engine.py").read_text(encoding="utf-8")
    found = set(re.findall(r'reject\("([a-z_]+)"', engine))
    found |= set(re.findall(r'return "(guardrail_[a-z_]+)"', engine))
    found |= set(re.findall(r'return None, "([a-z_]+)"', engine))
    found |= set(re.findall(r'"(price_stale|price_missing)"', engine))
    found |= set(re.findall(r'"rejected", "([a-z_]+)"', engine))
    known = {
        "late_split_position_changed",
        "spin_off_data_incomplete",
        "guardrail_max_stock_weight",
    }
    assert known | {"instrument_type_not_modelled"} <= found
    return found


def catalogue(lang: str) -> dict[str, Any]:
    path = ROOT / "frontend" / "src" / "locales" / f"{lang}.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


@pytest.mark.parametrize("lang", ["de", "en"])
def test_portfolio_page_labels_everything_the_backend_emits(lang: str) -> None:
    ui = catalogue(lang)
    page = ui["portfolio"]
    assert not set(EVENT_TYPES) - set(page["events"])
    assert not EVENT_FIELDS - set(page["fields"])
    assert not ACTION_KINDS - set(page["kinds"])
    assert not ACTION_KINDS - set(ui["comparison"]["kinds"])
    assert not reasons() - set(page["reasons"])


@pytest.mark.parametrize("lang", ["de", "en"])
def test_explanation_labels_everything_the_backend_emits(lang: str) -> None:
    # "currency" and "kind" are not turned into facts (see build_fact_sheet).
    assert not EVENT_FIELDS - {"currency", "kind"} - set(explain._tbl("LABELS", lang))
    assert not set(EVENT_TYPES) - set(explain._tbl("EVENTS", lang))
    assert not ACTION_KINDS - set(explain._tbl("KINDS", lang))
    assert not reasons() - set(explain._tbl("REASONS", lang))
