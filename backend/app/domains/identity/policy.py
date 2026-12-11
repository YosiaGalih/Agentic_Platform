"""Authorization policy as code (the single source of truth for role -> permission mapping).

Changing this file changes who can do what: it requires code review (see CLAUDE.md). The database
tables ``roles``/``permissions``/``role_permissions`` are a read-only mirror synchronised by
``python -m app.cli sync-rbac`` running as the migrator role.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


class PermissionScope(StrEnum):
    GLOBAL = "GLOBAL"
    BUSINESS_UNIT = "BUSINESS_UNIT"


class ScopeType(StrEnum):
    GLOBAL = "GLOBAL"
    BUSINESS_UNIT = "BUSINESS_UNIT"


class Permission(StrEnum):
    USERS_READ = "users.read"
    USERS_MANAGE = "users.manage"
    ROLES_ASSIGN = "roles.assign"
    ROLES_ASSIGN_PRIVILEGED = "roles.assign_privileged"
    AUDIT_READ = "audit.read"
    OFFICE_OVERVIEW_READ = "office.overview.read"
    TASKS_READ = "tasks.read"
    TASKS_CREATE = "tasks.create"


@dataclass(frozen=True)
class PermissionDefinition:
    code: Permission
    scope: PermissionScope
    description: str


PERMISSIONS: Mapping[Permission, PermissionDefinition] = MappingProxyType(
    {
        p.code: p
        for p in (
            PermissionDefinition(
                Permission.USERS_READ, PermissionScope.GLOBAL, "List users and their role grants."
            ),
            PermissionDefinition(
                Permission.USERS_MANAGE,
                PermissionScope.GLOBAL,
                "Invite, suspend and reactivate users; revoke their sessions.",
            ),
            PermissionDefinition(
                Permission.ROLES_ASSIGN, PermissionScope.GLOBAL, "Grant and revoke non-privileged roles."
            ),
            PermissionDefinition(
                Permission.ROLES_ASSIGN_PRIVILEGED,
                PermissionScope.GLOBAL,
                "Grant and revoke privileged roles (Owner, Administrator).",
            ),
            PermissionDefinition(Permission.AUDIT_READ, PermissionScope.GLOBAL, "Read the audit log."),
            PermissionDefinition(
                Permission.OFFICE_OVERVIEW_READ,
                PermissionScope.BUSINESS_UNIT,
                "Read office KPIs for a business unit.",
            ),
            PermissionDefinition(
                Permission.TASKS_READ, PermissionScope.BUSINESS_UNIT, "Read tasks of a business unit."
            ),
            PermissionDefinition(
                Permission.TASKS_CREATE,
                PermissionScope.BUSINESS_UNIT,
                "Create draft tasks in a business unit.",
            ),
        )
    }
)


class RoleCode(StrEnum):
    OWNER = "owner"
    ADMINISTRATOR = "administrator"
    CREATIVE_OPERATOR = "creative_operator"
    STOCK_OPERATOR = "stock_operator"
    MARKETING_OPERATOR = "marketing_operator"
    SALES_CS = "sales_cs"
    FINANCE = "finance"
    VIEWER_AUDITOR = "viewer_auditor"


@dataclass(frozen=True)
class RoleDefinition:
    code: RoleCode
    name: str
    description: str
    requires_mfa: bool
    global_only: bool
    privileged: bool
    permissions: frozenset[Permission]


_OPERATOR = frozenset({Permission.OFFICE_OVERVIEW_READ, Permission.TASKS_READ, Permission.TASKS_CREATE})

ROLES: Mapping[RoleCode, RoleDefinition] = MappingProxyType(
    {
        r.code: r
        for r in (
            RoleDefinition(
                RoleCode.OWNER,
                "Owner",
                "Full access; approves sensitive actions; manages users, integrations and policies.",
                requires_mfa=True,
                global_only=True,
                privileged=True,
                permissions=frozenset(Permission),
            ),
            RoleDefinition(
                RoleCode.ADMINISTRATOR,
                "Administrator",
                "Configures modules and users; cannot grant privileged roles.",
                requires_mfa=True,
                global_only=False,
                privileged=True,
                permissions=frozenset(Permission) - {Permission.ROLES_ASSIGN_PRIVILEGED},
            ),
            RoleDefinition(
                RoleCode.CREATIVE_OPERATOR,
                "Creative Operator",
                "Manages creative briefs, drafts, assets and revisions.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR,
            ),
            RoleDefinition(
                RoleCode.STOCK_OPERATOR,
                "Stock Operator",
                "Manages the stock video pipeline, metadata and submission queue.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR,
            ),
            RoleDefinition(
                RoleCode.MARKETING_OPERATOR,
                "Marketing Operator",
                "Manages campaigns and social drafts.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR,
            ),
            RoleDefinition(
                RoleCode.SALES_CS,
                "Sales / Customer Service",
                "Manages leads, orders, clients and customer communication within policy.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR,
            ),
            RoleDefinition(
                RoleCode.FINANCE,
                "Finance",
                "Views finance records and reports.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=frozenset({Permission.OFFICE_OVERVIEW_READ, Permission.TASKS_READ}),
            ),
            RoleDefinition(
                RoleCode.VIEWER_AUDITOR,
                "Viewer / Auditor",
                "Read-only access to granted modules and audit summaries.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=frozenset(
                    {Permission.OFFICE_OVERVIEW_READ, Permission.TASKS_READ, Permission.AUDIT_READ}
                ),
            ),
        )
    }
)


def permission_scope(permission: Permission) -> PermissionScope:
    return PERMISSIONS[permission].scope


def role_permissions(role: RoleCode) -> frozenset[Permission]:
    return ROLES[role].permissions
