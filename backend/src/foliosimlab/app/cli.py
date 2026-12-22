"""``foliosimlab`` command line launcher."""

from __future__ import annotations

import argparse
import socket
import sys
from collections.abc import Iterable, Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from foliosimlab import __version__
from foliosimlab.data.ports import ProviderError

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from foliosimlab.core.instruments import Instrument

HOST = "127.0.0.1"
CF_KINDS = ("replay", "hold", "strategy", "version", "skip")


def _when(value: str) -> datetime:
    """``YYYY-MM-DD`` (midnight UTC) or an ISO datetime (naive means UTC)."""
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="foliosimlab")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="start the local server")
    serve.add_argument("--port", type=int, default=None, help="port (default: a free port)")
    serve.add_argument("--static-dir", type=Path, default=None, help="UI directory")
    serve.add_argument("--mcp-http", action="store_true", help="enable local MCP HTTP endpoint")
    desktop = sub.add_parser("desktop", help="start the desktop app (window or browser)")
    desktop.add_argument("--port", type=int, default=None, help="port (default: a free port)")
    desktop.add_argument("--static-dir", type=Path, default=None, help="UI directory")
    desktop.add_argument("--headless", action="store_true", help="serve only, open no window")
    sub.add_parser(
        "install-desktop", help="Linux: install the launcher entry and icons into ~/.local/share"
    )
    sub.add_parser("uninstall-desktop", help="Linux: remove the launcher entry and icons")
    data = sub.add_parser("data", help="market data commands").add_subparsers(
        dest="data_command", required=True
    )
    data.add_parser("update", help="load the starter universe and fetch Yahoo bars and ECB FX")
    macro = data.add_parser("macro", help="fetch macro series as point-in-time observations")
    macro.add_argument("--source", choices=["ecb", "fred"], required=True, help="macro source")
    fund = data.add_parser("fundamentals", help="fetch SEC EDGAR fundamentals (US equities)")
    fund.add_argument("--instrument", default=None, help="only this instrument id")
    fund.add_argument("--user-agent", default=None, help="SEC User-Agent (saved), e.g. 'App a@b.c'")
    esef = data.add_parser("esef", help="ESEF/iXBRL fundamentals via Arelle").add_subparsers(
        dest="esef_command", required=True
    )
    ei = esef.add_parser("import", help="import a local ESEF package (.zip) or iXBRL (.xhtml)")
    ei.add_argument("path", type=Path)
    ei.add_argument("--entity", required=True, help="entity id (instrument id) for the facts")
    ei.add_argument(
        "--available-at",
        required=True,
        help="publication time: ISO datetime with offset, or a date (= end of that day UTC)",
    )
    ef = esef.add_parser("fetch", help="fetch a company's ESEF filings from filings.xbrl.org")
    ef.add_argument("--lei", required=True, help="20-character LEI of the issuer")
    ef.add_argument("--entity", required=True, help="entity id (instrument id) for the facts")
    hold = data.add_parser("holdings", help="ETF holdings for look-through").add_subparsers(
        dest="holdings_command", required=True
    )
    hi = hold.add_parser("import", help="import a provider holdings CSV for a registered fund")
    hi.add_argument("isin", help="ISIN of the registered fund")
    hi.add_argument("file", type=Path, help="holdings CSV (see docs/data-import.md)")
    hi.add_argument("--as-of", required=True, help="date of the holdings, YYYY-MM-DD")
    hi.add_argument("--source", required=True, help="provenance, e.g. the provider's file name/URL")
    hi.add_argument("--delimiter", help="CSV delimiter (default: ',', else ';')")
    hi.add_argument(
        "--map",
        action="append",
        default=[],
        metavar="FIELD=HEADER",
        help="column mapping: isin, name, weight, currency, sector or country",
    )
    macro.add_argument("--series", default=None, help="only this series id, e.g. UNRATE")
    backup = sub.add_parser("backup", help="back up and restore local data").add_subparsers(
        dest="backup_command", required=True
    )
    create = backup.add_parser("create", help="create a backup zip in the data directory")
    create.add_argument("--include-cache", action="store_true", help="include the Parquet cache")
    backup.add_parser("list", help="list backups")
    restore = backup.add_parser("restore", help="restore a backup zip (keeps a pre-restore backup)")
    restore.add_argument("path", type=Path)
    research = sub.add_parser("research", help="reproducible research runs").add_subparsers(
        dest="research_command", required=True
    )
    wf = research.add_parser("walkforward", help="walk-forward run with purging and embargo")
    wf.add_argument("--config", type=Path, required=True, help="YAML or JSON walk-forward config")
    wf.add_argument("--output", type=Path, default=None, help="write the JSON report here")
    opt = research.add_parser("optimise", help="long-only portfolio optimisation (suggestion only)")
    opt.add_argument("--portfolio", required=True, help="simulated portfolio id")
    opt.add_argument("--objective", choices=["min_variance", "mean_variance"], required=True)
    opt.add_argument("--as-of", type=date.fromisoformat, default=None, help="YYYY-MM-DD")
    opt.add_argument("--risk-aversion", type=Decimal, default=Decimal(1))
    opt.add_argument("--max-weight", type=Decimal, default=Decimal(1))
    feat = research.add_parser("features", help="feature snapshots").add_subparsers(
        dest="features_command", required=True
    )
    fb = feat.add_parser("build", help="build an immutable feature snapshot")
    fb.add_argument("--config", type=Path, required=True, help="YAML or JSON feature config")
    models = research.add_parser("models", help="model registry").add_subparsers(
        dest="models_command", required=True
    )
    train = models.add_parser("train", help="train ranking baselines")
    train.add_argument("--config", type=Path, required=True)
    models.add_parser("list", help="list registered model versions")
    show = models.add_parser("show", help="show one model version with provenance")
    show.add_argument("model_id")
    show.add_argument("--version", type=int, default=None, help="default: latest")
    cal = models.add_parser("calibration", help="calibrate independent ranking rows")
    cal.add_argument("model_id")
    cal.add_argument("version", type=int)
    cal.add_argument("--input", type=Path, required=True, help="CSV: date,instrument,score,return")
    promote = models.add_parser("promote", help="evaluate gates and promote a candidate")
    promote.add_argument("model_id")
    promote.add_argument("version", type=int)
    promote.add_argument(
        "--benchmark-metrics", type=Path, help="JSON benchmark results for the first champion"
    )
    fc = research.add_parser("forecast", help="walk-forward quantile forecasts").add_subparsers(
        dest="forecast_command", required=True
    )
    fct = fc.add_parser("train", help="train, evaluate and register quantile models")
    fct.add_argument("--config", type=Path, required=True, help="YAML or JSON forecast config")
    fct.add_argument("--output", type=Path, default=None, help="default: data dir forecasts/")
    fct.add_argument(
        "--conformal",
        action="store_true",
        help="conformalise intervals (CQR) and report coverage gate",
    )
    fcr = fc.add_parser("report", help="render a forecast report JSON as HTML")
    fcr.add_argument("input", type=Path, help="forecast report JSON")
    fcr.add_argument("--output", type=Path, default=None, help="default: next to the JSON")
    fcr.add_argument(
        "--conformal",
        action="store_true",
        help="fail unless the report contains conformal coverage",
    )
    fcr.add_argument("--benchmark", type=Path, default=None, help="chronos-2 benchmark report JSON")
    fcb = fc.add_parser("benchmark", help="benchmark a pretrained model (not PIT-clean)")
    fcb.add_argument("--model", choices=["chronos-2"], required=True)
    fcb.add_argument("--config", type=Path, required=True, help="forecast config (folds, features)")
    fcb.add_argument("--output", type=Path, default=None, help="default: data dir forecasts/")
    fcb.add_argument(
        "--download", action="store_true", help="fetch the Apache-2.0 weights from Hugging Face"
    )
    gates = research.add_parser("gates", help="promotion gate registry").add_subparsers(
        dest="gates_command", required=True
    )
    gates.add_parser("register", help="register gate definition before results")
    cmp_ = research.add_parser("compare", help="multi-agent comparison report (Markdown/HTML)")
    cmp_.add_argument("--portfolio", action="append", required=True, help="portfolio id (repeat)")
    cmp_.add_argument("--benchmark", action="append", default=[], metavar="ID@VERSION")
    cmp_.add_argument("--start", type=date.fromisoformat, default=None, help="YYYY-MM-DD")
    cmp_.add_argument("--end", type=date.fromisoformat, default=None, help="YYYY-MM-DD")
    cmp_.add_argument("--risk-free", type=Decimal, default=Decimal(0))
    cmp_.add_argument("--counterfactual-from", type=date.fromisoformat, default=None)
    bm = research.add_parser("benchmarks", help="benchmark registry").add_subparsers(
        dest="benchmarks_command", required=True
    )
    bm.add_parser("list", help="list registered benchmarks with version and hash")
    bm.add_parser("register", help="register the definitions of benchmarks.yaml (immutable)")
    kn = sub.add_parser("knowledge", help="document store and facts with source spans")
    kn_sub = kn.add_subparsers(dest="knowledge_command", required=True)
    ki = kn_sub.add_parser("import", help="import an HTML/XHTML/text document (append-only)")
    ki.add_argument("path", type=Path)
    ki.add_argument("--entity", required=True, help="entity id the document belongs to")
    ki.add_argument("--available-at", type=_when, required=True, help="ISO date or datetime (UTC)")
    ki.add_argument("--title", default=None)
    ki.add_argument("--source", default=None, help="source name or URL")
    ki.add_argument("--published-at", type=_when, default=None)
    ki.add_argument("--licence-note", default=None)
    ki.add_argument("--media-type", default=None)
    ks = kn_sub.add_parser("search", help="full-text search, point-in-time")
    ks.add_argument("query")
    ks.add_argument("--entity", default=None)
    ks.add_argument("--as-of", type=_when, default=None, help="default: now")
    kx = kn_sub.add_parser("extract", help="LLM fact extraction verified against source and XBRL")
    kx.add_argument("--document", required=True, help="document SHA-256")
    kx.add_argument("--fields", nargs="+", default=None, help="fields (default: all known)")
    kf = kn_sub.add_parser("facts", help="list facts with source spans")
    kf.add_argument("--entity", default=None)
    kf.add_argument("--status", choices=["proposed", "accepted", "rejected"], default=None)
    kf.add_argument("--document", default=None, help="document SHA-256")
    kf.add_argument("--as-of", type=_when, default=None, help="default: now")
    strat = sub.add_parser("strategy", help="strategy commands").add_subparsers(
        dest="strategy_command", required=True
    )
    var = strat.add_parser("variants", help="out-of-sample gated variants").add_subparsers(
        dest="variants_command", required=True
    )
    ve = var.add_parser("evaluate", help="evaluate a parameter grid out of sample (no adoption)")
    ve.add_argument("--portfolio", required=True, help="simulated portfolio id")
    ve.add_argument("--config", type=Path, required=True, help="YAML or JSON variants config")
    ve.add_argument("--output", type=Path, default=None, help="write the JSON result here")
    va = var.add_parser("adopt", help="adopt a gate-passing variant as a new strategy version")
    va.add_argument("--portfolio", required=True, help="simulated portfolio id")
    va.add_argument("--evaluation", required=True, help="evaluation id from 'evaluate'")
    va.add_argument("--variant", required=True, help="variant id from the evaluation")
    simulate = sub.add_parser("sim", help="simulation commands").add_subparsers(
        dest="sim_command", required=True
    )
    cf = simulate.add_parser(
        "counterfactual", help="replay a portfolio from a date with an alternative decision path"
    )
    cf.add_argument("--portfolio", required=True, help="simulated portfolio id")
    cf.add_argument(
        "--alternative", choices=list(CF_KINDS), required=True,
        help="replay (original path), hold (do nothing), strategy, version or skip",
    )  # fmt: skip
    cf.add_argument("--fork-date", type=date.fromisoformat, default=None, help="YYYY-MM-DD")
    cf.add_argument("--strategy", type=Path, default=None, help="YAML strategy (for strategy)")
    cf.add_argument("--version", type=int, default=None, help="config version (for version)")
    cf.add_argument("--decision", default=None, help="decision id to skip (for skip)")
    cf.add_argument("--risk-free", type=Decimal, default=Decimal(0))
    inst = sub.add_parser("instruments", help="your own instruments and manual prices")
    inst_sub = inst.add_subparsers(dest="instruments_command", required=True)
    inst_sub.add_parser("list", help="list your instruments")
    sg = inst_sub.add_parser("suggest", help="suggest Yahoo tickers for an ISIN")
    sg.add_argument("isin")
    ia = inst_sub.add_parser("add", help="add an instrument by ISIN")
    ia.add_argument("--isin", required=True)
    ia.add_argument("--name", required=True)
    ia.add_argument("--type", choices=["equity", "etf"], required=True)
    ia.add_argument(
        "--fund-tax-type",
        default=None,
        help="ETFs: equity_fund, mixed_fund, real_estate_fund, foreign_real_estate_fund, "
        "other_fund",
    )
    ia.add_argument("--dividend-country", default=None, help="shares: ISO code, e.g. US")
    ia.add_argument("--ticker", default=None, help="Yahoo ticker of the EUR listing, e.g. X.DE")
    ia.add_argument("--home-ticker", default=None, help="Yahoo ticker of the home listing")
    ip = inst_sub.add_parser("price", help="set the EUR price of one day (no market data only)")
    ip.add_argument("instrument")
    ip.add_argument("day", type=date.fromisoformat, help="YYYY-MM-DD")
    ip.add_argument("price", nargs="?", help="decimal point, e.g. 101.25")
    ip.add_argument("--delete", action="store_true", help="remove the price of that day")
    sub.add_parser("mcp", help="start the MCP server over stdio")
    sub.add_parser("version", help="print the version")
    return parser


def instruments_command(args: argparse.Namespace) -> int:
    from foliosimlab.app import user_instruments as service
    from foliosimlab.app.backup import migrate_with_backup
    from foliosimlab.app.db import make_engine
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.instruments import InstrumentMaster
    from foliosimlab.data.listings import Lookup, suggest
    from foliosimlab.data.store import MarketStore
    from foliosimlab.data.universe import isin_is_valid

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    migrate_with_backup(engine, data_dir)
    store = MarketStore(data_dir)
    command = args.instruments_command
    try:
        if command == "list":
            for i in InstrumentMaster(engine).list():
                if i.user_added:
                    shown = i.tickers.get("yahoo") or (
                        f"derived from {i.tickers['yahoo_home']}"
                        if "yahoo_home" in i.tickers
                        else "manual"
                    )
                    print(f"{i.id}\t{i.name}\t{i.type.value}\t{shown}")
        elif command == "suggest":
            isin = args.isin.strip().upper()
            if not isin_is_valid(isin):
                raise service.InstrumentError("instrument.isin_invalid", isin)
            found = suggest(isin, Lookup().search)
            print(f"{found.name or '-'}\t{found.type or '-'}")
            for kind, candidates in (("eur", found.listings), ("home", found.home)):
                for c in candidates:
                    print(f"{kind}\t{c.ticker}\t{c.exchange}\t{c.name}")
        elif command == "add":
            added = service.add(
                engine,
                store,
                service.NewInstrument(
                    args.isin,
                    args.name,
                    args.type,
                    args.fund_tax_type,
                    args.dividend_country,
                    args.ticker,
                    args.home_ticker,
                ),
                Lookup(),
            )
            start = added.instrument.data_from
            print(f"added {added.instrument.id}: {added.bars} daily bars")
            if start:
                print(f"usable from {start}")
            for warning in added.warnings:
                print(f"warning: {warning}", file=sys.stderr)
        elif args.delete:
            service.delete_price(engine, store, args.instrument, args.day)
        else:
            if args.price is None:
                raise service.InstrumentError("instrument.price_invalid", "no price given")
            service.set_price(engine, store, args.instrument, args.day, args.price)
    except (service.InstrumentError, ProviderError) as exc:
        print(f"foliosimlab instruments: {exc}", file=sys.stderr)
        return 1
    return 0


def data_update() -> int:
    from datetime import date

    from foliosimlab.app.backup import migrate_with_backup
    from foliosimlab.app.db import make_engine
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.store import MarketStore
    from foliosimlab.data.update import UpdateProgress, default_providers, update_all

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    migrate_with_backup(engine, data_dir)
    market, fx = default_providers(engine)
    progress = UpdateProgress()
    print(f"FolioSimLab: updating market data in {data_dir}", flush=True)
    update_all(engine, MarketStore(data_dir), market, fx, date.today(), progress=progress)
    for e in progress.errors:
        print(f"  error {e.subject}: {e.message_key} {e.detail}", file=sys.stderr)
    print(f"updated {progress.done - len(progress.errors)}/{progress.total}", flush=True)
    return 1 if progress.errors else 0


def data_macro_ecb() -> int:
    from datetime import date

    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.macro_ecb import EcbMacroProvider, update_macro
    from foliosimlab.data.observations import ObservationStore

    data_dir = resolve_data_dir()
    print(f"FolioSimLab: updating ECB macro series in {data_dir}", flush=True)
    result = update_macro(ObservationStore(data_dir), EcbMacroProvider(), date.today())
    for entity, n in result.appended.items():
        print(f"  {entity}: {n} new observations", flush=True)
    for entity, err in result.errors.items():
        print(f"  error {entity}: {err.key} {err.detail}", file=sys.stderr)
    return 1 if result.errors else 0


def data_holdings_import(args: argparse.Namespace) -> int:
    from datetime import date

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.holdings import HoldingsError, HoldingsStore

    engine = make_engine(resolve_data_dir())
    run_migrations(engine)
    try:
        mapping = dict(m.split("=", 1) for m in args.map)
        version, rows, created = HoldingsStore(engine).import_file(
            args.isin,
            args.file,
            date.fromisoformat(args.as_of),
            args.source,
            mapping,
            args.delimiter,
        )
    except (HoldingsError, ValueError, OSError) as exc:
        print(f"foliosimlab data holdings: {exc}", file=sys.stderr)
        return 1
    print(f"{'imported' if created else 'unchanged'}: version {version}, {rows} rows", flush=True)
    return 0


def data_fundamentals(instrument: str | None, user_agent: str | None) -> int:
    from datetime import date

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.edgar import fetch_fundamentals

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    run_migrations(engine)
    try:
        n, report = fetch_fundamentals(engine, data_dir, date.today(), instrument, user_agent)
    except (ProviderError, ValueError) as exc:
        print(f"foliosimlab data fundamentals: {exc}", file=sys.stderr)
        return 1
    for line in report.skipped:
        print(f"  skipped {line}", file=sys.stderr)
    print(f"appended {n} observations", flush=True)
    return 0


def data_esef(args: argparse.Namespace) -> int:
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data import esef

    data_dir = resolve_data_dir()
    try:
        if args.esef_command == "import":
            n, report = esef.import_report(
                data_dir, args.path, args.entity, esef.parse_available_at(args.available_at)
            )
        else:
            n, report = esef.fetch_reports(data_dir, args.lei, args.entity)
    except ProviderError as exc:
        print(f"foliosimlab data esef: {exc}", file=sys.stderr)
        return 1
    for reason, count in sorted(report.skipped.items()):
        print(f"  skipped {count} facts: {reason}", file=sys.stderr)
    print(f"appended {n} observations", flush=True)
    return 0


def data_macro_fred(series: str | None) -> int:
    from datetime import date

    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.macro_fred import fetch_macro

    try:
        n, report = fetch_macro(resolve_data_dir(), date.today(), series)
    except (ProviderError, ValueError) as exc:
        print(f"foliosimlab data macro: {exc}", file=sys.stderr)
        return 1
    for line in report.skipped:
        print(f"  skipped {line}", file=sys.stderr)
    print(f"appended {n} observations", flush=True)
    return 0


def backup_command(args: argparse.Namespace) -> int:
    from foliosimlab.app import backup
    from foliosimlab.app.db import make_engine
    from foliosimlab.app.paths import resolve_data_dir

    data_dir = resolve_data_dir()
    try:
        if args.backup_command == "create":
            info = backup.create_backup(data_dir, include_cache=args.include_cache)
            print(info.path)
        elif args.backup_command == "list":
            for i in backup.list_backups(data_dir):
                cache = "cache" if i.includes_cache else "-"
                print(f"{i.name}\t{i.created_at}\tv{i.app_version}\t{i.schema_revision}\t{cache}")
        else:
            engine = make_engine(data_dir)
            pre = backup.restore_backup(engine, data_dir, args.path)
            print(f"restored; previous state saved as {pre.path if pre else '(none)'}")
    except backup.BackupError as exc:
        print(f"foliosimlab backup: {exc}", file=sys.stderr)
        return 1
    return 0


def research_optimise(args: argparse.Namespace) -> int:
    import json

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.optimise_service import run_optimise
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.store import MarketStore
    from foliosimlab.perf.optimise import OptimiseError

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    run_migrations(engine)
    try:
        result = run_optimise(
            engine, MarketStore(data_dir), args.portfolio, objective=args.objective,
            as_of=args.as_of, risk_aversion=args.risk_aversion, max_weight=args.max_weight,
        )  # fmt: skip
    except OptimiseError as exc:
        print(f"foliosimlab research optimise: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def sim_counterfactual(args: argparse.Namespace) -> int:
    import json

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.store import MarketStore
    from foliosimlab.sim.counterfactual import (
        Alternative,
        CounterfactualError,
        run_counterfactual,
    )
    from foliosimlab.strategy.factory import parse_strategy_yaml

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    run_migrations(engine)
    try:
        strategy = None
        if args.strategy is not None:
            strategy = parse_strategy_yaml(args.strategy.read_text(encoding="utf-8"))
        alt = Alternative(args.alternative, strategy, args.version, args.decision)
        result = run_counterfactual(
            engine, MarketStore(data_dir), args.portfolio, alt, args.fork_date, args.risk_free
        )
    except KeyError:
        print("foliosimlab sim counterfactual: sim.portfolio_unknown", file=sys.stderr)
        return 1
    except (CounterfactualError, ValueError, OSError) as exc:
        print(f"foliosimlab sim counterfactual: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    print("Simulation, not investment advice.", file=sys.stderr)
    return 0


def research_compare(args: argparse.Namespace) -> int:
    import json

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.store import MarketStore
    from foliosimlab.research.benchmarks import BenchmarkError, BenchmarkRef, BenchmarkRegistry
    from foliosimlab.research.comparison import ComparisonError, build_comparison, write_report

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    run_migrations(engine)
    try:
        refs = []
        for text_ in args.benchmark:
            name, _, version = text_.partition("@")
            refs.append(BenchmarkRef(name, int(version)))
        report = build_comparison(
            engine, MarketStore(data_dir), BenchmarkRegistry(engine), args.portfolio, refs,
            args.start, args.end, args.risk_free, args.counterfactual_from,
        )  # fmt: skip
        files = write_report(report, data_dir)
    except KeyError:
        print("foliosimlab research compare: sim.portfolio_unknown", file=sys.stderr)
        return 1
    except (ComparisonError, BenchmarkError, ValueError, OSError) as exc:
        print(f"foliosimlab research compare: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({k: str(v) for k, v in files.items()}, indent=2))
    print("Simulation, not investment advice.", file=sys.stderr)
    return 0


def knowledge_command(args: argparse.Namespace) -> int:
    import json

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.knowledge import KnowledgeError, KnowledgeStore

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    run_migrations(engine)
    store = KnowledgeStore(engine, data_dir)
    as_of = getattr(args, "as_of", None) or datetime.now(UTC)
    try:
        if args.knowledge_command == "import":
            doc, new = store.import_document(
                args.path, args.entity, args.available_at, title=args.title, source=args.source,
                published_at=args.published_at, licence_note=args.licence_note,
                media_type=args.media_type,
            )  # fmt: skip
            print(f"{'imported' if new else 'unchanged'}\t{doc.sha256}\t{doc.title}")
        elif args.knowledge_command == "search":
            for h in store.search(args.query, args.entity, as_of=as_of):
                print(f"{h.document_sha256}\t{h.section_ordinal}\t{h.title}\t{h.snippet}")
        elif args.knowledge_command == "extract":
            from foliosimlab.api.llm import ready_provider
            from foliosimlab.data.observations import ObservationStore
            from foliosimlab.knowledge import extract_facts
            from foliosimlab.llm import LlmError

            try:
                provider, model = ready_provider(engine)
            except LlmError as exc:
                raise KnowledgeError("knowledge.llm_not_ready") from exc
            rep = extract_facts(
                store, ObservationStore(data_dir), provider, model, args.document, args.fields
            )
            for o in rep.outcomes:
                print(f"{o.status}\t{o.field}\t{o.period}\t{o.reason_key or ''}")
            print("Simulation, not investment advice.", file=sys.stderr)
        else:
            for f in store.facts(
                args.entity, status=args.status, document_sha256=args.document, as_of=as_of
            ):
                print(
                    json.dumps(
                        {
                            "id": f.id, "entity": f.entity_id, "field": f.field,
                            "value": str(f.value), "unit": f.unit, "period": f.period,
                            "status": f.status, "document": f.document_sha256,
                            "section": f.section_ordinal, "span": [f.char_start, f.char_end],
                            "quote": f.quote, "method": f.method,
                        },
                        ensure_ascii=False,
                    )
                )  # fmt: skip
    except KnowledgeError as exc:
        print(f"foliosimlab knowledge: {exc}", file=sys.stderr)
        return 1
    return 0


def research_benchmarks(command: str) -> int:
    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.research.benchmarks import BenchmarkError, BenchmarkRegistry

    engine = make_engine(resolve_data_dir())
    run_migrations(engine)
    registry = BenchmarkRegistry(engine)
    try:
        if command == "register":
            for ref, new in registry.register():
                print(f"{'registered' if new else 'unchanged'}\t{ref}")
        else:
            for r in registry.list():
                print(f"{r.definition.ref}\t{r.content_hash}\t{r.registered_at.isoformat()}")
    except BenchmarkError as exc:
        print(f"foliosimlab research benchmarks: {exc}", file=sys.stderr)
        return 1
    return 0


def _load_instruments(
    engine: Engine, ids: Iterable[str], optional: Iterable[str] = ()
) -> dict[str, Instrument]:
    """``ids`` must be known; ``optional`` ones are skipped if they cannot be held."""
    from foliosimlab.app.instrument_registry import TYPES, ledger_instrument
    from foliosimlab.core.instruments import simulatable
    from foliosimlab.data.instruments import InstrumentMaster

    master = InstrumentMaster(engine)
    instruments = {}
    required = set(ids)
    for iid in required | set(optional):
        m = master.get(iid)
        if m is None or m.type not in TYPES:
            if iid not in required:
                continue
            raise ValueError(f"instrument {iid!r} unknown or not modelled")
        if iid not in required and not simulatable(m.currency):
            continue  # the run rejects the action with its reason
        instruments[iid] = ledger_instrument(m)
    return instruments


def _variant_message(engine: Engine, reason: str) -> str:
    """The text of a ``variants.<reason>`` key in the UI language."""
    import json

    from foliosimlab.app.language import get_language
    from foliosimlab.research.comparison import asset_text

    return str(
        json.loads(asset_text("locales", f"{get_language(engine)}.json"))["variants"][reason]
    )


def strategy_variants(args: argparse.Namespace) -> int:
    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.ledger_service import LedgerService
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.store import MarketStore
    from foliosimlab.research.benchmarks import BenchmarkRegistry
    from foliosimlab.research.walkforward import report_json
    from foliosimlab.sim.engine import Simulator
    from foliosimlab.sim.received import announced_instruments
    from foliosimlab.strategy.variants import (
        adopt_variant,
        evaluate_variants,
        parse_variants,
    )

    try:
        data_dir = resolve_data_dir()
        engine = make_engine(data_dir)
        run_migrations(engine)
        store = MarketStore(data_dir)
        if args.variants_command == "adopt":
            done = adopt_variant(engine, store, args.portfolio, args.evaluation, args.variant)
            print(f"version {done['version']} effective {done['effective_from']}: {done['reason']}")
            return 0
        cfg = parse_variants(args.config.read_text(encoding="utf-8"))
        registry = BenchmarkRegistry(engine)
        registered = registry.get(cfg.benchmark)
        ids = set(
            Simulator(LedgerService(engine), store, engine).config(args.portfolio).instruments
        )
        ids |= set(registered.definition.instruments if registered else ())
        instruments = _load_instruments(engine, ids, announced_instruments(store, ids))
        result = evaluate_variants(engine, store, instruments, registry, args.portfolio, cfg)
    except (OSError, ValueError, KeyError) as exc:  # VariantError is a ValueError
        message = str(exc)
        if message == "variants.evaluation_outdated":
            message += f": {_variant_message(engine, 'evaluation_outdated')}"
        print(f"foliosimlab strategy: {message}", file=sys.stderr)
        return 1
    text = report_json(result)
    if args.output is None:
        print(text, end="")
    else:
        args.output.write_text(text, encoding="utf-8")
        print(f"evaluation {result['id']} -> {args.output}")
    return 0


def research_walkforward(config: Path, output: Path | None) -> int:
    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.data.store import MarketStore
    from foliosimlab.research.benchmarks import BenchmarkRegistry
    from foliosimlab.research.walkforward import parse_spec, report_json, run_walkforward
    from foliosimlab.sim.received import announced_instruments

    try:
        spec = parse_spec(config.read_text(encoding="utf-8"))
        data_dir = resolve_data_dir()
        engine = make_engine(data_dir)
        run_migrations(engine)
        registry = BenchmarkRegistry(engine)
        registered = registry.get(spec.benchmark)  # unknown ones are refused by the run
        bench_ids = registered.definition.instruments if registered else ()
        store = MarketStore(data_dir)
        ids = {*spec.sim.instruments, *bench_ids}
        instruments = _load_instruments(engine, ids, announced_instruments(store, ids))
        report = run_walkforward(spec, store, instruments, registry)
    except (OSError, ValueError, KeyError) as exc:
        print(f"foliosimlab research: {exc}", file=sys.stderr)
        return 1
    text = report_json(report)
    if output is None:
        print(text, end="")
    else:
        output.write_text(text, encoding="utf-8")
        print(f"report {report['config_hash']} -> {output}")
    return 0


def research_features_build(config: Path) -> int:
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.research.features import build_snapshot, parse_config

    try:
        cfg = parse_config(config.read_text(encoding="utf-8"))
        snap = build_snapshot(resolve_data_dir(), cfg.universe, cfg.dates, cfg.features)
    except (OSError, ValueError) as exc:
        print(f"foliosimlab research: {exc}", file=sys.stderr)
        return 1
    print(f"snapshot {snap.snapshot_id} -> {snap.path}")
    return 0


def research_forecast(args: argparse.Namespace) -> int:
    import json

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.research import forecast
    from foliosimlab.research.models import ModelRegistry, RegistryError
    from foliosimlab.research.report_html import render_forecast

    try:
        if args.forecast_command == "report":
            report = json.loads(args.input.read_text(encoding="utf-8"))
            if args.conformal and "conformal" not in report:
                raise ValueError("report has no conformal section (train with --conformal)")
            out = args.output or args.input.with_suffix(".html")
            bench = args.benchmark and json.loads(args.benchmark.read_text(encoding="utf-8"))
            out.write_text(render_forecast(report, bench), encoding="utf-8")
            print(out)
            return 0
        if args.forecast_command == "benchmark":
            from foliosimlab.research import chronos_bench

            data_dir = resolve_data_dir()
            config = forecast.parse_config(args.config.read_text(encoding="utf-8"))
            predictor = chronos_bench.load_predictor(data_dir, download=args.download)
            bench = chronos_bench.benchmark(data_dir, config, predictor)
            out = args.output or data_dir / forecast.FORECASTS_DIR / f"{bench['model_id']}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(forecast.report_json(bench), encoding="utf-8")
            print(f"{out}\t{chronos_bench.LABEL}")
            return 0
        data_dir = resolve_data_dir()
        engine = make_engine(data_dir)
        run_migrations(engine)
        config = forecast.parse_config(args.config.read_text(encoding="utf-8"))
        if args.conformal:
            config.setdefault("conformal", {})
        report, registered = forecast.train(data_dir, config, ModelRegistry(engine, data_dir))
        out = args.output or data_dir / forecast.FORECASTS_DIR / f"{report['model_id']}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(forecast.report_json(report), encoding="utf-8")
        print(f"{out}\t{len(registered)} model versions registered")
    except (RegistryError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"foliosimlab research forecast: {exc}", file=sys.stderr)
        return 1
    return 0


def research_models(args: argparse.Namespace) -> int:
    import json
    from datetime import datetime

    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.research.benchmarks import BenchmarkRef, BenchmarkRegistry
    from foliosimlab.research.gates import GateError, evaluate, gate_hash, verify_gates
    from foliosimlab.research.models import ModelRegistry, RegistryError

    data_dir = resolve_data_dir()
    engine = make_engine(data_dir)
    run_migrations(engine)
    reg = ModelRegistry(engine, data_dir)
    try:
        if args.models_command == "train":
            from foliosimlab.research.ranking import parse_config, train

            print(
                json.dumps(
                    train(data_dir, parse_config(args.config.read_text(encoding="utf-8")), reg),
                    indent=2,
                    sort_keys=True,
                )
            )
            return 0
        if args.models_command == "list":
            for m in reg.list_models():
                print(f"{m.model_id}\tv{m.version}\t{m.kind}\t{m.status}\t{m.created_at}")
            return 0
        if args.models_command == "calibration":
            from foliosimlab.research.calibration import write_report

            path, digest = write_report(reg, args.model_id, args.version, args.input)
            print(f"{path}\t{digest}")
            return 0
        if args.models_command == "promote":
            m = reg.get(args.model_id, args.version)
            gates = verify_gates(engine, m.created_at)
            champions = [x for x in reg.list_models(m.model_id) if x.status == "champion"]
            if champions:
                champion = champions[0]
                if champion.benchmark_id != m.benchmark_id:
                    raise GateError("champion and challenger benchmarks differ")
                baseline = champion.metrics
            else:
                if args.benchmark_metrics is None:
                    raise GateError("first promotion requires --benchmark-metrics")
                baseline_data = json.loads(args.benchmark_metrics.read_text(encoding="utf-8"))
                ref = BenchmarkRef(m.benchmark_id, baseline_data["version"])
                BenchmarkRegistry(engine).verify(ref, datetime.fromisoformat(m.created_at))
                if baseline_data["benchmark_id"] != m.benchmark_id:
                    raise GateError("benchmark metrics do not match model benchmark")
                baseline = baseline_data["metrics"]
            results = evaluate(m.metrics, baseline, gates)
            for name, passed in results.items():
                print(f"{name}: {'PASS' if passed else 'FAIL'}")
            reg.promote(m, results, gate_version=gates["version"], gate_hash=gate_hash(gates))
            return 0
        rows = reg.list_models(args.model_id)
        if not rows:
            raise RegistryError(f"unknown model {args.model_id!r}")
        m = rows[-1] if args.version is None else reg.get(args.model_id, args.version)
        out = {k: (v.isoformat() if isinstance(v, date) else str(v) if k == "status" else v)
               for k, v in asdict(m).items()}  # fmt: skip
        out["history"] = reg.history(m.model_id, m.version)
        from sqlalchemy import text

        with engine.connect() as conn:
            reports = (
                conn.execute(
                    text(
                        "SELECT path,sha256,html_path,html_sha256 FROM model_calibration "
                        "WHERE model_id=:m AND version=:v ORDER BY sha256"
                    ),
                    {"m": m.model_id, "v": m.version},
                )
                .mappings()
                .all()
            )
        out["calibration_reports"] = [dict(report) for report in reports]
        print(json.dumps(out, indent=2, sort_keys=True))
    except (RegistryError, GateError, OSError, ValueError, KeyError) as exc:
        print(f"foliosimlab research: {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "version":
        print(__version__)
        return 0
    if args.command == "mcp":
        from foliosimlab.app.server import create_app
        from foliosimlab.mcp.server import make_mcp

        make_mcp(create_app()).run(transport="stdio")
        return 0
    if args.command == "research":
        if args.research_command == "features":
            return research_features_build(args.config)
        if args.research_command == "gates":
            from foliosimlab.app.db import make_engine, run_migrations
            from foliosimlab.app.paths import resolve_data_dir
            from foliosimlab.research.gates import GateError, register_gates

            try:
                engine = make_engine(resolve_data_dir())
                run_migrations(engine)
                print(register_gates(engine))
                return 0
            except GateError as exc:
                print(f"foliosimlab research: {exc}", file=sys.stderr)
                return 1
        if args.research_command == "optimise":
            return research_optimise(args)
        if args.research_command == "forecast":
            return research_forecast(args)
        if args.research_command == "models":
            return research_models(args)
        if args.research_command == "compare":
            return research_compare(args)
        if args.research_command == "benchmarks":
            return research_benchmarks(args.benchmarks_command)
        return research_walkforward(args.config, args.output)
    if args.command == "knowledge":
        return knowledge_command(args)
    if args.command == "strategy":
        return strategy_variants(args)
    if args.command == "sim":
        return sim_counterfactual(args)
    if args.command == "backup":
        return backup_command(args)
    if args.command in ("install-desktop", "uninstall-desktop"):
        from foliosimlab.app import desktop_entry

        if sys.platform != "linux":
            print("foliosimlab: install-desktop is only needed on Linux", file=sys.stderr)
            return 1
        install = args.command == "install-desktop"
        for path in desktop_entry.install() if install else desktop_entry.uninstall():
            print(path)
        return 0
    if args.command == "desktop":
        from foliosimlab.app.desktop import run_desktop

        return run_desktop(static_dir=args.static_dir, port=args.port, headless=args.headless)
    if args.command == "instruments":
        return instruments_command(args)
    if args.command == "data":
        if args.data_command == "macro":
            return data_macro_fred(args.series) if args.source == "fred" else data_macro_ecb()
        if args.data_command == "holdings":
            return data_holdings_import(args)
        if args.data_command == "esef":
            return data_esef(args)
        if args.data_command == "fundamentals":
            return data_fundamentals(args.instrument, args.user_agent)
        return data_update()

    import uvicorn

    from foliosimlab.app.paths import resolve_data_dir
    from foliosimlab.app.server import create_app
    from foliosimlab.app.updater import startup_guard

    early = startup_guard(resolve_data_dir(), __version__)
    if early is not None:
        return early
    port = args.port if args.port is not None else free_port()
    app = create_app(static_dir=args.static_dir, mcp_http=args.mcp_http)
    print(f"FolioSimLab: http://{HOST}:{port}/", flush=True)
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="info"))
    updater = app.state.updater
    updater.launch_args = ["serve", "--port", str(port)]
    if args.static_dir is not None:
        updater.launch_args += ["--static-dir", str(args.static_dir)]
    if args.mcp_http:
        updater.launch_args.append("--mcp-http")
    updater.stop_hooks.append(lambda: setattr(server, "should_exit", True))
    server.run()
    return int(updater.finish(0))


if __name__ == "__main__":
    raise SystemExit(main())
