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


def test_window_background_matches_frontend_theme_tokens() -> None:
    import re

    from foliosimlab.app.desktop import THEME_BACKGROUND, window_background

    css_dir = Path(__file__).parents[2] / "frontend" / "src" / "theme"
    for theme, colour in THEME_BACKGROUND.items():
        m = re.search(r"--color-bg:\s*(#[0-9a-fA-F]{6});", (css_dir / f"{theme}.css").read_text())
        assert m and m.group(1).lower() == colour, theme
    assert window_background("system") == THEME_BACKGROUND["light"]
    assert window_background("dark") == THEME_BACKGROUND["dark"]


def test_install_desktop_into_temp_home_and_uninstall(tmp_path: Path) -> None:
    from foliosimlab.app import desktop_entry

    env = {"HOME": str(tmp_path), "APPIMAGE": str(tmp_path / "FolioSimLab.AppImage")}
    written = desktop_entry.install(env)
    share = tmp_path / ".local" / "share"
    entry = share / "applications" / "foliosimlab.desktop"
    text = entry.read_text(encoding="utf-8")
    assert "Icon=foliosimlab" in text
    assert f'Exec="{(tmp_path / "FolioSimLab.AppImage").resolve()}"' in text
    for size in desktop_entry.ICON_SIZES:
        icon = share / "icons" / "hicolor" / f"{size}x{size}" / "apps" / "foliosimlab.png"
        assert icon.is_file() and icon.read_bytes()[:4] == b"\x89PNG"
    assert (share / "icons" / "hicolor" / "scalable" / "apps" / "foliosimlab.svg").is_file()
    assert all(p.is_relative_to(tmp_path) for p in written)

    removed = desktop_entry.uninstall(env)
    assert set(removed) == set(written)
    assert not entry.exists()
    assert desktop_entry.uninstall(env) == []


def test_install_desktop_honours_xdg_data_home(tmp_path: Path) -> None:
    from foliosimlab.app import desktop_entry

    env = {"HOME": str(tmp_path / "h"), "XDG_DATA_HOME": str(tmp_path / "x")}
    desktop_entry.install(env)
    assert (tmp_path / "x" / "applications" / "foliosimlab.desktop").is_file()
    assert not (tmp_path / "h").exists()


def test_cli_install_desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from foliosimlab.app.cli import main

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert main(["install-desktop"]) == 0
    assert (tmp_path / "applications" / "foliosimlab.desktop").is_file()
    assert main(["uninstall-desktop"]) == 0
    assert not (tmp_path / "applications" / "foliosimlab.desktop").exists()
