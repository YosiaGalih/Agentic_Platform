import { readFile } from 'node:fs/promises';

import { expect, test, type Page, type Response } from '@playwright/test';

import { apiCall, collectCspViolations, fetchAsset, SCAN_TIMEOUT, upload, uploadThrough, waitUntilReady } from './media';
import { appOrigin, signIn } from './support';

/**
 * Phase 2 milestones 2 and 3 end-to-end (docs/phase-2/DESIGN.md, IMPLEMENTATION_PLAN Tasks 13 and 16): a
 * creative operator starts a project, picks two clips and music from the Asset Library, adds the client's
 * photo, and writes the brief; the Owner approves it; the operator storyboards, the media worker renders it in
 * the network-less sandbox and QA passes, so the project waits for review and the version plays. Then the
 * review and delivery: the operator comments at a moment of the version; the Owner jumps to it and approves
 * the version; delivery waits until the rights of every input are confirmed; the Owner makes an expiring link,
 * the client downloads with it without an account, and revoking it stops it at once. Runs against the whole
 * stack, like phase2.spec.ts.
 *
 * The operator works in the STOCK_VIDEO unit: since Phase 4, a delivery link in CLIENT_SERVICES needs a studio
 * project linked to a paid client video (409 CLIENT_PROJECT_REQUIRED otherwise), which phase4.spec.ts covers.
 */

test.describe.configure({ mode: 'serial' });

const TAG = `studio-${Date.now()}`;
const CLIP_A = `E2E ${TAG} klip kebun`;
const CLIP_TALL = `E2E ${TAG} klip tegak`;
const MUSIC = `E2E ${TAG} musik`;
const PHOTO = `E2E ${TAG} foto klien`;
const PROJECT_TITLE = `E2E ${TAG} video promosi`;
/** Rendering 4.5 s at 1080 × 1920 and checking it; the first render on a cold CI runner is the slow part. */
const RENDER_TIMEOUT = 240_000;

let projectId: string | null = null;
let briefId: string | null = null;
/** The delivery link's address, shown once to the Owner who made it. */
let deliveryUrl: string | null = null;

const COMMENT_AT = 'Pindahkan logo ke kanan atas mulai detik ini.';
const COMMENT_ALL = 'Musiknya bisa sedikit lebih pelan.';
const APPROVAL_NOTE = 'Sesuai brief; siap dikirim ke klien.';
const RIGHTS_NOTE = 'Diambil sendiri oleh tim; klien setuju dipakai untuk promosi.';

function projectPath(): string {
  expect(projectId, 'the project must have been created by the first scenario').not.toBeNull();
  return `/studio/${projectId}`;
}

function link(): string {
  expect(deliveryUrl, 'the delivery link must have been made by an earlier scenario').not.toBeNull();
  return deliveryUrl as string;
}

function isMediaUrl(response: Response): boolean {
  return response.request().method() === 'POST' && new URL(response.url()).pathname.endsWith('/media-url');
}

function isPost(response: Response, pattern: RegExp): boolean {
  return response.request().method() === 'POST' && pattern.test(new URL(response.url()).pathname);
}

const REDEEM = /^\/api\/v1\/deliveries\/[0-9a-f-]{36}\/redeem$/;

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

async function openTab(page: Page, name: string) {
  await page.getByRole('tab', { name, exact: true }).click();
  await expect(page.getByRole('tab', { name, exact: true })).toHaveAttribute('aria-selected', 'true');
}

test('A creative operator starts a project, picks two clips and music, adds the client photo and writes the brief', async ({
  page,
}) => {
  test.setTimeout(5 * 60_000);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  const libraryIds = [
    await upload(page, 'clip_a.mp4', CLIP_A),
    await upload(page, 'clip_rotated.mp4', CLIP_TALL),
    await upload(page, 'music.mp3', MUSIC),
  ];

  await page.goto('/studio');
  await page.getByLabel('Judul', { exact: true }).fill(PROJECT_TITLE);
  await page.getByLabel('Deskripsi (opsional)').fill('Video vertikal 4–5 detik untuk media sosial klien.');
  await page.getByRole('button', { name: 'Buat proyek' }).click();
  await page.waitForURL((url) => /^\/studio\/[0-9a-f-]{36}$/.test(url.pathname));
  projectId = new URL(page.url()).pathname.split('/')[2] ?? null;
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(PROJECT_TITLE);
  await expect(page.getByTestId('project-status')).toHaveText('Draf');

  // The client's own material goes in through the project: bound to it, and marked as client-provided.
  await openTab(page, 'Aset');
  const photoId = await uploadThrough(page, page.getByTestId('client-upload-panel'), 'photo.png', PHOTO);
  const photo = await fetchAsset(page, photoId);
  expect([photo.source, photo.bound_project_id]).toEqual(['CLIENT_PROVIDED', projectId]);

  for (const assetId of [...libraryIds, photoId]) {
    await waitUntilReady(page, assetId);
  }

  // Only scanned assets of the unit are offered; picking one adds it to the project.
  const picker = page.getByTestId('asset-picker');
  await picker.getByLabel('Cari aset', { exact: true }).fill(TAG);
  await picker.getByRole('button', { name: 'Cari', exact: true }).click();
  await expect(picker.getByTestId('picker-asset')).toHaveCount(4, { timeout: SCAN_TIMEOUT });
  for (const title of [CLIP_A, CLIP_TALL, PHOTO, MUSIC]) {
    await picker.getByRole('button', { name: `Pilih ${title}`, exact: true }).click();
    await expect(page.getByTestId('selected-asset').filter({ hasText: title })).toBeVisible();
  }
  await expect(page.getByTestId('selected-asset')).toHaveCount(4);
  await expect(picker.getByTestId('picker-asset')).toHaveCount(0);

  await openTab(page, 'Brief');
  await page.getByRole('button', { name: 'Tulis brief' }).click();
  await page.getByLabel('Tujuan video').fill('Memperkenalkan kebun kopi klien kepada pembeli baru.');
  await page.getByLabel('Audiens').fill('Pengguna media sosial 20–35 tahun.');
  await page.getByLabel('Pesan kunci 1', { exact: true }).fill('Kopi dipetik dan disangrai sendiri.');
  await page.getByLabel('Durasi target (detik, 5–180)').fill('5');
  await page.getByLabel('Format', { exact: true }).selectOption('vertical_1080p');
  const created = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && new URL(response.url()).pathname === `/api/v1/creative-projects/${projectId}/briefs`,
  );
  await page.getByRole('button', { name: 'Simpan sebagai draf' }).click();
  const createdResponse = await created;
  expect(createdResponse.status()).toBe(201);
  briefId = ((await createdResponse.json()) as { id: string }).id;
  await expect(page.getByTestId('brief-status')).toHaveText('Draf');
  await expect(page.getByText('Menunggu persetujuan pemegang izin approval kreatif.')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Setujui brief/ })).toHaveCount(0);

  // The API decides, whatever the page shows: a creative operator cannot approve.
  expect(await apiCall(page, 'POST', `/api/v1/creative-projects/${projectId}/briefs/${briefId}/approve`)).toBe(403);
});

test('The Owner approves the brief', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto(projectPath());
  await expect(page.getByTestId('project-status')).toHaveText('Draf');
  await expect(page.getByTestId('brief-key-messages')).toHaveText('Kopi dipetik dan disangrai sendiri.');

  await page.getByRole('button', { name: 'Setujui brief v1' }).click();
  await expect(page.getByText('Brief v1 disetujui.')).toBeVisible();
  await expect(page.getByTestId('brief-status')).toHaveText('Disetujui');
  await expect(page.getByTestId('project-status')).toHaveText('Brief disetujui');
});

test('The operator storyboards two clips, the photo and music; the render passes QA and plays for review', async ({
  page,
}) => {
  test.setTimeout(RENDER_TIMEOUT + 2 * 60_000);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  const violations = collectCspViolations(page);
  await page.goto(projectPath());
  await expect(page.getByTestId('project-status')).toHaveText('Brief disetujui');

  // The storyboard starts from the approved brief's format.
  await openTab(page, 'Storyboard');
  const editor = page.getByTestId('storyboard-editor');
  await expect(editor.getByLabel('Format video')).toHaveValue('vertical_1080p');
  for (const option of [`${CLIP_A} (Video)`, `${PHOTO} (Gambar)`, `${CLIP_TALL} (Video)`]) {
    await editor.getByLabel('Aset untuk adegan baru').selectOption({ label: option });
    await editor.getByRole('button', { name: 'Tambah adegan' }).click();
  }
  const scenes = editor.getByTestId('storyboard-scene');
  await expect(scenes).toHaveCount(3);

  // 1: the whole clip filling the frame, with its own sound.
  await expect(scenes.nth(0).getByLabel('Penempatan')).toHaveValue('FILL');
  await expect(scenes.nth(0).getByLabel('Pakai suara klip')).toBeChecked();
  // 2: the photo for 1,5 s, fitted, crossfading in over 0,5 s.
  await scenes.nth(1).getByLabel('Durasi tampil (detik, 0,5–60)').fill('1,5');
  await expect(scenes.nth(1).getByLabel('Penempatan')).toHaveValue('FIT');
  await expect(scenes.nth(1).getByLabel('Transisi dari adegan sebelumnya')).toHaveValue('CROSSFADE');
  await expect(scenes.nth(1).getByLabel('Lama crossfade (detik, 0,25–2)')).toHaveValue('0.5');
  // 3: the phone clip shot upright (rotation metadata), its sound at half volume.
  await scenes.nth(2).getByLabel('Volume suara klip (0–1)').fill('0,5');
  // Music under it all, faded in and out.
  await editor.getByLabel('Musik', { exact: true }).selectOption({ label: MUSIC });
  await editor.getByLabel('Volume (0–1)', { exact: true }).fill('0,5');
  await editor.getByLabel('Fade in (detik, 0–5)').fill('0,3');
  await editor.getByLabel('Fade out (detik, 0–5)').fill('0,5');
  // 2 + 1,5 + 2 seconds, less two crossfades of 0,5.
  await expect(editor.getByTestId('storyboard-total')).toContainText('Perkiraan durasi: 4,5 detik');

  await editor.getByRole('button', { name: 'Simpan sebagai storyboard v1' }).click();
  await expect(page.getByText('Storyboard v1 tersimpan (4,5 detik). Render dari tab Render & QA.')).toBeVisible();
  await expect(page.getByTestId('project-status')).toHaveText('Terencana');

  // The render request carries an idempotency key; the worker renders, checks and records the version.
  await openTab(page, 'Render & QA');
  const requested = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && new URL(response.url()).pathname === `/api/v1/creative-projects/${projectId}/renders`,
  );
  await page.getByRole('button', { name: 'Render storyboard v1' }).click();
  const renderResponse = await requested;
  expect(renderResponse.status()).toBe(202);
  expect(renderResponse.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  const card = page.getByTestId('render-card').first();
  await expect(card.getByTestId('render-status')).toHaveText('Berhasil', { timeout: RENDER_TIMEOUT });
  await expect(card.getByTestId('qa-report')).toContainText('Lulus semua pemeriksaan QA.');
  await expect(card.getByTestId('render-output')).toHaveText('Versi v1 dibuat. Putar dan review di tab Versi & Review.');
  await expect(page.getByTestId('project-status')).toHaveText('Review');

  // The version: what went into it and whose rights still need confirming before delivery.
  await openTab(page, 'Versi & Review');
  const detail = page.getByTestId('version-detail');
  await expect(detail.getByTestId('version-input')).toHaveCount(4);
  await expect(detail.getByTestId('rights-summary')).toContainText('0 dari 4 input');

  // The full-resolution output is signed only when asked for, same-origin, and decodes in the browser.
  const signedPlay = page.waitForResponse(isMediaUrl);
  await detail.getByRole('button', { name: 'Putar v1 (resolusi penuh)' }).click();
  const playResponse = await signedPlay;
  expect(playResponse.status()).toBe(200);
  expect(playResponse.request().postDataJSON()).toEqual({ purpose: 'PLAY' });
  const playUrl = ((await playResponse.json()) as { url: string }).url;
  expect(new URL(playUrl).origin).toBe(appOrigin);
  const player = detail.getByTestId('version-player');
  await expect(player).toHaveAttribute('src', playUrl);
  await expect
    .poll(() => player.evaluate((video: HTMLVideoElement) => video.readyState), { timeout: 15_000 })
    .toBeGreaterThanOrEqual(1);
  const shown = await player.evaluate((video: HTMLVideoElement) => ({
    width: video.videoWidth,
    height: video.videoHeight,
    duration: video.duration,
  }));
  expect([shown.width, shown.height]).toEqual([1080, 1920]);
  expect(shown.duration).toBeGreaterThan(4.39);
  expect(shown.duration).toBeLessThan(4.61);

  // Downloading is a separate, audited purpose; the file is an MP4.
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh MP4' }).click();
  const saved = await download;
  expect(saved.suggestedFilename()).toMatch(/\.mp4$/);
  const head = (await readFile(await saved.path())).subarray(4, 8).toString('latin1');
  expect(head).toBe('ftyp');

  expect(violations).toEqual([]);
});

test('A paused version asks for a new URL before a seek at the end of the URL life, and lands where asked', async ({
  page,
}) => {
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  const violations = collectCspViolations(page);
  // The player measures a URL's life with the page's own clock (review M2), which this test moves ahead.
  await page.clock.install();
  await page.goto(projectPath());
  await openTab(page, 'Versi & Review');
  const detail = page.getByTestId('version-detail');

  const signedPlay = page.waitForResponse(isMediaUrl);
  await detail.getByRole('button', { name: 'Putar v1 (resolusi penuh)' }).click();
  const firstUrl = ((await (await signedPlay).json()) as { url: string }).url;
  const player = detail.getByTestId('version-player');
  await expect(player).toHaveAttribute('src', firstUrl);
  await expect
    .poll(() => player.evaluate((video: HTMLVideoElement) => video.readyState), { timeout: 15_000 })
    .toBeGreaterThanOrEqual(1);
  await player.evaluate((video: HTMLVideoElement) => video.pause());

  // Five minutes on, the URL is at the end of its life: the seek gets a new one before reading. Only the
  // page's clock moves; storage signs to the second, so let the server's second change too, or the new URL
  // would be the same as the old one.
  await page.clock.setSystemTime(Date.now() + 5 * 60_000);
  await page.waitForTimeout(1_100);
  const renewed = page.waitForResponse(isMediaUrl);
  await player.evaluate((video: HTMLVideoElement) => {
    video.currentTime = 3.2;
  });
  const renewedResponse = await renewed;
  expect(renewedResponse.status()).toBe(200);
  expect(renewedResponse.request().postDataJSON()).toEqual({ purpose: 'PLAY' });
  const secondUrl = ((await renewedResponse.json()) as { url: string }).url;
  expect(secondUrl).not.toBe(firstUrl);
  expect(new URL(secondUrl).origin).toBe(appOrigin);
  await expect(player).toHaveAttribute('src', secondUrl);

  // The new URL continues where the seek asked, still paused.
  await expect.poll(() => player.evaluate((video: HTMLVideoElement) => video.currentTime)).toBeCloseTo(3.2, 1);
  expect(await player.evaluate((video: HTMLVideoElement) => video.paused)).toBe(true);
  expect(violations).toEqual([]);
});

test('The operator comments at a moment of the version and on the whole of it, but cannot decide', async ({ page }) => {
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  const violations = collectCspViolations(page);
  await page.goto(projectPath());
  // A project in review opens on its versions and their review.
  await expect(page.getByRole('tab', { name: 'Versi & Review', exact: true })).toHaveAttribute('aria-selected', 'true');
  const detail = page.getByTestId('version-detail');
  await expect(detail.getByTestId('review-decision')).toContainText('Keputusan diambil oleh pemegang izin approval kreatif.');
  await expect(detail.getByRole('button', { name: 'Setujui v1…' })).toHaveCount(0);

  await detail.getByRole('button', { name: 'Putar v1 (resolusi penuh)' }).click();
  const player = detail.getByTestId('version-player');
  await expect
    .poll(() => player.evaluate((video: HTMLVideoElement) => video.readyState), { timeout: 15_000 })
    .toBeGreaterThanOrEqual(1);
  await player.evaluate((video: HTMLVideoElement) => {
    video.pause();
    video.currentTime = 2.5;
  });
  await expect.poll(() => player.evaluate((video: HTMLVideoElement) => video.currentTime)).toBeCloseTo(2.5, 2);

  // The comment is tied to the moment the player shows.
  await detail.getByRole('button', { name: 'Tandai momen pemutar' }).click();
  await expect(detail.getByTestId('comment-form-moment')).toHaveText('0:02,50');
  await detail.getByLabel('Komentar', { exact: true }).fill(COMMENT_AT);
  const posted = page.waitForResponse((response) => isPost(response, /\/versions\/[0-9a-f-]{36}\/comments$/));
  await detail.getByRole('button', { name: 'Kirim komentar' }).click();
  const postedResponse = await posted;
  expect(postedResponse.status()).toBe(201);
  expect(postedResponse.request().postDataJSON()).toEqual({ body: COMMENT_AT, at_seconds: 2.5 });
  const versionId = new URL(postedResponse.url()).pathname.split('/')[6];

  await detail.getByLabel('Komentar', { exact: true }).fill(COMMENT_ALL);
  await detail.getByRole('button', { name: 'Kirim komentar' }).click();
  const comments = detail.getByTestId('review-comment');
  await expect(comments).toHaveCount(2);
  await expect(comments.nth(0).getByTestId('comment-moment')).toHaveText('0:02,50');
  await expect(comments.nth(0).getByTestId('comment-body')).toHaveText(COMMENT_AT);
  await expect(comments.nth(1)).toContainText('Seluruh video');

  // The API decides, whatever the page shows: a creative operator cannot approve or deliver.
  const versionPath = `/api/v1/creative-projects/${projectId}/versions/${versionId}`;
  expect(await apiCall(page, 'POST', `${versionPath}/decisions`, { decision: 'APPROVE' })).toBe(403);
  expect(await apiCall(page, 'POST', `/api/v1/creative-projects/${projectId}/deliveries`, {})).toBe(403);
  expect(violations).toEqual([]);
});

test('The Owner jumps to the commented moment and approves the version', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const violations = collectCspViolations(page);
  await page.goto(projectPath());
  const detail = page.getByTestId('version-detail');
  await expect(detail.getByTestId('review-comment')).toHaveCount(2);

  // The moment loads the version (one signed URL) and shows it there, paused.
  const signedPlay = page.waitForResponse(isMediaUrl);
  await detail.getByRole('button', { name: 'Lihat momen 0:02,50' }).click();
  expect((await signedPlay).status()).toBe(200);
  const player = detail.getByTestId('version-player');
  await expect
    .poll(() => player.evaluate((video: HTMLVideoElement) => video.currentTime), { timeout: 15_000 })
    .toBeCloseTo(2.5, 1);
  expect(await player.evaluate((video: HTMLVideoElement) => video.paused)).toBe(true);

  // Approving needs creative.approve and a fresh MFA (just signed in), and says what it revokes.
  await detail.getByRole('button', { name: 'Setujui v1…' }).click();
  const dialog = page.getByTestId('decision-dialog');
  await expect(dialog.getByTestId('supersede-notice')).toHaveText('Tidak ada link delivery aktif ke versi lain yang akan dicabut.');
  await dialog.getByLabel('Catatan (opsional)').fill(APPROVAL_NOTE);
  const decided = page.waitForResponse((response) => isPost(response, /\/versions\/[0-9a-f-]{36}\/decisions$/));
  await dialog.getByRole('button', { name: 'Setujui v1' }).click();
  const decidedResponse = await decided;
  expect(decidedResponse.status()).toBe(201);
  expect(decidedResponse.request().postDataJSON()).toEqual({ decision: 'APPROVE', note: APPROVAL_NOTE });

  await expect(page.getByText(/^Versi v1 disetujui\./)).toBeVisible();
  await expect(page.getByTestId('project-status')).toHaveText('Disetujui');
  await expect(page.getByTestId('finalized-banner')).toBeVisible();
  await expect(page.getByTestId('decision-entry')).toContainText(APPROVAL_NOTE);
  expect(violations).toEqual([]);
});

test('Delivery waits for the rights of every input; the Owner confirms them and makes a link shown once', async ({ page }) => {
  test.setTimeout(3 * 60_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const violations = collectCspViolations(page);
  await page.goto(projectPath());
  // An approved project opens on its delivery.
  await expect(page.getByRole('tab', { name: 'Delivery', exact: true })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('rights-summary')).toContainText('0 dari 4 input');
  await expect(page.getByTestId('delivery-blocked')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Buat link delivery' })).toBeDisabled();
  // The API refuses as well.
  expect(await apiCall(page, 'POST', `/api/v1/creative-projects/${projectId}/deliveries`, {})).toBe(409);

  // Each input without confirmed rights links to its asset, where the approver decides.
  for (let confirmed = 1; confirmed <= 4; confirmed += 1) {
    await page.getByRole('link', { name: 'Buka aset di Asset Library' }).first().click();
    await page.waitForURL((url) => /^\/assets\/[0-9a-f-]{36}$/.test(url.pathname));
    await expect(page.getByTestId('rights-status')).toHaveText('Belum dikonfirmasi');
    const form = page.getByTestId('rights-form');
    await form.locator('#rights-note').fill(RIGHTS_NOTE);
    await form.getByRole('button', { name: 'Simpan keputusan' }).click();
    await expect(page.getByTestId('rights-status')).toHaveText('Dikonfirmasi');
    // Back on the project's delivery tab, which the address keeps.
    await page.goto(`${projectPath()}?tab=delivery`);
    await expect(page.getByTestId('rights-summary')).toContainText(`${confirmed} dari 4 input`);
  }
  await expect(page.getByTestId('delivery-blocked')).toHaveCount(0);

  await page.getByLabel('Untuk siapa (opsional)').fill('Tim pemasaran klien');
  await page.getByLabel('Maksimal unduhan').fill('3');
  const created = page.waitForResponse((response) => isPost(response, /\/creative-projects\/[0-9a-f-]{36}\/deliveries$/));
  await page.getByRole('button', { name: 'Buat link delivery' }).click();
  const createdResponse = await created;
  expect(createdResponse.status()).toBe(201);
  expect(createdResponse.request().postDataJSON()).toEqual({ expires_in_hours: 72, max_downloads: 3, label: 'Tim pemasaran klien' });

  const shown = page.getByTestId('delivery-url');
  const url = await shown.inputValue();
  expect(url).toMatch(new RegExp(`^${escapeRegExp(appOrigin)}/d/[0-9a-f-]{36}#[A-Za-z0-9_-]{43}$`));
  deliveryUrl = url;
  await expect(page.getByTestId('project-status')).toHaveText('Terkirim');
  await expect(page.getByTestId('delivery-link')).toHaveAttribute('data-state', 'ACTIVE');
  await expect(page.getByTestId('delivery-link')).toContainText('0 dari 3 unduhan');

  // Shown once: neither the page nor the API has it after "Selesai".
  await page.getByRole('button', { name: 'Selesai' }).click();
  await expect(page.getByTestId('delivery-url')).toHaveCount(0);
  const secret = new URL(url).hash.slice(1);
  expect(await page.content()).not.toContain(secret);
  const listed = await page.request.get(`/api/v1/creative-projects/${projectId}/deliveries`);
  expect(listed.status()).toBe(200);
  expect(await listed.text()).not.toContain(secret);
  expect(violations).toEqual([]);
});

test('The client downloads the approved version with the link, without an account', async ({ browser }) => {
  const address = link();
  const context = await browser.newContext({ locale: 'id-ID', timezoneId: 'Asia/Jakarta' });
  try {
    const page = await context.newPage();
    const violations = collectCspViolations(page);
    await page.goto(address);
    await expect(page.getByRole('heading', { name: 'Unduh video' })).toBeVisible();
    // The secret leaves the address bar at once, and nothing is redeemed until the client asks.
    await expect.poll(() => new URL(page.url()).hash).toBe('');
    expect(new URL(page.url()).pathname).toBe(new URL(address).pathname);

    const redeemed = page.waitForResponse((response) => isPost(response, REDEEM));
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Unduh video' }).click();
    const response = await redeemed;
    expect(response.status()).toBe(200);
    // The secret travels in the body only.
    expect(response.url()).not.toContain(new URL(address).hash.slice(1));
    expect(response.request().postDataJSON()).toEqual({ secret: new URL(address).hash.slice(1) });
    const body = (await response.json()) as { url: string; filename: string };
    expect(new URL(body.url).origin).toBe(appOrigin);

    const saved = await download;
    expect(saved.suggestedFilename()).toBe(body.filename);
    expect(body.filename).toMatch(/\.mp4$/);
    expect((await readFile(await saved.path())).subarray(4, 8).toString('latin1')).toBe('ftyp');
    await expect(page.getByTestId('redeem-done')).toContainText(body.filename);
    expect(violations).toEqual([]);
  } finally {
    await context.close();
  }
});

test('When storage refuses the download, the page stays as it was and offers to try again', async ({ browser }) => {
  const address = link();
  const context = await browser.newContext({ locale: 'id-ID', timezoneId: 'Asia/Jakarta' });
  try {
    const page = await context.newPage();
    const violations = collectCspViolations(page);
    // The redeem answers with a same-origin signed URL that storage refuses, as it does once the signature has
    // expired. The answer is made here, so this uses none of the link's downloads.
    await page.route(
      (url) => REDEEM.test(url.pathname),
      (route) =>
        route.fulfill({
          json: {
            url: `${appOrigin}/kbt-media/e2e-refused.mp4?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=300&X-Amz-Signature=${'0'.repeat(64)}`,
            filename: 'e2e-refused.mp4',
            expires_at: new Date(Date.now() + 300_000).toISOString(),
            expires_in_seconds: 300,
          },
        }),
    );
    await page.goto(address);
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Unduh video' }).click();
    expect(await (await download).failure()).not.toBeNull();

    // No navigation to storage's error: the same page, its result and "Unduh lagi" are still there.
    expect(new URL(page.url()).pathname).toBe(new URL(address).pathname);
    await expect(page.getByTestId('redeem-done')).toContainText('e2e-refused.mp4');
    await expect(page.getByRole('button', { name: 'Unduh lagi' })).toBeVisible();
    expect(violations).toEqual([]);
  } finally {
    await context.close();
  }
});

test('A signed-in colleague can use the link too; revoking it stops it at once', async ({ page, browser }) => {
  const address = link();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  // The page sends no cookie, so a session in the same browser changes nothing (no CSRF token is needed).
  await page.goto(address);
  const redeemed = page.waitForResponse((response) => isPost(response, REDEEM));
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh video' }).click();
  expect((await redeemed).status()).toBe(200);
  await download;

  await page.goto(`${projectPath()}?tab=delivery`);
  const row = page.getByTestId('delivery-link');
  await expect(row).toContainText('2 dari 3 unduhan');
  await row.getByRole('button', { name: 'Cabut…' }).click();
  await row.getByRole('button', { name: 'Cabut link' }).click();
  await expect(row).toHaveAttribute('data-state', 'REVOKED');
  await expect(row).toContainText('oleh Owner Demo (dicabut manual)');

  const context = await browser.newContext({ locale: 'id-ID', timezoneId: 'Asia/Jakarta' });
  try {
    const client = await context.newPage();
    await client.goto(address);
    const refused = client.waitForResponse((response) => isPost(response, REDEEM));
    await client.getByRole('button', { name: 'Unduh video' }).click();
    expect((await refused).status()).toBe(404);
    await expect(client.getByTestId('redeem-error')).toContainText('Link ini tidak dapat dipakai.');
  } finally {
    await context.close();
  }
});

test('Another unit sees neither the project nor its version', async ({ page }) => {
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  await page.goto('/studio');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Creative Studio');
  await expect(page.getByText(PROJECT_TITLE)).toHaveCount(0);

  expect(await apiCall(page, 'GET', `/api/v1/creative-projects/${projectId}`)).toBe(404);
  expect(await apiCall(page, 'GET', `/api/v1/creative-projects/${projectId}/versions`)).toBe(404);
  expect(await apiCall(page, 'GET', `/api/v1/creative-projects/${projectId}/deliveries`)).toBe(404);
  expect(await apiCall(page, 'GET', `/api/v1/creative-projects/${projectId}/decisions`)).toBe(404);
});
