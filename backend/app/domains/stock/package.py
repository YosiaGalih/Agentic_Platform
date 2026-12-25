"""The package an operator uploads to a marketplace by hand (docs/phase-3/DESIGN.md sections 5.7, 6 and 7).

* The file is renamed to ``kbt_`` + the first 12 base32 characters of the item's id, lower case, + its own
  extension: 20 characters of ``[a-z0-9_.]`` that meet Adobe Stock (at most 30) and Shutterstock
  (``[A-Za-z0-9_]`` before the extension), and that carry nothing a person wrote.
* The metadata CSV is in the marketplace's own columns: UTF-8 without a BOM, every cell quoted, CRLF line
  ends, lists joined with ``,`` (the text rules refuse commas inside keywords and release names). The text
  rules also refuse a value that starts like a spreadsheet formula when it is saved; the writer checks every
  cell again and refuses to write one (a ``ValueError``: a bug, never a file a person opens). A CSV over
  1,000,000 bytes is refused (409 ``PACKAGE_CSV_TOO_LARGE``: choose fewer submissions).
* ``PackageService`` serves both to a person with ``stock.edit`` in the submission's unit. The file: an
  ``APPROVED_TO_SUBMIT`` or ``SUBMITTED`` submission (409 ``NOT_APPROVED``) whose clip the rights gate passes
  now (409 ``RIGHTS_BLOCKED``), as a 5-minute signed URL saved under the package name; it takes one unit of
  the hourly full-resolution quota (``MediaUrlService.issue``). The CSV: 1 to 500 ``APPROVED_TO_SUBMIT``
  submissions of one unit (409 ``MIXED_UNITS``) and of the asked marketplace (409 ``MIXED_PLATFORMS``),
  each passing the rights gate now, with the metadata version each one carries.
* Audit: ``stock.package.file_url_issued`` per file URL, ``stock.package.csv_exported`` per exported
  submission (one ``export_id`` per CSV); never the URL, a title or a keyword.
"""

from __future__ import annotations

import base64
import csv
import io
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from sqlalchemy import select

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound
from app.domains.assets.media_urls import MediaUrlService, UrlPurpose
from app.domains.assets.views import SignedUrl
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.platforms import enabled_platforms
from app.domains.stock.rights import RightsBlock, rights_blocks
from app.domains.stock.rules import RULE_SETS
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.submission_status import SubmissionStatus
from app.domains.stock.units import require_stock_permission, visible_stock_row
from app.infrastructure.models import Asset, AssetVersion, StockItem, StockMetadataVersion, StockSubmission

PACKAGE_EXTENSIONS = frozenset({"mp4", "mov"})
PACKAGE_CSV_MAX_BYTES = 1_000_000
PACKAGE_CSV_MAX_ROWS = 500
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def package_filename(item_id: uuid.UUID, extension: str) -> str:
    if extension not in PACKAGE_EXTENSIONS:
        raise ValueError("a stock package is an .mp4 or .mov file")
    return "kbt_" + base64.b32encode(item_id.bytes).decode("ascii")[:12].lower() + "." + extension


@dataclass(frozen=True)
class PackageRow:
    """One submission as its marketplace's CSV needs it: the package file name and the submitted metadata."""

    filename: str
    title: str
    description: str
    keywords: tuple[str, ...]
    categories: tuple[str, ...]
    releases: tuple[str, ...]


def _write(header: Sequence[str], lines: Sequence[Sequence[str]]) -> bytes:
    for line in lines:
        for cell in line:
            if cell.startswith(_FORMULA_PREFIXES):
                raise ValueError("a package CSV cell starts like a spreadsheet formula")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(lines)
    return buffer.getvalue().encode("utf-8")


def _joined(values: Sequence[str]) -> str:
    return ",".join(values)


def adobe_csv(rows: Sequence[PackageRow]) -> bytes:
    return _write(
        ("Filename", "Title", "Keywords", "Category", "Releases"),
        [
            (row.filename, row.title, _joined(row.keywords), _joined(row.categories), _joined(row.releases))
            for row in rows
        ],
    )


def shutterstock_csv(rows: Sequence[PackageRow]) -> bytes:
    return _write(
        ("Filename", "Description", "Keywords", "Categories", "Illustration", "Mature Content", "Editorial"),
        [
            (row.filename, row.description, _joined(row.keywords), _joined(row.categories), "no", "no", "no")
            for row in rows
        ],
    )


CSV_WRITERS: Mapping[PlatformKey, Callable[[Sequence[PackageRow]], bytes]] = MappingProxyType(
    {PlatformKey.ADOBE_STOCK: adobe_csv, PlatformKey.SHUTTERSTOCK: shutterstock_csv}
)


def package_csv(platform: PlatformKey, rows: Sequence[PackageRow]) -> bytes:
    data = CSV_WRITERS[platform](rows)
    if len(data) > PACKAGE_CSV_MAX_BYTES:
        raise Conflict(
            "The CSV would be larger than 1 MB: choose fewer submissions.", code="PACKAGE_CSV_TOO_LARGE"
        )
    return data


# ---------------------------------------------------------------------- service
RESOURCE_TYPE = "stock_submission"
FILE_STATUSES = frozenset({SubmissionStatus.APPROVED_TO_SUBMIT.value, SubmissionStatus.SUBMITTED.value})


@dataclass(frozen=True)
class PackageFile:
    signed: SignedUrl
    filename: str


@dataclass(frozen=True)
class PackageCsv:
    filename: str
    content: bytes


def _event(
    principal: Principal, submission: StockSubmission, action: str, metadata: dict[str, object]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(submission.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=submission.business_unit_id,
        metadata={"item_id": str(submission.item_id), "platform_key": submission.platform_key, **metadata},
    )


def _not_approved(field_errors: list[FieldError] | None = None) -> Conflict:
    return Conflict(
        "Only an approved submission has a package.", code="NOT_APPROVED", field_errors=field_errors or None
    )


def _platform_disabled() -> Conflict:
    # The Owner's off switch for the marketplace (DESIGN section 5.4) stops packages too.
    return Conflict("This marketplace is not enabled for the unit.", code="PLATFORM_DISABLED")


def _blocked(field_errors: list[FieldError]) -> Conflict:
    return Conflict(
        "The rights gate refuses this clip now.", code="RIGHTS_BLOCKED", field_errors=field_errors
    )


class PackageService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, media_urls: MediaUrlService) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._media_urls = media_urls

    async def file_url(self, uow: UnitOfWork, principal: Principal, submission_id: uuid.UUID) -> PackageFile:
        action = "stock.package.file_url"
        session = uow.session
        submission = await visible_stock_row(
            session,
            principal,
            StockSubmission,
            submission_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action=action,
        )
        await require_stock_permission(
            principal,
            submission,
            Permission.STOCK_EDIT,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        if submission.status not in FILE_STATUSES:
            raise _not_approved()
        if PlatformKey(submission.platform_key) not in await enabled_platforms(
            session, submission.business_unit_id
        ):
            raise _platform_disabled()
        item = await session.get(StockItem, submission.item_id)
        if item is None:  # pragma: no cover - the foreign key keeps the item
            raise NotFound()
        blocks = await rights_blocks(session, item)
        if blocks:
            raise _blocked([FieldError(field="rights", code=block.value) for block in blocks])
        asset = await session.get(Asset, item.asset_id)
        version = await session.get(AssetVersion, item.asset_version_id)
        if asset is None or version is None:  # pragma: no cover - foreign keys keep both
            raise NotFound()
        if version.sha256 != submission.file_sha256:  # pragma: no cover - versions are never rewritten
            raise Conflict("The file is not the one that was approved.", code="PAYLOAD_CHANGED")
        signed = await self._media_urls.issue(
            uow,
            principal,
            asset=asset,
            version=version,
            purpose=UrlPurpose.DOWNLOAD,
            filename=submission.package_filename,
        )
        uow.record(
            _event(
                principal,
                submission,
                "stock.package.file_url_issued",
                {"package_filename": submission.package_filename, "status": submission.status},
            )
        )
        return PackageFile(signed=signed, filename=submission.package_filename)

    async def csv(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        platform_key: PlatformKey,
        submission_ids: Sequence[uuid.UUID],
    ) -> PackageCsv:
        action = "stock.package.csv"
        session = uow.session
        ids = list(dict.fromkeys(submission_ids))
        if not 1 <= len(ids) <= PACKAGE_CSV_MAX_ROWS:  # pragma: no cover - the route's body bounds it
            raise ValueError("a package CSV has 1 to 500 submissions")
        await self._authorizer.units_for(principal, Permission.STOCK_EDIT, None, action=action)
        readable = await self._authorizer.units_for(principal, Permission.STOCK_READ, None, action=action)
        found = {
            row.id: row
            for row in (
                await session.execute(
                    select(StockSubmission).where(
                        StockSubmission.id.in_(ids), StockSubmission.business_unit_id.in_(readable)
                    )
                )
            ).scalars()
        }
        if len(found) != len(ids):
            raise NotFound()
        submissions = [found[submission_id] for submission_id in ids]
        for submission in submissions:
            await require_stock_permission(
                principal,
                submission,
                Permission.STOCK_EDIT,
                resource_type=RESOURCE_TYPE,
                authorizer=self._authorizer,
                action=action,
            )
        if len({submission.business_unit_id for submission in submissions}) > 1:
            raise Conflict("A package CSV holds submissions of one unit.", code="MIXED_UNITS")
        if any(submission.platform_key != platform_key.value for submission in submissions):
            raise Conflict("Every submission must be for the marketplace asked.", code="MIXED_PLATFORMS")
        waiting = [
            FieldError(field=f"submission_ids.{submission.id}", code=submission.status)
            for submission in submissions
            if submission.status != SubmissionStatus.APPROVED_TO_SUBMIT.value
        ]
        if waiting:
            raise _not_approved(waiting)
        if platform_key not in await enabled_platforms(session, submissions[0].business_unit_id):
            raise _platform_disabled()
        rows: list[PackageRow] = []
        refused: list[FieldError] = []
        listed = RULE_SETS[platform_key].categories is not None
        for submission in submissions:
            item = await session.get(StockItem, submission.item_id)
            meta = await session.get(StockMetadataVersion, submission.metadata_version_id)
            if item is None or meta is None:  # pragma: no cover - foreign keys keep both
                raise NotFound()
            blocks: list[RightsBlock] = await rights_blocks(session, item)
            refused += [FieldError(field=f"submission_ids.{submission.id}", code=b.value) for b in blocks]
            value = (meta.categories or {}).get(platform_key.value) if listed else None
            categories = () if value is None else (value,) if isinstance(value, str) else tuple(value)
            rows.append(
                PackageRow(
                    filename=submission.package_filename,
                    title=meta.title,
                    description=meta.description,
                    keywords=tuple(meta.keywords),
                    categories=categories,
                    releases=tuple(submission.release_names),
                )
            )
        if refused:
            raise _blocked(refused)
        content = package_csv(platform_key, rows)
        export_id = str(uuid.uuid4())
        for submission in submissions:
            uow.record(
                _event(
                    principal,
                    submission,
                    "stock.package.csv_exported",
                    {"export_id": export_id, "rows": len(rows)},
                )
            )
        filename = f"kbt_{platform_key.value}_{self._clock.now():%Y%m%d}.csv"
        return PackageCsv(filename=filename, content=content)
