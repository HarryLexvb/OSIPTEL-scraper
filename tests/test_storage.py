import csv
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from osiptel import storage
from osiptel.models import InputError, PhoneLine, QueryStatus, StorageError
from osiptel.storage import RunStore
from tests.helpers import RUC_A, RUC_B, make_lines

ROOT = Path(__file__).resolve().parents[1]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_more_than_100_lines_are_stored_and_exported(tmp_path: Path) -> None:
    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A])
        store.save_result(RUC_A, make_lines(137))
        queries, lines = store.export()
    assert len(read_csv(lines)) == 137
    assert read_csv(queries)[0]["line_count"] == "137"


def test_zero_lines_is_distinct_from_unfinished(tmp_path: Path) -> None:
    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A, RUC_B])
        assert store.save_result(RUC_A, []) is QueryStatus.EMPTY
        queries, _ = store.export()
    rows = read_csv(queries)
    assert (rows[0]["status"], rows[0]["line_count"]) == ("empty", "0")
    assert (rows[1]["status"], rows[1]["line_count"]) == ("pending", "")


def test_csv_round_trip_of_awkward_values(tmp_path: Path) -> None:
    line = PhoneLine('Año, "pre"\npago', "0051999", "")
    formula = PhoneLine("=HYPERLINK(1)", "+51999", "-cmd")
    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A])
        store.save_result(RUC_A, [line, formula])
        first, second = read_csv(store.export()[1])
        ascii_first = read_csv(store.export(ascii_only=True)[1])[0]
    assert (first["modalidad"], first["numero"], first["operadora"]) == (
        line.modalidad,
        "0051999",
        "",
    )
    assert second["modalidad"] == "'=HYPERLINK(1)"
    assert (second["numero"], second["operadora"]) == ("+51999", "'-cmd")
    assert ascii_first["modalidad"] == 'Ano, "pre"\npago'


@pytest.mark.parametrize(
    "value", ["+1+1", "-2+3", "+1|x", "\n=1", "\t=1", "\uff1d1", "@x", "+", "-"]
)
def test_formula_like_values_are_neutralised(tmp_path: Path, value: str) -> None:
    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A])
        store.save_result(RUC_A, [PhoneLine(value, "+51 999 000 111", "-5")])
        row = read_csv(store.export()[1])[0]
    assert row["modalidad"] == "'" + value
    assert (row["numero"], row["operadora"]) == ("+51 999 000 111", "-5")


def test_unusable_lock_file_is_a_storage_error(tmp_path: Path) -> None:
    (tmp_path / "run.lock").mkdir()
    with pytest.raises(StorageError, match="run.lock"), RunStore(tmp_path):
        pass


def test_saving_twice_does_not_duplicate_and_failure_does_not_downgrade(tmp_path: Path) -> None:
    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A])
        store.save_result(RUC_A, make_lines(3))
        store.save_result(RUC_A, make_lines(3))
        store.save_failure(RUC_A, QueryStatus.FAILED, "timeout", "late")
        assert store.line_count() == 3
        assert store.counts()["success"] == 1
        assert store.candidates("all") == []


def test_reopening_keeps_state_and_rejects_another_dataset(tmp_path: Path) -> None:
    with RunStore(tmp_path) as store:
        assert store.bind("d1", [RUC_A, RUC_B]) is False
        store.save_result(RUC_A, make_lines(1))
    with RunStore(tmp_path) as store:
        assert store.bind("d1", [RUC_B, RUC_A]) is True
        assert store.candidates("all") == [RUC_B]
        with pytest.raises(InputError, match="different input"):
            store.bind("d2", [RUC_A])


def test_resume_policy(tmp_path: Path) -> None:
    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A, RUC_B])
        store.save_failure(RUC_A, QueryStatus.INCOMPLETE, "incomplete", "")
        assert store.candidates("all") == [RUC_A, RUC_B]
        assert store.candidates("pending") == [RUC_B]


CHILD = """
    import os, sys
    from pathlib import Path
    from osiptel import storage
    from osiptel.models import PhoneLine

    directory, point, action = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    storage._checkpoint = lambda name: os._exit(77) if name == point else None
    with storage.RunStore(directory) as store:
        if action == "save":
            store.save_result("20000000001", [PhoneLine("a", str(n), "b") for n in range(5)])
        elif action == "export":
            store.export()
        else:
            print("locked", flush=True)
            sys.stdin.readline()
"""


def child(directory: Path, point: str, action: str) -> "subprocess.Popen[str]":
    return subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(CHILD), str(directory), point, action],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


@pytest.mark.parametrize(
    ("point", "saved"),
    [("before_result", False), ("during_result", False), ("after_result", True)],
)
def test_process_killed_around_a_write(tmp_path: Path, point: str, saved: bool) -> None:
    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A])
    process = child(tmp_path, point, "save")
    _, errors = process.communicate(timeout=30)
    assert process.returncode == 77, errors

    with RunStore(tmp_path) as store:  # recovery: never half a result
        assert store.counts()["success"] == int(saved)
        assert store.line_count() == (5 if saved else 0)
        assert store.candidates("all") == ([] if saved else [RUC_A])
        store.save_result(RUC_A, make_lines(5))
        assert store.line_count() == 5


def test_process_killed_during_export_keeps_the_previous_file(tmp_path: Path) -> None:
    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A])
        before = store.export()[0].read_bytes()
        store.save_result(RUC_A, make_lines(2))
    process = child(tmp_path, "before_replace", "export")
    process.communicate(timeout=30)
    assert process.returncode == 77
    assert (tmp_path / "queries.csv").read_bytes() == before
    assert list(tmp_path.glob(".queries.csv.*.tmp"))  # the killed process left its copy
    unrelated = tmp_path / "keep.tmp"
    unrelated.write_text("x", encoding="utf-8")
    with RunStore(tmp_path) as store:
        assert not list(tmp_path.glob(".queries.csv.*.tmp"))
        assert unrelated.exists()
        assert len(read_csv(store.export()[1])) == 2


def test_second_process_cannot_use_the_same_directory(tmp_path: Path) -> None:
    holder = child(tmp_path, "-", "hold")
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(StorageError, match="Another process"), RunStore(tmp_path):
            pass
    finally:
        holder.communicate("\n", timeout=30)
    with RunStore(tmp_path):
        pass


def test_failed_export_is_reported_and_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise PermissionError(13, "in use")

    with RunStore(tmp_path) as store:
        store.bind("d", [RUC_A])
        monkeypatch.setattr(storage.os, "replace", refuse)
        with pytest.raises(StorageError, match="state.db"):
            store.export()
    assert not list(tmp_path.glob("*.tmp"))
