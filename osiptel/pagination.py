"""Parsing of the site's table responses and completeness rules. No browser here."""

from dataclasses import dataclass
from typing import Any, Protocol

from osiptel.models import (
    IncompleteResult,
    PhoneLine,
    SiteReportedError,
    UnexpectedResponse,
)


@dataclass(frozen=True)
class Row:
    index: str | None
    line: PhoneLine


@dataclass(frozen=True)
class ResultPage:
    total: int
    rows: tuple[Row, ...]


class Pager(Protocol):
    async def next_page(self) -> ResultPage | None:
        """Press 'next'. Returns None if there is no enabled control."""
        ...

    async def has_next(self) -> bool: ...


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    raise UnexpectedResponse("A result field has an unexpected type")


def _count(payload: dict[str, Any], *names: str) -> int | None:
    for name in names:
        if name in payload:
            value = payload[name]
            if isinstance(value, str) and value.isdigit():
                value = int(value)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise UnexpectedResponse(f"'{name}' is not a record count")
            return value
    return None


def parse_page(payload: Any) -> ResultPage:
    if not isinstance(payload, dict):
        raise UnexpectedResponse("The response is not a JSON object")
    if payload.get("estado"):
        raise SiteReportedError("The site answered that it could not process the query")
    total = _count(payload, "iTotalRecords", "recordsTotal")
    if total is None:
        raise UnexpectedResponse("The response has no record count")
    shown = _count(payload, "iTotalDisplayRecords", "recordsFiltered")
    if shown is not None and shown != total:
        raise UnexpectedResponse("The response has two different record counts")
    raw = payload["data"] if "data" in payload else payload.get("aaData")
    if not isinstance(raw, list):
        raise UnexpectedResponse("The response has no row list")
    rows = []
    for item in raw:
        if not isinstance(item, dict) or not {"modalidad", "numeroServicio", "operador"} <= set(
            item
        ):
            raise UnexpectedResponse("A row lacks the expected fields")
        line = PhoneLine(
            _text(item["modalidad"]), _text(item["numeroServicio"]), _text(item["operador"])
        )
        if not line.numero.strip():
            raise UnexpectedResponse("A row has no phone number")
        index = item.get("indice")
        rows.append(Row(None if index is None else str(index), line))
    return ResultPage(total, tuple(rows))


async def collect_lines(first: ResultPage, pager: Pager, max_pages: int) -> tuple[PhoneLine, ...]:
    """Walk every page and return the lines only if all of them were read."""
    total = first.total
    rows: list[Row] = []
    seen_pages: set[tuple[Row, ...]] = set()
    seen_indexes: set[str] = set()
    page = first
    pages = 1

    def incomplete(reason: str) -> IncompleteResult:
        return IncompleteResult(f"{reason} ({len(rows)} of {total} rows read)")

    while True:
        if page.total != total:
            raise incomplete("The record count changed between pages")
        if total and not page.rows:
            raise incomplete("A results page came back empty")
        if page.rows:
            if page.rows in seen_pages:
                raise incomplete("A results page was repeated")
            seen_pages.add(page.rows)
        for row in page.rows:
            if row.index is not None:
                if row.index in seen_indexes:
                    raise incomplete("A row was repeated across pages")
                seen_indexes.add(row.index)
            rows.append(row)

        if len(rows) >= total:
            break
        if pages >= max_pages:
            raise incomplete("Page limit reached")
        following = await pager.next_page()
        if following is None:
            raise incomplete("There is no control to reach the next page")
        page = following
        pages += 1

    if len(rows) > total:
        raise UnexpectedResponse("The site returned more rows than it announced")
    if total and await pager.has_next():
        raise incomplete("More pages are offered than the record count explains")
    return tuple(row.line for row in rows)
