"""Version 1 of the public API, mounted at ``/api/v1``."""

from fastapi import APIRouter

from app.api.v1 import (
    agent_runs,
    agents,
    approvals,
    assets,
    audit,
    auth,
    client_invoices,
    client_projects,
    client_quotes,
    client_settings,
    clients,
    creative_projects,
    deliveries,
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
):
    api_router.include_router(module.router)
api_router.include_router(client_settings.rate_cards)
api_router.include_router(client_settings.profiles)

__all__ = ["api_router"]
