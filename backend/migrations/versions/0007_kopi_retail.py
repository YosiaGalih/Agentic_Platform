"""Phase 5 KOPI BUKA TUTUP operations: settings, items with stock balances, products, suppliers, channels with
versioned fees and promos, the versioned discount policy, versioned prices, versioned recipes with option groups,
stock movements, goods received, waste, production batches, stock counts and cash drawer entries; customers,
orders with their lines, chosen options, transitions, discount decisions and daily order counters; payments,
refunds and their transitions; the drafts the orchestrator writes on a Kopi task (+RLS); and the
least-privilege grants of the API role and of the agent worker (docs/phase-5/DESIGN.md sections 8 and 10,
docs/phase-5/IMPLEMENTATION_PLAN.md).

Revision ID: 0007_kopi_retail
Revises: 0006_client_services
Create Date: 2026-12-23

Money is IDR only: ``numeric(14, 2)`` holding whole rupiah, with ``currency_code = 'IDR'``. Quantities are
``numeric(14, 3)`` in an item's base unit, unit costs ``numeric(18, 6)`` and movement values ``numeric(18, 4)``.
Stock movements, goods received, waste entries, production batches and every published version (fees, discount
policy, prices) are appended and never changed or deleted, by any role (superusers included); the balance of an
item is the running result of its movements. Recipe content changes only while the recipe is a draft.

An order's lines and chosen options change only while the order is a draft (``DRAFT`` or ``MENUNGGU_DISKON``). The
confirmation prices the lines and options first (their snapshot columns, written once) and then numbers and prices
the order in the same transaction; after that nothing it holds changes, and it moves only along its state machine.

A payment keeps its amount, method, order and business date and is reversed once (``TERCATAT`` to ``DIBALIK``);
a refund keeps its amount and method and moves only along its state machine, decided once. Neither is ever
deleted, by any role.

Rollback plan: ``downgrade`` drops every Phase 5 table and function; the privileges granted here go with the
tables. Local/test only: stock movements, payments and day closes are business records, so in staging/production
do not downgrade; roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0007_kopi_retail"
down_revision: str | None = "0006_client_services"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
SHA256 = "~ '^[0-9a-f]{64}$'"
IDEMPOTENCY_KEY = "~ '^[A-Za-z0-9._:-]{8,100}$'"
CODE = "~ '^[A-Z][A-Z0-9_]{1,29}$'"
PRODUCT_CODE = "~ '^[A-Z][A-Z0-9_]{1,26}$'"
IDR = "currency_code char(3) NOT NULL DEFAULT 'IDR' CHECK (currency_code = 'IDR')"
MAX_PRICE = "10000000"  # a selling price or an option's add-on (section 5.1)
MAX_LINE_COST = "1000000000"  # one received line
MAX_TOTAL = "100000000000"  # a receipt (50 lines) or a cash entry made from it
MAX_QUANTITY = "10000000"  # one received line, in base units

STATUSES = "'ACTIVE','ARCHIVED'"
ITEM_KINDS = "'BAHAN','BAHAN_OLAHAN','KEMASAN','PRODUK_JADI'"
BASE_UNITS = "'GRAM','ML','PCS'"
RECIPE_STATUSES = "'DRAFT','ACTIVE','RETIRED'"
MOVEMENT_KINDS = (
    "'PENERIMAAN','PEMAKAIAN_PESANAN','PENJUALAN_STOK','PRODUKSI_PAKAI','PRODUKSI_HASIL','WASTE','PENYESUAIAN',"
    "'PEMBALIKAN'"
)
SOURCE_TYPES = "'RECEIPT','ORDER','ORDER_CANCEL','PRODUCTION','WASTE','STOCK_COUNT'"
CASH_KINDS = "'MODAL_AWAL','KAS_KELUAR','SETORAN_OWNER','PENGAMBILAN_OWNER'"
PHONE = "~ '^[0-9+() -]{6,30}$'"  # the Phase 4 client phone rule
ORDER_NUMBER = "~ '^PSN/[0-9]{8}/[0-9]{4,6}$'"
OPTION_KEY = "~ '^([0-9a-f-]{36}(,[0-9a-f-]{36}){0,9})?$'"  # the line's option ids, sorted, comma-separated
MAX_UNIT_PRICE = "110000000"  # a price and ten add-ons (costing.price_order)
ORDER_STATUSES = "'DRAFT','MENUNGGU_DISKON','DIKONFIRMASI','SELESAI','DIBATALKAN'"
DRAFT_STATUSES = "'DRAFT','MENUNGGU_DISKON'"
ORDER_MOVES = (  # app/domains/kopi/order_status.py
    "('DRAFT','MENUNGGU_DISKON'),('MENUNGGU_DISKON','DRAFT'),('DRAFT','DIKONFIRMASI'),"
    "('MENUNGGU_DISKON','DIKONFIRMASI'),('DRAFT','DIBATALKAN'),('MENUNGGU_DISKON','DIBATALKAN'),"
    "('DIKONFIRMASI','SELESAI'),('DIKONFIRMASI','DIBATALKAN')"
)
ORDER_SNAPSHOT = (  # written once, by the confirmation
    "'number', 'subtotal', 'promo_id', 'promo_percent', 'promo_amount', 'discount_amount', 'total', "
    "'currency_code', 'fee_percent', 'platform_fee', 'hpp_total', 'confirm_idempotency_key', "
    "'confirm_fingerprint', 'confirmed_by', 'confirmed_at'"
)
LINE_SNAPSHOT = (
    "product_code",
    "product_name",
    "product_kind",
    "price_id",
    "unit_price",
    "line_total",
    "line_promo",
    "line_discount",
    "line_net",
    "line_fee",
    "recipe_id",
    "hpp_unit",
    "hpp_total",
)
OPTION_SNAPSHOT = ("option_code", "option_name", "group_name", "add_on")
PAYMENT_METHODS = "'TUNAI','QRIS','TRANSFER','MARKETPLACE'"
REFUND_STATUSES = "'REQUESTED','APPROVED','REJECTED','COMPLETED','CANCELLED'"
REFUND_MOVES = (  # app/domains/kopi/refund_status.py
    "('REQUESTED','APPROVED'),('REQUESTED','REJECTED'),('REQUESTED','CANCELLED'),"
    "('APPROVED','COMPLETED'),('APPROVED','CANCELLED')"
)


def _text(column: str, low: int, high: int) -> str:
    """Text the people of a unit write: never blank, bounded (the services clean and validate it first)."""
    return f"length(btrim({column})) BETWEEN {low} AND {high}"


def _optional(column: str, high: int) -> str:
    return f"{column} IS NULL OR {_text(column, 1, high)}"


def _money(column: str, *, positive: bool = False, maximum: str = MAX_TOTAL, null: bool = False) -> str:
    """A whole-rupiah amount column."""
    condition = (
        f"{column} {'>' if positive else '>='} 0 AND {column} <= {maximum} AND {column} = trunc({column})"
    )
    if null:
        return f"{column} numeric(14, 2) CHECK ({column} IS NULL OR ({condition}))"
    return f"{column} numeric(14, 2) NOT NULL CHECK ({condition})"


def _idempotency(recorder: str, table: str) -> str:
    return (
        f"idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),\n"
        f"            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),\n"
        f"            CONSTRAINT uq_{table}_idempotency UNIQUE ({recorder}, idempotency_key)"
    )


def _same_unit(table: str, column: str, target: str, name: str) -> str:
    return (
        f"CONSTRAINT fk_{table}_{name}_same_unit FOREIGN KEY ({column}, business_unit_id) "
        f"REFERENCES app.{target} (id, business_unit_id) ON DELETE RESTRICT"
    )


UNIT = "business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT"

UNIT_TABLES = (
    "kopi_settings",
    "kopi_items",
    "kopi_stock_balances",
    "kopi_products",
    "kopi_suppliers",
    "kopi_channels",
    "kopi_channel_fees",
    "kopi_channel_promos",
    "kopi_discount_policies",
    "kopi_product_prices",
    "kopi_product_channel_prices",
    "kopi_option_prices",
    "kopi_recipes",
    "kopi_recipe_lines",
    "kopi_option_groups",
    "kopi_options",
    "kopi_option_recipe_lines",
    "kopi_stock_movements",
    "kopi_purchase_receipts",
    "kopi_purchase_receipt_lines",
    "kopi_waste_entries",
    "kopi_production_batches",
    "kopi_stock_counts",
    "kopi_stock_count_lines",
    "kopi_cash_movements",
    "kopi_customers",
    "kopi_orders",
    "kopi_order_lines",
    "kopi_order_line_options",
    "kopi_order_transitions",
    "kopi_discount_approvals",
    "kopi_order_counters",
    "kopi_payments",
    "kopi_refunds",
    "kopi_refund_transitions",
    "kopi_day_closes",
    "kopi_marketplace_payouts",
    "kopi_agent_drafts",
)
# The records of a business day that its close freezes, and the column that dates each (section 5.6).
DAY_DATED = (
    ("kopi_orders", "business_date"),
    ("kopi_payments", "business_date"),
    ("kopi_cash_movements", "business_date"),
    ("kopi_stock_movements", "business_date"),
    ("kopi_purchase_receipts", "business_date"),
    ("kopi_waste_entries", "business_date"),
    ("kopi_production_batches", "business_date"),
    ("kopi_refunds", "completed_business_date"),
)

GUARD_FUNCTIONS = (
    "kopi_changed_columns(jsonb, jsonb)",
    "guard_kopi_append_only()",
    "guard_kopi_balance_change()",
    "guard_kopi_item_update()",
    "guard_kopi_product_update()",
    "guard_kopi_channel_update()",
    "guard_kopi_promo_update()",
    "guard_kopi_recipe_update()",
    "guard_kopi_recipe_content_change()",
    "guard_kopi_stock_count_update()",
    "guard_kopi_stock_count_line_change()",
    "guard_kopi_cash_update()",
    "guard_kopi_order_update()",
    "guard_kopi_order_line_change()",
    "guard_kopi_order_line_option_change()",
    "guard_kopi_order_counter_update()",
    "guard_kopi_payment_change()",
    "guard_kopi_refund_change()",
    "guard_kopi_day_open()",
    "kopi_day_is_closed(uuid, date)",
    "kopi_day_lock_key(uuid, date)",
)


def upgrade() -> None:
    attributes = context.config.attributes  # validated, distinct identifiers (see env.py)
    runtime, agent = attributes["runtime_role"], attributes["agent_worker_role"]
    _create_catalog_tables()
    _create_recipe_tables()
    _create_inventory_tables()
    _create_cash_tables()
    _create_order_tables()
    _create_money_tables()
    _create_agent_tables()
    _create_guards()

    for table in UNIT_TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} "
            f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
        )
    _create_insert_policies(runtime)
    for statement in _runtime_grants(runtime) + _agent_worker_grants(agent):
        op.execute(statement)


def _create_catalog_tables() -> None:
    # Unit settings (section 5.1): the hour (WIB) before which work still belongs to the previous business day.
    op.execute(
        """
        CREATE TABLE app.kopi_settings (
            business_unit_id uuid PRIMARY KEY REFERENCES app.business_units (id) ON DELETE RESTRICT,
            day_cutoff_hour smallint NOT NULL DEFAULT 4 CHECK (day_cutoff_hour BETWEEN 0 AND 6),
            updated_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1)
        )
        """
    )
    # Items (section 5.2): every stock is an item; a STOK product's finished goods are a system item PJ_<code>.
    op.execute(
        f"""
        CREATE TABLE app.kopi_items (
            id uuid PRIMARY KEY,
            {UNIT},
            code varchar(30) NOT NULL CHECK (code {CODE}),
            name varchar(120) NOT NULL CHECK ({_text("name", 1, 120)}),
            kind varchar(12) NOT NULL CHECK (kind IN ({ITEM_KINDS})),
            base_unit varchar(4) NOT NULL CHECK (base_unit IN ({BASE_UNITS})),
            purchase_unit_name varchar(20) CHECK ({_optional("purchase_unit_name", 20)}),
            purchase_factor numeric(14, 3) CHECK (purchase_factor IS NULL OR purchase_factor > 0),
            min_stock numeric(14, 3) NOT NULL DEFAULT 0 CHECK (min_stock >= 0),
            status varchar(10) NOT NULL CHECK (status IN ({STATUSES})),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_items_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_kopi_items_code UNIQUE (business_unit_id, code),
            CONSTRAINT ck_kopi_items_purchase_unit CHECK ((purchase_unit_name IS NULL) = (purchase_factor IS NULL)),
            CONSTRAINT ck_kopi_items_finished_goods CHECK (
                (kind = 'PRODUK_JADI') = (left(code, 3) = 'PJ_')
                AND (kind <> 'PRODUK_JADI' OR (base_unit = 'PCS' AND purchase_unit_name IS NULL))
            )
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_stock_balances (
            item_id uuid PRIMARY KEY,
            {UNIT},
            on_hand numeric(14, 3) NOT NULL DEFAULT 0,
            avg_cost numeric(18, 6) NOT NULL DEFAULT 0 CHECK (avg_cost >= 0),
            updated_at timestamptz NOT NULL,
            {_same_unit("kopi_stock_balances", "item_id", "kopi_items", "item")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_products (
            id uuid PRIMARY KEY,
            {UNIT},
            code varchar(27) NOT NULL CHECK (code {PRODUCT_CODE}),
            name varchar(120) NOT NULL CHECK ({_text("name", 1, 120)}),
            kind varchar(5) NOT NULL CHECK (kind IN ('RACIK', 'STOK')),
            stock_item_id uuid UNIQUE,
            position integer NOT NULL DEFAULT 0 CHECK (position BETWEEN 0 AND 10000),
            status varchar(10) NOT NULL CHECK (status IN ({STATUSES})),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_products_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_kopi_products_code UNIQUE (business_unit_id, code),
            CONSTRAINT ck_kopi_products_stock_item CHECK ((kind = 'STOK') = (stock_item_id IS NOT NULL)),
            {_same_unit("kopi_products", "stock_item_id", "kopi_items", "stock_item")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_suppliers (
            id uuid PRIMARY KEY,
            {UNIT},
            name varchar(120) NOT NULL CHECK ({_text("name", 1, 120)}),
            note varchar(500) CHECK ({_optional("note", 500)}),
            status varchar(10) NOT NULL CHECK (status IN ({STATUSES})),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_suppliers_id_business_unit UNIQUE (id, business_unit_id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_channels (
            id uuid PRIMARY KEY,
            {UNIT},
            code varchar(30) NOT NULL CHECK (code {CODE}),
            name varchar(120) NOT NULL CHECK ({_text("name", 1, 120)}),
            kind varchar(11) NOT NULL CHECK (kind IN ('LANGSUNG', 'MARKETPLACE')),
            status varchar(10) NOT NULL CHECK (status IN ({STATUSES})),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_channels_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_kopi_channels_code UNIQUE (business_unit_id, code)
        )
        """
    )
    # Versioned rows (sections 5.1 and 6): a new version is a new row; none changes afterwards.
    op.execute(
        f"""
        CREATE TABLE app.kopi_channel_fees (
            id uuid PRIMARY KEY,
            {UNIT},
            channel_id uuid NOT NULL,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 100000),
            fee_percent numeric(5, 2) NOT NULL CHECK (fee_percent BETWEEN 0 AND 50),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_kopi_channel_fees_version UNIQUE (channel_id, version_number),
            {_same_unit("kopi_channel_fees", "channel_id", "kopi_channels", "channel")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_channel_promos (
            id uuid PRIMARY KEY,
            {UNIT},
            channel_id uuid NOT NULL,
            promo_percent smallint NOT NULL CHECK (promo_percent BETWEEN 1 AND 90),
            starts_on date NOT NULL,
            ends_on date NOT NULL,
            status varchar(6) NOT NULL CHECK (status IN ('ACTIVE', 'ENDED')),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            step_up_at timestamptz NOT NULL,
            ended_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            ended_at timestamptz,
            end_step_up_at timestamptz,
            CONSTRAINT uq_kopi_channel_promos_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT ck_kopi_channel_promos_period CHECK (ends_on >= starts_on AND ends_on - starts_on <= 92),
            CONSTRAINT ck_kopi_channel_promos_ended CHECK (
                (status = 'ENDED') = (ended_at IS NOT NULL)
                AND (ended_at IS NULL) = (ended_by IS NULL)
                AND (ended_at IS NULL) = (end_step_up_at IS NULL)
            ),
            {_same_unit("kopi_channel_promos", "channel_id", "kopi_channels", "channel")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_channel_promos_channel ON app.kopi_channel_promos (channel_id, starts_on)"
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_discount_policies (
            id uuid PRIMARY KEY,
            {UNIT},
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 100000),
            max_manual_percent smallint NOT NULL CHECK (max_manual_percent BETWEEN 0 AND 100),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_kopi_discount_policies_version UNIQUE (business_unit_id, version_number)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_product_prices (
            id uuid PRIMARY KEY,
            {UNIT},
            product_id uuid NOT NULL,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 100000),
            {_money("base_price", positive=True, maximum=MAX_PRICE)},
            {IDR},
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_kopi_product_prices_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_kopi_product_prices_version UNIQUE (product_id, version_number),
            {_same_unit("kopi_product_prices", "product_id", "kopi_products", "product")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_product_channel_prices (
            id uuid PRIMARY KEY,
            {UNIT},
            price_id uuid NOT NULL,
            channel_id uuid NOT NULL,
            {_money("price", positive=True, maximum=MAX_PRICE)},
            CONSTRAINT uq_kopi_product_channel_prices_channel UNIQUE (price_id, channel_id),
            {_same_unit("kopi_product_channel_prices", "price_id", "kopi_product_prices", "price")},
            {_same_unit("kopi_product_channel_prices", "channel_id", "kopi_channels", "channel")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_option_prices (
            id uuid PRIMARY KEY,
            {UNIT},
            price_id uuid NOT NULL,
            option_code varchar(30) NOT NULL CHECK (option_code {CODE}),
            {_money("add_on", maximum=MAX_PRICE)},
            CONSTRAINT uq_kopi_option_prices_code UNIQUE (price_id, option_code),
            {_same_unit("kopi_option_prices", "price_id", "kopi_product_prices", "price")}
        )
        """
    )


def _create_recipe_tables() -> None:
    # Recipes (section 5.1): PENJUALAN for a RACIK product, PRODUKSI for a processed item or finished goods.
    op.execute(
        f"""
        CREATE TABLE app.kopi_recipes (
            id uuid PRIMARY KEY,
            {UNIT},
            purpose varchar(9) NOT NULL CHECK (purpose IN ('PENJUALAN', 'PRODUKSI')),
            product_id uuid,
            output_item_id uuid,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 100000),
            status varchar(8) NOT NULL CHECK (status IN ({RECIPE_STATUSES})),
            waste_percent numeric(5, 2) NOT NULL DEFAULT 0 CHECK (waste_percent BETWEEN 0 AND 50),
            standard_yield numeric(14, 3) CHECK (standard_yield IS NULL OR standard_yield > 0),
            note varchar(500) CHECK ({_optional("note", 500)}),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            activated_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            activated_at timestamptz,
            retired_at timestamptz,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_recipes_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_kopi_recipes_product_version UNIQUE (product_id, version_number),
            CONSTRAINT uq_kopi_recipes_output_version UNIQUE (output_item_id, version_number),
            CONSTRAINT ck_kopi_recipes_owner CHECK (
                (purpose = 'PENJUALAN') = (product_id IS NOT NULL) AND (product_id IS NULL) <> (output_item_id IS NULL)
            ),
            CONSTRAINT ck_kopi_recipes_production CHECK (
                (purpose = 'PRODUKSI') = (standard_yield IS NOT NULL) AND (purpose = 'PENJUALAN' OR waste_percent = 0)
            ),
            CONSTRAINT ck_kopi_recipes_activated CHECK (
                (status <> 'DRAFT') = (activated_at IS NOT NULL) AND (activated_at IS NULL) = (activated_by IS NULL)
            ),
            CONSTRAINT ck_kopi_recipes_retired CHECK ((status = 'RETIRED') = (retired_at IS NOT NULL)),
            {_same_unit("kopi_recipes", "product_id", "kopi_products", "product")},
            {_same_unit("kopi_recipes", "output_item_id", "kopi_items", "output_item")}
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_kopi_recipes_one_active_product ON app.kopi_recipes (product_id) "
        "WHERE status = 'ACTIVE' AND product_id IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_kopi_recipes_one_active_output ON app.kopi_recipes (output_item_id) "
        "WHERE status = 'ACTIVE' AND output_item_id IS NOT NULL"
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_recipe_lines (
            id uuid PRIMARY KEY,
            {UNIT},
            recipe_id uuid NOT NULL,
            item_id uuid NOT NULL,
            quantity numeric(14, 3) NOT NULL CHECK (quantity > 0),
            position smallint NOT NULL CHECK (position BETWEEN 1 AND 30),
            CONSTRAINT uq_kopi_recipe_lines_item UNIQUE (recipe_id, item_id),
            {_same_unit("kopi_recipe_lines", "recipe_id", "kopi_recipes", "recipe")},
            {_same_unit("kopi_recipe_lines", "item_id", "kopi_items", "item")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_option_groups (
            id uuid PRIMARY KEY,
            {UNIT},
            recipe_id uuid NOT NULL,
            code varchar(30) NOT NULL CHECK (code {CODE}),
            name varchar(120) NOT NULL CHECK ({_text("name", 1, 120)}),
            rule varchar(10) NOT NULL CHECK (rule IN ('PILIH_SATU', 'TAMBAHAN')),
            max_select smallint NOT NULL CHECK (max_select BETWEEN 1 AND 10),
            position smallint NOT NULL CHECK (position BETWEEN 1 AND 8),
            CONSTRAINT uq_kopi_option_groups_id_recipe UNIQUE (id, recipe_id),
            CONSTRAINT uq_kopi_option_groups_code UNIQUE (recipe_id, code),
            CONSTRAINT ck_kopi_option_groups_single CHECK (rule = 'TAMBAHAN' OR max_select = 1),
            {_same_unit("kopi_option_groups", "recipe_id", "kopi_recipes", "recipe")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_options (
            id uuid PRIMARY KEY,
            {UNIT},
            group_id uuid NOT NULL,
            recipe_id uuid NOT NULL,
            code varchar(30) NOT NULL CHECK (code {CODE}),
            name varchar(120) NOT NULL CHECK ({_text("name", 1, 120)}),
            is_default boolean NOT NULL DEFAULT false,
            position smallint NOT NULL CHECK (position BETWEEN 1 AND 12),
            CONSTRAINT uq_kopi_options_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_kopi_options_id_recipe UNIQUE (id, recipe_id),
            CONSTRAINT uq_kopi_options_code UNIQUE (recipe_id, code),
            CONSTRAINT fk_kopi_options_group_of_recipe FOREIGN KEY (group_id, recipe_id)
                REFERENCES app.kopi_option_groups (id, recipe_id) ON DELETE CASCADE,
            {_same_unit("kopi_options", "recipe_id", "kopi_recipes", "recipe")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_option_recipe_lines (
            id uuid PRIMARY KEY,
            {UNIT},
            option_id uuid NOT NULL,
            recipe_id uuid NOT NULL,
            item_id uuid NOT NULL,
            delta numeric(14, 3) NOT NULL CHECK (delta <> 0),
            CONSTRAINT uq_kopi_option_recipe_lines_item UNIQUE (option_id, item_id),
            CONSTRAINT fk_kopi_option_recipe_lines_option_of_recipe FOREIGN KEY (option_id, recipe_id)
                REFERENCES app.kopi_options (id, recipe_id) ON DELETE CASCADE,
            {_same_unit("kopi_option_recipe_lines", "recipe_id", "kopi_recipes", "recipe")},
            {_same_unit("kopi_option_recipe_lines", "item_id", "kopi_items", "item")}
        )
        """
    )


def _create_inventory_tables() -> None:
    # Stock movements (sections 5.2 and 6): the only source of a balance; signed, valued at the moving average.
    op.execute(
        f"""
        CREATE TABLE app.kopi_stock_movements (
            id uuid PRIMARY KEY,
            {UNIT},
            seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
            item_id uuid NOT NULL,
            business_date date NOT NULL,
            kind varchar(17) NOT NULL CHECK (kind IN ({MOVEMENT_KINDS})),
            quantity numeric(14, 3) NOT NULL CHECK (quantity <> 0),
            unit_cost numeric(18, 6) NOT NULL CHECK (unit_cost >= 0),
            value numeric(18, 4) NOT NULL,
            on_hand_after numeric(14, 3) NOT NULL,
            avg_after numeric(18, 6) NOT NULL CHECK (avg_after >= 0),
            source_type varchar(12) NOT NULL CHECK (source_type IN ({SOURCE_TYPES})),
            source_id uuid NOT NULL,
            recorded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT ck_kopi_stock_movements_sign CHECK (
                (kind IN ('PENERIMAAN', 'PRODUKSI_HASIL', 'PEMBALIKAN') AND quantity > 0)
                OR (kind IN ('PEMAKAIAN_PESANAN', 'PENJUALAN_STOK', 'PRODUKSI_PAKAI', 'WASTE') AND quantity < 0)
                OR kind = 'PENYESUAIAN'
            ),
            CONSTRAINT ck_kopi_stock_movements_value_sign CHECK (value = 0 OR sign(value) = sign(quantity)),
            CONSTRAINT ck_kopi_stock_movements_source CHECK (
                (kind, source_type) IN (
                    ('PENERIMAAN', 'RECEIPT'), ('PEMAKAIAN_PESANAN', 'ORDER'), ('PENJUALAN_STOK', 'ORDER'),
                    ('PEMBALIKAN', 'ORDER_CANCEL'), ('PRODUKSI_PAKAI', 'PRODUCTION'), ('PRODUKSI_HASIL', 'PRODUCTION'),
                    ('WASTE', 'WASTE'), ('PENYESUAIAN', 'STOCK_COUNT')
                )
            ),
            {_same_unit("kopi_stock_movements", "item_id", "kopi_items", "item")}
        )
        """
    )
    op.execute("CREATE INDEX ix_kopi_stock_movements_item ON app.kopi_stock_movements (item_id, seq)")
    op.execute(
        "CREATE INDEX ix_kopi_stock_movements_day ON app.kopi_stock_movements (business_unit_id, business_date)"
    )
    op.execute(
        "CREATE INDEX ix_kopi_stock_movements_source ON app.kopi_stock_movements (source_type, source_id)"
    )
    # Goods received (section 5.2): entered in base or purchase units, the line total is what was paid.
    op.execute(
        f"""
        CREATE TABLE app.kopi_purchase_receipts (
            id uuid PRIMARY KEY,
            {UNIT},
            supplier_id uuid,
            received_on date NOT NULL,
            business_date date NOT NULL,
            payment_source varchar(8) NOT NULL CHECK (payment_source IN ('KAS_LACI', 'TRANSFER', 'LAINNYA')),
            {_money("total")},
            {IDR},
            note varchar(500) CHECK ({_optional("note", 500)}),
            recorded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            recorded_at timestamptz NOT NULL,
            {_idempotency("recorded_by", "kopi_purchase_receipts")},
            CONSTRAINT uq_kopi_purchase_receipts_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT ck_kopi_purchase_receipts_dates CHECK (received_on <= business_date),
            {_same_unit("kopi_purchase_receipts", "supplier_id", "kopi_suppliers", "supplier")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_purchase_receipts_day ON app.kopi_purchase_receipts (business_unit_id, business_date)"
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_purchase_receipt_lines (
            id uuid PRIMARY KEY,
            {UNIT},
            receipt_id uuid NOT NULL,
            line_no smallint NOT NULL CHECK (line_no BETWEEN 1 AND 50),
            item_id uuid NOT NULL,
            entered_quantity numeric(14, 3) NOT NULL CHECK (entered_quantity > 0),
            entered_in varchar(8) NOT NULL CHECK (entered_in IN ('BASE', 'PURCHASE')),
            base_quantity numeric(14, 3) NOT NULL CHECK (base_quantity > 0 AND base_quantity <= {MAX_QUANTITY}),
            {_money("total_cost", maximum=MAX_LINE_COST)},
            unit_cost numeric(18, 6) NOT NULL CHECK (unit_cost >= 0),
            CONSTRAINT uq_kopi_purchase_receipt_lines_no UNIQUE (receipt_id, line_no),
            {_same_unit("kopi_purchase_receipt_lines", "receipt_id", "kopi_purchase_receipts", "receipt")},
            {_same_unit("kopi_purchase_receipt_lines", "item_id", "kopi_items", "item")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_waste_entries (
            id uuid PRIMARY KEY,
            {UNIT},
            item_id uuid NOT NULL,
            quantity numeric(14, 3) NOT NULL CHECK (quantity > 0 AND quantity <= {MAX_QUANTITY}),
            reason varchar(200) NOT NULL CHECK ({_text("reason", 1, 200)}),
            value numeric(18, 4) NOT NULL CHECK (value >= 0),
            business_date date NOT NULL,
            recorded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            recorded_at timestamptz NOT NULL,
            {_idempotency("recorded_by", "kopi_waste_entries")},
            {_same_unit("kopi_waste_entries", "item_id", "kopi_items", "item")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_waste_entries_day ON app.kopi_waste_entries (business_unit_id, business_date)"
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_production_batches (
            id uuid PRIMARY KEY,
            {UNIT},
            recipe_id uuid NOT NULL,
            output_item_id uuid NOT NULL,
            batch_count numeric(6, 2) NOT NULL CHECK (batch_count > 0 AND batch_count <= 100),
            standard_yield_total numeric(14, 3) NOT NULL CHECK (standard_yield_total > 0),
            actual_yield numeric(14, 3) NOT NULL CHECK (actual_yield > 0 AND actual_yield <= {MAX_QUANTITY}),
            consumed_value numeric(18, 4) NOT NULL CHECK (consumed_value >= 0),
            unit_cost numeric(18, 6) NOT NULL CHECK (unit_cost >= 0),
            business_date date NOT NULL,
            note varchar(500) CHECK ({_optional("note", 500)}),
            recorded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            recorded_at timestamptz NOT NULL,
            {_idempotency("recorded_by", "kopi_production_batches")},
            {_same_unit("kopi_production_batches", "recipe_id", "kopi_recipes", "recipe")},
            {_same_unit("kopi_production_batches", "output_item_id", "kopi_items", "output_item")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_production_batches_day ON app.kopi_production_batches (business_unit_id, business_date)"
    )
    # Stock counts (section 5.2): submitted by one person, approved (step-up) by another.
    op.execute(
        f"""
        CREATE TABLE app.kopi_stock_counts (
            id uuid PRIMARY KEY,
            {UNIT},
            status varchar(8) NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
            counted_at timestamptz NOT NULL,
            business_date date NOT NULL,
            note varchar(500) CHECK ({_optional("note", 500)}),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            decided_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            decided_at timestamptz,
            decision_business_date date,
            decision_reason varchar(200) CHECK ({_optional("decision_reason", 200)}),
            step_up_at timestamptz,
            own_request boolean NOT NULL DEFAULT false,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            {_idempotency("requested_by", "kopi_stock_counts")},
            CONSTRAINT uq_kopi_stock_counts_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT ck_kopi_stock_counts_decided CHECK (
                (status <> 'PENDING') = (decided_at IS NOT NULL)
                AND (decided_at IS NULL) = (decided_by IS NULL)
                AND (decided_at IS NULL) = (step_up_at IS NULL)
                AND (decided_at IS NULL) = (decision_business_date IS NULL)
                AND (status <> 'REJECTED' OR decision_reason IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_stock_counts_pending ON app.kopi_stock_counts (business_unit_id, counted_at) "
        "WHERE status = 'PENDING'"
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_stock_count_lines (
            id uuid PRIMARY KEY,
            {UNIT},
            count_id uuid NOT NULL,
            item_id uuid NOT NULL,
            counted_quantity numeric(14, 3) NOT NULL CHECK (counted_quantity >= 0),
            system_quantity_at_count numeric(14, 3) NOT NULL,
            difference_at_approval numeric(14, 3),
            value_at_approval numeric(18, 4),
            CONSTRAINT uq_kopi_stock_count_lines_item UNIQUE (count_id, item_id),
            CONSTRAINT ck_kopi_stock_count_lines_approval CHECK (
                (difference_at_approval IS NULL) = (value_at_approval IS NULL)
            ),
            {_same_unit("kopi_stock_count_lines", "count_id", "kopi_stock_counts", "count")},
            {_same_unit("kopi_stock_count_lines", "item_id", "kopi_items", "item")}
        )
        """
    )


def _create_cash_tables() -> None:
    # The cash drawer (section 5.6): manual entries carry their own idempotency key; the cash paid for goods
    # received from the drawer comes from its receipt (and its key).
    op.execute(
        f"""
        CREATE TABLE app.kopi_cash_movements (
            id uuid PRIMARY KEY,
            {UNIT},
            business_date date NOT NULL,
            kind varchar(17) NOT NULL CHECK (kind IN ({CASH_KINDS})),
            {_money("amount", positive=True)},
            {IDR},
            reason varchar(200) NOT NULL CHECK ({_text("reason", 1, 200)}),
            status varchar(8) NOT NULL CHECK (status IN ('TERCATAT', 'DIBALIK')),
            reversed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            reversed_at timestamptz,
            reverse_reason varchar(200) CHECK ({_optional("reverse_reason", 200)}),
            source_type varchar(7) CHECK (source_type IS NULL OR source_type = 'RECEIPT'),
            source_id uuid,
            recorded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            recorded_at timestamptz NOT NULL,
            idempotency_key varchar(100) CHECK (idempotency_key IS NULL OR idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) CHECK (request_fingerprint IS NULL OR request_fingerprint {SHA256}),
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_cash_movements_idempotency UNIQUE (recorded_by, idempotency_key),
            CONSTRAINT uq_kopi_cash_movements_source UNIQUE (source_type, source_id),
            CONSTRAINT ck_kopi_cash_movements_source CHECK (
                (source_type IS NULL) = (source_id IS NULL)
                AND (source_type IS NULL) = (idempotency_key IS NOT NULL)
                AND (idempotency_key IS NULL) = (request_fingerprint IS NULL)
                AND (source_type IS NULL OR kind = 'KAS_KELUAR')
            ),
            CONSTRAINT ck_kopi_cash_movements_reversed CHECK (
                (status = 'DIBALIK') = (reversed_at IS NOT NULL)
                AND (reversed_at IS NULL) = (reversed_by IS NULL)
                AND (reversed_at IS NULL) = (reverse_reason IS NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_cash_movements_day ON app.kopi_cash_movements (business_unit_id, business_date)"
    )


def _all_or_none(columns: Sequence[str]) -> str:
    """The snapshot columns are written together: all NULL, or none."""
    first = columns[0]
    return " AND ".join(f"({first} IS NULL) = ({column} IS NULL)" for column in columns[1:])


def _create_order_tables() -> None:
    # Customers (sections 5.3 and 7): the phone number is optional and shown only with kopi.customers.read.
    op.execute(
        f"""
        CREATE TABLE app.kopi_customers (
            id uuid PRIMARY KEY,
            {UNIT},
            name varchar(120) NOT NULL CHECK ({_text("name", 1, 120)}),
            phone varchar(30) CHECK (phone IS NULL OR phone {PHONE}),
            status varchar(10) NOT NULL CHECK (status IN ({STATUSES})),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            archived_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            archived_at timestamptz,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_customers_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT ck_kopi_customers_archived CHECK (
                (status = 'ARCHIVED') = (archived_at IS NOT NULL) AND (archived_at IS NULL) = (archived_by IS NULL)
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_kopi_customers_name ON app.kopi_customers (business_unit_id, name)")
    # Orders (section 5.3): numbered and priced at confirmation; the business date is the day the draft was made.
    confirmed = (
        "number",
        "confirmed_at",
        "confirmed_by",
        "subtotal",
        "promo_amount",
        "discount_amount",
        "total",
        "fee_percent",
        "platform_fee",
        "hpp_total",
        "confirm_idempotency_key",
        "confirm_fingerprint",
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_orders (
            id uuid PRIMARY KEY,
            {UNIT},
            number varchar(20) CHECK (number IS NULL OR number {ORDER_NUMBER}),
            business_date date NOT NULL,
            channel_id uuid NOT NULL,
            customer_id uuid,
            pay_later boolean NOT NULL DEFAULT false,
            status varchar(15) NOT NULL CHECK (status IN ({ORDER_STATUSES})),
            discount_kind varchar(6) NOT NULL DEFAULT 'NONE' CHECK (discount_kind IN ('NONE', 'PERSEN', 'RUPIAH')),
            discount_value numeric(14, 2),
            note varchar(500) CHECK ({_optional("note", 500)}),
            {_money("subtotal", null=True)},
            promo_id uuid,
            promo_percent smallint CHECK (promo_percent IS NULL OR promo_percent BETWEEN 1 AND 90),
            {_money("promo_amount", null=True)},
            {_money("discount_amount", null=True)},
            {_money("total", null=True)},
            {IDR},
            fee_percent numeric(5, 2) CHECK (fee_percent IS NULL OR fee_percent BETWEEN 0 AND 50),
            {_money("platform_fee", null=True)},
            hpp_total numeric(18, 4) CHECK (hpp_total IS NULL OR hpp_total >= 0),
            confirm_idempotency_key varchar(100)
                CHECK (confirm_idempotency_key IS NULL OR confirm_idempotency_key {IDEMPOTENCY_KEY}),
            confirm_fingerprint char(64) CHECK (confirm_fingerprint IS NULL OR confirm_fingerprint {SHA256}),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            confirmed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            confirmed_at timestamptz,
            fulfilled_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            fulfilled_at timestamptz,
            cancelled_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            cancelled_at timestamptz,
            cancel_reason varchar(200) CHECK ({_optional("cancel_reason", 200)}),
            cancel_stock varchar(12) CHECK (cancel_stock IS NULL OR cancel_stock IN ('BELUM_DIBUAT', 'SUDAH_DIBUAT')),
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_orders_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_kopi_orders_number UNIQUE (business_unit_id, number),
            CONSTRAINT ck_kopi_orders_discount CHECK (
                (discount_kind = 'NONE') = (discount_value IS NULL)
                AND (discount_kind <> 'PERSEN' OR (discount_value BETWEEN 1 AND 100 AND discount_value = trunc(discount_value)))
                AND (discount_kind <> 'RUPIAH' OR (
                    discount_value > 0 AND discount_value <= {MAX_TOTAL} AND discount_value = trunc(discount_value)
                ))
            ),
            CONSTRAINT ck_kopi_orders_confirmed CHECK (
                (confirmed_at IS NOT NULL) = (status IN ('DIKONFIRMASI', 'SELESAI') OR cancel_stock IS NOT NULL)
                AND {_all_or_none(confirmed)}
                AND (promo_id IS NULL) = (promo_percent IS NULL)
                AND (promo_id IS NULL OR confirmed_at IS NOT NULL)
                AND (promo_id IS NOT NULL OR promo_amount IS NULL OR promo_amount = 0)
                AND (discount_kind <> 'NONE' OR discount_amount IS NULL OR discount_amount = 0)
                AND (total IS NULL OR (total = subtotal - promo_amount - discount_amount AND platform_fee <= total))
            ),
            CONSTRAINT ck_kopi_orders_finished CHECK (
                (status = 'SELESAI') = (fulfilled_at IS NOT NULL)
                AND (fulfilled_at IS NULL) = (fulfilled_by IS NULL)
                AND (NOT pay_later OR (status = 'SELESAI' AND customer_id IS NOT NULL))
            ),
            CONSTRAINT ck_kopi_orders_cancelled CHECK (
                (status = 'DIBATALKAN') = (cancelled_at IS NOT NULL)
                AND (cancelled_at IS NULL) = (cancelled_by IS NULL)
                AND (cancelled_at IS NULL) = (cancel_reason IS NULL)
                AND (cancel_stock IS NULL OR status = 'DIBATALKAN')
            ),
            {_same_unit("kopi_orders", "channel_id", "kopi_channels", "channel")},
            {_same_unit("kopi_orders", "customer_id", "kopi_customers", "customer")},
            {_same_unit("kopi_orders", "promo_id", "kopi_channel_promos", "promo")}
        )
        """
    )
    op.execute("CREATE INDEX ix_kopi_orders_day ON app.kopi_orders (business_unit_id, business_date)")
    op.execute(
        "CREATE INDEX ix_kopi_orders_customer ON app.kopi_orders (customer_id) WHERE customer_id IS NOT NULL"
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_order_lines (
            id uuid PRIMARY KEY,
            {UNIT},
            order_id uuid NOT NULL,
            line_no smallint NOT NULL CHECK (line_no BETWEEN 1 AND 50),
            product_id uuid NOT NULL,
            quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 999),
            option_key varchar(369) NOT NULL DEFAULT '' CHECK (option_key {OPTION_KEY}),
            product_code varchar(27) CHECK (product_code IS NULL OR product_code {PRODUCT_CODE}),
            product_name varchar(120) CHECK ({_optional("product_name", 120)}),
            product_kind varchar(5) CHECK (product_kind IS NULL OR product_kind IN ('RACIK', 'STOK')),
            price_id uuid,
            {_money("unit_price", positive=True, maximum=MAX_UNIT_PRICE, null=True)},
            {_money("line_total", null=True)},
            {_money("line_promo", null=True)},
            {_money("line_discount", null=True)},
            {_money("line_net", null=True)},
            {_money("line_fee", null=True)},
            recipe_id uuid,
            hpp_unit numeric(18, 4) CHECK (hpp_unit IS NULL OR hpp_unit >= 0),
            hpp_total numeric(18, 4) CHECK (hpp_total IS NULL OR hpp_total >= 0),
            CONSTRAINT uq_kopi_order_lines_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_kopi_order_lines_number UNIQUE (order_id, line_no),
            CONSTRAINT uq_kopi_order_lines_content UNIQUE (order_id, product_id, option_key),
            CONSTRAINT ck_kopi_order_lines_priced CHECK (
                {_all_or_none([c for c in LINE_SNAPSHOT if c != "recipe_id"])}
                AND (product_kind IS NULL OR (recipe_id IS NULL) = (product_kind = 'STOK'))
                AND (recipe_id IS NULL OR product_kind IS NOT NULL)
                AND (unit_price IS NULL OR (
                    line_total = unit_price * quantity
                    AND line_net = line_total - line_promo - line_discount
                    AND line_fee <= line_net
                    AND hpp_total = hpp_unit * quantity
                ))
            ),
            {_same_unit("kopi_order_lines", "order_id", "kopi_orders", "order")},
            {_same_unit("kopi_order_lines", "product_id", "kopi_products", "product")},
            {_same_unit("kopi_order_lines", "price_id", "kopi_product_prices", "price")},
            {_same_unit("kopi_order_lines", "recipe_id", "kopi_recipes", "recipe")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_order_line_options (
            id uuid PRIMARY KEY,
            {UNIT},
            line_id uuid NOT NULL,
            option_id uuid NOT NULL,
            option_code varchar(30) CHECK (option_code IS NULL OR option_code {CODE}),
            option_name varchar(120) CHECK ({_optional("option_name", 120)}),
            group_name varchar(120) CHECK ({_optional("group_name", 120)}),
            {_money("add_on", maximum=MAX_PRICE, null=True)},
            CONSTRAINT uq_kopi_order_line_options_option UNIQUE (line_id, option_id),
            CONSTRAINT ck_kopi_order_line_options_priced CHECK ({_all_or_none(OPTION_SNAPSHOT)}),
            {_same_unit("kopi_order_line_options", "line_id", "kopi_order_lines", "line")},
            {_same_unit("kopi_order_line_options", "option_id", "kopi_options", "option")}
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_order_transitions (
            id uuid PRIMARY KEY,
            {UNIT},
            order_id uuid NOT NULL,
            from_status varchar(15) CHECK (from_status IS NULL OR from_status IN ({ORDER_STATUSES})),
            to_status varchar(15) NOT NULL CHECK (to_status IN ({ORDER_STATUSES})),
            actor_id uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            reason varchar(200) CHECK ({_optional("reason", 200)}),
            created_at timestamptz NOT NULL,
            CONSTRAINT ck_kopi_order_transitions_move CHECK (
                (from_status IS NULL AND to_status IN ({DRAFT_STATUSES}))
                OR (from_status IS NOT NULL AND (from_status, to_status) IN ({ORDER_MOVES}))
            ),
            {_same_unit("kopi_order_transitions", "order_id", "kopi_orders", "order")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_order_transitions_order ON app.kopi_order_transitions (order_id, created_at)"
    )
    # A discount above the policy is decided by another person with step-up, bound to the order's content.
    op.execute(
        f"""
        CREATE TABLE app.kopi_discount_approvals (
            id uuid PRIMARY KEY,
            {UNIT},
            order_id uuid NOT NULL,
            payload_hash char(64) NOT NULL CHECK (payload_hash {SHA256}),
            decision varchar(8) NOT NULL CHECK (decision IN ('APPROVED', 'REJECTED')),
            reason varchar(200) CHECK ({_optional("reason", 200)}),
            decided_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            decided_at timestamptz NOT NULL,
            step_up_at timestamptz NOT NULL,
            own_request boolean NOT NULL DEFAULT false,
            CONSTRAINT ck_kopi_discount_approvals_reason CHECK (decision <> 'REJECTED' OR reason IS NOT NULL),
            {_same_unit("kopi_discount_approvals", "order_id", "kopi_orders", "order")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_discount_approvals_order ON app.kopi_discount_approvals (order_id, decided_at)"
    )
    # One counter per unit and business date, moved by one upsert in the confirming transaction (no gaps).
    op.execute(
        f"""
        CREATE TABLE app.kopi_order_counters (
            {UNIT},
            business_date date NOT NULL,
            last_value integer NOT NULL CHECK (last_value BETWEEN 1 AND 999999),
            PRIMARY KEY (business_unit_id, business_date)
        )
        """
    )


def _create_money_tables() -> None:
    # Payments (section 5.4): split across methods, dated the business day they are recorded on; a mistake is
    # reversed, never edited. QRIS and transfers name the provider's or the bank's reference.
    op.execute(
        f"""
        CREATE TABLE app.kopi_payments (
            id uuid PRIMARY KEY,
            {UNIT},
            order_id uuid NOT NULL,
            business_date date NOT NULL,
            method varchar(11) NOT NULL CHECK (method IN ({PAYMENT_METHODS})),
            {_money("amount", positive=True)},
            {IDR},
            reference varchar(64) CHECK ({_optional("reference", 64)}),
            status varchar(8) NOT NULL CHECK (status IN ('TERCATAT', 'DIBALIK')),
            reversed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            reversed_at timestamptz,
            reverse_reason varchar(200) CHECK ({_optional("reverse_reason", 200)}),
            recorded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            recorded_at timestamptz NOT NULL,
            {_idempotency("recorded_by", "kopi_payments")},
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT ck_kopi_payments_reference CHECK (method NOT IN ('QRIS', 'TRANSFER') OR reference IS NOT NULL),
            CONSTRAINT ck_kopi_payments_reversed CHECK (
                (status = 'DIBALIK') = (reversed_at IS NOT NULL)
                AND (reversed_at IS NULL) = (reversed_by IS NULL)
                AND (reversed_at IS NULL) = (reverse_reason IS NULL)
            ),
            {_same_unit("kopi_payments", "order_id", "kopi_orders", "order")}
        )
        """
    )
    op.execute("CREATE INDEX ix_kopi_payments_order ON app.kopi_payments (order_id, recorded_at)")
    op.execute("CREATE INDEX ix_kopi_payments_day ON app.kopi_payments (business_unit_id, business_date)")
    # Refunds (section 5.5): approved by the Owner with step-up before the money leaves, then paid out by hand.
    op.execute(
        f"""
        CREATE TABLE app.kopi_refunds (
            id uuid PRIMARY KEY,
            {UNIT},
            order_id uuid NOT NULL,
            {_money("amount", positive=True)},
            {IDR},
            method varchar(11) NOT NULL CHECK (method IN ({PAYMENT_METHODS})),
            reason varchar(200) NOT NULL CHECK ({_text("reason", 1, 200)}),
            status varchar(9) NOT NULL CHECK (status IN ({REFUND_STATUSES})),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            requested_at timestamptz NOT NULL,
            decided_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            decided_at timestamptz,
            decision_reason varchar(200) CHECK ({_optional("decision_reason", 200)}),
            step_up_at timestamptz,
            own_request boolean NOT NULL DEFAULT false,
            completed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            completed_at timestamptz,
            completed_business_date date,
            reference varchar(64) CHECK ({_optional("reference", 64)}),
            cancelled_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            cancelled_at timestamptz,
            cancel_reason varchar(200) CHECK ({_optional("cancel_reason", 200)}),
            {_idempotency("requested_by", "kopi_refunds")},
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_kopi_refunds_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT ck_kopi_refunds_decided CHECK (
                (decided_at IS NULL) = (decided_by IS NULL)
                AND (decided_at IS NULL) = (step_up_at IS NULL)
                AND (status <> 'REQUESTED' OR decided_at IS NULL)
                AND (status NOT IN ('APPROVED', 'REJECTED', 'COMPLETED') OR decided_at IS NOT NULL)
                AND (status = 'REJECTED') = (decision_reason IS NOT NULL)
                AND (NOT own_request OR decided_at IS NOT NULL)
            ),
            CONSTRAINT ck_kopi_refunds_completed CHECK (
                (status = 'COMPLETED') = (completed_at IS NOT NULL)
                AND (completed_at IS NULL) = (completed_by IS NULL)
                AND (completed_at IS NULL) = (completed_business_date IS NULL)
                AND (reference IS NULL OR completed_at IS NOT NULL)
                AND (status <> 'COMPLETED' OR method <> 'TRANSFER' OR reference IS NOT NULL)
            ),
            CONSTRAINT ck_kopi_refunds_cancelled CHECK (
                (status = 'CANCELLED') = (cancelled_at IS NOT NULL)
                AND (cancelled_at IS NULL) = (cancelled_by IS NULL)
                AND (cancelled_at IS NULL) = (cancel_reason IS NULL)
            ),
            {_same_unit("kopi_refunds", "order_id", "kopi_orders", "order")}
        )
        """
    )
    op.execute("CREATE INDEX ix_kopi_refunds_order ON app.kopi_refunds (order_id, requested_at)")
    op.execute(
        "CREATE INDEX ix_kopi_refunds_status ON app.kopi_refunds (business_unit_id, status, requested_at)"
    )
    op.execute(
        "CREATE INDEX ix_kopi_refunds_day ON app.kopi_refunds (business_unit_id, completed_business_date) "
        "WHERE completed_business_date IS NOT NULL"
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_refund_transitions (
            id uuid PRIMARY KEY,
            {UNIT},
            refund_id uuid NOT NULL,
            from_status varchar(9) CHECK (from_status IS NULL OR from_status IN ({REFUND_STATUSES})),
            to_status varchar(9) NOT NULL CHECK (to_status IN ({REFUND_STATUSES})),
            actor_id uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            reason varchar(200) CHECK ({_optional("reason", 200)}),
            created_at timestamptz NOT NULL,
            CONSTRAINT ck_kopi_refund_transitions_move CHECK (
                (from_status IS NULL AND to_status = 'REQUESTED')
                OR (from_status IS NOT NULL AND (from_status, to_status) IN ({REFUND_MOVES}))
            ),
            {_same_unit("kopi_refund_transitions", "refund_id", "kopi_refunds", "refund")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_refund_transitions_refund ON app.kopi_refund_transitions (refund_id, created_at)"
    )
    # Day close (section 5.6): once per unit and business date, by Finance or the Owner with step-up. The drawer
    # may be expected to hold less than nothing (more paid out than taken); what is counted never is. A
    # difference on any method is explained by a note.
    expected = " AND ".join(
        f"expected_{m} = trunc(expected_{m}) AND abs(expected_{m}) <= {MAX_TOTAL}"
        for m in ("cash", "qris", "transfer")
    )
    op.execute(
        f"""
        CREATE TABLE app.kopi_day_closes (
            id uuid PRIMARY KEY,
            {UNIT},
            business_date date NOT NULL,
            expected_cash numeric(14, 2) NOT NULL,
            expected_qris numeric(14, 2) NOT NULL,
            expected_transfer numeric(14, 2) NOT NULL,
            {_money("counted_cash")},
            {_money("counted_qris")},
            {_money("counted_transfer")},
            {IDR},
            note varchar(500) CHECK ({_optional("note", 500)}),
            closed_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            closed_at timestamptz NOT NULL,
            step_up_at timestamptz NOT NULL,
            closed_by_recorder boolean NOT NULL,
            {_idempotency("closed_by", "kopi_day_closes")},
            CONSTRAINT uq_kopi_day_closes_day UNIQUE (business_unit_id, business_date),
            CONSTRAINT ck_kopi_day_closes_expected CHECK ({expected}),
            CONSTRAINT ck_kopi_day_closes_note CHECK (
                note IS NOT NULL
                OR (counted_cash = expected_cash AND counted_qris = expected_qris
                    AND counted_transfer = expected_transfer)
            )
        )
        """
    )
    # Marketplace payouts (section 5.7): what a marketplace channel paid for a period of business dates, at most
    # 62 days. Periods of one channel do not overlap; the service holds the channel's lock while it checks.
    op.execute(
        f"""
        CREATE TABLE app.kopi_marketplace_payouts (
            id uuid PRIMARY KEY,
            {UNIT},
            channel_id uuid NOT NULL,
            period_start date NOT NULL,
            period_end date NOT NULL,
            {_money("amount")},
            {IDR},
            bank_reference varchar(64) NOT NULL CHECK ({_text("bank_reference", 1, 64)}),
            note varchar(500) CHECK ({_optional("note", 500)}),
            recorded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            recorded_at timestamptz NOT NULL,
            {_idempotency("recorded_by", "kopi_marketplace_payouts")},
            {_same_unit("kopi_marketplace_payouts", "channel_id", "kopi_channels", "channel")},
            CONSTRAINT ck_kopi_marketplace_payouts_period CHECK (period_end - period_start BETWEEN 0 AND 61)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_marketplace_payouts_channel "
        "ON app.kopi_marketplace_payouts (channel_id, period_start)"
    )


def _create_agent_tables() -> None:
    # What the orchestrator drafts on a Kopi task (section 10): an HPP what-if to compute, or a daily summary
    # whose figures are placeholders. Content is the tool's validated arguments; the backend fills it for the
    # reader. Appended by the agent worker, never changed or deleted by any role.
    op.execute(
        """
        CREATE TABLE app.kopi_agent_drafts (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            kind varchar(13) NOT NULL CHECK (kind IN ('HPP_PREVIEW', 'DAILY_SUMMARY')),
            task_id uuid NOT NULL,
            created_by_run_id uuid NOT NULL,
            content jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object' AND length(content::text) <= 8192),
            business_date date NOT NULL,
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_kopi_agent_drafts_task_same_unit FOREIGN KEY (task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_kopi_agent_drafts_run_same_unit FOREIGN KEY (created_by_run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute("CREATE INDEX ix_kopi_agent_drafts_task ON app.kopi_agent_drafts (task_id, created_at DESC)")


def _guard(name: str, body: str, declare: str = "") -> None:
    op.execute(
        f"""
        CREATE FUNCTION app.{name}() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            superuser boolean := (SELECT rolsuper FROM pg_roles WHERE rolname = current_user);
            {declare}
        BEGIN
            {body}
        END;
        $$
        """
    )


def _refuse(message: str, *arguments: str) -> str:
    values = "".join(f", {argument}" for argument in arguments)
    return f"RAISE EXCEPTION '{message}'{values} USING ERRCODE = 'insufficient_privilege';"


def _create_guards() -> None:
    """The grants say who may change a table; these triggers hold which changes are legal. Movements, records
    and published versions are held for every role; superusers (operators) may still move a status."""
    op.execute(
        """
        CREATE FUNCTION app.kopi_changed_columns(old_row jsonb, new_row jsonb) RETURNS text[]
            LANGUAGE sql IMMUTABLE
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT coalesce(array_agg(n.key ORDER BY n.key), '{}'::text[])
            FROM jsonb_each(new_row) AS n(key, value)
            WHERE n.value IS DISTINCT FROM old_row -> n.key
        $$
        """
    )
    changed = "app.kopi_changed_columns(to_jsonb(OLD), to_jsonb(NEW))"

    _guard("guard_kopi_append_only", _refuse("% rows are appended, never changed", "TG_TABLE_NAME"))
    _create_day_guard()
    _guard(
        "guard_kopi_balance_change",
        f"""
            IF TG_OP = 'DELETE' OR {changed} && ARRAY['item_id', 'business_unit_id'] THEN
                {_refuse("a stock balance is never removed or moved")}
            END IF;
            RETURN NEW;
        """,
    )
    for name, table, fixed in (
        (
            "guard_kopi_item_update",
            "an item",
            "'id', 'business_unit_id', 'code', 'kind', 'base_unit', 'created_by'",
        ),
        (
            "guard_kopi_product_update",
            "a product",
            "'id', 'business_unit_id', 'code', 'kind', 'stock_item_id', 'created_by'",
        ),
        ("guard_kopi_channel_update", "a channel", "'id', 'business_unit_id', 'code', 'kind', 'created_by'"),
    ):
        _guard(
            name,
            f"""
                IF {changed} && ARRAY[{fixed}] THEN
                    {_refuse(f"{table} keeps its code and kind")}
                END IF;
                RETURN NEW;
            """,
        )
    _guard(
        "guard_kopi_promo_update",
        f"""
            IF {changed} && ARRAY['id', 'business_unit_id', 'channel_id', 'promo_percent', 'starts_on', 'ends_on',
                'created_by', 'created_at', 'step_up_at'] THEN
                {_refuse("a published promo keeps its terms")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status = 'ACTIVE' AND NEW.status = 'ENDED') THEN
                RETURN NEW;
            END IF;
            {_refuse("a promo ends once")}
        """,
    )
    _guard(
        "guard_kopi_recipe_update",
        f"""
            IF {changed} && ARRAY['id', 'business_unit_id', 'purpose', 'product_id', 'output_item_id',
                'version_number', 'created_by', 'created_at'] THEN
                {_refuse("a recipe keeps what it is for")}
            END IF;
            IF OLD.status <> 'DRAFT' AND {changed} && ARRAY['waste_percent', 'standard_yield', 'note'] THEN
                {_refuse("an activated recipe does not change")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status, NEW.status) IN (
                ('DRAFT', 'ACTIVE'), ('ACTIVE', 'RETIRED')
            ) THEN
                RETURN NEW;
            END IF;
            {_refuse("a recipe does not move from % to %", "OLD.status", "NEW.status")}
        """,
    )
    _guard(
        "guard_kopi_recipe_content_change",
        f"""
            IF TG_OP = 'DELETE' THEN
                recipe := OLD.recipe_id;
            ELSE
                recipe := NEW.recipe_id;
            END IF;
            IF (SELECT status FROM app.kopi_recipes WHERE id = recipe) IS DISTINCT FROM 'DRAFT'
                OR (TG_OP = 'UPDATE' AND NEW.recipe_id IS DISTINCT FROM OLD.recipe_id) THEN
                {_refuse("only the content of a draft recipe changes")}
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        """,
        declare="recipe uuid;",
    )
    _guard(
        "guard_kopi_stock_count_update",
        f"""
            IF {changed} && ARRAY['id', 'business_unit_id', 'counted_at', 'business_date', 'note', 'requested_by',
                'idempotency_key', 'request_fingerprint'] THEN
                {_refuse("a submitted stock count keeps its content")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status = 'PENDING' AND NEW.status IN ('APPROVED', 'REJECTED'))
            THEN
                RETURN NEW;
            END IF;
            {_refuse("a stock count is decided once")}
        """,
    )
    _guard(
        "guard_kopi_stock_count_line_change",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("a stock count line is never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF (SELECT status FROM app.kopi_stock_counts WHERE id = NEW.count_id) IS DISTINCT FROM 'PENDING'
                    OR NEW.difference_at_approval IS NOT NULL THEN
                    {_refuse("lines are added to a pending stock count only")}
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.difference_at_approval IS NULL
                AND {changed} <@ ARRAY['difference_at_approval', 'value_at_approval'] THEN
                RETURN NEW;
            END IF;
            {_refuse("a counted quantity never changes")}
        """,
    )
    _guard(
        "guard_kopi_cash_update",
        f"""
            IF {changed} && ARRAY['id', 'business_unit_id', 'business_date', 'kind', 'amount', 'currency_code',
                'reason', 'source_type', 'source_id', 'recorded_by', 'recorded_at', 'idempotency_key',
                'request_fingerprint'] THEN
                {_refuse("a cash entry keeps its amount")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status = 'TERCATAT' AND NEW.status = 'DIBALIK') THEN
                RETURN NEW;
            END IF;
            {_refuse("a cash entry is reversed once")}
        """,
    )

    _guard(
        "guard_kopi_order_update",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("an order is never removed")}
            END IF;
            moved := {changed};
            drafting := OLD.status IN ({DRAFT_STATUSES}) AND NEW.status IN ({DRAFT_STATUSES});
            finishing := OLD.status = 'DIKONFIRMASI' AND NEW.status = 'SELESAI';
            IF moved && ARRAY['id', 'business_unit_id', 'business_date', 'created_by', 'created_at'] THEN
                {_refuse("an order keeps its unit, its business day and who made it")}
            END IF;
            IF moved && ARRAY[{ORDER_SNAPSHOT}]
                AND NOT (OLD.status IN ({DRAFT_STATUSES}) AND NEW.status = 'DIKONFIRMASI') THEN
                {_refuse("an order is numbered and priced once, at its confirmation")}
            END IF;
            IF moved && ARRAY['channel_id', 'discount_kind', 'discount_value', 'note'] AND NOT drafting THEN
                {_refuse("only a draft order changes what it holds")}
            END IF;
            IF 'customer_id' = ANY (moved) AND NOT drafting AND NOT finishing THEN
                {_refuse("a confirmed order changes its customer only when it is finished")}
            END IF;
            IF 'pay_later' = ANY (moved) AND NOT finishing THEN
                {_refuse("an order is marked pay later only when it is finished")}
            END IF;
            IF moved && ARRAY['fulfilled_by', 'fulfilled_at'] AND (OLD.status = 'SELESAI' OR NEW.status <> 'SELESAI')
            THEN
                {_refuse("an order is finished once")}
            END IF;
            IF moved && ARRAY['cancelled_by', 'cancelled_at', 'cancel_reason', 'cancel_stock']
                AND (OLD.status = 'DIBATALKAN' OR NEW.status <> 'DIBATALKAN') THEN
                {_refuse("an order is cancelled once")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status, NEW.status) IN ({ORDER_MOVES}) THEN
                RETURN NEW;
            END IF;
            {_refuse("an order does not move from % to %", "OLD.status", "NEW.status")}
        """,
        declare="moved text[]; drafting boolean; finishing boolean;",
    )
    for name, parent, snapshot, first in (
        (
            "guard_kopi_order_line_change",
            "SELECT status FROM app.kopi_orders WHERE id = {row}.order_id",
            LINE_SNAPSHOT,
            "product_code",
        ),
        (
            "guard_kopi_order_line_option_change",
            "SELECT o.status FROM app.kopi_order_lines l JOIN app.kopi_orders o ON o.id = l.order_id "
            "WHERE l.id = {row}.line_id",
            OPTION_SNAPSHOT,
            "option_code",
        ),
    ):
        snapshot_columns = ", ".join(f"'{column}'" for column in snapshot)
        _guard(
            name,
            f"""
                IF TG_OP = 'DELETE' THEN
                    parent := ({parent.format(row="OLD")});
                ELSE
                    parent := ({parent.format(row="NEW")});
                END IF;
                IF parent IS NULL OR parent NOT IN ({DRAFT_STATUSES})
                    OR (TG_OP = 'UPDATE' AND {changed} && ARRAY['id', 'business_unit_id', 'order_id', 'line_id']) THEN
                    {_refuse("the lines of an order change only while it is a draft")}
                END IF;
                IF TG_OP = 'DELETE' THEN
                    RETURN OLD;
                END IF;
                IF TG_OP = 'INSERT' THEN
                    IF NEW.{first} IS NOT NULL THEN
                        {_refuse("a line is priced when its order is confirmed, not before")}
                    END IF;
                    RETURN NEW;
                END IF;
                IF OLD.{first} IS NULL AND {changed} <@ ARRAY[{snapshot_columns}] THEN
                    RETURN NEW;
                END IF;
                {_refuse("a line is priced once, at the confirmation of its order")}
            """,
            declare="parent text;",
        )
    _guard(
        "guard_kopi_order_counter_update",
        f"""
            IF TG_OP = 'UPDATE' AND NEW.last_value = OLD.last_value + 1
                AND (NEW.business_unit_id, NEW.business_date) = (OLD.business_unit_id, OLD.business_date) THEN
                RETURN NEW;
            END IF;
            {_refuse("an order number is never skipped or used twice")}
        """,
    )
    _guard(
        "guard_kopi_payment_change",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("a payment is never removed")}
            END IF;
            IF {changed} && ARRAY['id', 'business_unit_id', 'order_id', 'business_date', 'method', 'amount',
                'currency_code', 'reference', 'recorded_by', 'recorded_at', 'idempotency_key',
                'request_fingerprint'] THEN
                {_refuse("a payment keeps its amount, method, order and date")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status = 'TERCATAT' AND NEW.status = 'DIBALIK') THEN
                RETURN NEW;
            END IF;
            {_refuse("a payment is reversed once")}
        """,
    )
    _guard(
        "guard_kopi_refund_change",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("a refund is never removed")}
            END IF;
            IF {changed} && ARRAY['id', 'business_unit_id', 'order_id', 'amount', 'currency_code', 'method',
                'reason', 'requested_by', 'requested_at', 'idempotency_key', 'request_fingerprint'] THEN
                {_refuse("a refund keeps its amount, method and order")}
            END IF;
            IF OLD.decided_at IS NOT NULL AND {changed} && ARRAY['decided_by', 'decided_at', 'decision_reason',
                'step_up_at', 'own_request'] THEN
                {_refuse("a refund is decided once")}
            END IF;
            IF superuser OR (OLD.status, NEW.status) IN ({REFUND_MOVES})
                OR (NEW.status = OLD.status AND {changed} <@ ARRAY['updated_at', 'version']) THEN
                RETURN NEW;
            END IF;
            {_refuse("a refund moves only along its state machine")}
        """,
    )

    append_only = (
        "kopi_stock_movements",
        "kopi_channel_fees",
        "kopi_discount_policies",
        "kopi_product_prices",
        "kopi_product_channel_prices",
        "kopi_option_prices",
        "kopi_purchase_receipts",
        "kopi_purchase_receipt_lines",
        "kopi_waste_entries",
        "kopi_production_batches",
        "kopi_order_transitions",
        "kopi_discount_approvals",
        "kopi_refund_transitions",
        "kopi_day_closes",
        "kopi_marketplace_payouts",
        "kopi_agent_drafts",
    )
    triggers = [(table, "BEFORE UPDATE OR DELETE", "guard_kopi_append_only") for table in append_only] + [
        ("kopi_stock_balances", "BEFORE UPDATE OR DELETE", "guard_kopi_balance_change"),
        ("kopi_items", "BEFORE UPDATE", "guard_kopi_item_update"),
        ("kopi_products", "BEFORE UPDATE", "guard_kopi_product_update"),
        ("kopi_channels", "BEFORE UPDATE", "guard_kopi_channel_update"),
        ("kopi_channel_promos", "BEFORE UPDATE", "guard_kopi_promo_update"),
        ("kopi_recipes", "BEFORE UPDATE", "guard_kopi_recipe_update"),
        ("kopi_recipe_lines", "BEFORE INSERT OR UPDATE OR DELETE", "guard_kopi_recipe_content_change"),
        ("kopi_option_groups", "BEFORE INSERT OR UPDATE OR DELETE", "guard_kopi_recipe_content_change"),
        ("kopi_options", "BEFORE INSERT OR UPDATE OR DELETE", "guard_kopi_recipe_content_change"),
        ("kopi_option_recipe_lines", "BEFORE INSERT OR UPDATE OR DELETE", "guard_kopi_recipe_content_change"),
        ("kopi_stock_counts", "BEFORE UPDATE", "guard_kopi_stock_count_update"),
        ("kopi_stock_count_lines", "BEFORE INSERT OR UPDATE OR DELETE", "guard_kopi_stock_count_line_change"),
        ("kopi_cash_movements", "BEFORE UPDATE", "guard_kopi_cash_update"),
        ("kopi_orders", "BEFORE UPDATE OR DELETE", "guard_kopi_order_update"),
        ("kopi_order_lines", "BEFORE INSERT OR UPDATE OR DELETE", "guard_kopi_order_line_change"),
        (
            "kopi_order_line_options",
            "BEFORE INSERT OR UPDATE OR DELETE",
            "guard_kopi_order_line_option_change",
        ),
        ("kopi_order_counters", "BEFORE UPDATE OR DELETE", "guard_kopi_order_counter_update"),
        ("kopi_payments", "BEFORE UPDATE OR DELETE", "guard_kopi_payment_change"),
        ("kopi_refunds", "BEFORE UPDATE OR DELETE", "guard_kopi_refund_change"),
    ]
    for table, timing, function in triggers:
        op.execute(
            f"CREATE TRIGGER trg_{table}_guard {timing} ON app.{table} FOR EACH ROW EXECUTE FUNCTION app.{function}()"
        )
    for table, column in DAY_DATED:  # named to run before each table's own guard (triggers fire by name)
        op.execute(
            f"CREATE TRIGGER trg_{table}_day_open BEFORE INSERT OR UPDATE ON app.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION app.guard_kopi_day_open('{column}')"
        )


def _create_day_guard() -> None:
    """A closed business day takes no new or changed record of its date, for any role (section 5.6). Every
    writer takes the day's lock shared (the services first, in ``kopi/day_close.py``; this guard again, for any
    other writer); the close takes it alone, so it counts only committed work and nothing joins the day after
    it. A collision of two keys only makes one wait for the other."""
    op.execute(
        """
        CREATE FUNCTION app.kopi_day_lock_key(p_unit uuid, p_date date) RETURNS bigint
            LANGUAGE sql IMMUTABLE
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT hashtextextended('kopi_day:' || p_unit::text || ':' || (p_date - DATE '2000-01-01')::text, 0)
        $$
        """
    )
    # SECURITY DEFINER (owned by the schema owner): the answer does not depend on the caller's unit context.
    op.execute(
        """
        CREATE FUNCTION app.kopi_day_is_closed(p_unit uuid, p_date date) RETURNS boolean
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM app.kopi_day_closes WHERE business_unit_id = p_unit AND business_date = p_date
            )
        $$
        """
    )
    held = f"""
                PERFORM pg_advisory_xact_lock_shared(app.kopi_day_lock_key(NEW.business_unit_id, {{day}}));
                IF app.kopi_day_is_closed(NEW.business_unit_id, {{day}}) THEN
                    {_refuse("kopi business day % of the unit is closed", "{day}")}
                END IF;"""
    _guard(
        "guard_kopi_day_open",
        f"""
            IF TG_OP = 'UPDATE' THEN
                old_day := (to_jsonb(OLD) ->> TG_ARGV[0])::date;
            END IF;
            IF new_day IS NOT NULL THEN{held.format(day="new_day")}
            END IF;
            IF old_day IS NOT NULL AND old_day IS DISTINCT FROM new_day THEN{held.format(day="old_day")}
            END IF;
            RETURN NEW;
        """,
        declare="new_day date := (to_jsonb(NEW) ->> TG_ARGV[0])::date;\n            old_day date;",
    )


def _create_insert_policies(runtime: str) -> None:
    """Grants cannot say which values an INSERT writes: these restrictive policies (ANDed with the unit policy)
    hold the API to the rows its commands start with; decisions are later updates through their commands."""
    starts = {
        "kopi_recipes": "status = 'DRAFT' AND activated_at IS NULL",
        "kopi_channel_promos": "status = 'ACTIVE' AND ended_at IS NULL",
        "kopi_stock_counts": "status = 'PENDING' AND decided_at IS NULL",
        "kopi_cash_movements": "status = 'TERCATAT' AND reversed_at IS NULL",
        "kopi_stock_balances": "on_hand = 0 AND avg_cost = 0",
        "kopi_customers": "status = 'ACTIVE' AND archived_at IS NULL",
        "kopi_orders": f"status IN ({DRAFT_STATUSES}) AND confirmed_at IS NULL AND NOT pay_later",
        "kopi_order_counters": "last_value = 1",
        "kopi_payments": "status = 'TERCATAT' AND reversed_at IS NULL",
        "kopi_refunds": (
            "status = 'REQUESTED' AND decided_at IS NULL AND completed_at IS NULL AND cancelled_at IS NULL "
            "AND NOT own_request"
        ),
    }
    for table, condition in starts.items():
        op.execute(
            f'CREATE POLICY {table}_api_inserts_new ON app.{table} AS RESTRICTIVE FOR INSERT TO "{runtime}" '
            f"WITH CHECK ({condition})"
        )


def _runtime_grants(role: str) -> list[str]:
    """The API: what people do through it. Movements, records and published versions are insert-only; only the
    content of a draft recipe is deleted; nothing financial is deleted."""
    r = f'"{role}"'
    insert_only = (
        "kopi_channel_fees",
        "kopi_discount_policies",
        "kopi_product_prices",
        "kopi_product_channel_prices",
        "kopi_option_prices",
        "kopi_stock_movements",
        "kopi_purchase_receipts",
        "kopi_purchase_receipt_lines",
        "kopi_waste_entries",
        "kopi_production_batches",
        "kopi_order_transitions",
        "kopi_discount_approvals",
        "kopi_refund_transitions",
    )
    line_snapshot = ", ".join(LINE_SNAPSHOT)
    option_snapshot = ", ".join(OPTION_SNAPSHOT)
    return [
        *(f"GRANT SELECT, INSERT ON app.{table} TO {r}" for table in insert_only),
        f"GRANT SELECT, INSERT ON app.kopi_settings TO {r}",
        f"GRANT UPDATE (day_cutoff_hour, updated_by, updated_at, version) ON app.kopi_settings TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_items TO {r}",
        "GRANT UPDATE (name, purchase_unit_name, purchase_factor, min_stock, status, updated_at, version) "
        f"ON app.kopi_items TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_stock_balances TO {r}",
        f"GRANT UPDATE (on_hand, avg_cost, updated_at) ON app.kopi_stock_balances TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_products TO {r}",
        f"GRANT UPDATE (name, position, status, updated_at, version) ON app.kopi_products TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_suppliers TO {r}",
        f"GRANT UPDATE (name, note, status, updated_at, version) ON app.kopi_suppliers TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_channels TO {r}",
        f"GRANT UPDATE (name, status, updated_at, version) ON app.kopi_channels TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_channel_promos TO {r}",
        f"GRANT UPDATE (status, ended_by, ended_at, end_step_up_at) ON app.kopi_channel_promos TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_recipes TO {r}",
        "GRANT UPDATE (status, waste_percent, standard_yield, note, activated_by, activated_at, retired_at, "
        f"updated_at, version) ON app.kopi_recipes TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.kopi_recipe_lines TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.kopi_option_groups TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.kopi_options TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.kopi_option_recipe_lines TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_stock_counts TO {r}",
        "GRANT UPDATE (status, decided_by, decided_at, decision_business_date, decision_reason, step_up_at, "
        f"own_request, updated_at, version) ON app.kopi_stock_counts TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_stock_count_lines TO {r}",
        f"GRANT UPDATE (difference_at_approval, value_at_approval) ON app.kopi_stock_count_lines TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_cash_movements TO {r}",
        "GRANT UPDATE (status, reversed_by, reversed_at, reverse_reason, updated_at, version) "
        f"ON app.kopi_cash_movements TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_customers TO {r}",
        f"GRANT UPDATE (status, archived_by, archived_at, updated_at, version) ON app.kopi_customers TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_orders TO {r}",
        "GRANT UPDATE (number, channel_id, customer_id, pay_later, status, discount_kind, discount_value, note, "
        "subtotal, promo_id, promo_percent, promo_amount, discount_amount, total, fee_percent, platform_fee, "
        "hpp_total, confirm_idempotency_key, confirm_fingerprint, confirmed_by, confirmed_at, fulfilled_by, "
        "fulfilled_at, cancelled_by, cancelled_at, cancel_reason, cancel_stock, updated_at, version) "
        f"ON app.kopi_orders TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.kopi_order_lines TO {r}",
        f"GRANT UPDATE ({line_snapshot}) ON app.kopi_order_lines TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.kopi_order_line_options TO {r}",
        f"GRANT UPDATE ({option_snapshot}) ON app.kopi_order_line_options TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_order_counters TO {r}",
        f"GRANT UPDATE (last_value) ON app.kopi_order_counters TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_payments TO {r}",
        "GRANT UPDATE (status, reversed_by, reversed_at, reverse_reason, updated_at, version) "
        f"ON app.kopi_payments TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_day_closes TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_marketplace_payouts TO {r}",
        "REVOKE ALL ON FUNCTION app.kopi_day_is_closed(uuid, date) FROM PUBLIC",
        f"GRANT EXECUTE ON FUNCTION app.kopi_day_is_closed(uuid, date) TO {r}",
        f"GRANT SELECT, INSERT ON app.kopi_refunds TO {r}",
        "GRANT UPDATE (status, decided_by, decided_at, decision_reason, step_up_at, own_request, completed_by, "
        "completed_at, completed_business_date, reference, cancelled_by, cancelled_at, cancel_reason, "
        f"updated_at, version) ON app.kopi_refunds TO {r}",
        f"GRANT SELECT ON app.kopi_agent_drafts TO {r}",
    ]


def _agent_worker_grants(role: str) -> list[str]:
    """The agent worker's Kopi drafting tools (section 10): the codes, kinds and states a draft is re-checked
    against when the run executes (a product still sold, its options, an item still active), the cut-off hour
    for the business date, and inserting drafts of its run without reading them back. No name, cost, price,
    stock level, order, payment or customer."""
    r = f'"{role}"'
    return [
        f"GRANT SELECT (id, business_unit_id, code, kind, status) ON app.kopi_products TO {r}",
        f"GRANT SELECT (id, business_unit_id, code, status) ON app.kopi_items TO {r}",
        f"GRANT SELECT (id, business_unit_id, product_id, purpose, status) ON app.kopi_recipes TO {r}",
        f"GRANT SELECT (id, business_unit_id, recipe_id, code) ON app.kopi_options TO {r}",
        f"GRANT SELECT (business_unit_id, day_cutoff_hour) ON app.kopi_settings TO {r}",
        f"GRANT INSERT ON app.kopi_agent_drafts TO {r}",
    ]


def downgrade() -> None:
    op.execute(
        "DROP TABLE IF EXISTS " + ", ".join(f"app.{table}" for table in reversed(UNIT_TABLES)) + " CASCADE"
    )
    for function in GUARD_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS app.{function}")
