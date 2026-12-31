import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from osiptel.config import ProxySettings, Settings
from osiptel.models import BlockedError, IncompleteResult, QueryTimeout, StorageError
from osiptel.runner import RateLimiter, Runner, SessionReport
from osiptel.storage import RunStore
from tests.helpers import RUC_A, RUC_B, RUC_C, FakeClient, make_lines

RUCS = [RUC_A, RUC_B, RUC_C]
FAST = Settings(retry_delay=0, shutdown_timeout=5)


def run(
    store: RunStore,
    client: FakeClient,
    settings: Settings = FAST,
    stop: asyncio.Event | None = None,
) -> SessionReport:
    async def main() -> SessionReport:
        runner = Runner(store, client, settings, stop or asyncio.Event(), limiter=RateLimiter(0))
        return await runner.run()

    return asyncio.run(main())


@pytest.fixture
def store(tmp_path: Path):
    with RunStore(tmp_path) as opened:
        opened.bind("d", RUCS)
        yield opened


def test_retry_then_success(store: RunStore) -> None:
    client = FakeClient({RUC_A: [QueryTimeout("slow"), make_lines(2)]})
    report = run(store, client)
    assert client.calls.count(RUC_A) == 2
    assert (report.success, report.failed, report.attempts) == (3, 0, 4)


def test_failed_and_incomplete_are_retried_on_resume_and_done_ones_are_not(
    store: RunStore,
) -> None:
    settings = replace(FAST, retries=0)
    first = FakeClient({RUC_A: [QueryTimeout("x")], RUC_B: [IncompleteResult("y")], RUC_C: [[]]})
    report = run(store, first, settings)
    assert (report.failed, report.incomplete, report.empty) == (1, 1, 1)
    assert store.line_count() == 0

    second = FakeClient()
    run(store, second, settings)
    assert second.calls == [RUC_A, RUC_B]
    assert store.counts()["success"] == 2
    third = FakeClient()
    assert run(store, third, settings).attempts == 0
    assert store.line_count() == 2


def test_block_stops_the_run_without_retrying(store: RunStore) -> None:
    client = FakeClient({RUC_A: [BlockedError("captcha")]})
    report = run(store, client)
    assert report.stop_reason == "blocked"
    assert client.calls == [RUC_A]
    assert report.not_started == 2
    assert store.candidates("pending") == [RUC_B, RUC_C]


def test_consecutive_failures_open_the_circuit(store: RunStore) -> None:
    settings = replace(FAST, retries=0, max_consecutive_failures=2)
    client = FakeClient({ruc: [QueryTimeout("x")] for ruc in RUCS})
    report = run(store, client, settings)
    assert report.stop_reason == "too_many_failures"
    assert client.calls == [RUC_A, RUC_B]


def test_unexpected_exception_is_recorded_and_redacted(store: RunStore) -> None:
    settings = replace(FAST, retries=0, proxy=ProxySettings("http://h:1", "user", "s3cret"))
    run(store, FakeClient({RUC_A: [RuntimeError("auth failed for s3cret")]}), settings)
    row = store.db.execute(
        "SELECT status, error_code, detail FROM queries WHERE ruc=?", (RUC_A,)
    ).fetchone()
    assert row[:2] == ("failed", "internal_error")
    assert "s3cret" not in row[2] and "[redacted]" in row[2]
    assert "s3cret" not in repr(settings)


def test_estimated_budget_stops_new_queries_across_runs(store: RunStore) -> None:
    settings = replace(FAST, budget_mb=2, estimated_kb_per_query=1024)
    client = FakeClient()
    report = run(store, client, settings)
    assert report.stop_reason == "budget"
    assert len(client.calls) == 2
    again = FakeClient()
    assert run(store, again, settings).stop_reason == "budget"
    assert again.calls == []


def test_budget_also_covers_retries(store: RunStore) -> None:
    settings = replace(FAST, budget_mb=1, estimated_kb_per_query=1024, retries=3)
    client = FakeClient({RUC_A: [QueryTimeout("x")] * 4})
    report = run(store, client, settings)
    assert (report.stop_reason, len(client.calls)) == ("budget", 1)


def test_shutdown_lets_the_active_query_finish_and_keeps_the_rest_pending(
    store: RunStore,
) -> None:
    stop = asyncio.Event()

    async def finish_after_stop():
        stop.set()
        await asyncio.sleep(0.05)
        return make_lines(4)

    client = FakeClient({RUC_A: [finish_after_stop]})
    report = run(store, client, stop=stop)
    assert report.stop_reason == "interrupted"
    assert client.calls == [RUC_A]
    assert store.line_count() == 4
    assert store.candidates("all") == [RUC_B, RUC_C]


def test_shutdown_timeout_cancels_a_stuck_query(store: RunStore) -> None:
    stop = asyncio.Event()

    async def hang():
        stop.set()
        await asyncio.sleep(60)

    report = run(
        store, FakeClient({RUC_A: [hang]}), replace(FAST, shutdown_timeout=0.05), stop=stop
    )
    assert report.stop_reason == "interrupted"
    assert store.candidates("pending") == RUCS


def test_storage_error_ends_the_run(store: RunStore, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object) -> None:
        raise StorageError("disk full")

    monkeypatch.setattr(store, "save_result", broken)
    with pytest.raises(StorageError, match="disk full"):
        run(store, FakeClient())
    assert store.counts()["success"] == 0


def test_workers_query_every_document_once(store: RunStore) -> None:
    client = FakeClient()
    run(store, client, replace(FAST, workers=4))
    assert sorted(client.calls) == RUCS


def test_rate_limiter_spaces_query_starts() -> None:
    async def main() -> list[float]:
        limiter, stop = RateLimiter(0.1), asyncio.Event()
        loop = asyncio.get_running_loop()
        starts: list[float] = []

        async def take() -> None:
            await limiter.wait(stop)
            starts.append(loop.time())

        await asyncio.gather(take(), take(), take())
        return starts

    starts = asyncio.run(main())
    assert all(b - a >= 0.08 for a, b in zip(starts, starts[1:], strict=False))


def test_document_cut_between_retries_is_counted_as_failed(store: RunStore) -> None:
    settings = replace(FAST, budget_mb=1, estimated_kb_per_query=1024)
    report = run(store, FakeClient({RUC_A: [QueryTimeout("x")]}), settings)
    assert (report.failed, report.not_started) == (1, 2)


def test_errors_during_a_block_are_still_recorded(store: RunStore) -> None:
    async def late_timeout():
        await asyncio.sleep(0.05)
        raise QueryTimeout("late")

    client = FakeClient({RUC_A: [late_timeout], RUC_B: [BlockedError("no")]})
    run(store, client, replace(FAST, workers=2, retries=0))
    assert store.counts()["failed"] == 2
