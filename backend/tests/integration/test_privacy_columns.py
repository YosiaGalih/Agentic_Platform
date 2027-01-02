"""Every column that can hold words about a customer or a client has a decision: does the copy show it, and is
it gone after an erasure (docs/phase-10/DESIGN.md section 4)? A migration that adds a column with words to a
table that hangs on a person fails here until somebody decided."""

from __future__ import annotations

from dataclasses import dataclass

import asyncpg
from app.domains.privacy import copy

# The tables that refer to a person, directly or through another table, with their columns that hold words.
WORDS = """
WITH RECURSIVE about AS (
    SELECT 'app.clients'::regclass AS t UNION SELECT 'app.kopi_customers'::regclass
    UNION
    SELECT c.conrelid::regclass FROM pg_constraint c JOIN about a ON c.confrelid = a.t WHERE c.contype = 'f'
)
SELECT substring(a.t::text FROM 5) || '.' || k.attname AS name
FROM about a JOIN pg_attribute k ON k.attrelid = a.t AND k.attnum > 0 AND NOT k.attisdropped
WHERE k.atttypid IN ('text'::regtype, 'jsonb'::regtype, 'text[]'::regtype, 'varchar[]'::regtype)
    OR (k.atttypid = 'varchar'::regtype AND k.atttypmod - 4 >= 20)
"""
# Written by the system: a key, a number of a document, or one word of a fixed list.
OURS = (
    "_key",
    "_code",
    ".code",
    ".number",
    "_kind",
    ".kind",
    "status",
    ".unit",
    ".refusal",
    ".revoke_reason",
)


@dataclass(frozen=True)
class Decision:
    in_copy: bool
    gone: bool


SHOWN_AND_GONE = Decision(in_copy=True, gone=True)
SHOWN_AND_KEPT = Decision(in_copy=True, gone=False)  # bookkeeping, or a title people typed (``places``)
NOT_SHOWN_BUT_GONE = Decision(in_copy=False, gone=True)
KEPT = Decision(in_copy=False, gone=False)

DECIDED = {
    "clients.display_name": SHOWN_AND_GONE,
    "clients.contact_name": SHOWN_AND_GONE,
    "clients.phone": SHOWN_AND_GONE,
    "clients.email": SHOWN_AND_GONE,
    "clients.billing_address": SHOWN_AND_GONE,
    "clients.note": SHOWN_AND_GONE,
    "kopi_customers.name": SHOWN_AND_GONE,
    "kopi_customers.phone": SHOWN_AND_GONE,
    "kopi_orders.note": SHOWN_AND_GONE,
    # A draft of the agent says nothing the other rows do not say.
    "client_agent_drafts.content": NOT_SHOWN_BUT_GONE,
    # Nobody can change these afterwards, so an erasure puts the code in their place.
    "client_projects.title": SHOWN_AND_GONE,
    "client_project_videos.title": NOT_SHOWN_BUT_GONE,
    # The bookkeeping of ten years: what was sold, paid, given back, and why.
    "kopi_orders.cancel_reason": SHOWN_AND_KEPT,
    "kopi_order_lines.product_name": SHOWN_AND_KEPT,
    "kopi_order_line_options.option_name": SHOWN_AND_KEPT,
    "kopi_payments.reference": SHOWN_AND_KEPT,
    "kopi_refunds.reason": SHOWN_AND_KEPT,
    "kopi_refunds.reference": SHOWN_AND_KEPT,
    "client_quote_versions.title": SHOWN_AND_KEPT,
    "client_quote_versions.scope": SHOWN_AND_KEPT,
    "client_quote_versions.exclusions": SHOWN_AND_KEPT,
    "client_quote_versions.client_note": SHOWN_AND_KEPT,
    "client_projects.cancel_reason": SHOWN_AND_KEPT,
    "client_invoices.void_reason": SHOWN_AND_KEPT,
    "client_payments.note": SHOWN_AND_KEPT,
    "client_payments.withholding_ref": SHOWN_AND_KEPT,
    "client_payments.bank_reference": SHOWN_AND_KEPT,
    "client_payments.reject_reason": SHOWN_AND_KEPT,
    "client_payments.reverse_reason": SHOWN_AND_KEPT,
    "client_refunds.reason": SHOWN_AND_KEPT,
    "client_refunds.bank_reference": SHOWN_AND_KEPT,
    # What our people wrote to each other about their own decisions, and names of things we sell or make.
    "kopi_order_line_options.group_name": KEPT,
    "kopi_discount_approvals.reason": KEPT,
    "kopi_order_transitions.reason": KEPT,
    "kopi_payments.reverse_reason": KEPT,
    "kopi_refund_transitions.reason": KEPT,
    "kopi_refunds.decision_reason": KEPT,
    "kopi_refunds.cancel_reason": KEPT,
    "client_quote_lines.item_name": KEPT,
    "client_quote_transitions.note": KEPT,
    "client_overrides.reason": KEPT,
    "client_payment_transitions.note": KEPT,
    "client_refund_transitions.note": KEPT,
    "client_refunds.reject_reason": KEPT,
    "client_refunds.cancel_reason": KEPT,
    # Kinds of steps, and what a link was made for.
    "client_project_milestones.title": KEPT,
    "delivery_links.label": KEPT,
}


async def test_every_column_with_words_about_a_person_has_a_decision(admin_db: asyncpg.Connection) -> None:
    found = {row["name"] for row in await admin_db.fetch(WORDS)}
    assert {name for name in found if not name.endswith(OURS)} == set(DECIDED)


def test_the_copy_reads_every_column_it_is_said_to_show() -> None:
    statements = str(copy._KOPI_LINES) + str(copy._CLIENT_LINES)
    own = {f"clients.{name}" for name, _ in copy._CLIENT_FIELDS} | {
        "kopi_customers.name",
        "kopi_customers.phone",
    }
    for name, decision in DECIDED.items():
        read = name in own or f".{name.split('.')[1]}" in statements
        assert read or not decision.in_copy, name
