"""Durable state of one run directory.

``state.db`` (SQLite) is the only source of truth. CSV files are derived from
it and can be regenerated at any time.
"""

import csv
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import IO, Self

from osiptel.models import (
    DONE_STATUSES,
    InputError,
    PhoneLine,
    QueryStatus,
    StorageError,
)

SCHEMA_VERSION = 1
# Files written through atomic_write; a killed process can leave their temporary copy behind.
_ATOMIC_NAMES = ("queries.csv", "lines.csv", "summary.json")
# A signed number such as "+51 999" is data; anything else after a sign may be a formula.
_SIGNED_NUMBER = re.compile(r"[+-][0-9 ]*[0-9]")
# Includes the full-width forms of = + - @.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS queries (
    ruc TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    error_code TEXT,
    detail TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lines (
    ruc TEXT NOT NULL REFERENCES queries(ruc),
    seq INTEGER NOT NULL,
    modalidad TEXT NOT NULL,
    numero TEXT NOT NULL,
    operadora TEXT NOT NULL,
    PRIMARY KEY (ruc, seq)
);
"""


def _checkpoint(name: str) -> None:
    """Crash-injection point for tests. Does nothing in normal operation."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class _ProcessLock:
    """Advisory lock that the operating system releases if the process dies."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle: IO[bytes] | None = None

    def acquire(self) -> None:
        try:
            handle = self._path.open("a+b")
        except OSError as error:
            raise StorageError(f"Cannot open {self._path}: {error.strerror}") from None
        try:
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise StorageError(
                f"Another process is using this output directory: {self._path.parent}"
            ) from None
        self._handle = handle

    def release(self) -> None:
        if self._handle is not None:
            self._handle.close()  # closing releases the lock
            self._handle = None


class RunStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._lock = _ProcessLock(directory / "run.lock")
        self._db: sqlite3.Connection | None = None

    def __enter__(self) -> Self:
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as error:
            raise StorageError(f"Cannot create output directory: {error.strerror}") from None
        self._lock.acquire()
        try:
            self._remove_leftovers()
            self._open()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _remove_leftovers(self) -> None:
        """Delete temporary copies left by a killed run; they hold personal data.

        Only safe while the lock is held, so nobody is still writing them.
        """
        for name in _ATOMIC_NAMES:
            for path in self.directory.glob(f".{name}.*.tmp"):
                try:
                    path.unlink(missing_ok=True)
                except OSError as error:
                    raise StorageError(f"Cannot delete {path.name}: {error.strerror}") from None

    def _open(self) -> None:
        with self._guard():
            self._db = sqlite3.connect(self.directory / "state.db", timeout=10)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute("PRAGMA foreign_keys=ON")
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise StorageError(f"state.db has unsupported schema version {version}")
            self._db.executescript(_SCHEMA)
            self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None
        self._lock.release()

    @property
    def db(self) -> sqlite3.Connection:
        if self._db is None:
            raise StorageError("The run store is not open")
        return self._db

    @contextmanager
    def _guard(self) -> Iterator[None]:
        try:
            yield
        except sqlite3.Error as error:
            raise StorageError(f"Database error in {self.directory}: {error}") from error

    # -- dataset --------------------------------------------------------

    def dataset_id(self) -> str | None:
        with self._guard():
            row = self.db.execute("SELECT value FROM meta WHERE key='dataset_id'").fetchone()
        return None if row is None else str(row[0])

    def bind(self, dataset_id: str, rucs: Sequence[str]) -> bool:
        """Register the input set. Returns True if the directory already had state."""
        existing = self.dataset_id()
        if existing is not None:
            if existing != dataset_id:
                raise InputError(
                    "This output directory belongs to a different input set. Use another --output."
                )
            return True
        with self._guard(), self.db:
            self.db.execute("INSERT INTO meta VALUES ('dataset_id', ?)", (dataset_id,))
            self.db.executemany(
                "INSERT INTO queries (ruc, position, status, updated_at) VALUES (?, ?, ?, ?)",
                [(ruc, i, QueryStatus.PENDING, _now()) for i, ruc in enumerate(rucs)],
            )
        return False

    def candidates(self, policy: str) -> list[str]:
        """Documents still to query. Finished ones are never selected again."""
        if policy == "pending":
            wanted: tuple[str, ...] = (QueryStatus.PENDING,)
        else:
            wanted = (QueryStatus.PENDING, QueryStatus.FAILED, QueryStatus.INCOMPLETE)
        marks = ",".join("?" * len(wanted))
        with self._guard():
            rows = self.db.execute(
                f"SELECT ruc FROM queries WHERE status IN ({marks}) ORDER BY position", wanted
            ).fetchall()
        return [row[0] for row in rows]

    # -- writes ---------------------------------------------------------

    def record_attempt(self, ruc: str) -> None:
        with self._guard(), self.db:
            self.db.execute("UPDATE queries SET attempts=attempts+1 WHERE ruc=?", (ruc,))

    def save_result(self, ruc: str, lines: Sequence[PhoneLine]) -> QueryStatus:
        """Replace the lines and mark the query done in one transaction."""
        status = QueryStatus.SUCCESS if lines else QueryStatus.EMPTY
        _checkpoint("before_result")
        with self._guard(), self.db:
            self.db.execute("DELETE FROM lines WHERE ruc=?", (ruc,))
            self.db.executemany(
                "INSERT INTO lines VALUES (?, ?, ?, ?, ?)",
                [
                    (ruc, seq, line.modalidad, line.numero, line.operadora)
                    for seq, line in enumerate(lines, 1)
                ],
            )
            _checkpoint("during_result")
            self.db.execute(
                "UPDATE queries SET status=?, error_code=NULL, detail=NULL, updated_at=? "
                "WHERE ruc=?",
                (status, _now(), ruc),
            )
        _checkpoint("after_result")
        return status

    def save_failure(self, ruc: str, status: QueryStatus, code: str, detail: str) -> None:
        """Record a failure. A finished result is never downgraded."""
        with self._guard(), self.db:
            self.db.execute(
                "UPDATE queries SET status=?, error_code=?, detail=?, updated_at=? "
                "WHERE ruc=? AND status NOT IN (?, ?)",
                (status, code, detail[:500], _now(), ruc, *DONE_STATUSES),
            )

    # -- reads ----------------------------------------------------------

    def counts(self) -> dict[str, int]:
        counts = {status.value: 0 for status in QueryStatus}
        with self._guard():
            for status, total in self.db.execute(
                "SELECT status, COUNT(*) FROM queries GROUP BY status"
            ):
                counts[status] = total
        return counts

    def total_attempts(self) -> int:
        with self._guard():
            return int(
                self.db.execute("SELECT COALESCE(SUM(attempts), 0) FROM queries").fetchone()[0]
            )

    def line_count(self) -> int:
        with self._guard():
            return int(self.db.execute("SELECT COUNT(*) FROM lines").fetchone()[0])

    # -- export ---------------------------------------------------------

    def export(self, *, ascii_only: bool = False) -> tuple[Path, Path]:
        """Regenerate queries.csv and lines.csv from the database."""
        queries_path = self.directory / "queries.csv"
        lines_path = self.directory / "lines.csv"
        with self._guard():
            _write_csv(
                queries_path,
                ("ruc", "status", "line_count", "attempts", "error_code", "updated_at"),
                self.db.execute(
                    "SELECT q.ruc, q.status, "
                    "CASE WHEN q.status IN ('success','empty') THEN COUNT(l.seq) END, "
                    "q.attempts, q.error_code, q.updated_at "
                    "FROM queries q LEFT JOIN lines l ON l.ruc=q.ruc "
                    "GROUP BY q.ruc ORDER BY q.position"
                ),
                ascii_only,
            )
            _write_csv(
                lines_path,
                ("ruc", "line_number", "modalidad", "numero", "operadora"),
                self.db.execute(
                    "SELECT l.ruc, l.seq, l.modalidad, l.numero, l.operadora "
                    "FROM lines l JOIN queries q ON q.ruc=l.ruc "
                    "ORDER BY q.position, l.seq"
                ),
                ascii_only,
            )
        return queries_path, lines_path


def _to_ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return decomposed.encode("ascii", "ignore").decode("ascii")


def _cell(value: object, ascii_only: bool) -> str:
    if value is None:
        return ""
    text = str(value)
    if ascii_only:
        text = _to_ascii(text)
    # Stop spreadsheet programs from running site text as a formula.
    if text.startswith(_FORMULA_STARTS) and not _SIGNED_NUMBER.fullmatch(text):
        text = "'" + text
    return text


def atomic_write(path: Path, write: Callable[[IO[str]], None], encoding: str) -> None:
    """Write to a temporary file in the same directory, sync it, then replace."""
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding=encoding,
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            write(handle)
            handle.flush()
            os.fsync(handle.fileno())
        _checkpoint("before_replace")
        os.replace(temporary, path)
    except OSError as error:
        raise StorageError(
            f"Cannot write {path.name} ({error.strerror}). Close it if it is open in Excel; "
            "the data is safe in state.db and can be exported again."
        ) from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_csv(
    path: Path, header: Sequence[str], rows: Iterable[Sequence[object]], ascii_only: bool
) -> None:
    def write(handle: IO[str]) -> None:
        writer = csv.writer(handle)
        writer.writerow(header)
        for row in rows:
            writer.writerow([_cell(value, ascii_only) for value in row])

    atomic_write(path, write, "utf-8-sig")
