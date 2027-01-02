"""The recommendation rules (docs/phase-6/DESIGN.md section 5.3, docs/phase-8/DESIGN.md section 8,
docs/phase-9/DESIGN.md section 5): one pure function each.

A rule reads facts a query prepared and its one threshold, and writes fixed Indonesian sentences filled with
names, dates and amounts. No model is involved and nothing is changed: a recommendation only links to the page
where a person acts, and every link is one of the application's own paths built from an id or a date. Names
come from people, so readers show titles and details as text.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from types import MappingProxyType

from app.domains.clients.pricing import format_rupiah
from app.domains.finance.ledger import KIND_NAMES, ExpenseKind
from app.domains.finance.months import month_text
from app.domains.insights.catalog import RULES, Level
from app.domains.kopi.costing import whole_rupiah

CASH_CLOSES = 7  # day closes the cash rule looks at
BEST_SELLERS = 5
USAGE_DAYS = 14  # days of use behind a purchase suggestion

_MONTHS = (
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)  # fmt: skip
_UNIT_WORDS = {"GRAM": "gram", "ML": "ml", "PCS": "pcs"}
_ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class Recommendation:
    rule: str
    level: Level
    business_unit_id: uuid.UUID | None  # None: of the whole company
    subject_id: str  # what a snooze or a dismissal holds on to
    title: str
    detail: str
    amount: Decimal | None  # whole rupiah at stake, for the order
    age_days: int | None
    link: str
    # Of a line that stands for several problems: the date its newest one began to count. A dismissal made
    # before that date does not hide the line, since nobody has seen that problem yet.
    newest: date | None = None


# ---------------------------------------------------------------------- facts
@dataclass(frozen=True, slots=True)
class StockLevelFact:
    business_unit_id: uuid.UUID
    item_id: uuid.UUID
    name: str
    base_unit: str
    on_hand: Decimal
    min_stock: Decimal
    used_14_days: Decimal
    purchase_unit: str | None
    purchase_factor: Decimal | None
    days_seen: int = USAGE_DAYS  # days since its first movement, at most ``USAGE_DAYS``
    produced: bool = False  # made here (processed material or finished goods), not bought


@dataclass(frozen=True, slots=True)
class ChannelMarginFact:
    """One product with its default options on one channel; ``None`` where no price, fee or cost is known."""

    business_unit_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    channel_id: uuid.UUID
    channel_name: str
    price: Decimal | None
    margin: Decimal | None  # rupiah left after the channel's fee and the HPP


@dataclass(frozen=True, slots=True)
class OpenDayFact:
    business_unit_id: uuid.UUID
    business_date: date
    transactions: int
    today: date


@dataclass(frozen=True, slots=True)
class CashCloseFact:
    business_unit_id: uuid.UUID
    business_date: date
    difference: Decimal  # counted less expected cash


@dataclass(frozen=True, slots=True)
class UnpaidPayoutFact:
    """The marketplace orders of one date that no recorded payout covers."""

    business_unit_id: uuid.UUID
    channel_id: uuid.UUID
    channel_name: str
    business_date: date
    orders: int
    amount: Decimal
    today: date


@dataclass(frozen=True, slots=True)
class MissedPostFact:
    business_unit_id: uuid.UUID
    post_id: uuid.UUID
    title: str
    planned_on: date
    today: date


@dataclass(frozen=True, slots=True)
class CalendarFact:
    """The content calendar of a unit that has at least one post, put away or not."""

    business_unit_id: uuid.UUID
    last_planned: date | None  # before today
    next_planned: date | None  # today or later
    today: date


@dataclass(frozen=True, slots=True)
class InvoiceFact:
    business_unit_id: uuid.UUID
    invoice_id: uuid.UUID
    number: str
    client_name: str
    client_project_id: uuid.UUID
    outstanding: Decimal
    due_on: date
    today: date


@dataclass(frozen=True, slots=True)
class QuoteFact:
    business_unit_id: uuid.UUID
    quote_id: uuid.UUID
    number: str
    client_name: str
    total: Decimal
    valid_until: date
    today: date


@dataclass(frozen=True, slots=True)
class MilestoneFact:
    business_unit_id: uuid.UUID
    milestone_id: uuid.UUID
    title: str
    client_project_id: uuid.UUID
    project_code: str
    due_on: date
    today: date


@dataclass(frozen=True, slots=True)
class SlipFact:
    """A verified payment whose withheld tax still has no slip number."""

    business_unit_id: uuid.UUID
    payment_id: uuid.UUID
    invoice_number: str
    client_name: str
    withheld: Decimal
    received_on: date
    today: date


@dataclass(frozen=True, slots=True)
class PendingPaymentFact:
    business_unit_id: uuid.UUID
    payment_id: uuid.UUID
    invoice_number: str
    client_name: str
    amount: Decimal
    recorded_on: date
    today: date


@dataclass(frozen=True, slots=True)
class ReadyItemFact:
    """A clip with sale rights and metadata that nobody submitted anywhere. What each marketplace's checklist
    says about it is not known here."""

    business_unit_id: uuid.UUID
    item_id: uuid.UUID
    title: str
    ready_since: date
    today: date


@dataclass(frozen=True, slots=True)
class UnsentFact:
    """A submission that waits for its approval, or is approved and waits for someone to upload it."""

    business_unit_id: uuid.UUID
    submission_id: uuid.UUID
    item_id: uuid.UUID
    title: str
    platform_name: str
    approved: bool
    since: date
    today: date


@dataclass(frozen=True, slots=True)
class ReviewFact:
    business_unit_id: uuid.UUID
    submission_id: uuid.UUID
    item_id: uuid.UUID
    title: str
    platform_name: str
    submitted_on: date
    today: date


@dataclass(frozen=True, slots=True)
class RejectedFact:
    business_unit_id: uuid.UUID
    submission_id: uuid.UUID
    item_id: uuid.UUID
    title: str
    platform_name: str
    rejected_on: date
    today: date


@dataclass(frozen=True, slots=True)
class BestSellerFact:
    business_unit_id: uuid.UUID
    item_id: uuid.UUID
    title: str
    units: int


@dataclass(frozen=True, slots=True)
class PrivacyRequestFact:
    """What somebody asked about their own data and nobody answered yet. Not whose it is."""

    business_unit_id: uuid.UUID
    request_id: uuid.UUID
    kind: str
    due_on: date
    today: date


# The facts of finance name the kind and amount of a cost, never whom it pays: the scheduler reads them too.
@dataclass(frozen=True, slots=True)
class BillFact:
    """A cost that counts and is not paid."""

    business_unit_id: uuid.UUID | None
    expense_id: uuid.UUID
    kind: str
    amount: Decimal
    due_on: date
    today: date


@dataclass(frozen=True, slots=True)
class WaitingCostFact:
    business_unit_id: uuid.UUID | None
    expense_id: uuid.UUID
    kind: str
    amount: Decimal
    recorded_on: date
    today: date


@dataclass(frozen=True, slots=True)
class FinanceMonthFact:
    """The last whole month of a unit where something was earned or spent."""

    business_unit_id: uuid.UUID
    month: date
    result: Decimal  # whole rupiah
    costs: bool  # one was recorded, also if it still waits


# ---------------------------------------------------------------------- wording
def short_date(value: date) -> str:
    """``23 Des 2026``."""
    return f"{value.day} {_MONTHS[value.month - 1][:3]} {value.year}"


def _number(value: Decimal) -> str:
    """``-1.250,5``: dots between thousands, a comma before the decimals, no trailing zeros."""
    whole, _, places = f"{abs(value):,f}".partition(".")
    places = places.rstrip("0")
    text = whole.replace(",", ".") + (f",{places}" if places else "")
    return f"-{text}" if value < 0 and text.strip("0,.") else text


def _amount(value: Decimal, base_unit: str) -> str:
    return f"{_number(value)} {_UNIT_WORDS[base_unit]}"


def _rupiah(value: Decimal) -> str:
    whole = whole_rupiah(value)
    return ("-" if whole < 0 else "") + format_rupiah(abs(whole))


def _found(
    rule: str,
    business_unit_id: uuid.UUID | None,
    subject: object,
    title: str,
    detail: str,
    link: str,
    *,
    amount: Decimal | None = None,
    age_days: int | None = None,
    newest: date | None = None,
) -> Recommendation:
    return Recommendation(
        rule, RULES[rule].level, business_unit_id, str(subject), title, detail, amount, age_days, link, newest
    )


# ---------------------------------------------------------------------- order
_LEVELS = {level: position for position, level in enumerate(Level)}


def ranked(found: Iterable[Recommendation]) -> list[Recommendation]:
    """By level, then the most money, then the oldest, then by rule; equals stay as their rule gave them."""
    return sorted(
        found,
        key=lambda item: (
            _LEVELS[item.level],
            item.amount is None,
            -(item.amount or _ZERO),
            item.age_days is None,
            -(item.age_days or 0),
            item.rule,
        ),
    )


def most_urgent(found: Iterable[Recommendation], limit: int) -> list[Recommendation]:
    """The first ``limit``, but never so that many cases of one rule push another rule off the list: a rule
    gets its next line only when every rule has had as many."""
    seen: Counter[str] = Counter()
    turns = []
    for item in ranked(found):
        turns.append((seen[item.rule], item))
        seen[item.rule] += 1
    return ranked(item for _, item in sorted(turns, key=lambda turn: turn[0])[:limit])


# ---------------------------------------------------------------------- coffee shop
def _purchase(fact: StockLevelFact, days: int) -> str:
    """For ``days`` at the average use of the last fourteen days, or of a newer item's days so far."""
    seen = min(max(fact.days_seen, 1), USAGE_DAYS)
    target = max(fact.used_14_days / seen * days, fact.min_stock)
    missing = max(target - fact.on_hand, _ZERO)
    basis = f" (dihitung dari {seen} hari pemakaian)" if fact.used_14_days and seen < USAGE_DAYS else ""
    if fact.produced:
        return "Buat batch baru."
    if fact.purchase_unit is None or not fact.purchase_factor:
        amount = max(missing.to_integral_value(ROUND_CEILING), Decimal(1))
        return f"Beli ± {_amount(amount, fact.base_unit)}{basis}."
    units = max((missing / fact.purchase_factor).to_integral_value(ROUND_CEILING), Decimal(1))
    return f"Beli ± {_number(units)} {fact.purchase_unit}{basis}."


def kopi_stock_low(facts: Sequence[StockLevelFact], days: int) -> list[Recommendation]:
    """At or below a minimum the item has; below zero is ``KOPI_STOCK_NEGATIVE`` alone."""
    return [
        _found(
            "KOPI_STOCK_LOW",
            fact.business_unit_id,
            fact.item_id,
            f"{fact.name} tepat di batas minimum"
            if fact.on_hand == fact.min_stock
            else f"{fact.name} di bawah minimum",
            f"Stok {_amount(fact.on_hand, fact.base_unit)}, "
            f"minimum {_amount(fact.min_stock, fact.base_unit)}. {_purchase(fact, days)}",
            f"/kopi/items/{fact.item_id}",
        )
        for fact in facts
        if fact.min_stock > 0 and 0 <= fact.on_hand <= fact.min_stock
    ]


def kopi_stock_negative(facts: Sequence[StockLevelFact]) -> list[Recommendation]:
    return [
        _found(
            "KOPI_STOCK_NEGATIVE",
            fact.business_unit_id,
            fact.item_id,
            f"Stok {fact.name} minus",
            f"Tercatat {_amount(fact.on_hand, fact.base_unit)}. Catat penerimaan yang tertinggal "
            "atau hitung stok.",
            f"/kopi/items/{fact.item_id}",
        )
        for fact in facts
        if fact.on_hand < 0
    ]


def kopi_thin_margin(facts: Sequence[ChannelMarginFact], percent: int) -> list[Recommendation]:
    """Below ``percent`` of the price. A product without a price or cost cannot be judged and is left out."""
    found = []
    for fact in facts:
        if fact.price is None or fact.price <= 0 or fact.margin is None:
            continue
        if fact.margin * 100 >= percent * fact.price:
            continue
        where = f"{fact.product_name} di {fact.channel_name}"
        shown = (fact.margin * 100 / fact.price).to_integral_value(ROUND_FLOOR)
        found.append(
            _found(
                "KOPI_THIN_MARGIN",
                fact.business_unit_id,
                f"{fact.product_id}:{fact.channel_id}",
                f"{where} dijual rugi" if fact.margin < 0 else f"Margin {where} {shown}%",
                f"Batas {percent}%. Dari harga {_rupiah(fact.price)}, sisa setelah komisi dan HPP "
                f"{_rupiah(fact.margin)}.",
                f"/kopi/products/{fact.product_id}",
            )
        )
    return found


def kopi_day_not_closed(facts: Sequence[OpenDayFact], days: int) -> list[Recommendation]:
    """One recommendation per unit: a shop that forgets to close has one problem, not one a day."""
    by_unit: dict[uuid.UUID, list[OpenDayFact]] = defaultdict(list)
    for fact in facts:
        if (fact.today - fact.business_date).days >= days:
            by_unit[fact.business_unit_id].append(fact)
    found = []
    for unit, open_ in by_unit.items():
        oldest = min(open_, key=lambda fact: fact.business_date)
        transactions = sum(fact.transactions for fact in open_)
        if len(open_) == 1:
            title = f"Hari usaha {short_date(oldest.business_date)} belum ditutup"
            detail = f"{transactions} transaksi tercatat pada tanggal itu."
        else:
            title = f"{len(open_)} hari usaha belum ditutup"
            detail = (
                f"Paling lama {short_date(oldest.business_date)}. "
                f"{transactions} transaksi tercatat pada hari-hari itu."
            )
        found.append(
            _found(
                "KOPI_DAY_NOT_CLOSED",
                unit,
                "open-days",
                title,
                detail,
                f"/kopi/day-close?date={oldest.business_date.isoformat()}",
                age_days=(oldest.today - oldest.business_date).days,
                newest=max(fact.business_date for fact in open_) + timedelta(days=days),
            )
        )
    return found


def kopi_cash_short(facts: Sequence[CashCloseFact], times: int) -> list[Recommendation]:
    """Cash short in at least ``times`` of a unit's last seven closes. The newest shortage is the subject, so
    dismissing one pattern does not hide the next shortage."""
    by_unit: dict[uuid.UUID, list[CashCloseFact]] = defaultdict(list)
    for fact in facts:
        by_unit[fact.business_unit_id].append(fact)
    found = []
    for unit, closes in by_unit.items():
        last = sorted(closes, key=lambda close: close.business_date, reverse=True)[:CASH_CLOSES]
        short = [close for close in last if close.difference < 0]
        if len(short) < times:
            continue
        missing = -sum((close.difference for close in short), _ZERO)
        found.append(
            _found(
                "KOPI_CASH_SHORT",
                unit,
                short[0].business_date.isoformat(),
                f"Kas kurang {len(short)} kali dalam {len(last)} tutup hari terakhir",
                f"Jumlah kekurangan {_rupiah(missing)}, terakhir {short_date(short[0].business_date)}.",
                "/kopi/cash",
                amount=missing,
            )
        )
    return found


def kopi_payout_late(facts: Sequence[UnpaidPayoutFact], days: int) -> list[Recommendation]:
    """One recommendation per channel and month of the orders, not one per day."""
    months: dict[tuple[uuid.UUID, uuid.UUID, int, int], list[UnpaidPayoutFact]] = defaultdict(list)
    for fact in facts:
        if (fact.today - fact.business_date).days >= days:
            day = fact.business_date
            months[(fact.business_unit_id, fact.channel_id, day.year, day.month)].append(fact)
    found = []
    for (unit, channel_id, year, month), late in months.items():
        oldest = min(late, key=lambda fact: fact.business_date)
        amount = sum((fact.amount for fact in late), _ZERO)
        found.append(
            _found(
                "KOPI_PAYOUT_LATE",
                unit,
                f"{channel_id}:{year}-{month:02d}",
                f"Pencairan {oldest.channel_name} bulan {_MONTHS[month - 1]} {year} belum tercatat",
                f"{sum(fact.orders for fact in late)} pesanan senilai {_rupiah(amount)}, paling lama "
                f"{short_date(oldest.business_date)}.",
                "/kopi/payouts",
                amount=amount,
                age_days=(oldest.today - oldest.business_date).days,
                newest=max(fact.business_date for fact in late) + timedelta(days=days),
            )
        )
    return found


# ---------------------------------------------------------------------- content calendar
def marketing_post_missed(facts: Sequence[MissedPostFact], days: int) -> list[Recommendation]:
    """One recommendation per unit: who stopped posting has one problem, not one a day."""
    by_unit: dict[uuid.UUID, list[MissedPostFact]] = defaultdict(list)
    for fact in facts:
        if (fact.today - fact.planned_on).days >= days:
            by_unit[fact.business_unit_id].append(fact)
    found = []
    for unit, missed in by_unit.items():
        oldest = min(missed, key=lambda fact: fact.planned_on)
        planned = f"irencanakan {short_date(oldest.planned_on)}. "
        act = "Unggah, pindahkan tanggalnya, atau singkirkan."
        single = len(missed) == 1
        found.append(
            _found(
                "MARKETING_POST_MISSED",
                unit,
                "missed-posts",
                f"Kiriman belum tayang: {oldest.title}"
                if single
                else f"{len(missed)} kiriman lewat tanggalnya dan belum tayang",
                (f"D{planned}" if single else f"Paling lama d{planned}") + act,
                f"/marketing/posts/{oldest.post_id}" if single else f"/marketing?view=MISSED&unit={unit}",
                age_days=(oldest.today - oldest.planned_on).days,
                newest=max(fact.planned_on for fact in missed) + timedelta(days=days),
            )
        )
    return found


def marketing_week_empty(facts: Sequence[CalendarFact], days: int) -> list[Recommendation]:
    """Nothing is planned for today and the days after it, ``days`` in all."""
    found = []
    for fact in facts:
        if fact.next_planned is not None and (fact.next_planned - fact.today).days < days:
            continue
        said = []
        if fact.last_planned is not None:
            said.append(f"Kiriman terakhir direncanakan {short_date(fact.last_planned)}.")
        if fact.next_planned is not None:
            said.append(f"Berikutnya baru {short_date(fact.next_planned)}.")
        found.append(
            _found(
                "MARKETING_WEEK_EMPTY",
                fact.business_unit_id,
                "calendar",
                f"Belum ada kiriman untuk {days} hari ke depan",
                " ".join(said) or "Ada kiriman di kalender, tetapi belum satu pun diberi tanggal.",
                f"/marketing?unit={fact.business_unit_id}",
                age_days=None if fact.last_planned is None else (fact.today - fact.last_planned).days,
                newest=None if fact.last_planned is None else fact.last_planned + timedelta(days=1),
            )
        )
    return found


# ---------------------------------------------------------------------- client services
def client_invoice_overdue(facts: Sequence[InvoiceFact], days: int) -> list[Recommendation]:
    return [
        _found(
            "CLIENT_INVOICE_OVERDUE",
            fact.business_unit_id,
            fact.invoice_id,
            f"Tagihan {fact.number} lewat {(fact.today - fact.due_on).days} hari",
            f"Sisa {_rupiah(fact.outstanding)} dari {fact.client_name}, "
            f"jatuh tempo {short_date(fact.due_on)}.",
            f"/clients/projects/{fact.client_project_id}",
            amount=fact.outstanding,
            age_days=(fact.today - fact.due_on).days,
        )
        for fact in facts
        if fact.outstanding > 0 and (fact.today - fact.due_on).days >= days
    ]


def _until(days_left: int) -> str:
    if days_left < 0:
        return f"sudah lewat {-days_left} hari"
    if days_left == 0:
        return "berakhir hari ini"
    return "berakhir besok" if days_left == 1 else f"berakhir {days_left} hari lagi"


def client_quote_expiring(facts: Sequence[QuoteFact], days: int) -> list[Recommendation]:
    """A sent quote without an answer whose last valid day is at most ``days`` away, or has passed."""
    return [
        _found(
            "CLIENT_QUOTE_EXPIRING",
            fact.business_unit_id,
            fact.quote_id,
            f"Penawaran {fact.number} {_until((fact.valid_until - fact.today).days)}",
            f"{fact.client_name}, {_rupiah(fact.total)}, berlaku sampai {short_date(fact.valid_until)}. "
            "Belum ada jawaban klien.",
            f"/clients/quotes/{fact.quote_id}",
            amount=fact.total,
            age_days=max((fact.today - fact.valid_until).days, 0),
        )
        for fact in facts
        if (fact.valid_until - fact.today).days <= days
    ]


def client_milestone_overdue(facts: Sequence[MilestoneFact], days: int) -> list[Recommendation]:
    return [
        _found(
            "CLIENT_MILESTONE_OVERDUE",
            fact.business_unit_id,
            fact.milestone_id,
            f"Tahap “{fact.title}” lewat {(fact.today - fact.due_on).days} hari",
            f"Proyek {fact.project_code}, seharusnya selesai {short_date(fact.due_on)}.",
            f"/clients/projects/{fact.client_project_id}",
            age_days=(fact.today - fact.due_on).days,
        )
        for fact in facts
        if (fact.today - fact.due_on).days >= days
    ]


def client_slip_missing(facts: Sequence[SlipFact], days: int) -> list[Recommendation]:
    return [
        _found(
            "CLIENT_SLIP_MISSING",
            fact.business_unit_id,
            fact.payment_id,
            f"Bukti potong PPh 23 untuk {fact.invoice_number} belum ada",
            f"{fact.client_name} memotong {_rupiah(fact.withheld)} "
            f"dari pembayaran {short_date(fact.received_on)}.",
            "/clients/payments",
            amount=fact.withheld,
            age_days=(fact.today - fact.received_on).days,
        )
        for fact in facts
        if (fact.today - fact.received_on).days >= days
    ]


def client_payment_unverified(facts: Sequence[PendingPaymentFact], days: int) -> list[Recommendation]:
    return [
        _found(
            "CLIENT_PAYMENT_UNVERIFIED",
            fact.business_unit_id,
            fact.payment_id,
            f"Pembayaran {fact.invoice_number} menunggu verifikasi "
            f"{(fact.today - fact.recorded_on).days} hari",
            f"{_rupiah(fact.amount)} dari {fact.client_name}, dicatat {short_date(fact.recorded_on)}.",
            "/clients/payments",
            amount=fact.amount,
            age_days=(fact.today - fact.recorded_on).days,
        )
        for fact in facts
        if (fact.today - fact.recorded_on).days >= days
    ]


# ---------------------------------------------------------------------- stock video
def stock_ready_not_submitted(
    ready: Sequence[ReadyItemFact], unsent: Sequence[UnsentFact], days: int
) -> list[Recommendation]:
    """Clips no marketplace has yet: nobody submitted them, or the submission stopped before the upload,
    which a person does by hand."""
    return [
        _found(
            "STOCK_READY_NOT_SUBMITTED",
            fact.business_unit_id,
            fact.item_id,
            f"“{fact.title}” belum diajukan ke marketplace",
            f"Hak jual lengkap dan metadata sudah ada sejak {short_date(fact.ready_since)}. "
            "Cek checklist marketplace di halaman klip.",
            f"/stock/items/{fact.item_id}",
            age_days=(fact.today - fact.ready_since).days,
        )
        for fact in ready
        if (fact.today - fact.ready_since).days >= days
    ] + [
        _found(
            "STOCK_READY_NOT_SUBMITTED",
            fact.business_unit_id,
            fact.submission_id,
            f"“{fact.title}” sudah disetujui untuk {fact.platform_name}, belum diunggah"
            if fact.approved
            else f"“{fact.title}” menunggu persetujuan untuk {fact.platform_name}",
            f"Disetujui {short_date(fact.since)}. Unduh paketnya, unggah di portal marketplace, "
            "lalu catat statusnya."
            if fact.approved
            else f"Diminta {short_date(fact.since)}. Setujui atau tolak pengajuannya.",
            f"/stock/items/{fact.item_id}",
            age_days=(fact.today - fact.since).days,
        )
        for fact in unsent
        if (fact.today - fact.since).days >= days
    ]


def stock_review_stale(facts: Sequence[ReviewFact], days: int) -> list[Recommendation]:
    return [
        _found(
            "STOCK_REVIEW_STALE",
            fact.business_unit_id,
            fact.submission_id,
            f"“{fact.title}” di {fact.platform_name} belum ada keputusan",
            f"Diajukan {short_date(fact.submitted_on)}. Cek portal marketplace, lalu catat statusnya.",
            f"/stock/items/{fact.item_id}",
            age_days=(fact.today - fact.submitted_on).days,
        )
        for fact in facts
        if (fact.today - fact.submitted_on).days >= days
    ]


def stock_rejected_open(facts: Sequence[RejectedFact], days: int) -> list[Recommendation]:
    return [
        _found(
            "STOCK_REJECTED_OPEN",
            fact.business_unit_id,
            fact.submission_id,
            f"“{fact.title}” ditolak {fact.platform_name}, belum diajukan ulang",
            f"Ditolak {short_date(fact.rejected_on)}. Perbaiki lalu ajukan ulang, "
            "atau abaikan bila tidak dilanjutkan.",
            f"/stock/items/{fact.item_id}",
            age_days=(fact.today - fact.rejected_on).days,
        )
        for fact in facts
        if (fact.today - fact.rejected_on).days >= days
    ]


def stock_best_seller(facts: Sequence[BestSellerFact], units: int) -> list[Recommendation]:
    """At most the five clips that sold most, each with at least ``units`` sold."""
    sold = sorted(
        (fact for fact in facts if fact.units >= units), key=lambda fact: (-fact.units, fact.item_id)
    )
    return [
        _found(
            "STOCK_BEST_SELLER",
            fact.business_unit_id,
            fact.item_id,
            f"“{fact.title}” termasuk paling laku",
            f"Terjual {fact.units} unit dalam 90 hari terakhir. Pertimbangkan variasi dengan tema serupa.",
            f"/stock/items/{fact.item_id}",
        )
        for fact in sold[:BEST_SELLERS]
    ]


# ---------------------------------------------------------------------- finance
def _due(days_left: int) -> str:
    if days_left < 0:
        return f"lewat {-days_left} hari"
    if days_left == 0:
        return "jatuh tempo hari ini"
    return "jatuh tempo besok" if days_left == 1 else f"jatuh tempo {days_left} hari lagi"


def _cost(kind: str, amount: Decimal) -> str:
    return f"{KIND_NAMES[ExpenseKind(kind)]} {_rupiah(amount)}"


def _month(month: date) -> str:
    return f"{_MONTHS[month.month - 1]} {month.year}"


def finance_bill_due(facts: Sequence[BillFact], days: int) -> list[Recommendation]:
    """A bill that is at most ``days`` away from its day, or past it."""
    return [
        _found(
            "FINANCE_BILL_DUE",
            fact.business_unit_id,
            fact.expense_id,
            f"{_cost(fact.kind, fact.amount)} {_due((fact.due_on - fact.today).days)}",
            f"Jatuh tempo {short_date(fact.due_on)}. Bayar, lalu catat pembayarannya.",
            f"/finance/expenses/{fact.expense_id}",
            amount=fact.amount,
            age_days=max((fact.today - fact.due_on).days, 0),
        )
        for fact in facts
        if (fact.due_on - fact.today).days <= days
    ]


def finance_cost_waiting(facts: Sequence[WaitingCostFact], days: int) -> list[Recommendation]:
    """Only the Owner decides, and only the Owner reads this list."""
    return [
        _found(
            "FINANCE_COST_WAITING",
            fact.business_unit_id,
            fact.expense_id,
            f"{_cost(fact.kind, fact.amount)} menunggu keputusan Anda",
            f"Dicatat {short_date(fact.recorded_on)}. Selama menunggu, biaya ini belum dihitung di hasil.",
            f"/finance/expenses/{fact.expense_id}",
            amount=fact.amount,
            age_days=(fact.today - fact.recorded_on).days,
        )
        for fact in facts
        if (fact.today - fact.recorded_on).days >= days
    ]


def finance_no_costs(facts: Sequence[FinanceMonthFact]) -> list[Recommendation]:
    return [
        _found(
            "FINANCE_NO_COSTS",
            fact.business_unit_id,
            f"{fact.business_unit_id}:{month_text(fact.month)}",
            f"Biaya {_month(fact.month)} belum dicatat",
            "Tanpa gaji, sewa, listrik, dan biaya lain, hasil bulan itu terlihat lebih baik dari yang "
            "sebenarnya.",
            f"/finance/expenses?month={month_text(fact.month)}&unit={fact.business_unit_id}",
        )
        for fact in facts
        if not fact.costs
    ]


def finance_loss(facts: Sequence[FinanceMonthFact]) -> list[Recommendation]:
    return [
        _found(
            "FINANCE_LOSS",
            fact.business_unit_id,
            f"{fact.business_unit_id}:{month_text(fact.month)}",
            f"Hasil {_month(fact.month)} minus {_rupiah(-fact.result)}",
            "Yang keluar lebih besar daripada yang masuk. Baris penyebabnya ada di ringkasan keuangan.",
            f"/finance?month={month_text(fact.month)}",
            amount=-fact.result,
        )
        for fact in facts
        if fact.result < 0
    ]


# ------------------------------------------------------------------ personal data
_ASKED: Mapping[str, str] = MappingProxyType(
    {"SALINAN": "salinan data", "PERBAIKAN": "perbaikan data", "HAPUS": "penghapusan data"}
)


def privacy_request_due(facts: Sequence[PrivacyRequestFact], days: int) -> list[Recommendation]:
    """A request at most ``days`` away from its deadline, or past it. It names nobody."""
    return [
        _found(
            "PRIVACY_REQUEST_DUE",
            fact.business_unit_id,
            fact.request_id,
            f"Permintaan {_ASKED[fact.kind]} {_due((fact.due_on - fact.today).days)}",
            f"Batas menjawab {short_date(fact.due_on)}: 3 x 24 jam sejak permintaan diterima.",
            f"/privacy/{fact.request_id}",
            age_days=max((fact.today - fact.due_on).days, 0),
        )
        for fact in facts
        if (fact.due_on - fact.today).days <= days
    ]
