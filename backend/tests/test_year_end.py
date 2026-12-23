"""Synthetic, hand-computed examples for the year-end proposal."""

from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest

from foliosimlab.core.events import Buy
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.strategy.year_end import propose
from foliosimlab.tax.engine import TaxEngine, TaxNotModelled
from foliosimlab.tax.fees import FeeProfile

DAY = date(2026, 11, 16)


def engine(kind: InstrumentType = InstrumentType.STOCK, fund: FundType | None = None) -> TaxEngine:
    tax = TaxEngine("p", {"A": Instrument("A", kind, "EUR", fund_type=fund)})
    tax.process(
        Buy(
            portfolio_id="p",
            sequence=1,
            event_time=datetime(2026, 1, 2, tzinfo=UTC),
            instrument_id="A",
            quantity=D("10"),
            price=D("100"),
            currency="EUR",
        )
    )
    tax.process(
        Buy(
            portfolio_id="p",
            sequence=2,
            event_time=datetime(2026, 2, 2, tzinfo=UTC),
            instrument_id="A",
            quantity=D("10"),
            price=D("120"),
            currency="EUR",
        )
    )
    return tax


def test_fifo_fee_and_allowance_golden() -> None:
    tax = engine()
    sales = propose(tax, DAY, {"A": D("150")}, FeeProfile("test", flat=D("1")), D("500"))
    assert len(sales) == 1
    sale = sales[0]
    # First lot: 10 * (150-100) = 500; selling fee 1 => gain 499.
    # A tiny part of the second lot uses the last euro of the 500 EUR allowance.
    assert sale.lots[0] == (1, D("10"))
    assert sale.lots[1][0] == 2
    assert sale.gain == D("500.00")
    assert sale.allowance_used == D("500.00")
    assert (sale.sell_fee, sale.buy_fee) == (D("1.00"), D("1.00"))
    # 500 * 25 % = 125, Soli 5.5 % = 6.88, no church tax.
    assert sale.later_tax_saved == D("131.88")
    assert tax._state.positions()["A"] == D("20")
    assert tax.summary_for(2026).allowance_used == D("0")


def test_equity_fund_partial_exemption_golden() -> None:
    tax = engine(InstrumentType.ETF, FundType.EQUITY)
    sales = propose(tax, DAY, {"A": D("150")}, FeeProfile("free"), D("0"))
    # Gross gain 800, 30 % exempt: taxable gain and allowance used are 560.
    assert sales[0].gain == D("800.00")
    assert sales[0].taxable_gain == D("560.0000")
    assert sales[0].allowance_used == D("560.0000")
    assert sales[0].later_tax_saved == D("147.70")


def test_unknown_fund_and_invalid_allowance_are_not_guessed() -> None:
    tax = engine(InstrumentType.ETF)
    with pytest.raises(TaxNotModelled):
        propose(tax, DAY, {"A": D("150")}, FeeProfile("free"), D("0"))
    with pytest.raises(ValueError):
        propose(tax, DAY, {"A": D("150")}, FeeProfile("free"), D("-1"))


@pytest.mark.parametrize("action", ["accepted", "dismissed"])
def test_persistent_proposal_and_response_leave_ledger_untouched(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    from pathlib import Path

    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from foliosimlab.api import portfolios
    from foliosimlab.app import notifications, year_end
    from foliosimlab.app.ledger_service import LedgerService
    from foliosimlab.app.server import create_app
    from foliosimlab.core.events import TransferIn
    from foliosimlab.core.money import Money
    from foliosimlab.data.instruments import Instrument as DataInstrument
    from foliosimlab.data.instruments import InstrumentMaster
    from foliosimlab.data.ports import Bar
    from foliosimlab.data.ports import InstrumentType as DataType
    from foliosimlab.data.store import MarketStore
    from foliosimlab.sim.config import OpeningPosition, SimConfig
    from foliosimlab.sim.engine import Simulator

    assert isinstance(tmp_path, Path)
    app = create_app(tmp_path)
    db = app.state.engine
    ledger, store = LedgerService(db), MarketStore(tmp_path)
    ledger.add_instrument(Instrument("A", InstrumentType.STOCK, "EUR"))
    InstrumentMaster(db).upsert(DataInstrument("A", "Alpha AG", "EUR", DataType.EQUITY))
    store.write_bars(
        [Bar("A", DAY, D("150"), None, None, "test", "test:A")],
        datetime(2026, 11, 16, 18, tzinfo=UTC),
    )
    cfg = SimConfig(
        ("A",), DAY, D("0"), opening_positions=(OpeningPosition("A", D("10"), D("100"), None),)
    )
    sim = Simulator(ledger, store, db)
    sim.create("p", "Test", cfg, datetime(2026, 11, 16, tzinfo=UTC))
    ledger.record(
        [
            TransferIn(
                portfolio_id="p",
                event_time=datetime(2026, 11, 16, tzinfo=UTC),
                instrument_id="A",
                quantity=D("10"),
                cost=Money(D("1000"), "EUR"),
                value=Money(D("1500"), "EUR"),
                price=D("150"),
            )
        ]
    )
    with db.begin() as c:
        c.execute(
            text("UPDATE sim_portfolio SET last_day=:day WHERE portfolio_id='p'"),
            {"day": DAY.isoformat()},
        )
    before = ledger.events("p")
    assert year_end.generate(db, tmp_path, "p", DAY)["status"] == "needs_allowance"

    monkeypatch.setattr(portfolios, "_today", lambda: DAY)
    sent: list[str] = []

    def transport(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        import json

        sent.append(json.loads(body)["text"])
        return 200, b"{}"

    notifications.save_token(tmp_path, "123456789:ABCdefGhIJKlmNoPQRsTUVwxyz0123456789")
    notifications.save_settings(
        db, notifications.NotificationSettings(True, "42", ["new_decision"])
    )
    app.state.scheduler.notify_transport = transport
    client = TestClient(app)
    assert client.get("/api/portfolios/p/year-end").json()["status"] == "needs_allowance"
    result = client.post("/api/portfolios/p/year-end/allowance", json={"amount": "0"}).json()
    assert result["status"] == "open"
    proposal = result["proposal"]
    assert proposal["payload"]["sales"][0]["lots"][0]["estimated"]
    assert proposal["payload"]["sales"][0]["gain"] == "499.00"
    assert year_end.generate(db, tmp_path, "p", DAY)["proposal"]["id"] == proposal["id"]
    assert len(sent) == 1
    assert all(s in sent[0] for s in ("Alpha AG", "499,00", "Nichts tun", "keine Anlageberatung"))
    result = client.post(
        f"/api/portfolios/p/year-end/{proposal['id']}/response",
        json={"action": action, "reason": "Not this year"},
    ).json()
    assert result["status"] == action
    assert result["response"]["payload"]["reason"] == "Not this year"
    assert year_end.generate(db, tmp_path, "p", DAY)["status"] == action
    assert ledger.events("p") == before
    with pytest.raises(ValueError):
        year_end.resolve(db, "p", proposal["id"], "accepted", "again", DAY)
