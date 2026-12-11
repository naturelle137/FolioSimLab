import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from foliosimlab.app.desktop import INFO_NAME, InstanceLock, read_running_url


def test_instance_lock_is_exclusive(tmp_path: Path) -> None:
    a, b = InstanceLock(tmp_path / "l"), InstanceLock(tmp_path / "l")
    assert a.acquire()
    assert not b.acquire()
    a.release()
    assert b.acquire()
    b.release()


def test_read_running_url(tmp_path: Path) -> None:
    assert read_running_url(tmp_path) is None
    (tmp_path / INFO_NAME).write_text(json.dumps({"port": 4321}))
    assert read_running_url(tmp_path) == "http://127.0.0.1:4321/"
    (tmp_path / INFO_NAME).write_text("garbage")
    assert read_running_url(tmp_path) is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signal shutdown")
def test_headless_start_single_instance_and_clean_shutdown(tmp_path: Path) -> None:
    env = {**os.environ, "FOLIOSIMLAB_DATA_DIR": str(tmp_path)}
    cmd = [sys.executable, "-m", "foliosimlab.app.cli", "desktop", "--headless"]
    first = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, text=True)
    try:
        assert first.stdout is not None
        line = first.stdout.readline()
        url = line.split("FolioSimLab: ", 1)[1].strip()
        with urllib.request.urlopen(url + "api/health", timeout=10) as r:
            assert r.status == 200
        second = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        assert second.returncode == 0
        assert "already running" in second.stderr
        first.send_signal(signal.SIGTERM)
        assert first.wait(timeout=20) == 0
        assert not (tmp_path / INFO_NAME).exists()
    finally:
        if first.poll() is None:
            first.kill()
            time.sleep(0.1)
