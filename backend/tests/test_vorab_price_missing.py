"""A fund without a year-end price stops the simulation and says why (#293).

Hand-computed (§ 18, § 20 Abs. 1 InvStG), no allowance left: 1,000 EUR less 1.00 fee buy 9.99
units of an equity ETF at 100 on 2023-11-01. Price 101 at the end of 2023, Basiszins 2.55 %:
Basisertrag 100 * 9.99 * 70 % * 2.55 % = 17.83, capped by the gain 9.99 * (101 - 100) = 9.99.
Bought in November: 2/12, hence 9.99 * 2 / 12 = 1.665 -> 1.67. 30 % partial exemption:
1.67 * 70 % = 1.17 taxable; KapESt 25 % = 0.29 and Soli 5.5 % of it = 0.02, together 0.31.
"""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.core.events import TaxPaid
from foliosimlab.data.ports import InstrumentType
from test_opening import App

END = date(2024, 2, 29)
NOVEMBER = date(2023, 11, 1)


def every_weekday() -> dict[date, str]:
    days = (NOVEMBER + timedelta(i) for i in range((END - NOVEMBER).days + 1))
    return {d: "50" for d in days if d.weekday() < 5}


def setup(path: Path, funds: tuple[str, ...] = ("E",), **config: Any) -> tuple[App, str]:
    app = App(path)
    app.instrument("S", "DE000SYNTH01")
    app.bars("S", every_weekday())
    for n, iid in enumerate(funds):
        app.instrument(iid, f"DE000SYNTH1{n}", InstrumentType.ETF)
        app.bars(iid, {NOVEMBER: "100", date(2023, 12, 1): "105", date(2024, 1, 15): "112"})
    weight = str(D(1) / len(funds))
    pid = app.create(
        instruments=[*funds, "S"],
        start_date=NOVEMBER.isoformat(),
        start_capital=str(1000 * len(funds)),
        strategy={"kind": "target_weights", "weights": dict.fromkeys(funds, weight)}
        if len(funds) > 1
        else {"kind": "passive", "instrument": funds[0]},
        **config,
    )
    return app, pid


@pytest.mark.parametrize("lang", ["de", "en"])
def test_job_and_run_history_name_fund_and_year(tmp_path: Path, lang: str) -> None:
    app, pid = setup(tmp_path)
    job = app.advance(pid, END)
    assert job["state"] == "failed"
    assert job["error"] == "sim.vorab_price_missing:E:2023"
    assert job["error_params"] == {"instrument_id": "E", "name": "Synthetic E", "year": "2023"}
    assert app.client.put("/api/settings/language", json={"language": lang}).status_code < 300
    scheduler = app.app.state.scheduler
    scheduler._update_data = lambda detail: None  # no provider calls in tests
    assert scheduler.run("manual") is not None
    [run] = app.client.get("/api/scheduler/runs").json()
    [item] = run["detail"]["portfolios"]
    assert run["status"] == "failed"
    assert item["message_key"] == "sim.vorab_price_missing"
    assert item["params"] == job["error_params"]
    for part in ("Synthetic E (E)", "2023", "27"):
        assert part in item["message"]
    assert item["message"].startswith("Die Simulation" if lang == "de" else "The simulation")


def test_run_continues_after_the_price_was_added(tmp_path: Path) -> None:
    app, pid = setup(tmp_path, freistellungsauftrag_share="0")
    assert app.advance(pid, END)["state"] == "failed"
    stopped = app.client.get(f"/api/portfolios/{pid}").json()["last_day"]
    assert stopped == "2023-12-29"
    before = app.ledger.events(pid)
    app.bars("E", {date(2023, 12, 29): "101"})
    job = app.advance(pid, END)
    assert (job["state"], job["last_day"], job["error"]) == ("done", "2024-02-29", None)
    after = app.ledger.events(pid)
    assert after[: len(before)] == before  # continued, nothing rewritten
    booked = [
        e.amount.amount
        for e in after
        if isinstance(e, TaxPaid) and str(e.causation_id).endswith("vorabpauschale:2023")
    ]
    assert sum(booked) == D("0.31")


def test_two_funds_are_named_one_after_the_other(tmp_path: Path) -> None:
    app, pid = setup(tmp_path, funds=("E", "F"))
    job = app.advance(pid, END)
    assert job["error"] == "sim.vorab_price_missing:E:2023"
    app.bars("E", {date(2023, 12, 29): "110"})
    job = app.advance(pid, END)
    assert job["error"] == "sim.vorab_price_missing:F:2023"
    assert job["error_params"]["name"] == "Synthetic F"
    app.bars("F", {date(2023, 12, 29): "110"})
    assert app.advance(pid, END)["state"] == "done"
