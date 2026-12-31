import asyncio
import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from osiptel.cli import EXIT_ERROR, build_parser, main, settings_from
from osiptel.config import Settings, proxy_from_env
from osiptel.inputs import read_rucs
from osiptel.models import (
    BlockedError,
    ConfigError,
    InputError,
    QueryTimeout,
    StorageError,
    mask_numbers,
)
from osiptel.storage import RunStore
from tests.helpers import RUC_A, RUC_B, FakeClient

ROOT = Path(__file__).resolve().parents[1]
NO_WAIT = ["--min-interval", "2", "--retries", "0"]


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def cli(tmp_path: Path, client: FakeClient, *extra: str, text: str | None = None) -> int:
    source = write(tmp_path / "in put.csv", text or f"RUC\n{RUC_A}\n")
    argv = ["run", str(source), "-o", str(tmp_path / "out dir"), *NO_WAIT, *extra]
    return main(argv, env={}, client_factory=lambda _: client)


def test_success_exit_code_reports_and_untouched_input(tmp_path: Path) -> None:
    assert cli(tmp_path, FakeClient()) == 0
    output = tmp_path / "out dir"
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["this_session"]["success"] == 1
    assert summary["whole_run"]["lines"] == 1
    assert (tmp_path / "in put.csv").read_text(encoding="utf-8") == f"RUC\n{RUC_A}\n"
    assert RUC_A not in (output / "run.log").read_text(encoding="utf-8")
    assert cli(tmp_path, FakeClient()) == 0  # repeated run: nothing new, no duplicates
    again = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert again["this_session"]["attempts"] == 0
    assert again["whole_run"]["lines"] == 1


@pytest.mark.parametrize(
    "number",
    [
        "12345678",
        "1234 5678",
        "12  345 678",
        "1234-5678",
        "987.654.321",
        "987 - 654 - 321",
        "(01) 234-5678",
        "+51 999 000 111",
        "+(51) 999 000 111",
        "( 01 ) 234-5678",
        "(51 1) 234-5678",
        "20 123-456-789",
        "20123456789",
        "1234\u00a05678",
        "2026-13-45",  # date-shaped but not a date
        "12345678-2026",
    ],
)
def test_long_numbers_are_masked_completely(number: str) -> None:
    assert mask_numbers(number) == "[number]"
    assert mask_numbers(f"Error: id {number}, retry.") == "Error: id [number], retry."


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-27",  # valid ISO dates are deliberately kept
        "failed on 2026-12-27.",
        "(2026-12-27) 2026-12-27T10:30:00",
        "short 123-4567 and (123) 4567",
        "HTTP 503 (10 of 250 rows read)",
        "Timeout 30000ms exceeded",
        "ordinary text, with punctuation.",
        "1234\n5678",
        "",
    ],
)
def test_dates_short_numbers_and_text_are_kept(text: str) -> None:
    assert mask_numbers(text) == text


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("(12345678)", "([number])"),
        ("(+51 999 000 111).", "([number])."),
        ("2026-12-27 987 654 321", "2026-12-27 [number]"),
        ("987654321 on 2026-12-27", "[number] on 2026-12-27"),
        ("12345678 and 87654321", "[number] and [number]"),
    ],
)
def test_masking_keeps_the_surrounding_message(text: str, masked: str) -> None:
    assert mask_numbers(text) == masked


def test_summary_is_written_when_csv_export_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail_export(self: RunStore, *, ascii_only: bool = False) -> tuple[Path, Path]:
        raise StorageError("CSV is open in Excel")

    monkeypatch.setattr(RunStore, "export", fail_export)
    assert cli(tmp_path, FakeClient()) == EXIT_ERROR

    output = tmp_path / "out dir"
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["exit_code"] == EXIT_ERROR
    assert summary["this_session"]["stop_reason"] == "export_error"
    assert "CSV is open in Excel" in capsys.readouterr().err


def test_export_failure_does_not_hide_a_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_export(self: RunStore, *, ascii_only: bool = False) -> tuple[Path, Path]:
        raise StorageError("CSV is open in Excel")

    monkeypatch.setattr(RunStore, "export", fail_export)
    assert cli(tmp_path, FakeClient({RUC_A: [BlockedError("x")]})) == 3
    summary = json.loads((tmp_path / "out dir" / "summary.json").read_text(encoding="utf-8"))
    assert (summary["exit_code"], summary["csv_exported"]) == (3, False)
    assert summary["this_session"]["stop_reason"] == "blocked"


@pytest.mark.parametrize(("outcome", "code"), [(None, 4), (BlockedError("x"), 3)])
def test_unwritable_summary_is_reported_and_keeps_the_data(
    tmp_path: Path, outcome: BlockedError | None, code: int
) -> None:
    (tmp_path / "out dir" / "summary.json").mkdir(parents=True)  # cannot be replaced
    script: dict[str, list[object]] = {RUC_A: [outcome]} if outcome else {}
    assert cli(tmp_path, FakeClient(script)) == code
    with RunStore(tmp_path / "out dir") as store:
        assert store.counts()["failed" if outcome else "success"] == 1
    log = (tmp_path / "out dir" / "run.log").read_text(encoding="utf-8")
    assert "Could not write summary" in log
    assert not list((tmp_path / "out dir").glob("*.tmp"))


def test_partial_and_blocked_exit_codes(tmp_path: Path) -> None:
    assert cli(tmp_path, FakeClient({RUC_A: [QueryTimeout("x")]})) == 1
    assert cli(tmp_path, FakeClient({RUC_A: [BlockedError("x")]})) == 3


def test_resume_never_refuses_an_existing_run(tmp_path: Path) -> None:
    assert cli(tmp_path, FakeClient()) == 0
    assert cli(tmp_path, FakeClient(), "--resume", "never") == 2


def test_different_dataset_in_same_directory_is_refused(tmp_path: Path) -> None:
    assert cli(tmp_path, FakeClient()) == 0
    assert cli(tmp_path, FakeClient(), text=f"RUC\n{RUC_B}\n") == 2


def test_status_and_export(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cli(tmp_path, FakeClient())
    capsys.readouterr()
    assert main(["status", str(tmp_path / "out dir")]) == 0
    assert json.loads(capsys.readouterr().out)["documents"]["success"] == 1
    assert main(["export", str(tmp_path / "out dir")]) == 0
    assert main(["status", str(tmp_path / "nothing")]) == 2
    assert not (tmp_path / "nothing").exists()


@pytest.mark.parametrize("script", ["-m osiptel", "-m osiptel run", "run_auto.py"])
def test_help_works_without_input_or_prompts(script: str) -> None:
    done = subprocess.run(
        [sys.executable, *script.split(), "--help"],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert "usage:" in done.stdout


def test_every_run_option_reaches_the_settings() -> None:
    argv = "run x.csv --workers 3 --min-interval 4 --timeout 5 --challenge-timeout 6"
    argv += " --retries 1 --retry-delay 7 --budget-mb 8 --estimated-kb-per-query 9"
    argv += " --resume pending --headless --shutdown-timeout 11 --max-pages 12"
    argv += " --max-consecutive-failures 13"
    settings = settings_from(build_parser().parse_args(argv.split()), {})
    assert settings == Settings(
        workers=3,
        min_interval=4,
        timeout=5,
        challenge_timeout=6,
        retries=1,
        retry_delay=7,
        budget_mb=8,
        estimated_kb_per_query=9,
        resume="pending",
        headless=True,
        shutdown_timeout=11,
        max_pages=12,
        max_consecutive_failures=13,
    )


@pytest.mark.parametrize(
    "extra",
    [
        ["--workers", "5"],
        ["--min-interval", "1"],
        ["--min-interval", "inf"],
        ["--timeout", "inf"],
        ["--retries", "9"],
        ["--retry-delay", "-1"],
        ["--retry-delay", "nan"],
        ["--budget-mb", "0"],
        ["--estimated-kb-per-query", "inf"],
    ],
)
def test_unsafe_values_are_rejected(tmp_path: Path, extra: list[str]) -> None:
    assert cli(tmp_path, FakeClient(), *extra) == 2


def test_proxy_comes_from_environment_only() -> None:
    proxy = proxy_from_env(
        {
            "OSIPTEL_PROXY_SERVER": "http://proxy.example:80",
            "OSIPTEL_PROXY_USERNAME": "u",
            "OSIPTEL_PROXY_PASSWORD": "p4ss",
        }
    )
    assert proxy is not None and proxy.password == "p4ss"
    assert "p4ss" not in repr(proxy)
    assert proxy_from_env({}) is None


@pytest.mark.parametrize(
    "env",
    [
        {"OSIPTEL_PROXY_USERNAME": "u"},
        {"OSIPTEL_PROXY_SERVER": "proxy.example:80"},
        {"OSIPTEL_PROXY_SERVER": "http://[bad"},
        {"OSIPTEL_PROXY_SERVER": "http://proxy.example:port"},
        {"OSIPTEL_PROXY_SERVER": "http://u:secret@proxy.example"},
        {"OSIPTEL_PROXY_SERVER": "http://proxy.example", "OSIPTEL_PROXY_USERNAME": "u"},
    ],
)
def test_bad_proxy_configuration_does_not_echo_secrets(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError) as error:
        proxy_from_env(env)
    assert "secret" not in str(error.value)


def test_input_reader(tmp_path: Path) -> None:
    source = write(tmp_path / "a.csv", f"name;ruc\nx;{RUC_A}\ny;{RUC_B}\nz;{RUC_A}\n\n")
    data = read_rucs(source)
    assert (data.rucs, data.duplicates) == ((RUC_A, RUC_B), 1)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "name\nx\n",
        "RUC,ruc\n1,2\n",
        "RUC\n123\n",
        f"RUC\n{RUC_A}.0\n",
        "RUC\n",
        f"{RUC_A}\n{RUC_B}\n",
    ],
)
def test_bad_inputs_are_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(InputError):
        read_rucs(write(tmp_path / "a.csv", text))


def test_skip_invalid_and_other_rejections(tmp_path: Path) -> None:
    source = write(tmp_path / "a.csv", f"RUC\nabc\n{RUC_A}\n")
    assert read_rucs(source, skip_invalid=True).invalid_lines == (2,)
    with pytest.raises(InputError, match="csv"):
        read_rucs(tmp_path / "a.xlsx")
    with pytest.raises(InputError, match="not found"):
        read_rucs(tmp_path / "missing.csv")


@pytest.mark.parametrize("presses", [1, 2])
def test_ctrl_c_is_reported_as_interrupted(tmp_path: Path, presses: int) -> None:
    async def press() -> list[object]:
        for _ in range(presses):
            signal.raise_signal(signal.SIGINT)
            await asyncio.sleep(0)
        await asyncio.sleep(0.05 if presses == 1 else 60)
        return []

    client = FakeClient({RUC_B: [press]})
    previous = signal.getsignal(signal.SIGINT)
    assert cli(tmp_path, client, text=f"RUC\n{RUC_A}\n{RUC_B}\n") == 130
    assert signal.getsignal(signal.SIGINT) is previous
    summary = json.loads((tmp_path / "out dir" / "summary.json").read_text(encoding="utf-8"))
    assert summary["this_session"]["stop_reason"] == "interrupted"
    # One press: the active query finishes and is saved. Two: it is cancelled.
    done = 2 if presses == 1 else 1
    assert summary["this_session"]["success"] + summary["this_session"]["empty"] == done
    assert summary["whole_run"]["documents"]["pending"] == 2 - done


@pytest.mark.parametrize("name", ["lines.csv", "queries.csv"])
def test_input_is_never_overwritten_by_the_output(tmp_path: Path, name: str) -> None:
    source = write(tmp_path / name, f"RUC\n{RUC_A}\n")
    argv = ["run", str(source), "-o", str(tmp_path), *NO_WAIT]
    assert main(argv, env={}, client_factory=lambda _: FakeClient()) == 2
    assert source.read_text(encoding="utf-8") == f"RUC\n{RUC_A}\n"


def test_foreign_csv_files_in_the_output_are_kept(tmp_path: Path) -> None:
    (tmp_path / "out dir").mkdir()
    old = write(tmp_path / "out dir" / "lines.csv", "old results")
    assert cli(tmp_path, FakeClient()) == 2
    assert old.read_text(encoding="utf-8") == "old results"


def test_error_text_does_not_leak_numbers_to_the_log(tmp_path: Path) -> None:
    client = FakeClient({RUC_A: [RuntimeError(f"bad {RUC_A} 987654321")]})
    assert cli(tmp_path, client) == 1
    log = (tmp_path / "out dir" / "run.log").read_text(encoding="utf-8")
    assert RUC_A not in log and "987654321" not in log and "[number]" in log
