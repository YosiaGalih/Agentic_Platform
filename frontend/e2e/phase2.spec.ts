import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

import { expect, test, type Locator, type Page } from '@playwright/test';

import { appOrigin, signIn } from './support';

/**
 * Phase 2 milestone 1 end-to-end scenarios (docs/phase-2/DESIGN.md): files go from the browser straight to
 * private storage through signed same-origin URLs, the media worker scans them with ClamAV and probes them
 * in the network-less sandbox, and previews, originals and rights stay behind business-unit permissions.
 * Runs against the whole stack: edge, storage, ClamAV, the media sandbox and the media worker.
 */

test.describe.configure({ mode: 'serial' });

const MEDIA = path.resolve(__dirname, '../../backend/tests/fixtures/media');
const STAMP = Date.now();
const VIDEO_TITLE = `E2E klip kebun ${STAMP}`;
const FAKE_TITLE = `E2E bukan video ${STAMP}`;
const PHOTO_TITLE = `E2E foto kopi ${STAMP}`;
/** The worker scans and probes before an asset is ready; ClamAV on a cold CI runner is the slow part. */
const SCAN_TIMEOUT = 120_000;

let videoAssetId: string | null = null;
let clientUnitId: string | null = null;
let photoAssetId: string | null = null;

type UploadFile = string | { name: string; mimeType: string; buffer: Buffer };

/** Uploads through the Asset Library form and returns the new asset's id once the upload is completed. */
async function upload(page: Page, file: UploadFile, title: string, unit?: string): Promise<string> {
  await page.goto('/assets');
  const panel = page.getByTestId('upload-panel');
  await panel.locator('#upload-file').setInputFiles(typeof file === 'string' ? path.join(MEDIA, file) : file);
  if (unit) {
    await panel.locator('#upload-bu').selectOption({ label: unit });
  }
  await panel.locator('#upload-title').fill(title);
  const declared = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/assets/upload-intents',
  );
  const sent = page.waitForResponse(
    (response) => response.request().method() === 'PUT' && new URL(response.url()).pathname.startsWith('/kbt-incoming/'),
  );
  const completed = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      /^\/api\/v1\/assets\/upload-intents\/[0-9a-f-]{36}\/complete$/.test(new URL(response.url()).pathname),
  );
  await panel.getByRole('button', { name: 'Upload' }).click();

  const intent = await declared;
  expect(intent.status()).toBe(201);
  expect(intent.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  const put = await sent;
  expect(put.status()).toBe(200);
  expect(new URL(put.url()).origin).toBe(appOrigin);
  const done = await completed;
  expect(done.status()).toBe(200);
  return ((await done.json()) as { id: string }).id;
}

function card(page: Page, assetId: string): Locator {
  return page.locator(`[data-testid="asset-card"][data-asset-id="${assetId}"]`);
}

/** Calls the API from the page with the session's CSRF token, as the UI would. */
async function apiCall(page: Page, method: 'GET' | 'POST', apiPath: string, body?: unknown): Promise<number> {
  return page.evaluate(
    async ({ method, apiPath, body }) => {
      const me = (await (await fetch('/api/v1/me')).json()) as { csrf_token: string };
      const response = await fetch(apiPath, {
        method,
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      return response.status;
    },
    { method, apiPath, body },
  );
}

async function sha256Of(file: string): Promise<string> {
  return createHash('sha256')
    .update(await readFile(file))
    .digest('hex');
}

test('A creative operator uploads a video; the worker scans it and it previews and downloads from private storage', async ({
  page,
}) => {
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
  videoAssetId = await upload(page, 'clip_a.mp4', VIDEO_TITLE);
  const entry = card(page, videoAssetId);

  // Shown at once as being processed, then as ready once the worker has scanned and probed it.
  await expect(entry.getByTestId('asset-status')).toHaveText('Diproses');
  await expect(entry.getByTestId('asset-status')).toHaveText('Siap', { timeout: SCAN_TIMEOUT });
  const thumbnail = entry.getByTestId('asset-thumbnail');
  await expect(thumbnail).toBeVisible();
  await expect.poll(() => thumbnail.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth)).toBeGreaterThan(0);

  // Storage answers only signed GETs, with headers that keep a stored file from acting as a page.
  const thumbnailUrl = (await thumbnail.getAttribute('src')) ?? '';
  expect(new URL(thumbnailUrl).origin).toBe(appOrigin);
  const fetched = await page.request.get(thumbnailUrl);
  expect(fetched.status()).toBe(200);
  expect(fetched.headers()['content-type']).toBe('image/jpeg');
  expect(fetched.headers()['x-content-type-options']).toBe('nosniff');
  expect(fetched.headers()['content-security-policy']).toContain('sandbox');
  expect(fetched.headers()['cache-control']).toContain('no-store');
  expect((await page.request.fetch(thumbnailUrl, { method: 'PUT', data: 'x' })).status()).toBe(405);
  const tampered = new URL(thumbnailUrl);
  tampered.searchParams.set('X-Amz-Signature', '0'.repeat(64));
  expect((await page.request.get(tampered.toString())).status()).toBe(403);
  const unsigned = new URL(thumbnailUrl);
  unsigned.search = '';
  expect((await page.request.get(unsigned.toString())).status()).toBe(403);

  // The detail page shows what the sandbox measured.
  await entry.getByRole('link').click();
  await page.waitForURL((url) => url.pathname === `/assets/${videoAssetId}`);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(VIDEO_TITLE);
  await expect(page.getByTestId('fact-duration')).toHaveText('0:02');
  await expect(page.getByTestId('fact-resolution')).toHaveText('320 × 240');

  // The 480p preview is signed only when asked for, and the browser decodes it under the page's CSP.
  const signedPreview = page.waitForResponse(
    (response) => new URL(response.url()).pathname === `/api/v1/assets/${videoAssetId}/preview-url`,
  );
  await page.getByRole('button', { name: 'Putar pratinjau' }).click();
  const previewResponse = await signedPreview;
  expect(previewResponse.status()).toBe(200);
  const previewUrl = ((await previewResponse.json()) as { url: string }).url;
  expect(new URL(previewUrl).origin).toBe(appOrigin);
  const preview = await page.request.get(previewUrl, { headers: { Range: 'bytes=0-1023' } });
  expect([200, 206]).toContain(preview.status());
  expect(preview.headers()['content-type']).toBe('video/mp4');
  const player = page.getByTestId('asset-preview');
  await expect(player).toHaveAttribute('src', previewUrl);
  await expect
    .poll(() => player.evaluate((video: HTMLVideoElement) => video.readyState), { timeout: 15_000 })
    .toBeGreaterThanOrEqual(1);
  const duration = await player.evaluate((video: HTMLVideoElement) => video.duration);
  expect(duration).toBeGreaterThan(1.9);
  expect(duration).toBeLessThan(2.2);

  // The original comes back byte for byte, as an attachment named after the uploaded file.
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh file asli' }).click();
  const saved = await download;
  expect(saved.suggestedFilename()).toBe('clip_a.mp4');
  expect(await sha256Of(await saved.path())).toBe(await sha256Of(path.join(MEDIA, 'clip_a.mp4')));

  const asset = (await (await page.request.get(`/api/v1/assets/${videoAssetId}`)).json()) as {
    business_unit_id: string;
  };
  clientUnitId = asset.business_unit_id;
});

test('A file whose content is not what its name says is rejected by the worker', async ({ page }) => {
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
  const fakeId = await upload(
    page,
    { name: 'bukan-video.mp4', mimeType: 'video/mp4', buffer: Buffer.from('Ini hanya teks, bukan video.') },
    FAKE_TITLE,
  );

  await expect(card(page, fakeId).getByTestId('asset-status')).toHaveText('Ditolak', { timeout: SCAN_TIMEOUT });
  await page.goto(`/assets/${fakeId}`);
  await expect(page.getByTestId('asset-notices').getByRole('alert')).toContainText(
    'File ditolak: Isi file tidak sesuai dengan jenis dan ekstensinya. Upload ulang file yang benar.',
  );
  await expect(page.getByRole('button', { name: 'Unduh file asli' })).toHaveCount(0);
  expect(await apiCall(page, 'POST', `/api/v1/assets/${fakeId}/original-url`, { purpose: 'DOWNLOAD' })).toBe(409);
});

test('The Owner uploads a photo into KOPI BUKA TUTUP and confirms its rights', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  photoAssetId = await upload(page, 'photo.png', PHOTO_TITLE, 'KOPI BUKA TUTUP');
  await expect(card(page, photoAssetId).getByTestId('asset-status')).toHaveText('Siap', { timeout: SCAN_TIMEOUT });

  await page.goto(`/assets/${photoAssetId}`);
  await expect(page.getByTestId('fact-resolution')).toHaveText('64 × 48');
  await expect(page.getByTestId('rights-status')).toHaveText('Belum dikonfirmasi');
  const form = page.getByTestId('rights-form');
  await form.locator('#rights-note').fill('Difoto sendiri oleh tim KOPI.');
  await form.getByRole('button', { name: 'Simpan keputusan' }).click();

  await expect(page.getByTestId('rights-status')).toHaveText('Dikonfirmasi');
  await expect(page.getByTestId('rights-decision')).toContainText('Dikonfirmasi oleh Owner Demo');
  await expect(page.getByTestId('rights-note')).toHaveText('Difoto sendiri oleh tim KOPI.');
});

test('A marketing operator sees KOPI assets but no original, and nothing of another unit', async ({ page }) => {
  expect(photoAssetId).not.toBeNull();
  expect(videoAssetId).not.toBeNull();
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');

  await page.goto('/assets');
  await expect(card(page, photoAssetId ?? '')).toBeVisible();
  await expect(card(page, videoAssetId ?? '')).toHaveCount(0);
  await expect(page.getByTestId('upload-panel')).toHaveCount(0);

  await page.goto(`/assets/${photoAssetId}`);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(PHOTO_TITLE);
  await expect(page.getByRole('button', { name: 'Unduh file asli' })).toHaveCount(0);
  await expect(page.getByTestId('rights-form')).toHaveCount(0);

  // The API decides, whatever the page shows.
  expect(await apiCall(page, 'POST', `/api/v1/assets/${photoAssetId}/original-url`, { purpose: 'DOWNLOAD' })).toBe(403);
  expect(await apiCall(page, 'GET', `/api/v1/assets/${videoAssetId}`)).toBe(404);
  expect(await apiCall(page, 'GET', `/api/v1/assets?business_unit_id=${clientUnitId}`)).toBe(403);
});

test('The Owner finds the original download and the refused one in the audit log', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/audit');

  // An issued original is audited under its own action; a refusal as authz.denied naming the attempt.
  for (const [action, assetId, attempted] of [
    ['asset.media_url_issued', videoAssetId, null],
    ['authz.denied', photoAssetId, 'asset.media_url.issue'],
  ] as const) {
    await page.locator('#audit-action').fill(action);
    const loaded = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === '/api/v1/audit-logs' &&
        new URL(response.url()).searchParams.get('action') === action,
    );
    await page.getByRole('button', { name: 'Terapkan' }).click();
    expect((await loaded).status()).toBe(200);
    const row = page.locator(`[data-testid="audit-rows"] tr[data-action="${action}"]:has([title="${assetId}"])`).first();
    await expect(row).toBeVisible();
    if (attempted) {
      await expect(row).toContainText(attempted);
    }
  }
});

test('Asset pages, thumbnails and the preview player run under the nonce CSP without violations', async ({ page }) => {
  expect(videoAssetId, 'the video must have been uploaded by the first scenario').not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const violations: string[] = [];
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) violations.push(message.text());
  });

  await page.goto('/assets', { waitUntil: 'networkidle' });
  const thumbnail = card(page, videoAssetId ?? '').getByTestId('asset-thumbnail');
  await expect.poll(() => thumbnail.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await page.goto(`/assets/${photoAssetId}`, { waitUntil: 'networkidle' });
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(PHOTO_TITLE);
  await page.goto(`/assets/${videoAssetId}`, { waitUntil: 'networkidle' });
  await page.getByRole('button', { name: 'Putar pratinjau' }).click();
  await expect
    .poll(() => page.getByTestId('asset-preview').evaluate((video: HTMLVideoElement) => video.readyState))
    .toBeGreaterThanOrEqual(1);
  expect(violations).toEqual([]);
});
