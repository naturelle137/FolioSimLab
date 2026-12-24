"""Application service over the ledger: ``record(events)`` and ``state(portfolio, as_of)``.

Events are appended to the immutable ``ledger_event`` table; the derived tables
(cash, lots, realised) are updated in the same transaction and can be rebuilt
from the events with ``rebuild()``.
"""

import json
from collections.abc import Callable
from dataclasses import MISSING, fields, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, Engine, text

from foliosimlab.core.events import EVENT_TYPES, SOURCE_SIM, LedgerEvent, Reversal, effective
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType, Portfolio
from foliosimlab.core.ledger import LedgerError, LedgerState, Lot, RealisedLot
from foliosimlab.core.money import Money

_BASE = {
    "portfolio_id", "event_time", "sequence", "causation_id", "decision_id", "data_ref", "source"
}  # fmt: skip
_LATE_FIELDS = {"acquired_before", "per_unit", "vorab_year"}  # set on late bookings only
_DERIVED = ("ledger_cash", "ledger_lot", "ledger_realised")


def _ts(dt: datetime) -> str:
    """Fixed-width UTC text, lexicographically sortable."""
    if dt.tzinfo is None:
        raise LedgerError("datetime must be timezone-aware")
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def _cents(v: Decimal) -> int:
    return int(v.scaleb(2))


def _money(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2)


def encode_event(e: LedgerEvent) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields(e):
        if f.name in _BASE:
            continue
        v = getattr(e, f.name)
        if v is None and f.name in _LATE_FIELDS:
            continue  # only events booked late carry these
        if f.name == "lots":
            v = [[lot, str(amount)] for lot, amount in v]
        if isinstance(v, date) and not isinstance(v, datetime):
            v = v.isoformat()
        out[f.name] = (
            {"amount": str(v.amount), "currency": v.currency}
            if isinstance(v, Money)
            else (str(v) if isinstance(v, Decimal) else v)
        )
    if e.source != SOURCE_SIM:
        out["source"] = e.source  # estimates carry nothing: older rows stay as they are
    return out


def decode_event(row: Any) -> LedgerEvent:
    cls = EVENT_TYPES[row.type]
    payload = json.loads(row.payload)
    kwargs: dict[str, Any] = {}
    for f in fields(cls):
        if f.name in _BASE:
            continue
        if f.name not in payload and f.default is not MISSING:
            continue  # written before the field existed, or not booked late
        v = payload[f.name]
        if f.name == "lots":
            v = tuple((lot, Decimal(amount)) for lot, amount in v)
        if v is not None and f.type == date | None:
            v = date.fromisoformat(v)
        if f.type is Money:
            v = Money(Decimal(v["amount"]), v["currency"])
        elif v is not None and f.type in (Decimal, Decimal | None):
            v = Decimal(v)
        kwargs[f.name] = v
    return cls(
        source=payload.get("source", SOURCE_SIM),
        portfolio_id=row.portfolio_id,
        event_time=datetime.fromisoformat(row.event_time),
        sequence=row.sequence,
        causation_id=row.causation_id,
        decision_id=row.decision_id,
        data_ref=row.data_ref,
        **kwargs,
    )


class LedgerService:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # -- master data ---------------------------------------------------------
    def create_portfolio(self, p: Portfolio) -> None:
        with self.engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO portfolio (id, name, base_currency, created_at, start_date, "
                    "strategy_ref, allow_negative_cash) "
                    "VALUES (:id,:name,:cur,:created,:start,:strat,:neg)"
                ),
                {
                    "id": p.id, "name": p.name, "cur": p.base_currency,
                    "created": _ts(p.created_at), "start": p.start_date.isoformat(),
                    "strat": p.strategy_ref, "neg": int(p.allow_negative_cash),
                },
            )  # fmt: skip

    def get_portfolio(self, portfolio_id: str) -> Portfolio:
        with self.engine.connect() as c:
            return self._portfolio(c, portfolio_id)

    def add_instrument(self, i: Instrument) -> None:
        with self.engine.begin() as c:
            c.execute(
                text("INSERT INTO instrument VALUES (:id,:isin,:ticker,:type,:cur,:ft,:dc)"),
                {
                    "id": i.id, "isin": i.isin, "ticker": i.ticker, "type": i.type.value,
                    "cur": i.currency, "ft": i.fund_type.value if i.fund_type else None,
                    "dc": i.dividend_country,
                },
            )  # fmt: skip

    def get_instrument(self, instrument_id: str) -> Instrument:
        with self.engine.connect() as c:
            r = c.execute(
                text("SELECT * FROM instrument WHERE id=:i"), {"i": instrument_id}
            ).one_or_none()
        if r is None:
            raise LedgerError(f"unknown instrument {instrument_id}")
        return Instrument(
            r.id, InstrumentType(r.type), r.currency, r.isin, r.ticker,
            FundType(r.fund_type) if r.fund_type else None, r.dividend_country,
        )  # fmt: skip

    # -- ledger --------------------------------------------------------------
    def record(
        self,
        events: list[LedgerEvent],
        within: Callable[[Connection], None] | None = None,
    ) -> list[LedgerEvent]:
        """Validate and append ``events`` (one portfolio) atomically; returns them sequenced.

        Any invariant violation raises ``LedgerError`` and nothing is stored.
        ``within`` runs in the same transaction after the events (the simulation
        writes decisions and snapshots there, so a day is stored all or nothing).
        """
        if not events:
            if within is not None:
                with self.engine.begin() as c:
                    within(c)
            return []
        pid = events[0].portfolio_id
        if any(e.portfolio_id != pid for e in events):
            raise LedgerError("record() takes events of a single portfolio")
        with self.engine.begin() as c:
            portfolio = self._portfolio(c, pid)
            state = self._load_derived(c, portfolio)
            known = {r[0] for r in c.execute(text("SELECT id FROM instrument"))}
            out: list[LedgerEvent] = []
            for e in events:
                inst = getattr(e, "instrument_id", None)
                if inst is not None and inst not in known:
                    raise LedgerError(f"unknown instrument {inst}")
            if self._needs_replay(events, state):
                # A booking on a past day or a reversal changes what came after it: validate
                # and derive by replaying every event in time order (#360).
                booked = self._booked(c, pid)
                seq = state.last_sequence
                for e in events:
                    seq += 1
                    e = replace(e, sequence=seq)
                    self._check_reversal(e, booked + out)
                    out.append(e)
                state = LedgerState.replay(pid, [*booked, *out], portfolio.allow_negative_cash)
                for e in out:
                    self._insert(c, e)
            else:
                for e in events:
                    e = replace(e, sequence=state.last_sequence + 1)
                    state.apply(e)
                    out.append(e)
                    self._insert(c, e)
            self._write_derived(c, state)
            if within is not None:
                within(c)
        return out

    @staticmethod
    def _needs_replay(events: list[LedgerEvent], state: LedgerState) -> bool:
        last = state.last_event_time
        return any(
            isinstance(e, Reversal) or (last is not None and e.event_time < last) for e in events
        )

    @staticmethod
    def _booked(c: Connection, pid: str) -> list[LedgerEvent]:
        rows = c.execute(
            text("SELECT * FROM ledger_event WHERE portfolio_id=:p ORDER BY sequence"), {"p": pid}
        )
        return [decode_event(r) for r in rows]

    @staticmethod
    def _check_reversal(e: LedgerEvent, before: list[LedgerEvent]) -> None:
        if not isinstance(e, Reversal):
            return
        target = next((x for x in before if x.sequence == e.reverses), None)
        if target is None:
            raise LedgerError(f"nothing to reverse: no event {e.reverses}")
        if isinstance(target, Reversal):
            raise LedgerError("a reversal cannot be reversed; book the event again")
        if any(isinstance(x, Reversal) and x.reverses == e.reverses for x in before):
            raise LedgerError(f"event {e.reverses} is already reversed")
        if e.event_time != target.event_time:
            raise LedgerError("a reversal carries the time of the event it cancels")

    @staticmethod
    def _insert(c: Connection, e: LedgerEvent) -> None:
        c.execute(
            text("INSERT INTO ledger_event VALUES (:p,:seq,:t,:type,:cau,:dec,:ref,:payload)"),
            {
                "p": e.portfolio_id, "seq": e.sequence, "t": _ts(e.event_time),
                "type": type(e).__name__, "cau": e.causation_id, "dec": e.decision_id,
                "ref": e.data_ref, "payload": json.dumps(encode_event(e), sort_keys=True),
            },
        )  # fmt: skip

    def events(
        self, portfolio_id: str, as_of: datetime | None = None, *, raw: bool = False
    ) -> list[LedgerEvent]:
        """The events a replay applies: cancelled ones (``Reversal``) and the reversals left out,
        in time order. ``raw``: everything as booked, in sequence (the journal)."""
        out = self._events(portfolio_id, as_of)
        return out if raw else effective(out)

    def _events(self, portfolio_id: str, as_of: datetime | None = None) -> list[LedgerEvent]:
        sql = "SELECT * FROM ledger_event WHERE portfolio_id=:p"
        params: dict[str, Any] = {"p": portfolio_id}
        if as_of is not None:
            sql += " AND event_time <= :t"
            params["t"] = _ts(as_of)
        with self.engine.connect() as c:
            return [decode_event(r) for r in c.execute(text(sql + " ORDER BY sequence"), params)]

    def state(self, portfolio_id: str, as_of: datetime | None = None) -> LedgerState:
        """State after all events with ``event_time <= as_of`` (latest if ``None``).

        The latest state is read from the incrementally maintained derived
        tables; historical states are replayed from the events.
        """
        with self.engine.connect() as c:
            portfolio = self._portfolio(c, portfolio_id)
            if as_of is None:
                return self._load_derived(c, portfolio)
        return LedgerState.replay(
            portfolio_id, self.events(portfolio_id, as_of, raw=True), portfolio.allow_negative_cash
        )

    def rebuild(self, portfolio_id: str) -> LedgerState:
        """Drop and recompute the derived tables by replaying all events."""
        with self.engine.begin() as c:
            portfolio = self._portfolio(c, portfolio_id)
            rows = c.execute(
                text("SELECT * FROM ledger_event WHERE portfolio_id=:p ORDER BY sequence"),
                {"p": portfolio_id},
            )
            state = LedgerState.replay(
                portfolio_id, [decode_event(r) for r in rows], portfolio.allow_negative_cash
            )
            self._write_derived(c, state)
        return state

    # -- internals -----------------------------------------------------------
    @staticmethod
    def _portfolio(c: Connection, portfolio_id: str) -> Portfolio:
        r = c.execute(
            text("SELECT * FROM portfolio WHERE id=:i"), {"i": portfolio_id}
        ).one_or_none()
        if r is None:
            raise LedgerError(f"unknown portfolio {portfolio_id}")
        return Portfolio(
            r.id, r.name, datetime.fromisoformat(r.created_at), date.fromisoformat(r.start_date),
            r.base_currency, r.strategy_ref, bool(r.allow_negative_cash),
        )  # fmt: skip

    @staticmethod
    def _load_derived(c: Connection, p: Portfolio) -> LedgerState:
        a = {"p": p.id}
        head = c.execute(
            text("SELECT max(sequence), max(event_time) FROM ledger_event WHERE portfolio_id=:p"), a
        ).one()
        return LedgerState(
            p.id,
            p.allow_negative_cash,
            head[0] or 0,
            datetime.fromisoformat(head[1]) if head[1] else None,
            {r.currency: _money(r.cents) for r in c.execute(
                text("SELECT * FROM ledger_cash WHERE portfolio_id=:p"), a)},
            [Lot(r.lot_id, r.instrument_id, datetime.fromisoformat(r.acquired_at),
                 Decimal(r.quantity), _money(r.cost_cents), r.currency)
             for r in c.execute(
                text("SELECT * FROM ledger_lot WHERE portfolio_id=:p ORDER BY lot_id"), a)],
            [RealisedLot(r.sell_sequence, r.lot_id, r.instrument_id,
                         datetime.fromisoformat(r.sold_at), Decimal(r.quantity),
                         _money(r.cost_cents), _money(r.proceeds_cents), r.currency)
             for r in c.execute(
                text("SELECT * FROM ledger_realised WHERE portfolio_id=:p "
                     "ORDER BY sell_sequence, rowid"), a)],  # FIFO order as written
        )  # fmt: skip

    @staticmethod
    def _write_derived(c: Connection, s: LedgerState) -> None:
        a = {"p": s.portfolio_id}
        for t in _DERIVED:
            c.execute(text(f"DELETE FROM {t} WHERE portfolio_id=:p"), a)
        for cur, v in s.cash.items():
            c.execute(
                text("INSERT INTO ledger_cash VALUES (:p,:c,:v)"), {**a, "c": cur, "v": _cents(v)}
            )
        for x in s.lots:
            c.execute(
                text("INSERT INTO ledger_lot VALUES (:p,:id,:i,:t,:q,:c,:cur)"),
                {**a, "id": x.lot_id, "i": x.instrument_id, "t": _ts(x.acquired_at),
                 "q": str(x.quantity), "c": _cents(x.cost), "cur": x.currency},
            )  # fmt: skip
        for r in s.realised:
            c.execute(
                text("INSERT INTO ledger_realised VALUES (:p,:s,:l,:i,:t,:q,:c,:pr,:cur)"),
                {**a, "s": r.sell_sequence, "l": r.lot_id, "i": r.instrument_id,
                 "t": _ts(r.sold_at), "q": str(r.quantity), "c": _cents(r.cost),
                 "pr": _cents(r.proceeds), "cur": r.currency},
            )  # fmt: skip
