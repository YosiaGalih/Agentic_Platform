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
    TASKS_UPDATE = "tasks.update"
    AGENTS_READ = "agents.read"
    AGENTS_MANAGE = "agents.manage"
    AGENT_RUNS_READ = "agent_runs.read"
    AGENT_RUNS_CREATE = "agent_runs.create"
    AGENT_USAGE_READ = "agent_usage.read"
    APPROVALS_READ = "approvals.read"
    APPROVALS_DECIDE = "approvals.decide"
    APPROVALS_DECIDE_HIGH = "approvals.decide_high"
    SOCIAL_POSTS_PUBLISH = "social_posts.publish"
    CLIENT_MESSAGES_SEND = "client_messages.send"
    # Phase 2: asset library and creative studio (docs/phase-2/DESIGN.md section 10).
    ASSETS_READ = "assets.read"
    ASSETS_UPLOAD = "assets.upload"
    ASSETS_ARCHIVE = "assets.archive"
    ASSETS_DOWNLOAD_ORIGINAL = "assets.download_original"
    CREATIVE_READ = "creative.read"
    CREATIVE_EDIT = "creative.edit"
    CREATIVE_APPROVE = "creative.approve"
    DELIVERIES_MANAGE = "deliveries.manage"
    # Phase 3: stock video business (docs/phase-3/DESIGN.md section 9).
    STOCK_READ = "stock.read"
    STOCK_EDIT = "stock.edit"
    STOCK_APPROVE = "stock.approve"
    STOCK_PLATFORMS_MANAGE = "stock.platforms.manage"
    STOCK_ROYALTIES_READ = "stock.royalties.read"
    STOCK_ROYALTIES_IMPORT = "stock.royalties.import"
    STOCK_ROYALTIES_APPROVE = "stock.royalties.approve"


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
            PermissionDefinition(
                Permission.TASKS_UPDATE,
                PermissionScope.BUSINESS_UNIT,
                "Edit tasks and change their status in a business unit.",
            ),
            PermissionDefinition(
                Permission.AGENTS_READ,
                PermissionScope.BUSINESS_UNIT,
                "View the AI agent directory, limits, tools and status.",
            ),
            PermissionDefinition(
                Permission.AGENTS_MANAGE,
                PermissionScope.GLOBAL,
                "Enable or disable agents and pause or resume all agent runs (kill switch).",
            ),
            PermissionDefinition(
                Permission.AGENT_RUNS_READ,
                PermissionScope.BUSINESS_UNIT,
                "View agent runs, plans, steps and the activity feed of a business unit.",
            ),
            PermissionDefinition(
                Permission.AGENT_RUNS_CREATE,
                PermissionScope.BUSINESS_UNIT,
                "Ask an agent to plan (and execute) work on a task of a business unit.",
            ),
            PermissionDefinition(
                Permission.AGENT_USAGE_READ,
                PermissionScope.GLOBAL,
                "View AI model usage, cost and budget of the workspace.",
            ),
            PermissionDefinition(
                Permission.APPROVALS_READ,
                PermissionScope.BUSINESS_UNIT,
                "View approval requests of a business unit.",
            ),
            PermissionDefinition(
                Permission.APPROVALS_DECIDE,
                PermissionScope.BUSINESS_UNIT,
                "Approve or reject medium-risk agent actions in a business unit.",
            ),
            PermissionDefinition(
                Permission.APPROVALS_DECIDE_HIGH,
                PermissionScope.GLOBAL,
                "Approve or reject high- and critical-risk agent actions (requires recent MFA).",
            ),
            PermissionDefinition(
                Permission.SOCIAL_POSTS_PUBLISH,
                PermissionScope.BUSINESS_UNIT,
                "Publish or schedule social media posts of a business unit.",
            ),
            PermissionDefinition(
                Permission.CLIENT_MESSAGES_SEND,
                PermissionScope.BUSINESS_UNIT,
                "Send messages to clients and customers of a business unit.",
            ),
            PermissionDefinition(
                Permission.ASSETS_READ,
                PermissionScope.BUSINESS_UNIT,
                "Browse the asset library of a business unit and play its previews.",
            ),
            PermissionDefinition(
                Permission.ASSETS_UPLOAD,
                PermissionScope.BUSINESS_UNIT,
                "Upload media to a business unit and edit asset details.",
            ),
            PermissionDefinition(
                Permission.ASSETS_ARCHIVE,
                PermissionScope.BUSINESS_UNIT,
                "Archive assets of a business unit (soft delete; bytes are kept).",
            ),
            PermissionDefinition(
                Permission.ASSETS_DOWNLOAD_ORIGINAL,
                PermissionScope.BUSINESS_UNIT,
                "Play or download the full-resolution original of an asset (audited).",
            ),
            PermissionDefinition(
                Permission.CREATIVE_READ,
                PermissionScope.BUSINESS_UNIT,
                "View creative projects, briefs, storyboards and render versions.",
            ),
            PermissionDefinition(
                Permission.CREATIVE_EDIT,
                PermissionScope.BUSINESS_UNIT,
                "Create creative projects, edit briefs and storyboards and request renders.",
            ),
            PermissionDefinition(
                Permission.CREATIVE_APPROVE,
                PermissionScope.BUSINESS_UNIT,
                "Approve briefs and versions, request changes and confirm asset rights.",
            ),
            PermissionDefinition(
                Permission.DELIVERIES_MANAGE,
                PermissionScope.BUSINESS_UNIT,
                "Create and revoke client delivery links for approved versions.",
            ),
            PermissionDefinition(
                Permission.STOCK_READ,
                PermissionScope.BUSINESS_UNIT,
                "View stock ideas, items, metadata, checklists and marketplace submissions.",
            ),
            PermissionDefinition(
                Permission.STOCK_EDIT,
                PermissionScope.BUSINESS_UNIT,
                "Manage stock ideas, items and metadata; request approval; download packages; "
                "record marketplace status.",
            ),
            PermissionDefinition(
                Permission.STOCK_APPROVE,
                PermissionScope.BUSINESS_UNIT,
                "Approve or decline marketplace submissions (requires recent MFA).",
            ),
            PermissionDefinition(
                Permission.STOCK_PLATFORMS_MANAGE,
                PermissionScope.BUSINESS_UNIT,
                "Enable or disable stock marketplaces for a business unit.",
            ),
            PermissionDefinition(
                Permission.STOCK_ROYALTIES_READ,
                PermissionScope.BUSINESS_UNIT,
                "View royalty imports, lines and stock performance reports.",
            ),
            PermissionDefinition(
                Permission.STOCK_ROYALTIES_IMPORT,
                PermissionScope.BUSINESS_UNIT,
                "Create royalty mappings, import or enter royalty lines, request posting and match lines.",
            ),
            PermissionDefinition(
                Permission.STOCK_ROYALTIES_APPROVE,
                PermissionScope.BUSINESS_UNIT,
                "Approve, reject or void royalty postings (requires recent MFA).",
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


_OPERATOR = frozenset(
    {
        Permission.OFFICE_OVERVIEW_READ,
        Permission.TASKS_READ,
        Permission.TASKS_CREATE,
        Permission.TASKS_UPDATE,
        Permission.AGENTS_READ,
        Permission.AGENT_RUNS_READ,
        Permission.AGENT_RUNS_CREATE,
        Permission.APPROVALS_READ,
        Permission.APPROVALS_DECIDE,
    }
)
# Read-only visibility of agents, runs, approvals and AI spend (no ability to start or decide anything).
_AGENT_OBSERVER = frozenset(
    {
        Permission.AGENTS_READ,
        Permission.AGENT_RUNS_READ,
        Permission.APPROVALS_READ,
        Permission.AGENT_USAGE_READ,
    }
)
# Phase 2: those who make videos. Approving work and sending it to clients stays with Owner and
# Administrator (creative.approve, deliveries.manage).
_MEDIA_PRODUCER = frozenset(
    {
        Permission.ASSETS_READ,
        Permission.ASSETS_UPLOAD,
        Permission.ASSETS_ARCHIVE,
        Permission.ASSETS_DOWNLOAD_ORIGINAL,
        Permission.CREATIVE_READ,
        Permission.CREATIVE_EDIT,
    }
)
# Phase 2: those who only look (previews and render outputs, never originals).
_MEDIA_VIEWER = frozenset({Permission.ASSETS_READ, Permission.CREATIVE_READ})
# Phase 3: preparing submissions and importing royalties; approving either stays with someone else.
_STOCK_WORKER = frozenset(
    {
        Permission.STOCK_READ,
        Permission.STOCK_EDIT,
        Permission.STOCK_ROYALTIES_READ,
        Permission.STOCK_ROYALTIES_IMPORT,
    }
)
_STOCK_FINANCE = frozenset({Permission.STOCK_ROYALTIES_READ, Permission.STOCK_ROYALTIES_APPROVE})
_STOCK_VIEWER = frozenset({Permission.STOCK_READ, Permission.STOCK_ROYALTIES_READ})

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
                permissions=_OPERATOR | _MEDIA_PRODUCER,
            ),
            RoleDefinition(
                RoleCode.STOCK_OPERATOR,
                "Stock Operator",
                "Manages the stock video pipeline, metadata and submission queue.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR | _MEDIA_PRODUCER | _STOCK_WORKER,
            ),
            RoleDefinition(
                RoleCode.MARKETING_OPERATOR,
                "Marketing Operator",
                "Manages campaigns and social drafts.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR | {Permission.SOCIAL_POSTS_PUBLISH} | _MEDIA_VIEWER,
            ),
            RoleDefinition(
                RoleCode.SALES_CS,
                "Sales / Customer Service",
                "Manages leads, orders, clients and customer communication within policy.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR | {Permission.CLIENT_MESSAGES_SEND},
            ),
            RoleDefinition(
                RoleCode.FINANCE,
                "Finance",
                "Views finance records and reports.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=frozenset({Permission.OFFICE_OVERVIEW_READ, Permission.TASKS_READ})
                | _AGENT_OBSERVER
                | _STOCK_FINANCE,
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
                )
                | _AGENT_OBSERVER
                | _MEDIA_VIEWER
                | _STOCK_VIEWER,
            ),
        )
    }
)


def permission_scope(permission: Permission) -> PermissionScope:
    return PERMISSIONS[permission].scope


def role_permissions(role: RoleCode) -> frozenset[Permission]:
    return ROLES[role].permissions
