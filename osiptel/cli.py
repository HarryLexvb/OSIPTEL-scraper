"""Command line interface. Nothing here asks questions on standard input."""

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict
from pathlib import Path
from typing import IO

from osiptel.config import (
    MAX_WORKERS,
    MIN_INTERVAL_FLOOR,
    RESUME_POLICIES,
    Settings,
    proxy_from_env,
    redact,
    secrets_of,
)
from osiptel.inputs import InputData, read_rucs
from osiptel.models import (
    DONE_STATUSES,
    BrowserFailure,
    ConfigError,
    InputError,
    StorageError,
)
from osiptel.runner import Client, Runner, SessionReport
from osiptel.storage import RunStore, atomic_write

EXIT_OK = 0
EXIT_PARTIAL = 1  # some documents are still not done
EXIT_USAGE = 2  # bad options, configuration or input
EXIT_BLOCKED = 3  # the site refused or showed an unanswered CAPTCHA
EXIT_ERROR = 4  # storage, browser or unexpected failure
EXIT_INTERRUPTED = 130

ClientFactory = Callable[[Settings], AbstractAsyncContextManager[Client]]


def build_parser() -> argparse.ArgumentParser:
    defaults = Settings()
    parser = argparse.ArgumentParser(
        prog="python -m osiptel",
        description="Look up the phone lines registered to RUC numbers in OSIPTEL.",
        epilog="Exit codes: 0 all done, 1 partial, 2 bad input or options, 3 blocked by the "
        "site, 4 error, 130 interrupted.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="query the RUCs of a CSV file (resumable)")
    run.add_argument("input", type=Path, help="CSV file with a 'RUC' column (never modified)")
    run.add_argument(
        "--output", "-o", type=Path, help="run directory (default: osiptel_output/<name>-<id>)"
    )
    run.add_argument(
        "--workers",
        type=int,
        default=defaults.workers,
        help=f"parallel pages, 1..{MAX_WORKERS} (default %(default)s)",
    )
    run.add_argument(
        "--min-interval",
        type=float,
        default=defaults.min_interval,
        help=f"seconds between query starts, >= {MIN_INTERVAL_FLOOR} (default %(default)s)",
    )
    run.add_argument(
        "--timeout",
        type=float,
        default=defaults.timeout,
        help="seconds to wait for the site (default %(default)s)",
    )
    run.add_argument(
        "--challenge-timeout",
        type=float,
        default=defaults.challenge_timeout,
        help="seconds you have to solve a CAPTCHA (default %(default)s)",
    )
    run.add_argument(
        "--retries",
        type=int,
        default=defaults.retries,
        help="extra attempts per document (default %(default)s)",
    )
    run.add_argument(
        "--retry-delay",
        type=float,
        default=defaults.retry_delay,
        help="first retry pause in seconds, then doubled (default %(default)s)",
    )
    run.add_argument(
        "--budget-mb",
        type=float,
        help="stop before the ESTIMATED traffic of this run directory passes this",
    )
    run.add_argument(
        "--estimated-kb-per-query",
        type=float,
        default=defaults.estimated_kb_per_query,
        help="assumed traffic per attempt, not measured (default %(default)s)",
    )
    run.add_argument(
        "--resume",
        choices=RESUME_POLICIES,
        default=defaults.resume,
        help="all: pending, failed and incomplete; pending: untouched only; never: require a new "
        "directory (default %(default)s)",
    )
    run.add_argument(
        "--headless", action="store_true", help="no window; a CAPTCHA challenge stops the run"
    )
    run.add_argument("--skip-invalid", action="store_true", help="ignore rows without a valid RUC")
    run.add_argument(
        "--shutdown-timeout",
        type=float,
        default=defaults.shutdown_timeout,
        help="seconds to let active queries finish after Ctrl+C (default %(default)s)",
    )
    run.add_argument(
        "--max-consecutive-failures",
        type=int,
        default=defaults.max_consecutive_failures,
        help="stop after this many failed documents in a row (default %(default)s)",
    )
    run.add_argument(
        "--max-pages",
        type=int,
        default=defaults.max_pages,
        help="result pages per document before giving up (default %(default)s)",
    )
    run.add_argument("--ascii", action="store_true", help="export without accents or tildes")

    export = commands.add_parser("export", help="rebuild the CSV files of a run directory")
    export.add_argument("output", type=Path)
    export.add_argument("--ascii", action="store_true", help="export without accents or tildes")

    status = commands.add_parser("status", help="show the totals of a run directory")
    status.add_argument("output", type=Path)
    return parser


def settings_from(args: argparse.Namespace, env: dict[str, str]) -> Settings:
    return Settings(
        workers=args.workers,
        min_interval=args.min_interval,
        timeout=args.timeout,
        challenge_timeout=args.challenge_timeout,
        retries=args.retries,
        retry_delay=args.retry_delay,
        budget_mb=args.budget_mb,
        estimated_kb_per_query=args.estimated_kb_per_query,
        resume=args.resume,
        headless=args.headless,
        shutdown_timeout=args.shutdown_timeout,
        max_consecutive_failures=args.max_consecutive_failures,
        max_pages=args.max_pages,
        proxy=proxy_from_env(env),
    )


class _RedactingFormatter(logging.Formatter):
    def __init__(self, secrets: list[str]) -> None:
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self.secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), self.secrets)


def _start_logging(directory: Path, secrets: list[str]) -> list[logging.Handler]:
    logger = logging.getLogger("osiptel")
    logger.setLevel(logging.INFO)
    handlers: list[logging.Handler] = [
        logging.StreamHandler(sys.stderr),
        logging.FileHandler(directory / "run.log", encoding="utf-8"),
    ]
    for handler in handlers:
        handler.setFormatter(_RedactingFormatter(secrets))
        logger.addHandler(handler)
    return handlers


def _stop_logging(handlers: list[logging.Handler]) -> None:
    for handler in handlers:
        logging.getLogger("osiptel").removeHandler(handler)
        handler.close()


def _default_client(settings: Settings) -> AbstractAsyncContextManager[Client]:
    from osiptel.client import SiteClient  # imported late so --help needs no browser

    return SiteClient(settings)


async def _execute(
    store: RunStore, settings: Settings, factory: ClientFactory, report: SessionReport
) -> None:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    current = asyncio.current_task()
    assert current is not None

    def on_signal(*_: object) -> None:
        if stop.is_set():  # second Ctrl+C: stop now
            loop.call_soon_threadsafe(current.cancel)
        else:
            print("Stopping after the active queries. Press Ctrl+C again to force.", flush=True)
            loop.call_soon_threadsafe(stop.set)

    previous = {sig: signal.signal(sig, on_signal) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        async with factory(settings) as client:
            await Runner(store, client, settings, stop, report=report).run()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _exit_code(report: SessionReport, counts: dict[str, int]) -> int:
    if report.stop_reason == "interrupted":
        return EXIT_INTERRUPTED
    if report.stop_reason == "blocked":
        return EXIT_BLOCKED
    unfinished = sum(total for status, total in counts.items() if status not in DONE_STATUSES)
    return EXIT_PARTIAL if unfinished else EXIT_OK


def _protect_files(source: Path, output: Path) -> None:
    """Never write over the input, or over CSV files that are not from this tool's state."""
    written = [output / name for name in ("queries.csv", "lines.csv")]
    if any(path.exists() and path.samefile(source) for path in written):
        raise InputError("The input would be overwritten by the output; use another --output")
    if not (output / "state.db").exists() and any(path.exists() for path in written):
        raise InputError(f"{output} already has CSV files from elsewhere; use another --output")


def _run(args: argparse.Namespace, env: dict[str, str], factory: ClientFactory) -> int:
    settings = settings_from(args, env)
    data: InputData = read_rucs(args.input, skip_invalid=args.skip_invalid)
    output: Path = args.output or (
        Path("osiptel_output") / f"{args.input.stem}-{data.dataset_id[:8]}"
    )
    _protect_files(args.input, output)
    with RunStore(output) as store:
        if settings.resume == "never" and store.dataset_id() is not None:
            raise InputError("--resume never needs a new --output directory")
        store.bind(data.dataset_id, data.rucs)
        handlers = _start_logging(output, secrets_of(settings))
        logger = logging.getLogger("osiptel")
        try:
            logger.info(
                "%d document(s), %d duplicate(s) ignored, %d invalid row(s) skipped",
                len(data.rucs),
                data.duplicates,
                len(data.invalid_lines),
            )
            report = SessionReport()
            code: int | None = None
            if store.candidates(settings.resume):
                try:
                    asyncio.run(_execute(store, settings, factory, report))
                except (asyncio.CancelledError, KeyboardInterrupt):
                    report.stop_reason = "interrupted"
                except BrowserFailure as error:
                    report.stop_reason, code = "browser_error", EXIT_ERROR
                    logger.error("%s", error)
            counts = store.counts()
            code = _exit_code(report, counts) if code is None else code
            exported = True
            try:
                store.export(ascii_only=args.ascii)
            except StorageError as error:
                exported = False
                logger.error("Could not export CSV: %s", error)
                code = _storage_failure_code(code)
                if report.stop_reason == "completed":
                    report.stop_reason = "export_error"
            try:
                _write_summary(output, store, settings, report, counts, code, exported)
            except StorageError as error:
                logger.error("Could not write summary (any older one is out of date): %s", error)
                return _storage_failure_code(code)
            logger.info(
                "Finished (%s). Whole run: %s",
                report.stop_reason,
                ", ".join(f"{name}={total}" for name, total in counts.items()),
            )
            logger.info("Results in %s", output.resolve())
            return code
        finally:
            _stop_logging(handlers)


def _storage_failure_code(code: int) -> int:
    """A block or an interruption matters more to the caller than a file not written."""
    return EXIT_ERROR if code in (EXIT_OK, EXIT_PARTIAL) else code


def _write_summary(
    output: Path,
    store: RunStore,
    settings: Settings,
    report: SessionReport,
    counts: dict[str, int],
    code: int,
    csv_exported: bool,
) -> None:
    attempts = store.total_attempts()
    summary = {
        "exit_code": code,
        "csv_exported": csv_exported,
        "this_session": asdict(report),
        "whole_run": {
            "documents": counts,
            "lines": store.line_count(),
            "attempts": attempts,
            "estimated_traffic_mb": round(attempts * settings.estimated_kb_per_query / 1024, 2),
        },
    }

    def write(handle: IO[str]) -> None:
        json.dump(summary, handle, indent=2)

    atomic_write(output / "summary.json", write, "utf-8")


def main(
    argv: Sequence[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    client_factory: ClientFactory = _default_client,
) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "run":
            return _run(args, dict(os.environ) if env is None else env, client_factory)
        if not (args.output / "state.db").is_file():
            raise InputError(f"No run found in {args.output}")
        with RunStore(args.output) as store:
            if args.command == "export":
                for path in store.export(ascii_only=args.ascii):
                    print(path)
            else:
                print(json.dumps({"documents": store.counts(), "lines": store.line_count()}))
        return EXIT_OK
    except (ConfigError, InputError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return EXIT_USAGE
    except StorageError as error:
        print(f"Storage error: {error}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
