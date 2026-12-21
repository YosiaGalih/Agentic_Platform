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
}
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
}
STOCK_WORKER = {P.STOCK_READ, P.STOCK_EDIT, P.STOCK_ROYALTIES_READ, P.STOCK_ROYALTIES_IMPORT}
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
EXPECTED = {
    RoleCode.OWNER: set(Permission),
    # Phase 4: Administrator no longer gets every permission; client data and money stay with Sales/CS,
    # Finance and the Owner (docs/phase-4/DESIGN.md section 9).
    RoleCode.ADMINISTRATOR: (set(Permission) - {P.ROLES_ASSIGN_PRIVILEGED} - CLIENTS_ALL)
    | {P.CLIENTS_SUMMARY_READ},
    RoleCode.CREATIVE_OPERATOR: OPERATOR
    | MEDIA_PRODUCER
    | {P.CLIENTS_SUMMARY_READ, P.CLIENTS_PREVIEWS_DOWNLOAD},
    RoleCode.STOCK_OPERATOR: OPERATOR | MEDIA_PRODUCER | STOCK_WORKER,
    RoleCode.MARKETING_OPERATOR: OPERATOR | {P.SOCIAL_POSTS_PUBLISH} | MEDIA_VIEWER,
    RoleCode.SALES_CS: OPERATOR | {P.CLIENT_MESSAGES_SEND} | CLIENTS_SALES,
    RoleCode.FINANCE: {P.OFFICE_OVERVIEW_READ, P.TASKS_READ} | OBSERVER | STOCK_FINANCE | CLIENTS_FINANCE,
    RoleCode.VIEWER_AUDITOR: {P.OFFICE_OVERVIEW_READ, P.TASKS_READ, P.AUDIT_READ}
    | OBSERVER
    | MEDIA_VIEWER
    | STOCK_VIEWER
    | {P.CLIENTS_SUMMARY_READ},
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
    publishers = {code for code, role in ROLES.items() if P.SOCIAL_POSTS_PUBLISH in role.permissions}
    senders = {code for code, role in ROLES.items() if P.CLIENT_MESSAGES_SEND in role.permissions}
    assert publishers == {RoleCode.OWNER, RoleCode.ADMINISTRATOR, RoleCode.MARKETING_OPERATOR}
    assert senders == {RoleCode.OWNER, RoleCode.ADMINISTRATOR, RoleCode.SALES_CS}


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
