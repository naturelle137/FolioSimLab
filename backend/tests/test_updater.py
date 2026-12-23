"""Self-update against a local fake release server: success, checksum mismatch, interrupted
download, swap failure, rollback. No network, nothing from a download is run."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tarfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app import updatecheck as uc
from foliosimlab.app import updater as up
from foliosimlab.app.db import make_engine
from foliosimlab.app.server import create_app

OLD, NEW = "1.0.0", "1.1.0"
ASSET = f"FolioSimLab-{NEW}-linux-x64.tar.gz"
APPIMAGE = f"FolioSimLab-{NEW}-linux-x64.AppImage"


def tarball(
    exe: bytes = b"new-program", extra: dict[str, bytes] | None = None, flag: bool = True
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        files = {"FolioSimLab/FolioSimLab": exe, **(extra or {})}
        if flag:
            files["FolioSimLab/portable.flag"] = b""
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@dataclass
class Server:
    base: str
    files: dict[str, bytes] = field(default_factory=dict)
    truncate: set[str] = field(default_factory=set)
    redirect: dict[str, str] = field(default_factory=dict)
    hits: list[str] = field(default_factory=list)

    def publish(
        self, name: str, data: bytes, *, listed: bool = True, digest: str | None = None
    ) -> None:
        self.files[name] = data
        if listed:
            self.files[up.CHECKSUMS] = self.files.get(up.CHECKSUMS, b"") + (
                f"{digest or hashlib.sha256(data).hexdigest()}  {name}\n".encode()
            )


@pytest.fixture
def server() -> Iterator[Server]:
    holder: dict[str, Server] = {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            s, name = holder["s"], self.path.rsplit("/", 1)[-1]
            s.hits.append(name)
            if name in s.redirect:
                self.send_response(302)
                self.send_header("Location", s.redirect[name])
                self.end_headers()
                return
            if name not in s.files:
                self.send_error(404)
                return
            data = s.files[name]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[: len(data) // 2] if name in s.truncate else data)
            self.wfile.flush()
            self.close_connection = True

        def log_message(self, *a: Any) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    s = Server(f"http://127.0.0.1:{httpd.server_port}/dl/")
    holder["s"] = s
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield s
    httpd.shutdown()


@pytest.fixture
def install(tmp_path: Path) -> Path:
    """A portable installation: program dir with data inside."""
    prog = tmp_path / "apps" / "FolioSimLab"
    prog.mkdir(parents=True)
    (prog / "FolioSimLab").write_bytes(b"old-program")
    (prog / "portable.flag").touch()
    return prog


class Env:
    def __init__(self, server: Server, install: Path, mode: str = "dir") -> None:
        self.server, self.prog = server, install
        self.data_dir = install / "data"
        self.app = create_app(self.data_dir)
        self.engine = self.app.state.engine
        suffix = "-linux-x64.tar.gz" if mode == "dir" else "-linux-x64.AppImage"
        self.target = up.Target(mode, install, suffix)
        self.release = {"tag_name": f"v{NEW}", "body": "Changes", "prerelease": False}
        self.release["html_url"] = uc.RELEASE_URL_PREFIX + f"releases/tag/v{NEW}"
        self.calls = 0

    def transport(self, url: str, timeout: float) -> tuple[int, bytes]:
        assets = [
            {"name": n, "browser_download_url": self.server.base + n} for n in self.server.files
        ]
        return 200, json.dumps([{**self.release, "assets": assets}]).encode()

    def updater(self, running: str = OLD, env: dict[str, str] | None = None) -> up.Updater:
        local = lambda u: u.startswith(self.server.base)  # noqa: E731
        return up.Updater(
            self.engine, self.data_dir, transport=self.transport,
            policy=up.Policy(local, local), target=self.target, running=running,
            env=env or {},
        )  # fmt: skip

    def backups(self) -> list[Path]:
        return sorted((self.data_dir / "backups").glob("*pre-update*"))


@pytest.fixture
def env(server: Server, install: Path) -> Env:
    return Env(server, install)


@pytest.fixture
def execs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []

    def fake(path: Any, argv: list[str], environ: dict[str, str]) -> None:
        calls.append((Path(path), argv, environ))
        raise OSError("exec stubbed")

    monkeypatch.setattr(os, "execve", fake)
    monkeypatch.setattr(sys, "platform", "linux")
    return calls


def test_success_stages_then_swaps_after_shutdown_and_restarts(
    env: Env, server: Server, execs: list[tuple[Any, ...]]
) -> None:
    server.publish(ASSET, tarball(extra={"FolioSimLab/_internal/lib.so": b"lib"}))
    u = env.updater()
    u.launch_args = ["desktop", "--port", "8765", "--headless"]
    stopped: list[int] = []
    u.stop_hooks.append(lambda: stopped.append(1))
    assert u.run()
    assert stopped == [1] and u.status.phase == "restarting" and u.status.version == NEW
    # staged and backed up, but the running program is untouched until the server is down
    assert (env.prog / "FolioSimLab").read_bytes() == b"old-program"
    assert (env.prog.parent / "FolioSimLab.new" / "FolioSimLab").read_bytes() == b"new-program"
    assert len(env.backups()) == 1
    assert not (env.data_dir / "update" / "downloads" / NEW).exists()

    assert u.finish(0) == 1  # exec stubbed to fail -> exit code 1
    target, argv, environ = execs[0]
    assert target == env.prog / "FolioSimLab"
    assert argv[1:] == ["desktop", "--port", "8765", "--headless"]
    assert environ["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert (env.prog / "FolioSimLab").read_bytes() == b"new-program"
    assert (env.prog / "_internal" / "lib.so").read_bytes() == b"lib"
    assert (env.prog / "portable.flag").is_file()
    assert (env.prog.parent / "FolioSimLab.old" / "FolioSimLab").read_bytes() == b"old-program"
    assert (env.prog / "data" / "foliosimlab.sqlite").is_file()  # data moved along
    assert not (env.prog.parent / "FolioSimLab.new").exists()


def test_confirm_then_rollback_restores_program_and_data(
    env: Env, server: Server, execs: list[tuple[Any, ...]]
) -> None:
    server.publish(ASSET, tarball())
    u = env.updater()
    assert u.run()
    u.finish(0)
    assert up._read(env.data_dir / "update" / "pending.json") is not None
    with env.engine.begin() as c:  # written by the new version
        c.execute(text("INSERT INTO setting (key, value) VALUES ('marker', '1')"))

    up.confirm_started(env.data_dir, NEW)
    assert up._read(env.data_dir / "update" / "pending.json") is None
    last = up._read(env.data_dir / "update" / "last.json")
    assert last is not None and last["ok"] and last["key"] == "updated"

    new = env.updater(running=NEW)
    prev = new.previous()
    assert prev is not None and prev["version"] == OLD
    assert env.updater(running=OLD).previous() is None  # only from the new version
    new.rollback()
    assert new.status.phase == "restarting"
    new.finish(0)
    assert (env.prog / "FolioSimLab").read_bytes() == b"old-program"
    assert (env.prog / "data" / "foliosimlab.sqlite").is_file()
    assert not (env.prog.parent / "FolioSimLab.old").exists()
    assert not (env.prog.parent / "FolioSimLab.rolled").exists()
    with make_engine(env.prog / "data").connect() as c:
        assert c.execute(text("SELECT 1 FROM setting WHERE key = 'marker'")).first() is None
    assert env.updater(running=NEW).previous() is None  # one release only
    assert execs[-1][0] == env.prog / "FolioSimLab"


def test_checksum_mismatch_changes_nothing(env: Env, server: Server) -> None:
    server.publish(ASSET, tarball(), digest="0" * 64)
    u = env.updater()
    assert not u.run()
    assert (u.status.phase, u.status.key) == ("failed", "checksum_mismatch")
    assert (env.prog / "FolioSimLab").read_bytes() == b"old-program"
    assert not (env.prog.parent / "FolioSimLab.new").exists()
    assert env.backups() == []  # nothing happens before the checksum matched
    assert not list((env.data_dir / "update" / "downloads").glob("*/*"))
    last = up._read(env.data_dir / "update" / "last.json")
    assert last is not None and not last["ok"] and last["key"] == "checksum_mismatch"
    assert u.plan is None and u.finish(0) == 0


def test_interrupted_download_fails_cleanly(env: Env, server: Server) -> None:
    server.publish(ASSET, tarball(extra={"FolioSimLab/big": b"x" * 100_000}))
    server.truncate.add(ASSET)
    u = env.updater()
    assert not u.run()
    assert u.status.key == "download_failed"
    assert (env.prog / "FolioSimLab").read_bytes() == b"old-program"
    assert env.backups() == []
    assert not (env.prog.parent / "FolioSimLab.new").exists()


def test_missing_checksum_entry_or_file(env: Env, server: Server) -> None:
    server.publish(ASSET, tarball(), listed=False)
    server.files[up.CHECKSUMS] = b"%s  other-file\n" % (b"a" * 64)
    assert not env.updater().run()
    assert env.updater().status.phase == "idle"
    u = env.updater()
    assert not u.run() and u.status.key == "checksum_missing"
    del server.files[up.CHECKSUMS]
    u = env.updater()
    assert not u.run() and u.status.key == "no_checksums"


def test_no_asset_for_this_platform(env: Env, server: Server) -> None:
    server.publish("FolioSimLab-1.1.0-windows-x64-portable.zip", b"zip")
    u = env.updater()
    assert not u.run() and u.status.key == "no_asset"


def test_unsafe_archive_is_refused_before_anything_changes(env: Env, server: Server) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        info = tarfile.TarInfo("../evil")
        info.size = 4
        t.addfile(info, io.BytesIO(b"evil"))
    server.publish(ASSET, buf.getvalue())  # checksum is right: still refused
    u = env.updater()
    assert not u.run() and u.status.key == "extract_failed"
    assert not (env.prog.parent.parent / "evil").exists()
    assert not (env.prog.parent / "evil").exists()
    assert (env.prog / "FolioSimLab").read_bytes() == b"old-program"
    assert not any(p.name.startswith(".") for p in env.prog.parent.iterdir())


def test_archive_without_program_is_refused(env: Env, server: Server) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        info = tarfile.TarInfo("FolioSimLab/readme")
        info.size = 1
        t.addfile(info, io.BytesIO(b"x"))
    server.publish(ASSET, buf.getvalue())
    u = env.updater()
    assert not u.run() and u.status.key == "extract_failed"


def test_origin_must_be_github_and_nothing_is_fetched_otherwise(env: Env, server: Server) -> None:
    server.publish(ASSET, tarball())
    u = env.updater()
    u.policy = up.Policy()  # the real policy: the local server is no release URL
    assert not u.run() and u.status.key == "bad_origin"
    assert server.hits == []


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        (f"https://github.com/{uc.REPO}/releases/download/v1.0.0/a.zip", True),
        (f"http://github.com/{uc.REPO}/releases/download/v1.0.0/a.zip", False),
        (f"https://evil.example/{uc.REPO}/releases/download/v1.0.0/a.zip", False),
        (f"https://github.com.evil.example/{uc.REPO}/releases/download/v1/a.zip", False),
        (f"https://user@github.com/{uc.REPO}/releases/download/v1.0.0/a.zip", False),
        (f"https://github.com:8443/{uc.REPO}/releases/download/v1.0.0/a.zip", False),
        ("https://github.com/other/repo/releases/download/v1.0.0/a.zip", False),
        (f"https://github.com/{uc.REPO}/releases/download/../../../x/y/z", False),
        (f"https://github.com/{uc.REPO}/archive/main.zip", False),
    ],
)
def test_release_url_policy(url: str, ok: bool) -> None:
    assert up.is_release_url(url) is ok


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("https://release-assets.githubusercontent.com/x", True),
        ("https://objects.githubusercontent.com/x", True),
        ("https://github.com/x", True),
        ("http://objects.githubusercontent.com/x", False),
        ("https://githubusercontent.com.evil.example/x", False),
        ("https://evil.example/x", False),
    ],
)
def test_redirect_policy(url: str, ok: bool) -> None:
    assert up.is_redirect_ok(url) is ok


def test_redirect_to_foreign_host_is_refused(server: Server, tmp_path: Path) -> None:
    server.redirect["a.bin"] = "https://evil.example/a.bin"
    with pytest.raises(OSError, match="redirect refused"):
        up.urllib_download(server.base + "a.bin", tmp_path / "a", 1000, up.is_redirect_ok)


def test_download_size_limit(server: Server, tmp_path: Path) -> None:
    server.files["a.bin"] = b"x" * 5000
    with pytest.raises(OSError, match="too large"):
        up.urllib_download(server.base + "a.bin", tmp_path / "a", 1000, lambda u: True)


def test_swap_failure_puts_everything_back(
    env: Env, server: Server, execs: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    server.publish(ASSET, tarball())
    u = env.updater()
    assert u.run()
    real = os.replace

    def flaky(src: Any, dst: Any) -> None:
        if Path(src).name == "FolioSimLab.new":
            raise OSError("disk says no")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    u.finish(0)
    assert (env.prog / "FolioSimLab").read_bytes() == b"old-program"
    assert (env.prog / "data" / "foliosimlab.sqlite").is_file()
    assert not (env.prog.parent / "FolioSimLab.old").exists()
    assert not (env.prog.parent / "FolioSimLab.new").exists()
    last = up._read(env.data_dir / "update" / "last.json")
    assert last is not None and last["key"] == "swap_failed" and not last["ok"]
    assert execs[0][0] == env.prog / "FolioSimLab"  # the old version restarts
    assert up._read(env.data_dir / "update" / "pending.json") is None


def test_systemd_restart_by_exit_code(
    env: Env, server: Server, execs: list[tuple[Any, ...]]
) -> None:
    server.publish(ASSET, tarball())
    u = env.updater(env={"INVOCATION_ID": "abc"})
    assert u.run()
    assert u.finish(0) == up.RESTART_EXIT_CODE
    assert execs == []
    assert (env.prog / "FolioSimLab").read_bytes() == b"new-program"


def test_appimage_is_replaced_in_place(
    server: Server, tmp_path: Path, execs: list[tuple[Any, ...]]
) -> None:
    image = tmp_path / "apps" / "FolioSimLab.AppImage"
    image.parent.mkdir()
    image.write_bytes(b"old-image")
    e = Env(server, image.parent / "x", "appimage")
    e.target = up.Target("appimage", image, "-linux-x64.AppImage")
    server.publish(APPIMAGE, b"new-image")
    u = e.updater()
    assert u.run()
    assert image.read_bytes() == b"old-image"
    u.finish(0)
    assert image.read_bytes() == b"new-image" and image.stat().st_mode & 0o100
    assert image.with_name("FolioSimLab.AppImage.old").read_bytes() == b"old-image"
    assert execs[0][0] == image


def test_installation_without_portable_flag_keeps_its_data_location(
    env: Env, server: Server, execs: list[tuple[Any, ...]]
) -> None:
    (env.prog / "portable.flag").unlink()  # data lives in the user data dir
    server.publish(ASSET, tarball(flag=True))
    u = env.updater()
    assert u.run()
    u.finish(0)
    assert not (env.prog / "portable.flag").exists()


def test_startup_guard_rolls_back_a_version_that_never_came_up(
    env: Env, server: Server, execs: list[tuple[Any, ...]]
) -> None:
    server.publish(ASSET, tarball())
    u = env.updater()
    assert u.run()
    u.finish(0)
    with env.engine.begin() as c:
        c.execute(text("INSERT INTO setting (key, value) VALUES ('marker', '1')"))
    assert up.startup_guard(env.prog / "data", NEW, {}) is None  # first start: marked
    # ... the server never confirmed; the second start brings the old version back
    up.startup_guard(env.prog / "data", NEW, {})
    assert (env.prog / "FolioSimLab").read_bytes() == b"old-program"
    last = up._read(env.prog / "data" / "update" / "last.json")
    assert last is not None and last["key"] == "startup_failed"
    assert execs[-1][0] == env.prog / "FolioSimLab"
    with make_engine(env.prog / "data").connect() as c:
        assert c.execute(text("SELECT 1 FROM setting WHERE key = 'marker'")).first() is None


def test_startup_guard_notices_an_update_that_was_not_applied(env: Env, server: Server) -> None:
    server.publish(ASSET, tarball())
    u = env.updater()
    assert u.run()  # staged, but the process was killed before ``finish``
    assert up.startup_guard(env.data_dir, OLD, {}) is None
    assert not (env.prog.parent / "FolioSimLab.new").exists()
    last = up._read(env.data_dir / "update" / "last.json")
    assert last is not None and last["key"] == "swap_failed"


def test_windows_script_swaps_carries_data_and_relaunches() -> None:
    plan = up.Plan(
        "update", "dir", Path("C:/a/FolioSimLab"), Path("C:/a/FolioSimLab.new"),
        Path("C:/a/FolioSimLab.old"), ("data",), OLD, NEW, "FolioSimLab.exe",
    )  # fmt: skip
    script = up._windows_script(plan, 4242, ["desktop", "--port", "1"])
    assert "PID eq 4242" in script
    assert script.index('move "C:/a/FolioSimLab/data"') < script.index('move "C:/a/FolioSimLab" ')
    assert 'start "" ' in script and "desktop --port 1" in script
    assert ":fail" in script


def test_parse_checksums() -> None:
    a, b = "a" * 64, "B" * 64
    out = up.parse_checksums(f"{a}  one.zip\n{b} *two.zip\nnot a line\n{'c' * 10}  short\n")
    assert out == {"one.zip": a, "two.zip": "b" * 64}


@pytest.mark.parametrize(
    ("kw", "mode", "reason"),
    [
        ({"frozen": False}, "manual", "dev"),
        ({"platform": "darwin"}, "manual", "dmg"),
        ({"platform": "win32"}, "manual", "installer"),
        ({"platform": "linux"}, "dir", None),
        ({"platform": "linux", "env": {"APPIMAGE": "IMG"}}, "appimage", None),
    ],
)
def test_detect_target(kw: dict[str, Any], mode: str, reason: str | None, tmp_path: Path) -> None:
    (tmp_path / "IMG").write_bytes(b"")
    kw = {"frozen": True, **kw}
    if "env" in kw:
        kw["env"] = {"APPIMAGE": str(tmp_path / "IMG")}
    t = up.detect_target(base_dir=tmp_path, **kw)
    assert (t.mode, t.manual_reason) == (mode, reason)
    assert (
        up.detect_target(frozen=True, platform="win32", base_dir=tmp_path).manual_reason
        == "installer"
    )
    (tmp_path / "portable.flag").touch()
    win = up.detect_target(frozen=True, platform="win32", base_dir=tmp_path)
    assert (win.mode, win.asset_suffix) == ("dir", "-windows-x64-portable.zip")


def test_readonly_installation_gets_a_link_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "access", lambda *a, **k: False)
    t = up.detect_target(frozen=True, platform="linux", base_dir=tmp_path)
    assert (t.mode, t.manual_reason) == ("manual", "readonly")


# -- API and settings -----------------------------------------------------------------------


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(tmp_path))


def enable(client: TestClient, auto: bool = False) -> None:
    client.put("/api/settings/update-check", json={"enabled": True, "auto_install": auto})


def test_auto_install_is_off_by_default_and_needs_the_check(client: TestClient) -> None:
    assert client.get("/api/settings/update-check").json() == {
        "enabled": False, "auto_install": False,
    }  # fmt: skip
    r = client.put("/api/settings/update-check", json={"enabled": False, "auto_install": True})
    assert r.json() == {"enabled": False, "auto_install": False}
    enable(client, auto=True)
    assert client.get("/api/settings/update-check").json()["auto_install"] is True
    client.put("/api/settings/update-check", json={"enabled": False})
    assert client.get("/api/settings/update-check").json()["auto_install"] is False


def test_manual_installations_get_the_link_and_a_refusal(client: TestClient) -> None:
    u: up.Updater = client.app.state.updater  # type: ignore[attr-defined]
    u.target = up.Target("manual", manual_reason="installer")
    enable(client)
    uc.save_state(
        client.app.state.engine,  # type: ignore[attr-defined]
        uc.UpdateState(
            True,
            "2026-12-12T12:00:00+00:00",
            {"version": "9.0.0", "url": "u", "notes": "n", "assets": {}},
        ),
    )
    n = client.get("/api/update").json()["notice"]
    assert n["installable"] is False and n["manual_reason"] == "installer"
    r = client.post("/api/update/install")
    assert r.status_code == 409 and r.json()["detail"] == "update.error.not_installable"
    s = client.get("/api/update/status").json()
    assert s["phase"] == "idle" and s["installable"] is False and s["previous"] is None
    assert client.post("/api/update/rollback").json()["detail"] == "update.error.no_previous"


def test_install_endpoint_runs_in_background_and_reports_failure(
    client: TestClient, tmp_path: Path
) -> None:
    u: up.Updater = client.app.state.updater  # type: ignore[attr-defined]
    u.target = up.Target("dir", tmp_path / "prog", "-linux-x64.tar.gz")
    u.transport = lambda url, t: (500, b"")
    assert client.post("/api/update/install").status_code == 202
    assert u._thread is not None
    u._thread.join(5)
    s = client.get("/api/update/status").json()
    assert s["phase"] == "failed" and s["error"]["key"] == "no_release"
    assert s["last"]["ok"] is False
    assert client.post("/api/update/acknowledge").json()["phase"] == "idle"
    assert client.get("/api/update/status").json()["last"] is None


def test_auto_update_starts_once_per_failed_version(client: TestClient, tmp_path: Path) -> None:
    u: up.Updater = client.app.state.updater  # type: ignore[attr-defined]
    u.target = up.Target("dir", tmp_path / "prog", "-linux-x64.tar.gz")
    engine = client.app.state.engine  # type: ignore[attr-defined]
    started: list[int] = []
    u.start = lambda: started.append(1)  # type: ignore[method-assign]
    latest = {"version": "9.0.0", "url": "u", "notes": "", "assets": {}}
    uc.save_state(engine, uc.UpdateState(True, None, latest, None, auto=False))
    assert not u.auto_if_due() and started == []  # off by default
    uc.save_state(engine, uc.UpdateState(True, None, latest, None, auto=True))
    assert u.auto_if_due() and started == [1]
    up.record_last(u.data_dir, False, "9.0.0", "checksum_mismatch")
    assert not u.auto_if_due()  # no loop on a version that failed
    uc.save_state(engine, uc.UpdateState(False, None, latest, None, auto=True))
    up.record_last(u.data_dir, True, "8.0.0", "updated")
    assert not u.auto_if_due()  # the check itself is off


def test_restart_really_execs_the_new_program(tmp_path: Path) -> None:
    """Real ``execve`` in a child process: the swapped-in program starts with the same args."""
    import subprocess

    prog = tmp_path / "FolioSimLab"
    new = tmp_path / "FolioSimLab.new"
    for d, tag in ((prog, "old"), (new, "new")):
        d.mkdir()
        exe = d / "FolioSimLab"
        exe.write_text(
            f'#!/bin/sh\necho {tag} "$@" "$PYINSTALLER_RESET_ENVIRONMENT" > "{tmp_path}/out"\n'
        )
        exe.chmod(0o755)
    code = (
        "from pathlib import Path; from foliosimlab.app import updater as up;"
        f"p = Path({str(tmp_path)!r});"
        "plan = up.Plan('update', 'dir', p/'FolioSimLab', p/'FolioSimLab.new', p/'FolioSimLab.old',"
        "(), '1', '2', 'FolioSimLab');"
        "up.execute(plan, p/'data', ['desktop', '--port', '8765'], {})"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)  # noqa: S603
    assert (tmp_path / "out").read_text().split() == ["new", "desktop", "--port", "8765", "1"]
    assert (tmp_path / "FolioSimLab.old" / "FolioSimLab").is_file()
