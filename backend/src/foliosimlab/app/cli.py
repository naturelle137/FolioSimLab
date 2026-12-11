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
    data = sub.add_parser("data", help="market data commands").add_subparsers(
        dest="data_command", required=True
    )
    data.add_parser("update", help="load the starter universe and fetch Yahoo bars and ECB FX")
    sub.add_parser("mcp", help="start the MCP server (not yet implemented)")
    sub.add_parser("version", help="print the version")
    return parser


def data_update() -> int:
    from datetime import date

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.store import MarketStore
    from foliosimlab.data.update import UpdateProgress, default_providers, update_all

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    run_migrations(engine)
    market, fx = default_providers()
    progress = UpdateProgress()
    print(f"FolioSimLab: updating market data in {data_dir}", flush=True)
    update_all(engine, MarketStore(data_dir), market, fx, date.today(), progress=progress)
    for e in progress.errors:
        print(f"  error {e.subject}: {e.message_key} {e.detail}", file=sys.stderr)
    print(f"updated {progress.done - len(progress.errors)}/{progress.total}", flush=True)
    return 1 if progress.errors else 0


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
    if args.command == "data":
        return data_update()

    import uvicorn

    from foliosimlab.app.server import create_app

    port = args.port if args.port is not None else free_port()
    app = create_app(static_dir=args.static_dir)
    print(f"FolioSimLab: http://{HOST}:{port}/", flush=True)
    uvicorn.run(app, host=HOST, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
