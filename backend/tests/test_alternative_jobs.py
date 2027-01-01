# ruff: noqa: F811  (pytest fixtures imported from another test module)
"""#432: alternatives started together are simulated independently of each other.

Synthetic depot: 100 fund units and 10 stock units. The closes of each day reach the app before
that day's run, as with a daily update. The fund closes at 30.00, on 8 March at 35.00, so the
depot ends at 100 * 35.00 + 10 * 20.00 = 3700.00 and "keep the depot" must show the same.
"""

import threading
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from foliosimlab.app import shadows
from foliosimlab.app.server import create_app
from foliosimlab.sim.engine import Simulator
from test_opening import START, App
from test_shadow_identical_cashflows import WORLD, alternatives
from test_shadow_price_basis import DAYS, app, depot, feed, values  # noqa: F401


def keep_runs_while_switch_is_under_way(monkeypatch: pytest.MonkeyPatch, app: App) -> None:
    """ "switch" stops on its first day, "keep" runs completely, then "switch" goes on."""
    current = threading.local()
    switch_started, keep_done = threading.Event(), threading.Event()
    advance: Callable[..., Any] = Simulator.advance
    clock: Callable[..., Any] = Simulator._clock
    reader = Simulator(app.ledger, app.store, app.app.state.engine)

    def advancing(self: Simulator, pid: str, *args: Any, **kwargs: Any) -> Any:
        found = reader.shadow_source(pid)
        current.kind = "" if found is None else found[1].partition(":")[0]
        try:
            return advance(self, pid, *args, **kwargs)
        finally:
            if current.kind == "keep":
                keep_done.set()

    def clocking(self: Simulator, *args: Any, **kwargs: Any) -> Any:
        kind = getattr(current, "kind", "")
        if kind == "keep":
            assert switch_started.wait(30), "the switch job never started"
        elif kind == "switch":
            switch_started.set()
            assert keep_done.wait(30), "the keep job never finished"
        return clock(self, *args, **kwargs)

    monkeypatch.setattr(Simulator, "advance", advancing)
    monkeypatch.setattr(Simulator, "_clock", clocking)


def test_keep_equals_the_depot_when_started_together_with_switch(
    app: App,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for day in [START, *DAYS]:
        price = "35" if day == DAYS[-1] else "30"
        app.bars("FND", {day: price})
        app.bars("STK", {day: "20"})
        app.bars(WORLD, {day: "50"})
        if day == START:
            pid = depot(app)
        else:
            app.run(pid)
    assert values(app, pid)[DAYS[-1].isoformat()] == "3700.00"
    keep_runs_while_switch_is_under_way(monkeypatch, app)
    ids = alternatives(app, pid, "keep", "switch")
    assert values(app, ids["keep"]) == values(app, pid)


def snapshot(app: App, pid: str, day: date, cents: int | None = None) -> None:
    """Store a wrong value of one day, as a run before #432 could."""
    with app.app.state.engine.begin() as c:
        c.execute(
            text("UPDATE valuation_snapshot SET total_cents=:v WHERE portfolio_id=:p AND day=:d"),
            {"v": cents, "p": pid, "d": day.isoformat()},
        )


def test_alternatives_stored_before_are_simulated_again_once(app: App, tmp_path: Path) -> None:  # noqa: F811
    feed(app, DAYS)
    pid = depot(app)
    sid = alternatives(app, pid, "keep")["keep"]
    right = values(app, sid)
    snapshot(app, sid, DAYS[-1], 1)
    with app.app.state.engine.begin() as c:  # the state of an installation before the update
        c.execute(text("DELETE FROM setting WHERE key=:k"), {"k": shadows.REBUILT})

    create_app(tmp_path)  # the first start of the fixed version
    assert values(app, sid) == {}
    reader = Simulator(app.ledger, app.store, app.app.state.engine)
    reader.advance(sid)  # what the daily run does
    assert values(app, sid) == right

    snapshot(app, sid, DAYS[-1], 1)
    create_app(tmp_path)  # later starts leave the runs alone
    assert values(app, sid)[DAYS[-1].isoformat()] == "0.01"
