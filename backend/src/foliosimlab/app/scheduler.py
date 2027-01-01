"""In-process background scheduler: daily data update, then paper-trading continuation.

One run = refresh market data for the instruments in use, then advance every simulated
portfolio to the latest bar. A run is due once per day at the configured local time; a run
missed while the app was closed is caught up at start. Failures never invent data: a failed
provider call leaves the stored bars untouched and marks the run ``failed``. If providers were
unreachable,
the run is retried after growing pauses, fetching only what did not arrive.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import shadows, updatecheck
from foliosimlab.app.language import get_language
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.notifications import (
    Transport,
    deliver_pending,
    notify_run,
    urllib_transport,
)
from foliosimlab.app.portfolio_admin import active_ids
from foliosimlab.app.stop_reasons import stop_reason, stop_text
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import FxProvider, MarketDataProvider
from foliosimlab.data.store import MarketStore
from foliosimlab.data.update import UpdateError, UpdateProgress, update_all
from foliosimlab.data.yahoo import RETRYABLE
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, Simulator
from foliosimlab.sim.received import announced_instruments, instrument_map

log = logging.getLogger(__name__)

TICK_SECONDS = 30
DEFAULT_RUN_TIME = "18:00"
SETTING_KEY = "scheduler"
# Pauses before the retries of a run whose providers were unreachable.
RETRY_DELAYS = (
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(minutes=45),
    timedelta(minutes=120),
)


@dataclass(frozen=True)
class SchedulerSettings:
    enabled: bool = True
    run_time: str = DEFAULT_RUN_TIME  # local "HH:MM"


def load_settings(engine: Engine) -> SchedulerSettings:
    with engine.connect() as c:
        row = c.execute(
            text("SELECT value FROM setting WHERE key = :k"), {"k": SETTING_KEY}
        ).first()
    if row is None:
        return SchedulerSettings()
    data = json.loads(row[0])
    return SchedulerSettings(
        bool(data.get("enabled", True)), data.get("run_time", DEFAULT_RUN_TIME)
    )


def save_settings(engine: Engine, s: SchedulerSettings) -> None:
    value = json.dumps({"enabled": s.enabled, "run_time": s.run_time})
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": SETTING_KEY, "v": value},
        )


def parse_run_time(value: str) -> time:
    return time.fromisoformat(value).replace(second=0, microsecond=0, tzinfo=None)


def last_due(now: datetime, run_time: str) -> datetime:
    """The most recent scheduled moment at or before ``now``."""
    due = datetime.combine(now.date(), parse_run_time(run_time))
    return due if due <= now else due - timedelta(days=1)


class Scheduler:
    def __init__(
        self,
        engine: Engine,
        data_dir: Path,
        provider_factory: Callable[[], tuple[MarketDataProvider, FxProvider]],
        progress: UpdateProgress,
        clock: Callable[[], datetime] = datetime.now,
        notify_transport: Transport = urllib_transport,
        update_transport: updatecheck.Transport = updatecheck.urllib_transport,
    ) -> None:
        self.update_transport = update_transport
        self.auto_update: Callable[[], object] = lambda: None  # opt-in; set by the server
        self.notify_transport = notify_transport
        self.engine, self.data_dir = engine, data_dir
        self.provider_factory, self.progress, self.clock = provider_factory, progress, clock
        self._lock = threading.Lock()
        self._task: asyncio.Task[None] | None = None
        with engine.begin() as c:  # a previous process died mid-run
            c.execute(
                text(
                    "UPDATE scheduler_run SET status='failed', finished_at=started_at, "
                    "detail='{\"error\": \"scheduler.interrupted\"}' WHERE status='running'"
                )
            )

    # -- history ---------------------------------------------------------------
    def runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            rows = c.execute(
                text("SELECT * FROM scheduler_run ORDER BY id DESC LIMIT :n"), {"n": limit}
            ).mappings()
            runs = [{**r, "detail": json.loads(r["detail"])} for r in rows]
        lang = get_language(self.engine)
        for item in (p for r in runs for p in r["detail"].get("portfolios", [])):
            if "message_key" in item:  # in today's language, also for older runs
                item["message"] = stop_text(item["message_key"], item["params"], lang)
        return runs

    def _ran_since(self, due: datetime, ok_only: bool) -> bool:
        sql = "SELECT 1 FROM scheduler_run WHERE started_at >= :d"
        if ok_only:
            sql += " AND status = 'ok'"
        with self.engine.connect() as c:
            return c.execute(text(sql), {"d": due.isoformat()}).first() is not None

    # -- triggering ------------------------------------------------------------
    def _latest_since(self, due: datetime) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = (
                c.execute(
                    text(
                        "SELECT * FROM scheduler_run WHERE started_at >= :d "
                        "ORDER BY id DESC LIMIT 1"
                    ),
                    {"d": due.isoformat()},
                )
                .mappings()
                .first()
            )
        return None if row is None else {**row, "detail": json.loads(row["detail"])}

    def _retry_due(self, due: datetime) -> bool:
        last = self._latest_since(due)
        if last is None or last["status"] != "failed" or not last["detail"].get("unreachable"):
            return False
        attempt = last["detail"].get("attempt", 0)
        if attempt >= len(RETRY_DELAYS):
            return False
        finished = datetime.fromisoformat(last["finished_at"])
        return self.clock() >= finished + RETRY_DELAYS[attempt]

    def tick(self, catch_up: bool = False) -> bool:
        """Run if due, else send what still waits for Telegram. Returns whether a run happened."""
        ran = self._run_if_due(catch_up)
        if not ran:
            deliver_pending(self.engine, self.data_dir, self.notify_transport, self.clock())
        return ran

    def _run_if_due(self, catch_up: bool) -> bool:
        """At start (``catch_up``) a past failed run is retried; later ticks only retry a run
        whose providers were unreachable, a few times with growing pauses."""
        s = load_settings(self.engine)
        if not s.enabled:
            return False
        due = last_due(self.clock(), s.run_time)
        if not self._ran_since(due, ok_only=catch_up):
            return self.run("catchup" if catch_up else "daily") is not None
        return not catch_up and self._retry_due(due) and self.run("retry") is not None

    def run(self, trigger: str) -> int | None:
        """Execute one run; returns its id, or ``None`` if another run is in progress."""
        if not self._lock.acquire(blocking=False):
            return None
        try:
            return self._run(trigger)
        finally:
            self._lock.release()

    def _run(self, trigger: str) -> int:
        started = self.clock()
        due = last_due(started, load_settings(self.engine).run_time)
        last = self._latest_since(due)
        previous: dict[str, Any] = last["detail"] if last else {}
        if not previous.get("unreachable"):
            previous = {}
        with self.engine.begin() as c:
            rid = c.execute(
                text(
                    "INSERT INTO scheduler_run (trigger, started_at, status) "
                    "VALUES (:t, :s, 'running')"
                ),
                {"t": trigger, "s": started.isoformat()},
            ).lastrowid
        assert rid is not None
        detail: dict[str, Any] = {"data_errors": [], "portfolios": []}
        # A run by hand fetches everything and uses up none of the automatic retries.
        attempt = previous.get("attempt", 0) + (bool(previous) and trigger != "manual")
        detail["attempt"] = 0 if trigger == "daily" else attempt
        if previous:  # holds until the providers were asked
            detail["unreachable"] = previous["unreachable"]
            if trigger in ("retry", "catchup"):  # ask only for what is still missing
                detail |= {k: previous[k] for k in ("done", "since") if k in previous}
                detail["data_errors"] = [  # failures that no retry repeats stay on record
                    e
                    for e in previous.get("data_errors", [])
                    if e["subject"] != "*" and e["subject"] in previous.get("done", [])
                ]
        status = "ok"
        first_decision = self._last_decision_rowid()
        try:
            self._update_data(detail)
            self._advance_all(detail)
            self._year_end_proposals(detail, started.date())
            self._concentration_proposals(detail, started.date())
            self._market_watch_proposals(detail, started.date())
            refresh = detail.get("refresh")
            if refresh and refresh["held"] and not refresh["refreshed"]:
                # Nothing held got a price from the provider: never a successful run (#357).
                detail["data_errors"].append(
                    {"subject": "*", "message_key": "scheduler.no_price_refreshed", "detail": ""}
                )
            if detail["data_errors"] or any(p["status"] == "failed" for p in detail["portfolios"]):
                status = "failed"
        except Exception as exc:  # keep the history row meaningful, never kill the loop
            log.exception("scheduler run failed")
            detail["error"], status = repr(exc), "failed"
        detail["decisions"] = self._last_decision_rowid() - first_decision
        detail["retry_pending"] = (
            load_settings(self.engine).enabled  # without the daily run nothing retries
            and bool(detail.get("unreachable"))
            and detail["attempt"] < len(RETRY_DELAYS)
        )
        # Opt-in Telegram message; a failure is recorded in the history, never blocks the run.
        detail["notification"] = notify_run(
            self.engine, self.data_dir, detail, status, started.date().isoformat(),
            self.notify_transport, self.clock(), rid, trigger,
        )  # fmt: skip
        with self.engine.begin() as c:
            c.execute(
                text("UPDATE scheduler_run SET finished_at=:f, status=:s, detail=:d WHERE id=:i"),
                {"f": self.clock().isoformat(), "s": status, "d": json.dumps(detail), "i": rid},
            )
        return int(rid)

    def _last_decision_rowid(self) -> int:
        with self.engine.connect() as c:
            return int(c.execute(text("SELECT COALESCE(MAX(rowid), 0) FROM decision")).scalar_one())

    def _year_end_proposals(self, detail: dict[str, Any], today: date) -> None:
        from foliosimlab.app.year_end import generate

        detail["advisory_proposals"] = []
        for item in detail["portfolios"]:
            if item["status"] != "ok":
                continue
            pid = item["portfolio_id"]
            try:
                result = generate(self.engine, self.data_dir, pid, today)
                item["year_end_status"] = result["status"]
                if result.get("created"):
                    detail["advisory_proposals"].append(result["proposal"])
            except Exception:
                log.exception("year-end proposal failed for portfolio %s", pid)
                item["year_end_status"] = "not_modelled"

    def _concentration_proposals(self, detail: dict[str, Any], today: date) -> None:
        from foliosimlab.app.concentration import generate

        for item in detail["portfolios"]:
            if item["status"] != "ok":
                continue
            pid = item["portfolio_id"]
            try:
                result = generate(self.engine, self.data_dir, pid, today)
                item["concentration_status"] = result["status"]
                detail["advisory_proposals"].extend(result.get("created", []))
            except Exception:
                log.exception("concentration proposal failed for portfolio %s", pid)
                item["concentration_status"] = "not_modelled"

    def _market_watch_proposals(self, detail: dict[str, Any], today: date) -> None:
        from foliosimlab.app.market_watch import generate

        for item in detail["portfolios"]:
            if item["status"] != "ok":
                continue
            pid = item["portfolio_id"]
            try:
                result = generate(self.engine, self.data_dir, pid, today)
                item["market_watch_status"] = result["status"]
                detail["advisory_proposals"].extend(result.get("created", []))
            except Exception:
                log.exception("market watch proposal failed for portfolio %s", pid)
                item["market_watch_status"] = "not_modelled"

    def _portfolio_ids(self) -> list[str]:
        return active_ids(self.engine, shadows=True)  # archived ones are not advanced

    def _simulator(self) -> Simulator:
        return Simulator(LedgerService(self.engine), MarketStore(self.data_dir), self.engine)

    def _update_data(self, detail: dict[str, Any]) -> None:
        """Refresh the held instruments. A retry finds in ``detail["done"]`` what the earlier
        attempt already got (or what failed for good); that is not asked for again."""
        sim = self._simulator()
        used: set[str] = set()
        for pid in self._portfolio_ids():
            events = sim.ledger.events(pid)
            used |= set(instrument_map(sim.ledger, sim.config(pid).instruments, events))
        if not used:
            return
        with self.progress.lock:
            if self.progress.state == "running":
                detail["data_errors"].append(
                    {"subject": "*", "message_key": "scheduler.data_update_running", "detail": ""}
                )
                return
            self.progress.state = "running"
        try:
            began = datetime.now(UTC)  # bars carry the real fetch time, not the app clock
            done = set(detail.get("done", []))
            detail.setdefault("since", began.isoformat())  # "refreshed": from the first attempt
            market, fx = self.provider_factory()
            store, today = MarketStore(self.data_dir), self.clock().date()
            errors: list[UpdateError] = []
            # Second pass: shares announced by a corporate action (possibly just fetched) need
            # prices before the simulation applies the action.
            wanted = used | set(announced_instruments(store, used, today))
            while wanted:
                update_all(
                    self.engine, store, market, fx, today,
                    progress=self.progress, only=wanted, skip=done,
                )  # fmt: skip
                errors += self.progress.errors
                used |= wanted
                wanted = set(announced_instruments(store, used, today))
            self.progress.errors = errors
            detail["refresh"] = self._refresh_result(
                store, used, datetime.fromisoformat(detail["since"])
            )
            master = InstrumentMaster(self.engine)
            found = [i for iid in used if (i := master.get(iid))]
            asked = used | {f"EUR/{i.currency}" for i in found if i.currency != "EUR"}
            unreachable = {e.subject for e in errors if e.message_key in RETRYABLE}
            detail["unreachable"] = sorted(unreachable)
            detail["done"] = sorted((done | asked) - unreachable)
        except Exception as exc:
            self.progress.state = "done"
            detail["data_errors"].append(
                {"subject": "*", "message_key": "scheduler.data_update_failed", "detail": repr(exc)}
            )
            return
        detail["data_errors"] += [
            {"subject": e.subject, "message_key": e.message_key, "detail": e.detail}
            for e in self.progress.errors
        ]

    def _refresh_result(
        self, store: MarketStore, used: set[str], began: datetime
    ) -> dict[str, list[str]]:
        """Which held instruments got a bar from a provider during this run. Instruments with
        manual prices only (user-added, no ticker) are never fetched and do not count as held."""
        master = InstrumentMaster(self.engine)
        held, refreshed = [], []
        for iid in sorted(used):
            inst = master.get(iid)
            if (
                inst is not None
                and inst.user_added
                and not ("yahoo" in inst.tickers or "yahoo_home" in inst.tickers)
            ):
                continue
            held.append(iid)
            fetched = store.last_fetch(iid)
            if fetched is not None and fetched >= began:
                refreshed.append(iid)
        return {"held": held, "refreshed": refreshed}

    def _advance_all(self, detail: dict[str, Any]) -> None:
        sim = self._simulator()
        shadows.rebuild_once(self.engine)  # runs that may hold another run's values (#432)
        for pid in self._portfolio_ids():
            if not admin.is_shadow(self.engine, pid):  # real deposits/withdrawals reach shadows
                try:
                    shadows.sync_cashflows(sim, pid)
                except Exception:
                    log.exception("shadow cashflows of portfolio %s not synchronised", pid)
        for pid in self._portfolio_ids():
            before_day = sim.last_day(pid)
            with self.engine.connect() as c:
                seq_before = c.execute(
                    text(
                        "SELECT COALESCE(MAX(sequence), 0) FROM ledger_event WHERE portfolio_id=:p"
                    ),
                    {"p": pid},
                ).scalar_one()
            try:
                res = sim.advance(pid)
                item = {"portfolio_id": pid, "status": "ok", "days": res.days,
                        "last_day": res.last_day.isoformat() if res.last_day else None,
                        "seq_before": int(seq_before),
                        "day_before": before_day.isoformat() if before_day else None}  # fmt: skip
            except Exception as exc:  # one portfolio must not stop the others
                item = {"portfolio_id": pid, "status": "failed", "error": str(exc) or repr(exc)}
                if stop := stop_reason(self.engine, pid, exc):
                    item |= {"message_key": stop.message_key, "params": stop.params}
                # A depot just taken over is only waiting for its first prices. There is no
                # exchange calendar: weekends and holidays stay within the staleness limit.
                if (
                    str(exc).startswith("sim.opening_no_trading_day:")
                    and (self.clock().date() - sim.base_config(pid).start_date).days
                    <= MAX_STALENESS_DAYS
                ):
                    item = {"portfolio_id": pid, "status": "ok", "days": 0, "last_day": None,
                            "seq_before": int(seq_before)}  # fmt: skip
            detail["portfolios"].append(item)

    # -- asyncio loop ----------------------------------------------------------
    async def _loop(self) -> None:
        catch_up = True
        while True:
            try:
                await asyncio.to_thread(self.tick, catch_up)
            except Exception:
                log.exception("scheduler tick failed")
            try:  # opt-in; a no-op (no request) unless enabled and a day old
                await asyncio.to_thread(
                    updatecheck.check_if_due, self.engine, self.update_transport
                )
                await asyncio.to_thread(self.auto_update)
            except Exception:
                log.exception("update check failed")
            catch_up = False
            await asyncio.sleep(TICK_SECONDS)

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="scheduler")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
