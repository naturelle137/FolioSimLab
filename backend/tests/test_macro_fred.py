"""FRED/ALFRED adapter: synthetic JSON fixtures, no network."""

from __future__ import annotations

import json
import logging
import stat
import urllib.request
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.cli import main
from foliosimlab.app.server import create_app
from foliosimlab.data import macro_fred as fred
from foliosimlab.data.observations import ObservationStatus, ObservationStore
from foliosimlab.data.ports import FundamentalProvider, ProviderError

FIX = Path(__file__).parent / "fixtures" / "fred"
KEY = "abcdefghijklmnopqrstuvwxyz012345"
NOW = datetime(2024, 6, 1, tzinfo=UTC)
UNRATE = "macro:fred:UNRATE"


def dt(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


def fake_fetch(calls: list[dict[str, list[str]]], page: int = 100_000):  # type: ignore[no-untyped-def]
    def fetch(url: str) -> str:
        q = parse_qs(urlparse(url).query)
        calls.append(q)
        sid = q["series_id"][0]
        if sid != "UNRATE":
            return json.dumps({"count": 0, "observations": []})
        data = json.loads((FIX / "observations_UNRATE.json").read_text(encoding="utf-8"))
        off = int(q["offset"][0])
        data["observations"] = data["observations"][off : off + page]
        return json.dumps(data)

    return fetch


def provider(key: str | None = KEY, calls=None, page: int = 100_000):  # type: ignore[no-untyped-def]
    return fred.FredProvider(
        key, fetch=fake_fetch([] if calls is None else calls, page), now=lambda: NOW
    )


def test_protocol_capabilities_and_series_config() -> None:
    p = provider()
    assert isinstance(p, FundamentalProvider)
    assert p.capabilities().licence_id == "fred-terms-of-use"
    assert isinstance(p, fred.FredProvider)
    assert p.entity_ids == [
        "macro:fred:CPIAUCSL",
        "macro:fred:DGS10",
        "macro:fred:FEDFUNDS",
        "macro:fred:UNRATE",
    ]


def test_vintages_become_revisions_and_missing_is_skipped() -> None:
    calls: list[dict[str, list[str]]] = []
    p = provider(calls=calls)
    obs = p.observations(UNRATE, date(2024, 1, 1), date(2024, 12, 31))
    assert [(o.observed_at.date().isoformat(), o.available_at.date().isoformat()) for o in obs] == [
        ("2024-01-01", "2024-02-02"),
        ("2024-01-01", "2024-03-08"),
        ("2024-02-01", "2024-03-08"),
        ("2024-04-01", "2024-05-03"),
    ]
    assert [o.value for o in obs] == [Decimal(v) for v in ("3.7", "3.9", "3.9", "3.8")]
    assert all(o.unit == "percent" and o.field == "value" and o.source == "fred" for o in obs)
    assert obs[1].source_ref == "UNRATE|2024-03-08"
    assert any("2024-03-01" in s and "missing" in s for s in p.report.skipped)
    q = calls[0]
    assert q["realtime_start"] == ["1776-07-04"] and q["realtime_end"] == ["9999-12-31"]
    assert q["observation_start"] == ["2024-01-01"]


def test_pagination_collects_all_rows() -> None:
    p = provider(page=2)
    assert len(p.observations(UNRATE, date(2024, 1, 1), date(2024, 12, 31))) == 4


def test_as_of_returns_vintage_known_at_decision_time(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path)
    store.append(provider().observations(UNRATE, date(2024, 1, 1), date(2024, 12, 31)))
    before = store.as_of(UNRATE, "value", dt(2024, 3, 1))  # only the first vintage is known
    assert before.status is ObservationStatus.OK
    assert before.observation is not None and before.observation.value == Decimal("3.7")
    after = store.as_of(UNRATE, "value", dt(2024, 3, 10))  # revision and February are known
    assert after.observation is not None
    assert after.observation.observed_at == dt(2024, 2, 1)
    jan = store.as_of(UNRATE, "value", dt(2024, 3, 10), max_age=None)
    assert jan.observation is not None and jan.observation.value == Decimal("3.9")
    assert store.as_of(UNRATE, "value", dt(2024, 1, 15)).status is ObservationStatus.MISSING


def test_missing_key_is_unavailable_without_requests(tmp_path: Path, caplog) -> None:  # type: ignore[no-untyped-def]
    calls: list[dict[str, list[str]]] = []
    p = provider(None, calls)
    assert not p.available
    with pytest.raises(ProviderError) as e:
        p.observations(UNRATE, date(2024, 1, 1), date(2024, 12, 31))
    assert e.value.key == "data.fred.key_missing"
    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderError):
        fred.fetch_macro(tmp_path, date(2024, 6, 1), fetch=fake_fetch(calls))
    assert calls == [] and caplog.records == []


def test_fetch_macro_appends_and_unknown_series(tmp_path: Path) -> None:
    fred.save_key(tmp_path, KEY)
    n, report = fred.fetch_macro(tmp_path, date(2024, 6, 1), "UNRATE", fetch=fake_fetch([]))
    assert n == 4 and report.skipped
    assert ObservationStore(tmp_path).as_of(UNRATE, "value", dt(2024, 6, 1)).observation
    with pytest.raises(ValueError):
        fred.fetch_macro(tmp_path, date(2024, 6, 1), "NOPE", fetch=fake_fetch([]))


def test_errors_never_contain_the_key(tmp_path: Path, caplog) -> None:  # type: ignore[no-untyped-def]
    def boom(url: str) -> str:
        return "not json"

    p = fred.FredProvider(KEY, fetch=boom)
    with pytest.raises(ProviderError) as e:
        p.observations(UNRATE, date(2024, 1, 1), date(2024, 12, 31))
    assert KEY not in str(e.value) and KEY not in repr(e.value.detail)

    fred.save_key(tmp_path, KEY)

    def bad_key(url: str) -> str:
        raise ProviderError("data.fred.bad_key", "HTTP 400")

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderError) as e2:
        fred.fetch_macro(tmp_path, date(2024, 6, 1), fetch=bad_key)
    assert e2.value.key == "data.fred.bad_key"
    assert KEY not in caplog.text + str(e2.value)


def test_http_fetch_error_hides_url(monkeypatch: pytest.MonkeyPatch) -> None:
    def raiser(req, timeout):  # type: ignore[no-untyped-def]
        raise OSError(f"cannot reach {req.full_url}")

    monkeypatch.setattr(urllib.request, "urlopen", raiser)
    with pytest.raises(ProviderError) as e:
        fred.http_fetch(f"{fred.OBSERVATIONS_URL}?api_key={KEY}")
    assert KEY not in str(e.value) and e.value.__cause__ is None


def test_settings_api_key_is_write_only(tmp_path: Path, caplog) -> None:  # type: ignore[no-untyped-def]
    c = TestClient(create_app(tmp_path / "d"))
    assert c.get("/api/settings/fred").json() == {"key_set": False, "available": False}
    with caplog.at_level(logging.DEBUG):
        bad = c.put("/api/settings/fred", json={"api_key": "short-secret"})
        assert bad.status_code == 422 and "short-secret" not in bad.text
        r = c.put("/api/settings/fred", json={"api_key": KEY})
    assert r.json() == {"key_set": True, "available": True}
    assert KEY not in r.text + c.get("/api/settings/fred").text + caplog.text
    f = tmp_path / "d" / "secrets" / "fred_api_key"
    assert f.read_text(encoding="utf-8") == KEY and stat.S_IMODE(f.stat().st_mode) == 0o600
    assert c.put("/api/settings/fred", json={}).json()["key_set"] is True  # None keeps
    assert c.put("/api/settings/fred", json={"api_key": ""}).json()["key_set"] is False
    assert not f.exists()


def test_key_not_in_backup(tmp_path: Path) -> None:
    from foliosimlab.app.backup import create_backup

    c = TestClient(create_app(tmp_path / "d"))
    c.put("/api/settings/fred", json={"api_key": KEY})
    info = create_backup(tmp_path / "d")
    with zipfile.ZipFile(info.path) as z:
        assert not any("secrets" in n or "fred" in n for n in z.namelist())
        assert all(KEY.encode() not in z.read(n) for n in z.namelist())


def test_cli_without_key_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    assert main(["data", "macro", "--source", "fred"]) == 1
    err = capsys.readouterr().err
    assert "data.fred.key_missing" in err and KEY not in err
