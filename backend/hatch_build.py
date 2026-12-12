"""Include canonical frontend assets in wheels built from checkout or sdist."""

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        root = Path(self.root)
        frontend = root / "frontend" / "src"
        if not frontend.is_dir():
            frontend = root.parent / "frontend" / "src"
        for name in ("locales/de.json", "locales/en.json", "theme/light.css"):
            build_data["force_include"][str(frontend / name)] = (
                f"foliosimlab/research/report_assets/{name}"
            )
