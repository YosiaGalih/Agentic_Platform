"""Version 1 of the public API, mounted at ``/api/v1``."""

from fastapi import APIRouter

from app.api.v1 import (
    agent_runs,
    agents,
    approvals,
    assets,
    audit,
    auth,
    client_drafts,
    client_files,
    client_invoices,
    client_payments,
    client_projects,
    client_quotes,
    client_refunds,
    client_reports,
    client_settings,
    client_task_links,
    clients,
    creative_projects,
    deliveries,
    kopi_catalog,
    kopi_inventory,
    kopi_recipes,
    me,
    notifications,
    office,
    sessions,
    stock_ideas,
    stock_items,
    stock_platforms,
    stock_reports,
    stock_royalties,
    stock_submissions,
    tasks,
    users,
)

api_router = APIRouter(prefix="/api/v1")
for module in (
    auth,
    me,
    office,
    tasks,
    sessions,
    users,
    audit,
    agents,
    agent_runs,
    approvals,
    notifications,
    assets,
    creative_projects,
    deliveries,
    stock_ideas,
    stock_items,
    stock_platforms,
    stock_submissions,
    stock_royalties,
    stock_reports,
    clients,
    client_quotes,
    client_projects,
    client_invoices,
    client_payments,
    client_refunds,
    client_reports,
    client_files,
    client_task_links,
    client_drafts,
    kopi_catalog,
    kopi_inventory,
    kopi_recipes,
):
    api_router.include_router(module.router)
api_router.include_router(client_payments.receipts_router)
api_router.include_router(client_settings.rate_cards)
api_router.include_router(client_settings.profiles)

__all__ = ["api_router"]
