"""Opening-position decisions can be explained by an LLM (#345)."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.decisions.explain import explain, template_sentences
from foliosimlab.decisions.records import list_decisions
from test_explain import MODEL
from test_opening import App, position


class EchoProvider:
    """Echoes the fact sheet of the prompt as one sentence per fact."""

    def __init__(self) -> None:
        self.prompt = ""

    def available(self) -> bool:
        return True

    def models(self) -> list[str]:
        return [MODEL]

    def generate(self, prompt: str, schema: Any = None, **_: Any) -> Any:
        from foliosimlab.llm.port import LlmResult

        self.prompt = prompt
        rows = [ln.split(" | ") for ln in prompt.split("\n\n", 1)[1].splitlines()]
        sentences = [{"text": f"{r[1]}: {r[2]}.", "facts": [r[0]]} for r in rows]
        return LlmResult("", {"sentences": sentences})


@pytest.mark.parametrize("tradable", [True, False])
def test_opening_decision_is_explained_by_the_llm(tmp_path: Path, tradable: bool) -> None:
    app = App(tmp_path)
    app.instrument("AAA", "DE000SYNTH01")
    app.bars("AAA", {date(2021, 3, d): "30" for d in (1, 2, 3)})
    pid = app.create(opening_positions=[position(avg_cost="10.5", tradable=tradable)])
    app.run(pid)
    ds = list_decisions(app.app.state.engine, pid)
    seq = next(i for i, d in enumerate(ds, 1) if d.kind == "opening")
    prov = EchoProvider()
    out = explain(
        app.app.state.engine, ds[seq - 1], seq, app.ledger.events(pid),
        provider=prov, model=MODEL,
    )  # fmt: skip
    assert out.fallback_reason is None, out.violations
    assert out.source == f"llm:{MODEL}"
    ids = {f.id for f in out.facts}
    assert {"payload.instrument_id", "payload.quantity", "payload.cost", "payload.value"} <= ids
    # neither the journal position nor a ledger sequence number is offered to the model
    assert "effect." not in prov.prompt and "payload." not in prov.prompt
    rows = prov.prompt.split("\n\n", 1)[1].splitlines()
    assert all(ln.split(" | ")[0].startswith("f") for ln in rows)
    assert template_sentences(ds[seq - 1], out.facts)
    cited = {i for s in out.sentences for i in s.facts}
    assert "payload.instrument_id" in cited  # aliases are resolved to fact ids
