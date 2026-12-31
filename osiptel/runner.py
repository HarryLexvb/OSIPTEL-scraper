"""Schedules queries, retries and shutdown.

A result is written to the store before the next one is requested, so there is
no in-memory result queue that could be lost. A query that is interrupted keeps
the status it had and is picked up by the next run.
"""

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from osiptel.config import Settings, redact, secrets_of
from osiptel.models import (
    BlockedError,
    PhoneLine,
    QueryError,
    QueryStatus,
    mask_document,
    mask_numbers,
)
from osiptel.storage import RunStore


class Client(Protocol):
    async def query(self, ruc: str) -> Sequence[PhoneLine]: ...


@dataclass
class SessionReport:
    """What happened in this run only."""

    stop_reason: str = "completed"
    attempts: int = 0
    success: int = 0
    empty: int = 0
    failed: int = 0
    incomplete: int = 0
    lines: int = 0
    not_started: int = 0


class RateLimiter:
    """Spaces the start of queries across all workers."""

    def __init__(self, min_interval: float) -> None:
        self.min_interval = min_interval
        self._next_start = 0.0
        self._lock = asyncio.Lock()

    async def wait(self, stop: asyncio.Event) -> bool:
        """Wait for a turn. Returns False if the run is stopping."""
        async with self._lock:
            loop = asyncio.get_running_loop()
            await _sleep(self._next_start - loop.time(), stop)
            if stop.is_set():
                return False
            self._next_start = loop.time() + self.min_interval
            return True


async def _sleep(seconds: float, stop: asyncio.Event) -> None:
    if seconds <= 0:
        return
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)


class Runner:
    def __init__(
        self,
        store: RunStore,
        client: Client,
        settings: Settings,
        stop: asyncio.Event,
        *,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float, asyncio.Event], Awaitable[None]] = _sleep,
        report: SessionReport | None = None,
    ) -> None:
        self.store = store
        self.client = client
        self.settings = settings
        self.stop = stop
        self.limiter = limiter or RateLimiter(settings.min_interval)
        self.sleep = sleep
        self.report = report or SessionReport()
        self.logger = logging.getLogger("osiptel.runner")
        self._pending: deque[str] = deque()
        self._consecutive_failures = 0

    def budget_left(self) -> bool:
        """Estimated traffic of all attempts in this run directory, plus one more."""
        if self.settings.budget_mb is None:
            return True
        used_kb = self.store.total_attempts() * self.settings.estimated_kb_per_query
        return used_kb + self.settings.estimated_kb_per_query <= self.settings.budget_mb * 1024

    def _halt(self, reason: str) -> None:
        if self.report.stop_reason == "completed":
            self.report.stop_reason = reason
        self.stop.set()

    async def run(self) -> SessionReport:
        self._pending = deque(self.store.candidates(self.settings.resume))
        workers = [
            asyncio.create_task(self._worker())
            for _ in range(min(self.settings.workers, len(self._pending)))
        ]
        try:
            await self._supervise(workers)
        finally:
            for task in workers:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            self.report.not_started = len(self._pending)
        return self.report

    async def _supervise(self, workers: list["asyncio.Task[None]"]) -> None:
        async def wait_for_stop() -> None:
            await self.stop.wait()

        stopping = asyncio.create_task(wait_for_stop())
        running: set[asyncio.Task[None]] = set(workers)
        try:
            while running and not self.stop.is_set():
                done, _ = await asyncio.wait(
                    {*running, stopping}, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done & running:
                    running.discard(task)
                    task.result()  # a storage error or bug ends the run loudly
            if self.stop.is_set() and self.report.stop_reason == "completed":
                self.report.stop_reason = "interrupted"
            if running:
                finished, late = await asyncio.wait(running, timeout=self.settings.shutdown_timeout)
                for task in finished:
                    task.result()
                if late:
                    self.logger.warning(
                        "%d query(ies) did not finish in time and stay unfinished", len(late)
                    )
        finally:
            stopping.cancel()

    async def _worker(self) -> None:
        while self._pending and not self.stop.is_set():
            if not self.budget_left():
                self._halt("budget")
                return
            ruc = self._pending.popleft()
            if not await self._process(ruc):
                self._pending.appendleft(ruc)
                return

    async def _process(self, ruc: str) -> bool:
        """Query one document. Returns False if it was never attempted."""
        label = mask_document(ruc)
        status = QueryStatus.FAILED
        for attempt in range(self.settings.retries + 1):
            turn = await self.limiter.wait(self.stop)
            if turn and not self.budget_left():
                self._halt("budget")
                turn = False
            if not turn:
                if attempt:  # it was tried and failed; only the retries are lost
                    self._count_failure(status)
                return attempt > 0
            self.store.record_attempt(ruc)
            self.report.attempts += 1
            try:
                lines = await self.client.query(ruc)
            except BlockedError as error:
                self._fail(ruc, error.status, error.code, str(error))
                self.logger.error("Stopping: %s", self._clean(str(error)))
                self._halt("blocked")
                return True
            except QueryError as error:
                if self.stop.is_set() and self.report.stop_reason in ("completed", "interrupted"):
                    return True  # caused by Ctrl+C; leave the status as it was
                status, code, detail = error.status, error.code, str(error)
            except Exception as error:  # noqa: BLE001 - boundary: log and keep going
                detail = f"{type(error).__name__}: {error}"
                status, code = QueryStatus.FAILED, "internal_error"
                self.logger.error("Unexpected error on %s: %s", label, self._clean(detail))
            else:
                status = self.store.save_result(ruc, lines)
                self._consecutive_failures = 0
                if status is QueryStatus.EMPTY:
                    self.report.empty += 1
                else:
                    self.report.success += 1
                    self.report.lines += len(lines)
                self.logger.info("%s: %s, %d line(s)", label, status.value, len(lines))
                return True

            self.logger.warning(
                "%s attempt %d failed (%s): %s", label, attempt + 1, code, self._clean(detail)
            )
            # Save after every attempt so an interrupted retry is still on record.
            self.store.save_failure(ruc, status, code, self._clean(detail))
            if attempt < self.settings.retries:
                await self.sleep(self.settings.retry_delay * 2**attempt, self.stop)

        self._count_failure(status)
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.settings.max_consecutive_failures:
            self.logger.error(
                "Stopping after %d consecutive failed documents", self._consecutive_failures
            )
            self._halt("too_many_failures")
        return True

    def _fail(self, ruc: str, status: QueryStatus, code: str, detail: str) -> None:
        self.store.save_failure(ruc, status, code, self._clean(detail))
        self._count_failure(status)

    def _count_failure(self, status: QueryStatus) -> None:
        if status is QueryStatus.INCOMPLETE:
            self.report.incomplete += 1
        else:
            self.report.failed += 1

    def _clean(self, text: str) -> str:
        return mask_numbers(redact(text, secrets_of(self.settings)))
