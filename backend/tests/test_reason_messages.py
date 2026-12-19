"""Every reason, rationale and decision kind the engine can record has a message (#213).

The values are read from the source, so a new one fails here until the UI and the
explanation template can name it.
"""

import json
import re
from pathlib import Path

from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.decisions import explain

ROOT = Path(__file__).parents[2]
SRC = ROOT / "backend/src/foliosimlab"
ENGINE = (SRC / "sim/engine.py").read_text(encoding="utf-8")
STRATEGIES = "".join(p.read_text(encoding="utf-8") for p in (SRC / "strategy").glob("*.py"))


def reason_codes() -> set[str]:
    patterns = (
        r'reject\("(\w+)"\)',
        r'"rejected",\s+"(\w+)"',
        r'"((?:guardrail|price|crisis|withdrawal)_\w+)"',
        r'"(currency_not_modelled)"',
        r'"reason_key": "(\w+)"',
    )
    found = {m for p in patterns for m in re.findall(p, ENGINE + STRATEGIES)}
    # names that match the patterns but are not reason codes
    return found - {
        "withdrawal_base",
        "withdrawal_sale",
        "price_status",
        "price_date",
        "crisis_rebalance",
    }


def rationales() -> set[str]:
    return set(re.findall(r'rationale=f?"([^"{]+)', ENGINE + STRATEGIES)) - {""}


def test_reason_codes_have_messages() -> None:
    codes = reason_codes()
    assert {"insufficient_cash", "amount_too_small", "guardrail_max_stock_weight"} <= codes
    for lang in ("de", "en"):
        ui = json.loads((ROOT / f"frontend/src/locales/{lang}.json").read_text(encoding="utf-8"))
        assert codes - ui["portfolio"]["reasons"].keys() == set(), lang
        assert codes - explain._tbl("REASONS", lang).keys() == set(), lang


def test_order_rationales_are_mapped_by_the_ui() -> None:
    ui = (ROOT / "frontend/src/decisionReason.ts").read_text(encoding="utf-8")
    texts = rationales()
    assert "cashflow rebalancing" in texts
    for text in texts:
        if text.startswith(("crisis.", "withdrawal.")):
            continue
        if text == "target weight ":
            assert "target weight " in ui
        else:
            assert f"'{text}':" in ui, text


def test_strategy_rationale_keys_have_messages() -> None:
    keys = set(re.findall(r'"(strategy\.\w+\.\w+)"', STRATEGIES))
    assert {"strategy.hold.no_price", "strategy.hybrid.switch"} <= keys
    for lang in ("de", "en"):
        ui = json.loads((ROOT / f"frontend/src/locales/{lang}.json").read_text(encoding="utf-8"))
        for key in keys:
            node = ui
            for part in key.split("."):
                node = node.get(part, {})
            assert isinstance(node, str), (lang, key)


def test_decision_kinds_have_labels() -> None:
    kinds = set(explain.KINDS) | {a.value for a in CorporateActionKind} - {"dividend", "split"}
    for lang in ("de", "en"):
        ui = json.loads((ROOT / f"frontend/src/locales/{lang}.json").read_text(encoding="utf-8"))
        assert kinds - ui["portfolio"]["kinds"].keys() == set(), lang
