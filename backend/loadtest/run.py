"""``make loadtest``: fill a database of its own with a year of business, put ten times the shop's peak on the
API, and say whether every target of docs/phase-6/DESIGN.md section 5.5 was met.

The whole run is on this machine: PostgreSQL and Redis in containers of their own (Makefile), the API as two
processes without the edge proxy, and the visitors. See README.md for what the numbers do and do not say.
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import httpx
from app.container import Services
from app.core.config import Settings
from app.domains.kopi.business_day import DEFAULT_CUTOFF_HOUR, business_date

from loadtest import scenario, seed
from loadtest.database import BACKEND_DIR, LoadDatabase, api_environment, prepare
from loadtest.report import render_markdown, summarize

PORT = int(os.environ.get("LOADTEST_PORT", "58000"))
API_URL = f"http://127.0.0.1:{PORT}"
API_PROCESSES = 2
OUT = Path(os.environ.get("LOADTEST_OUT", str(BACKEND_DIR / "loadtest" / "out")))
MINUTES = float(os.environ.get("LOADTEST_MINUTES", "10"))
DAYS = int(os.environ.get("LOADTEST_DAYS", "365"))
ORDERS_PER_DAY = int(os.environ.get("LOADTEST_ORDERS_PER_DAY", "300"))
KEEP_DATA = os.environ.get("LOADTEST_KEEP_DATA", "") == "1"  # measure again on the data of the last run
SEED_ALLOWANCE = timedelta(minutes=20)


def _say(message: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {message}", flush=True)


def _today() -> date:
    """The business date, refusing a run that would cross into the next one: its reports would be of a day
    without orders."""
    now = datetime.now(UTC)
    today = business_date(now, DEFAULT_CUTOFF_HOUR)
    if business_date(now + SEED_ALLOWANCE + timedelta(minutes=MINUTES), DEFAULT_CUTOFF_HOUR) != today:
        raise SystemExit("the business day (04:00 WIB) would end during the run; start it after that")
    return today


@asynccontextmanager
async def _api(environment: Mapping[str, str]) -> AsyncIterator[None]:
    """The API as the image starts it (Dockerfile), with one process more; its log goes to a file."""
    command = [
        *(sys.executable, "-m", "uvicorn", "--factory", "app.main:create_app"),
        *("--host", "127.0.0.1", "--port", str(PORT), "--workers", str(API_PROCESSES)),
        *("--proxy-headers", "--no-server-header", "--no-date-header", "--timeout-graceful-shutdown", "20"),
    ]
    with (OUT / "api.log").open("wb") as log:
        process = await asyncio.create_subprocess_exec(
            *command, cwd=BACKEND_DIR, env=dict(environment), stdout=log, stderr=subprocess.STDOUT
        )
        try:
            await _ready(process)
            yield
        finally:
            if process.returncode is None:
                process.terminate()
            await process.wait()


async def _ready(process: asyncio.subprocess.Process) -> None:
    async with httpx.AsyncClient(trust_env=False) as http:
        for _ in range(120):
            if process.returncode is not None:
                break
            try:
                if (await http.get(f"{API_URL}/healthz")).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            await asyncio.sleep(0.5)
    raise SystemExit(f"the API did not start; see {OUT / 'api.log'}")


async def _verify_stock(environment: Mapping[str, str]) -> bool:
    process = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "app.cli", "kopi-verify-stock"), cwd=BACKEND_DIR, env=dict(environment)
    )
    return await process.wait() == 0


async def _shift(db: asyncpg.Connection, unit: Any, today: date) -> scenario.Shift:
    channels = await db.fetch("SELECT id, kind FROM app.kopi_channels ORDER BY code")
    first = await db.fetchval("SELECT min(business_date) FROM app.kopi_orders")
    newest = await db.fetchval("SELECT max(business_date) FROM app.kopi_orders")
    if newest != today:
        raise SystemExit("the data of the last run ends on another business day; run without KEEP_DATA")
    return scenario.Shift(
        unit=unit,
        counter=next(row["id"] for row in channels if row["kind"] == "LANGSUNG"),
        marketplaces=[row["id"] for row in channels if row["kind"] == "MARKETPLACE"],
        today=today,
        first_day=first,
    )


async def _measure(database: LoadDatabase, environment: Mapping[str, str], today: date) -> bool:
    settings = Settings.model_validate(
        {key.lower(): value for key, value in environment.items() if key not in ("PATH", "HOME")}
    )
    services = Services.build(settings)
    db = await asyncpg.connect(database.admin_url)
    facts: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": f"{os.cpu_count()} cores, {platform.system()} {platform.machine()}",
        "postgres": await db.fetchval("SHOW server_version"),
        "api_processes": API_PROCESSES,
        "minutes": MINUTES,
    }
    try:
        units = dict(await db.fetch("SELECT code, id FROM app.business_units"))
        people = await seed.sign_in(db, services, units["KOPI_RETAIL"])
        if not KEEP_DATA:
            _say(f"seeding {DAYS} days of {ORDERS_PER_DAY} orders")
            began = time.monotonic()
            async with httpx.AsyncClient(base_url=API_URL, timeout=30, trust_env=False) as http:
                made = await seed.fill(
                    db, http, people, units, today=today, days=DAYS, per_day=ORDERS_PER_DAY
                )
            _say(f"seeded in {time.monotonic() - began:.0f} s: {made}")
        for table in ("kopi_orders", "kopi_order_lines", "kopi_stock_movements"):
            facts[f"{table}_before"] = await db.fetchval(f"SELECT count(*) FROM app.{table}")  # noqa: S608
        facts["database_size"] = await db.fetchval(
            "SELECT pg_size_pretty(pg_database_size(current_database()))"
        )
        if not await _verify_stock(environment):
            raise SystemExit("the seeded stock does not add up; nothing was measured")
        _say(f"{MINUTES:g} minutes with 10 cashiers, 5 report readers and 10 viewers")
        shift = await _shift(db, units["KOPI_RETAIL"], today)
        run = await scenario.play(API_URL, people, shift, minutes=MINUTES)
        confirmed = len(run.samples.get("order_confirm", []))
        facts["orders_confirmed_per_minute"] = round(confirmed / MINUTES, 1)
        summary = summarize(run, stock_matches=await _verify_stock(environment))
    finally:
        await db.close()
        await services.aclose()
    (OUT / "report.json").write_text(summary.to_json(facts), encoding="utf-8")
    text = render_markdown(summary, facts)
    (OUT / "report.md").write_text(text, encoding="utf-8")
    print(text)
    return summary.passed


async def main() -> int:
    logging.getLogger("alembic").setLevel(logging.WARNING)
    today = _today()
    _say("keeping the data of the last run" if KEEP_DATA else "creating the database")
    database = await prepare(fresh=not KEEP_DATA)
    environment = api_environment(database)
    async with _api(environment):
        return 0 if await _measure(database, environment, today) else 1


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    sys.exit(asyncio.run(main()))
