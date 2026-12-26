"""Outbox of Telegram messages: stored before sending, removed once Telegram accepted them.

An *entry* is one Telegram message made of *blocks* (depot summary, proposal, warning ...). It
lives in the ``setting`` table, so it survives a restart. Delivery is at-least-once at the
network boundary (a lost answer to an accepted request is sent again) and exactly once otherwise:
each entry is removed right after its own successful request.

A block key tells what a newer run may do with a pending block: ``summary:<depot>``,
``weekly:<depot>``, ``warn:<depot>``, ``problem:*`` and ``failed:<depot>`` are replaced,
``outage`` is dropped once a retry succeeds; blocks without a key (proposals, notices,
decisions) are never dropped.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import Engine, text

log = logging.getLogger(__name__)

SETTING_KEY = "notification_outbox"
# Pauses after a failed delivery (minutes); the last one repeats until Telegram answers.
BACKOFF_MINUTES = (1, 2, 5, 10, 15)
RETRY_AFTER_DEFAULT = 60  # seconds, for an HTTP 429 without ``retry_after``
OUTAGE = "outage"

# One lock for every read-modify-write: scheduler thread, API threads and settings.
LOCK = threading.RLock()

# {"key": str | None, "text": str, "mark": [setting, key] | None,
#  "about": [subject] (outage blocks: what they report)}
Block = dict[str, Any]


class SendError(Protocol):
    key: str
    status: int | None
    retry_after: int | None


def load(engine: Engine) -> dict[str, Any]:
    with engine.connect() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key=:k"), {"k": SETTING_KEY}).scalar()
    return {"entries": [], **(json.loads(row) if row else {})}


def save(engine: Engine, state: dict[str, Any]) -> None:
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": SETTING_KEY, "v": json.dumps(state)},
        )


def clear(engine: Engine) -> None:
    """Forget everything pending (the user switched notifications off)."""
    with LOCK, engine.begin() as c:
        c.execute(text("DELETE FROM setting WHERE key=:k"), {"k": SETTING_KEY})


def unblock(engine: Engine) -> None:
    """The user changed token or chat (or a test message got through): try again now."""
    with LOCK:
        state = load(engine)
        if state.pop("blocked", None) or state.get("next_try"):
            state.pop("next_try", None)
            state.pop("failures", None)
            save(engine, state)


def blocks(state: dict[str, Any]) -> list[tuple[dict[str, Any], Block]]:
    return [(e, b) for e in state["entries"] for b in e["blocks"]]


def record_run(engine: Engine, run_id: int, patch: dict[str, Any]) -> None:
    """Add ``patch`` to the message outcome of an earlier run in the history."""
    with engine.begin() as c:
        row = c.execute(
            text("SELECT detail FROM scheduler_run WHERE id=:i"), {"i": run_id}
        ).scalar()
        if row is None:
            return
        detail = json.loads(row)
        if "notification" not in detail:  # still running: its own result is written later
            return
        detail["notification"] |= patch
        c.execute(
            text("UPDATE scheduler_run SET detail=:d WHERE id=:i"),
            {"d": json.dumps(detail), "i": run_id},
        )


def drop(engine: Engine, state: dict[str, Any], unwanted: Callable[[str], bool]) -> None:
    """Remove pending blocks whose key is ``unwanted``; a run left without any is marked."""
    emptied: set[int] = set()
    for entry in state["entries"]:
        kept = [b for b in entry["blocks"] if b["key"] is None or not unwanted(b["key"])]
        if not kept and entry["run"] is not None:
            emptied.add(entry["run"])
        entry["blocks"] = kept
    state["entries"] = [e for e in state["entries"] if e["blocks"]]
    for run_id in emptied - {e["run"] for e in state["entries"]}:
        record_run(engine, run_id, {"replaced": True})


def deliver(
    engine: Engine,
    state: dict[str, Any],
    send: Callable[[str], None],
    render: Callable[[dict[str, Any], list[Block], bool], str],
    error: type[Exception],
    now: datetime,
    background: bool,
    mark: Callable[[str, str], None],
) -> tuple[int, SendError | None]:
    """Send pending entries oldest first and stop at the first failure.

    ``background`` (between runs) honours the pauses, does not repeat a request Telegram refused
    (HTTP 4xx) and holds the outage notice back while a retry of the run is still to come.
    Returns the number of messages sent and the error that stopped, if any.
    """
    if not state["entries"]:
        return 0, None
    if background and (state.get("blocked") or now.isoformat() < state.get("next_try", "")):
        return 0, None
    sent, i = 0, 0
    entries: list[dict[str, Any]] = state["entries"]
    while i < len(entries):
        entry = entries[i]
        hold = background and state.get("hold_outage")
        going = [b for b in entry["blocks"] if not (hold and b["key"] == OUTAGE)]
        if not going:
            i += 1
            continue
        held = [b for b in entry["blocks"] if b not in going]
        last = all(x["group"] != entry["group"] for x in entries[i + 1 :])
        try:
            send(render(entry, going, last))
        except error as raised:
            exc: SendError = raised  # type: ignore[assignment]
            _failed(state, exc, now)
            save(engine, state)
            return sent, exc
        sent += 1
        for key in ("blocked", "next_try", "failures", "not_before"):
            state.pop(key, None)
        about = {a for b in going for a in b.get("about", ())}
        if about:
            state["reported"] = sorted(about | set(state.get("reported", ())))
        problems = [
            b["text"]
            for b in going
            if (b["key"] or "").startswith(("warn:", "failed:", "problem:"))
        ]
        if problems:
            old = state.get("sent_today", {})
            before = old.get("texts", []) if old.get("day") == entry["day"] else []
            state["sent_today"] = {"day": entry["day"], "texts": [*before, *problems]}
        late = entry["late"]
        if held:
            entry["blocks"], entry["late"] = held, True
            i += 1
        else:
            del entries[i]
        save(engine, state)
        for b in going:
            if b.get("mark"):
                mark(*b["mark"])
        run_id = entry["run"]
        waiting = [b for x in entries if x["run"] == run_id for b in x["blocks"]]
        if late and run_id is not None and all(b["key"] == OUTAGE for b in waiting):
            record_run(engine, run_id, {"delivered_at": now.isoformat(timespec="seconds")})
    return sent, None


def _failed(state: dict[str, Any], exc: SendError, now: datetime) -> None:
    log.warning("telegram notification failed: %s (HTTP %s)", exc.key, exc.status)
    for entry in state["entries"]:
        entry["late"] = True
    n = state.get("failures", 0)
    state["failures"] = n + 1
    wait = timedelta(minutes=BACKOFF_MINUTES[min(n, len(BACKOFF_MINUTES) - 1)])
    if exc.status == 429:
        until = now + timedelta(seconds=exc.retry_after or RETRY_AFTER_DEFAULT)
        state["not_before"] = state["next_try"] = until.isoformat()
    else:
        state["next_try"] = (now + wait).isoformat()
        if exc.status is not None and 400 <= exc.status < 500:
            state["blocked"] = True
