"""Amounts in words on quotes, invoices and receipts (``terbilang``), whole rupiah 0 to 10 billion."""

from __future__ import annotations

from decimal import Decimal

import pytest
from app.domains.clients.terbilang import terbilang


@pytest.mark.parametrize(
    ("amount", "words"),
    [
        (0, "nol rupiah"),
        (1, "satu rupiah"),
        (10, "sepuluh rupiah"),
        (11, "sebelas rupiah"),
        (12, "dua belas rupiah"),
        (20, "dua puluh rupiah"),
        (21, "dua puluh satu rupiah"),
        (100, "seratus rupiah"),
        (111, "seratus sebelas rupiah"),
        (250, "dua ratus lima puluh rupiah"),
        (1000, "seribu rupiah"),
        (11000, "sebelas ribu rupiah"),
        (100000, "seratus ribu rupiah"),
        (1001001, "satu juta seribu satu rupiah"),
        (1200000, "satu juta dua ratus ribu rupiah"),
        (
            999999999,
            "sembilan ratus sembilan puluh sembilan juta sembilan ratus sembilan puluh sembilan ribu "
            "sembilan ratus sembilan puluh sembilan rupiah",
        ),
        (1000000000, "satu miliar rupiah"),
        (10000000000, "sepuluh miliar rupiah"),
    ],
)
def test_terbilang(amount: int, words: str) -> None:
    assert terbilang(Decimal(amount)) == words


@pytest.mark.parametrize("amount", [Decimal("0.5"), Decimal(-1), Decimal(10000000001)])
def test_other_amounts_are_refused(amount: Decimal) -> None:
    with pytest.raises(ValueError, match="rupiah"):
        terbilang(amount)
