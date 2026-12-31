"""Calling off a goods receipt of the coffee shop (docs/phase-9/BUILD_RULINGS.md, ruling 33; ADR-021 addendum).

* ``kopi_receipt_voids``: which receipt, why and by whom, once for each receipt, added and never changed. The receipt
  itself stays as it was written: its business day may be closed and its month locked, so what it did is undone on the
  day it is called off.
* Its goods leave the stock as ``PENERIMAAN_BATAL`` from ``RECEIPT_VOID``, at the cost they came in for.

Revision ID: 0016_receipt_voids
Revises: 0015_finance
Create Date: 2026-12-31

Rollback plan: ``downgrade`` works while no receipt was called off, and refuses otherwise. In staging/production do not
downgrade; roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0016_receipt_voids"
down_revision: str | None = "0015_finance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
# As 0007 wrote them.
KINDS = (
    "'PENERIMAAN','PEMAKAIAN_PESANAN','PENJUALAN_STOK','PRODUKSI_PAKAI','PRODUKSI_HASIL','WASTE','PENYESUAIAN',"
    "'PEMBALIKAN'"
)
SOURCES = "'RECEIPT','ORDER','ORDER_CANCEL','PRODUCTION','WASTE','STOCK_COUNT'"
OUT = "'PEMAKAIAN_PESANAN','PENJUALAN_STOK','PRODUKSI_PAKAI','WASTE'"
PAIRS = (
    "('PENERIMAAN','RECEIPT'),('PEMAKAIAN_PESANAN','ORDER'),('PENJUALAN_STOK','ORDER'),('PEMBALIKAN','ORDER_CANCEL'),"
    "('PRODUKSI_PAKAI','PRODUCTION'),('PRODUKSI_HASIL','PRODUCTION'),('WASTE','WASTE'),('PENYESUAIAN','STOCK_COUNT')"
)


def _movements_know(*, kind: str = "", source: str = "", pair: str = "") -> None:
    """The lists of kinds and sources of a movement, with what is added to each."""
    op.execute(
        f"""
        ALTER TABLE app.kopi_stock_movements
            DROP CONSTRAINT kopi_stock_movements_kind_check,
            DROP CONSTRAINT kopi_stock_movements_source_type_check,
            DROP CONSTRAINT ck_kopi_stock_movements_sign,
            DROP CONSTRAINT ck_kopi_stock_movements_source,
            ADD CONSTRAINT kopi_stock_movements_kind_check CHECK (kind IN ({KINDS}{kind})),
            ADD CONSTRAINT kopi_stock_movements_source_type_check CHECK (source_type IN ({SOURCES}{source})),
            ADD CONSTRAINT ck_kopi_stock_movements_sign CHECK (
                (kind IN ('PENERIMAAN', 'PRODUKSI_HASIL', 'PEMBALIKAN') AND quantity > 0)
                OR (kind IN ({OUT}{kind}) AND quantity < 0)
                OR kind = 'PENYESUAIAN'
            ),
            ADD CONSTRAINT ck_kopi_stock_movements_source CHECK ((kind, source_type) IN ({PAIRS}{pair}))
        """
    )


def upgrade() -> None:
    runtime = f'"{context.config.attributes["runtime_role"]}"'  # a validated identifier (see env.py)
    _movements_know(
        kind=",'PENERIMAAN_BATAL'", source=",'RECEIPT_VOID'", pair=",('PENERIMAAN_BATAL','RECEIPT_VOID')"
    )
    op.execute(
        """
        CREATE TABLE app.kopi_receipt_voids (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            receipt_id uuid NOT NULL,
            business_date date NOT NULL,
            reason varchar(200) NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 1 AND 200),
            voided_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            voided_at timestamptz NOT NULL,
            step_up_at timestamptz NOT NULL,
            own_request boolean NOT NULL,
            CONSTRAINT uq_kopi_receipt_voids_receipt UNIQUE (receipt_id),
            CONSTRAINT fk_kopi_receipt_voids_receipt_same_unit FOREIGN KEY (receipt_id, business_unit_id)
                REFERENCES app.kopi_purchase_receipts (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_kopi_receipt_voids_day ON app.kopi_receipt_voids (business_unit_id, business_date)"
    )
    op.execute(
        "CREATE TRIGGER trg_kopi_receipt_voids_day_open BEFORE INSERT OR UPDATE ON app.kopi_receipt_voids "
        "FOR EACH ROW EXECUTE FUNCTION app.guard_kopi_day_open('business_date')"
    )
    op.execute(
        "CREATE TRIGGER trg_kopi_receipt_voids_guard BEFORE UPDATE OR DELETE ON app.kopi_receipt_voids "
        "FOR EACH ROW EXECUTE FUNCTION app.guard_kopi_append_only()"
    )
    op.execute("ALTER TABLE app.kopi_receipt_voids ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY kopi_receipt_voids_business_unit_isolation ON app.kopi_receipt_voids "
        f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON app.kopi_receipt_voids TO {runtime}")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.kopi_receipt_voids) THEN
                RAISE EXCEPTION 'a goods receipt was called off: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    op.execute("DROP TABLE app.kopi_receipt_voids")
    _movements_know()
