"""What ``python -m app.cli`` prints."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from app import cli


def test_an_amount_is_printed_without_an_exponent(capsys: pytest.CaptureFixture[str]) -> None:
    some_id = uuid.uuid4()
    cli._print(
        {"nothing": Decimal("0E-8"), "some": Decimal("3.77120000"), "much": Decimal("100"), "id": some_id}
    )
    shown = json.loads(capsys.readouterr().out)
    assert shown == {"nothing": "0", "some": "3.7712", "much": "100", "id": str(some_id)}
