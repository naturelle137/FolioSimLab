"""Desktop launcher: local server, native window (or browser), single instance.

Windows (WebView2) and macOS (WKWebView) open a native window through
``pywebview``; Linux, or any platform without ``pywebview``, opens the default
browser. A second launch does not start a second server: it opens the running
instance's URL and exits.
"""

from __future__ import annotations

import contextlib
import json
import signal
import sys
import threading
import time
import webbrowser
from pathlib import Path
from types import FrameType
from typing import IO

from foliosimlab import __version__
from foliosimlab.app.paths import resolve_data_dir
from foliosimlab.app.updater import Updater, startup_guard

HOST = "127.0.0.1"
LOCK_NAME = "instance.lock"
INFO_NAME = "instance.json"
START_TIMEOUT_S = 30.0


class InstanceLock:
    """Exclusive advisory lock on a file in the data dir; released on process exit."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: IO[bytes] | None = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.path.open("a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        if self._fh is None:
            return
        with contextlib.suppress(OSError):
            if sys.platform == "win32":
                import msvcrt

                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        self._fh.close()
        self._fh = None


def read_running_url(data_dir: Path) -> str | None:
    try:
        info = json.loads((data_dir / INFO_NAME).read_text())
        return f"http://{HOST}:{int(info['port'])}/"
    except (OSError, ValueError, KeyError, TypeError):
        return None


# Window background per theme: must equal ``--color-bg`` in ``frontend/src/theme/<theme>.css``
# (checked by ``tests/test_desktop.py``). ``system`` cannot be resolved before the page loads
# and uses the light background; the page itself then follows the OS.
THEME_BACKGROUND = {
    "light": "#f5f7fa",
    "dark": "#0b1020",
    "hc-light": "#ffffff",
    "hc-dark": "#000000",
}


def window_background(theme: str) -> str:
    return THEME_BACKGROUND.get(theme, THEME_BACKGROUND["light"])


def _close_windows() -> None:
    """Let ``webview.start()`` return (self-update restart); a no-op without a native window."""
    webview = sys.modules.get("webview")
    for w in getattr(webview, "windows", []):
        with contextlib.suppress(Exception):
            w.destroy()


def _open_window(url: str, stop: threading.Event, background: str = "#f5f7fa") -> None:
    """Block until the user closes the window (native) or the process is told to stop."""
    if sys.platform in ("win32", "darwin"):
        try:
            import webview  # type: ignore[import-not-found,unused-ignore]
        except ImportError:
            webview = None
        if webview is not None:
            # The tax-year report is saved as a file (#405); pywebview blocks that by default.
            getattr(webview, "settings", {})["ALLOW_DOWNLOADS"] = True
            webview.create_window(
                "FolioSimLab", url, width=1280, height=840, background_color=background
            )
            webview.start()
            return
    webbrowser.open(url)
    stop.wait()


def run_desktop(
    data_dir: Path | None = None,
    static_dir: Path | None = None,
    port: int | None = None,
    headless: bool = False,
) -> int:
    """Serve until stopped. A requested self-update swaps and restarts after the lock is gone."""
    holder: list[Updater] = []
    rc = _serve(data_dir, static_dir, port, headless, holder)
    return holder[0].finish(rc) if holder else rc


def _serve(
    data_dir: Path | None,
    static_dir: Path | None,
    port: int | None,
    headless: bool,
    holder: list[Updater],
) -> int:
    import uvicorn

    from foliosimlab.api.settings import stored_theme
    from foliosimlab.app.cli import free_port
    from foliosimlab.app.server import create_app

    data_dir = resolve_data_dir() if data_dir is None else data_dir
    lock = InstanceLock(data_dir / LOCK_NAME)
    if not lock.acquire():
        url = read_running_url(data_dir)
        print(f"FolioSimLab already running: {url}", file=sys.stderr, flush=True)
        if url and not headless:
            webbrowser.open(url)
        return 0
    try:
        early = startup_guard(data_dir, __version__)
        if early is not None:  # the new version failed to start before: previous one restored
            return early
        app = create_app(data_dir=data_dir, static_dir=static_dir)
        port = free_port() if port is None else port
        updater: Updater = app.state.updater
        holder.append(updater)
        # a restart keeps the port, so the open page finds the new version again
        updater.launch_args = ["desktop", "--port", str(port)] + (
            ["--headless"] if headless else []
        )
        if static_dir is not None:
            updater.launch_args += ["--static-dir", str(static_dir)]
        server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="info"))
        stop = threading.Event()

        def _stop_for_update() -> None:
            server.should_exit = True
            stop.set()
            _close_windows()

        updater.stop_hooks.append(_stop_for_update)
        thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
        thread.start()
        deadline = time.monotonic() + START_TIMEOUT_S
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not server.started:
            print("FolioSimLab: server failed to start", file=sys.stderr, flush=True)
            server.should_exit = True
            return 1
        url = f"http://{HOST}:{port}/"
        (data_dir / INFO_NAME).write_text(json.dumps({"port": port}))
        print(f"FolioSimLab: {url}", flush=True)

        def _on_signal(_signum: int, _frame: FrameType | None) -> None:
            stop.set()

        signal.signal(signal.SIGINT, _on_signal)
        signal.signal(signal.SIGTERM, _on_signal)
        try:
            if headless:
                while not stop.wait(0.2) and thread.is_alive():
                    pass
            else:
                _open_window(url, stop, window_background(stored_theme(app.state.engine)))
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            with contextlib.suppress(OSError):
                (data_dir / INFO_NAME).unlink()
        return 0
    finally:
        lock.release()
