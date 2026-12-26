"""Client and stock records of a reasonable size for one year: 80 clients with 240 quotes and 200 projects
(their invoices and payments), and 360 clips with their submissions and twelve monthly royalty reports.

Rows are written directly, with the shapes the services leave behind. What nothing in the scenario reads
(PDF bytes, storage objects, upload intents, step-up trails) is not created.
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import uuid
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg

CLIENTS, PROJECTS, SENT_QUOTES = 80, 200, 40
CLIPS = 360
ROYALTY_MONTHS, ROYALTY_LINES = 12, 500


class _Writer:
    """Rows as dictionaries, copied table by table; a table's rows all have the same keys."""

    def __init__(self) -> None:
        self._rows: dict[str, list[dict[str, Any]]] = defaultdict(list)

    def add(self, table: str, **values: Any) -> uuid.UUID:
        row_id: uuid.UUID = values.setdefault("id", uuid.uuid4())
        self._rows[table].append(values)
        return row_id

    async def copy(self, db: asyncpg.Connection) -> None:
        for table, rows in self._rows.items():
            columns = list(rows[0])
            records = [tuple(row[column] for column in columns) for row in rows]
            await db.copy_records_to_table(table, schema_name="app", columns=columns, records=records)


def _hash(value: uuid.UUID) -> str:
    return hashlib.sha256(value.bytes).hexdigest()


def _keys() -> dict[str, Any]:
    key = uuid.uuid4()
    return {"idempotency_key": f"load-{key}", "request_fingerprint": _hash(key)}


def _at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 3, tzinfo=UTC)


# ---------------------------------------------------------------------- clients
def _clients(out: _Writer, unit: uuid.UUID, owner: uuid.UUID, today: date, rng: random.Random) -> None:
    clients = [
        out.add(
            "clients",
            business_unit_id=unit,
            display_name=f"Klien {number:03d}",
            status="ACTIVE",
            created_by=owner,
            created_at=_at(today - timedelta(days=400)),
            updated_at=_at(today - timedelta(days=400)),
        )
        for number in range(1, CLIENTS + 1)
    ]
    numbers = {"PNW": 0, "INV": 0}

    def number(series: str, day: date, separator: str = "/") -> str:
        numbers[series] += 1
        return f"{series}{separator}{day.year}{separator}{numbers[series]:04d}"

    for sequence in range(PROJECTS + SENT_QUOTES):
        accepted = sequence < PROJECTS
        day = today - timedelta(days=rng.randint(1, 360) if accepted else rng.randint(1, 25))
        quote, version, project = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        client = rng.choice(clients)
        total = Decimal(rng.randint(10, 80) * 250_000)
        half = total / 2
        made = {"created_by": owner, "created_at": _at(day), "updated_at": _at(day)}
        quote_number = number("PNW", day)
        out.add(
            "client_quotes",
            id=quote,
            business_unit_id=unit,
            number=quote_number,
            kind="BASE",
            client_id=client,
            status="ACCEPTED" if accepted else "SENT",
            current_version_id=version,
            **_keys(),
            **made,
        )
        out.add(
            "client_quote_versions",
            id=version,
            business_unit_id=unit,
            quote_id=quote,
            version_no=1,
            state="CURRENT",
            rate_card_id=uuid.uuid4(),
            title=f"Video promosi {sequence + 1}",
            discount_percent=0,
            dp_percent=50,
            delivery_due=day + timedelta(days=30),
            valid_until=day + timedelta(days=14),
            subtotal=total,
            discount_amount=Decimal(0),
            total=total,
            dp_amount=half,
            final_amount=half,
            tax_amount=Decimal(0),
            **made,
        )
        if not accepted:
            continue
        done = (today - day).days > 60
        out.add(
            "client_projects",
            id=project,
            business_unit_id=unit,
            code=quote_number.replace("/", "-"),
            client_id=client,
            base_quote_id=quote,
            title=f"Video promosi {sequence + 1}",
            delivery_due=day + timedelta(days=30),
            contract_total=total,
            lifecycle="COMPLETED" if done else "OPEN",
            completed_by=owner if done else None,
            completed_at=_at(day + timedelta(days=60)) if done else None,
            **made,
        )
        for step, title in enumerate(("Pengambilan gambar", "Draf pertama", "Serah terima"), start=1):
            due = day + timedelta(days=step * 9)
            finished = done or rng.random() < 0.6
            out.add(
                "client_project_milestones",
                business_unit_id=unit,
                client_project_id=project,
                title=title,
                due_on=due,
                done_at=_at(due) if finished else None,
                **made,
            )
        for kind, offset in (("DP", 0), ("FINAL", 30)):
            issued = day + timedelta(days=offset)
            if issued > today:
                continue
            _invoice(
                out, unit, owner, rng, project, quote, version, kind, half, number("INV", issued), issued
            )


def _invoice(
    out: _Writer,
    unit: uuid.UUID,
    owner: uuid.UUID,
    rng: random.Random,
    project: uuid.UUID,
    quote: uuid.UUID,
    version: uuid.UUID,
    kind: str,
    amount: Decimal,
    number: str,
    issued: date,
) -> None:
    invoice = out.add(
        "client_invoices",
        business_unit_id=unit,
        number=number,
        kind=kind,
        client_project_id=project,
        quote_id=quote,
        quote_version_id=version,
        amount=amount,
        issued_on=issued,
        due_on=issued + timedelta(days=14),
        state="ISSUED",
        profile_id=uuid.uuid4(),
        pdf_file_id=uuid.uuid4(),
        issued_by=owner,
        issued_at=_at(issued),
        updated_at=_at(issued),
        **_keys(),
    )
    roll = rng.random()
    if roll < 0.05:  # nobody paid
        return
    verified = roll > 0.08
    withheld = (amount * 2 / 100).quantize(Decimal(1)) if rng.random() < 0.3 else Decimal(0)
    received = issued + timedelta(days=5)
    out.add(
        "client_payments",
        business_unit_id=unit,
        invoice_id=invoice,
        cash_amount=amount - withheld,
        withholding_amount=withheld,
        withholding_ref=f"BP-{number}" if withheld and rng.random() < 0.8 else None,
        received_on=received,
        method="BANK_TRANSFER",
        status="VERIFIED" if verified else "PENDING_VERIFICATION",
        recorded_by=owner,
        recorded_at=_at(received),
        verified_by=owner if verified else None,
        verified_at=_at(received) if verified else None,
        verify_step_up_at=_at(received) if verified else None,
        bank_reference=f"TRF-{invoice.hex[:12]}" if verified else None,
        updated_at=_at(received),
        **_keys(),
    )


# ---------------------------------------------------------------------- stock
def _stock(out: _Writer, unit: uuid.UUID, owner: uuid.UUID, today: date, rng: random.Random) -> None:
    submissions: list[tuple[uuid.UUID, str]] = []
    for number in range(1, CLIPS + 1):
        at = _at(today - timedelta(days=CLIPS + 1 - number))
        asset, version, item, metadata = (uuid.uuid4() for _ in range(4))
        made = {"created_at": at, "updated_at": at}
        out.add(
            "assets",
            id=asset,
            business_unit_id=unit,
            kind="VIDEO",
            title=f"Klip {number:03d}",
            status="READY",
            current_version_id=version,
            source="OWN",
            rights_status="CONFIRMED",
            rights_decided_by=owner,
            rights_decided_at=at,
            created_by=owner,
            **made,
        )
        out.add(
            "asset_versions",
            id=version,
            business_unit_id=unit,
            asset_id=asset,
            version_number=1,
            provenance="UPLOAD",
            upload_intent_id=uuid.uuid4(),
            sha256=_hash(version),
            size_bytes=50_000_000,
            mime_type="video/mp4",
            extension="mp4",
            scan_status="CLEAN",
            probe="{}",
            duration_seconds=Decimal("12.5"),
            storage_key=f"{unit}/{asset}/{version}/original.mp4",
            processed_at=at,
            **made,
        )
        out.add(
            "stock_items",
            id=item,
            business_unit_id=unit,
            asset_id=asset,
            asset_version_id=version,
            origin="UPLOAD",
            has_identifiable_people=False,
            has_identifiable_property=False,
            facts_updated_by=owner,
            facts_updated_at=at,
            status="ACTIVE",
            current_metadata_version_id=metadata,
            created_by=owner,
            **made,
        )
        out.add(
            "stock_metadata_versions",
            id=metadata,
            business_unit_id=unit,
            item_id=item,
            version_number=1,
            title=f"Uap kopi di pagi hari {number:03d}",
            description="Uap naik dari cangkir kopi hitam di meja kayu.",
            keywords=["kopi", "uap", "cangkir", "pagi", "kafe", "minuman", "panas"],
            categories=json.dumps({"adobe_stock": "Food"}),
            content_hash=_hash(metadata),
            created_by=owner,
            created_at=at,
        )
        if number > CLIPS - 10:  # the newest clips wait for a first submission
            continue
        status = "UNDER_REVIEW" if number > CLIPS - 40 else "REJECTED" if number % 15 == 0 else "ACCEPTED"
        submission = _submission(out, unit, owner, item, metadata, version, status, at)
        if status == "ACCEPTED":
            submissions.append((submission, f"A{number:08d}"))
    _royalties(out, unit, owner, today, rng, submissions)


def _submission(
    out: _Writer,
    unit: uuid.UUID,
    owner: uuid.UUID,
    item: uuid.UUID,
    metadata: uuid.UUID,
    version: uuid.UUID,
    status: str,
    at: datetime,
) -> uuid.UUID:
    submission = uuid.uuid4()
    out.add(
        "stock_submissions",
        id=submission,
        business_unit_id=unit,
        item_id=item,
        platform_key="adobe_stock",
        metadata_version_id=metadata,
        rule_set_version="adobe_stock.video.2026-01-01",
        checklist="{}",
        package_filename=f"kbt_{base64.b32encode(submission.bytes).decode().lower()[:12]}.mp4",
        file_sha256=_hash(version),
        payload_hash=_hash(submission),
        status=status,
        requested_by=owner,
        requested_at=at,
        approved_by=owner,
        approved_at=at,
        step_up_at=at,
        submitted_at=at,
        external_asset_id=f"E{submission.hex[:12]}" if status == "ACCEPTED" else None,
        rejection_code="TECHNICAL_QUALITY" if status == "REJECTED" else None,
        created_at=at,
        updated_at=at,
        **_keys(),
    )
    steps = ["READY_FOR_APPROVAL", "APPROVED_TO_SUBMIT", "SUBMITTED", status]
    for before, after in zip([None, *steps[:-1]], steps, strict=True):
        out.add(
            "stock_submission_transitions",
            business_unit_id=unit,
            submission_id=submission,
            from_status=before,
            to_status=after,
            actor_id=owner,
            created_at=at,
        )
    return submission


def _royalties(
    out: _Writer,
    unit: uuid.UUID,
    owner: uuid.UUID,
    today: date,
    rng: random.Random,
    submissions: list[tuple[uuid.UUID, str]],
) -> None:
    month = today.replace(day=1)
    for _ in range(ROYALTY_MONTHS):
        month = (month - timedelta(days=1)).replace(day=1)
        posted, report = _at(month + timedelta(days=35)), uuid.uuid4()
        posted = min(posted, _at(today))
        out.add(
            "royalty_imports",
            id=report,
            business_unit_id=unit,
            platform_key="adobe_stock",
            kind="MANUAL",
            status="POSTED",
            totals="{}",
            approval_hash=_hash(report),
            created_by=owner,
            requested_by=owner,
            requested_at=posted,
            approved_by=owner,
            approved_at=posted,
            step_up_at=posted,
            created_at=posted,
            updated_at=posted,
            **_keys(),
        )
        for row in range(1, ROYALTY_LINES + 1):
            submission, external = rng.choice(submissions)
            line = uuid.uuid4()
            gross = Decimal(rng.randint(20, 400)) / 100
            out.add(
                "royalty_lines",
                id=line,
                business_unit_id=unit,
                import_id=report,
                row_number=row,
                period_date=month + timedelta(days=rng.randint(0, 27)),
                external_asset_id=external,
                gross_amount=gross,
                net_amount=gross,
                currency="USD",
                units=1,
                parse_status="OK",
                line_hash=_hash(line),
                submission_id=submission,
                match_status="MATCHED",
            )


async def fill(
    db: asyncpg.Connection, units: Mapping[str, uuid.UUID], owner: uuid.UUID, today: date
) -> dict[str, int]:
    rng = random.Random(7)  # noqa: S311 - repeatable test data, not a secret
    out = _Writer()
    _clients(out, units["CLIENT_SERVICES"], owner, today, rng)
    _stock(out, units["STOCK_VIDEO"], owner, today, rng)
    await out.copy(db)
    await db.execute(
        "INSERT INTO app.stock_platforms "
        "(business_unit_id, platform_key, is_enabled, updated_by, updated_at) "
        "VALUES ($1, 'adobe_stock', true, $2, now()) ON CONFLICT (business_unit_id, platform_key) "
        "DO UPDATE SET is_enabled = true",
        units["STOCK_VIDEO"],
        owner,
    )
    return {
        "client_projects": PROJECTS,
        "client_quotes": PROJECTS + SENT_QUOTES,
        "stock_clips": CLIPS,
        "royalty_lines": ROYALTY_MONTHS * ROYALTY_LINES,
    }
