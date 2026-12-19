"""Headless smoke test of a built bundle: start, GET /api/health, GET /, stop.

Checks both ``desktop --headless`` and ``serve``.

Usage: python packaging/smoke.py <path-to-executable>
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def get(url: str) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read().decode()


def serve_shows_ui(exe: str) -> None:
    """``serve`` without ``--static-dir`` serves the bundled frontend (background service use)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "FOLIOSIMLAB_DATA_DIR": tmp}
        env.pop("FOLIOSIMLAB_STATIC_DIR", None)
        proc = subprocess.Popen([exe, "serve", "--port", str(port)], env=env)
        try:
            deadline = time.monotonic() + 90
            while True:
                try:
                    status, body = get(f"http://127.0.0.1:{port}/")
                    break
                except urllib.error.HTTPError:
                    raise  # the server answers, but not with the frontend
                except OSError:
                    if proc.poll() is not None or time.monotonic() > deadline:
                        raise AssertionError("serve did not start") from None
                    time.sleep(0.25)
            assert status == 200 and 'id="app"' in body, "serve: frontend not served"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()  # Windows: the data dir stays locked until the process is gone


def main(exe: str) -> int:
    serve_shows_ui(exe)
    stuck = False
    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp)
        env = {**os.environ, "FOLIOSIMLAB_DATA_DIR": str(data)}
        env.pop("FOLIOSIMLAB_STATIC_DIR", None)
        proc = subprocess.Popen([exe, "desktop", "--headless"], env=env)
        try:
            info = data / "instance.json"
            deadline = time.monotonic() + 90
            while not info.is_file():
                if proc.poll() is not None or time.monotonic() > deadline:
                    print("FAIL: server did not start", file=sys.stderr)
                    return 1
                time.sleep(0.25)
            base = f"http://127.0.0.1:{json.loads(info.read_text())['port']}/"
            status, body = get(base + "api/health")
            assert status == 200 and '"version"' in body, body
            status, body = get(base)
            assert status == 200 and 'id="app"' in body, "frontend not served"
            # Reload/bookmark of a client-side route serves the app; unknown API paths do not.
            status, body = get(base + "depots/smoke")
            assert status == 200 and 'id="app"' in body, "client-side route not served"
            try:
                get(base + "api/smoke")
            except urllib.error.HTTPError as exc:
                assert exc.code == 404, exc
            else:
                raise AssertionError("unknown API path did not answer 404")
            # First-run flow on an empty data dir: migrations ran, nothing accepted yet.
            for path, check in (
                ("api/portfolios", lambda d: d == []),
                ("api/settings/disclaimer", lambda d: d["accepted"] is False),
                ("api/data/status", lambda d: "instruments" in d),
                ("api/settings/tax-profile", lambda d: "joint" in d),
                ("api/settings/fee-profiles", lambda d: isinstance(d, list) and bool(d)),
                ("api/settings/storage", lambda d: d["portable"] is False and bool(d["data_dir"])),
            ):
                status, body = get(base + path)
                assert status == 200 and check(json.loads(body)), f"{path}: {body}"
            # Package resources are bundled: adding a starter-universe instrument reads
            # data/universe/starter.yaml and must answer "exists" (409), never 500.
            req = urllib.request.Request(
                base + "api/instruments",
                data=json.dumps(
                    {"isin": "DE0007164600", "name": "SAP", "type": "equity", "ticker": "SAP.DE",
                     "dividend_country": "DE"}
                ).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                urllib.request.urlopen(req, timeout=30)
            except urllib.error.HTTPError as exc:
                assert exc.code == 409, f"api/instruments: {exc.code} (package data missing?)"
            else:
                raise AssertionError("api/instruments accepted a starter-universe instrument")
            print("smoke ok: health + frontend + first-run API flow + package data")
        finally:
            proc.terminate()  # SIGTERM on POSIX (clean shutdown); hard stop on Windows
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                stuck = True
    if stuck:
        print("FAIL: shutdown timed out", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
