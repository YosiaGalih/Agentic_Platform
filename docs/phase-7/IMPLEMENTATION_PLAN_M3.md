# Phase 7 M3 — Implementation plan

**Goal:** a person asks to publish a video of the Stock unit, another person approves exactly that file, text and account,
and whoever uploads it by hand gets the file, the text and the page, and records where it went.

**Spec:** `docs/phase-7/DESIGN.md` §5.8 (way A), 8, 9, 11–14 (approved 2026-12-29). No account is connected, no token is
stored and nothing leaves the application by itself: way B is M4 and not approved.

**Execution:** native, test first, one independent review of the whole branch at the end.

## Decisions this plan takes (as built in DESIGN §21)

1. The domain is `app/domains/publishing/`, not a part of `stock/`: Marketing & Social Media will use the same table for
   other units. In M3 the service and the database accept `STOCK_VIDEO` only.
2. **What an approval covers** (`payload_hash`): the publication's id, platform, account name, caption, hashtags, visibility,
   whether the AI label is needed, the file version and its SHA-256. None of these can be changed; a change is a new request.
3. **The account is a name a person types** (`@kopibukatutup`); a table of accounts comes with the connections of M4.
4. **What may be published:** a video asset of the unit whose current version is clean and has a file, not archived, not bound
   to a client's project, rights `CONFIRMED`; every recorded input (music, material of a render) `CONFIRMED` and no client's
   either; a render needs its approval; a simulated final never. Asked at the request, at the approval, when the file is
   handed out, and shown on a published one as "take it down" (not for an asset that was only archived).
5. **AI label:** derived from the material (`derived_ai`), never typed by a person.
6. States `WAITING → APPROVED → PUBLISHED → REMOVED`, beside `DECLINED` and `WITHDRAWN`. One open request per file version,
   platform and account (whatever its capitals or leading "@"); a repeat of a published one is allowed and warned about.
7. The file of an approved publication has its own signed link (`POST /publications/{id}/file-url`) because it is the approved
   version, not whatever the asset holds now. It takes one unit of the same hourly quota.
8. **The post address** is accepted only as `https` on a host of that platform, without credentials or port, and is shown as
   text with a link that opens outside; the server never opens it. A wrong one is corrected on purpose (`CORRECTED`) while the
   post is online, and the history keeps every address.
9. **Text:** emoji are allowed with the joiners they need and only there; every other invisible character is refused. Limits
   2,200 characters with the hashtags, ten hashtags: ours, below what third parties report for both platforms.
10. **Caption drafts** are a queue of their own (`video_captions`), because a finished version takes no steps. One call per
    draft, no correction: asking again is a button. Booked on the version, inside its limit and the day's.
11. `publish_social_post` is not offered in Stock tasks any more, like `send_client_message` in Client Services. The tool list of
    the agent stays, so no prompt changes.

## Tasks

- [x] **T1 — Policy and schema:** permission `social.publications.approve` (Owner, Administrator), matrix test;
  `0011_publications` (`publications`, `publication_transitions`, `video_captions`, notification kind `PUBLICATION_UPDATE`;
  RLS, grants, guards, downgrade); models. Tests: `test_publications_db_security.py`, `test_migrations.py`.
- [x] **T2 — Pure rules:** `platforms.py`, `text.py`, `status.py` (moves, payload hash), `gate.py`. Unit tests.
- [x] **T3 — Service and routes:** request, approve (step-up), decline, withdraw, record, list, detail, file link; notices;
  audit; OpenAPI. Tests: `test_publications.py`, `test_publications_api.py`.
- [x] **T4 — Caption drafts:** `video/captions.py`, director call `CAPTION`, scripted answer, lane, route. Tests with the
  scripted and a fake provider.
- [x] **T5 — Agent:** `publish_social_post` refused in Stock tasks; adversarial test; evaluation cases still true.
- [x] **T6 — Screens:** panel on the video page and on a video asset, form, list for approvers, detail with the five steps,
  approve/decline/withdraw/record on that page. Vitest + E2E.
- [x] **T7 — Docs:** ADR-028, ADR-016 addendum, threat model, runbook, user guide, validation report; `make check`, whole E2E,
  independent review of the branch, one fix pass.
