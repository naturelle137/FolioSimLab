from pathlib import Path

from platformdirs import user_data_path

from foliosimlab.app.paths import APP_NAME, resolve_data_dir


def test_default_is_user_data_dir(tmp_path: Path) -> None:
    assert resolve_data_dir({}, tmp_path) == user_data_path(APP_NAME, appauthor=False)


def test_portable_flag_uses_data_next_to_base(tmp_path: Path) -> None:
    (tmp_path / "portable.flag").touch()
    assert resolve_data_dir({}, tmp_path) == tmp_path / "data"


def test_env_overrides_portable(tmp_path: Path) -> None:
    (tmp_path / "portable.flag").touch()
    target = tmp_path / "custom"
    assert resolve_data_dir({"FOLIOSIMLAB_DATA_DIR": str(target)}, tmp_path) == target.resolve()
