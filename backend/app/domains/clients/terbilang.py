"""Whole rupiah in Indonesian words (``terbilang``) for quotes, invoices and receipts."""

from __future__ import annotations

from decimal import Decimal

MAX_AMOUNT = Decimal(10_000_000_000)
_DIGITS = ("", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan")
_SCALES = ("", "ribu", "juta", "miliar")


def _below_thousand(n: int) -> list[str]:
    words: list[str] = []
    hundreds, rest = divmod(n, 100)
    if hundreds == 1:
        words.append("seratus")
    elif hundreds:
        words += [_DIGITS[hundreds], "ratus"]
    tens, ones = divmod(rest, 10)
    if rest == 10:
        words.append("sepuluh")
    elif rest == 11:
        words.append("sebelas")
    elif tens == 1:
        words += [_DIGITS[ones], "belas"]
    else:
        if tens:
            words += [_DIGITS[tens], "puluh"]
        if ones:
            words.append(_DIGITS[ones])
    return words


def terbilang(amount: Decimal) -> str:
    if not amount.is_finite() or amount != amount.to_integral_value() or not 0 <= amount <= MAX_AMOUNT:
        raise ValueError("terbilang takes whole rupiah from 0 to 10 billion")
    n = int(amount)
    if n == 0:
        return "nol rupiah"
    words: list[str] = []
    for scale in range(len(_SCALES) - 1, -1, -1):
        group, n = divmod(n, 1000**scale)
        if not group:
            continue
        if group == 1 and _SCALES[scale] == "ribu":
            words.append("seribu")
        else:
            words += _below_thousand(group)
            if _SCALES[scale]:
                words.append(_SCALES[scale])
    return " ".join([*words, "rupiah"])
