"""What the search box asks, and what of it is compared with the words (docs/phase-9/DESIGN.md section 7).

Each module stays the owner of its own records: a source names the permission that opens the module, the unit
that uses it, and the few columns that hold a name or a number. Telephone numbers, addresses, notes and
amounts are in no source, so nobody finds a person by them. Nothing is copied: there is no index over the
units that could tell one of them about another. Documents are not here; their own search answers
(``service.py``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import ColumnElement, Select, func, null, select

from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.identity.policy import Permission
from app.domains.kopi.order_status import OrderStatus
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.units import STOCK_UNIT_CODE
from app.infrastructure.models import (
    Asset,
    Client,
    ClientInvoice,
    ClientProject,
    CreativeProject,
    KopiCustomer,
    KopiOrder,
    StockItem,
    StockMetadataVersion,
    Task,
)


class FoundKind(StrEnum):
    TASK = "TASK"
    ASSET = "ASSET"
    KOPI_ORDER = "KOPI_ORDER"
    KOPI_CUSTOMER = "KOPI_CUSTOMER"
    CLIENT = "CLIENT"
    CLIENT_PROJECT = "CLIENT_PROJECT"
    CLIENT_INVOICE = "CLIENT_INVOICE"
    CREATIVE_PROJECT = "CREATIVE_PROJECT"
    STOCK_ITEM = "STOCK_ITEM"
    DOCUMENT = "DOCUMENT"


Column = Any  # a mapped column or an expression over some


@dataclass(frozen=True)
class Source:
    kind: FoundKind
    permission: Permission  # the one its own list and page ask for
    unit: Column
    id: Column
    title: Column
    texts: tuple[Column, ...]  # what the words are looked for in
    newest: Column
    opens: Column | None = None  # the record whose page shows it, when it has none of its own
    number: Column | None = None
    also: Column | None = None  # one of ``texts`` that is neither title nor number: says why it was found
    day: Column | None = None
    archived: ColumnElement[bool] | None = None  # put away or called off
    home: str | None = None  # the only unit that keeps such records
    narrowed: Callable[[Select[Any]], Select[Any]] = lambda query: query

    def query(self) -> Select[Any]:
        nothing = null()
        return self.narrowed(
            select(
                self.id.label("id"),
                (self.id if self.opens is None else self.opens).label("opens"),
                self.unit.label("business_unit_id"),
                self.title.label("title"),
                (nothing if self.number is None else self.number).label("number"),
                (nothing if self.also is None else self.also).label("also"),
                (nothing if self.day is None else self.day).label("day"),
                (nothing if self.archived is None else self.archived).label("archived"),
            )
        )


_ITEM_TITLE = func.coalesce(StockMetadataVersion.title, Asset.title)

SOURCES: Final[tuple[Source, ...]] = (
    Source(
        kind=FoundKind.TASK,
        permission=Permission.TASKS_READ,
        unit=Task.business_unit_id,
        id=Task.id,
        title=Task.title,
        texts=(Task.title,),
        newest=Task.created_at,
    ),
    Source(
        kind=FoundKind.ASSET,
        permission=Permission.ASSETS_READ,
        unit=Asset.business_unit_id,
        id=Asset.id,
        title=Asset.title,
        also=func.array_to_string(Asset.tags, ", "),
        texts=(Asset.title, func.array_to_string(Asset.tags, " ")),
        newest=Asset.updated_at,
        narrowed=lambda query: query.where(Asset.archived_at.is_(None)),
    ),
    Source(
        kind=FoundKind.KOPI_ORDER,
        permission=Permission.KOPI_ORDERS_READ,
        home=KOPI_UNIT_CODE,
        unit=KopiOrder.business_unit_id,
        id=KopiOrder.id,
        title=func.coalesce(KopiCustomer.name, ""),
        number=KopiOrder.number,
        day=KopiOrder.business_date,
        texts=(KopiOrder.number, KopiCustomer.name),
        newest=KopiOrder.created_at,
        archived=KopiOrder.status == OrderStatus.DIBATALKAN.value,
        narrowed=lambda query: query.select_from(KopiOrder).outerjoin(
            KopiCustomer, KopiCustomer.id == KopiOrder.customer_id
        ),
    ),
    Source(
        kind=FoundKind.KOPI_CUSTOMER,
        permission=Permission.KOPI_ORDERS_READ,
        home=KOPI_UNIT_CODE,
        unit=KopiCustomer.business_unit_id,
        id=KopiCustomer.id,
        title=KopiCustomer.name,
        texts=(KopiCustomer.name,),
        newest=KopiCustomer.updated_at,
        archived=KopiCustomer.status == "ARCHIVED",
    ),
    Source(
        kind=FoundKind.CLIENT,
        permission=Permission.CLIENTS_READ,
        home=CLIENT_UNIT_CODE,
        unit=Client.business_unit_id,
        id=Client.id,
        title=Client.display_name,
        texts=(Client.display_name,),
        newest=Client.updated_at,
        archived=Client.status == "ARCHIVED",
    ),
    Source(
        kind=FoundKind.CLIENT_PROJECT,
        permission=Permission.CLIENTS_SUMMARY_READ,
        home=CLIENT_UNIT_CODE,
        unit=ClientProject.business_unit_id,
        id=ClientProject.id,
        title=ClientProject.title,
        number=ClientProject.code,
        also=Client.display_name,
        texts=(ClientProject.title, ClientProject.code, Client.display_name),
        newest=ClientProject.updated_at,
        archived=ClientProject.cancelled_at.is_not(None),
        narrowed=lambda query: query.select_from(ClientProject).join(
            Client, Client.id == ClientProject.client_id
        ),
    ),
    Source(
        kind=FoundKind.CLIENT_INVOICE,
        permission=Permission.CLIENTS_INVOICES_READ,
        home=CLIENT_UNIT_CODE,
        unit=ClientInvoice.business_unit_id,
        id=ClientInvoice.id,
        opens=ClientInvoice.client_project_id,
        title=ClientProject.title,
        number=ClientInvoice.number,
        day=ClientInvoice.issued_on,
        also=Client.display_name,
        texts=(ClientInvoice.number, ClientProject.title, Client.display_name),
        newest=ClientInvoice.issued_at,
        archived=ClientInvoice.state == "VOID",
        narrowed=lambda query: (
            query.select_from(ClientInvoice)
            .join(ClientProject, ClientProject.id == ClientInvoice.client_project_id)
            .join(Client, Client.id == ClientProject.client_id)
        ),
    ),
    Source(
        kind=FoundKind.CREATIVE_PROJECT,
        permission=Permission.CREATIVE_READ,
        unit=CreativeProject.business_unit_id,
        id=CreativeProject.id,
        title=CreativeProject.title,
        texts=(CreativeProject.title,),
        newest=CreativeProject.updated_at,
    ),
    Source(
        kind=FoundKind.STOCK_ITEM,
        permission=Permission.STOCK_READ,
        home=STOCK_UNIT_CODE,
        unit=StockItem.business_unit_id,
        id=StockItem.id,
        title=_ITEM_TITLE,
        also=Asset.title,
        texts=(StockMetadataVersion.title, Asset.title),
        newest=StockItem.updated_at,
        archived=StockItem.status == "ARCHIVED",
        narrowed=lambda query: (
            query.select_from(StockItem)
            .join(Asset, Asset.id == StockItem.asset_id)
            .outerjoin(StockMetadataVersion, StockMetadataVersion.id == StockItem.current_metadata_version_id)
        ),
    ),
)
