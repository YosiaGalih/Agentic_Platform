"""The permission matrix (docs/phase-0/DESIGN.md section 7, docs/phase-1/DESIGN.md section 10) and its
effective-grant rules."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from app.domains.identity.policy import ROLES, Permission, RoleCode, ScopeType
from app.domains.identity.principal import Principal, RoleGrant, SessionInfo, effective_grants

P = Permission
OPERATOR = {
    P.OFFICE_OVERVIEW_READ,
    P.TASKS_READ,
    P.TASKS_CREATE,
    P.TASKS_UPDATE,
    P.AGENTS_READ,
    P.AGENT_RUNS_READ,
    P.AGENT_RUNS_CREATE,
    P.APPROVALS_READ,
    P.APPROVALS_DECIDE,
    P.KNOWLEDGE_READ,
    P.KNOWLEDGE_EDIT,
}
MARKETING_ALL = {P.MARKETING_READ, P.MARKETING_EDIT, P.MARKETING_COSTS_READ, P.MARKETING_COSTS_RECORD}
# Phase 9 (docs/phase-9/DESIGN.md section 8).
FINANCE_ALL = {P.FINANCE_READ, P.FINANCE_EXPENSES_RECORD, P.FINANCE_EXPENSES_APPROVE, P.FINANCE_PERIODS_CLOSE}
KNOWLEDGE_ALL = {P.KNOWLEDGE_READ, P.KNOWLEDGE_EDIT, P.KNOWLEDGE_APPROVE}
# Phase 10 (docs/phase-10/DESIGN.md section 9): one for the Owner alone, one for who keeps the system running.
READINESS_MATRIX_ALL = {P.PRIVACY_MANAGE, P.SYSTEM_HEALTH_READ}
OBSERVER = {P.AGENTS_READ, P.AGENT_RUNS_READ, P.APPROVALS_READ, P.AGENT_USAGE_READ}
# Phase 2 (docs/phase-2/DESIGN.md section 10).
MEDIA_PRODUCER = {
    P.ASSETS_READ,
    P.ASSETS_UPLOAD,
    P.ASSETS_ARCHIVE,
    P.ASSETS_DOWNLOAD_ORIGINAL,
    P.CREATIVE_READ,
    P.CREATIVE_EDIT,
}
MEDIA_VIEWER = {P.ASSETS_READ, P.CREATIVE_READ}
# Phase 3 (docs/phase-3/DESIGN.md section 9).
STOCK_ALL = {
    P.STOCK_READ,
    P.STOCK_EDIT,
    P.STOCK_APPROVE,
    P.STOCK_PLATFORMS_MANAGE,
    P.STOCK_ROYALTIES_READ,
    P.STOCK_ROYALTIES_IMPORT,
    P.STOCK_ROYALTIES_APPROVE,
    P.STOCK_VIDEOS_GENERATE,
    P.STOCK_VIDEOS_RAISE_LIMIT,
    P.SOCIAL_PUBLICATIONS_APPROVE,
}
STOCK_WORKER = {
    P.STOCK_READ,
    P.STOCK_EDIT,
    P.STOCK_ROYALTIES_READ,
    P.STOCK_ROYALTIES_IMPORT,
    P.STOCK_VIDEOS_GENERATE,
}
STOCK_FINANCE = {P.STOCK_ROYALTIES_READ, P.STOCK_ROYALTIES_APPROVE}
STOCK_VIEWER = {P.STOCK_READ, P.STOCK_ROYALTIES_READ}
# Phase 4 (docs/phase-4/DESIGN.md section 9).
CLIENTS_ALL = {
    P.CLIENTS_SUMMARY_READ,
    P.CLIENTS_READ,
    P.CLIENTS_EDIT,
    P.CLIENTS_QUOTES_EDIT,
    P.CLIENTS_QUOTES_APPROVE,
    P.CLIENTS_RATE_CARD_MANAGE,
    P.CLIENTS_PREVIEWS_DOWNLOAD,
    P.CLIENTS_INVOICES_READ,
    P.CLIENTS_INVOICES_ISSUE,
    P.CLIENTS_INVOICES_VOID,
    P.CLIENTS_PAYMENTS_RECORD,
    P.CLIENTS_PAYMENTS_VERIFY,
    P.CLIENTS_REFUNDS_REQUEST,
    P.CLIENTS_REFUNDS_APPROVE,
    P.CLIENTS_PROJECTS_CANCEL,
    P.CLIENTS_REPORTS_READ,
    P.CLIENTS_OVERRIDES_GRANT,
}
CLIENTS_SALES = {
    P.CLIENTS_SUMMARY_READ,
    P.CLIENTS_READ,
    P.CLIENTS_EDIT,
    P.CLIENTS_QUOTES_EDIT,
    P.CLIENTS_PREVIEWS_DOWNLOAD,
    P.CLIENTS_INVOICES_READ,
    P.CLIENTS_INVOICES_ISSUE,
    P.CLIENTS_PAYMENTS_RECORD,
}
CLIENTS_FINANCE = {
    P.CLIENTS_SUMMARY_READ,
    P.CLIENTS_READ,
    P.CLIENTS_INVOICES_READ,
    P.CLIENTS_INVOICES_ISSUE,
    P.CLIENTS_INVOICES_VOID,
    P.CLIENTS_PAYMENTS_RECORD,
    P.CLIENTS_PAYMENTS_VERIFY,
    P.CLIENTS_REFUNDS_REQUEST,
    P.CLIENTS_REPORTS_READ,
}
# Phase 5 (docs/phase-5/DESIGN.md section 9).
KOPI_ALL = {
    P.KOPI_CATALOG_READ,
    P.KOPI_CATALOG_MANAGE,
    P.KOPI_COSTS_READ,
    P.KOPI_INVENTORY_RECORD,
    P.KOPI_INVENTORY_APPROVE,
    P.KOPI_ORDERS_READ,
    P.KOPI_ORDERS_MANAGE,
    P.KOPI_CUSTOMERS_READ,
    P.KOPI_DISCOUNTS_APPROVE,
    P.KOPI_REFUNDS_REQUEST,
    P.KOPI_REFUNDS_APPROVE,
    P.KOPI_CASH_RECORD,
    P.KOPI_DAYCLOSE_MANAGE,
    P.KOPI_PAYOUTS_RECORD,
    P.KOPI_REPORTS_READ,
}
KOPI_SALES = {
    P.KOPI_CATALOG_READ,
    P.KOPI_INVENTORY_RECORD,
    P.KOPI_ORDERS_READ,
    P.KOPI_ORDERS_MANAGE,
    P.KOPI_CUSTOMERS_READ,
    P.KOPI_REFUNDS_REQUEST,
    P.KOPI_CASH_RECORD,
}
KOPI_FINANCE = {
    P.KOPI_CATALOG_READ,
    P.KOPI_COSTS_READ,
    P.KOPI_INVENTORY_APPROVE,
    P.KOPI_ORDERS_READ,
    P.KOPI_REFUNDS_REQUEST,
    P.KOPI_CASH_RECORD,
    P.KOPI_DAYCLOSE_MANAGE,
    P.KOPI_PAYOUTS_RECORD,
    P.KOPI_REPORTS_READ,
}
# Phase 6 (docs/phase-6/DESIGN.md section 9): what only the Owner does, and what others may watch or stop.
AUTONOMY_OWNER_ONLY = {
    P.INSIGHTS_READ,
    P.INSIGHTS_MANAGE,
    P.AGENT_EVALS_RUN,
    P.AUTOMATIONS_ACTIVATE,
}
AUTONOMY_OBSERVER = {P.AGENT_EVALS_READ, P.AUTOMATIONS_READ}
AUTONOMY_ALL = AUTONOMY_OWNER_ONLY | AUTONOMY_OBSERVER | {P.AUTOMATIONS_STOP}
EXPECTED = {
    RoleCode.OWNER: set(Permission),
    # Phase 4: Administrator no longer gets every permission; client data and money stay with Sales/CS,
    # Finance and the Owner (docs/phase-4/DESIGN.md section 9).
    # Phase 5: the same pattern for kopi.* (docs/phase-5/DESIGN.md section 9).
    RoleCode.ADMINISTRATOR: (
        set(Permission)
        - {P.ROLES_ASSIGN_PRIVILEGED, P.MARKETING_COSTS_RECORD}
        - CLIENTS_ALL
        - KOPI_ALL
        - FINANCE_ALL  # Phase 9: an Administrator sees no money of the company
        - {P.PRIVACY_MANAGE}  # Phase 10: nor a customer's contacts
        - {P.STOCK_VIDEOS_RAISE_LIMIT}  # Phase 11: more money for one video is the Owner's word
        - AUTONOMY_OWNER_ONLY
    )
    | {P.CLIENTS_SUMMARY_READ, P.KOPI_CATALOG_READ},
    RoleCode.CREATIVE_OPERATOR: OPERATOR
    | MEDIA_PRODUCER
    | {P.CLIENTS_SUMMARY_READ, P.CLIENTS_PREVIEWS_DOWNLOAD},
    RoleCode.STOCK_OPERATOR: OPERATOR | MEDIA_PRODUCER | STOCK_WORKER,
    # Phase 10: takes the photos of the shop, so uploads them; the rights stay with Owner and Administrator.
    RoleCode.MARKETING_OPERATOR: OPERATOR
    | MEDIA_VIEWER
    | {P.ASSETS_UPLOAD}
    | {P.KOPI_CATALOG_READ}
    | MARKETING_ALL,
    RoleCode.SALES_CS: OPERATOR | {P.CLIENT_MESSAGES_SEND} | CLIENTS_SALES | KOPI_SALES | {P.MARKETING_READ},
    RoleCode.FINANCE: {P.OFFICE_OVERVIEW_READ, P.TASKS_READ, P.KNOWLEDGE_READ}
    | OBSERVER
    | STOCK_FINANCE
    | CLIENTS_FINANCE
    | KOPI_FINANCE
    | {P.MARKETING_COSTS_READ, P.MARKETING_COSTS_RECORD}
    | {P.FINANCE_READ, P.FINANCE_EXPENSES_RECORD},
    RoleCode.VIEWER_AUDITOR: {P.OFFICE_OVERVIEW_READ, P.TASKS_READ, P.AUDIT_READ, P.KNOWLEDGE_READ}
    | OBSERVER
    | MEDIA_VIEWER
    | STOCK_VIEWER
    | {P.CLIENTS_SUMMARY_READ, P.KOPI_CATALOG_READ, P.MARKETING_READ, P.FINANCE_READ}
    | AUTONOMY_OBSERVER,
}
UNIT_A, UNIT_B, UNIT_C = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
NOW = datetime(2026, 12, 11, tzinfo=UTC)


def _principal(*grants: RoleGrant, mfa: bool = True) -> Principal:
    session = SessionInfo(uuid.uuid4(), NOW, NOW, NOW, NOW, NOW, mfa)
    return Principal(
        user_id=uuid.uuid4(),
        email="u@kbt.test",
        display_name="U",
        session=session,
        grants=effective_grants(grants, mfa_authenticated=mfa),
        active_business_unit_ids=frozenset({UNIT_A, UNIT_B, UNIT_C}),
    )


def _grant(role: RoleCode, unit: uuid.UUID | None = None) -> RoleGrant:
    return RoleGrant(uuid.uuid4(), role, ScopeType.BUSINESS_UNIT if unit else ScopeType.GLOBAL, unit)


def test_role_permission_matrix_matches_design() -> None:
    assert {code: set(role.permissions) for code, role in ROLES.items()} == EXPECTED


def test_privileged_and_mfa_roles() -> None:
    assert {c for c, r in ROLES.items() if r.requires_mfa} == {RoleCode.OWNER, RoleCode.ADMINISTRATOR}
    assert {c for c, r in ROLES.items() if r.privileged} == {RoleCode.OWNER, RoleCode.ADMINISTRATOR}
    assert {c for c, r in ROLES.items() if r.global_only} == {RoleCode.OWNER}


def test_unit_scoped_grant_is_limited_to_its_unit() -> None:
    principal = _principal(_grant(RoleCode.STOCK_OPERATOR, UNIT_A))
    assert principal.business_units_with(P.TASKS_CREATE) == {UNIT_A}
    assert not principal.can_in_business_unit(P.TASKS_READ, UNIT_B)
    assert principal.visible_business_unit_ids == {UNIT_A}


def test_global_permissions_come_only_from_global_grants() -> None:
    scoped_auditor = _principal(_grant(RoleCode.VIEWER_AUDITOR, UNIT_A))
    assert not scoped_auditor.has_global(P.AUDIT_READ)
    assert scoped_auditor.global_permissions() == frozenset()
    global_auditor = _principal(_grant(RoleCode.VIEWER_AUDITOR))
    assert global_auditor.has_global(P.AUDIT_READ)
    assert global_auditor.business_units_with(P.TASKS_READ) == {UNIT_A, UNIT_B, UNIT_C}


def test_mfa_roles_are_dropped_without_mfa() -> None:
    principal = _principal(_grant(RoleCode.OWNER), _grant(RoleCode.FINANCE), mfa=False)
    assert [g.role for g in principal.grants] == [RoleCode.FINANCE]
    assert not principal.has_global(P.USERS_MANAGE)


def test_scope_type_misuse_raises() -> None:
    principal = _principal(_grant(RoleCode.OWNER))
    with pytest.raises(ValueError, match="not a GLOBAL"):
        principal.has_global(P.TASKS_READ)
    with pytest.raises(ValueError, match="not a BUSINESS_UNIT"):
        principal.business_units_with(P.USERS_READ)


def test_inactive_units_are_not_granted() -> None:
    grant = _grant(RoleCode.STOCK_OPERATOR, uuid.uuid4())  # unit not in active_business_unit_ids
    assert _principal(grant).business_units_with(P.TASKS_READ) == frozenset()


def test_only_owner_and_administrator_decide_high_risk_or_manage_agents() -> None:
    for permission in (P.APPROVALS_DECIDE_HIGH, P.AGENTS_MANAGE):
        holders = {code for code, role in ROLES.items() if permission in role.permissions}
        assert holders == {RoleCode.OWNER, RoleCode.ADMINISTRATOR}, permission


def test_external_side_effect_permissions_are_role_specific() -> None:
    senders = {code for code, role in ROLES.items() if P.CLIENT_MESSAGES_SEND in role.permissions}
    assert senders == {RoleCode.OWNER, RoleCode.ADMINISTRATOR, RoleCode.SALES_CS}
    assert "social_posts.publish" not in {permission.value for permission in P}  # people publish (ADR-028)


def test_who_plans_a_campaign_knows_what_campaigns_cost() -> None:
    """The planned cost is a field of the campaign: nobody may change it without seeing it."""
    for definition in ROLES.values():
        if P.MARKETING_EDIT in definition.permissions:
            assert P.MARKETING_COSTS_READ in definition.permissions


def test_observers_cannot_start_runs_or_decide() -> None:
    for code in (RoleCode.FINANCE, RoleCode.VIEWER_AUDITOR):
        permissions = ROLES[code].permissions
        assert P.AGENT_RUNS_CREATE not in permissions
        assert P.APPROVALS_DECIDE not in permissions
        assert P.TASKS_UPDATE not in permissions


def test_creative_approval_and_delivery_are_owner_and_administrator_only() -> None:
    for permission in (P.CREATIVE_APPROVE, P.DELIVERIES_MANAGE):
        holders = {code for code, role in ROLES.items() if permission in role.permissions}
        assert holders == {RoleCode.OWNER, RoleCode.ADMINISTRATOR}, permission


def test_phase_two_permissions_are_business_unit_scoped() -> None:
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in MEDIA_PRODUCER | {P.CREATIVE_APPROVE, P.DELIVERIES_MANAGE}:
        assert permission_scope(permission) is PermissionScope.BUSINESS_UNIT, permission


def test_sales_and_finance_get_no_media_permissions() -> None:
    media = MEDIA_PRODUCER | {P.CREATIVE_APPROVE, P.DELIVERIES_MANAGE}
    for code in (RoleCode.SALES_CS, RoleCode.FINANCE):
        assert not (ROLES[code].permissions & media), code


# Phase 3: every cell of the stock matrix (docs/phase-3/DESIGN.md section 9), allowed and denied.
STOCK_MATRIX = {
    P.STOCK_READ: {RoleCode.OWNER, RoleCode.ADMINISTRATOR, RoleCode.STOCK_OPERATOR, RoleCode.VIEWER_AUDITOR},
    P.STOCK_EDIT: {RoleCode.OWNER, RoleCode.ADMINISTRATOR, RoleCode.STOCK_OPERATOR},
    P.STOCK_APPROVE: {RoleCode.OWNER, RoleCode.ADMINISTRATOR},
    P.STOCK_PLATFORMS_MANAGE: {RoleCode.OWNER, RoleCode.ADMINISTRATOR},
    P.STOCK_ROYALTIES_READ: {
        RoleCode.OWNER,
        RoleCode.ADMINISTRATOR,
        RoleCode.STOCK_OPERATOR,
        RoleCode.FINANCE,
        RoleCode.VIEWER_AUDITOR,
    },
    P.STOCK_ROYALTIES_IMPORT: {RoleCode.OWNER, RoleCode.ADMINISTRATOR, RoleCode.STOCK_OPERATOR},
    P.STOCK_ROYALTIES_APPROVE: {RoleCode.OWNER, RoleCode.ADMINISTRATOR, RoleCode.FINANCE},
    # Phase 7: making a video spends money on the model (docs/phase-7/DESIGN.md section 9).
    P.STOCK_VIDEOS_GENERATE: {RoleCode.OWNER, RoleCode.ADMINISTRATOR, RoleCode.STOCK_OPERATOR},
    P.STOCK_VIDEOS_RAISE_LIMIT: {RoleCode.OWNER},  # Phase 11
    P.SOCIAL_PUBLICATIONS_APPROVE: {RoleCode.OWNER, RoleCode.ADMINISTRATOR},
}


@pytest.mark.parametrize("permission", sorted(STOCK_MATRIX))
@pytest.mark.parametrize("role", sorted(RoleCode))
def test_stock_permission_cell(permission: Permission, role: RoleCode) -> None:
    allowed = role in STOCK_MATRIX[permission]
    assert (permission in ROLES[role].permissions) is allowed, (role, permission)


def test_stock_permissions_are_business_unit_scoped() -> None:
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in STOCK_ALL:
        assert permission_scope(permission) is PermissionScope.BUSINESS_UNIT, permission


def test_stock_approval_is_separate_from_editing() -> None:
    # No non-privileged role can both prepare and approve a submission, or both import and post royalties.
    for code, role in ROLES.items():
        if role.privileged:
            continue
        assert not {P.STOCK_EDIT, P.STOCK_APPROVE} <= role.permissions, code
        assert not {P.STOCK_ROYALTIES_IMPORT, P.STOCK_ROYALTIES_APPROVE} <= role.permissions, code


# Phase 4: every cell of the client matrix (docs/phase-4/DESIGN.md section 9), allowed and denied.
_O, _A, _S, _F, _C, _V = (
    RoleCode.OWNER,
    RoleCode.ADMINISTRATOR,
    RoleCode.SALES_CS,
    RoleCode.FINANCE,
    RoleCode.CREATIVE_OPERATOR,
    RoleCode.VIEWER_AUDITOR,
)
CLIENTS_MATRIX = {
    P.CLIENTS_SUMMARY_READ: {_O, _A, _S, _F, _C, _V},
    P.CLIENTS_READ: {_O, _S, _F},
    P.CLIENTS_EDIT: {_O, _S},
    P.CLIENTS_QUOTES_EDIT: {_O, _S},
    P.CLIENTS_QUOTES_APPROVE: {_O},
    P.CLIENTS_RATE_CARD_MANAGE: {_O},
    P.CLIENTS_PREVIEWS_DOWNLOAD: {_O, _S, _C},
    P.CLIENTS_INVOICES_READ: {_O, _S, _F},
    P.CLIENTS_INVOICES_ISSUE: {_O, _S, _F},
    P.CLIENTS_INVOICES_VOID: {_O, _F},
    P.CLIENTS_PAYMENTS_RECORD: {_O, _S, _F},
    P.CLIENTS_PAYMENTS_VERIFY: {_O, _F},
    P.CLIENTS_REFUNDS_REQUEST: {_O, _F},
    P.CLIENTS_REFUNDS_APPROVE: {_O},
    P.CLIENTS_PROJECTS_CANCEL: {_O},
    P.CLIENTS_REPORTS_READ: {_O, _F},
    P.CLIENTS_OVERRIDES_GRANT: {_O},
}


def test_client_matrix_covers_every_client_permission() -> None:
    assert set(CLIENTS_MATRIX) == CLIENTS_ALL
    assert {p for p in Permission if p.value.startswith("clients.")} == CLIENTS_ALL


@pytest.mark.parametrize("permission", sorted(CLIENTS_MATRIX))
@pytest.mark.parametrize("role", sorted(RoleCode))
def test_client_permission_cell(permission: Permission, role: RoleCode) -> None:
    allowed = role in CLIENTS_MATRIX[permission]
    assert (permission in ROLES[role].permissions) is allowed, (role, permission)


def test_client_permissions_are_business_unit_scoped() -> None:
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in CLIENTS_ALL:
        assert permission_scope(permission) is PermissionScope.BUSINESS_UNIT, permission


def test_administrator_sees_client_summaries_only() -> None:
    admin = ROLES[RoleCode.ADMINISTRATOR].permissions
    assert P.CLIENTS_SUMMARY_READ in admin
    assert not (admin & (CLIENTS_ALL - {P.CLIENTS_SUMMARY_READ}))


def test_sales_gets_no_creative_permissions() -> None:
    # Sales/CS downloads previews through clients.previews.download, never through creative.read.
    assert not (ROLES[RoleCode.SALES_CS].permissions & (MEDIA_PRODUCER | MEDIA_VIEWER))


# Phase 5: every cell of the Kopi matrix (docs/phase-5/DESIGN.md section 9), allowed and denied.
_M = RoleCode.MARKETING_OPERATOR
KOPI_MATRIX = {
    P.KOPI_CATALOG_READ: {_O, _A, _S, _F, _M, _V},
    P.KOPI_CATALOG_MANAGE: {_O},
    P.KOPI_COSTS_READ: {_O, _F},
    P.KOPI_INVENTORY_RECORD: {_O, _S},
    P.KOPI_INVENTORY_APPROVE: {_O, _F},
    P.KOPI_ORDERS_READ: {_O, _S, _F},
    P.KOPI_ORDERS_MANAGE: {_O, _S},
    P.KOPI_CUSTOMERS_READ: {_O, _S},
    P.KOPI_DISCOUNTS_APPROVE: {_O},
    P.KOPI_REFUNDS_REQUEST: {_O, _S, _F},
    P.KOPI_REFUNDS_APPROVE: {_O},
    P.KOPI_CASH_RECORD: {_O, _S, _F},
    P.KOPI_DAYCLOSE_MANAGE: {_O, _F},
    P.KOPI_PAYOUTS_RECORD: {_O, _F},
    P.KOPI_REPORTS_READ: {_O, _F},
}


def test_kopi_matrix_covers_every_kopi_permission() -> None:
    assert set(KOPI_MATRIX) == KOPI_ALL
    assert {p for p in Permission if p.value.startswith("kopi.")} == KOPI_ALL


@pytest.mark.parametrize("permission", sorted(KOPI_MATRIX))
@pytest.mark.parametrize("role", sorted(RoleCode))
def test_kopi_permission_cell(permission: Permission, role: RoleCode) -> None:
    allowed = role in KOPI_MATRIX[permission]
    assert (permission in ROLES[role].permissions) is allowed, (role, permission)


def test_kopi_permissions_are_business_unit_scoped() -> None:
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in KOPI_ALL:
        assert permission_scope(permission) is PermissionScope.BUSINESS_UNIT, permission


def test_only_kopi_catalog_read_for_administrator_and_viewer() -> None:
    for role in (RoleCode.ADMINISTRATOR, RoleCode.VIEWER_AUDITOR, RoleCode.MARKETING_OPERATOR):
        assert ROLES[role].permissions & KOPI_ALL == {P.KOPI_CATALOG_READ}, role


def test_cashier_sees_no_costs_or_reports_and_finance_approves_no_discounts_or_refunds() -> None:
    sales = ROLES[RoleCode.SALES_CS].permissions
    assert P.KOPI_COSTS_READ not in sales
    assert P.KOPI_REPORTS_READ not in sales
    finance = ROLES[RoleCode.FINANCE].permissions
    assert P.KOPI_DISCOUNTS_APPROVE not in finance
    assert P.KOPI_REFUNDS_APPROVE not in finance


# Phase 6: every cell of the autonomy matrix (docs/phase-6/DESIGN.md section 9), allowed and denied.
AUTONOMY_MATRIX = {
    P.INSIGHTS_READ: {_O},
    P.INSIGHTS_MANAGE: {_O},
    P.AGENT_EVALS_READ: {_O, _A, _V},
    P.AGENT_EVALS_RUN: {_O},
    P.AUTOMATIONS_READ: {_O, _A, _V},
    P.AUTOMATIONS_ACTIVATE: {_O},
    P.AUTOMATIONS_STOP: {_O, _A},
}


def test_autonomy_matrix_covers_every_autonomy_permission() -> None:
    assert set(AUTONOMY_MATRIX) == AUTONOMY_ALL
    prefixes = ("insights.", "agent_evals.", "automations.")
    assert {p for p in Permission if p.value.startswith(prefixes)} == AUTONOMY_ALL


@pytest.mark.parametrize("permission", sorted(AUTONOMY_MATRIX))
@pytest.mark.parametrize("role", sorted(RoleCode))
def test_autonomy_permission_cell(permission: Permission, role: RoleCode) -> None:
    allowed = role in AUTONOMY_MATRIX[permission]
    assert (permission in ROLES[role].permissions) is allowed, (role, permission)


def test_autonomy_permissions_are_global() -> None:
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in AUTONOMY_ALL:
        assert permission_scope(permission) is PermissionScope.GLOBAL, permission


def test_an_administrator_of_one_unit_neither_reads_nor_stops_automations() -> None:
    scoped = _principal(_grant(RoleCode.ADMINISTRATOR, UNIT_A))
    assert not scoped.has_global(P.AUTOMATIONS_READ)
    assert not scoped.has_global(P.AUTOMATIONS_STOP)


# Phase 10: every cell (docs/phase-10/DESIGN.md section 9), allowed and denied.
READINESS_MATRIX = {P.PRIVACY_MANAGE: {_O}, P.SYSTEM_HEALTH_READ: {_O, _A}}


def test_readiness_matrix_covers_every_permission_of_the_phase() -> None:
    assert set(READINESS_MATRIX) == READINESS_MATRIX_ALL
    assert {p for p in Permission if p.value.startswith(("privacy.", "system."))} == READINESS_MATRIX_ALL


@pytest.mark.parametrize("permission", sorted(READINESS_MATRIX))
@pytest.mark.parametrize("role", sorted(RoleCode))
def test_readiness_permission_cell(permission: Permission, role: RoleCode) -> None:
    allowed = role in READINESS_MATRIX[permission]
    assert (permission in ROLES[role].permissions) is allowed, (role, permission)


def test_readiness_permissions_are_global() -> None:
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in READINESS_MATRIX_ALL:
        assert permission_scope(permission) is PermissionScope.GLOBAL, permission


def test_who_uploads_a_photo_for_marketing_neither_archives_nor_confirms_it() -> None:
    marketing = ROLES[RoleCode.MARKETING_OPERATOR].permissions
    assert P.ASSETS_UPLOAD in marketing
    assert not marketing & {P.ASSETS_ARCHIVE, P.ASSETS_DOWNLOAD_ORIGINAL, P.CREATIVE_EDIT, P.CREATIVE_APPROVE}


# Phase 8: every cell of the marketing matrix (docs/phase-8/DESIGN.md section 7), allowed and denied.
MARKETING_MATRIX = {
    P.MARKETING_READ: {_O, _A, _M, _S, _V},
    P.MARKETING_EDIT: {_O, _A, _M},
    P.MARKETING_COSTS_READ: {_O, _A, _M, _F},
    P.MARKETING_COSTS_RECORD: {_O, _M, _F},
}


def test_marketing_matrix_covers_every_marketing_permission() -> None:
    assert set(MARKETING_MATRIX) == MARKETING_ALL
    assert {p for p in Permission if p.value.startswith("marketing.")} == MARKETING_ALL


@pytest.mark.parametrize("permission", sorted(MARKETING_MATRIX))
@pytest.mark.parametrize("role", sorted(RoleCode))
def test_marketing_permission_cell(permission: Permission, role: RoleCode) -> None:
    allowed = role in MARKETING_MATRIX[permission]
    assert (permission in ROLES[role].permissions) is allowed, (role, permission)


def test_marketing_permissions_are_business_unit_scoped() -> None:
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in MARKETING_ALL:
        assert permission_scope(permission) is PermissionScope.BUSINESS_UNIT, permission


def test_who_writes_a_post_does_not_approve_it() -> None:
    for code, role in ROLES.items():
        if not role.privileged:
            assert not {P.MARKETING_EDIT, P.SOCIAL_PUBLICATIONS_APPROVE} <= role.permissions, code


# Phase 9: every cell of the finance matrix (docs/phase-9/DESIGN.md section 8), allowed and denied.
FINANCE_MATRIX = {
    P.FINANCE_READ: {_O, _F, _V},
    P.FINANCE_EXPENSES_RECORD: {_O, _F},
    P.FINANCE_EXPENSES_APPROVE: {_O},
    P.FINANCE_PERIODS_CLOSE: {_O},
}


def test_finance_matrix_covers_every_finance_permission() -> None:
    assert set(FINANCE_MATRIX) == FINANCE_ALL
    assert {p for p in Permission if p.value.startswith("finance.")} == FINANCE_ALL


@pytest.mark.parametrize("permission", sorted(FINANCE_MATRIX))
@pytest.mark.parametrize("role", sorted(RoleCode))
def test_finance_permission_cell(permission: Permission, role: RoleCode) -> None:
    allowed = role in FINANCE_MATRIX[permission]
    assert (permission in ROLES[role].permissions) is allowed, (role, permission)


def test_who_records_or_approves_a_cost_also_sees_it() -> None:
    for code, role in ROLES.items():
        if P.FINANCE_EXPENSES_RECORD in role.permissions:
            assert P.FINANCE_READ in role.permissions, code
        if P.FINANCE_EXPENSES_APPROVE in role.permissions:
            assert P.FINANCE_READ in role.permissions, code


def test_finance_of_one_unit_does_not_reach_another_and_months_are_locked_for_the_company() -> None:
    """Costs belong to a unit; a lock is one for the company, so only a global role holds it."""
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in FINANCE_ALL - {P.FINANCE_PERIODS_CLOSE}:
        assert permission_scope(permission) is PermissionScope.BUSINESS_UNIT, permission
    assert permission_scope(P.FINANCE_PERIODS_CLOSE) is PermissionScope.GLOBAL
    scoped = _principal(_grant(RoleCode.FINANCE, UNIT_A))
    assert scoped.business_units_with(P.FINANCE_READ) == {UNIT_A}


# Phase 9, milestone 2: who reads, writes and approves the documents of the Knowledge Base.
KNOWLEDGE_MATRIX = {
    P.KNOWLEDGE_READ: set(RoleCode),
    P.KNOWLEDGE_EDIT: {_O, _A, _C, _M, _S, RoleCode.STOCK_OPERATOR},
    P.KNOWLEDGE_APPROVE: {_O, _A},
}


def test_knowledge_matrix_covers_every_knowledge_permission() -> None:
    assert set(KNOWLEDGE_MATRIX) == KNOWLEDGE_ALL
    assert {p for p in Permission if p.value.startswith("knowledge.")} == KNOWLEDGE_ALL


@pytest.mark.parametrize("permission", sorted(KNOWLEDGE_MATRIX))
@pytest.mark.parametrize("role", sorted(RoleCode))
def test_knowledge_permission_cell(permission: Permission, role: RoleCode) -> None:
    allowed = role in KNOWLEDGE_MATRIX[permission]
    assert (permission in ROLES[role].permissions) is allowed, (role, permission)


def test_knowledge_permissions_are_business_unit_scoped() -> None:
    from app.domains.identity.policy import PermissionScope, permission_scope

    for permission in KNOWLEDGE_ALL:
        assert permission_scope(permission) is PermissionScope.BUSINESS_UNIT, permission
