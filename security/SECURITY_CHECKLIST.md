# Security Readiness Checklist

Use this checklist in design reviews, pull requests, staging sign-off, and production go-live. Mark an item complete only when evidence exists (test, configuration, screenshot, scan result, or runbook).

## Identity and access
- [ ] OIDC authentication configured; MFA required for Owner/Admin.
- [ ] Secure, HttpOnly, SameSite session cookies; CSRF defense tested.
- [ ] Session expiry, rotation, revocation, and sign-out verified.
- [ ] RBAC + ABAC enforced server-side on every endpoint and agent tool.
- [ ] Business-unit boundaries tested for cross-unit IDOR.
- [ ] Privileged actions require step-up authentication where appropriate.
- [ ] Default-deny policy; no shared admin credentials for agents/workers.

## Claude API and agent security
- [ ] Anthropic API key is in server-side secret manager only.
- [ ] Model aliases and prompt versions are configuration-controlled and reviewed.
- [ ] Agent tool registry is allowlisted; no generic shell, SQL, filesystem, or arbitrary URL tool.
- [ ] Tool input uses strict schema validation plus domain validation.
- [ ] Tool authorization is checked at execution time, not inferred from model output.
- [ ] Prompt injection tests cover briefs, uploads, knowledge docs, web content, and tool results.
- [ ] External/retrieved content is treated as untrusted data.
- [ ] Max turns, tool calls, runtime, token/cost budget, and concurrency are enforced.
- [ ] Agent delegation depth and loops are bounded.
- [ ] Kill switch tested for individual agent, tool family, integration, and all AI runs.
- [ ] Sensitive data and secrets are excluded/redacted from prompts and telemetry.

## Automations and evaluations
- [ ] Automations create drafts and in-app notices only; the list is code-reviewed and limited to low-risk tools.
- [ ] Only the Owner, with step-up, starts, activates, or renews an automation; consent expires.
- [ ] An automation runs with the permissions its activator holds now, checked again at execution time.
- [ ] The evaluation in force covers the exact provider, model, effort, prompt, and tool schema in use.
- [ ] Real-model evaluations have an approved spending cap; the default is zero.
- [ ] The scheduler holds no AI key, has no egress, and cannot enable an automation through its database role.
- [ ] Automations are switched off before the provider or model is changed.
- [ ] A stopped scheduler raises an alert.

## Human approval and external actions
- [ ] Publishing and scheduling require approval by default.
- [ ] Marketplace submissions require approval by default.
- [ ] Paid ads/spend changes require approval and configured caps.
- [ ] Refunds, payments, discounts, finance posting, deletion, and credential changes require approval.
- [ ] Approval binds to exact payload hash, target account, amount, and expiry.
- [ ] Payload changes invalidate earlier approval.
- [ ] Duplicate requests are blocked by idempotency controls.

## Application and API
- [ ] HTTPS enforced; HSTS configured in production.
- [ ] Strict CORS allowlist and CSP configured.
- [ ] CSRF, XSS, injection, SSRF, IDOR, and mass-assignment tests executed.
- [ ] Parameterized SQL/ORM only; no string-concatenated SQL from model output.
- [ ] Rate limits for login, API, upload, agent runs, and webhooks.
- [ ] Safe error handling; no stack trace, prompt, secret, or token in response.
- [ ] OpenAPI/internal docs access controlled.

## Secrets and integrations
- [ ] All keys/tokens/passwords in secret manager; `.env` ignored by Git.
- [ ] OAuth uses minimum scopes and secure callback/state handling.
- [ ] Tokens encrypted at rest or stored by secret reference; no plaintext in DB/logs.
- [ ] Token expiry, revocation, rotation, and reconnect path tested.
- [ ] Webhook signatures, timestamp, replay protection, and idempotency verified.
- [ ] Only official and authorized provider APIs are used.
- [ ] Provider permissions and app review status documented.

## Data, media, and workers
- [ ] Database/app roles use least privilege.
- [ ] Business-unit scoping enforced in every query/service.
- [ ] Backups encrypted; restore drill completed.
- [ ] Private object storage; no public bucket by default.
- [ ] Upload size/type/magic-byte checks and malware scanning/quarantine configured.
- [ ] Signed URLs are short-lived and scoped.
- [ ] Media workers run non-root, isolated, resource-limited, and without host/Docker socket access.
- [ ] Egress restrictions prevent arbitrary network access and SSRF.
- [ ] FFmpeg/media dependencies are pinned and scanned.

## Finance integrity
- [ ] HPP, margin, fees, and profit computed by deterministic backend services.
- [ ] Money uses NUMERIC/Decimal and explicit currency.
- [ ] Historical HPP inputs are snapshotted.
- [ ] Inventory changes are append-only movements.
- [ ] Posted journals are immutable and balanced.
- [ ] Corrections use reversals/adjustments.
- [ ] Payment status comes from verified provider events or documented reconciliation.

## Observability and release
- [ ] Audit logs cover login/security changes, approvals, tool execution, external actions, and finance posting.
- [ ] Logs redact credentials, PII, and sensitive prompt content.
- [ ] Alerts cover unusual denial patterns, queue buildup, runaway cost, integration failure, and reconciliation anomalies.
- [ ] Dependency, secret, SAST, and container scans pass.
- [ ] Authorization and negative security tests pass in CI.
- [ ] Production runbooks and incident contacts exist.
- [ ] Staging smoke tests and backup/restore evidence approved.
