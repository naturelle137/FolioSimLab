"""Opt-in update check against the GitHub Releases API (off by default, notice only).

When the user enables it, at most once per day one ``GET`` goes to
``https://api.github.com/repos/naturelle137/FolioSimLab/releases``. The request carries no
identifier: only the generic ``User-Agent: FolioSimLab/<version>`` GitHub requires. This module
only checks and notifies (installing is ``app/updater.py``, on a click or the opt-in automatic
update); the UI shows the version, the release notes and a link to the release page. Offline,
HTTP and parse errors fail silently with one log line; the timeout is bounded.
While disabled no request is ever made.

Versions: Semantic Versioning 2.0.0 (https://semver.org/#spec-item-11 for pre-release
ordering). The running version is written PEP 440 (``0.7.0a0``), release tags semver
(``v0.7.0-alpha``); both normalise to the same form (``a0`` == ``-alpha``, ``a1`` == ``-alpha.1``).
Pre-releases are offered only when the running version is itself a pre-release.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab import __version__

log = logging.getLogger(__name__)

SETTING_KEY = "update_check"
REPO = "naturelle137/FolioSimLab"
API_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=20"
RELEASE_URL_PREFIX = f"https://github.com/{REPO}/"
TIMEOUT_SECONDS = 5.0
INTERVAL = timedelta(days=1)
EXCERPT_CHARS = 4000  # the CHANGELOG section of the release, shown in the UI

# (url, timeout) -> (HTTP status, body); raises OSError when unreachable.
Transport = Callable[[str, float], tuple[int, bytes]]

_VERSION = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)"
    r"(?:-([0-9A-Za-z.-]+)|(a|b|rc)(\d+))?(?:\+[0-9A-Za-z.-]+)?$"
)
_PEP440_NAMES = {"a": "alpha", "b": "beta", "rc": "rc"}

PreKey = tuple[tuple[int, int, str], ...]


@dataclass(frozen=True)
class Version:
    core: tuple[int, int, int]
    pre: tuple[str, ...] = ()  # empty: a final release

    @property
    def is_prerelease(self) -> bool:
        return bool(self.pre)

    def _key(self) -> tuple[tuple[int, int, int], int, PreKey]:
        # A final release sorts after every pre-release of the same core.
        ids = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in self.pre)
        return self.core, 0 if self.pre else 1, ids

    def __lt__(self, other: Version) -> bool:
        return self._key() < other._key()

    def __str__(self) -> str:
        base = ".".join(map(str, self.core))
        return f"{base}-{'.'.join(self.pre)}" if self.pre else base


def parse_version(raw: str) -> Version | None:
    m = _VERSION.match(raw.strip())
    if m is None:
        return None
    major, minor, patch, semver_pre, pep_name, pep_num = m.groups()
    pre: tuple[str, ...] = ()
    if semver_pre:
        pre = tuple(semver_pre.split("."))
        if any(not p for p in pre):
            return None
    elif pep_name:
        pre = (_PEP440_NAMES[pep_name],) + ((pep_num.lstrip("0"),) if int(pep_num) else ())
    return Version((int(major), int(minor), int(patch)), pre)


def is_newer(candidate: str, running: str) -> bool:
    c, r = parse_version(candidate), parse_version(running)
    return c is not None and r is not None and r < c


@dataclass(frozen=True)
class UpdateState:
    enabled: bool = False
    last_checked: str | None = None
    latest: dict[str, Any] | None = None  # version, url, notes, assets (name -> url)
    dismissed: str | None = None
    auto: bool = False  # install a newer release without asking (needs ``enabled``)


def load_state(engine: Engine) -> UpdateState:
    with engine.connect() as c:
        row = c.execute(
            text("SELECT value FROM setting WHERE key = :k"), {"k": SETTING_KEY}
        ).first()
    if row is None:
        return UpdateState()
    d = json.loads(row[0])
    return UpdateState(
        bool(d.get("enabled", False)),
        d.get("last_checked"),
        d.get("latest"),
        d.get("dismissed"),
        bool(d.get("auto", False)),
    )


def save_state(engine: Engine, s: UpdateState) -> None:
    value = json.dumps(
        {
            "enabled": s.enabled,
            "last_checked": s.last_checked,
            "latest": s.latest,
            "dismissed": s.dismissed,
            "auto": s.auto,
        }
    )
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": SETTING_KEY, "v": value},
        )


def urllib_transport(url: str, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(  # noqa: S310 - fixed https URL
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"FolioSimLab/{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            return r.status, r.read(2_000_000)
    except urllib.error.HTTPError as e:
        return e.code, b""


def newest_release(releases: Any, running: str) -> dict[str, Any] | None:
    """The newest eligible release newer than ``running``, or ``None``."""
    run = parse_version(running)
    if run is None or not isinstance(releases, list):
        return None
    best: tuple[Version, dict[str, Any]] | None = None
    for rel in releases:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        v = parse_version(str(rel.get("tag_name", "")))
        url = str(rel.get("html_url", ""))
        if v is None or not url.startswith(RELEASE_URL_PREFIX):
            continue
        if (v.is_prerelease or rel.get("prerelease")) and not run.is_prerelease:
            continue
        if run < v and (best is None or best[0] < v):
            best = (v, rel)
    if best is None:
        return None
    v, rel = best
    return {
        "version": str(v),
        "url": str(rel["html_url"]),
        "notes": excerpt(rel.get("body")),
        "assets": assets_of(rel.get("assets")),
    }


def assets_of(assets: Any) -> dict[str, str]:
    """``name -> browser_download_url``; the updater decides which URLs it trusts."""
    out: dict[str, str] = {}
    for a in assets if isinstance(assets, list) else []:
        if isinstance(a, dict) and isinstance(a.get("name"), str):
            out[a["name"]] = str(a.get("browser_download_url", ""))
    return out


def excerpt(body: Any) -> str:
    s = body.strip() if isinstance(body, str) else ""
    return s if len(s) <= EXCERPT_CHARS else s[:EXCERPT_CHARS].rstrip() + "…"


def is_due(s: UpdateState, now: datetime) -> bool:
    if not s.enabled:
        return False
    if s.last_checked is None:
        return True
    try:
        return now - datetime.fromisoformat(s.last_checked) >= INTERVAL
    except ValueError:
        return True


def check_if_due(
    engine: Engine,
    transport: Transport = urllib_transport,
    now: datetime | None = None,
    running: str = __version__,
) -> bool:
    """Query GitHub if enabled and the last attempt is a day old. Returns whether it asked."""
    now = now or datetime.now(UTC)
    s = load_state(engine)
    if not is_due(s, now):
        return False
    latest = s.latest
    try:
        status, body = transport(API_URL, TIMEOUT_SECONDS)
        if status != 200:
            raise ValueError(f"HTTP {status}")
        latest = newest_release(json.loads(body), running)
    except (OSError, ValueError) as exc:  # json errors are ValueError; offline is OSError
        log.warning("update check failed: %s", type(exc).__name__)
    # A failed attempt also counts, so an offline machine is not retried every tick.
    save_state(engine, UpdateState(True, now.isoformat(), latest, s.dismissed))
    return True


def pending_notice(engine: Engine, running: str = __version__) -> dict[str, Any] | None:
    """The notice to show: enabled, newer than running, not dismissed."""
    s = load_state(engine)
    if not s.enabled or s.latest is None or s.dismissed == s.latest.get("version"):
        return None
    return s.latest if is_newer(s.latest["version"], running) else None
