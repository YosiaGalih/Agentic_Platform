# Phase 10 — Implementation plan

**Goal:** requests about personal data are recorded, answered in time and provable; the Owner hears within minutes when a part of the system
stops; a phone's video leaves without its place; the application can be installed on one server with a real login, TLS and daily backups.

**Spec:** `docs/phase-10/DESIGN.md`. **Execution:** native, test first, one independent review after M2 and one after M4, one fix pass each.

## Global constraints

- No permission outside DESIGN section 9. No money figure changes. No paid call, no outside account, no egress that was not there.
- Migrations `0018` (privacy), `0019` (health), `0020` (video copies): reversible, or refusing to go back once an erasure or a copy exists.
- What was erased is written nowhere: not in the audit log, not in the request, not in a log line, not in a notification.
- Every check, alarm and refusal is code with fixed Indonesian sentences. No model is involved anywhere in this phase.

## Decisions

1. **`privacy_requests`**: `id, business_unit_id, subject_kind (KOPI_CUSTOMER|CLIENT), subject_id, kind (SALINAN|PERBAIKAN|HAPUS), received_at, received_via
   (WHATSAPP|TELEPON|EMAIL|DATANG|LAINNYA), identity_checked_at, due_at, status (OPEN|DONE|REFUSED), refusal (NOT_IDENTIFIED|STILL_OPEN|NOT_FOUND|WITHDRAWN), closed_by,
   closed_at, created_by, created_at, version`. `due_at = received_at + 72 h`, held by a CHECK. At most one OPEN row per subject and kind.
2. **Erasure is one transaction** in `privacy/erasure.py`, with one function per subject kind. It needs an OPEN `HAPUS` request whose identity was
   checked, step-up, and no open work. A trigger refuses any later change of an erased row (`erased_at IS NOT NULL`), for every role.
3. **The Kopi order notes** of an erased customer become NULL even on closed dates: `guard_kopi_day_open` lets exactly that change pass (only `note`,
   `updated_at`, `version` differ, the note becomes NULL, and the customer is erased).
4. **The copy** is built by `privacy/copy.py` from named columns, never `SELECT *`; `tests/integration/test_privacy_columns.py` holds the list of every column that may
   hold a person's name or contact, so a new one fails the test until somebody decides about it.
5. **`privacy-reapply`** (CLI) runs the erasures again that the register calls DONE and whose subject is no longer erased (after a restore).
6. **Service heartbeats:** `service_heartbeats(service PK, instance, version, last_seen_at, facts jsonb)`; the media worker writes clamd, sandbox and
   signature age there. The agent worker and scheduler keep their own tables.
7. **Backups and nightly checks** are rows of `system_records(id, kind, ok, finished_at, facts jsonb)`; kinds `BACKUP_DATABASE, BACKUP_STORAGE, RESTORE_DRILL, AUDIT_CHAIN,
   KOPI_STOCK`. `scripts/backup*.sh` write theirs through the database superuser they already use; a failure to write never fails the backup.
8. **Checks are pure functions** of a `Facts` record (`system/checks.py`), used by the page, the banner and the scheduler alike.
9. **Video copies** reuse `photo_copies` renamed in meaning, not in name: a `kind` column (`PHOTO|VIDEO`), job `COPY_VIDEO`. Stream copy, no re-encoding.
10. **Production:** `docker-compose.production.yml` stands alone (no dev service can slip in by a forgotten override). Caddy terminates public TLS, nginx stays
    the policy edge, an internal CA made by `scripts/production-secrets.sh` signs PostgreSQL, Redis and storage. Worker under the profile `ai`.

## Tasks

### M1 — uploads for marketing, personal data
- [x] **T1** `assets.upload` for the Marketing Operator; `privacy.manage`, `system.health.read`; policy matrix, UI gates, role tests.
- [x] **T2** Migration `0018`, models, guards, isolation and database tests; correction of a Kopi customer.
- [x] **T3** `privacy/` service and API: register, list, close, copy, erase; audit without personal data; denied matrix; CLI `privacy-reapply`.
- [x] **T4** Retention: unused proofs after 30 days; customers without an order for two years as a list; Owner rule `PRIVACY_REQUEST_DUE`.
- [x] **T5** Screens, Vitest, `e2e/phase10.spec.ts` part 1.
### M2 — health
- [x] **T6** Migration `0019`, heartbeats, records, checks, nightly verification, notices.
- [x] **T7** Page, banner, Vitest, e2e part 2. Review of M1 and M2, fix pass.
### M3 — video copies and repairs
- [x] **T8** Migration `0020`, sandbox step, job, publishing gate, screens.
- [x] **T9** Repairs: duplicate id in the mapping editor, CLI cost text, one log line per finished paid video, customers table at 375 px, post
  addresses that are profiles, idempotent Knowledge Base creation, cutoff hour during the day, bounded apt step in CI.
### M4 — server package
- [ ] **T10** Keycloak realm and a test of the login against the real thing.
- [ ] **T11** Production compose, internal CA, Caddy, secrets, preflight, backup service.
- [ ] **T12** Dry run in production mode with a browser; runbook written from what was done.
- [ ] **T13** ADR-032…034, threat model, runbooks, guide, whole suite, review, fix pass, validation report, push.
