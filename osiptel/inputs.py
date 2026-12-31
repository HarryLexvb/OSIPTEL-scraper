"""The only reader of input files. CSV only; the input is never modified."""

import csv
import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path

from osiptel.models import InputError

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_DOCUMENTS = 200_000
_RUC = re.compile(r"[0-9]{11}")


@dataclass(frozen=True)
class InputData:
    rucs: tuple[str, ...]
    duplicates: int
    invalid_lines: tuple[int, ...]

    @property
    def dataset_id(self) -> str:
        """Identity of the set of documents, independent of order and file name."""
        joined = "\n".join(sorted(self.rucs))
        return hashlib.sha256(joined.encode("ascii")).hexdigest()


def read_rucs(path: Path, *, skip_invalid: bool = False) -> InputData:
    if path.suffix.lower() != ".csv":
        raise InputError("Only .csv input is supported. Export spreadsheets to CSV first.")
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise InputError(f"Input is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        text = path.read_bytes().decode("utf-8-sig")
    except FileNotFoundError:
        raise InputError(f"Input file not found: {path}") from None
    except UnicodeDecodeError:
        raise InputError("Input must be UTF-8. In Excel choose 'CSV UTF-8'.") from None
    except OSError as error:
        raise InputError(f"Cannot read the input file: {error.strerror}") from None

    first_line = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first_line.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        header = next(reader, None)
        if header is None:
            raise InputError("Input file is empty")
        matches = [i for i, name in enumerate(header) if name.strip().upper() == "RUC"]
        if len(matches) != 1:
            raise InputError(f"The header must have exactly one 'RUC' column, found {len(matches)}")
        column = matches[0]

        seen: dict[str, None] = {}
        duplicates = 0
        invalid: list[int] = []
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            value = row[column].strip() if column < len(row) else ""
            if not _RUC.fullmatch(value):
                invalid.append(reader.line_num)
            elif value in seen:
                duplicates += 1
            else:
                seen[value] = None
    except csv.Error as error:
        raise InputError(f"Malformed CSV near line {reader.line_num}: {error}") from None

    if invalid and not skip_invalid:
        shown = ", ".join(str(n) for n in invalid[:10])
        raise InputError(
            f"{len(invalid)} row(s) do not hold an 11-digit RUC (lines: {shown}). "
            "Fix them or pass --skip-invalid."
        )
    if not seen:
        raise InputError("No valid RUC found in the input")
    if len(seen) > MAX_DOCUMENTS:
        raise InputError(f"Input has more than {MAX_DOCUMENTS:,} documents; split it")
    return InputData(tuple(seen), duplicates, tuple(invalid))
