"""Telegram notifications: fake transport, no network."""

import logging
import stat
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app import notifications as n
from foliosimlab.app.backup import create_backup
from foliosimlab.app.server import create_app

sys.path.insert(0, str(Path(__file__).parent))
from test_scheduler import ISIN, at, env  # noqa: E402

TOKEN = "123456789:ABCdefGhIJKlmNoPQRsTUVwxyz0123456789"


class Fake:
    def __init__(self, status: int = 200, boom: bool = False) -> None:
        self.status, self.boom = status, boom
        self.calls: list[tuple[str, bytes]] = []

    def __call__(self, url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        if self.boom:
            raise OSError(f"cannot reach {url}")  # real errors echo the token-bearing URL
        self.calls.append((url, body))
        return self.status, b"{}"


def configure(tmp_path: Path, e_engine, enabled: bool = True, events=None) -> None:  # type: ignore[no-untyped-def]
    n.save_token(tmp_path, TOKEN)
    n.save_settings(
        e_engine, n.NotificationSettings(enabled, "42", events or list(n.EVENTS), None, D(0))
    )  # threshold 0: the fixture's flat prices would be a quiet day


def test_off_by_default_sends_nothing(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    fake = Fake()
    e.sched.notify_transport = fake
    e.sched.run("manual")
    assert fake.calls == []
    assert e.sched.runs()[0]["detail"]["notification"] == {"status": "skipped"}


def test_opt_in_sends_one_message_per_run_with_selected_events(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20), portfolios=("p", "q"))
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine, events=["daily_summary"])
    e.sched.run("manual")
    assert len(fake.calls) == 1
    url, body = fake.calls[0]
    assert url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    text = __import__("json").loads(body)
    assert text["chat_id"] == "42"
    assert text["text"].count("Wert: ") == 2 and "Datenproblem" not in text["text"]
    assert "keine Anlageberatung" in text["text"]
    assert e.sched.runs()[0]["detail"]["notification"] == {"status": "sent"}


def test_disabled_flag_or_missing_token_sends_nothing(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine, enabled=False)
    e.sched.run("manual")
    n.clear_token(tmp_path)
    n.save_settings(e.engine, n.NotificationSettings(True, "42", list(n.EVENTS)))
    e.sched.run("manual")
    assert fake.calls == []


def test_data_problem_message_and_unselected_event_is_silent(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    e.provider.fail = True
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine, events=["new_decision"])
    e.sched.run("manual")
    assert fake.calls == []  # a data problem alone is not selected
    configure(tmp_path, e.engine, events=["data_problem"])
    e.sched.run("manual")
    body = __import__("json").loads(fake.calls[0][1])["text"]
    assert "Datenproblem" in body and ISIN in body


def test_failure_does_not_break_run_and_token_never_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    for i, (fake, key) in enumerate(((Fake(boom=True), "notifications.unreachable"),
                                     (Fake(status=401), "notifications.bad_token"),
                                     (Fake(status=500), "notifications.rejected"))):  # fmt: skip
        sub = tmp_path / str(i)  # a run that advances nothing sends nothing: one data dir each
        e = env(sub, at(5, 20))
        configure(sub, e.engine)
        e.sched.notify_transport = fake
        e.sched.run("manual")
        run = e.sched.runs()[0]
        assert run["status"] == "ok"  # the run itself is unaffected
        assert run["detail"]["notification"]["message_key"] == key
        assert TOKEN not in str(run["detail"])
    assert TOKEN not in caplog.text and "ABCdefGhIJ" not in caplog.text
    assert "telegram notification failed" in caplog.text


def test_new_decision_count_in_message() -> None:
    detail = {"portfolios": [], "decisions": 3}
    (text,) = n.build_messages(["new_decision"], detail, [])
    assert "Neue Entscheidungen in der Simulation: 3." in text and "Anlageberatung" in text
    assert n.build_messages(["new_decision"], {"portfolios": [], "decisions": 0}, []) == []


def test_token_file_is_private_and_not_in_backup(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    n.save_token(tmp_path, TOKEN)
    mode = stat.S_IMODE(n.token_path(tmp_path).stat().st_mode)
    assert sys.platform == "win32" or mode == 0o600
    info = create_backup(tmp_path, include_cache=True)
    import zipfile

    with zipfile.ZipFile(tmp_path / "backups" / info.name) as z:
        assert all(TOKEN.encode() not in z.read(i) for i in z.namelist())
        assert not any("secrets" in i for i in z.namelist())
    assert app is not None


def test_api_roundtrip_token_is_write_only(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    c = TestClient(app)
    assert c.get("/api/notifications").json() == {
        "enabled": False, "chat_id": "", "events": list(n.EVENTS), "depots": None,
        "weekly_weekday": 4, "quiet_pct": "1", "stale_days": 3, "portfolios": [],
        "token_set": False, "last_result": None,
    }  # fmt: skip
    r = c.put(
        "/api/notifications",
        json={"enabled": True, "chat_id": "42", "events": ["daily_summary"], "token": TOKEN},
    )
    assert r.status_code == 200 and TOKEN not in r.text
    got = c.get("/api/notifications").json()
    assert got == {"enabled": True, "chat_id": "42", "events": ["daily_summary"], "depots": None,
                   "weekly_weekday": 4, "quiet_pct": "1", "stale_days": 3, "portfolios": [],
                   "token_set": True,
                   "last_result": None}  # fmt: skip
    c.put("/api/notifications", json={**got, "enabled": False})  # token omitted: kept
    assert c.get("/api/notifications").json()["token_set"] is True
    bad = c.put("/api/notifications", json={"token": "nope-secret"})
    assert bad.status_code == 422 and "nope-secret" not in bad.text
    c.put("/api/notifications", json={**got, "token": ""})
    assert c.get("/api/notifications").json()["token_set"] is False


def test_api_test_message(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    c = TestClient(app)
    assert c.post("/api/notifications/test").status_code == 422  # nothing configured
    fake = Fake()
    app.state.scheduler.notify_transport = fake
    c.put("/api/notifications", json={"chat_id": "42", "token": TOKEN})
    assert c.post("/api/notifications/test").json() == {"status": "sent"}  # works while disabled
    assert len(fake.calls) == 1
    app.state.scheduler.notify_transport = Fake(status=401)
    r = c.post("/api/notifications/test")
    assert r.status_code == 502 and r.json()["detail"] == "notifications.bad_token"
    assert TOKEN not in r.text
