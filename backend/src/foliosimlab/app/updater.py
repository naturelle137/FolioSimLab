"""One-click self-update: download, verify, back up, swap, restart, roll back.

Flow (``Updater.run``): ask the GitHub releases API for the newest release, pick the asset for
this installation, download ``SHA256SUMS`` and the asset over HTTPS from ``github.com`` (a
redirect may only end on ``github.com`` or ``*.githubusercontent.com``, HTTPS), compare the
SHA-256, take a data backup, unpack next to the installation and stop. **Nothing from the
download is executed or imported before the checksum matched**; unpacking only writes files
(tar ``data`` filter, zip names checked). The checksum file comes from the same release, so it
catches corrupt or truncated downloads and a swapped asset, not a compromised release.

The swap happens after the server has shut down (``Updater.finish``): the program is renamed
to ``<name>.old`` (kept for one release, ``Zurück zur vorherigen Version``), the staged copy is
renamed into place, ``data/`` of a portable install moves along, then the app restarts: by
``exec`` normally, by exit code 75 under systemd (``Restart=on-failure`` restarts it), by a
small batch script on Windows (a running ``.exe`` cannot be renamed; that path is not covered
by CI). A failed swap puts everything back and the old version restarts with the reason.

Safety net: the first start of the new version is recorded in ``update/pending.json`` and
cleared when the server is up. A second start while it is still there means the new version
did not come up: the previous program and the pre-update data backup are restored.

Supported: Linux AppImage and tar.gz, Windows portable zip. Windows installer, macOS dmg and
a development checkout only get a download link (``manual_reason``).
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import logging
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import Engine

from foliosimlab import __version__
from foliosimlab.app import updatecheck as uc
from foliosimlab.app.backup import BackupError, create_backup, restore_backup
from foliosimlab.app.paths import PORTABLE_FLAG, app_base_dir

log = logging.getLogger(__name__)

RESTART_EXIT_CODE = 75  # EX_TEMPFAIL; systemd ``Restart=on-failure`` restarts the service
CHECKSUMS = "SHA256SUMS"
STATE_DIR = "update"
MAX_ASSET_BYTES = 1_500_000_000
MAX_CHECKSUM_BYTES = 1_000_000
DOWNLOAD_TIMEOUT = 30.0
EXE_NAME = "FolioSimLab"


class UpdateError(Exception):
    """Update problem; ``key`` is a message key for the UI (``update.error.<key>``)."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key = key
        self.detail = detail


# -- origin policy -------------------------------------------------------------------------


def is_release_url(url: str) -> bool:
    """Initial download URL: HTTPS, ``github.com``, a release download of this repository."""
    p = urlparse(url)
    path = p.path
    return (
        p.scheme == "https"
        and p.hostname == "github.com"
        and p.port is None
        and not p.username
        and path.startswith(f"/{uc.REPO}/releases/download/")
        and ".." not in path
        and "%" not in path
        and "\\" not in path
    )


def is_redirect_ok(url: str) -> bool:
    """GitHub serves release assets from its CDN: only HTTPS on GitHub's own domains."""
    p = urlparse(url)
    host = p.hostname or ""
    return p.scheme == "https" and (host == "github.com" or host.endswith(".githubusercontent.com"))


@dataclass(frozen=True)
class Policy:
    initial: Callable[[str], bool] = is_release_url
    redirect: Callable[[str], bool] = is_redirect_ok


# (url, destination, max bytes, redirect policy) -> None; raises OSError / http errors.
Download = Callable[[str, Path, int, Callable[[str], bool]], None]


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, ok: Callable[[str], bool]) -> None:
        self.ok = ok

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not self.ok(newurl):
            raise urllib.error.URLError(f"redirect refused: {urlparse(newurl).hostname}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_download(url: str, dest: Path, limit: int, redirect_ok: Callable[[str], bool]) -> None:
    """Stream ``url`` to ``dest``; a short or oversized body is an error."""
    opener = urllib.request.build_opener(_Redirects(redirect_ok))
    req = urllib.request.Request(url, headers={"User-Agent": f"FolioSimLab/{__version__}"})  # noqa: S310
    try:
        with opener.open(req, timeout=DOWNLOAD_TIMEOUT) as r, dest.open("wb") as out:
            if r.status != 200:
                raise OSError(f"HTTP {r.status}")
            expected = r.headers.get("Content-Length")
            total = 0
            while chunk := r.read(1 << 20):
                total += len(chunk)
                if total > limit:
                    raise OSError("download too large")
                out.write(chunk)
    except http.client.HTTPException as exc:  # IncompleteRead and friends
        raise OSError(type(exc).__name__) from exc
    except urllib.error.HTTPError as exc:
        raise OSError(f"HTTP {exc.code}") from exc
    if expected is not None and total != int(expected):
        raise OSError(f"truncated: {total} of {expected} bytes")


def parse_checksums(text: str) -> dict[str, str]:
    """``sha256sum`` output: ``<64 hex>  <name>`` or ``<64 hex> *<name>``."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        digest, _, name = line.strip().partition(" ")
        name = name.lstrip(" *")
        if len(digest) == 64 and name and all(c in "0123456789abcdefABCDEF" for c in digest):
            out[name] = digest.lower()
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


# -- what can be updated -------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """The installation to replace. ``mode`` is ``appimage``, ``dir`` or ``manual``."""

    mode: str
    path: Path | None = None  # the AppImage file, or the program directory
    asset_suffix: str | None = None
    manual_reason: str | None = None  # message key suffix, ``update.manual.<reason>``


def detect_target(
    env: Mapping[str, str] | None = None,
    *,
    frozen: bool | None = None,
    platform: str | None = None,
    base_dir: Path | None = None,
) -> Target:
    env = os.environ if env is None else env
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    platform = sys.platform if platform is None else platform
    base = app_base_dir() if base_dir is None else base_dir
    if not frozen:
        return Target("manual", manual_reason="dev")
    target: Target
    appimage = env.get("APPIMAGE")
    if platform.startswith("linux") and appimage and Path(appimage).is_file():
        target = Target("appimage", Path(appimage), "-linux-x64.AppImage")
    elif platform.startswith("linux"):
        target = Target("dir", base, "-linux-x64.tar.gz")
    elif platform == "win32" and (base / PORTABLE_FLAG).is_file():
        target = Target("dir", base, "-windows-x64-portable.zip")
    elif platform == "win32":
        return Target("manual", manual_reason="installer")
    elif platform == "darwin":
        return Target("manual", manual_reason="dmg")
    else:
        return Target("manual", manual_reason="platform")
    assert target.path is not None
    if not os.access(target.path.parent, os.W_OK):
        return Target("manual", manual_reason="readonly")
    return target


# -- state files ---------------------------------------------------------------------------


def state_dir(data_dir: Path) -> Path:
    return data_dir / STATE_DIR


def _read(path: Path) -> dict[str, Any] | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _write(path: Path, d: dict[str, Any] | None) -> None:
    if d is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def record_last(data_dir: Path, ok: bool, version: str, key: str = "", detail: str = "") -> None:
    _write(
        state_dir(data_dir) / "last.json",
        {
            "ok": ok, "version": version, "key": key, "detail": detail,
            "at": datetime.now(UTC).isoformat(),
        },
    )  # fmt: skip


# -- swapping ------------------------------------------------------------------------------


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


@dataclass(frozen=True)
class Plan:
    """Put ``other`` where ``target`` is and park ``target`` as ``slot``."""

    kind: str  # update | rollback
    mode: str  # appimage | dir
    target: Path
    other: Path
    slot: Path
    carry: tuple[str, ...]  # entries of a program directory that move along (``data``)
    from_version: str
    to_version: str
    exe: str  # file name of the executable inside a program directory

    def launch_path(self) -> Path:
        return self.target if self.mode == "appimage" else self.target / self.exe


def swap(plan: Plan) -> None:
    """Rename-based swap; on any failure everything is put back and the error is raised."""
    target, other, slot = plan.target, plan.other, plan.slot
    if not other.exists():
        raise UpdateError("swap_failed", f"missing {other.name}")
    moved: list[str] = []
    try:
        if slot.exists():
            _remove(slot)
        if plan.mode == "dir":
            for name in plan.carry:
                if (target / name).exists():
                    if (other / name).exists():
                        _remove(other / name)
                    os.replace(target / name, other / name)
                    moved.append(name)
        os.replace(target, slot)
        try:
            os.replace(other, target)
        except OSError:
            os.replace(slot, target)
            raise
    except OSError as exc:
        for name in moved:
            if (other / name).exists() and not (target / name).exists():
                with contextlib.suppress(OSError):
                    os.replace(other / name, target / name)
        raise UpdateError("swap_failed", str(exc)) from exc


def _windows_script(plan: Plan, pid: int, args: list[str]) -> str:
    def q(p: Path) -> str:
        return f'"{p}"'

    t, o, s = q(plan.target), q(plan.other), q(plan.slot)
    carry = "".join(
        f'if exist "{plan.target / n}" move "{plan.target / n}" "{plan.other / n}" >nul\r\n'
        for n in plan.carry
    )
    undo = "".join(
        f'if exist "{plan.other / n}" move "{plan.other / n}" "{plan.target / n}" >nul\r\n'
        for n in plan.carry
    )
    launch = f'start "" {q(plan.launch_path())} {" ".join(args)}\r\n'
    # the old version restarts on failure, the new one otherwise
    return (
        "@echo off\r\n"
        ":wait\r\n"
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul\r\n'
        "if not errorlevel 1 (timeout /t 1 /nobreak >nul & goto wait)\r\n"
        f"if exist {s} rmdir /s /q {s}\r\n" + carry + f"move {t} {s} >nul || goto fail\r\n"
        f"move {o} {t} >nul || (move {s} {t} >nul & goto fail)\r\n" + launch + "exit /b 0\r\n"
        ":fail\r\n" + undo + launch + "exit /b 1\r\n"
    )


# -- the updater ---------------------------------------------------------------------------


@dataclass
class Status:
    phase: str = "idle"  # idle | downloading | verifying | backup | staging | restarting | failed
    version: str | None = None
    key: str | None = None
    detail: str = ""


@dataclass
class Updater:
    engine: Engine
    data_dir: Path
    transport: uc.Transport = uc.urllib_transport
    download: Download = urllib_download
    policy: Policy = field(default_factory=Policy)
    target: Target = field(default_factory=detect_target)
    running: str = __version__
    env: Mapping[str, str] = field(default_factory=lambda: os.environ)
    status: Status = field(default_factory=Status)
    launch_args: list[str] = field(default_factory=list)  # set by the launcher
    stop_hooks: list[Callable[[], None]] = field(default_factory=list)
    plan: Plan | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None

    # -- queries
    @property
    def installable(self) -> bool:
        return self.target.mode != "manual"

    def busy(self) -> bool:
        return self.status.phase not in ("idle", "failed")

    def last(self) -> dict[str, Any] | None:
        return _read(state_dir(self.data_dir) / "last.json")

    def acknowledge(self) -> None:
        _write(state_dir(self.data_dir) / "last.json", None)

    def previous(self) -> dict[str, Any] | None:
        """The release one step back, if its program is still there and is not running."""
        p = _read(state_dir(self.data_dir) / "previous.json")
        if p is None or p.get("to_version") != self.running or not self.installable:
            return None
        return p if Path(p["slot"]).exists() else None

    # -- install
    def start(self) -> None:
        """Run the update in a background thread (the UI polls ``status``)."""
        with self._lock:
            if self.busy():
                raise UpdateError("busy")
            if not self.installable:
                raise UpdateError("not_installable", self.target.manual_reason or "")
            self.status = Status("downloading")
            self._thread = threading.Thread(target=self._thread_main, name="updater", daemon=True)
            self._thread.start()

    def _thread_main(self) -> None:
        try:
            self.run()
        except Exception:  # never leave the UI waiting
            log.exception("update failed")
            self._fail(UpdateError("unexpected"))

    def _fail(self, exc: UpdateError) -> None:
        version = self.status.version or ""
        self.status = Status("failed", version, exc.key, exc.detail)
        record_last(self.data_dir, False, version, exc.key, exc.detail)
        log.warning("update failed: %s", exc)

    def run(self) -> bool:
        """Download, verify, back up and stage. True: staged, restart requested."""
        try:
            self._run()
        except UpdateError as exc:
            self._fail(exc)
            return False
        return True

    def _release(self) -> dict[str, Any]:
        try:
            status, body = self.transport(uc.API_URL, uc.TIMEOUT_SECONDS)
            if status != 200:
                raise UpdateError("no_release", f"HTTP {status}")
            rel = uc.newest_release(json.loads(body), self.running)
        except (OSError, ValueError) as exc:
            raise UpdateError("no_release", type(exc).__name__) from exc
        if rel is None:
            raise UpdateError("no_release")
        return rel

    def _fetch(self, url: str, dest: Path, limit: int) -> None:
        if not self.policy.initial(url):
            raise UpdateError("bad_origin", urlparse(url).hostname or "")
        try:
            self.download(url, dest, limit, self.policy.redirect)
        except (OSError, http.client.HTTPException) as exc:
            dest.unlink(missing_ok=True)
            raise UpdateError("download_failed", str(exc)) from exc

    def _run(self) -> None:
        t = self.target
        if t.mode == "manual" or t.path is None or t.asset_suffix is None:
            raise UpdateError("not_installable", t.manual_reason or "")
        rel = self._release()
        version = rel["version"]
        self.status = Status("downloading", version)
        assets: dict[str, str] = rel.get("assets") or {}
        names = [n for n in assets if n.startswith("FolioSimLab-") and n.endswith(t.asset_suffix)]
        if len(names) != 1:
            raise UpdateError("no_asset", t.asset_suffix)
        name = names[0]
        if CHECKSUMS not in assets:
            raise UpdateError("no_checksums")
        work = state_dir(self.data_dir) / "downloads" / version
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            sums = work / CHECKSUMS
            self._fetch(assets[CHECKSUMS], sums, MAX_CHECKSUM_BYTES)
            archive = work / (name + ".part")
            self._fetch(assets[name], archive, MAX_ASSET_BYTES)
            if shutil.disk_usage(t.path.parent).free < 2 * archive.stat().st_size:
                raise UpdateError("disk_full", str(t.path.parent))
            self.status = Status("verifying", version)
            expected = parse_checksums(sums.read_text(encoding="utf-8", errors="replace")).get(name)
            if expected is None:
                raise UpdateError("checksum_missing", name)
            if sha256_file(archive) != expected:
                archive.unlink(missing_ok=True)
                raise UpdateError("checksum_mismatch", name)
            final = work / name
            os.replace(archive, final)

            self.status = Status("backup", version)
            try:
                backup = create_backup(self.data_dir, label="pre-update")
            except (BackupError, OSError) as exc:
                raise UpdateError("backup_failed", str(exc)) from exc

            self.status = Status("staging", version)
            staged = self._stage(final, t)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        slot = t.path.with_name(t.path.name + ".old")
        carry = ("data",) if t.mode == "dir" else ()
        self.plan = Plan(
            "update", t.mode, t.path, staged, slot, carry, self.running, version, self._exe()
        )
        _write(
            state_dir(self.data_dir) / "pending.json",
            {"plan": _plan_json(self.plan), "backup": backup.name, "started": False},
        )
        self.status = Status("restarting", version)
        self.request_restart()

    def _exe(self) -> str:
        return Path(sys.executable).name if getattr(sys, "frozen", False) else EXE_NAME

    def _stage(self, archive: Path, t: Target) -> Path:
        assert t.path is not None
        new = t.path.with_name(t.path.name + ".new")
        scratch = t.path.with_name(f".{t.path.name}.stage")
        for p in (new, scratch):
            if p.exists():
                _remove(p)
        try:
            if t.mode == "appimage":
                shutil.copyfile(archive, new)
                new.chmod(0o755)
                return new
            scratch.mkdir()
            try:
                extract(archive, scratch)
            except (tarfile.TarError, zipfile.BadZipFile, OSError, ValueError) as exc:
                raise UpdateError("extract_failed", str(exc)) from exc
            roots = [p for p in scratch.iterdir()]
            root = roots[0] if len(roots) == 1 and roots[0].is_dir() else None
            exe = self._exe()
            if root is None or not (root / exe).is_file():
                raise UpdateError("extract_failed", f"{exe} not found")
            flag = root / PORTABLE_FLAG  # keep the data location of this installation
            if (t.path / PORTABLE_FLAG).is_file():
                flag.touch()
            else:
                flag.unlink(missing_ok=True)
            os.replace(root, new)
            return new
        except UpdateError:
            if new.exists():
                _remove(new)
            raise
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    # -- rollback
    def rollback(self) -> None:
        """Restore the pre-update data and the previous program on the next restart."""
        prev = self.previous()
        if prev is None:
            raise UpdateError("no_previous")
        if self.busy():
            raise UpdateError("busy")
        archive = self.data_dir / "backups" / str(prev.get("backup", ""))
        if not archive.is_file():
            raise UpdateError("no_backup", str(prev.get("backup", "")))
        try:
            restore_backup(self.engine, self.data_dir, archive)
        except (BackupError, OSError) as exc:
            raise UpdateError("backup_failed", str(exc)) from exc
        base = prev["plan"]
        self.plan = Plan(
            "rollback", base["mode"], Path(base["target"]), Path(base["slot"]),
            Path(base["target"]).with_name(Path(base["target"]).name + ".rolled"),
            tuple(base["carry"]), self.running, str(base["from_version"]), base["exe"],
        )  # fmt: skip
        _write(state_dir(self.data_dir) / "previous.json", None)
        self.status = Status("restarting", str(base["from_version"]))
        self.request_restart()

    # -- restart
    def request_restart(self) -> None:
        for hook in list(self.stop_hooks):
            try:
                hook()
            except Exception:
                log.exception("stop hook failed")

    def finish(self, rc: int) -> int:
        """After the server stopped: swap if requested, then restart. Returns the exit code."""
        plan = self.plan
        if plan is None:
            return rc
        self.plan = None
        return execute(plan, self.data_dir, self.launch_args, self.env)

    # -- auto
    def auto_due(self) -> bool:
        s = uc.load_state(self.engine)
        if not (s.enabled and s.auto and self.installable and not self.busy()) or s.latest is None:
            return False
        v = s.latest.get("version", "")
        if not uc.is_newer(v, self.running):
            return False
        last = self.last()
        return not (last is not None and not last.get("ok") and last.get("version") == v)

    def auto_if_due(self) -> bool:
        if not self.auto_due():
            return False
        try:
            self.start()
        except UpdateError:
            return False
        return True


def _plan_json(p: Plan) -> dict[str, Any]:
    d = asdict(p)
    for k in ("target", "other", "slot"):
        d[k] = str(d[k])
    d["carry"] = list(p.carry)
    return d


def extract(archive: Path, dest: Path) -> None:
    """Unpack without executing anything; escaping names and links are refused."""
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                parts = PurePosixPath(n.replace("\\", "/")).parts
                if n.startswith(("/", "\\")) or ".." in parts or (parts and ":" in parts[0]):
                    raise ValueError(f"unsafe path in archive: {n}")
            z.extractall(dest)  # noqa: S202 - names checked above
    else:
        with tarfile.open(archive, "r:*") as t:
            t.extractall(dest, filter="data")


def _relaunch_env(env: Mapping[str, str]) -> dict[str, str]:
    out = dict(env)
    out["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # the new bundle must not reuse our unpack dir
    return out


def execute(
    plan: Plan, data_dir: Path, args: list[str], env: Mapping[str, str], *, note: bool = True
) -> int:
    """Swap and restart. Exit code to return when the process should end (never on exec)."""
    systemd = bool(env.get("INVOCATION_ID")) and sys.platform != "win32"
    pending = state_dir(data_dir) / "pending.json"
    if sys.platform == "win32" and plan.mode == "dir":
        script = state_dir(data_dir) / "swap.cmd"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(_windows_script(plan, os.getpid(), args), encoding="utf-8")
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        subprocess.Popen(["cmd", "/c", str(script)], creationflags=flags, close_fds=True)  # noqa: S603, S607
        return 0
    try:
        swap(plan)
    except UpdateError as exc:
        record_last(data_dir, False, plan.to_version, exc.key, exc.detail)
        _write(pending, None)
        with contextlib.suppress(OSError):
            _remove(plan.other)
        log.warning("update swap failed: %s", exc)
    else:
        if plan.kind == "rollback":
            with contextlib.suppress(OSError):
                _remove(plan.slot)
            if note:
                record_last(data_dir, True, plan.to_version, "rolled_back")
    if systemd:
        return RESTART_EXIT_CODE
    exe = plan.launch_path()
    try:
        os.execve(exe, [str(exe), *args], _relaunch_env(env))  # noqa: S606
    except OSError as exc:
        log.error("restart failed: %s", exc)
        return 1


# -- startup -------------------------------------------------------------------------------


def startup_guard(data_dir: Path, running: str, env: Mapping[str, str] | None = None) -> int | None:
    """Call before serving. Returns an exit code if the process must end now, else ``None``.

    The first start after an update is marked; a second start while the mark is still there
    means the new version never came up and the previous version is brought back.
    """
    pending_path = state_dir(data_dir) / "pending.json"
    pending = _read(pending_path)
    if pending is None:
        return None
    plan = pending.get("plan", {})
    to, frm = plan.get("to_version"), plan.get("from_version")
    if running == frm and running != to:  # the swap never happened
        _write(pending_path, None)
        with contextlib.suppress(OSError, KeyError):
            _remove(Path(plan["other"]))
        record_last(data_dir, False, str(to), "swap_failed", "not applied")
        return None
    if running != to:
        _write(pending_path, None)
        return None
    if not pending.get("started"):
        pending["started"] = True
        _write(pending_path, pending)
        return None
    # second start without confirmation: go back
    log.error("version %s did not come up; rolling back to %s", to, frm)
    archive = data_dir / "backups" / str(pending.get("backup", ""))
    if archive.is_file():
        from foliosimlab.app.db import make_engine

        engine = make_engine(data_dir)
        try:
            restore_backup(engine, data_dir, archive)
        except (BackupError, OSError):
            log.exception("data restore after failed update failed")
        finally:
            engine.dispose()
    back = Plan(
        "rollback", plan["mode"], Path(plan["target"]), Path(plan["slot"]),
        Path(plan["target"] + ".rolled"), tuple(plan["carry"]), str(to), str(frm), plan["exe"],
    )  # fmt: skip
    _write(pending_path, None)
    _write(state_dir(data_dir) / "previous.json", None)
    record_last(data_dir, False, str(to), "startup_failed", f"back to {frm}")
    return execute(back, data_dir, [], os.environ if env is None else env, note=False)


def confirm_started(data_dir: Path, running: str) -> None:
    """The server is up: the update is final and ``Zurück`` becomes available."""
    pending_path = state_dir(data_dir) / "pending.json"
    pending = _read(pending_path)
    if pending is None or pending.get("plan", {}).get("to_version") != running:
        return
    plan = pending["plan"]
    _write(pending_path, None)
    _write(
        state_dir(data_dir) / "previous.json",
        {
            "plan": plan, "slot": plan["slot"], "to_version": running,
            "version": plan["from_version"], "backup": pending.get("backup"),
        },
    )  # fmt: skip
    record_last(data_dir, True, running, "updated", str(plan.get("from_version")))
