# Phase 7 — Video Otomatis, M1 (mesin) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.
> Eksekusi: native, seperti Phase 3–6. M1 ditutup dengan satu review independen (Task 8).

**Goal:** Satu naskah yang dimasukkan lewat perintah terminal menjadi video MP4 yang sudah diperiksa, dengan pemecahan adegan
otomatis, perbaikan per adegan, dan batas biaya keras; dapat dicoba gratis dengan mesin simulasi.

**Architecture:** Claude hanya mengisi data adegan bertipe. Worker agent menjalankan langkah AI di jalur sendiri, media worker
menaruh data adegan di spool, dan sandbox tanpa jaringan menggambarnya dengan Skia lalu menyandikannya dengan FFmpeg. Status,
langkah, dan biaya ada di PostgreSQL; tidak ada yang bergantung pada percakapan model.

**Tech Stack:** yang sudah ada, ditambah `skia-python` 144.1 (hanya di sandbox dan tes) dan tujuh berkas font OFL.

**Spec:** `docs/phase-7/DESIGN.md` dan `docs/phase-7/SCENE_FORMAT.md`, disetujui pemilik produk 2026-12-29
("Setujui, mulai M1"). M2 dan M3 direncanakan setelah titik keputusan di DESIGN §17.

## Keputusan rencana

Semuanya mengikat; koreksi dicatat di ledger dan di DESIGN "as built".

1. **Skia tanpa driver grafis.** Wheel `skia-python` 144.1 menuntut `libGL`, `libEGL`, dan `libexpat`. Memasangnya lewat apt
   menyeret Mesa dan LLVM ke sandbox. Sebagai gantinya `backend/docker/relink_skia.py` (stdlib) menghapus tiga pustaka itu dari
   daftar kebutuhan berkas dan menandai fungsinya "weak". Program kita hanya memakai kanvas raster dan font dari memori, jadi
   fungsi itu tidak pernah dipanggil; bila dipanggil, proses anak mati. Terbukti di image slim amd64 (2026-12-29); wheel arm64
   punya bentuk yang sama. Hash wheel diperiksa **sebelum** diubah. Tanpa numpy.
2. **Pembaca `path` juga berjalan di worker agent.** Ia Python murni tanpa kode native, dan umpan balik ke Claude butuh
   kesalahannya. Skia tetap hanya di sandbox. (Mengoreksi kalimat DESIGN §7.)
3. **Pemeriksaan dibagi dua:** `scene/rules.py` memeriksa data (nama, jumlah, simbol berputar, teks di Stock, huruf yang
   tidak ada di font) dan dipakai worker serta sandbox; `scene/measure.py` memeriksa gambar jadi.
4. **Daftar huruf font** (`scene/glyphs.py`) dibuat dari font yang dibundel dan dibandingkan dengan fontnya di tes. Karena
   berupa daftar yang diizinkan, karakter tak terlihat otomatis ditolak.
5. **Satu aliran penyandian.** Program gambar menjalankan dua proses anak yang menggambar gambar bernomor genap dan ganjil;
   induknya menyusun urutannya ke satu FFmpeg lewat pipa. Tidak ada penyambungan berkas (`concat`), jadi larangan di
   `commands.py` tidak dilonggarkan.
6. **Tanda "SIMULASI" digambar program**, bukan ditulis sebagai data adegan, supaya video Stock simulasi pun bertanda walau
   elemen teks dilarang.
7. **`QaStep.audio`** (bawaan `true`): video tanpa musik harus tidak punya aliran suara sama sekali.
8. **Cuplikan putaran kedua.** Setelah adegan cacat ditulis ulang, cuplikan dan pemeriksaan pasti dijalankan lagi (gratis);
   tidak ada panggilan AI kedua. Yang masih ditemukan menjadi catatan versi. Penulisan ulang yang tidak lolos pemeriksaan data
   memakai kembali adegan lamanya, supaya versi yang sudah dibayar tidak gagal.
9. **Keluaran model:** rencana, pemeriksaan, dan perbaikan memakai `output_config.format` (bentuknya tidak bertingkat); simbol dan
   adegan berupa teks JSON yang diperiksa Pydantic. Semua panggilan streaming, tanpa tool, tanpa model cadangan.
10. **Data tersimpan sebagai hasil pemeriksaan**, bukan teks mentah model: JSON kanonik dari Pydantic. Sidik adegan = SHA-256 darinya.
11. **Route API menyusul di M2** bersama layarnya. Di M1 layanan dipakai `python -m app.cli video …`, yang bertindak atas nama
    pengguna aktif dengan permission yang sama dan tercatat di audit.
12. **Migrasi `0009_video_generation` diperluas di M2** (final, asal `GENERATED`, musik). M1 membuat lima tabel, kolom ledger,
    dua jenis pekerjaan media, dan dua jenis notifikasi.

## Global Constraints

- Semua aturan `CLAUDE.md` berlaku. Branch `claude/vibrant-wozniak-5rf6hg` (satu PR draft untuk M1–M3), tanpa force-push, tanpa merge.
- **Tidak ada panggilan model berbayar.** Tes memakai mesin `scripted` atau transport palsu.
- Setiap dependensi punya wheel linux/amd64 dan linux/arm64.
- Teks untuk pengguna berbahasa Indonesia; naskah, perbaikan, dan keluaran model tidak pernah masuk log atau audit.

| Hal | Nilai |
|---|---|
| Adegan | 1–12; 2–12 detik; total 5–60 detik; ±10 % dari yang diminta |
| Naskah / perbaikan | 10–6.000 / 3–2.000 karakter |
| Data adegan | ≤ 24 KB, ≤ 400 bentuk, ≤ 8 teks × 80 karakter, ≤ 400 partikel (≤ 120 per kelompok) |
| Simbol | ≤ 32, seluruhnya ≤ 48 KB; palet 4–14 warna |
| Gambar | ≤ 5 tingkat lapisan, ≤ 5.000 bentuk tergambar per gambar, ≤ 24 titik waktu, `path` ≤ 4.000 karakter, buram ≤ 120, koordinat ±10.000 |
| Bidang aman teks | tegak x 90–990, y 160–1640; lainnya 5 % dari tiap tepi; huruf ≥ 40 px; kontras ≥ 4,5 |
| Terlalu berat | rata-rata > 0,8 detik per gambar |
| Video | 30 gambar per detik, H.264 + `yuv420p`, dua proses, ≤ 15 menit |
| Cuplikan | 3 per adegan, satu JPEG ≤ 1 MB per versi |
| Keluaran maksimum | rencana 16k, simbol 40k, adegan 24k, pemeriksaan 4k, perbaikan 8k token |
| Anggaran | US$5 per versi, US$8 per hari WIB, 10 versi per orang per jam |
| Percobaan | satu perbaikan per adegan dan per rencana; galat sementara ≤ 3 kali |

## Review Focus

1. **Naskah satu kalimat, dan naskah yang jauh lebih panjang dari 60 detik.** Keduanya menghasilkan video; yang kedua
   menyebut apa yang dihilangkan (Task 5, 6).
2. **Worker mati tepat setelah model menjawab.** Langkah lain tidak dibayar lagi, biaya panggilan itu tercatat penuh, dan versi
   selesai (Task 6).
3. **Dibatalkan saat sedang digambar.** Hasil yang terlanjur jadi dibuang, status tetap batal, dan antrean media tidak
   tertahan (Task 7).
4. **Perbaikan "hapus adegan 1" atau "tambah di awal".** Peralihan masuk adegan pertama hilang dengan benar dan nomor adegan di
   catatan mengikuti urutan baru (Task 6).
5. **Teks memuat emoji, tanda kutip miring, atau huruf beraksen.** Yang ada di font digambar; yang tidak ada ditolak dengan
   menyebut hurufnya, bukan menjadi kotak kosong (Task 1, 2).

## Struktur file

```
backend/app/media_sandbox/scene/
  __init__.py   RENDERER = "scene-1"
  model.py      bentuk data (Pydantic)            path.py      pembaca path SVG
  rules.py      aturan silang + hitungan           glyphs.py    huruf yang ada di font (dibuat)
  motion.py     titik waktu, acak berbenih         timeline.py  urutan adegan, nomor gambar
  draw.py       satu-satunya pemakai Skia          measure.py   pemeriksaan gambar
  program.py    proses anak: stills | video | frames          fonts/*.ttf + OFL-*.txt
backend/app/media_sandbox/scene_step.py            menjalankan program.py dari runner
backend/docker/relink_skia.py
backend/app/domains/video/
  units.py  limits.py  status.py  plan.py  actions.py  views.py  projects.py  steps.py  lane.py  budget.py
  director/{__init__,base,scripted,claude,schemas}.py   director/prompts/director_v1.md
backend/app/domains/media/video_render.py
backend/migrations/versions/0009_video_generation.py
backend/tests/unit/scene/…   backend/tests/integration/test_video_*.py   backend/tests/support/video.py
```

---

### Task 1: Data adegan

**Files:** Create `scene/{__init__,model,path,rules,motion,timeline,glyphs}.py`, `fonts/`, `scripts/build-scene-glyphs.py`;
Test `tests/unit/scene/test_{model,path,rules,motion,timeline}.py`, `tests/unit/test_sandbox_imports.py` (rekursif).

**Interfaces — Produces:**
- `model.Scene`, `model.SymbolSet = dict[SymbolId, Symbol]`, `model.Palette`, `model.SceneDocument(version=1, format, purpose,
  simulated, palette, symbols, scenes)`; `canonical_json(model) -> bytes`; `fingerprint(model) -> str`.
- `path.parse_path(data: str) -> tuple[Command, ...]` (perintah absolut `M L C Q A Z`), `path.PathError`.
- `rules.Problem(code: str, where: str, detail: str)`; `rules.scene_problems(scene, *, palette, symbols, purpose) ->
  list[Problem]`; `rules.symbol_problems(symbols, *, palette, purpose) -> list[Problem]`;
  `rules.document_problems(document) -> list[Problem]`; `rules.drawn_shapes(scene, symbols) -> int`.
- `motion.value_at(track, t) -> float`, `motion.ease(name, u) -> float`; `timeline.plan(scenes) -> Timeline(entries,
  frame_count, seconds)`, `timeline.still_times(scene) -> tuple[float, float, float]`.

Kode masalah: `NAME_UNKNOWN`, `SYMBOL_CYCLE`, `TOO_MANY_SHAPES`, `TOO_MANY_DRAWN`, `TOO_MANY_TEXTS`, `TOO_MANY_PARTICLES`,
`TOO_DEEP`, `TOO_LARGE`, `TEXT_NOT_ALLOWED`, `GLYPH_MISSING`, `SHAPE_INVALID`.

Yang ditambahkan ke `SCENE_FORMAT.md` (semua angka dalam batas di atas):
- `repeat`: `of` (bentuk selain `repeat`), `count` 2–200, `layout` `row` (`step:[dx,dy]`), `grid` (`columns`, `step`), `ring`
  (`radius`, `turn`), `scatter` (`area:[x,y,w,h]`), `seed`, `jitter:{x,y,rotate,scale}`.
- Lapisan: `name`, `hidden`; simbol: `variants:{nama:{show:[…],hide:[…]}}`; pemakaian simbol: `variant`, `tint`, `start`.
- `follow:{d, at, turn}`; `attach`: nama lapisan saudara yang geraknya diikuti; sasaran `attach` tidak boleh `attach` lagi.

- [ ] **Step 1: Tes yang gagal** — tiap batas diuji tepat di batas dan satu di atasnya.

```python
@pytest.mark.parametrize("bad", [math.inf, math.nan, 10_000.01, "5", True]) def test_a_number_outside_the_format_is_refused
def test_an_unknown_field_is_refused_everywhere(): ...
@pytest.mark.parametrize("data", ["M0 0L", "M0 0 X1 1", "L1 1", "M0 0 A1 1 0 2 0 5 5", "M1e999 0", "M0 0;alert(1)"]) def test_a_malformed_path_is_refused
def test_relative_commands_smooth_curves_and_packed_arc_flags_become_absolute_commands(): ...
def test_random_text_never_raises_anything_but_path_error(): ...          # 20.000 masukan acak berbenih
def test_a_morph_needs_the_same_commands(): ...
def test_a_text_in_a_stock_video_is_refused_also_inside_a_symbol(): ...   # TEXT_NOT_ALLOWED
def test_an_unknown_colour_symbol_variant_or_attach_target_is_named(): ...
def test_a_symbol_that_contains_itself_is_refused(): ...
def test_repeats_and_symbols_multiply_the_drawn_shapes(): ...             # 5.000 lolos, 5.001 ditolak
def test_an_emoji_is_refused_and_named_and_curly_quotes_pass(): ...
@pytest.mark.parametrize("code_point", [0x200B, 0x202E, 0x00AD, 0xFEFF, 0x00A0]) def test_an_invisible_character_is_refused
def test_the_ease_curves_start_at_zero_and_end_at_one(): ...
def test_a_transition_overlaps_the_scene_before_and_the_first_one_cuts(): ...
def test_the_same_scene_has_the_same_fingerprint_whatever_the_key_order(): ...
```

- [ ] **Step 2:** `cd backend && uv run pytest tests/unit/scene -q` → FAIL (modul tidak ada). **Step 3:** Implementasi.
- [ ] **Step 4:** PASS, `ruff`, `mypy`. **Step 5:** Commit `feat(video): typed scene data with hard limits`.

### Task 2: Program gambar

**Files:** Create `scene/{draw,measure,program}.py`, `backend/docker/relink_skia.py`, `tests/unit/scene/conftest.py`,
`tests/unit/scene/test_{relink,draw,measure,program}.py`, `tests/fixtures/scenes/*.json`; Modify `backend/pyproject.toml`
(`[dependency-groups] scene`, ikut `dev`; `tool.uv.dependency-metadata` tanpa numpy), `uv.lock`.

**Interfaces — Produces:** `relink_skia.relink(path: Path) -> int`; `draw.Painter(document)` dengan `.frame(index) -> bytes`
(RGBA), `.still(scene_index, t) -> Picture`, `.texts(scene_index, t) -> list[DrawnText(where, box, size, colour, opacity,
settled)]`; `measure.scene_findings(...) -> list[Finding(code, where, detail)]`;
`python -m app.media_sandbox.scene.program {stills|video|frames} …` yang mencetak satu objek JSON.

Kode temuan: `TEXT_OUTSIDE_SAFE_AREA`, `TEXT_TOO_SMALL`, `TEXT_LOW_CONTRAST`, `SCENE_EMPTY`, `SCENE_STATIC`, `SCENE_TOO_HEAVY`.
Kontras: gambar yang sama tanpa teks, bidang teks dibagi 8 × 4 petak; gagal bila lebih dari seperempat petak di bawah 4,5.
Buram dan bayangan digambar pada 1/2–1/8 ukuran di bidang yang tersentuh saja (DESIGN §5.9).

- [ ] **Step 1: Tes yang gagal**

```python
def test_the_library_loads_without_a_graphics_driver_xml_or_numpy(): ...
def test_every_glyph_in_the_list_is_in_all_seven_fonts_and_nothing_else_is(): ...
def test_each_shape_draws_where_the_data_puts_it(): ...            # satu warna per bentuk, dibaca di titik tertentu
def test_the_same_frame_has_the_same_pixels_twice_and_in_any_order(): ...
def test_blur_shadow_blend_clip_and_draw_change_only_their_area(): ...
def test_a_tint_changes_the_symbol_and_nothing_else(): ...
def test_a_variant_shows_and_hides_named_layers(): ...
def test_follow_attach_repeat_and_scatter_place_their_copies(): ...
def test_each_transition_shows_both_scenes_halfway(): ...
def test_reference_scenes_match_their_stored_thumbnails(): ...     # 32 × 32, selisih rata-rata ≤ 2 dari 255
def test_text_that_leaves_the_safe_area_is_too_small_or_blends_in_is_found(): ...   # dan pasangannya yang lolos
def test_an_empty_and_a_motionless_scene_are_found(): ...
def test_simulated_pictures_carry_the_mark_and_real_ones_do_not(): ...
def test_every_kind_of_scene_the_rules_accept_can_be_drawn(): ...  # 200 adegan acak berbenih
```

- [ ] **Step 2:** FAIL. **Step 3:** Implementasi. **Step 4:** PASS; ukur `promo-2`/`stock-2` dari percobaan: ≤ 0,5 detik per
  gambar. **Step 5:** Commit `feat(video): draw typed scenes with Skia`.

### Task 3: Langkah gambar di sandbox

**Files:** Create `media_sandbox/scene_step.py`; Modify `protocol.py` (`SceneStillsStep`, `SceneVideoStep`, `QaStep.audio`),
`runner.py`, `limits.py` (`env`), `qa.py`, `selfcheck.py`, `domains/media/spool.py`, `backend/Dockerfile`,
`scripts/test-media-services.sh`; Test `tests/unit/test_sandbox_protocol.py`, `tests/integration/test_scene_sandbox.py`.

**Interfaces — Produces:** `SceneStillsStep(op="scene_stills", input, timeout_s)` → `out/stills.jpg`, laporan
`{"renderer", "seconds", "scenes": [{"index", "frame_ms", "findings": […]}]}`; `SceneVideoStep(op="scene_video", input, profile,
timeout_s)` → `out/render.mp4`, laporan `{"renderer", "frames", "seconds"}`. Masing-masing pekerjaan tersendiri. Kode gagal:
`SCENE_DATA_INVALID`, `SCENE_TIMEOUT`, `SCENE_TOO_COMPLEX`, `SCENE_FAILED`.

- [ ] **Step 1: Tes yang gagal** — `test_a_scene_document_becomes_stills_and_a_video_that_passes_qa` (kontainer nyata),
  `test_a_document_that_breaks_a_rule_is_refused_before_drawing`, `test_a_file_over_the_size_cap_is_refused`,
  `test_an_abandoned_drawing_stops_with_its_children`, `test_a_video_with_a_sound_stream_fails_qa_when_none_is_expected`,
  `test_the_sandbox_still_has_no_network_and_no_other_files` (selfcheck).
- [ ] **Step 2:** FAIL. **Step 3:** Implementasi. **Step 4:** PASS di kontainer; `docker build --target sandbox` untuk amd64,
  dan pemeriksaan wheel arm64. **Step 5:** Commit `feat(sandbox): scene stills and scene video steps`.

### Task 4: Izin, konfigurasi, dan database

**Files:** Create `migrations/versions/0009_video_generation.py`; Modify `identity/policy.py`, `core/config.py`,
`infrastructure/models.py`, `media/jobs.py`, `notifications`, `docker-compose.yml`, `.env.example`;
Test `tests/integration/test_video_db_security.py`, `test_migrations.py`, matriks permission.

**Interfaces — Produces:** `Permission.STOCK_VIDEOS_GENERATE = "stock.videos.generate"`; ORM `VideoProject`, `VideoVersion`, `VideoScene`,
`VideoStep`, `VideoStills`; `ModelUsage.video_version_id`; fungsi SQL `app.video_usage_total(since)` dan
`app.video_version_usage(version_id)` (SECURITY DEFINER); pengaturan `video_version_budget_usd` 5, `video_daily_budget_usd` 8,
`video_versions_per_user_per_hour` 10, `video_model` (kosong = model planner), `video_effort` `medium`,
`video_request_timeout_seconds` 600 (as built: 1200, setelah review M1).

| Tabel | `kbt_app` | `kbt_agent_worker` | `kbt_media` |
|---|---|---|---|
| `video_projects` | baca, buat, ubah | baca, ubah status | baca, ubah status |
| `video_versions` | baca, buat, ubah status | baca, ubah hasil | baca, ubah hasil gambar |
| `video_scenes` | baca | baca, buat, ubah | baca |
| `video_steps` | baca, buat (`PLAN`/`REVISE`), ubah status | semua kecuali hapus | buat `REVIEW` saja |
| `video_stills` | baca | baca | baca, buat, ganti |

- [ ] **Step 1: Tes yang gagal** — RLS tiap tabel (unit lain tidak terlihat dan tidak bisa ditulis; unit selain `STOCK_VIDEO`
  ditolak); tiap role ditolak di luar tabel di atas; adegan tidak berubah setelah `READY`/`FAILED`/`CANCELLED`; status di luar
  mesin status ditolak trigger; dua versi aktif ditolak; ledger tepat satu sumber; `model_usage_total` agent tidak menghitung
  video; downgrade lalu upgrade bersih.
- [ ] **Step 2–4:** RED → implementasi → GREEN; `sync-rbac`. **Step 5:** Commit `feat(video): permissions, settings and schema`.

### Task 5: Sutradara dan anggaran

**Files:** Create `domains/video/{limits,plan,actions,budget}.py`, `director/*`; Modify `agents/pricing.py`, `agents/budget.py`,
`agents/controls.py`; Test `tests/unit/test_video_{plan,actions,pricing,director_scripted,director_claude}.py`,
`tests/integration/test_video_budget.py`.

**Interfaces — Produces:**
- `plan.VideoPlan(title, palette, symbols: tuple[SymbolBrief], scenes: tuple[SceneBrief(description, seconds, uses)], omitted)`,
  `plan.plan_problems(plan, *, purpose, seconds) -> list[Problem]`.
- `actions.Action` (`UBAH TAMBAH HAPUS PINDAH UBAH_DURASI UBAH_WARNA UBAH_SIMBOL`), `actions.apply(base: VersionContent,
  actions) -> Revision(content, rewrite, redraw_symbols, review)`, `actions.action_problems(...)`.
- `director.base.Director` (Protocol): `async plan/symbols/scene/review/revise(request) -> DirectorReply(text, usage,
  stop_reason, model_id, request_id)`; `DirectorError(code, transient, request_sent)`; `ScriptedDirector`, `ClaudeDirector`,
  `build_director(settings)`.
- `budget.reserve_video(session, *, version, call, model_id, input_bytes, …) -> Reservation`; `BudgetExceeded`,
  `BudgetBusy` (muat bila sendirian; tunggu). `pricing.worst_case_cost_for(model_id, …)` dengan harga model itu.

- [ ] **Step 1: Tes yang gagal**

```python
def test_a_plan_outside_the_limits_lists_every_problem(): ...             # jumlah, durasi, ±10 %, simbol tak terdaftar
def test_scenes_that_no_action_names_keep_their_fingerprint(): ...
def test_removing_or_adding_the_first_scene_keeps_a_valid_opening(): ...
def test_a_colour_change_rewrites_no_scene_and_needs_no_review(): ...
def test_a_reshaped_symbol_marks_the_scenes_that_use_it_for_review(): ...
def test_the_claude_director_sends_no_tools_streams_and_names_no_fallback(): ...
def test_a_refusal_a_cut_answer_and_text_around_the_json_are_told_apart(): ...
def test_the_script_travels_as_data_and_never_in_the_system_prompt(): ...
def test_the_scripted_director_splits_sentences_and_passes_every_rule(): ...   # 3 format × 2 kegunaan
async def test_a_call_that_fits_alone_waits_and_one_that_never_fits_fails(...): ...
async def test_the_daily_limit_counts_every_video_and_no_agent_run(...): ...
async def test_two_reservations_at_once_never_pass_the_limit(...): ...
```

- [ ] **Step 2–4:** RED → implementasi → GREEN. **Step 5:** Commit `feat(video): director and video budget`.

### Task 6: Proyek, versi, dan jalur langkah AI

**Files:** Create `domains/video/{units,status,projects,views,steps,lane}.py`; Modify `app/worker.py`, `agents/runtime.py`,
`agents/sweeper.py`; Test `tests/unit/test_video_status.py`, `tests/integration/test_video_{projects,lane,adversarial}.py`.

**Interfaces — Produces:** `VideoService.create(uow, principal, NewVideo, idempotency_key)`, `.revise(uow, principal,
project_id, NewRevision(base_version_id, text, scene), idempotency_key)`, `.cancel`, `.retry`, `.get`, `.list`, `.estimate`;
`status.VersionStatus`, `status.TRANSITIONS`, `status.may_move(a, b)`; `VideoSteps(ctx).run_once() -> bool`;
`VideoLane(steps, workers=3).run(stop)`.

Aturan: transaksi 1 (kill switch, versi masih berjalan, lease, cadangan) → panggilan di luar transaksi → transaksi 2 (bukukan,
simpan hasil, majukan status, antrekan langkah berikut). Jawaban tidak sah pertama menyimpan daftar masalah di
`video_steps.feedback` dan mengulang langkahnya sekali. Lease habis → cadangan dibukukan penuh, langkah diambil lagi.

- [ ] **Step 1: Tes yang gagal**

```python
async def test_a_script_becomes_stills_work_with_every_scene_written(...): ...      # scripted, sampai DRAW_STILLS terantre
async def test_only_permitted_people_of_the_stock_unit_create_and_revise(...): ...
async def test_a_second_version_is_refused_while_one_runs(...): ...                 # VERSION_IN_PROGRESS
async def test_the_same_key_creates_one_version(...): ...
async def test_a_plan_or_scene_gets_one_correction_and_then_fails_clearly(...): ... # PLAN_INVALID, SCENE_INVALID
async def test_a_crash_after_the_answer_repeats_one_step_and_books_it_in_full(...): ...
async def test_retry_pays_only_for_unfinished_steps(...): ...
async def test_the_kill_switch_stops_between_steps(...): ...
async def test_cancel_stops_the_rest_and_ignores_a_late_answer(...): ...
async def test_flagged_scenes_are_rewritten_once_and_a_bad_rewrite_keeps_the_old_scene(...): ...
async def test_a_revision_copies_untouched_scenes_byte_for_byte(...): ...
async def test_three_scenes_are_written_at_the_same_time_and_agent_runs_do_not_wait(...): ...
async def test_a_script_that_gives_orders_changes_nothing_but_the_picture(...): ...
async def test_no_script_text_reaches_logs_or_audit(...): ...
```

- [ ] **Step 2–4:** RED → implementasi → GREEN. **Step 5:** Commit `feat(video): versions and AI steps in the worker`.

### Task 7: Menggambar lewat media worker

**Files:** Create `domains/media/video_render.py`; Modify `media_worker.py`, `domains/media/jobs.py`;
Test `tests/integration/test_video_render.py` (sandbox, clamd, dan penyimpanan nyata).

**Interfaces — Produces:** `VideoRenderProcessor(ctx)` dengan `.stills(job)`, `.video(job)`, `.fail(...)`, `.stranded()`.
File: `videos/<unit>/<project>/<version>/video.mp4` di bucket media. Selesai → `READY`, biaya total, notifikasi `VIDEO_READY`;
gagal → `FAILED`, `VIDEO_FAILED`.

- [ ] **Step 1: Tes yang gagal** — `test_stills_reach_the_review_with_their_findings`, `test_a_reviewed_version_becomes_a_ready_video`
  (scan bersih, QA, durasi), `test_a_cancelled_version_drops_what_was_drawn`, `test_a_dead_drawing_job_fails_the_version_and_retry_draws_again`,
  `test_a_stranded_version_is_picked_up`, `test_an_infected_result_is_never_stored`, `test_stills_over_one_megabyte_are_refused`,
  `test_the_lease_is_renewed_during_a_long_drawing`.
- [ ] **Step 2–4:** RED → implementasi → GREEN. **Step 5:** Commit `feat(video): draw stills and videos in the media worker`.

### Task 8: Perintah terminal, dokumen, dan validasi

**Files:** Create `app/video_cli.py`, `adr/ADR-026-typed-scenes.md`, `adr/ADR-027-video-director.md`,
`docs/runbooks/VIDEO_OPERATIONS.md`, `security/THREAT_MODEL_PHASE7.md`, `docs/phase-7/VALIDATION_REPORT_M1.md`; Modify
`app/cli.py`, ADR-011 (addendum), DESIGN ("as built"), `CLAUDE.md`, `README.md`; Test `tests/integration/test_video_cli.py`,
`test_video_flow.py`.

**Interfaces — Produces:** `python -m app.cli video create --as EMAIL --purpose social|stock --format … [--seconds N]
(--script-file F | -)`, `video revise VERSION --as EMAIL --text … [--scene N]`, `video show PROJECT --as EMAIL` (status, adegan,
catatan, biaya, alamat tonton 5 menit), `video cancel|retry VERSION --as EMAIL`.

- [ ] **Step 1: Tes yang gagal** — alur utuh simulasi: naskah tiga kalimat → `READY` → perbaikan satu adegan → versi 2 `READY`
  dengan sidik adegan lain tetap sama; CLI menolak pengguna tanpa permission, nonaktif, dan unit lain.
- [ ] **Step 2–4:** RED → implementasi → GREEN. **Step 5:** `make check`, `make e2e`, kontainer penuh dengan `make up`, satu
  video simulasi per format; catat angkanya di laporan.
- [ ] **Step 6:** Review independen M1 (subagent baru), perbaiki Critical/Important dengan tes, push, perbarui judul dan isi PR.
- [ ] **Step 7:** Laporkan ke pemilik dan minta izin uji mutu berbayar (maks US$15). **Berhenti di sini.**

---

## Pemeriksaan sendiri

- DESIGN §17 M1: data adegan (T1), program gambar (T2, T3), sutradara (T5), langkah di worker (T6), batas biaya (T5), terminal
  (T8). §5.1–5.5 → T5–T7; §6 → T4, T5; §7 → T1, T3, T6; §8 → T4; §13 audit → T6, T7; §16 → semua.
- Sengaja tidak di M1: route API, layar, final/Aset/unduh, musik, item stock, retensi (M2); publikasi dan
  `publish_social_post` (M3), bersama permission `social.publications.approve` yang sudah disetujui tetapi baru berguna di sana.
