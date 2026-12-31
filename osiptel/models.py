"""Domain models and the errors the rest of the program expects."""

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class QueryStatus(StrEnum):
    PENDING = "pending"
    SUCCESS = "success"  # the site confirmed one or more lines and all were read
    EMPTY = "empty"  # the site confirmed a finished query with zero lines
    INCOMPLETE = "incomplete"  # some rows were read but not all of them
    FAILED = "failed"


DONE_STATUSES = (QueryStatus.SUCCESS, QueryStatus.EMPTY)


@dataclass(frozen=True)
class PhoneLine:
    modalidad: str
    numero: str
    operadora: str


class OsiptelError(Exception):
    """Base class for expected errors."""


class ConfigError(OsiptelError):
    pass


class InputError(OsiptelError):
    pass


class StorageError(OsiptelError):
    pass


class QueryError(OsiptelError):
    """A single query did not finish. ``code`` is stored with the query."""

    code = "query_error"
    status = QueryStatus.FAILED


class QueryTimeout(QueryError):
    code = "timeout"


class SiteReportedError(QueryError):
    code = "site_error"


class UnexpectedResponse(QueryError):
    code = "unexpected_response"


class BrowserFailure(QueryError):
    code = "browser_error"


class IncompleteResult(QueryError):
    code = "incomplete"
    status = QueryStatus.INCOMPLETE


class ProxyFailure(QueryError):
    code = "proxy_error"


class BlockedError(QueryError):
    """The site refused the query or asked for a check nobody answered."""

    code = "blocked"


def mask_document(document: str) -> str:
    """Hide most of a document number in logs (RUC 10 numbers contain a DNI)."""
    return "*" * max(len(document) - 4, 0) + document[-4:]


# A run of digit groups joined by spaces, hyphens, dots or parentheses, with any "+".
# Line breaks and words end a run, so numbers separated by text stay separate.
_SPACE = r"[^\S\r\n]"
_SEPARATOR = rf"(?:{_SPACE}|[.\-\u2010-\u2015])"
_IN_PARENTHESES = rf"\({_SPACE}*\+?\d(?:{_SEPARATOR}*\d)*{_SPACE}*\)"
_DIGIT_GROUP = rf"(?:{_IN_PARENTHESES}|\d+)"
_NUMBER = re.compile(rf"\+?{_DIGIT_GROUP}(?:{_SEPARATOR}*\+?{_DIGIT_GROUP})*")
_ISO_DATE = re.compile(r"(?<![\d+])(?<!\d[.-])(\d{4}-\d{2}-\d{2})(?![.-]?\d)")
MIN_MASKED_DIGITS = 8  # a DNI or a landline with its area code


def _mask_run(match: re.Match[str]) -> str:
    run = match.group()
    if sum(char.isdigit() for char in run) < MIN_MASKED_DIGITS:
        return run
    # Parentheses around the whole number belong to the sentence, not to the number.
    if run.startswith("(") and run.find(")") == len(run) - 1:
        return "([number])"
    return "[number]"


def _is_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def mask_numbers(text: str) -> str:
    """Hide anything that could be a document or phone number in free text.

    Valid ISO dates (2026-12-27) are the one exception: they have eight digits
    but are needed to read error messages.
    """
    parts = _ISO_DATE.split(text)  # odd positions hold the date-shaped pieces
    return "".join(
        part if index % 2 and _is_date(part) else _NUMBER.sub(_mask_run, part)
        for index, part in enumerate(parts)
    )
