"""A conflict may name what it conflicts with (``details``): lists of strings the application made, such as
document numbers, never the rejected input."""

from __future__ import annotations

import json

from app.core.errors import Conflict, _handle_app_error


async def body_of(error: Conflict) -> dict[str, object]:
    response = await _handle_app_error(None, error)  # type: ignore[arg-type]
    return dict(json.loads(bytes(response.body)))


async def test_a_conflict_carries_its_details() -> None:
    error = Conflict(
        "Used before.", code="DUPLICATE_BANK_REFERENCE", details={"invoice_numbers": ["INV/2026/0001"]}
    )
    body = await body_of(error)
    assert (body["code"], body["details"]) == (
        "DUPLICATE_BANK_REFERENCE",
        {"invoice_numbers": ["INV/2026/0001"]},
    )


async def test_details_are_left_out_when_there_are_none() -> None:
    assert "details" not in await body_of(Conflict("No."))
