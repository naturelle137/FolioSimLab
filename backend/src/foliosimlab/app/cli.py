"""``foliosimlab`` command line launcher."""

from __future__ import annotations

import argparse
import socket
import sys
from collections.abc import Sequence
from pathlib import Path

from foliosimlab import __version__

HOST = "127.0.0.1"


def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="foliosimlab")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="start the local server")
    serve.add_argument("--port", type=int, default=None, help="port (default: a free port)")
    serve.add_argument("--static-dir", type=Path, default=None, help="built frontend directory")
    desktop = sub.add_parser("desktop", help="start the desktop app (window or browser)")
    desktop.add_argument("--port", type=int, default=None, help="port (default: a free port)")
    desktop.add_argument("--static-dir", type=Path, default=None, help="built frontend directory")
    desktop.add_argument("--headless", action="store_true", help="serve only, open no window")
    sub.add_parser("mcp", help="start the MCP server (not yet implemented)")
    sub.add_parser("version", help="print the version")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "version":
        print(__version__)
        return 0
    if args.command == "mcp":
        print("foliosimlab mcp: not yet implemented", file=sys.stderr)
        return 2
    if args.command == "desktop":
        from foliosimlab.app.desktop import run_desktop

        return run_desktop(static_dir=args.static_dir, port=args.port, headless=args.headless)

    import uvicorn

    from foliosimlab.app.server import create_app

    port = args.port if args.port is not None else free_port()
    app = create_app(static_dir=args.static_dir)
    print(f"FolioSimLab: http://{HOST}:{port}/", flush=True)
    uvicorn.run(app, host=HOST, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
