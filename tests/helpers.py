"""Shared fakes. All documents and phone numbers here are invented."""

import asyncio
from collections.abc import Sequence
from typing import Any

from osiptel.models import PhoneLine

RUC_A = "20000000001"
RUC_B = "20000000002"
RUC_C = "20000000003"


def make_lines(count: int) -> list[PhoneLine]:
    return [PhoneLine("Postpago", f"9{n:08d}", "Operadora Ficticia") for n in range(count)]


def make_payload(total: int, start: int = 0, length: int = 10) -> dict[str, Any]:
    stop = min(start + length, total)
    return {
        "estado": False,
        "iTotalRecords": total,
        "iTotalDisplayRecords": total,
        "data": [
            {
                "indice": n + 1,
                "modalidad": "Postpago",
                "numeroServicio": f"9{n:08d}",
                "operador": "Operadora Ficticia",
            }
            for n in range(start, stop)
        ],
    }


class FakeClient:
    """Answers each RUC with a scripted list of outcomes, then with one line."""

    def __init__(self, script: dict[str, list[object]] | None = None) -> None:
        self.script = script or {}
        self.calls: list[str] = []

    async def query(self, ruc: str) -> Sequence[PhoneLine]:
        self.calls.append(ruc)
        steps = self.script.get(ruc)
        outcome = steps.pop(0) if steps else make_lines(1)
        await asyncio.sleep(0)
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            outcome = await outcome()
        assert isinstance(outcome, list)
        return outcome

    async def __aenter__(self) -> "FakeClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None
