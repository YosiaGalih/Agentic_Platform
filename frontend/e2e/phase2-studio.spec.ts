import { readFile } from 'node:fs/promises';

import { expect, test, type Page, type Response } from '@playwright/test';

import { apiCall, collectCspViolations, fetchAsset, SCAN_TIMEOUT, upload, uploadThrough, waitUntilReady } from './media';
import { appOrigin, signIn } from './support';

/**
 * Phase 2 milestone 2 end-to-end scenario (docs/phase-2/DESIGN.md, IMPLEMENTATION_PLAN Task 13): a creative
 * operator starts a project, picks two clips and music from the Asset Library, adds the client's photo, and
 * writes the brief; the Owner approves it; the operator storyboards, the media worker renders it in the
 * network-less sandbox and QA passes, so the project waits for review and the version plays. Runs against
 * the whole stack, like phase2.spec.ts.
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

function projectPath(): string {
  expect(projectId, 'the project must have been created by the first scenario').not.toBeNull();
  return `/studio/${projectId}`;
}

function isMediaUrl(response: Response): boolean {
  return response.request().method() === 'POST' && new URL(response.url()).pathname.endsWith('/media-url');
}

async function openTab(page: Page, name: string) {
  await page.getByRole('tab', { name, exact: true }).click();
  await expect(page.getByRole('tab', { name, exact: true })).toHaveAttribute('aria-selected', 'true');
}

test('A creative operator starts a project, picks two clips and music, adds the client photo and writes the brief', async ({
  page,
}) => {
  test.setTimeout(5 * 60_000);
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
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
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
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
  await expect(card.getByTestId('render-output')).toHaveText('Versi v1 dibuat. Putar dan review di tab Versi.');
  await expect(page.getByTestId('project-status')).toHaveText('Review');

  // The version: what went into it and whose rights still need confirming before delivery.
  await openTab(page, 'Versi');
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
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
  const violations = collectCspViolations(page);
  // The player measures a URL's life with the page's own clock (review M2), which this test moves ahead.
  await page.clock.install();
  await page.goto(projectPath());
  await openTab(page, 'Versi');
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

test('Another unit sees neither the project nor its version', async ({ page }) => {
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  await page.goto('/studio');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Creative Studio');
  await expect(page.getByText(PROJECT_TITLE)).toHaveCount(0);

  expect(await apiCall(page, 'GET', `/api/v1/creative-projects/${projectId}`)).toBe(404);
  expect(await apiCall(page, 'GET', `/api/v1/creative-projects/${projectId}/versions`)).toBe(404);
});
