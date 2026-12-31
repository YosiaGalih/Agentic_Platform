# Phase 7 M2 — Implementation plan

**Goal:** a person makes, follows, revises, finalises and downloads an automatic video in the browser, and turns a
stock video into a stock item.

**Spec:** `docs/phase-7/DESIGN.md` §5.3, 5.6, 5.7, 8, 9, 11–14 (approved 2026-12-29). The product owner asked on
2026-12-31 to go on with all unfinished features before the decision point of §17 was reached, so M2 is built while
the paid test is still open.

**Execution:** native, test first, one independent review at the end of M2.

## Decisions this plan takes (as built in DESIGN §21)

1. **A final is a row of its own** (`video_finals`), not two more states of a version. "A finished version never
   changes" (guard of 0009) stays true for every role, and one version can become final twice (other music) without
   losing the first. The project carries `FINALIZING` and `FINAL`.
2. **Music is chosen when a video becomes final** and mixed by the finalize job. Changing the music never draws the
   video again. The final file is heard before anybody confirms its rights or publishes it, and "Buka lagi" is free.
3. **The final file is an ordinary asset** (`kind = VIDEO`, `source = AI_GENERATED`, rights `UNCONFIRMED`). Watching,
   downloading, hourly quota, rights decision and audit are those of the Asset Library; no second download route.
4. **Music is recorded as a `version_inputs` row** of the final file, as a render records its inputs, so M3 can ask
   whether the music may still be used.
5. A version whose file was removed by the retention sweep can be **drawn again** without any AI cost. Stopping
   that goes back to READY without a file, not to CANCELLED.
6. Music that belongs to a creative project (a client's material) is refused, whatever its rights say.
7. The stills of a version that stopped and can go on are kept: its review looks at them.

## Tasks

- [x] **T1 — API and pages** (list, create, follow, revise, cancel, retry, watch): commits `84e7305`, `fce62eb`.
- [x] **T2 — Schema `0010_video_finals`:** `video_finals` (+RLS, guard, insert policy, grants);
  `video_projects.status` + `FINALIZING`, `FINAL` with a guard of who moves it; `video_versions.files_removed_at` and
  the two moves it allows; `asset_versions.provenance = GENERATED` with `video_final_id`; `stock_items.origin =
  GENERATED`; media job `FINALIZE_VIDEO`; downgrade. Tests: `test_video_db_security.py`, `test_migrations.py`.
- [x] **T3 — Sandbox step `soundtrack`:** picture copied, one audio file looped or cut to the length, loudness evened,
  fade at the end. Tests: `test_sandbox_soundtrack.py`, one case with the real sandbox.
- [x] **T4 — Finalize:** `video/finals.py` (request, reopen, redraw), `media/video_final.py` (job), notices, audit,
  routes, OpenAPI. Tests: `test_video_finals.py` with the real sandbox.
- [x] **T5 — Stock item from a final video:** `Origin.GENERATED` in the rights gate, `derived_ai`, item creation
  (`SIMULATED_ONLY`, `NOT_FOR_STOCK`). Tests: `test_stock_items.py`, unit table of the gate.
- [x] **T6 — Retention** (DESIGN §14) in `media/purge.py`. Tests: `test_media_purge.py`.
- [x] **T7 — Screens:** final dialog, final panel (watch, download, rights, stock item, reopen), redraw. Vitest + E2E.
- [x] **T8 — What videos cost** on the AI cost page and the owner page, apart from agents.
- [ ] **T9 — Docs, `make check`, whole E2E, independent review, one fix pass.**
