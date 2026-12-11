"""PyInstaller entry point: the bundled executable behaves like the launcher."""

import os
import sys

# Windowed builds (no console) have no stdout/stderr; uvicorn logging needs streams.
for _name in ("stdout", "stderr"):
    if getattr(sys, _name) is None:
        setattr(sys, _name, open(os.devnull, "w"))  # noqa: SIM115

from foliosimlab.app.cli import main  # noqa: E402

if __name__ == "__main__":
    argv = sys.argv[1:] or ["desktop"]
    raise SystemExit(main(argv))
