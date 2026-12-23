"""Opt-in update check: fake transport, no network."""

from __future__ import annotations

import json
import logging
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app import updatecheck as uc
from foliosimlab.app.server import create_app

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
REL = "https://github.com/naturelle137/FolioSimLab/releases/tag/"


def release(tag: str, *, pre: bool = False, draft: bool = False, body: str = "Notes") -> dict:  # type: ignore[type-arg]
    return {
        "tag_name": tag, "prerelease": pre, "draft": draft, "body": body, "html_url": REL + tag,
    }  # fmt: skip


class Fake:
    def __init__(self, releases: object = (), status: int = 200, boom: bool = False) -> None:
        self.body = json.dumps(list(releases) if isinstance(releases, tuple) else releases).encode()
        self.status, self.boom = status, boom
        self.calls: list[tuple[str, float]] = []

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        self.calls.append((url, timeout))
        if self.boom:
            raise OSError("offline")
        return self.status, self.body


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(tmp_path))


@pytest.mark.parametrize(
    ("lower", "higher"),
    [
        ("0.7.0-alpha", "0.7.0-alpha.1"),
        ("0.7.0-alpha.1", "0.7.0-alpha.2"),
        ("0.7.0-alpha.2", "0.7.0-alpha.10"),
        ("0.7.0-alpha", "0.7.0-beta"),
        ("0.7.0-beta", "0.7.0-rc.1"),
        ("0.7.0-rc.1", "0.7.0"),
        ("0.7.0", "0.7.1"),
        ("0.9.9", "0.10.0"),
        ("0.7.0a0", "0.7.0a1"),
        ("0.7.0a1", "0.7.0-alpha.2"),
        ("0.7.0-alpha.1", "0.7.0-alpha.beta"),  # numeric ids sort before alphanumeric
        ("0.7.0-alpha", "v0.7.0"),
    ],
)
def test_semver_order(lower: str, higher: str) -> None:
    assert uc.is_newer(higher, lower)
    assert not uc.is_newer(lower, higher)


def test_pep440_and_semver_spellings_are_equal() -> None:
    assert not uc.is_newer("v0.7.0-alpha", "0.7.0a0")
    assert not uc.is_newer("0.7.0a0", "v0.7.0-alpha")
    assert not uc.is_newer("1.0.0", "1.0.0+build.5")


@pytest.mark.parametrize("bad", ["", "latest", "1.0", "1.0.0-", "1.0.0-a..b", "x.y.z"])
def test_unparsable_versions_never_newer(bad: str) -> None:
    assert uc.parse_version(bad) is None
    assert not uc.is_newer(bad, "0.7.0")
    assert not uc.is_newer("9.9.9", bad)


def test_prereleases_only_for_prerelease_running() -> None:
    rels = [release("v0.8.0-alpha", pre=True), release("v0.7.1")]
    assert uc.newest_release(rels, "0.7.0a0") == {
        "version": "0.8.0-alpha", "url": REL + "v0.8.0-alpha", "notes": "Notes", "assets": {},
    }  # fmt: skip
    assert uc.newest_release([rels[0]], "0.7.0") is None  # stable user never sees a pre-release
    assert uc.newest_release(rels, "0.7.0") is not None
    assert uc.newest_release(rels, "0.7.0")["version"] == "0.7.1"  # type: ignore[index]


def test_ignores_drafts_foreign_links_and_older() -> None:
    foreign = release("v2.0.0") | {"html_url": "https://evil.example/v2"}
    rels = [release("v1.0.0", draft=True), foreign, release("v0.6.0"), {"tag_name": 3}, "x"]
    assert uc.newest_release(rels, "0.7.0a0") is None
    assert uc.newest_release({"not": "a list"}, "0.7.0") is None


def test_notes_excerpt_is_bounded() -> None:
    n = uc.newest_release([release("v1.0.0", body="x" * 5000)], "0.7.0")
    assert n is not None
    assert len(n["notes"]) == uc.EXCERPT_CHARS + 1


def test_disabled_by_default_makes_zero_requests(client: TestClient) -> None:
    fake = Fake([release("v9.0.0")])
    engine = client.app.state.engine  # type: ignore[attr-defined]
    assert client.get("/api/settings/update-check").json() == {
        "enabled": False, "auto_install": False,
    }  # fmt: skip
    assert uc.check_if_due(engine, fake, NOW, "0.7.0") is False
    assert fake.calls == []
    assert client.get("/api/update").json() == {"notice": None, "last": None}


def test_disabling_stops_requests_and_forgets_notice(client: TestClient) -> None:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    client.put("/api/settings/update-check", json={"enabled": True})
    assert uc.check_if_due(engine, Fake([release("v9.0.0")]), NOW, "0.7.0")
    assert client.get("/api/update").json()["notice"]["version"] == "9.0.0"
    client.put("/api/settings/update-check", json={"enabled": False})
    fake = Fake([release("v9.0.0")])
    assert not uc.check_if_due(engine, fake, NOW + timedelta(days=5), "0.7.0")
    assert fake.calls == []
    assert client.get("/api/update").json() == {"notice": None, "last": None}


def test_enabled_checks_at_most_once_per_day(client: TestClient) -> None:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    client.put("/api/settings/update-check", json={"enabled": True})
    fake = Fake([release("v9.0.0", body="Neu: alles")])
    assert uc.check_if_due(engine, fake, NOW, "0.7.0")
    assert not uc.check_if_due(engine, fake, NOW + timedelta(hours=23), "0.7.0")
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == uc.API_URL
    assert fake.calls[0][1] == uc.TIMEOUT_SECONDS
    assert uc.check_if_due(engine, fake, NOW + timedelta(hours=24), "0.7.0")
    assert len(fake.calls) == 2


def test_notice_dismiss_sticks_until_newer_release(client: TestClient) -> None:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    client.put("/api/settings/update-check", json={"enabled": True})
    uc.check_if_due(engine, Fake([release("v9.0.0", body="Neu")]), NOW, "0.7.0")
    notice = client.get("/api/update").json()["notice"]
    assert notice == {
        "version": "9.0.0",
        "url": REL + "v9.0.0",
        "notes": "Neu",
        "installable": False,
        "manual_reason": "dev",
    }  # fmt: skip (a development checkout can only show the link)
    assert client.post("/api/update/dismiss").json() == {"notice": None, "last": None}
    assert client.get("/api/update").json() == {"notice": None, "last": None}
    later = NOW + timedelta(days=2)
    uc.check_if_due(engine, Fake([release("v9.0.0")]), later, "0.7.0")
    assert client.get("/api/update").json() == {"notice": None, "last": None}
    uc.check_if_due(engine, Fake([release("v9.1.0")]), later + timedelta(days=2), "0.7.0")
    assert client.get("/api/update").json()["notice"]["version"] == "9.1.0"


@pytest.mark.parametrize(
    "fake", [Fake(boom=True), Fake(status=403), Fake(status=500), Fake([release("v1.0.0")])]
)
def test_failures_are_silent_and_not_retried_every_tick(
    client: TestClient, fake: Fake, caplog: pytest.LogCaptureFixture
) -> None:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    client.put("/api/settings/update-check", json={"enabled": True})
    if fake.status == 200 and not fake.boom:
        fake.body = b"{broken"  # malformed JSON
    with caplog.at_level(logging.WARNING):
        assert uc.check_if_due(engine, fake, NOW, "0.7.0")
    assert "update check failed" in caplog.text
    assert client.get("/api/update").json() == {"notice": None, "last": None}
    assert not uc.check_if_due(engine, fake, NOW + timedelta(minutes=1), "0.7.0")
    assert len(fake.calls) == 1


def test_failure_keeps_previous_notice(client: TestClient) -> None:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    client.put("/api/settings/update-check", json={"enabled": True})
    uc.check_if_due(engine, Fake([release("v9.0.0")]), NOW, "0.7.0")
    uc.check_if_due(engine, Fake(boom=True), NOW + timedelta(days=1), "0.7.0")
    assert client.get("/api/update").json()["notice"]["version"] == "9.0.0"


def test_running_version_is_newer_than_cache_hides_notice(client: TestClient) -> None:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    client.put("/api/settings/update-check", json={"enabled": True})
    uc.check_if_due(engine, Fake([release("v9.0.0")]), NOW, "0.7.0")
    assert uc.pending_notice(engine, "9.0.0") is None  # user updated since


def test_urllib_transport_sends_no_identifier_beyond_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[Any, float]] = []

    class R:
        status = 200

        def __enter__(self) -> R:
            return self

        def __exit__(self, *a: object) -> None: ...

        def read(self, n: int) -> bytes:
            return b"[]"

    def fake_open(req: object, timeout: float) -> R:
        seen.append((req, timeout))
        return R()

    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    assert uc.urllib_transport(uc.API_URL, 5.0) == (200, b"[]")
    req, timeout = seen[0]
    assert timeout == 5.0
    assert set(req.headers) == {"Accept", "User-agent"}
    assert req.data is None
