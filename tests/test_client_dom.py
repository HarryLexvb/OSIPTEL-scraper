"""The real client against a SIMULATED copy of the page, in a real browser.

Every request is answered locally by ``page.route``; nothing reaches the network.
The markup and script reproduce the ids and classes the client relies on.
"""

import asyncio
import json
from dataclasses import replace
from urllib.parse import parse_qs

import pytest

from osiptel.client import SiteClient
from osiptel.config import ProxySettings, Settings
from osiptel.models import (
    BlockedError,
    IncompleteResult,
    ProxyFailure,
    QueryTimeout,
    SiteReportedError,
    UnexpectedResponse,
)
from tests.helpers import RUC_A, make_payload

URL = "https://osiptel.test/"

PAGE = """<!doctype html><meta charset="utf-8"><title>SIMULATED page</title>
<div id="captchaPrincipal"></div>
<select id="IdTipoDoc"><option value="">-</option><option value="2">RUC</option></select>
<input id="NumeroDocumento"><button id="btnBuscar">Consultar</button>
<select name="GridConsulta_length">
<option value="10">10</option><option value="100">100</option></select>
<div id="GridConsulta_processing" style="display:none">...</div>
<table id="GridConsulta"><tbody></tbody></table>
<ul><li id="GridConsulta_next" class="disabled"><a href="#">Next</a></li></ul>
<script>
document.getElementById('captchaPrincipal').appendChild(document.createElement('iframe'));
let start = 0;
const $ = (s) => document.querySelector(s);
const size = () => Number($("select[name=GridConsulta_length]").value);
async function load() {
  const response = await fetch('/Consultas/GetAllCabeceraConsulta/', {
    method: 'POST',
    body: new URLSearchParams({ruc: $('#NumeroDocumento').value, start, length: size()}),
  });
  let json;
  try { json = await response.json(); } catch (e) { return; }
  if (!json.data) return;
  const body = $('#GridConsulta tbody');
  body.innerHTML = json.data.length ? ''
      : '<tr><td class="dataTables_empty">Sin datos</td></tr>';
  if (!window.frozen) for (const row of json.data) {
    const tr = body.insertRow();
    for (const key of ['modalidad', 'numeroServicio', 'operador'])
      tr.insertCell().textContent = row[key];
  }
  const more = start + size() < json.iTotalRecords;
  $('#GridConsulta_next').className = more ? '' : 'disabled';
}
$('#btnBuscar').onclick = () => { EXTRA; start = 0; load(); };
$('select[name=GridConsulta_length]').onchange = () => { start = 0; load(); };
$('#GridConsulta_next a').onclick = (e) => { e.preventDefault(); start += size(); load(); };
</script>"""


class Simulated(SiteClient):
    def __init__(self, settings, total=0, extra="", answer=None, page_status=200, remove=""):
        super().__init__(settings, url=URL)
        self.total = total
        self.extra = extra
        self.answer = answer
        self.page_status = page_status
        self.remove = remove
        self.requests: list[tuple[int, int]] = []

    async def _prepare_context(self, context):
        await super()._prepare_context(context)
        await context.route("**/*", self._route)

    async def _route(self, route):
        request = route.request
        if "GetAllCabeceraConsulta" not in request.url:
            body = PAGE.replace("EXTRA", self.extra)
            if self.remove:
                assert self.remove in body
                body = body.replace(self.remove, "")
            await route.fulfill(status=self.page_status, content_type="text/html", body=body)
            return
        form = parse_qs(request.post_data)
        start, length = int(form["start"][0]), int(form["length"][0])
        self.requests.append((start, length))
        if self.answer is None:
            await route.fulfill(
                content_type="application/json",
                body=json.dumps(make_payload(self.total, start, length)),
            )
        elif self.answer != "hang":
            await route.fulfill(**self.answer)


SETTINGS = Settings(headless=True, timeout=8)


def query(**options):
    async def main():
        settings = options.pop("settings", SETTINGS)
        async with Simulated(settings, **options) as client:
            return await client.query(RUC_A), client.requests

    return asyncio.run(main())


@pytest.mark.parametrize("total", [0, 1, 10, 100, 101, 230])
def test_reads_all_pages(total: int) -> None:
    lines, requests = query(total=total)
    assert [line.numero for line in lines] == [f"9{n:08d}" for n in range(total)]
    if total > 100:
        assert requests[:3] == [(0, 10), (0, 100), (100, 100)]


def test_table_that_does_not_show_the_response_is_incomplete() -> None:
    with pytest.raises(IncompleteResult):
        query(total=3, extra="window.frozen = true", settings=replace(SETTINGS, timeout=3))


def test_no_response_is_a_timeout_not_zero_lines() -> None:
    with pytest.raises(QueryTimeout):
        query(answer="hang", settings=replace(SETTINGS, timeout=2))


@pytest.mark.parametrize(
    "control",
    [
        "document.getElementById('captchaPrincipal').appendChild(document.createElement('iframe'));",
        '<button id="btnBuscar">Consultar</button>',
    ],
)
def test_missing_controls_are_a_timeout(control: str) -> None:
    with pytest.raises(QueryTimeout):
        query(remove=control, settings=replace(SETTINGS, timeout=2))


def test_missing_next_control_is_incomplete() -> None:
    with pytest.raises(IncompleteResult):
        query(
            total=230,
            remove='<li id="GridConsulta_next" class="disabled"><a href="#">Next</a></li>',
        )


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"status": 500, "body": "x"}, SiteReportedError),
        ({"status": 429, "body": "x"}, BlockedError),
        ({"status": 200, "body": "<html>"}, UnexpectedResponse),
    ],
)
def test_bad_answers(answer: dict[str, object], error: type[Exception]) -> None:
    with pytest.raises(error):
        query(answer=answer)


def test_refused_page_is_a_block() -> None:
    with pytest.raises(BlockedError):
        query(page_status=403)


def test_unanswered_captcha_challenge_stops_and_is_not_bypassed() -> None:
    challenge = (
        "const f = document.createElement('iframe'); f.src = 'about:blank#frame=challenge';"
        "f.width = 300; f.height = 300; document.body.prepend(f); return"
    )
    with pytest.raises(BlockedError, match="CAPTCHA"):
        query(extra=challenge)


def test_rejected_captcha_is_a_block() -> None:
    rejected = (
        "const d = document.createElement('div'); d.className = 'swal2-container';"
        "d.textContent = 'No se pudo validar el captcha.'; document.body.append(d); return"
    )
    with pytest.raises(BlockedError):
        query(extra=rejected)


def test_unreachable_proxy_is_reported_as_such() -> None:
    settings = replace(SETTINGS, proxy=ProxySettings("http://127.0.0.1:9"))

    async def main() -> None:
        async with SiteClient(settings, url="http://osiptel.invalid/") as client:
            await client.query(RUC_A)

    with pytest.raises(ProxyFailure):
        asyncio.run(main())
