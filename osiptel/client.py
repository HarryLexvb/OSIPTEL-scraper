"""Drives the public page like a person would.

It only uses the controls the page shows and reads the responses to the
requests the page itself makes. It does not solve, skip or disguise anything:
if a CAPTCHA challenge appears, the operator answers it in the visible window,
otherwise the run stops.
"""

import asyncio
import logging
from contextlib import suppress
from typing import Any

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Response,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from osiptel.config import SITE_URL, Settings
from osiptel.console import children_ignore_ctrl_c
from osiptel.models import (
    BlockedError,
    BrowserFailure,
    IncompleteResult,
    PhoneLine,
    ProxyFailure,
    QueryTimeout,
    SiteReportedError,
    UnexpectedResponse,
)
from osiptel.pagination import ResultPage, collect_lines, parse_page

RESULTS_PATH = "/Consultas/GetAllCabeceraConsulta"
_LENGTH_SELECT = "select[name='GridConsulta_length']"
_NEXT = "#GridConsulta_next"

# True once the table shows exactly the rows of the response just received.
_RENDERED_JS = """(numbers) => {
    const busy = document.querySelector('#GridConsulta_processing');
    if (busy && getComputedStyle(busy).display !== 'none') return false;
    const body = document.querySelector('#GridConsulta tbody');
    if (!body) return false;
    const empty = body.querySelector('td.dataTables_empty') !== null;
    const rows = [...body.querySelectorAll(':scope > tr:not(.child)')]
        .filter((row) => !row.querySelector('td.dataTables_empty'));
    if (numbers.length === 0) return empty && rows.length === 0;
    return !empty && rows.length === numbers.length
        && rows.every((row, i) => row.textContent.includes(numbers[i]));
}"""

# A visible hCaptcha challenge or the page's own captcha warning.
_CAPTCHA_STATE_JS = """() => {
    const alert = document.querySelector('.swal2-container');
    if (alert && /captcha|seguridad/i.test(alert.textContent)) return 'rejected';
    const frames = document.querySelectorAll('iframe[src*="frame=challenge"]');
    for (const frame of frames) {
        const box = frame.getBoundingClientRect();
        const style = getComputedStyle(frame);
        if (style.visibility !== 'hidden' && box.width > 0 && box.height > 0 && box.bottom > 0)
            return 'challenge';
    }
    return 'none';
}"""


class _Session:
    """One query on one page."""

    def __init__(self, page: Page, settings: Settings, logger: logging.Logger) -> None:
        self.page = page
        self.settings = settings
        self.logger = logger
        self.responses: asyncio.Queue[Response] = asyncio.Queue()
        page.on("response", self._on_response)

    def _on_response(self, response: Response) -> None:
        if RESULTS_PATH in response.url:
            self.responses.put_nowait(response)

    async def open(self, url: str, ruc: str) -> None:
        response = await self.page.goto(url, wait_until="load")
        if response is not None and response.status in (403, 429):
            raise BlockedError(f"The site refused the page (HTTP {response.status})")
        if response is not None and response.status >= 400:
            raise SiteReportedError(f"The page answered HTTP {response.status}")
        # The submit button only works after the page has set up its CAPTCHA.
        await self.page.wait_for_selector("#captchaPrincipal iframe", state="attached")
        await self.page.select_option("#IdTipoDoc", "2")
        await self.page.fill("#NumeroDocumento", ruc)

    async def submit(self) -> ResultPage:
        await self.page.click("#btnBuscar")
        return await self.receive()

    async def receive(self) -> ResultPage:
        """Wait for the next table response and for the table to show it."""
        response = await self._wait_response()
        if response.status in (403, 429):
            raise BlockedError(f"The site refused the query (HTTP {response.status})")
        if response.status != 200:
            raise SiteReportedError(f"The query answered HTTP {response.status}")
        try:
            payload = await response.json()
        except ValueError:
            raise UnexpectedResponse("The query did not answer with JSON") from None
        result = parse_page(payload)
        try:
            await self.page.wait_for_function(
                _RENDERED_JS, arg=[row.line.numero for row in result.rows]
            )
        except PlaywrightTimeout:
            raise IncompleteResult("The table never matched the site's response") from None
        return result

    async def _wait_response(self) -> Response:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.timeout
        challenged = False
        while True:
            with suppress(TimeoutError):
                return await asyncio.wait_for(self.responses.get(), 0.5)
            state = await self.page.evaluate(_CAPTCHA_STATE_JS)
            if state == "rejected":
                raise BlockedError("The site could not validate the CAPTCHA")
            if state == "challenge" and not challenged:
                if self.settings.headless:
                    raise BlockedError("A CAPTCHA challenge appeared; run without --headless")
                challenged = True
                deadline = loop.time() + self.settings.challenge_timeout
                self.logger.warning("CAPTCHA challenge: please solve it in the browser window")
                await self.page.bring_to_front()
            if loop.time() >= deadline:
                if challenged:
                    raise BlockedError("Nobody solved the CAPTCHA challenge in time")
                raise QueryTimeout("The site did not answer the query in time")

    async def has_next(self) -> bool:
        control = self.page.locator(_NEXT)
        if await control.count() == 0:
            return False
        return "disabled" not in (await control.get_attribute("class") or "").split()

    async def next_page(self) -> ResultPage | None:
        if not await self.has_next():
            return None
        link = self.page.locator(f"{_NEXT} a")
        await (link if await link.count() else self.page.locator(_NEXT)).click()
        return await self.receive()

    async def use_largest_page(self, first: ResultPage) -> ResultPage:
        """Choose 100 rows per page when the page offers it, to make fewer requests."""
        if first.total <= len(first.rows):
            return first
        if await self.page.locator(f"{_LENGTH_SELECT} option[value='100']").count() == 0:
            return first
        await self.page.select_option(_LENGTH_SELECT, "100")
        return await self.receive()


class SiteClient:
    """A single browser shared by the workers; every query gets a fresh page."""

    def __init__(self, settings: Settings, url: str = SITE_URL) -> None:
        self.settings = settings
        self.url = url
        self.logger = logging.getLogger("osiptel.client")
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> "SiteClient":
        with children_ignore_ctrl_c():  # the driver and the browser inherit it
            self._playwright = await async_playwright().start()
        try:
            await self._ensure_context()
        except PlaywrightError as error:
            await self.__aexit__()
            raise BrowserFailure(
                "Could not start the browser. Run: python -m playwright install chromium "
                f"({type(error).__name__})"
            ) from None
        return self

    async def __aexit__(self, *_: Any) -> None:
        for resource in (self._context, self._browser):
            if resource is not None:
                with suppress(PlaywrightError):
                    await resource.close()
        if self._playwright is not None:
            await self._playwright.stop()
        self._context = self._browser = self._playwright = None

    async def _ensure_context(self) -> BrowserContext:
        async with self._lock:
            if self._browser is None or not self._browser.is_connected():
                if self._playwright is None:
                    raise BrowserFailure("The browser client is closed")
                proxy = self.settings.proxy
                self._browser = await self._playwright.chromium.launch(
                    headless=self.settings.headless,
                    proxy=None
                    if proxy is None
                    else {
                        "server": proxy.server,
                        "username": proxy.username or "",
                        "password": proxy.password or "",
                    },
                )
                self._context = await self._browser.new_context(locale="es-PE")
                await self._prepare_context(self._context)
            assert self._context is not None
            return self._context

    async def _prepare_context(self, context: BrowserContext) -> None:
        context.set_default_timeout(self.settings.timeout * 1000)

    async def query(self, ruc: str) -> tuple[PhoneLine, ...]:
        page: Page | None = None
        try:
            context = await self._ensure_context()
            page = await context.new_page()
            session = _Session(page, self.settings, self.logger)
            await session.open(self.url, ruc)
            first = await session.submit()
            first = await session.use_largest_page(first)
            return await collect_lines(first, session, self.settings.max_pages)
        except PlaywrightTimeout:
            raise QueryTimeout("A page element did not appear in time") from None
        except PlaywrightError as error:
            first_line = str(error).split("\n", 1)[0]
            if "ERR_PROXY" in first_line or "ERR_TUNNEL" in first_line:
                raise ProxyFailure(first_line[:200]) from None
            raise BrowserFailure(first_line[:200]) from None
        finally:
            if page is not None:
                with suppress(PlaywrightError):
                    await page.close()
