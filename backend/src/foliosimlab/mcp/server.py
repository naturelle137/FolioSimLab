"""MCP tools backed by the same services as the local REST API."""

from dataclasses import asdict
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from sqlalchemy import text

from foliosimlab.api import data, notifications, performance, portfolios
from foliosimlab.api import settings as settings_api
from foliosimlab.api.explain import explanation
from foliosimlab.app import tax_year
from foliosimlab.app.ledger_service import LedgerService, encode_event
from foliosimlab.core.instruments import simulatable
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.strategy.factory import KINDS


class SimulationMCP(FastMCP):
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        try:
            return await super().call_tool(name, arguments)
        except Exception as exc:
            return CallToolResult(
                content=[
                    TextContent(type="text", text=f"{exc} (simulation; not investment advice)")
                ],
                structuredContent={"disclaimer": True, "error": str(exc)},
                isError=True,
            )


def make_mcp(app: FastAPI) -> FastMCP:
    server = SimulationMCP("FolioSimLab", streamable_http_path="/")
    request = Request({"type": "http", "app": app, "headers": [], "method": "GET", "path": "/"})

    def result(value: Any) -> dict[str, Any]:
        return {"disclaimer": True, "data": jsonable_encoder(value)}

    @server.tool()
    def list_portfolios(archived: bool = False) -> dict[str, Any]:
        """Portfolios with ``kind`` ("real" depot or "simulation"); ``archived=true`` lists the
        archived ones instead of the active ones."""
        with app.state.engine.connect() as c:
            ids = c.execute(
                text(
                    "SELECT s.portfolio_id FROM sim_portfolio s "
                    "JOIN portfolio p ON p.id=s.portfolio_id "
                    "WHERE p.archived=:a AND p.id NOT IN (SELECT shadow_id FROM portfolio_shadow) "
                    "ORDER BY s.portfolio_id"
                ),
                {"a": int(archived)},
            ).all()
        return result([portfolios.get_portfolio(request, row[0]) for row in ids])

    @server.tool()
    def get_portfolio(portfolio_id: str) -> dict[str, Any]:
        return result(portfolios.get_portfolio(request, portfolio_id))

    @server.tool()
    def tax_year_report(portfolio_id: str, year: int) -> dict[str, Any]:
        """What the closed tax year of a real depot came to: realised gains and losses by pot,
        dividends, taxes withheld, foreign withholding, allowance, loss pots, Vorabpauschalen;
        each figure marked "broker" (entered) or "estimate". Not tax advice."""
        portfolios.get_portfolio(request, portfolio_id)
        report = tax_year.build(
            app.state.engine, MarketStore(app.state.data_dir), portfolio_id, year, date.today()
        )
        if report is None:
            raise ValueError("tax_year.not_available")
        return result(report.to_dict())

    @server.tool()
    def get_positions(portfolio_id: str) -> dict[str, Any]:
        return result(portfolios.get_portfolio(request, portfolio_id).positions)

    @server.tool()
    def get_transactions(portfolio_id: str) -> dict[str, Any]:
        portfolios.get_portfolio(request, portfolio_id)
        events = LedgerService(app.state.engine).events(portfolio_id)
        return result([{"type": type(e).__name__, **asdict(e), **encode_event(e)} for e in events])

    @server.tool()
    def get_performance(portfolio_id: str, risk_free: Decimal = Decimal(0)) -> dict[str, Any]:
        return result(performance.get_performance(request, portfolio_id, risk_free))

    @server.tool()
    def get_withdrawal_report(portfolio_id: str) -> dict[str, Any]:
        """Annual withdrawal report of a simulated portfolio (not investment advice).

        Per calendar year and in total: gross and net withdrawals, sales proceeds, realised
        gains, taxes (KapESt/Soli/KiSt, net of refunds) and fees of the sales that funded the
        plan, withdrawal rate (net / value at year start) and year-end value. Money is a string.
        """
        return result(performance.get_withdrawals(request, portfolio_id))

    @server.tool()
    def compare_portfolios(
        portfolio_ids: list[str], risk_free: Decimal = Decimal(0)
    ) -> dict[str, Any]:
        return result(performance.compare(request, ",".join(portfolio_ids), risk_free))

    @server.tool()
    def get_decisions(portfolio_id: str, day: date | None = None) -> dict[str, Any]:
        portfolios.get_portfolio(request, portfolio_id)
        return result(portfolios.get_decisions(request, portfolio_id, day))

    @server.tool()
    def explain_decision(portfolio_id: str, seq: int) -> dict[str, Any]:
        """Explain decision ``seq`` (1-based journal position) from its recorded facts only.

        Sentences cite fact ids; ``source`` is ``template`` or ``llm:<model>``.
        """
        portfolios.get_portfolio(request, portfolio_id)
        return result(explanation(request, portfolio_id, seq))

    @server.tool()
    def get_data_status(as_of: date | None = None) -> dict[str, Any]:
        return result(data.get_data_status(request, as_of))

    @server.tool()
    def list_strategies() -> dict[str, Any]:
        return result(KINDS)

    @server.tool()
    def list_instruments() -> dict[str, Any]:
        """All instruments; ``simulatable: false`` (foreign currency) ones are data only."""
        return result(
            [
                {**asdict(i), "simulatable": simulatable(i.currency)}
                for i in InstrumentMaster(app.state.engine).list()
            ]
        )

    @server.tool()
    def create_portfolio(
        name: str, config: portfolios.ConfigIn, kind: Literal["real", "simulation"] | None = None
    ) -> dict[str, Any]:
        """``kind``: "real" (a depot taken over from the broker) or "simulation"; default: real
        if the config has opening positions, else simulation."""
        return result(
            portfolios.create_portfolio(
                request, portfolios.PortfolioIn(name=name, config=config, kind=kind)
            )
        )

    @server.tool()
    def update_portfolio(
        portfolio_id: str,
        name: str | None = None,
        kind: Literal["real", "simulation"] | None = None,
        archived: bool | None = None,
    ) -> dict[str, Any]:
        """Rename a portfolio, change its type or archive (true) / restore (false) it. Archived
        portfolios are hidden and not advanced by the daily run."""
        return result(
            portfolios.patch_portfolio(
                request,
                portfolio_id,
                portfolios.PortfolioPatch(name=name, kind=kind, archived=archived),
            )
        )

    @server.tool()
    def record_real_transaction(
        portfolio_id: str,
        kind: Literal["buy", "sell", "savings_plan", "dividend", "fee", "deposit", "withdrawal"],
        day: date,
        instrument_id: str | None = None,
        quantity: Decimal | None = None,
        price: Decimal | None = None,
        fee: Decimal = Decimal(0),
        amount: Decimal | None = None,
        gross: Decimal | None = None,
        withholding: Decimal = Decimal(0),
        kapest: Decimal | None = None,
        soli: Decimal | None = None,
        kist: Decimal | None = None,
    ) -> dict[str, Any]:
        """Record what the broker actually did on a real depot (type "real"): buy, sell,
        savings_plan (an executed savings plan), dividend (``gross``, foreign ``withholding``),
        fee, deposit, withdrawal. ``day`` is the real date, up to the last simulated day; a past
        day updates that day and all later ones. ``kapest``/``soli``/``kist`` (sell, dividend):
        the tax the broker withheld; entered, it replaces the estimate for that event, left out
        the estimate stays marked as such. No broker connection, no order is placed."""
        return result(
            portfolios.record_real_booking(
                request,
                portfolio_id,
                portfolios.RealBookingIn(
                    kind=kind, day=day, instrument_id=instrument_id, quantity=quantity,
                    price=price, fee=fee, amount=amount, gross=gross, withholding=withholding,
                    kapest=kapest, soli=soli, kist=kist,
                ),
            )
        )  # fmt: skip

    @server.tool()
    def reverse_real_transaction(
        portfolio_id: str, sequence: int, reason: str | None = None
    ) -> dict[str, Any]:
        """Correct a real booking: cancel it (with its fee and tax entries) by a reversal event,
        then record it again with ``record_real_transaction``. Both stay in the journal.
        ``sequence`` is the journal sequence of the real booking."""
        return result(
            portfolios.reverse_real_booking(
                request, portfolio_id, sequence, portfolios.ReverseIn(reason=reason)
            )
        )

    @server.tool()
    def record_vorabpauschale_debit(
        portfolio_id: str, year: int, amount: Decimal, day: date
    ) -> dict[str, Any]:
        """Record what the broker debited for the Vorabpauschale of ``year`` on a real depot
        (``amount`` 0: nothing was debited, "ausgefallen"), dated ``day`` in ``year + 1``. It
        replaces the estimate. ``get_portfolio`` shows the forecast and the expected debit under
        ``vorabpauschale``. No broker connection."""
        return result(
            portfolios.record_vorabpauschale(
                request, portfolio_id, year, portfolios.VorabDebitIn(amount=amount, day=day)
            )
        )

    @server.tool()
    def reconcile_depot(
        portfolio_id: str,
        statement: str,
        as_of: date | None = None,
        book: list[str] | Literal["all"] | None = None,
    ) -> dict[str, Any]:
        """Compare the broker's depot statement with a real depot, per position: units and cost
        basis as of the statement date. ``statement`` is the text of the CSV: generic
        ``isin,quantity,avg_cost[,acquired]`` or the ING "Depotübersicht". ``as_of``: the
        statement date (else the file's, else the last simulated day). Without ``book`` nothing
        changes. ``book`` = a list of ISINs or ``"all"`` books those differences as real
        position corrections (units and cost basis, no cash, no sale), all or nothing, and
        returns the comparison afterwards. A file in an unknown format or with an unreadable
        row is refused with line and reason. No broker connection."""
        if book is None:
            return result(
                portfolios.reconcile_depot_diff(
                    request, portfolio_id, portfolios.ReconcileIn(csv=statement, as_of=as_of)
                )
            )
        return result(
            portfolios.reconcile_depot_book(
                request, portfolio_id,
                portfolios.ReconcileBookIn(
                    csv=statement, as_of=as_of, isins=None if book == "all" else book
                ),
            )
        )  # fmt: skip

    @server.tool()
    def delete_portfolio(portfolio_id: str, confirm_name: str) -> dict[str, Any]:
        """Delete a portfolio and all its events for good (a backup is taken first). The caller
        must pass the portfolio's exact name as ``confirm_name``."""
        current = portfolios.get_portfolio(request, portfolio_id)
        if confirm_name != current.name:
            raise ValueError("confirm_name does not match the portfolio name")
        return result(portfolios.delete_portfolio(request, portfolio_id))

    @server.tool()
    def notification_preview(kind: Literal["daily", "weekly"] = "daily") -> dict[str, Any]:
        """The daily Telegram message as built from the current data (text and structured
        per-depot summary: value, change, unrealised gain, movers, next savings plan);
        ``kind="weekly"``: the weekly digest (week and year change, dividends, realised gains,
        taxes, allowance left). The daily preview includes ``notices``: booked dividends and
        corporate actions of the real depots of the last 30 days."""
        return result(notifications.get_preview(request, kind))

    @server.tool()
    def event_notices(portfolio_id: str, days: int = 30) -> dict[str, Any]:
        """Booked dividends and corporate actions of a real depot in the last ``days`` days, newest
        first: dividend (gross, foreign withholding tax, creditable part, KapESt/Soli/KiSt, net,
        allowance used and left, paid out or reinvested), split, reverse split, spin-off, merger
        (lots before and after) or a refused action flagged ``not_modelled``. Empty for a
        simulation. Booked events only, never announced amounts."""
        return result({"notices": notifications.get_event_notices(request, portfolio_id, days)})

    @server.tool()
    def get_watch_rules() -> dict[str, Any]:
        """Hints for real depots: each rule (``year_end``, ``concentration``, ``crisis``,
        ``opportunity``) on/off, with its threshold as a fraction where it has one
        (``concentration`` 0.20, ``crisis`` 0.20 = review level, ``opportunity`` 0.15)."""
        return result(settings_api.get_watch_rules(request))

    @server.tool()
    def set_watch_rules(
        year_end_enabled: bool | None = None,
        concentration_enabled: bool | None = None,
        concentration_threshold: Decimal | None = None,
        crisis_enabled: bool | None = None,
        crisis_threshold: Decimal | None = None,
        opportunity_enabled: bool | None = None,
        opportunity_threshold: Decimal | None = None,
    ) -> dict[str, Any]:
        """Switch watch rules on/off and set their thresholds (fractions, 0.05-0.95, e.g.
        ``0.25``); omitted values stay unchanged."""
        body = settings_api.WatchRulesModel(
            year_end=None if year_end_enabled is None
            else settings_api.WatchRuleModel(enabled=year_end_enabled),
            concentration=None
            if concentration_enabled is None and concentration_threshold is None
            else settings_api.WatchRuleModel(
                enabled=concentration_enabled, threshold=concentration_threshold
            ),
            crisis=None
            if crisis_enabled is None and crisis_threshold is None
            else settings_api.WatchRuleModel(enabled=crisis_enabled, threshold=crisis_threshold),
            opportunity=None
            if opportunity_enabled is None and opportunity_threshold is None
            else settings_api.WatchRuleModel(
                enabled=opportunity_enabled, threshold=opportunity_threshold
            ),
        )  # fmt: skip
        return result(settings_api.put_watch_rules(body, request))

    @server.tool()
    def concentration_proposals(portfolio_id: str) -> dict[str, Any]:
        """Open concentration proposals of a real depot (and those answered in the last 30
        days): trigger (weight, threshold), savings-plan redirect with new split and months until
        below the threshold, sale as second option with fee and tax (or ``not_modelled``),
        alternative ``do_nothing``. ``unassessed`` names funds above the threshold that have no
        look-through and no known index. Simulation, not investment advice."""
        return result(portfolios.get_concentration(request, portfolio_id))

    @server.tool()
    def market_watch_proposals(portfolio_id: str) -> dict[str, Any]:
        """Open crisis-review (``crisis_proposal``) and opportunity (``opportunity_proposal``)
        proposals of a real depot: drawdown from the peak with comparable earlier drawdowns,
        cost of selling now (fee, tax) or the one-off top-up with the fee of a single order against
        the plan execution; alternative ``do_nothing``. Simulation, not investment advice."""
        return result(portfolios.get_market_watch(request, portfolio_id))

    @server.tool()
    def depot_summary(portfolio_id: str) -> dict[str, Any]:
        """Start screen figures of one depot: value, change (day, week, year to date), unrealised
        gain, estimated tax if everything were sold and the net value, allowance used/left,
        dividends this year and expected next 12 months (estimate), next savings plan, price
        warnings. ``kind``: ``real`` (taken-over depot) or ``simulation``."""
        return result(portfolios.get_summary(request, portfolio_id))

    @server.tool()
    def advance_portfolio(portfolio_id: str, to: date | None = None) -> dict[str, Any]:
        return result(portfolios.advance(request, portfolio_id, portfolios.AdvanceIn(to=to)))

    @server.tool()
    def run_backtest(
        name: str, config: portfolios.ConfigIn, end: date | None = None
    ) -> dict[str, Any]:
        return result(
            portfolios.run_backtest(
                request, portfolios.BacktestIn(name=name, config=config, end=end)
            )
        )

    @server.tool()
    def project_portfolio(
        portfolio_id: str, projection: performance.ProjectionIn
    ) -> dict[str, Any]:
        """Monte-Carlo projection (a projection, not a forecast), optionally with withdrawals.

        Returns percentile paths, success probability and depletion-month percentiles
        (``null`` = not depleted within the horizon). Fees and inflation are not modelled; taxes
        only with ``tax_model: "gain_share"`` (assumptions listed in ``tax_flags``). Status
        ``prices_not_daily``: the prices are weekly, a few a week or similar; give a
        ``benchmark`` with daily prices.
        """
        return result(performance.post_projection(request, portfolio_id, projection))

    @server.tool()
    def run_counterfactual(
        portfolio_id: str,
        alternative: dict[str, Any],
        fork_date: date | None = None,
        risk_free: Decimal = Decimal(0),
    ) -> dict[str, Any]:
        """Replay a portfolio from ``fork_date`` with an alternative decision path.

        ``alternative`` is ``{"kind": "replay"|"hold"|"strategy"|"version"|"skip", ...}``
        (``strategy``: a strategy spec, ``version``: a config version number, ``skip``:
        a ``decision_id``). The real history is not modified.
        """
        body = performance.CounterfactualIn(
            alternative=alternative, fork_date=fork_date, risk_free=risk_free
        )
        return result(performance.post_counterfactual(request, portfolio_id, body))

    @server.tool()
    def get_job(job_id: str) -> dict[str, Any]:
        return result(portfolios.get_job(request, job_id))

    @server.resource("foliosimlab://portfolios")
    def portfolio_summaries() -> dict[str, Any]:
        with app.state.engine.connect() as c:
            ids = c.execute(text("SELECT portfolio_id FROM sim_portfolio ORDER BY portfolio_id"))
            return result([portfolios.get_portfolio(request, row[0]) for row in ids])

    @server.prompt()
    def explain_last_decision(portfolio_id: str) -> str:
        decisions = get_decisions(portfolio_id)["data"]
        return (
            "Explain this simulation decision and its alternatives, including uncertainty. "
            "This is not investment, tax or legal advice.\n" + str(decisions[-1:] or [])
        )

    return server
