"""Request/response models of the KOPI BUKA TUTUP API (docs/phase-5/DESIGN.md section 11).

Request models forbid unknown fields and bound the raw size of every value; the text rules (codes, no control,
invisible or bidi characters, length limits) are applied by the Kopi services, which answer 400
``VALIDATION_FAILED`` with one field error per refused field. Money is a string of whole rupiah, a quantity
a decimal string in the item's base unit (at most 3 places) and a fee percentage a decimal string (at most 2
places): never a JSON number.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.api.v1.schemas import RequestModel

MONEY_PATTERN = r"^(0|[1-9][0-9]{0,10})$"
POSITIVE_MONEY_PATTERN = r"^[1-9][0-9]{0,10}$"
QUANTITY_PATTERN = r"^(0|[1-9][0-9]{0,10})(\.[0-9]{1,3})?$"
PERCENT_PATTERN = r"^(0|[1-9][0-9]?)(\.[0-9]{1,2})?$"
DELTA_PATTERN = r"^-?(0|[1-9][0-9]{0,10})(\.[0-9]{1,3})?$"

Money = Annotated[str, Field(pattern=MONEY_PATTERN, description='Whole rupiah as a string, e.g. "25000".')]
PositiveMoney = Annotated[
    str, Field(pattern=POSITIVE_MONEY_PATTERN, description='Whole rupiah above 0 as a string, e.g. "25000".')
]
Quantity = Annotated[
    str,
    Field(pattern=QUANTITY_PATTERN, description='Base units with at most 3 decimals, e.g. "150" or "0.5".'),
]
Percent = Annotated[
    str, Field(pattern=PERCENT_PATTERN, description='A percentage with at most 2 decimals, e.g. "20".')
]
Delta = Annotated[
    str,
    Field(
        pattern=DELTA_PATTERN, description='A signed change in base units, e.g. "-150" or "60.5"; never 0.'
    ),
]
StatusName = Literal["ACTIVE", "ARCHIVED"]
ItemKindName = Literal["BAHAN", "BAHAN_OLAHAN", "KEMASAN", "PRODUK_JADI"]
BaseUnitName = Literal["GRAM", "ML", "PCS"]
ProductKindName = Literal["RACIK", "STOK"]
ChannelKindName = Literal["LANGSUNG", "MARKETPLACE"]
PromoStatusName = Literal["ACTIVE", "ENDED"]
RecipePurposeName = Literal["PENJUALAN", "PRODUKSI"]
RecipeStatusName = Literal["DRAFT", "ACTIVE", "RETIRED"]
GroupRuleName = Literal["PILIH_SATU", "TAMBAHAN"]

_Code = Annotated[str, Field(max_length=64)]
_Line = Annotated[str, Field(max_length=1000)]
_Text = Annotated[str, Field(max_length=16_000)]
_Version = Annotated[int, Field(ge=1, strict=True)]


class VersionedCommand(RequestModel):
    expected_version: _Version


# ---------------------------------------------------------------------- settings
class SettingsUpdate(RequestModel):
    business_unit_id: uuid.UUID
    day_cutoff_hour: int = Field(
        ge=0, le=6, strict=True, description="The WIB hour a business day starts (0-6)."
    )


class SettingsOut(BaseModel):
    business_unit_id: uuid.UUID
    day_cutoff_hour: int
    business_date: date = Field(description="Today's business date in the unit.")


# ---------------------------------------------------------------------- items
class ItemCreate(RequestModel):
    business_unit_id: uuid.UUID
    code: _Code = Field(description="2-30 of A-Z, 0-9 and _, starting with a letter; PJ_ is reserved.")
    name: _Line = Field(description="1-120 characters, one line.")
    kind: Literal["BAHAN", "BAHAN_OLAHAN", "KEMASAN"]
    base_unit: BaseUnitName
    purchase_unit_name: _Line | None = Field(
        default=None, description="1-20 characters, with purchase_factor."
    )
    purchase_factor: Quantity | None = Field(default=None, description="Base units in one purchase unit.")
    min_stock: Quantity = "0"


class ItemUpdate(RequestModel):
    """Only the fields present change; code, kind and base unit never do."""

    expected_version: _Version
    name: _Line | None = None
    min_stock: Quantity | None = None
    purchase_unit_name: _Line | None = None
    purchase_factor: Quantity | None = None
    status: StatusName | None = None


class ItemOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: ItemKindName
    base_unit: BaseUnitName
    purchase_unit_name: str | None
    purchase_factor: str | None
    min_stock: str
    status: StatusName
    created_at: datetime
    updated_at: datetime
    version: int


class ItemListOut(BaseModel):
    items: list[ItemOut]


# ---------------------------------------------------------------------- products
class ProductCreate(RequestModel):
    business_unit_id: uuid.UUID
    code: _Code = Field(description="2-27 of A-Z, 0-9 and _, starting with a letter; PJ_ is reserved.")
    name: _Line = Field(description="1-120 characters, one line.")
    kind: ProductKindName
    position: int = Field(default=0, ge=0, le=10_000, strict=True)


class ProductUpdate(RequestModel):
    expected_version: _Version
    name: _Line | None = None
    position: int | None = Field(default=None, ge=0, le=10_000, strict=True)
    status: StatusName | None = None


class ProductOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: ProductKindName
    stock_item_id: uuid.UUID | None = Field(description="The finished-goods item of a STOK product.")
    position: int
    status: StatusName
    created_at: datetime
    updated_at: datetime
    version: int


class ProductListOut(BaseModel):
    items: list[ProductOut]


# ---------------------------------------------------------------------- suppliers
class SupplierCreate(RequestModel):
    business_unit_id: uuid.UUID
    name: _Line = Field(description="1-120 characters, one line.")
    note: _Text | None = Field(default=None, description="At most 500 characters on 10 lines.")


class SupplierUpdate(RequestModel):
    expected_version: _Version
    name: _Line | None = None
    note: _Text | None = None
    status: StatusName | None = None


class SupplierOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    name: str
    note: str | None
    status: StatusName
    created_at: datetime
    updated_at: datetime
    version: int


class SupplierListOut(BaseModel):
    items: list[SupplierOut]


class CustomerCreate(RequestModel):
    business_unit_id: uuid.UUID
    name: _Line = Field(description="1-120 characters, one line.")
    phone: _Line | None = Field(
        default=None, description="Optional: 6-30 digits, spaces, '+', '-', '(' and ')'."
    )


class CustomerUpdate(RequestModel):
    """Only the fields that are sent change; ``phone: null`` removes the number."""

    expected_version: _Version
    name: _Line | None = None
    phone: _Line | None = None


class CustomerOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    name: str
    phone: str | None = Field(description="Shown only with kopi.customers.read; null otherwise.")
    status: StatusName
    erased: bool = Field(description="The personal data was erased for good; nothing can change any more.")
    created_at: datetime
    updated_at: datetime
    version: int


class CustomerRowOut(CustomerOut):
    owed: str = Field(description="Handed over on a counter channel and not paid yet.")
    unpaid_orders: int


class CustomerListOut(BaseModel):
    items: list[CustomerRowOut]


# ---------------------------------------------------------------------- channels
class ChannelCreate(RequestModel):
    business_unit_id: uuid.UUID
    code: _Code = Field(description="2-30 of A-Z, 0-9 and _, starting with a letter.")
    name: _Line = Field(description="1-120 characters, one line.")
    kind: ChannelKindName


class ChannelUpdate(RequestModel):
    expected_version: _Version
    name: _Line | None = None
    status: StatusName | None = None


class ChannelOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: ChannelKindName
    status: StatusName
    fee_percent: str = Field(description='The platform fee of the newest version, e.g. "20.00".')
    fee_version: int
    created_at: datetime
    updated_at: datetime
    version: int


class ChannelListOut(BaseModel):
    items: list[ChannelOut]


class FeeCreate(RequestModel):
    fee_percent: Percent = Field(description="0-50; a LANGSUNG channel takes 0 only.")


class FeeOut(BaseModel):
    id: uuid.UUID
    channel_id: uuid.UUID
    version_number: int
    fee_percent: str
    created_at: datetime


class PromoCreate(RequestModel):
    promo_percent: int = Field(ge=1, le=90, strict=True)
    starts_on: date = Field(description="No earlier than the unit's business date.")
    ends_on: date = Field(description="At most 92 days after starts_on.")


class PromoOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    channel_id: uuid.UUID
    promo_percent: int
    starts_on: date
    ends_on: date
    status: PromoStatusName
    created_at: datetime
    ended_at: datetime | None


class PromoListOut(BaseModel):
    items: list[PromoOut]


# ---------------------------------------------------------------------- discount policy
class DiscountPolicyCreate(RequestModel):
    business_unit_id: uuid.UUID
    max_manual_percent: int = Field(ge=0, le=100, strict=True)


class DiscountPolicyOut(BaseModel):
    business_unit_id: uuid.UUID
    max_manual_percent: int
    version_number: int | None = Field(description="null: the default 10, never published.")
    created_at: datetime | None


# ---------------------------------------------------------------------- prices
class ChannelPriceIn(RequestModel):
    channel_id: uuid.UUID
    price: Money


class OptionAddOnIn(RequestModel):
    option_code: _Code
    add_on: Money


class PriceCreate(RequestModel):
    base_price: Money = Field(description="1-10000000 rupiah.")
    channel_prices: list[ChannelPriceIn] = Field(default_factory=list, max_length=20)
    option_add_ons: list[OptionAddOnIn] = Field(default_factory=list, max_length=96)


class ChannelPriceOut(BaseModel):
    channel_id: uuid.UUID
    price: str


class OptionAddOnOut(BaseModel):
    option_code: str
    add_on: str


class PriceOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    version_number: int
    base_price: str
    currency_code: Literal["IDR"]
    channel_prices: list[ChannelPriceOut]
    option_add_ons: list[OptionAddOnOut]
    created_at: datetime


class PriceListOut(BaseModel):
    items: list[PriceOut]


# ---------------------------------------------------------------------- recipes
class RecipeLineIn(RequestModel):
    item_id: uuid.UUID
    quantity: Quantity = Field(description="Per product (sale) or per batch (production); more than 0.")


class OptionDeltaIn(RequestModel):
    item_id: uuid.UUID
    delta: Delta


class OptionIn(RequestModel):
    code: _Code
    name: _Line
    is_default: bool = Field(default=False, strict=True)
    deltas: list[OptionDeltaIn] = Field(default_factory=list, max_length=30)


class OptionGroupIn(RequestModel):
    code: _Code
    name: _Line
    rule: GroupRuleName
    max_select: int = Field(ge=1, le=10, strict=True, description="1 for PILIH_SATU; 1-10 for TAMBAHAN.")
    options: list[OptionIn] = Field(default_factory=list, max_length=12)


class RecipeContentIn(RequestModel):
    """A recipe's whole content: a draft is saved and replaced as one."""

    waste_percent: Percent = Field(default="0", description="0-50; a production recipe takes 0 only.")
    standard_yield: Quantity | None = Field(
        default=None, description="What one batch makes; required for a production recipe, refused otherwise."
    )
    note: _Text | None = None
    lines: list[RecipeLineIn] = Field(max_length=30)
    groups: list[OptionGroupIn] = Field(
        default_factory=list, max_length=8, description="Option groups; a production recipe has none."
    )


class RecipeReplace(RecipeContentIn):
    expected_version: _Version


class RecipeLineOut(BaseModel):
    item_id: uuid.UUID
    item_code: str
    quantity: str
    position: int


class OptionDeltaOut(BaseModel):
    item_id: uuid.UUID
    item_code: str
    delta: str


class OptionOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    is_default: bool
    position: int
    deltas: list[OptionDeltaOut]


class OptionGroupOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    rule: GroupRuleName
    max_select: int
    position: int
    options: list[OptionOut]


class RecipeOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    purpose: RecipePurposeName
    product_id: uuid.UUID | None
    output_item_id: uuid.UUID | None
    version_number: int
    status: RecipeStatusName
    waste_percent: str
    standard_yield: str | None
    note: str | None
    lines: list[RecipeLineOut]
    groups: list[OptionGroupOut]
    created_at: datetime
    activated_at: datetime | None
    retired_at: datetime | None
    updated_at: datetime
    version: int


class RecipeListOut(BaseModel):
    items: list[RecipeOut]


class RecipeCostLineOut(BaseModel):
    item_id: uuid.UUID
    item_code: str
    quantity: str = Field(description="With the default options, before waste.")
    avg_cost: str = Field(description="The item's moving average now (6 decimals).")
    value: str = Field(description="Quantity with waste at the average (4 decimals).")


class OptionCostOut(BaseModel):
    code: str
    hpp_delta: str = Field(
        description="What choosing the option adds to (or takes from) the HPP, waste included."
    )


class RecipeCostOut(BaseModel):
    recipe_id: uuid.UUID
    base_hpp: str = Field(description="One product (or one batch) with the default options, computed now.")
    standard_unit_cost: str | None = Field(
        description="Production only: the batch cost over its standard yield."
    )
    lines: list[RecipeCostLineOut]
    options: list[OptionCostOut]


# ---------------------------------------------------------------------- stock
_Reason = Annotated[str, Field(min_length=1, max_length=1000)]
_Note = Annotated[str, Field(max_length=4000)]
PaymentSourceName = Literal["KAS_LACI", "TRANSFER", "LAINNYA"]
EnteredInName = Literal["BASE", "PURCHASE"]


class KopiStockRowOut(BaseModel):
    item_id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: ItemKindName
    base_unit: BaseUnitName
    on_hand: str = Field(description="Base units; below zero when more left than was recorded in.")
    min_stock: str
    below_min: bool
    negative: bool
    avg_cost: str | None = Field(
        description="Moving average per base unit (6 decimals); kopi.costs.read only."
    )
    value: str | None = Field(description="On hand at the average (4 decimals); kopi.costs.read only.")


class KopiStockListOut(BaseModel):
    items: list[KopiStockRowOut]


class KopiStockMovementOut(BaseModel):
    seq: int
    business_date: date
    kind: str
    quantity: str = Field(description="Signed: + in, - out.")
    on_hand_after: str
    source_type: str
    source_id: uuid.UUID
    recorded_by: uuid.UUID
    created_at: datetime
    unit_cost: str | None = Field(description="kopi.costs.read only.")
    value: str | None = Field(description="Signed like the quantity; kopi.costs.read only.")


class KopiStockCardOut(BaseModel):
    item_id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    base_unit: BaseUnitName
    start: date = Field(serialization_alias="from")
    end: date = Field(serialization_alias="to")
    movements: list[KopiStockMovementOut]
    next_after_seq: int | None = Field(description="Pass as after_seq for the next page; null on the last.")


class KopiReceiptLineIn(RequestModel):
    item_id: uuid.UUID
    quantity: Quantity = Field(description="In the item's base unit, or in its purchase unit with PURCHASE.")
    entered_in: EnteredInName
    total_cost: Money = Field(description="What the whole line cost, in whole rupiah.")


class KopiReceiptIn(RequestModel):
    business_unit_id: uuid.UUID
    supplier_id: uuid.UUID | None = None
    received_on: date = Field(description="From 30 days before the current business day up to that day.")
    payment_source: PaymentSourceName
    note: _Note | None = None
    lines: list[KopiReceiptLineIn] = Field(min_length=1, max_length=50)


class KopiReceiptPreviewLineOut(BaseModel):
    line_no: int
    item_id: uuid.UUID
    base_quantity: str
    unit_cost: str = Field(description="The line total over the base quantity (6 decimals).")
    avg_cost: str | None = Field(description="The item's moving average now; kopi.costs.read only.")
    cost_jump: bool = Field(
        description="The unit cost is more than 3 times, or less than a third of, the average."
    )


class KopiReceiptPreviewOut(BaseModel):
    total: str
    lines: list[KopiReceiptPreviewLineOut]


class KopiReceiptLineOut(BaseModel):
    line_no: int
    item_id: uuid.UUID
    item_code: str
    item_name: str
    entered_quantity: str
    entered_in: EnteredInName
    base_quantity: str
    total_cost: str
    unit_cost: str


class KopiReceiptVoidIn(RequestModel):
    reason: _Reason = Field(description="Why, in one line of at most 200 characters.")


class KopiReceiptVoidOut(BaseModel):
    voided_by: uuid.UUID
    voided_at: datetime
    business_date: date = Field(description="The business day its goods left the stock again.")
    reason: str
    own_request: bool


class KopiReceiptOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    supplier_id: uuid.UUID | None
    received_on: date
    business_date: date = Field(description="The business day the stock moved (the day it was recorded).")
    payment_source: PaymentSourceName
    total: str
    note: str | None
    recorded_by: uuid.UUID
    recorded_at: datetime
    lines: list[KopiReceiptLineOut]
    cash_movement_id: uuid.UUID | None = Field(description="The drawer's KAS_KELUAR for a KAS_LACI receipt.")
    voided: KopiReceiptVoidOut | None = Field(description="It was called off; null: it counts.")


class KopiReceiptListOut(BaseModel):
    receipts: list[KopiReceiptOut]
    truncated: bool


class WasteIn(RequestModel):
    item_id: uuid.UUID
    quantity: Quantity
    reason: _Reason = Field(description="Why, in one line of at most 200 characters.")


class WasteOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    item_id: uuid.UUID
    item_code: str
    item_name: str
    quantity: str
    reason: str
    value: str | None = Field(description="At the moving average (4 decimals); kopi.costs.read only.")
    business_date: date
    recorded_by: uuid.UUID
    recorded_at: datetime


class WasteListOut(BaseModel):
    entries: list[WasteOut]
    truncated: bool


# ---------------------------------------------------------------------- production and stock counts (Task 6)
BATCH_COUNT_PATTERN = r"^(0|[1-9][0-9]{0,2})(\.[0-9]{1,2})?$"
BatchCount = Annotated[
    str,
    Field(
        pattern=BATCH_COUNT_PATTERN,
        description='Batches with at most 2 decimals, e.g. "1" or "0.5"; at most 100.',
    ),
]
StockCountStatusName = Literal["PENDING", "APPROVED", "REJECTED"]


class KopiProductionBatchIn(RequestModel):
    recipe_id: uuid.UUID = Field(description="The output item's active production recipe.")
    batch_count: BatchCount
    actual_yield: Quantity = Field(description="What the batches made, in the output item's base unit.")
    note: _Note | None = None


class KopiProductionBatchOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    recipe_id: uuid.UUID
    recipe_version: int
    output_item_id: uuid.UUID
    output_item_code: str
    output_item_name: str
    batch_count: str
    standard_yield_total: str
    actual_yield: str
    consumed_value: str | None = Field(
        description="The lines at the moving average (4 decimals); costs only."
    )
    unit_cost: str | None = Field(description="Consumed value over actual yield (6 decimals); costs only.")
    business_date: date
    note: str | None
    recorded_by: uuid.UUID
    recorded_at: datetime


class KopiProductionBatchListOut(BaseModel):
    batches: list[KopiProductionBatchOut]
    truncated: bool


class KopiStockCountLineIn(RequestModel):
    item_id: uuid.UUID
    counted_quantity: Quantity = Field(description="What was counted, in the item's base unit; 0 is a count.")


class KopiStockCountIn(RequestModel):
    business_unit_id: uuid.UUID
    lines: list[KopiStockCountLineIn] = Field(min_length=1, max_length=200)
    note: _Note | None = None


class KopiStockCountRejectIn(RequestModel):
    reason: _Reason = Field(description="Why, in one line of at most 200 characters.")


class KopiStockCountLineOut(BaseModel):
    item_id: uuid.UUID
    item_code: str
    item_name: str
    base_unit: str
    counted_quantity: str
    system_quantity_at_count: str = Field(description="The balance when the count was submitted.")
    difference_at_count: str = Field(description="Counted minus the balance when the count was submitted.")
    difference_at_approval: str | None = Field(
        description="Counted minus the balance at the time of the count, worked out again at approval."
    )
    value_at_approval: str | None = Field(description="The adjustment at the moving average; costs only.")


class KopiStockCountOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    status: StockCountStatusName
    counted_at: datetime
    business_date: date
    note: str | None
    requested_by: uuid.UUID
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_business_date: date | None
    decision_reason: str | None
    own_request: bool
    version: int
    lines: list[KopiStockCountLineOut]


class KopiStockCountSummaryOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    status: StockCountStatusName
    counted_at: datetime
    business_date: date
    note: str | None
    requested_by: uuid.UUID
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_reason: str | None
    own_request: bool
    version: int
    line_count: int


class KopiStockCountListOut(BaseModel):
    counts: list[KopiStockCountSummaryOut]
    truncated: bool


# ---------------------------------------------------------------------- menu and orders
OrderStatusName = Literal["DRAFT", "MENUNGGU_DISKON", "DIKONFIRMASI", "SELESAI", "DIBATALKAN"]
DiscountKindName = Literal["NONE", "PERSEN", "RUPIAH"]
CancelStockName = Literal["BELUM_DIBUAT", "SUDAH_DIBUAT"]
DecisionName = Literal["APPROVED", "REJECTED"]
_Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class MenuOptionOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    is_default: bool
    add_on: str | None = Field(description="Whole rupiah; null when the price list names no add-on for it.")


class MenuGroupOut(BaseModel):
    code: str
    name: str
    rule: GroupRuleName
    max_select: int
    options: list[MenuOptionOut]


class MenuProductOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    kind: ProductKindName
    unit_price: str | None = Field(description="Whole rupiah on the channel now; null when unpriced.")
    sellable: bool
    on_hand: str | None = Field(description="STOK only: the finished goods on hand.")
    groups: list[MenuGroupOut]


class MenuOut(BaseModel):
    business_unit_id: uuid.UUID
    channel_id: uuid.UUID
    products: list[MenuProductOut]


class OrderLineIn(RequestModel):
    product_id: uuid.UUID
    quantity: int = Field(ge=1, le=999, strict=True)
    option_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=30, description="Every PILIH_SATU choice and any TAMBAHAN."
    )


class DiscountIn(RequestModel):
    kind: DiscountKindName = "NONE"
    value: Money = Field(default="0", description="Whole rupiah (RUPIAH) or a whole percentage (PERSEN).")


class OrderContentIn(RequestModel):
    channel_id: uuid.UUID
    customer_id: uuid.UUID | None = None
    lines: list[OrderLineIn] = Field(min_length=1, max_length=50)
    discount: DiscountIn = Field(default_factory=DiscountIn)
    note: _Text | None = Field(default=None, description="Optional: at most 500 characters and 10 lines.")


class OrderCreate(OrderContentIn):
    business_unit_id: uuid.UUID


class OrderUpdate(OrderContentIn):
    expected_version: _Version


class OrderConfirmIn(RequestModel):
    expected_total: Money = Field(description="The total the cashier showed the customer.")


class OrderFulfilIn(RequestModel):
    pay_later: bool = False
    customer_id: uuid.UUID | None = Field(default=None, description="The customer who pays later.")


class OrderCancelIn(RequestModel):
    reason: _Line = Field(description="1-200 characters, one line.")
    stock: CancelStockName | None = Field(
        default=None, description="Required for a confirmed order: whether it was made already."
    )


class DiscountDecisionIn(RequestModel):
    decision: DecisionName
    payload_hash: _Hash = Field(description="The order's payload_hash as the decider saw it.")
    reason: _Line | None = Field(default=None, description="Required for a rejection; 1-200 characters.")


class DiscountOut(BaseModel):
    kind: DiscountKindName
    value: str


class OrderOptionOut(BaseModel):
    option_id: uuid.UUID
    option_code: str | None
    option_name: str | None
    group_name: str | None
    add_on: str | None


class OrderLineOut(BaseModel):
    id: uuid.UUID | None
    line_no: int
    product_id: uuid.UUID
    product_code: str | None
    product_name: str | None
    product_kind: ProductKindName | None
    quantity: int
    options: list[OrderOptionOut]
    unit_price: str | None
    line_total: str | None
    line_promo: str | None
    line_discount: str | None
    line_net: str | None
    line_fee: str | None
    hpp_unit: str | None = Field(description="Shown only with kopi.costs.read.")
    hpp_total: str | None = Field(description="Shown only with kopi.costs.read.")


class OrderTotalsOut(BaseModel):
    subtotal: str
    promo_percent: int | None
    promo: str
    discount: str
    total: str
    fee_percent: str
    platform_fee: str
    hpp_total: str | None = Field(description="Shown only with kopi.costs.read.")


class StockWarningOut(BaseModel):
    item_id: uuid.UUID
    item_code: str
    item_name: str
    base_unit: BaseUnitName
    after: str = Field(description="The stock the item would have after this order.")


class DiscountDecisionOut(BaseModel):
    decision: DecisionName
    reason: str | None
    decided_by: uuid.UUID
    decided_at: datetime
    own_request: bool


class OrderOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str | None
    business_date: date
    status: OrderStatusName
    channel_id: uuid.UUID
    customer_id: uuid.UUID | None
    customer_name: str | None
    pay_later: bool
    discount: DiscountOut
    note: str | None
    is_preview: bool = Field(description="True for a draft: its prices are worked out again on every read.")
    pricing_error: str | None = Field(description="Why a draft cannot be priced now; null otherwise.")
    lines: list[OrderLineOut]
    totals: OrderTotalsOut | None
    needs_discount_approval: bool
    payload_hash: str | None = Field(description="A draft's content hash, bound by a discount decision.")
    stock_warnings: list[StockWarningOut]
    discount_decision: DiscountDecisionOut | None
    money: OrderMoneyOut
    payments: list[KopiPaymentOut]
    created_by: uuid.UUID
    created_at: datetime
    confirmed_by: uuid.UUID | None
    confirmed_at: datetime | None
    fulfilled_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    cancel_stock: CancelStockName | None
    updated_at: datetime
    version: int


class OrderSummaryOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str | None
    business_date: date
    status: OrderStatusName
    channel_id: uuid.UUID
    customer_id: uuid.UUID | None
    total: str | None = Field(description="Confirmed orders only.")
    payment_status: PaymentStatusName
    created_at: datetime
    version: int


class OrderListOut(BaseModel):
    items: list[OrderSummaryOut]


class CustomerOrderOut(BaseModel):
    id: uuid.UUID
    number: str | None
    business_date: date
    status: OrderStatusName
    channel_name: str
    total: str | None = Field(description="Confirmed orders only.")
    remaining: str | None = Field(description="Still to be paid; null for a marketplace's order.")
    payment_status: PaymentStatusName
    created_at: datetime


class CustomerDetailOut(CustomerRowOut):
    orders: list[CustomerOrderOut] = Field(description="The latest 50, newest first.")
    more_orders: bool


# ---------------------------------------------------------------------- payments and refunds (Task 10)
PaymentMethodName = Literal["TUNAI", "QRIS", "TRANSFER", "MARKETPLACE"]
PaymentStatusName = Literal["BELUM_BAYAR", "LUNAS", "REFUND_SEBAGIAN", "REFUND_PENUH"]
PaymentRecordStatusName = Literal["TERCATAT", "DIBALIK"]
RefundStatusName = Literal["REQUESTED", "APPROVED", "REJECTED", "COMPLETED", "CANCELLED"]


class OrderMoneyOut(BaseModel):
    received: str = Field(description="Sum of the order's payments that are not reversed.")
    refunded: str = Field(description="Sum of the order's refunds that were paid out.")
    remaining: str | None = Field(description="What is left to pay; confirmed and finished orders only.")
    refundable: str = Field(description="What a new refund may still take.")
    status: PaymentStatusName


class KopiPaymentIn(RequestModel):
    method: PaymentMethodName
    amount: PositiveMoney
    reference: str | None = Field(
        default=None, max_length=256, description="Required for QRIS and TRANSFER; at most 64 characters."
    )


class KopiPaymentReverseIn(RequestModel):
    reason: _Line


class KopiPaymentOut(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    business_date: date
    method: PaymentMethodName
    amount: str
    reference: str | None
    status: PaymentRecordStatusName
    recorded_by: uuid.UUID
    recorded_at: datetime
    reversed_by: uuid.UUID | None
    reversed_at: datetime | None
    reverse_reason: str | None


class KopiPaymentListOut(BaseModel):
    payments: list[KopiPaymentOut]


class KopiRefundIn(RequestModel):
    amount: PositiveMoney
    method: PaymentMethodName
    reason: _Line


class KopiRefundApproveIn(RequestModel):
    pass


class KopiRefundRejectIn(RequestModel):
    reason: _Line | None = None


class KopiRefundCompleteIn(RequestModel):
    reference: str | None = Field(
        default=None, max_length=256, description="The bank reference; required for a transfer refund."
    )


class KopiRefundCancelIn(RequestModel):
    reason: _Line


class KopiRefundOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    order_id: uuid.UUID
    order_number: str | None
    amount: str
    method: PaymentMethodName
    reason: str
    status: RefundStatusName
    requested_by: uuid.UUID
    requested_at: datetime
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_reason: str | None
    own_request: bool = Field(description="The global Owner decided a refund they asked for themselves.")
    completed_by: uuid.UUID | None
    completed_at: datetime | None
    completed_business_date: date | None
    reference: str | None
    cancelled_by: uuid.UUID | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    version: int


class KopiRefundListOut(BaseModel):
    refunds: list[KopiRefundOut]


# ---------------------------------------------------------------------- cash drawer and day close (Task 12)
CashKindName = Literal["MODAL_AWAL", "KAS_KELUAR", "SETORAN_OWNER", "PENGAMBILAN_OWNER"]
CashStatusName = Literal["TERCATAT", "DIBALIK"]


class KopiCashIn(RequestModel):
    business_unit_id: uuid.UUID
    kind: CashKindName = Field(
        description="MODAL_AWAL and KAS_KELUAR need kopi.cash.record; SETORAN_OWNER and PENGAMBILAN_OWNER "
        "need kopi.dayclose.manage."
    )
    amount: PositiveMoney
    reason: _Line = Field(description="Required; at most 200 characters on one line.")


class KopiCashReverseIn(RequestModel):
    reason: _Line


class KopiCashMovementOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    business_date: date
    kind: CashKindName
    amount: str
    reason: str
    status: CashStatusName
    source_type: Literal["RECEIPT"] | None = Field(
        description="RECEIPT: cash paid for a goods receipt, corrected with an Owner deposit, never reversed."
    )
    source_id: uuid.UUID | None
    recorded_by: uuid.UUID
    recorded_at: datetime
    reversed_by: uuid.UUID | None
    reversed_at: datetime | None
    reverse_reason: str | None
    version: int


class KopiDrawerOut(BaseModel):
    business_unit_id: uuid.UUID
    business_date: date
    movements: list[KopiCashMovementOut]
    truncated: bool


class KopiCountedIn(RequestModel):
    cash: Money = Field(description="The cash counted in the drawer.")
    qris: Money = Field(description="The QRIS total from the provider's report.")
    transfer: Money = Field(description="The transfer total from the bank statement.")


class KopiDayCloseIn(RequestModel):
    business_unit_id: uuid.UUID
    business_date: date = Field(description="Never after the unit's current business date.")
    counted: KopiCountedIn
    note: _Note | None = Field(
        default=None, description="Required when any method differs; at most 500 characters on 10 lines."
    )


class KopiAmountsOut(BaseModel):
    cash: str
    qris: str
    transfer: str


class KopiMaybeAmountsOut(BaseModel):
    cash: str | None
    qris: str | None
    transfer: str | None


class KopiDayClosePartsOut(BaseModel):
    modal_awal: str
    cash_payments: str
    cash_refunds: str
    cash_out: str
    owner_in: str
    owner_out: str
    qris_payments: str
    qris_refunds: str
    transfer_payments: str
    transfer_refunds: str


class KopiDayCloseOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    business_date: date
    expected: KopiAmountsOut = Field(description="Computed by the backend; cash may be negative.")
    counted: KopiAmountsOut
    difference: KopiAmountsOut = Field(description="Counted less expected: negative is short.")
    note: str | None
    closed_by: uuid.UUID
    closed_at: datetime
    closed_by_recorder: bool = Field(description="The closer also recorded a payment or cash entry that day.")


class KopiOrderRefOut(BaseModel):
    id: uuid.UUID
    number: str | None


class KopiUnpaidOrderOut(BaseModel):
    id: uuid.UUID
    number: str | None
    remaining: str


class KopiDayClosePreviewOut(BaseModel):
    business_unit_id: uuid.UUID
    business_date: date
    closed: bool
    close: KopiDayCloseOut | None
    expected: KopiAmountsOut
    parts: KopiDayClosePartsOut
    counted: KopiMaybeAmountsOut | None
    differences: KopiMaybeAmountsOut | None
    note_required: bool
    open_orders: list[KopiOrderRefOut] = Field(description="Confirmed orders of the day; the close waits.")
    unpaid_direct_orders: list[KopiUnpaidOrderOut] = Field(
        description="Finished counter orders neither paid nor pay-later; the close waits."
    )
    closer_recorded: bool
    unclosed_earlier_dates: list[date] = Field(description="At most 31, newest first.")


class KopiDayCloseListOut(BaseModel):
    closes: list[KopiDayCloseOut]


# ---------------------------------------------------------------------- marketplace payouts (Task 13)
class KopiPayoutIn(RequestModel):
    business_unit_id: uuid.UUID
    channel_id: uuid.UUID = Field(description="A marketplace channel of the unit.")
    period_start: date = Field(description="The first business date the payout covers.")
    period_end: date = Field(
        description="The last business date: at most 62 days after period_start, never after today."
    )
    amount: Money = Field(description="What the bank statement shows the channel paid.")
    bank_reference: _Line = Field(
        description="The bank statement reference; at most 64 characters, one line."
    )
    note: _Note | None = Field(default=None, description="At most 500 characters on 10 lines.")


class KopiPayoutOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    channel_id: uuid.UUID
    channel_code: str
    channel_name: str
    period_start: date
    period_end: date
    amount: str
    expected: str = Field(
        description="Totals of the channel's confirmed and finished orders of the period less their platform "
        "fee, less completed MARKETPLACE refunds of those orders; computed as of now."
    )
    difference: str = Field(description="amount - expected.")
    currency_code: str
    bank_reference: str
    note: str | None
    recorded_by: uuid.UUID
    recorded_at: datetime


class KopiPayoutListOut(BaseModel):
    items: list[KopiPayoutOut] = Field(description="The latest period first; at most 200.")


# ---------------------------------------------------------------------- reports (Task 13)
class ReportFiguresOut(BaseModel):
    gross: str = Field(description="Sum of line prices before promo and discount, whole rupiah.")
    promo: str
    discount: str
    net: str = Field(description="What the customers paid: gross less promo and discount.")
    platform_fee: str = Field(description="The fee snapshots of the orders.")
    hpp: str = Field(description="HPP snapshots, 4 decimal places.")
    gross_profit: str = Field(description="Net less platform fee less HPP, whole rupiah; not net profit.")


class ReportSummaryOut(ReportFiguresOut):
    order_count: int = Field(description="Confirmed and finished orders.")


class ReportProductOut(ReportFiguresOut):
    product_code: str
    product_name: str
    quantity: int


class ReportChannelOut(ReportFiguresOut):
    channel_code: str
    channel_name: str
    order_count: int


class ReportDayOut(ReportFiguresOut):
    business_date: date
    status: Literal["final", "provisional"]
    order_count: int


class ReportMethodOut(BaseModel):
    method: Literal["TUNAI", "QRIS", "TRANSFER", "MARKETPLACE"]
    expected: str
    counted: str | None = Field(
        description="What the day close counted; null before the close and for MARKETPLACE."
    )
    difference: str | None = Field(description="Counted less expected.")
    verified_by_payout: bool | None = Field(
        description="MARKETPLACE only: a recorded payout covers every payment of the date; null without any."
    )


class ReportCashOut(BaseModel):
    id: uuid.UUID
    kind: str
    amount: str
    reason: str
    status: str
    recorded_at: datetime


class ReportUnpaidOut(BaseModel):
    order_id: uuid.UUID
    number: str | None
    channel_code: str
    total: str
    received: str = Field(description="Payments recorded on or before the date.")
    pay_later: bool


class ReportRefundOut(BaseModel):
    order_id: uuid.UUID
    order_number: str | None
    method: str
    amount: str
    reason: str


class ReportWasteOut(BaseModel):
    source: Literal["WASTE", "ORDER_CANCEL"]
    item_code: str
    item_name: str
    base_unit: str
    quantity: str
    value: str


class ReportAdjustmentOut(BaseModel):
    item_code: str
    item_name: str
    base_unit: str
    quantity: str = Field(description="Signed: negative is stock found missing.")
    value: str


class ReportStockLevelOut(BaseModel):
    item_code: str
    item_name: str
    base_unit: str
    on_hand: str
    min_stock: str


class ReportCurrentStockOut(BaseModel):
    as_of: datetime = Field(
        description="When the report was read: this is the position now, not on the date."
    )
    low_stock: list[ReportStockLevelOut]
    negative_stock: list[ReportStockLevelOut]


class KopiDailyReportOut(BaseModel):
    business_unit_id: uuid.UUID
    business_date: date
    status: Literal["final", "provisional"] = Field(description="final once the business date is closed.")
    summary_text: str = Field(
        description="The day in a few sentences, written from this report. Holds names typed by people: "
        "show it as text."
    )
    summary: ReportSummaryOut
    by_product: list[ReportProductOut]
    by_channel: list[ReportChannelOut]
    payments_by_method: list[ReportMethodOut]
    cash_movements: list[ReportCashOut]
    unpaid_orders: list[ReportUnpaidOut]
    refunds_completed: list[ReportRefundOut]
    waste: list[ReportWasteOut]
    adjustments: list[ReportAdjustmentOut]
    current_stock: ReportCurrentStockOut
    truncated: list[
        Literal[
            "cash_movements", "unpaid_orders", "refunds_completed", "waste", "adjustments", "current_stock"
        ]
    ] = Field(
        description="The lists cut at 200 rows; their totals in summary and payments_by_method stay complete."
    )
    caveat: str


class ReportPayoutOut(BaseModel):
    channel_code: str
    channel_name: str
    period_start: date
    period_end: date
    expected: str
    amount: str
    difference: str


class KopiPeriodReportOut(BaseModel):
    business_unit_id: uuid.UUID
    start: date
    end: date
    summary: ReportSummaryOut
    by_day: list[ReportDayOut]
    by_product: list[ReportProductOut]
    payouts: list[ReportPayoutOut] = Field(description="Payouts whose period overlaps the report's.")
    caveat: str
