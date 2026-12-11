"""Run ``python -m app.cli`` as a subprocess against the test database (as operators would)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class CliResult:
    code: int
    report: dict[str, Any]
    output: str


async def run_cli(*args: str, env: dict[str, str]) -> CliResult:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.cli",
        *args,
        cwd=BACKEND_DIR,
        env={"PATH": os.environ.get("PATH", ""), **env},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await process.communicate()
    output = out.decode() + err.decode()
    lines = [line for line in out.decode().splitlines() if line.startswith("{")]
    report = json.loads(lines[-1]) if lines else {}
    assert process.returncode is not None
    return CliResult(process.returncode, report, output)
