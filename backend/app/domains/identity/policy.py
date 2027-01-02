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
    # Phase 7: videos made by the model (docs/phase-7/DESIGN.md section 9). It spends money.
    STOCK_VIDEOS_GENERATE = "stock.videos.generate"
    # Phase 11: lets one video cost more than the setting, up to the limit of a day.
    STOCK_VIDEOS_RAISE_LIMIT = "stock.videos.raise_limit"
    # Phase 7: what leaves for Facebook, Instagram or TikTok, by a person's hand (ADR-028).
    SOCIAL_PUBLICATIONS_APPROVE = "social.publications.approve"
    MARKETING_READ = "marketing.read"
    MARKETING_EDIT = "marketing.edit"
    MARKETING_COSTS_READ = "marketing.costs.read"
    MARKETING_COSTS_RECORD = "marketing.costs.record"
    # Phase 4: client video services (docs/phase-4/DESIGN.md section 9).
    CLIENTS_SUMMARY_READ = "clients.summary.read"
    CLIENTS_READ = "clients.read"
    CLIENTS_EDIT = "clients.edit"
    CLIENTS_QUOTES_EDIT = "clients.quotes.edit"
    CLIENTS_QUOTES_APPROVE = "clients.quotes.approve"
    CLIENTS_RATE_CARD_MANAGE = "clients.rate_card.manage"
    CLIENTS_PREVIEWS_DOWNLOAD = "clients.previews.download"
    CLIENTS_INVOICES_READ = "clients.invoices.read"
    CLIENTS_INVOICES_ISSUE = "clients.invoices.issue"
    CLIENTS_INVOICES_VOID = "clients.invoices.void"
    CLIENTS_PAYMENTS_RECORD = "clients.payments.record"
    CLIENTS_PAYMENTS_VERIFY = "clients.payments.verify"
    CLIENTS_REFUNDS_REQUEST = "clients.refunds.request"
    CLIENTS_REFUNDS_APPROVE = "clients.refunds.approve"
    CLIENTS_PROJECTS_CANCEL = "clients.projects.cancel"
    CLIENTS_REPORTS_READ = "clients.reports.read"
    CLIENTS_OVERRIDES_GRANT = "clients.overrides.grant"
    # Phase 5: KOPI BUKA TUTUP operations (docs/phase-5/DESIGN.md section 9).
    KOPI_CATALOG_READ = "kopi.catalog.read"
    KOPI_CATALOG_MANAGE = "kopi.catalog.manage"
    KOPI_COSTS_READ = "kopi.costs.read"
    KOPI_INVENTORY_RECORD = "kopi.inventory.record"
    KOPI_INVENTORY_APPROVE = "kopi.inventory.approve"
    KOPI_ORDERS_READ = "kopi.orders.read"
    KOPI_ORDERS_MANAGE = "kopi.orders.manage"
    KOPI_CUSTOMERS_READ = "kopi.customers.read"
    KOPI_DISCOUNTS_APPROVE = "kopi.discounts.approve"
    KOPI_REFUNDS_REQUEST = "kopi.refunds.request"
    KOPI_REFUNDS_APPROVE = "kopi.refunds.approve"
    KOPI_CASH_RECORD = "kopi.cash.record"
    KOPI_DAYCLOSE_MANAGE = "kopi.dayclose.manage"
    KOPI_PAYOUTS_RECORD = "kopi.payouts.record"
    KOPI_REPORTS_READ = "kopi.reports.read"
    # Phase 6: evaluations, insights and controlled autonomy (docs/phase-6/DESIGN.md section 9). All GLOBAL.
    INSIGHTS_READ = "insights.read"
    INSIGHTS_MANAGE = "insights.manage"
    AGENT_EVALS_READ = "agent_evals.read"
    AGENT_EVALS_RUN = "agent_evals.run"
    AUTOMATIONS_READ = "automations.read"
    AUTOMATIONS_ACTIVATE = "automations.activate"
    AUTOMATIONS_STOP = "automations.stop"
    # Phase 9: money of the company over its units (docs/phase-9/DESIGN.md section 8).
    FINANCE_READ = "finance.read"
    FINANCE_EXPENSES_RECORD = "finance.expenses.record"
    FINANCE_EXPENSES_APPROVE = "finance.expenses.approve"
    FINANCE_PERIODS_CLOSE = "finance.periods.close"
    KNOWLEDGE_READ = "knowledge.read"
    KNOWLEDGE_EDIT = "knowledge.edit"
    KNOWLEDGE_APPROVE = "knowledge.approve"
    PRIVACY_MANAGE = "privacy.manage"
    SYSTEM_HEALTH_READ = "system.health.read"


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
            PermissionDefinition(
                Permission.STOCK_VIDEOS_GENERATE,
                PermissionScope.BUSINESS_UNIT,
                "Create, revise and finalize AI-generated videos (spends the video budget).",
            ),
            PermissionDefinition(
                Permission.STOCK_VIDEOS_RAISE_LIMIT,
                PermissionScope.BUSINESS_UNIT,
                "Let one video cost more than the limit per video (requires recent MFA).",
            ),
            PermissionDefinition(
                Permission.SOCIAL_PUBLICATIONS_APPROVE,
                PermissionScope.BUSINESS_UNIT,
                "Approve what is published on a social media account of a business unit.",
            ),
            PermissionDefinition(
                Permission.MARKETING_READ,
                PermissionScope.BUSINESS_UNIT,
                "View the content calendar, posts, campaigns and how posts did.",
            ),
            PermissionDefinition(
                Permission.MARKETING_EDIT,
                PermissionScope.BUSINESS_UNIT,
                "Plan posts and campaigns, ask to publish, upload what was approved, record how posts did.",
            ),
            PermissionDefinition(
                Permission.MARKETING_COSTS_READ,
                PermissionScope.BUSINESS_UNIT,
                "View what campaigns cost.",
            ),
            PermissionDefinition(
                Permission.MARKETING_COSTS_RECORD,
                PermissionScope.BUSINESS_UNIT,
                "Record and reverse campaign costs.",
            ),
            *(
                PermissionDefinition(code, PermissionScope.BUSINESS_UNIT, description)
                for code, description in (
                    (
                        Permission.CLIENTS_SUMMARY_READ,
                        "View client project summaries: client display name, titles, videos, deadlines, "
                        "stages and revisions used; no contacts and no money.",
                    ),
                    (
                        Permission.CLIENTS_READ,
                        "View full client records, including contacts, and client projects.",
                    ),
                    (
                        Permission.CLIENTS_EDIT,
                        "Create and edit clients, client projects, videos and milestones.",
                    ),
                    (
                        Permission.CLIENTS_QUOTES_EDIT,
                        "Draft and submit quotes, mark them sent and record the client's answer.",
                    ),
                    (Permission.CLIENTS_QUOTES_APPROVE, "Approve or reject quotes (requires recent MFA)."),
                    (
                        Permission.CLIENTS_RATE_CARD_MANAGE,
                        "Manage the rate card, document profile and bank account "
                        "(activation requires recent MFA).",
                    ),
                    (
                        Permission.CLIENTS_PREVIEWS_DOWNLOAD,
                        "Download watermarked preview copies for clients.",
                    ),
                    (Permission.CLIENTS_INVOICES_READ, "View client invoices, receipts and amounts owed."),
                    (Permission.CLIENTS_INVOICES_ISSUE, "Issue client invoices from accepted quotes."),
                    (
                        Permission.CLIENTS_INVOICES_VOID,
                        "Void client invoices without payments (requires recent MFA).",
                    ),
                    (Permission.CLIENTS_PAYMENTS_RECORD, "Record client payments and upload their proofs."),
                    (
                        Permission.CLIENTS_PAYMENTS_VERIFY,
                        "Verify, reject or reverse payments recorded by someone else (requires recent MFA).",
                    ),
                    (
                        Permission.CLIENTS_REFUNDS_REQUEST,
                        "Request refunds for cancelled projects and record transfers.",
                    ),
                    (
                        Permission.CLIENTS_REFUNDS_APPROVE,
                        "Approve or reject refunds before money is sent (requires recent MFA).",
                    ),
                    (Permission.CLIENTS_PROJECTS_CANCEL, "Cancel client projects (requires recent MFA)."),
                    (
                        Permission.CLIENTS_REPORTS_READ,
                        "View receivables, cash in/out and quote pipeline reports.",
                    ),
                    (
                        Permission.CLIENTS_OVERRIDES_GRANT,
                        "Grant one-time overrides of the production, revision and delivery gates "
                        "(requires recent MFA).",
                    ),
                    (
                        Permission.KOPI_CATALOG_READ,
                        "View kopi products, selling prices, recipe quantities, items, channels and stock "
                        "quantities; no costs.",
                    ),
                    (
                        Permission.KOPI_CATALOG_MANAGE,
                        "Manage kopi products, prices, recipes, items, channels, fees, promos, the discount "
                        "policy and suppliers.",
                    ),
                    (
                        Permission.KOPI_COSTS_READ,
                        "View kopi unit costs, stock values, cost of goods, margins and cost previews.",
                    ),
                    (
                        Permission.KOPI_INVENTORY_RECORD,
                        "Record goods received, waste and production batches, and submit stock counts.",
                    ),
                    (
                        Permission.KOPI_INVENTORY_APPROVE,
                        "Approve or reject stock counts submitted by someone else (requires recent MFA).",
                    ),
                    (Permission.KOPI_ORDERS_READ, "View kopi orders and their payments."),
                    (
                        Permission.KOPI_ORDERS_MANAGE,
                        "Create, confirm, fulfil and cancel kopi orders; record and reverse payments.",
                    ),
                    (Permission.KOPI_CUSTOMERS_READ, "View kopi customer contact details."),
                    (
                        Permission.KOPI_DISCOUNTS_APPROVE,
                        "Approve or reject discounts above the policy limit (requires recent MFA).",
                    ),
                    (Permission.KOPI_REFUNDS_REQUEST, "Request, complete and cancel kopi refunds."),
                    (
                        Permission.KOPI_REFUNDS_APPROVE,
                        "Approve or reject kopi refunds before money is returned (requires recent MFA).",
                    ),
                    (Permission.KOPI_CASH_RECORD, "Record the opening float and cash paid from the drawer."),
                    (
                        Permission.KOPI_DAYCLOSE_MANAGE,
                        "Close business days (requires recent MFA) and record Owner deposits and drawings.",
                    ),
                    (Permission.KOPI_PAYOUTS_RECORD, "Record marketplace payouts."),
                    (
                        Permission.KOPI_REPORTS_READ,
                        "View kopi daily and period reports, valued stock cards and CSV exports.",
                    ),
                )
            ),
            *(
                PermissionDefinition(code, PermissionScope.GLOBAL, description)
                for code, description in (
                    (
                        Permission.INSIGHTS_READ,
                        "View the three businesses together, with their results and recommendations.",
                    ),
                    (
                        Permission.INSIGHTS_MANAGE,
                        "Dismiss or postpone recommendations and turn them into draft tasks.",
                    ),
                    (
                        Permission.AGENT_EVALS_READ,
                        "View evaluations of the AI agent, their case results and how drafts were rated.",
                    ),
                    (
                        Permission.AGENT_EVALS_RUN,
                        "Start and cancel evaluations of the AI agent (they may cost money).",
                    ),
                    (Permission.AUTOMATIONS_READ, "View automations, their schedules and their runs."),
                    (
                        Permission.AUTOMATIONS_ACTIVATE,
                        "Turn an automation on, resume it and change its schedule and limits.",
                    ),
                    (Permission.AUTOMATIONS_STOP, "Stop one automation or all of them at once."),
                )
            ),
            *(
                PermissionDefinition(code, PermissionScope.BUSINESS_UNIT, description)
                for code, description in (
                    (Permission.FINANCE_READ, "View costs, bills, results, cash flow and receivables."),
                    (Permission.FINANCE_EXPENSES_RECORD, "Record costs, pay bills and take costs back."),
                    (
                        Permission.FINANCE_EXPENSES_APPROVE,
                        "Approve or decline a cost above the limit that another person recorded.",
                    ),
                )
            ),
            PermissionDefinition(
                Permission.FINANCE_PERIODS_CLOSE,
                PermissionScope.GLOBAL,
                "Lock a month of the company for new costs.",
            ),
            PermissionDefinition(
                Permission.PRIVACY_MANAGE,
                PermissionScope.GLOBAL,
                "Answer a person's request about their data: a copy, a correction or an erasure.",
            ),
            PermissionDefinition(
                Permission.SYSTEM_HEALTH_READ,
                PermissionScope.GLOBAL,
                "See whether every part of the system runs, and when the last backup was made.",
            ),
            *(
                PermissionDefinition(code, PermissionScope.BUSINESS_UNIT, description)
                for code, description in (
                    (Permission.KNOWLEDGE_READ, "Read and search the documents that are in force."),
                    (Permission.KNOWLEDGE_EDIT, "Write documents and send them in for approval."),
                    (
                        Permission.KNOWLEDGE_APPROVE,
                        "Approve a document another person wrote, or take one out of use.",
                    ),
                )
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


# Phase 6: the Owner alone sees the three businesses together, spends on evaluations and lets work run by
# itself; an Administrator may watch and stop it.
_AUTONOMY_OWNER_ONLY = frozenset(
    {
        Permission.INSIGHTS_READ,
        Permission.INSIGHTS_MANAGE,
        Permission.AGENT_EVALS_RUN,
        Permission.AUTOMATIONS_ACTIVATE,
    }
)
_AUTONOMY_OBSERVER = frozenset({Permission.AGENT_EVALS_READ, Permission.AUTOMATIONS_READ})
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
        # Phase 9: whoever does the work writes down how; an Owner or Administrator approves it.
        Permission.KNOWLEDGE_READ,
        Permission.KNOWLEDGE_EDIT,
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
# Phase 7: making videos.
_STOCK_WORKER = frozenset(
    {
        Permission.STOCK_READ,
        Permission.STOCK_EDIT,
        Permission.STOCK_ROYALTIES_READ,
        Permission.STOCK_ROYALTIES_IMPORT,
        Permission.STOCK_VIDEOS_GENERATE,
    }
)
_STOCK_FINANCE = frozenset({Permission.STOCK_ROYALTIES_READ, Permission.STOCK_ROYALTIES_APPROVE})
_STOCK_VIEWER = frozenset({Permission.STOCK_READ, Permission.STOCK_ROYALTIES_READ})
# Phase 4: client data and money belong to Sales/CS, Finance and the Owner (docs/phase-4/DESIGN.md section 9).
_CLIENTS_ALL = frozenset(p for p in Permission if p.value.startswith("clients."))
_CLIENTS_SUMMARY = frozenset({Permission.CLIENTS_SUMMARY_READ})
_CLIENTS_SALES = frozenset(
    {
        Permission.CLIENTS_SUMMARY_READ,
        Permission.CLIENTS_READ,
        Permission.CLIENTS_EDIT,
        Permission.CLIENTS_QUOTES_EDIT,
        Permission.CLIENTS_PREVIEWS_DOWNLOAD,
        Permission.CLIENTS_INVOICES_READ,
        Permission.CLIENTS_INVOICES_ISSUE,
        Permission.CLIENTS_PAYMENTS_RECORD,
    }
)
_CLIENTS_FINANCE = frozenset(
    {
        Permission.CLIENTS_SUMMARY_READ,
        Permission.CLIENTS_READ,
        Permission.CLIENTS_INVOICES_READ,
        Permission.CLIENTS_INVOICES_ISSUE,
        Permission.CLIENTS_INVOICES_VOID,
        Permission.CLIENTS_PAYMENTS_RECORD,
        Permission.CLIENTS_PAYMENTS_VERIFY,
        Permission.CLIENTS_REFUNDS_REQUEST,
        Permission.CLIENTS_REPORTS_READ,
    }
)
# Those who make client videos see the project summary and can hand out watermarked previews.
_CLIENTS_PRODUCER = frozenset({Permission.CLIENTS_SUMMARY_READ, Permission.CLIENTS_PREVIEWS_DOWNLOAD})

# Phase 5 (docs/phase-5/DESIGN.md section 9).
_KOPI_ALL = frozenset(p for p in Permission if p.value.startswith("kopi."))
_KOPI_CATALOG = frozenset({Permission.KOPI_CATALOG_READ})
_KOPI_SALES = frozenset(
    {
        Permission.KOPI_CATALOG_READ,
        Permission.KOPI_INVENTORY_RECORD,
        Permission.KOPI_ORDERS_READ,
        Permission.KOPI_ORDERS_MANAGE,
        Permission.KOPI_CUSTOMERS_READ,
        Permission.KOPI_REFUNDS_REQUEST,
        Permission.KOPI_CASH_RECORD,
    }
)
_KOPI_FINANCE = frozenset(
    {
        Permission.KOPI_CATALOG_READ,
        Permission.KOPI_COSTS_READ,
        Permission.KOPI_INVENTORY_APPROVE,
        Permission.KOPI_ORDERS_READ,
        Permission.KOPI_REFUNDS_REQUEST,
        Permission.KOPI_CASH_RECORD,
        Permission.KOPI_DAYCLOSE_MANAGE,
        Permission.KOPI_PAYOUTS_RECORD,
        Permission.KOPI_REPORTS_READ,
    }
)

# Phase 8 (docs/phase-8/DESIGN.md section 7): who writes a post never approves it
# (social.publications.approve); an Administrator sees what campaigns cost and records nothing.
_MARKETING_ALL = frozenset(p for p in Permission if p.value.startswith("marketing."))
_MARKETING_VIEWER = frozenset({Permission.MARKETING_READ})
_MARKETING_FINANCE = frozenset({Permission.MARKETING_COSTS_READ, Permission.MARKETING_COSTS_RECORD})

# Phase 9 (docs/phase-9/DESIGN.md section 8): only the Owner approves a cost above the limit and locks a
# month; an Administrator sees no money of the company.
_FINANCE_ALL = frozenset(p for p in Permission if p.value.startswith("finance."))
_FINANCE_VIEWER = frozenset({Permission.FINANCE_READ})
_FINANCE_WORKER = frozenset({Permission.FINANCE_READ, Permission.FINANCE_EXPENSES_RECORD})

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
                "Configures modules and users; cannot grant privileged roles; sees client summaries only.",
                requires_mfa=True,
                global_only=False,
                privileged=True,
                permissions=(
                    frozenset(Permission)
                    - {Permission.ROLES_ASSIGN_PRIVILEGED, Permission.MARKETING_COSTS_RECORD}
                    - _CLIENTS_ALL
                    - _KOPI_ALL
                    - _FINANCE_ALL
                    - _AUTONOMY_OWNER_ONLY
                    - {Permission.PRIVACY_MANAGE, Permission.STOCK_VIDEOS_RAISE_LIMIT}
                )
                | _CLIENTS_SUMMARY
                | _KOPI_CATALOG,
            ),
            RoleDefinition(
                RoleCode.CREATIVE_OPERATOR,
                "Creative Operator",
                "Manages creative briefs, drafts, assets and revisions.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR | _MEDIA_PRODUCER | _CLIENTS_PRODUCER,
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
                # Phase 10: uploads the photos of the shop; only the Owner and an Administrator confirm the
                # rights.
                permissions=_OPERATOR
                | _MEDIA_VIEWER
                | {Permission.ASSETS_UPLOAD}
                | _KOPI_CATALOG
                | _MARKETING_ALL,
            ),
            RoleDefinition(
                RoleCode.SALES_CS,
                "Sales / Customer Service",
                "Manages leads, orders, clients and customer communication within policy.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=_OPERATOR
                | {Permission.CLIENT_MESSAGES_SEND}
                | _CLIENTS_SALES
                | _KOPI_SALES
                | _MARKETING_VIEWER,
            ),
            RoleDefinition(
                RoleCode.FINANCE,
                "Finance",
                "Views finance records and reports.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=frozenset(
                    {Permission.OFFICE_OVERVIEW_READ, Permission.TASKS_READ, Permission.KNOWLEDGE_READ}
                )
                | _AGENT_OBSERVER
                | _STOCK_FINANCE
                | _CLIENTS_FINANCE
                | _KOPI_FINANCE
                | _MARKETING_FINANCE
                | _FINANCE_WORKER,
            ),
            RoleDefinition(
                RoleCode.VIEWER_AUDITOR,
                "Viewer / Auditor",
                "Read-only access to granted modules and audit summaries.",
                requires_mfa=False,
                global_only=False,
                privileged=False,
                permissions=frozenset(
                    {
                        Permission.OFFICE_OVERVIEW_READ,
                        Permission.TASKS_READ,
                        Permission.AUDIT_READ,
                        Permission.KNOWLEDGE_READ,
                    }
                )
                | _AGENT_OBSERVER
                | _MEDIA_VIEWER
                | _STOCK_VIEWER
                | _CLIENTS_SUMMARY
                | _KOPI_CATALOG
                | _MARKETING_VIEWER
                | _FINANCE_VIEWER
                | _AUTONOMY_OBSERVER,
            ),
        )
    }
)


def permission_scope(permission: Permission) -> PermissionScope:
    return PERMISSIONS[permission].scope


def role_permissions(role: RoleCode) -> frozenset[Permission]:
    return ROLES[role].permissions
