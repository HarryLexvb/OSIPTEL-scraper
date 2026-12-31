import asyncio

import pytest

from osiptel.models import IncompleteResult, SiteReportedError, UnexpectedResponse
from osiptel.pagination import ResultPage, collect_lines, parse_page
from tests.helpers import make_payload


class FakePager:
    def __init__(self, pages: list[ResultPage | None], more: bool = False) -> None:
        self.pages = pages
        self.more = more
        self.calls = 0

    async def next_page(self) -> ResultPage | None:
        self.calls += 1
        return self.pages.pop(0) if self.pages else None

    async def has_next(self) -> bool:
        return self.more


def pages_for(total: int, length: int = 10) -> list[ResultPage]:
    starts = range(0, max(total, 1), length)
    return [parse_page(make_payload(total, start, length)) for start in starts]


def collect(first: ResultPage, pager: FakePager, max_pages: int = 1000):
    return asyncio.run(collect_lines(first, pager, max_pages))


@pytest.mark.parametrize("total", [0, 1, 10, 11, 100, 101, 250])
@pytest.mark.parametrize("length", [10, 100])
def test_every_line_of_every_page_is_returned(total: int, length: int) -> None:
    first, *rest = pages_for(total, length)
    lines = collect(first, FakePager(list(rest)))
    assert [line.numero for line in lines] == [f"9{n:08d}" for n in range(total)]


def test_empty_final_page_is_incomplete() -> None:
    first = parse_page(make_payload(20))
    last = parse_page(make_payload(20, start=20))
    with pytest.raises(IncompleteResult, match="empty"):
        collect(first, FakePager([last]))


def test_empty_first_page_with_records_announced_is_incomplete() -> None:
    with pytest.raises(IncompleteResult, match="empty"):
        collect(ResultPage(5, ()), FakePager([]))


def test_missing_next_control_is_incomplete() -> None:
    with pytest.raises(IncompleteResult, match="no control"):
        collect(parse_page(make_payload(25)), FakePager([None]))


def test_repeated_page_is_incomplete() -> None:
    first = parse_page(make_payload(30))
    with pytest.raises(IncompleteResult, match="repeated"):
        collect(first, FakePager([first, first]))


def test_overlapping_pages_are_incomplete() -> None:
    first = parse_page(make_payload(30))
    overlapping = parse_page(make_payload(30, start=5))
    with pytest.raises(IncompleteResult, match="repeated"):
        collect(first, FakePager([overlapping]))


def test_total_changing_between_pages_is_incomplete() -> None:
    first = parse_page(make_payload(30))
    with pytest.raises(IncompleteResult, match="changed"):
        collect(first, FakePager([parse_page(make_payload(31, start=10))]))


def test_page_limit_stops_the_loop() -> None:
    first, *rest = pages_for(50)
    with pytest.raises(IncompleteResult, match="limit"):
        collect(first, FakePager(list(rest)), max_pages=2)


def test_more_pages_than_announced_is_incomplete() -> None:
    with pytest.raises(IncompleteResult, match="More pages"):
        collect(parse_page(make_payload(10)), FakePager([], more=True))


def test_legacy_field_names_are_accepted() -> None:
    payload = make_payload(2)
    payload["aaData"] = payload.pop("data")
    assert len(parse_page(payload).rows) == 2


def test_text_is_preserved_exactly() -> None:
    payload = make_payload(1)
    payload["data"][0] |= {"modalidad": ' Año, "x"\nfin ', "numeroServicio": "0012***"}
    line = parse_page(payload).rows[0].line
    assert (line.modalidad, line.numero) == (' Año, "x"\nfin ', "0012***")


def test_site_error_flag() -> None:
    with pytest.raises(SiteReportedError):
        parse_page(make_payload(0) | {"estado": True})


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"iTotalRecords": 0},
        {"data": []},
        {"iTotalRecords": -1, "data": []},
        {"iTotalRecords": True, "data": []},
        {"iTotalRecords": 1, "iTotalDisplayRecords": 2, "data": []},
        {"iTotalRecords": 1, "data": [{"modalidad": "x"}]},
        {"iTotalRecords": 1, "data": [{"modalidad": "x", "numeroServicio": "", "operador": "y"}]},
    ],
)
def test_unrecognised_responses_are_never_zero_results(payload: object) -> None:
    with pytest.raises(UnexpectedResponse):
        parse_page(payload)
