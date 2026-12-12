"""Generate THIRD_PARTY_LICENSES.txt: Python runtime packages and frontend prod deps."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(cmd: list[str], cwd: Path) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


def python_section() -> str:
    backend = ROOT / "backend"
    req = run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--extra",
            "desktop",
            "--no-hashes",
            "--no-emit-project",
        ],
        backend,
    )
    names = [
        line.split(";")[0].split("==")[0].strip()
        for line in req.splitlines()
        if line and not line.startswith(("#", " ", "-"))
    ]
    return run(
        [
            "uv",
            "run",
            "pip-licenses",
            "--format=plain-vertical",
            "--with-urls",
            "--packages",
            *names,
        ],
        backend,
    )


def frontend_section() -> str:
    out = run([shutil.which("pnpm") or "pnpm", "licenses", "list", "--prod", "--json"], ROOT / "frontend")
    lines: list[str] = []
    for lic, pkgs in sorted(json.loads(out).items()):
        for p in sorted(pkgs, key=lambda x: x["name"]):
            lines.append(
                f"{p['name']} {', '.join(p['versions'])} — {lic} — {p.get('homepage', '')}"
            )
    return "\n".join(lines) + "\n"


def main(dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        "FolioSimLab third-party licence notices\n"
        "=======================================\n\n"
        "FolioSimLab itself is licensed under EUPL-1.2 (see LICENSE).\n\n"
        "Python packages\n---------------\n"
        + python_section()
        + "\nFrontend packages (production)\n------------------------------\n"
        + frontend_section()
    )
    print(f"wrote {dest}")


if __name__ == "__main__":
    main(
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else ROOT / "packaging/build/THIRD_PARTY_LICENSES.txt"
    )
