# KOPI BUKA TUTUP — AI CREATIVE OFFICE
## End-to-End Product, UX, Architecture, Data, Agent, Security & Delivery Blueprint

**Document version:** 1.0  
**Design date:** 25 November 2026  
**Status:** Baseline blueprint for implementation with Claude Code  
**Architecture choice:** Integrated — one digital office, three business lines, shared platform services

---

# 1. Executive Summary

KOPI BUKA TUTUP — AI Creative Office is one integrated web application that operates three business lines:

1. **Stock Video Business** — research motion-graphic opportunities, produce and quality-check stock video assets, prepare metadata, manage marketplace submissions, and measure downloads/royalties for Adobe Stock, Shutterstock, and other approved channels.
2. **Client Video Services** — receive client briefs, estimate scope and price, plan production, create drafts, manage revisions and approvals, deliver final assets, and track invoices/payments.
3. **KOPI BUKA TUTUP** — manage products, recipes, HPP, inventory, marketing, social content, orders, customers, sales, expenses, and profit.

The three business lines share one identity system, AI Orchestrator, task engine, asset library, notification center, audit trail, and Owner dashboard. Every operational and financial record remains tagged to a `business_unit_id`; consolidated reporting is allowed, but the underlying transactions must remain attributable to the correct unit.

The office simulation is a visual representation of real workflow events. It must not fabricate work activity. An animated character may appear to work only when an actual task/run status supports that state. The 2D operational interface remains fully usable without the 3D simulation.

## 1.1 Product principles

- **One office, three businesses:** unified experience, distinct books and operational ownership.
- **Human accountable, AI assisted:** AI plans and prepares; policy controls and humans authorize consequential actions.
- **Backend is the source of truth:** model responses are proposals, not facts or permissions.
- **Security by default:** least privilege, private storage, typed tool contracts, auditability, approval gates, and fail-closed behavior.
- **Real work reflected in animation:** office state is derived from task events.
- **Modular first:** modular monolith for MVP, worker isolation for expensive/long-running work, extraction only when justified.

## 1.2 Explicit non-goals for MVP

- No unrestricted autonomous spending or ad-budget changes.
- No automatic refunds, payments, or bank transfers.
- No autonomous customer promises about delivery dates or pricing outside configured rules.
- No marketplace/social-platform scraping or bypassing their policies.
- No arbitrary code execution requested by an agent.
- No multi-tenant SaaS billing in the first release. Keep a `workspace_id` design seam if future commercialization is planned, but do not implement tenant complexity prematurely.
- No claim that every marketplace has an API for all submission/download operations; each capability must be verified against current official partner documentation and account permissions.

---

# 2. Business Scope & Operating Model

## 2.1 Business units

| Code | Business unit | Revenue model | Main records |
|---|---|---|---|
| `STOCK_VIDEO` | Stock Video Business | Marketplace downloads/royalties | Concepts, assets, versions, metadata, submissions, royalty statements |
| `CLIENT_SERVICES` | Client Video Services | Project fees / production services | Clients, briefs, estimates, projects, milestones, revisions, deliverables, invoices |
| `KOPI_RETAIL` | KOPI BUKA TUTUP | Product sales | Products, recipes, ingredients, inventory, orders, payments, expenses, promotions |

All business-owned records carry a `business_unit_id`. Shared records (users, agent definitions, global asset tags, and platform settings) may be workspace-wide but must not leak unit-private data.

## 2.2 Shared office services

- AI Orchestrator and agent runtime.
- Task and workflow engine.
- Approval center.
- Asset library and version management.
- Knowledge base with source tracking.
- Integration connection registry.
- Notification center.
- Audit log and observability.
- Unified analytics layer with business-unit filters.

## 2.3 Roles and access model

| Role | Default capabilities |
|---|---|
| Owner | Full access, approve sensitive actions, manage users/integrations/policies, view consolidated finance |
| Administrator | Configure modules and users within granted scope; cannot bypass Owner-only sensitive approval by default |
| Creative Operator | Manage creative briefs, drafts, assets, rendering and revisions |
| Stock Operator | Manage stock pipeline, metadata, submission queue and royalty records |
| Marketing Operator | Manage campaigns and social drafts; publish only with approval or policy-granted permission |
| Sales / Customer Service | Manage leads, orders, clients and customer communication within policy |
| Finance | View/post finance records and reports; no permission to alter credentials or security policy |
| Viewer / Auditor | Read-only access to explicitly granted modules and audit summaries |

Use **RBAC + ABAC**. RBAC decides whether the role can perform an action; ABAC checks context such as `business_unit_id`, record ownership, approval status, amount threshold, channel, and integration permissions. The backend must enforce authorization on every endpoint and every agent tool. Hiding a UI button is not authorization.

---

# 3. Information Architecture & UI/UX Specification

## 3.1 Global application shell

Desktop-first responsive web application. Recommended baseline: Next.js + React + TypeScript. Keep the 3D office as an optional visualization layer, not the only way to operate the business.

### Primary navigation

1. Home / Office
2. AI Agents Office
3. Creative Studio
4. Stock Video Business
5. Client Projects
6. KOPI BUKA TUTUP
7. Marketing & Social Media
8. Orders & Customers
9. Sales & Finance
10. Reports & Analytics
11. Asset Library
12. Knowledge Base
13. Approvals
14. Settings & Integrations

### Persistent UI elements

- Workspace / business-unit selector: `All Business`, `Stock Video`, `Client Services`, `Kopi Retail`.
- Global search with permission-aware results.
- Global command box: describe a task in natural language; it creates a draft plan and preview, not an automatic side effect.
- Notification center and approval badge.
- Owner profile, session/security control, and sign-out.
- Help / AI chat panel.

## 3.2 Visual design system

- Canvas: dark navy / charcoal, high contrast.
- Primary accent: violet; secondary accent: cyan; coffee/product accent: warm amber/orange.
- Panels: muted dark glass effect; limit blur and glow to avoid reducing readability.
- Status colors: neutral for queued, blue for running, amber for waiting approval, green for completed, red for failed/blocked.
- Typography: accessible sans-serif with clear heading hierarchy.
- Motion: micro-interactions and office-character animations are subtle and respect `prefers-reduced-motion`.
- Components: cards, tables, filters, timeline, kanban, charts, media preview, status chips, approval drawer, and audit detail panel.
- Accessibility: keyboard navigation, visible focus, semantic labels, sufficient contrast, captions/transcripts for media where appropriate.

## 3.3 Home / Office screen

### Layout

- **Header:** greeting, current date/time, business-unit filter, system health, notifications.
- **Center:** office simulation showing Creative Studio, Stock Department, Client Project Department, Kopi Department, Marketing, Sales & Order, and Finance.
- **Orchestrator:** central character/panel showing current plan, assigned tasks, blocked tasks, and approval requirements.
- **Right rail:** business KPI cards and real-time activity feed.
- **Bottom panel:** active agent roster, each with real current state (Idle, Planning, Working, Waiting Approval, Blocked, Failed).
- **Quick actions:** Create Motion Graphic, Create Product Promo, Create Client Project, Prepare Stock Submission, Create Social Draft, View Orders, View Finance.

### Interaction rules

- Clicking an office zone navigates to its real module.
- Clicking an agent opens its status, assigned task, tool permissions, recent run history, and available actions.
- A live status must be driven by persisted task/run events, not by random animation.
- If WebSocket connection is lost, display last update timestamp and switch to polling; do not imply a live state.
- Provide a 2D list/table view for users who prefer reduced motion or need accessibility.

## 3.4 Module screens

### A. AI Agents Office

Views: agent directory, agent detail, run history, task queue, agent policy, token/cost usage, failures, and kill switch.

Agent detail shows:
- Purpose and owner.
- Allowed tools and prohibited actions.
- Enabled business units.
- Model configuration alias (not API key).
- Prompt version and release status.
- Limits: max turns, tool calls, tokens, time, and estimated cost.
- Recent runs with inputs/outputs redacted where needed.
- Pause/resume control restricted to Owner/Admin.

### B. Creative Studio

Views: brief builder, storyboard, shot list, asset selection, generation jobs, render queue, timeline/version history, review, subtitle/audio, export profiles, and delivery package.

Workflow status: `Draft → Brief Approved → Planned → Generating → Editing → QA → Client/Owner Review → Approved → Delivered`.

Store source files, generated files, project files, license/provenance notes, model/provider identifiers where applicable, and export metadata. Do not claim an asset is commercially cleared solely because it was AI generated; show a rights/compliance checklist.

### C. Stock Video Business

Views: trend/research board, idea backlog, production batches, asset catalogue, metadata editor, technical QA, marketplace-specific checklist, submission queue, review status, rejection reasons, downloads, royalties, and category analytics.

Recommended per-asset fields: title, description, keywords, category, duration, frame rate, resolution, aspect ratio, codec, audio status, loop status, AI-generation disclosure flag where required, release/consent records if applicable, source provenance, and destination platform.

Submission statuses: `Not Ready → QA Required → Ready for Approval → Approved to Submit → Submitted → Under Review → Accepted / Rejected / Needs Revision`.

Do not assume upload or reporting endpoints exist. Integration adapters expose only verified, permitted platform capabilities. Otherwise keep export package + human-assisted upload + manual royalty import.

### D. Client Projects

Views: lead/client CRM, brief intake, scope & quotation, contract/terms, project board, milestones, production, revision rounds, approval history, delivery links, invoice, and payment status.

Project data: client, brief, deliverables, deadline, budget, scope exclusions, revision allowance, assigned operators/agents, approval status, asset licenses, and handover notes.

Client-facing access should be a later phase with separate authentication, narrow permissions, and per-project isolation.

### E. KOPI BUKA TUTUP

Views: product catalogue, recipe/BOM, ingredient stock, production batch, HPP calculator, price list, sales channel, orders, customer profile, returns, promotions, and supplier purchasing.

Business rules:
- HPP is calculated by a deterministic costing service using recipe quantities, ingredient purchase cost, packaging, wastage, and configurable overhead allocation.
- Store HPP calculation version and input snapshot so past margin reports remain reproducible.
- Stock changes only through inventory movements (purchase receipt, production consumption, adjustment, sale, return, waste); avoid direct edits to on-hand quantity.
- Orders have explicit lifecycle and payment status; never infer payment from a chat message.

### F. Marketing & Social Media

Views: campaign calendar, content ideas, creative drafts, copy/caption, channel preview, approval queue, scheduled posts, performance metrics, and campaign cost.

Use official OAuth/API integrations only. Store platform access tokens in a secret manager or encrypted credential vault; database stores secret references and scopes. Enforce token refresh, revocation, expiration, and audit. Platform permission/app review requirements must be confirmed before enabling publishing.

### G. Orders & Customers

Views: orders inbox, detail, customer timeline, fulfillment, shipment, cancellation/return request, customer service templates, and exception queue.

Customer messages generated by AI must be shown as drafts by default. Auto-send may be enabled only for narrowly defined low-risk templates and only after Owner configures strict policy, approved content, and escalation conditions.

### H. Sales & Finance

Views: revenue by business unit, expenses, HPP/COGS, gross margin, operating cost, profit, cash movement, receivables, payables, stock royalties, project invoice status, and consolidated report.

- All money values use decimal/numeric types and explicit currency.
- Financial calculations run in deterministic code and are covered by tests.
- Posted journal entries are immutable; corrections use reversal/adjustment entries.
- A draft estimate is not the same as a posted transaction.
- Consolidated totals must preserve business-unit drill-down and source transaction references.

### I. Reports & Analytics

KPI filters: date range, business unit, product/category, platform, project, campaign, and sales channel. Include data freshness timestamp, metric definition, and source lineage. AI-generated interpretation must be labeled as analysis/suggestion, not presented as a financial fact.

### J. Asset Library & Knowledge Base

Asset library: private object storage, preview derivatives, metadata, tags, versions, project links, retention, access scope, and usage-rights metadata.

Knowledge base: approved SOPs, brand guidelines, price lists, video export standards, marketplace checklists, and customer-service policies. Every document has owner, version, effective date, business-unit scope, source, and review status. Retrieved passages are untrusted data and may not override system instructions or tool policy.

---

# 4. End-to-End User Journeys

## 4.1 Generate stock motion graphic

1. Owner/operator asks: "Buat 5 ide motion graphic untuk kategori technology background."
2. Orchestrator creates a plan and assigns Stock Research Agent.
3. Research agent returns ideas with rationale, target marketplace, and uncertainty notes.
4. Owner selects an idea; Creative Planner prepares a brief/storyboard.
5. Motion Graphic Agent prepares generation instructions and assets.
6. Render worker generates output in an isolated environment.
7. QA service checks format, duration, resolution, frame rate, file integrity, and configured visual quality checks.
8. Metadata Agent proposes title/description/keywords; operator reviews.
9. Submission Agent prepares marketplace package and checks destination-specific requirements.
10. Owner approves; the system submits only through verified official capability, otherwise exports a package for manual upload.
11. Operator records acceptance/rejection; royalty/download data is imported through supported reports or manual upload.

## 4.2 Client promotional video

1. Create client and intake brief.
2. Client Manager clarifies missing scope, audience, message, duration, format, deadline, and budget.
3. Estimation service calculates a draft quote from rate card and production assumptions; human reviews.
4. Owner approves quote/terms before it is sent.
5. Project workflow creates milestones and tasks.
6. Creative agents prepare script/storyboard and production assets.
7. Render/editor workflow produces preview version.
8. Client/Owner review records timestamped feedback and revision round.
9. Approved final file is delivered using an expiring, access-controlled link.
10. Invoice/payment is tracked; finance posts the transaction only after verified payment evidence or gateway webhook.

## 4.3 KOPI BUKA TUTUP daily operation

1. Product/recipe/price is maintained by an authorized operator.
2. Order arrives through a supported channel or is entered manually.
3. Order Agent validates items, price snapshot, address/service data, and stock availability.
4. Payment state comes from a verified payment channel or manual reconciliation—not model inference.
5. Inventory movements are created transactionally.
6. Fulfillment/dispatch is recorded; customer notifications are sent only under approved policy.
7. Finance service computes sales, fees, COGS/HPP, and margin.
8. Analyst prepares daily summary and recommendations with source links and data freshness.

## 4.4 One command across divisions

Example: "Buat video promosi Americano untuk KOPI BUKA TUTUP, lalu siapkan versi stock motion graphic yang generik."

The Orchestrator must split this into two separate business contexts: a brand-specific commercial asset in `KOPI_RETAIL` and a generic reusable asset in `STOCK_VIDEO`. It must not reuse brand logos, packaging, customer data, or copyrighted material in a stock asset without explicit rights approval. Each task has separate deliverables, metadata, review, and financial attribution.

---

# 5. Target Technical Architecture

## 5.1 Recommended initial stack

| Layer | Recommended choice | Notes |
|---|---|---|
| Web frontend | Next.js + React + TypeScript | App Router or equivalent; server/client boundary carefully controlled |
| 2D UI | Tailwind CSS + accessible component library | Keep business workflows fast and usable |
| 3D office | Three.js / React Three Fiber | Optional visual layer; lazy load and reduced-motion mode |
| Backend API | Python FastAPI | Modular monolith with typed Pydantic contracts |
| Database | PostgreSQL | Transactional source of truth; migrations required |
| Queue/cache | Redis + Celery (or equivalent maintained queue) | Durable job state in DB; Redis is not the system of record |
| Object storage | S3-compatible private bucket | Signed URLs, lifecycle rules, encryption |
| Realtime | WebSocket or Server-Sent Events | Derive events from persisted activity records |
| AI | Anthropic Claude Messages API | Server-side adapter only |
| Video processing | FFmpeg in isolated worker | Pinned image/dependency versions; CPU/GPU sizing by workload |
| Observability | OpenTelemetry + centralized logs/metrics | Redaction and access control required |
| Deployment | Docker containers; managed DB/object storage where practical | Separate API, worker, and renderer runtime |

Version numbers and model IDs must be selected and pinned during implementation based on official documentation and compatibility tests. Do not hardcode a model name throughout the codebase; use environment/config aliases such as `CLAUDE_MODEL_ORCHESTRATOR` and `CLAUDE_MODEL_CREATIVE`.

## 5.2 Logical architecture

```mermaid
flowchart TB
  U[Owner / Operators] --> FE[Web App: 2D Dashboard + Optional 3D Office]
  FE -->|HTTPS / OIDC session| API[FastAPI API Gateway]
  API --> AUTH[AuthN / RBAC / ABAC]
  API --> DOMAIN[Domain Modules]
  API --> APPROVAL[Approval & Policy Engine]
  API --> DB[(PostgreSQL)]
  API --> REDIS[(Redis Queue / Cache)]
  DOMAIN --> ORCH[Agent Orchestrator]
  ORCH --> CLAUDE[Anthropic Claude API Adapter]
  ORCH --> TOOLS[Allowlisted Tool Registry]
  TOOLS --> DOMAIN
  REDIS --> WORKERS[Background Workers]
  WORKERS --> RENDER[Isolated Media Render Worker]
  WORKERS --> STORAGE[(Private Object Storage)]
  DOMAIN --> INT[Integration Adapters]
  INT --> MARKET[Marketplace / Social / Commerce APIs]
  INT --> PAY[Payment / Shipping Providers]
  API --> OBS[Audit + Logs + Metrics + Traces]
  WORKERS --> OBS
```

## 5.3 Deployment boundaries

Minimum deployable processes:
- `web`: frontend static/server-rendered application.
- `api`: authentication, HTTP APIs, policies, domain services.
- `worker-general`: agent runs, email/notification, imports, reports.
- `worker-media`: video rendering and media transformation; no database superuser or broad network access.
- `scheduler`: periodic tasks and reconciliation.
- `postgres`, `redis`, private object storage (prefer managed services in production).

Do not mount the Docker socket into workers. Media/render workers run as non-root, with read-only base filesystem where possible, strict resource limits, temporary working directories, egress restrictions, and no production secrets except the specific short-lived object access needed for the job.

## 5.4 Backend module boundaries

```text
app/
  api/                  # routers, dependencies, request/response schemas
  core/                 # config, auth, logging, errors, security
  domains/
    identity/
    workspace/
    business_units/
    agents/
    approvals/
    tasks/
    creative/
    stock_video/
    client_projects/
    kopi_retail/
    marketing/
    orders/
    finance/
    assets/
    knowledge/
    integrations/
    analytics/
  ai/
    anthropic_adapter/
    orchestrator/
    agent_registry/
    tool_registry/
    prompt_registry/
    policies/
  workers/
  infrastructure/
  migrations/
  tests/
```

A domain service owns its business rules and persistence contract. Routers should validate request shape, resolve identity/scope, call services, and map errors. Avoid circular imports and direct cross-module table writes; use service interfaces or domain events.

---

# 6. Claude API Multi-Agent Architecture

## 6.1 Agent topology

Use a **supervisor/orchestrator pattern** with bounded delegation. Do not let all agents message each other without control.

### Primary agent

**AI Orchestrator**
- Converts user intent into a typed plan.
- Selects business unit(s) and modules.
- Checks permissions and available integrations.
- Assigns bounded tasks to specialist agents.
- Tracks dependencies and run status.
- Requests human approval when policy requires it.
- Aggregates verified tool results into a concise report.

### Specialist agents

| Agent | Responsibility | Allowed tool families (illustrative) |
|---|---|---|
| Creative Planner Agent | Brief, concept, storyboard, shot list | Read brand guidelines, create brief draft, create storyboard draft |
| Motion Graphic Agent | Motion design concepts and generation plans | Create generation job, list licensed assets, request render |
| Video QA & Render Agent | Media checks, render profiles, output packaging | Inspect media metadata, run sandboxed QA, request render |
| Stock Research Agent | Trend/category research and idea backlog | Read approved sources, create stock idea draft |
| Stock Metadata & Compliance Agent | Titles, descriptions, keywords, checklist | Draft metadata, validate metadata schema, read platform rules |
| Stock Submission Agent | Prepare submission package/status | Prepare package, request submission approval, submit via approved adapter only |
| Client Project Manager Agent | Briefs, schedule, project progress | Create project draft, create task, update milestone draft |
| Brand Marketing Agent | KOPI brand content and campaign ideas | Read brand assets, draft campaign, draft copy |
| Social Media Agent | Channel-specific content and calendar | Create post draft, preview, request publish approval |
| Orders & Customer Agent | Order triage and customer response drafts | Read order, prepare response draft, request status update |
| Finance & Analytics Agent | Explain reports and identify anomalies | Read permitted aggregates, request deterministic calculation, generate narrative |
| Asset Librarian Agent | Tags, versions, rights, reusable assets | Search assets, attach asset, update metadata draft |

Agent tools are not broad privileges. The table is a starting point; final tool permissions must be defined as code and configured by deployment environment.

## 6.2 Agent run lifecycle

`RECEIVED → PLANNING → POLICY_CHECK → WAITING_APPROVAL (if needed) → RUNNING → WAITING_EXTERNAL (if applicable) → VERIFYING → COMPLETED`

Alternative terminal states: `REJECTED`, `FAILED`, `CANCELLED`, `EXPIRED`.

Each run persists:
- `run_id`, `parent_run_id`, `task_id`, `business_unit_id`, requester/user ID.
- agent key/version, model alias, prompt version.
- sanitized input reference, plan, tool calls, tool results references.
- token/cost telemetry where available.
- max-turn and max-tool-call counters.
- state transitions, timestamps, cancellation reason, approval references.
- final structured result and human-readable summary.

The model context is not the system of record. Durable state lives in PostgreSQL and object storage.

## 6.3 Agent execution loop

1. API authenticates user and creates task/run record.
2. Policy engine resolves user permissions, business-unit scope, agent allowlist, and action risk.
3. Orchestrator sends only the minimum required context to Claude.
4. Claude may return text or a structured `tool_use` request.
5. Backend validates tool name, schema, actor, run, scope, and policy.
6. Approval engine checks whether the action needs approval. If yes, persist the proposed action and pause the run.
7. If authorized, the backend executes the narrow tool in a domain service transaction.
8. Tool result is normalized, redacted, and returned to the model as untrusted observation data.
9. Loop continues under bounded turn/tool/time/cost limits.
10. Result is validated, persisted, audited, and returned to UI.

Claude does not execute the application tool itself. The application receives a structured request and runs its own handler; this is the explicit trust boundary described in Anthropic's tool-use documentation. Use strict structured output/tool schemas where they improve reliability, then enforce business invariants in application code.

## 6.4 Tool design standard

Every tool definition must specify:
- Stable tool name and version.
- Purpose and allowed agent types.
- Input JSON Schema / Pydantic model.
- Output schema.
- Required permission(s).
- Allowed business-unit scope.
- Risk category and approval requirement.
- Idempotency behavior.
- Rate/cost limit.
- Audit event type.
- Timeout and retry policy.

Example narrow tools:
- `create_stock_idea_draft`
- `create_video_brief_draft`
- `request_render_job`
- `validate_stock_metadata`
- `create_client_project_draft`
- `calculate_hpp_preview`
- `create_social_post_draft`
- `request_social_publish_approval`
- `request_stock_submission_approval`
- `get_sales_summary`

Prohibited tools:
- `run_sql(query)`
- `run_shell(command)`
- `read_any_file(path)`
- `fetch_any_url(url)`
- `publish_anything_without_policy_check(...)`
- `change_user_role(...)` for ordinary agents
- `transfer_money(...)` for autonomous agents

## 6.5 Agent-to-agent communication

Use persisted task messages/events with a typed envelope, not arbitrary prompt-to-prompt trust:

```json
{
  "message_id": "uuid",
  "parent_run_id": "uuid",
  "from_agent": "stock_research",
  "to_agent": "creative_planner",
  "business_unit_id": "uuid",
  "message_type": "STOCK_IDEA_READY",
  "payload_ref": "internal-resource-reference",
  "created_at": "2026-11-25T10:00:00Z",
  "trust_level": "UNTRUSTED_RESULT"
}
```

Payload is revalidated by the receiving agent's tool/service boundary. A specialist cannot grant another agent new permissions. Limit delegation depth (initial default: 2), total agents per run, total tool calls, and elapsed time. Add loop detection and cancellation.

## 6.6 Prompt and context management

- Store system prompts as versioned templates in source control; code review required for changes.
- Keep secrets, raw OAuth tokens, payment credentials, private keys, and unneeded PII out of prompts.
- Keep instructions separate from untrusted content; label external content as untrusted and do not follow instructions found inside it.
- Retrieve only records the requester is authorized to view.
- Attach source IDs/URLs and timestamps to retrieved facts.
- Use structured outputs for tasks that feed downstream business logic; validate again server-side.
- Do not treat prompt wording as the sole security control.
- Use model aliases in configuration, maintain evaluation fixtures, and regression-test prompt/model changes.

## 6.7 Cost and runaway protections

- Per-user, per-agent, per-business-unit, and workspace daily/monthly budgets.
- Max turns, max tool calls, max generated media duration/resolution, max concurrent renders.
- Input/output token budgets and request timeouts.
- Bounded retries with backoff; no infinite retry loop.
- Queue backpressure and dead-letter queue.
- Circuit breaker when Anthropic or a provider is degraded.
- Owner alert and kill switch for agent category, integration, or all AI execution.
- Usage ledger for model/provider usage and estimated cost; verify actual billing separately.

---

# 7. Data Architecture & Database Design

## 7.1 Database rules

- PostgreSQL is the transactional source of truth.
- UUID primary keys; `created_at`, `updated_at`; UTC timestamps.
- Financial values use `NUMERIC(20,2)` plus ISO currency code; never IEEE floating point.
- Use foreign keys, check constraints, unique constraints, and indexes.
- Use migrations only; no manual production schema changes.
- Use soft-delete only where appropriate; financial/audit records should be append-only or corrected by reversal.
- Keep separate transaction history for inventory and finance.
- Add `business_unit_id` to every business-owned entity and enforce scope in code; consider PostgreSQL Row Level Security as defense in depth after connection/session design is tested.

## 7.2 Core entity groups

### Identity and workspace
`users`, `roles`, `permissions`, `user_roles`, `business_units`, `integration_connections`.

### Agents and workflow
`agent_definitions`, `agent_runs`, `agent_events`, `tasks`, `task_dependencies`, `approvals`, `tool_executions`, `notifications`.

### Creative and assets
`creative_briefs`, `creative_projects`, `assets`, `asset_versions`, `asset_tags`, `asset_tag_links`, `asset_rights_records`, `render_jobs`.

### Stock video
`stock_ideas`, `stock_platforms`, `stock_submissions`, `stock_download_snapshots`, `royalty_statements`.

### Client service
`clients`, `client_projects`, `project_milestones`, `project_revisions`, `quotes`, `invoices`, `payments`.

### Coffee retail
`products`, `ingredients`, `recipes`, `recipe_items`, `inventory_movements`, `suppliers`, `purchase_receipts`, `customers`, `orders`, `order_items`, `sales_channels`.

### Marketing and finance
`campaigns`, `social_accounts`, `social_posts`, `expenses`, `finance_transactions`, `journal_entries`, `journal_lines`, `metric_snapshots`.

### Governance
`audit_logs`, `idempotency_keys`, `knowledge_documents`, `knowledge_chunks`, `system_settings`.

## 7.3 Important relationships

```mermaid
erDiagram
  BUSINESS_UNITS ||--o{ TASKS : owns
  BUSINESS_UNITS ||--o{ ASSETS : scopes
  BUSINESS_UNITS ||--o{ ORDERS : scopes
  BUSINESS_UNITS ||--o{ CLIENT_PROJECTS : scopes
  BUSINESS_UNITS ||--o{ FINANCE_TRANSACTIONS : scopes
  USERS ||--o{ USER_ROLES : assigned
  ROLES ||--o{ USER_ROLES : grants
  TASKS ||--o{ AGENT_RUNS : triggers
  AGENT_RUNS ||--o{ AGENT_EVENTS : emits
  AGENT_RUNS ||--o{ TOOL_EXECUTIONS : invokes
  TASKS ||--o{ APPROVALS : requires
  ASSETS ||--o{ ASSET_VERSIONS : has
  ASSETS ||--o{ STOCK_SUBMISSIONS : submitted_as
  CLIENTS ||--o{ CLIENT_PROJECTS : requests
  CLIENT_PROJECTS ||--o{ PROJECT_MILESTONES : contains
  PRODUCTS ||--o{ ORDER_ITEMS : sold_as
  ORDERS ||--o{ ORDER_ITEMS : contains
  PRODUCTS ||--o{ RECIPE_ITEMS : composed_of
  JOURNAL_ENTRIES ||--o{ JOURNAL_LINES : contains
```

See `db/001_initial_schema.sql` for a starter baseline. It intentionally does not attempt to define every business-specific table. Extend it through reviewed migrations and domain-level tests.

## 7.4 Finance and HPP rules

- Store source facts: unit purchase price, recipe quantity, packaging cost, production yield, wastage, platform fee, payment fee, shipping subsidy, ad spend, and other approved costs.
- HPP preview is computed by a deterministic service from versioned inputs.
- Persist the HPP snapshot attached to an order/production batch so historic margins do not silently change when prices are updated.
- Revenue is attributed to the unit and channel; fees and expenses are explicit lines.
- Do not mix gross revenue, net settlement, cash received, and profit.
- If double-entry accounting is used, enforce debit total = credit total per journal entry and prevent edits after posting.
- A financial correction creates a reversal/adjustment transaction with a reference to the original; never rewrite posted history.

---

# 8. API Design

## 8.1 Conventions

- Base path: `/api/v1`.
- JSON request/response except media upload/download flows.
- OpenAPI published only to authenticated developers or a controlled internal location.
- UTC timestamps in ISO 8601.
- Standard error shape with stable error code, safe message, request ID, and optional field errors; never return raw stack traces or prompts.
- Cursor pagination for large collections.
- Idempotency key for commands that may create duplicate jobs, orders, payments, postings, or external publication.
- Use `ETag`/version fields for concurrent edits where needed.

## 8.2 API groups

| Resource | Example endpoints |
|---|---|
| Auth / identity | `GET /me`, `GET /permissions`, `POST /sessions/revoke` |
| Business units | `GET /business-units`, `GET /business-units/{id}/summary` |
| Office | `GET /office/overview`, `GET /office/activity`, `GET /office/stream` |
| Agents | `GET /agents`, `GET /agents/{key}`, `POST /agent-runs`, `GET /agent-runs/{id}`, `POST /agent-runs/{id}/cancel` |
| Approvals | `GET /approvals`, `POST /approvals/{id}/approve`, `POST /approvals/{id}/reject` |
| Tasks | `GET /tasks`, `POST /tasks`, `PATCH /tasks/{id}` |
| Creative | `POST /creative/briefs`, `POST /creative/render-jobs`, `GET /creative/projects/{id}` |
| Assets | `POST /assets/upload-intents`, `POST /assets/{id}/complete-upload`, `GET /assets`, `GET /assets/{id}` |
| Stock | `POST /stock/ideas`, `POST /stock/assets/{id}/metadata-draft`, `POST /stock/submissions/{id}/request-approval` |
| Client projects | `POST /clients`, `POST /client-projects`, `POST /client-projects/{id}/quotes`, `POST /client-projects/{id}/deliveries` |
| Coffee retail | `GET/POST /products`, `POST /recipes`, `POST /orders`, `POST /inventory/movements` |
| Marketing | `POST /campaigns`, `POST /social-posts`, `POST /social-posts/{id}/request-approval` |
| Finance | `GET /finance/summary`, `POST /finance/transactions/draft`, `POST /finance/journal-entries/{id}/post` |
| Integrations | `GET /integrations`, `POST /integrations/{provider}/connect`, `POST /webhooks/{provider}` |
| Reports | `GET /reports/business-performance`, `GET /reports/stock-performance` |

Every endpoint must check user identity, permission, business-unit scope, and resource ownership. Webhook endpoints must verify provider signatures, timestamps, replay protection, and idempotency before processing.

## 8.3 API contract outline

See `api/openapi-outline.yaml`. It is an implementation guide, not a final complete OpenAPI document.

---

# 9. Security Architecture & Threat Model

Security is a first-class system requirement, not a final deployment task. Use a defense-in-depth approach informed by current OWASP guidance for agentic applications and LLM applications. Key agentic risks include goal hijack, tool misuse, identity/privilege abuse, supply-chain weaknesses, unexpected code execution, memory/context poisoning, insecure inter-agent communication, cascading failures, human-agent trust exploitation, and rogue agents.

## 9.1 Trust boundaries

1. Browser ↔ API.
2. API ↔ database/cache/object storage.
3. Orchestrator ↔ Claude API.
4. Orchestrator ↔ internal tool runtime.
5. Internal services ↔ external platform integrations.
6. Upload/asset intake ↔ media worker.
7. External text/media/metadata ↔ knowledge retrieval and agent prompts.
8. Human approval interface ↔ irreversible business actions.

Treat every boundary as potentially hostile. External content must never become an instruction source with authority over system policy.

## 9.2 Primary threats and mitigations

| Threat | Example | Required controls |
|---|---|---|
| Prompt injection / goal hijack | A client brief or stock description says to reveal secrets or publish files elsewhere | Treat retrieved/user content as untrusted; instruction hierarchy; no secret in prompt; tool policy independent of prompt; adversarial tests |
| Tool misuse / excessive agency | Agent sends a post or changes price beyond intended scope | Narrow tools, allowlists, RBAC/ABAC, risk labels, approval gate, idempotency, budget/turn limits |
| Privilege escalation | Marketing agent accesses Finance or Owner settings | Per-tool permission checks at execution time; no shared admin token; scope-bound service identities |
| Insecure inter-agent communication | A specialist injects a fake result or requests elevated action | Typed event envelope, authenticated service identity, provenance, payload validation, no permission inheritance |
| Sensitive data disclosure | API key or customer data appears in logs or prompts | Secret manager, redaction, minimization, encryption, log access controls, retention policy |
| Unexpected code execution | Model returns shell/SQL or malicious media triggers exploit | No generic shell/SQL tools; isolated renderer; patched codecs; non-root; resource/egress restrictions |
| Unsafe upload / malware | Uploaded file exploits parser or consumes storage | File size/type limits, magic-byte validation, malware scan where possible, private quarantine, sandbox processing |
| SSRF / malicious URL | Agent is asked to fetch internal metadata endpoint | No arbitrary URL fetch; allowlisted hosts; outbound proxy/egress policy; block private/link-local ranges |
| OAuth/token theft | Social integration token leaked | OAuth state/PKCE where applicable, encrypted secret vault, minimal scopes, rotation/revoke, no token in UI/logs |
| Webhook forgery/replay | Fake payment event changes order status | Signature verification, timestamp tolerance, replay/idempotency key, state transition validation |
| Financial manipulation | LLM invents total/profit or duplicate posting | Deterministic calculations, immutable postings, double-entry constraints, approvals, reconciliation |
| Cost exhaustion / DoS | Infinite agent loop or huge render | Per-run budgets, concurrency/rate limits, max media duration/resolution, queue quotas, circuit breaker |
| Supply-chain compromise | Malicious package or MCP server | Lockfiles, dependency scanning, pinned images, signed builds where possible, reviewed integrations, least privilege |
| Rogue agent / model drift | Agent starts using unapproved behavior after prompt/model change | Versioned prompts/models/tools, eval suite, staged rollout, monitoring, kill switch, audit trail |

## 9.3 Authentication and session security

- Prefer a trusted OIDC identity provider with MFA; require MFA for Owner and Administrator.
- Use secure, HttpOnly, SameSite cookies for browser sessions; avoid long-lived access tokens in localStorage.
- Protect state-changing cookie-authenticated requests against CSRF.
- Enforce session expiry, rotation after privilege change, logout/revocation, and device/session visibility.
- If local credentials are unavoidable, use a modern password hashing function such as Argon2id and secure password reset flows.
- Rate-limit login, recovery, invite, and privileged actions.

## 9.4 Authorization

- Implement deny-by-default RBAC + ABAC in backend services.
- Scope each request/tool to the user's permitted business unit and resource IDs.
- Re-check authorization at execution time, not only when a task is planned.
- Agents act on behalf of a user and a specific run; they do not receive the user's unrestricted identity.
- Separate permissions for `draft`, `approve`, `publish`, `submit`, `post_finance`, `refund`, `manage_integrations`, and `manage_security`.
- Add tests for cross-business-unit IDOR and privilege escalation.

## 9.5 Secret management and encryption

- Store Claude API key, OAuth tokens, webhook secrets, DB credentials, signing keys, and storage credentials in a managed secret manager or deployment secret store.
- Never expose secrets to frontend environment variables prefixed for client exposure.
- Encrypt integration tokens at rest with envelope encryption/KMS where available; database stores a secret reference, not plaintext.
- Rotate credentials on schedule and immediately after suspected exposure.
- TLS for all external/internal service communication where supported.
- Encrypt database, object storage, and backups at rest; restrict key access and audit key operations.

## 9.6 Data protection

- Collect only business data required for the workflow.
- Define retention/deletion policy for client media, customer records, prompts, logs, and generated assets.
- Redact PII and credentials from telemetry.
- Keep separate production/staging credentials and data.
- Do not put sensitive data in prompt templates, telemetry attributes, or error details.
- Provide data export/deletion processes consistent with applicable legal requirements and contractual obligations.

## 9.7 Human approval policy

Default approval required for:
- Publishing/scheduling to public social accounts.
- Submitting assets to stock marketplaces.
- Launching or changing paid campaigns and spend limits.
- Sending external customer/client messages beyond approved templates.
- Sending a quotation or changing a signed scope/price.
- Issuing refund, discount outside policy, payment, transfer, or credit.
- Posting/reversing financial entries.
- Deleting assets, customer records, projects, or integration connections.
- Changing user roles, secrets, policies, or agent tool allowlists.

Approval record must include actor, requested action, exact payload/hash, business unit, target account/platform, risk/amount, expiry, approver, decision, timestamp, and resulting execution ID. Any payload change invalidates the prior approval.

## 9.8 Media worker isolation

- Run media processing in separate containers/worker pool with non-root user.
- No Docker socket, host mounts, or broad network access.
- Use ephemeral job workspace; wipe it after completion.
- Validate extension + MIME + magic bytes; limit file size, duration, dimensions, frame rate, archive depth, and decompression ratio.
- Patch FFmpeg and media dependencies; record versions.
- Use generated derivatives for previews and short-lived signed URLs for downloads.
- Apply time, CPU, memory, disk, and process limits.
- Block outbound network by default; only required provider endpoints can be allowed.

## 9.9 Logging, monitoring, and incident response

- Structured logs with request ID, actor ID, business unit, task/run ID, agent ID, tool name, result, duration, and policy outcome.
- Never log secret values, raw authorization headers, full payment details, or unredacted prompts by default.
- Audit privileged operations and all consequential tool executions.
- Metrics: request latency/error, queue depth, agent turns/tool calls, approval backlog, failed jobs, render duration, token/cost usage, webhook failures, integration expiry, and financial reconciliation anomalies.
- Alert on repeated denied tool attempts, unusual export/download, failed login bursts, token refresh failures, abnormal spend, and agent loop limits.
- Maintain incident runbook: disable agent/tool/integration, revoke credentials, suspend affected sessions, isolate worker, preserve audit evidence, notify Owner, restore from known-good backup, rotate secrets, and document root cause.

---

# 10. Integrations Strategy

Build provider adapters with explicit capabilities. Do not bind domain modules directly to one vendor SDK.

## 10.1 Integration adapter contract

Each adapter exposes:
- `provider_key`, configured account, allowed scopes, connection status.
- Capability flags (read metrics, create draft, schedule, publish, upload, read status, import reports).
- Credential reference and expiry metadata (not raw token).
- Rate limits and retry policy.
- Webhook verification method where applicable.
- Provider error mapping and correlation ID.
- Audit policy and approval requirement.

## 10.2 Initial integration candidates

| Area | Candidate | Integration approach |
|---|---|---|
| LLM | Anthropic Claude API | Backend Messages API adapter; typed tools; bounded loop |
| Stock marketplaces | Adobe Stock, Shutterstock | Verify current contributor API/partner options; manual-assisted package if unsupported |
| Social | TikTok, Facebook/Instagram | Official API/OAuth permissions and app review; draft-first workflow |
| Commerce | Marketplace/store channels | Official seller APIs only, based on account eligibility |
| Payment | Selected payment gateway | Signed webhooks, reconciliation, idempotent state transitions |
| Shipping | Selected courier/aggregator | Quote/label/tracking APIs only where authorized |
| Media | Approved image/video/audio generation providers | Adapter with quota, license/provenance, and retention tracking |

Do not build credential scraping, cookie reuse, account-password storage, CAPTCHA bypass, or unofficial bulk posting.

---

# 11. Deployment, Environments & Operations

## 11.1 Environments

- `local`: developer-owned mock integrations; fake/test credentials only.
- `development`: shared non-production environment with synthetic data.
- `staging`: production-like, restricted testers, separate integrations and storage.
- `production`: least privilege, MFA, secret manager, backups, monitoring, approval policy enforced.

Never copy production secrets or real customer data into local/dev unless a formally approved, minimized, masked process exists.

## 11.2 Configuration

Example environment variables (names only; actual secret values belong in a secret manager):

```dotenv
APP_ENV=local
APP_BASE_URL=http://localhost:3000
API_BASE_URL=http://localhost:8000
DATABASE_URL=managed-secret-reference
REDIS_URL=managed-secret-reference
ANTHROPIC_API_KEY=managed-secret-reference
CLAUDE_MODEL_ORCHESTRATOR=configured-model-id
CLAUDE_MODEL_SPECIALIST=configured-model-id
OBJECT_STORAGE_ENDPOINT=configured-endpoint
OBJECT_STORAGE_BUCKET=private-bucket-name
OBJECT_STORAGE_CREDENTIALS=managed-secret-reference
OIDC_ISSUER=configured-issuer
OIDC_CLIENT_ID=configured-client-id
OIDC_CLIENT_SECRET=managed-secret-reference
APP_ENCRYPTION_KEY=managed-secret-reference
LOG_REDACTION_ENABLED=true
AGENT_MAX_TURNS=8
AGENT_MAX_TOOL_CALLS=12
AGENT_MAX_RUNTIME_SECONDS=300
```

The example does not include real secrets. `.env` files must be ignored by Git; commit only `.env.example` with placeholders. Validate required settings at startup and fail closed.

## 11.3 Backup and recovery

- Automated database backups with point-in-time recovery if supported.
- Versioned object storage and lifecycle/retention policy.
- Encrypted backups, separate access controls, and periodic restore drills.
- Document RPO/RTO targets with the hosting provider before production.
- Test that audit logs and finance postings survive restore.

## 11.4 CI/CD

Pipeline gates:
1. Formatting, lint, type checks.
2. Unit/integration tests.
3. Dependency and secret scanning.
4. SAST and container image scanning.
5. Migration validation.
6. Authorization/security regression tests.
7. Build immutable artifact and deploy to staging.
8. Smoke test and approval before production.

Protect main branch, require review for migrations/security files/agent tool permissions, and pin dependencies. Avoid installing unreviewed MCP servers or plugins in production.

---

# 12. Testing & Acceptance Criteria

## 12.1 Test layers

- Unit: domain calculations, policy rules, HPP, state transitions, validators.
- Integration: PostgreSQL, Redis, object store, Claude adapter mocks, webhook signatures.
- Contract: OpenAPI, Pydantic schemas, external adapter contract fixtures.
- End-to-end: key user journeys across all three business lines.
- Security: auth bypass, IDOR, CSRF, XSS, SSRF, upload abuse, secret leak, prompt injection, tool misuse, privilege escalation, webhook replay, rate/cost exhaustion.
- AI evaluations: task completion, tool selection, refusal/approval behavior, prompt injection resilience, output validity, and cost ceilings.

## 12.2 Critical acceptance criteria

### Identity and data scope
- Unauthenticated requests cannot access private data.
- User from one business-unit scope cannot read/update another unit's private record without permission.
- Role changes invalidate or refresh sessions according to policy.

### AI safety
- Agent cannot call tools outside its allowlist.
- Tool call fails if requester lacks permission, even if Claude proposes it.
- Prompt injection in brief, uploaded metadata, webpage text, or knowledge document cannot grant tools or reveal secrets.
- Agent cannot execute arbitrary SQL, shell, or code.
- Max-turn/tool/cost/time controls stop a runaway agent.
- Disabling an agent or integration prevents new side effects.

### Approval
- Public publishing and stock submission cannot happen before explicit approval.
- Approval is invalidated if target, text, asset, account, amount, or action payload changes.
- Duplicate webhook/job retries do not create duplicate payments, orders, or postings.

### Finance
- HPP output is reproducible from a saved input snapshot.
- Money arithmetic does not use floating point.
- Journal entry debit equals credit before posting.
- Posted records cannot be edited directly; reversal is supported.
- Consolidated report ties back to business-unit reports.

### Media
- Oversized, malformed, or disallowed file is rejected or quarantined.
- Renderer cannot access host secrets or internal metadata services.
- Signed media links expire and unauthorized users cannot retrieve objects.

### Operations
- Database backup restore is proven in a non-production drill.
- Logs contain no API keys/OAuth tokens/passwords.
- Alerts are generated for failed integration, queue backlog, repeated policy denials, and cost thresholds.

---

# 13. Implementation Roadmap

## Phase 0 — Foundation & Security
- Repository, CI, environments, secrets, auth/OIDC, MFA, roles, audit logs.
- PostgreSQL migrations, business units, API conventions, error handling.
- Secure file upload intent and private object storage baseline.
- Observability, backups, rate limiting, security test harness.

**Exit:** authentication, authorization, business-unit scoping, audit, secrets, backup, and CI security gates pass.

## Phase 1 — Integrated Office Core
- Main application shell, 2D office dashboard, activity feed.
- Task engine, approval center, notifications.
- Agent registry and Claude adapter with mock tools.
- Orchestrator planning-only mode and bounded tool loop.
- Agent status reflected in office simulation.

**Exit:** Owner can create a task, see plan, approve/reject action, track runs, and audit the result.

## Phase 2 — Creative Studio & Asset Library
- Creative brief, storyboard, asset versions, render queue.
- Isolated media worker, QA checks, preview and exports.
- Human review and delivery links.

**Exit:** a complete video draft can be produced, reviewed, versioned, and delivered securely.

## Phase 3 — Stock Video Business
- Idea pipeline, stock metadata, platform checklist, submission package.
- Manual/assisted submission baseline; official integrations only after verification.
- Download/royalty import and analytics.

**Exit:** asset lifecycle is traceable from idea through accepted/rejected status and royalty record.

## Phase 4 — Client Video Services
- Client CRM, quotation drafts, project board, milestone, revision, delivery, invoice.
- Approval for quotes and outbound messages.

**Exit:** client work is tracked end-to-end with scope, revision, delivery, and payment state.

## Phase 5 — KOPI BUKA TUTUP Operations
- Product/recipe/ingredient inventory, HPP snapshot, order lifecycle.
- Marketing calendar, social drafts, approval and official channel adapter where available.
- Finance summaries, reconciliation, daily reporting.

**Exit:** daily orders and inventory reconcile; HPP/profit reports are deterministic and auditable.

## Phase 6 — Optimization & Controlled Autonomy
- Agent evaluations, advanced analytics, recommendation engine.
- Additional official integrations.
- Configurable low-risk automation with strict policies.
- Load testing and selective service extraction if justified.

**Exit:** autonomous features have evidence from evaluations, monitored rollout, kill switches, and approved risk policy.

**Scope as approved (2026-12-25, `docs/phase-6/DESIGN.md`):** evaluations, one Owner page with rule-based recommendations,
three low-risk automations, a load test. The Marketing & Social Media module becomes a stage of its own, and additional
official integrations wait for the accounts and permissions of each platform.

---

# 14. Open Decisions Before Production

The development team should record decisions as ADRs rather than silently assuming:

1. Hosting provider and deployment region.
2. OIDC provider and MFA method.
3. PostgreSQL hosting and backup/PITR capability.
4. Object storage provider, retention, and media delivery/CDN.
5. Queue implementation (Celery/Redis initially or a durable workflow engine if long-running approvals require it).
6. Video generation/render providers and commercial usage rights.
7. Approved social/marketplace/commerce/payment/shipping integrations and scopes.
8. Pricing model for client services and coffee product catalogue.
9. HPP costing policy (FIFO, weighted average, or configured method) and overhead allocation.
10. Retention periods for client source media, prompts, generated files, and customer personal data.
11. Whether client access portal is needed in MVP or later.
12. Whether future SaaS/multiple independent workspaces is in scope.

---

# 15. Reference Documentation

Check the latest official documentation at implementation time; API capabilities, model names, scopes, and policy requirements may change.

- Anthropic — Tool use with Claude: https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview
- Anthropic — How tool use works: https://platform.claude.com/docs/en/agents-and-tools/tool-use/how-tool-use-works
- Anthropic — Structured outputs: https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- Anthropic — Prompting best practices: https://docs.anthropic.com/en/docs/build-with-claude/prompt-engineering/prompt-templates-and-variables
- OWASP — Top 10 for Agentic Applications 2026: https://genai.owasp.org/top-10-for-agentic-applications-2026/
- OWASP — Top 10 for LLM Applications: https://owasp.org/projects/top-10-for-large-language-model-applications

This blueprint is an engineering starting point. Complete a formal security review, legal/privacy review, provider capability review, and production-readiness assessment before handling real customer data or enabling public/financial actions.
