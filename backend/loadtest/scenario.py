"""Who does what during the load test (docs/phase-6/DESIGN.md section 5.5): ten cashiers taking orders, five
people opening reports and ten watching the Owner's pages, each with the pauses of a person at a screen."""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import httpx

from loadtest.report import Failure, Measurements
from loadtest.seed import People, Person

TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class Shift:
    """What the scenario works with: the coffee shop, its channels, and the days that have orders."""

    unit: uuid.UUID
    counter: uuid.UUID  # the direct channel
    marketplaces: Sequence[uuid.UUID]
    today: date
    first_day: date


class Visitor:
    """One person's requests, each timed; an answer other than the expected one is a failure, not a sample."""

    def __init__(self, http: httpx.AsyncClient, person: Person, run: Measurements, seed: int) -> None:
        self._http, self._person, self._run = http, person, run
        self.rng = random.Random(seed)  # noqa: S311 - pauses and choices of a scenario, not a secret

    async def call(
        self, name: str, method: str, path: str, *, expect: int = 200, **request: Any
    ) -> dict[str, Any] | None:
        headers = {**self._person.headers, **request.pop("headers", {})}
        started = time.perf_counter()
        try:
            response = await self._http.request(method, path, headers=headers, **request)
        except httpx.HTTPError as error:
            self._run.failures.append(Failure(name, type(error).__name__))
            return None
        elapsed = (time.perf_counter() - started) * 1000
        if response.status_code != expect:
            self._run.failures.append(Failure(name, f"HTTP {response.status_code}"))
            return None
        self._run.samples.setdefault(name, []).append(elapsed)
        return dict(response.json())

    async def pause(self, low: float, high: float) -> None:
        await asyncio.sleep(self.rng.uniform(low, high))


def _key() -> dict[str, str]:
    return {"Idempotency-Key": f"load-{uuid.uuid4()}"}


def _cart(rng: random.Random, menu: Mapping[str, Any]) -> list[dict[str, Any]]:
    lines = []
    for product in rng.sample(menu["products"], rng.choice((1, 2, 3, 3, 4, 5))):
        options = []
        for group in product["groups"]:
            ids = [option["id"] for option in group["options"]]
            wanted = 1 if group["rule"] == "PILIH_SATU" else rng.choice((0, 0, 1, group["max_select"]))
            options += rng.sample(ids, wanted)
        lines.append(
            {"product_id": product["id"], "quantity": rng.choice((1, 1, 1, 2)), "option_ids": options}
        )
    return lines


async def cashier(visitor: Visitor, shift: Shift) -> None:
    """One order from the menu to the finished order, about ten seconds at the counter."""
    marketplace = visitor.rng.random() < 0.3
    channel = visitor.rng.choice(shift.marketplaces) if marketplace else shift.counter
    where = {"business_unit_id": str(shift.unit), "channel_id": str(channel)}
    menu = await visitor.call("kopi_menu", "GET", "/kopi/menu", params=where)
    if menu is None:
        return
    await visitor.pause(2, 4)
    body = {**where, "lines": _cart(visitor.rng, menu)}
    order = await visitor.call("order_create", "POST", "/kopi/orders", expect=201, json=body)
    if order is None:
        return
    await visitor.pause(0.5, 1.5)
    path, total = f"/kopi/orders/{order['id']}", order["totals"]["total"]
    confirmed = await visitor.call(
        "order_confirm", "POST", f"{path}/confirm", json={"expected_total": total}, headers=_key()
    )
    if confirmed is None:
        return
    await visitor.pause(0.5, 1.5)
    method = "MARKETPLACE" if marketplace else visitor.rng.choice(("TUNAI", "QRIS"))
    payment = {"method": method, "amount": total}
    if method == "QRIS":
        payment["reference"] = uuid.uuid4().hex[:12].upper()
    paid = await visitor.call(
        "order_pay", "POST", f"{path}/payments", expect=201, json=payment, headers=_key()
    )
    if paid is not None:
        await visitor.call("order_fulfil", "POST", f"{path}/fulfil", json={"pay_later": False})
    await visitor.pause(2, 5)


async def report_reader(visitor: Visitor, shift: Shift) -> None:
    """Today's report as often as an earlier one, then a 31-day period."""
    unit = {"business_unit_id": str(shift.unit)}
    span = (shift.today - shift.first_day).days
    day = shift.today
    if visitor.rng.random() < 0.5 and span:
        day -= timedelta(days=visitor.rng.randint(1, span))
    await visitor.call("report_daily", "GET", f"/kopi/reports/daily/{day}", params=unit)
    await visitor.pause(3, 6)
    end = shift.today - timedelta(days=visitor.rng.randint(0, max(0, span - 30)))
    period = {**unit, "from": str(end - timedelta(days=30)), "to": str(end)}
    await visitor.call("report_31_days", "GET", "/kopi/reports/period", params=period)
    await visitor.pause(3, 6)


async def viewer(visitor: Visitor, _shift: Shift) -> None:
    """The Owner's pages: the office, the monthly overview and the recommendations."""
    await visitor.call("office_overview", "GET", "/office/overview")
    await visitor.call("notifications", "GET", "/notifications/summary")
    await visitor.pause(3, 6)
    await visitor.call("overview", "GET", "/insights/overview")
    await visitor.pause(3, 6)
    await visitor.call("recommendations", "GET", "/insights/recommendations")
    await visitor.pause(3, 6)


async def play(base_url: str, people: People, shift: Shift, *, minutes: float) -> Measurements:
    """Everyone at once for ``minutes``; a visit that has begun is finished."""
    run = Measurements()
    until = time.monotonic() + minutes * 60
    limits = httpx.Limits(max_connections=100, max_keepalive_connections=100)

    async def repeat(
        visit: Callable[[Visitor, Shift], Awaitable[None]], http: httpx.AsyncClient, person: Person, seed: int
    ) -> None:
        visitor = Visitor(http, person, run, seed)
        await visitor.pause(0, 5)  # nobody arrives at the same instant
        while time.monotonic() < until:
            await visit(visitor, shift)

    async with httpx.AsyncClient(
        base_url=f"{base_url}/api/v1", timeout=TIMEOUT_SECONDS, limits=limits, trust_env=False
    ) as http:
        roles = ((cashier, people.cashiers), (report_reader, people.report_readers), (viewer, people.viewers))
        everyone = [(visit, person) for visit, group in roles for person in group]
        await asyncio.gather(
            *(repeat(visit, http, person, seed) for seed, (visit, person) in enumerate(everyone))
        )
    return run
