# Phase 8 — Implementation plan

**Goal:** a week of posts planned on one page; each post has its file, text, account and date; another person approves exactly
that; what went online is recorded with its address, its numbers and what the campaign cost.

**Spec:** `docs/phase-8/DESIGN.md` (approved 2026-12-31 with the recommendations of its section 13).

**Execution:** native, test first, one independent review at the end of every milestone and one fix pass. Decisions the spec left
open are numbered here; later ones go to `docs/phase-8/BUILD_RULINGS.md`.

## Global constraints

- No account is connected, no token is stored, nothing leaves the application by itself (ADR-028 holds for every new post).
- No permission outside the table of DESIGN section 7. Money is `numeric(14,2)` rupiah, computed by the database.
- A published text keeps the price it was approved with; the model never writes a price, a figure or a date.
- One migration per milestone (`0012`, `0013`, `0014`), each reversible.

## Decisions

1. **The post points nowhere; the publication points at its post** (`publications.social_post_id`). The state of a post is read from
   its newest publication, so the two can never disagree. None, `DECLINED` or `WITHDRAWN`: the post is a draft again and may change.
   `WAITING`, `APPROVED`, `PUBLISHED`, `REMOVED`: its content is frozen, in the service and by a trigger. Only the planned time may
   still move, until it is online: the approval does not cover the time.
2. **Units** (`publishing/units.py`): `STOCK_VIDEO` reads with `stock.read` and changes with `stock.edit`; `KOPI_RETAIL` with
   `marketing.read` and `marketing.edit`. Client Services is refused. Posts work in both units, so one calendar shows both to who may
   see both. Products, prices, campaigns, costs, brand voice and AI are Kopi's only.
3. **`POST /publications` stays a Stock route** (one video, from the asset page). Kopi publishes from a post, because the price check
   and the promise about people live there.
4. **Files of a publication** are rows (`publication_files`, 1 video or 1–10 photos in order). The hash of a publication without a post
   keeps its old shape, so requests that wait today stay valid; a publication of a post adds its post, files and prices.
5. **A photo goes out as a copy** (`photo_copies`): JPEG, upright, at most 2160 px, white behind transparency, no metadata, made in the
   sandbox and scanned like every output (job `COPY_PHOTO`). The approver sees that copy, the hash covers it, the uploader gets it.
   It is queued when a photo is put in a post. While it is not there the request is refused (`PHOTO_NOT_READY`).
6. **A price** in a text is `{{harga:CODE}}`, the newest base price of an active, priced product of the unit. It is filled when
   approval is asked for; the publication remembers code and amount. A price that changed while it waits or is approved blocks it
   (`PRICE_CHANGED`); once online the price is history and asks for no takedown.
7. **The promise** ("no face or data of a customer without consent") is stored with the request and is required for every post.
8. **Instagram** joins Facebook and TikTok for both units. An address of a profile (one path segment) is not an address of a post.
9. **Handing out the file** needs the unit's edit permission, or `social.publications.approve`, or `assets.download_original` to watch;
   and the unit's edit permission to save it. It is always exactly the publication's file, audited, and takes one unit of the hourly quota.
   The Marketing Operator still cannot open any other original.
10. **An idea** is a post without content (`status = IDEA`): title and one sentence. Making it a draft is one step. A post is discarded,
    never deleted, and can be brought back.
11. **Missed**: the planned time has passed and it is not online. Derived, never stored.

## Milestone 1 — publications for Kopi and photos, calendar and posts

- [x] **T1 Policy and schema.** `marketing.read/edit/costs.read/costs.record` with the matrix test; `0012_marketing_posts`:
  `social_posts`, `social_post_assets`, `photo_copies`, `publication_files` (with the files of today's publications), new columns and
  rules of `publications`, Instagram, job kind `COPY_PHOTO`; models. Tests: `test_marketing_db_security.py`, `test_migrations.py`.
- [x] **T2 Photo copies.** Sandbox step `photo_copy`, `media/photo_copy.py`, worker wiring. Tests: argv, judge, processor, real sandbox
  (orientation, GPS gone, transparency, size).
- [x] **T3 Publishing.** `units.py`, `gate.py`, `prices.py`, `status.py`, `platforms.py`; the service takes a post; files handed out one by
  one. Tests: rules, both units, two people, price changed, order of photos in the hash, old hashes unchanged.
- [x] **T4 Posts.** `domains/marketing/posts.py` + `calendar.py`, `api/v1/marketing_posts.py`. Tests: every state, isolation, denied
  roles, optimistic lock, copy to another platform, races.
- [x] **T5 Screens.** Menu, calendar (week and list), post form with photo picker, publication page for photos and Instagram. Vitest and
  `e2e/phase8.spec.ts` (one Kopi photo post from draft to recorded address, 375 px and wide).

## Milestone 2 — campaigns, costs, numbers, Owner

- [x] **T6 Schema and services.** `0013_marketing_campaigns`: `campaigns`, `expenses`, `post_metrics`; `campaigns.py`, `costs.py`,
  `metrics.py`; API. Tests: reversal, append-only, sales beside costs from the Kopi report functions, isolation, denied roles.
- [x] **T7 Office card, two Owner rules, screens.** `MARKETING_POST_MISSED`, `MARKETING_WEEK_EMPTY`. Vitest and E2E.

## Milestone 3 — brand voice and AI

- [ ] **T8 Tools.** `0014_marketing_ai`: `brand_voices`, who wrote a post; `draft_social_post`, `draft_content_ideas`; prompt
  `orchestrator.v7`; `publish_social_post` and `social_posts.publish` removed; evaluation cases. Tests: allowed, denied, adversarial.
- [ ] **T9 Screens, documents, validation.** Brand voice page, draft notes; ADR-029, threat model, runbook, user guide, validation
  report; whole checks, independent review, one fix pass.

## Review focus

1. A photo sent with GPS or a thumbnail in its metadata: the copy that goes out holds none.
2. A price published while a request waits, or between approval and upload: the uploader is stopped.
3. Two people ask approval for one post at once: one publication, one refusal.
4. A post whose photo is archived, or loses its right, after approval: refused at hand-out, "take it down" once online.
5. A Marketing Operator of Kopi asks for a stock post, a stock asset, or another unit's campaign: the same answer as for nothing.
