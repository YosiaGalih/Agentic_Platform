import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';

import { expect, test, type Page } from '@playwright/test';

import { apiCall, upload, waitUntilReady } from './media';
import { signIn } from './support';

/**
 * Phase 4 end-to-end scenarios (docs/phase-4/DESIGN.md).
 *
 * Milestone 1, clients and quotes: the Owner writes and activates a rate card and a document profile (with a
 * fresh MFA); Sales creates a client and a quote for two videos, sees the totals the API computed and submits
 * it, and has no way to approve it; the Owner approves with a fresh MFA exactly what the dialog shows (total,
 * videos, the bank account to print) and downloads the PDF as an attachment; Sales marks it sent and records the
 * acceptance, which opens the client project for the two videos.
 *
 * Milestone 2, production, gates and previews: the creative operator cannot start video 1 before the DP and the
 * Owner grants a one-time override (payments arrive in milestone 3, so no DP can be paid yet); the operator starts
 * production and the studio names the client video; the media worker renders it and makes a 720p watermarked
 * preview, which Sales downloads while the Administrator's full-resolution download waits for payment; the Owner's
 * client change requests count against the video's allowance of two until it is used, and an Owner override lets
 * one more through.
 */

test.describe.configure({ mode: 'serial' });

const STAMP = Date.now();
const CLIENT_NAME = `E2E Klien ${STAMP}`;
const QUOTE_TITLE = `E2E video promosi ${STAMP}`;
const ACCOUNT = '1234567890';

let quoteId: string | null = null;
let clientProjectId: string | null = null;
let projectCode = '';
/** Video 1 of the project, and the studio project that produces it. */
let video: { id: string; code: string } | null = null;
let studioId: string | null = null;
let briefId: string | null = null;
/** The photo the storyboard shows. */
let assetVersionId: string | null = null;
let storyboardId: string | null = null;

const UUID = /^[0-9a-f-]{36}$/;
/** A 1,5 s still at 1080p: rendering and checking it is quick, even on a cold runner. */
const RENDER_TIMEOUT = 180_000;
/** The preview is made by the media worker after the render. */
const PREVIEW_TIMEOUT = 120_000;

/** A date some weeks ahead (ISO), inside the API's bounds for a delivery date. */
function weeksAhead(weeks: number): string {
  return new Date(Date.now() + weeks * 7 * 24 * 3600 * 1000).toISOString().slice(0, 10);
}

function quotePath(path = ''): string {
  return `/api/v1/client-quotes/${quoteId ?? ''}${path}`;
}

/** Calls the API from the page with the session's CSRF token, as the UI would, and answers status and body. */
async function api<T>(
  page: Page,
  method: 'GET' | 'POST',
  apiPath: string,
  body?: unknown,
  headers: Record<string, string> = {},
): Promise<{ status: number; body: T }> {
  return page.evaluate(
    async ({ method, apiPath, body, headers }) => {
      const me = (await (await fetch('/api/v1/me')).json()) as { csrf_token: string };
      const response = await fetch(apiPath, {
        method,
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token, ...headers },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const text = await response.text();
      return { status: response.status, body: (text ? JSON.parse(text) : null) as T };
    },
    { method, apiPath, body, headers },
  );
}

function projectPage(): string {
  expect(clientProjectId, 'the client project must have been opened by milestone 1').not.toBeNull();
  return `/clients/projects/${clientProjectId}`;
}

function studioPath(path = ''): string {
  expect(studioId, 'production must have been started').not.toBeNull();
  return `/api/v1/creative-projects/${studioId}${path}`;
}

/** Renders the storyboard again and waits until the worker made a version that passed QA. */
async function renderAndWait(page: Page): Promise<void> {
  const requested = await api<{ render: { id: string } }>(
    page,
    'POST',
    studioPath('/renders'),
    { storyboard_id: storyboardId },
    { 'Idempotency-Key': randomUUID() },
  );
  expect(requested.status).toBe(202);
  await expect
    .poll(async () => (await api<{ status: string }>(page, 'GET', studioPath(`/renders/${requested.body.render.id}`))).body.status, {
      timeout: RENDER_TIMEOUT,
      intervals: [1_000, 2_000],
    })
    .toBe('SUCCEEDED');
}

/** The Owner asks for changes on the latest version, as requested by the client, from the studio page. */
async function requestClientChanges(page: Page) {
  await page.goto(`/studio/${studioId}?tab=versions`);
  await page.getByRole('button', { name: 'Minta perubahan…' }).click();
  const dialog = page.getByTestId('decision-dialog');
  await dialog.getByRole('group', { name: 'Permintaan klien?' }).getByRole('radio', { name: /Ya, diminta klien/ }).check();
  const decided = page.waitForResponse(
    (response) => response.request().method() === 'POST' && /\/decisions$/.test(new URL(response.url()).pathname),
  );
  await dialog.getByRole('button', { name: 'Kirim permintaan perubahan' }).click();
  return { dialog, response: await decided };
}

/** The Owner grants a one-time override for video 1 from the client project page (fresh MFA from sign-in). */
async function grantOverride(page: Page, kind: string, label: string, reason: string) {
  await page.goto(projectPage());
  await page.getByRole('button', { name: 'Beri override' }).click();
  const dialog = page.getByRole('dialog', { name: /override/i });
  await dialog.getByLabel('Jenis override').selectOption(kind);
  await dialog.getByLabel('Video').selectOption(video?.id ?? '');
  await dialog.getByLabel('Alasan').fill(reason);
  const granted = waitForPost(page, `/api/v1/client-projects/${clientProjectId}/overrides`);
  await dialog.getByRole('button', { name: 'Beri override' }).click();
  const response = await granted;
  expect(response.status()).toBe(201);
  expect(response.request().headers()['idempotency-key']).toMatch(UUID);
  await expect(page.getByText(`Override "${label}" diberikan. Berlaku satu kali untuk video itu.`)).toBeVisible();
  await expect(page.getByTestId('override-row').filter({ hasText: label }).first()).toContainText('Belum dipakai');
}

async function waitForPost(page: Page, path: string) {
  return page.waitForResponse((response) => response.request().method() === 'POST' && new URL(response.url()).pathname === path);
}

test('The Owner activates a rate card and a document profile with a fresh MFA', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/clients/settings');

  await page.getByRole('button', { name: 'Buat rate card' }).click();
  const item = page.getByTestId('rate-card-item').first();
  await item.getByLabel('Jenis').selectOption('PACKAGE');
  await item.getByLabel('Kode').fill('VIDEO_30S');
  await item.getByLabel('Nama', { exact: true }).fill('Video promosi 30 detik');
  await item.getByLabel('Harga (Rp)').fill('1.500.000');
  await item.getByLabel('Durasi dasar (detik)').fill('30');
  await item.getByLabel('Jatah revisi').fill('2');
  const created = waitForPost(page, '/api/v1/client-rate-cards');
  await page.getByRole('button', { name: 'Simpan draf rate card' }).click();
  const card = (await (await created).json()) as { id: string; version_number: number };
  expect((await created).status()).toBe(201);

  const activated = waitForPost(page, `/api/v1/client-rate-cards/${card.id}/activate`);
  await page.getByRole('button', { name: `Aktifkan versi ${card.version_number}` }).click();
  expect((await activated).status()).toBe(200);
  await expect(page.getByText(`Rate card versi ${card.version_number} aktif.`)).toBeVisible();

  await page.getByRole('button', { name: 'Buat profil baru' }).click();
  const form = page.getByTestId('profile-form');
  await form.getByLabel('Nama usaha').fill('KOPI BUKA TUTUP Studio');
  await form.getByLabel('Alamat').fill('Jl. Kopi No. 1, Jakarta');
  await form.getByLabel('Nama bank').fill('BCA');
  await form.getByLabel('Nomor rekening').fill(ACCOUNT);
  await form.getByLabel('Nama pemilik rekening').fill('KBT Studio');
  const profileCreated = waitForPost(page, '/api/v1/client-document-profiles');
  await form.getByRole('button', { name: 'Simpan draf profil' }).click();
  const profile = (await (await profileCreated).json()) as { id: string; version_number: number };
  expect((await profileCreated).status()).toBe(201);

  const profileActivated = waitForPost(page, `/api/v1/client-document-profiles/${profile.id}/activate`);
  await page.getByRole('button', { name: `Aktifkan profil versi ${profile.version_number}` }).click();
  expect((await profileActivated).status()).toBe(200);
  await expect(page.getByText(`Profil dokumen versi ${profile.version_number} aktif.`)).toBeVisible();
});

test('Sales creates a client and a quote for two videos, submits it and cannot approve it', async ({ page }) => {
  await signIn(page, 'sales@kbt.test', 'Sales Demo');
  await page.goto('/clients');

  await page.getByRole('button', { name: 'Klien baru' }).click();
  await page.getByLabel('Nama klien').fill(CLIENT_NAME);
  await page.getByLabel('Email').fill('e2e@contoh.id');
  await page.getByRole('button', { name: 'Simpan klien' }).click();
  await page.waitForURL((url) => /^\/clients\/[0-9a-f-]{36}$/.test(url.pathname));
  await expect(page.getByRole('heading', { name: CLIENT_NAME })).toBeVisible();

  await page.getByRole('link', { name: 'Buat penawaran' }).click();
  await page.waitForURL((url) => url.pathname === '/clients/quotes' && url.searchParams.get('new') === '1');
  const editor = page.getByTestId('quote-editor');
  await expect(editor.getByText(CLIENT_NAME)).toBeVisible();
  await editor.getByLabel('Judul penawaran').fill(QUOTE_TITLE);
  const line = editor.getByTestId('quote-line').first();
  await line.getByLabel('Item').selectOption('VIDEO_30S');
  await line.getByLabel('Jumlah').fill('2');
  await editor.getByLabel('Tenggat pengiriman').fill(weeksAhead(6));
  const created = waitForPost(page, '/api/v1/client-quotes');
  await editor.getByRole('button', { name: 'Simpan draf' }).click();
  const response = await created;
  expect(response.status()).toBe(201);
  expect(response.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  quoteId = ((await response.json()) as { id: string }).id;
  await page.waitForURL((url) => url.pathname === `/clients/quotes/${quoteId}`);

  // The totals are the API's: two packages of Rp 1.500.000, no discount.
  const totals = page.getByTestId('quote-totals');
  await expect(totals).toContainText('Rp 3.000.000');
  await expect(totals).toContainText('2 video');

  await page.getByRole('button', { name: 'Ajukan persetujuan' }).click();
  await expect(page.getByText('Penawaran diajukan ke Owner untuk disetujui.')).toBeVisible();
  await expect(page.getByText(/^PNW\/\d{4}\/\d{4}$/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Tinjau persetujuan' })).toHaveCount(0);
  expect(await apiCall(page, 'POST', quotePath('/approve'), { payload_hash: '0'.repeat(64) })).toBe(403);
});

test('The Owner approves with a fresh MFA what the dialog shows and downloads the PDF', async ({ page }) => {
  expect(quoteId).not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto(`/clients/quotes/${quoteId}`);

  await page.getByRole('button', { name: 'Tinjau persetujuan' }).click();
  const dialog = page.getByTestId('approve-quote-dialog');
  await expect(dialog.getByTestId('approve-totals')).toContainText('Rp 3.000.000');
  await expect(dialog.getByTestId('approve-totals')).toContainText('2 video');
  await expect(dialog.getByTestId('approve-bank')).toHaveText(`BCA ${ACCOUNT} a.n. KBT Studio`);
  await expect(dialog.getByRole('button', { name: 'Batal' })).toBeFocused();
  // The dialog is in the address, so the return from a step-up opens it again.
  expect(new URL(page.url()).searchParams.get('approve')).toBe('1');

  const approved = waitForPost(page, quotePath('/approve'));
  await dialog.getByRole('button', { name: 'Setujui penawaran' }).click();
  const response = await approved;
  expect(response.status()).toBe(200);
  const detail = (await response.json()) as { current_version: { payload_hash: string } };
  expect(response.request().postDataJSON()).toEqual({ payload_hash: detail.current_version.payload_hash });
  await expect(page.getByText('Penawaran disetujui. PDF siap diunduh dan dikirim ke klien.')).toBeVisible();

  const pdfResponse = page.waitForResponse((candidate) => new URL(candidate.url()).pathname === quotePath('/pdf'));
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh PDF v1' }).click();
  const pdf = await pdfResponse;
  expect(pdf.status()).toBe(200);
  expect(pdf.headers()['content-type']).toBe('application/pdf');
  expect(pdf.headers()['content-disposition']).toMatch(/^attachment; filename="[^"]+\.pdf"$/);
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/\.pdf$/);
  expect(await file.failure()).toBeNull();
});

test('Sales marks the quote sent and records the acceptance: the client project opens for two videos', async ({ page }) => {
  expect(quoteId).not.toBeNull();
  await signIn(page, 'sales@kbt.test', 'Sales Demo');
  await page.goto(`/clients/quotes/${quoteId}`);

  await page.getByRole('button', { name: 'Tandai terkirim' }).click();
  const sent = waitForPost(page, quotePath('/mark-sent'));
  await page.getByTestId('mark-sent-dialog').getByRole('button', { name: 'Simpan status terkirim' }).click();
  expect((await sent).status()).toBe(200);
  await expect(page.getByText('Penawaran dicatat terkirim.')).toBeVisible();

  await page.getByRole('button', { name: 'Catat jawaban klien' }).click();
  const accepted = waitForPost(page, quotePath('/accept'));
  await page.getByTestId('client-response-dialog').getByRole('button', { name: 'Simpan jawaban' }).click();
  const response = await accepted;
  expect(response.status()).toBe(200);
  expect(response.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  const detail = (await response.json()) as {
    status: string;
    project: { id: string; code: string } | null;
    current_version: { video_count: number };
  };
  expect(detail.status).toBe('ACCEPTED');
  expect(detail.current_version.video_count).toBe(2);
  expect(detail.project).not.toBeNull();
  clientProjectId = detail.project?.id ?? null;
  projectCode = detail.project?.code ?? '';

  await expect(page.getByText('Penawaran diterima klien. Proyek klien sudah dibuat.')).toBeVisible();
  await expect(page.getByText(detail.project?.code ?? 'missing', { exact: true })).toBeVisible();
  await expect(page.getByTestId('quote-totals')).toContainText('2 video');
  await expect(page.getByRole('button', { name: 'Tandai terkirim' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Catat jawaban klien' })).toHaveCount(0);
});

test('The Administrator sees client names only and no quotes', async ({ page }) => {
  await signIn(page, 'admin@kbt.test', 'Admin Demo');
  await page.goto('/clients');
  await expect(page.getByTestId('client-row').filter({ hasText: CLIENT_NAME })).toBeVisible();
  await expect(page.getByTestId('client-row').filter({ hasText: CLIENT_NAME })).not.toContainText('e2e@contoh.id');
  await expect(page.getByRole('button', { name: 'Klien baru' })).toHaveCount(0);
  await page.goto('/clients/quotes');
  await expect(page.getByRole('alert').filter({ hasText: 'Akses ditolak' })).toBeVisible();
});

test('Production waits for the DP: the creative operator is refused with the reason', async ({ page }) => {
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
  await page.goto('/clients/projects');
  const card = page.getByTestId('project-card').filter({ hasText: projectCode });
  await expect(card).toBeVisible();
  // The operator reads the project's stages, never its money.
  await expect(card).not.toContainText('Rp');
  await card.getByRole('link').first().click();
  await page.waitForURL((url) => url.pathname === projectPage());

  const project = await api<{ videos: { id: string; code: string }[] }>(page, 'GET', `/api/v1/client-projects/${clientProjectId}`);
  expect(project.status).toBe(200);
  video = project.body.videos[0] ?? null;
  expect(video).not.toBeNull();

  const rows = page.getByTestId('client-video');
  await expect(rows).toHaveCount(2);
  const first = rows.filter({ hasText: video?.code ?? 'missing' });
  await expect(first).toContainText('Menunggu DP');
  await expect(first).toContainText('0 dari 2 revisi klien terpakai');
  const refused = waitForPost(page, `/api/v1/client-projects/${clientProjectId}/videos/${video?.id}/studio-project`);
  await first.getByRole('button', { name: 'Buat proyek studio' }).click();
  expect((await refused).status()).toBe(409);
  await expect(first.getByRole('alert')).toContainText('DP belum terverifikasi, jadi produksi belum bisa dimulai.');
  await expect(first.getByRole('link', { name: 'Buka di studio' })).toHaveCount(0);
  // Overrides are the Owner's.
  await expect(page.getByRole('button', { name: 'Beri override' })).toHaveCount(0);
});

test('The Owner grants a one-time override to start video 1 before the DP, with a fresh MFA', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await grantOverride(page, 'START_PRODUCTION_BEFORE_DP', 'Mulai produksi sebelum DP', 'Klien lama; DP menyusul minggu ini.');
});

test('The operator starts production of video 1, and the studio names the client video and its revisions', async ({ page }) => {
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
  await page.goto(projectPage());
  const first = page.getByTestId('client-video').filter({ hasText: video?.code ?? 'missing' });
  const started = waitForPost(page, `/api/v1/client-projects/${clientProjectId}/videos/${video?.id}/studio-project`);
  await first.getByRole('button', { name: 'Buat proyek studio' }).click();
  expect((await started).status()).toBe(201);
  await expect(first).toContainText('Produksi');
  // The override was for video 1 only: video 2 still waits for the DP.
  await expect(page.getByTestId('client-video').nth(1).getByRole('button', { name: 'Buat proyek studio' })).toBeVisible();

  await first.getByRole('link', { name: 'Buka di studio' }).click();
  await page.waitForURL((url) => /^\/studio\/[0-9a-f-]{36}$/.test(url.pathname));
  studioId = new URL(page.url()).pathname.split('/')[2] ?? null;
  const banner = page.getByTestId('client-link-banner');
  await expect(banner).toContainText(`Video klien ${video?.code}`);
  await expect(banner).toContainText('0 dari 2 revisi klien terpakai');
  await expect(banner.getByRole('link', { name: 'Buka proyek klien' })).toHaveAttribute('href', projectPage());
});

test('The operator prepares the studio work: a photo and a brief', async ({ page }) => {
  test.setTimeout(4 * 60_000);
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
  const assetId = await upload(page, 'photo.png', `E2E ${STAMP} foto produk`);
  await waitUntilReady(page, assetId);
  expect((await api(page, 'POST', studioPath('/assets'), { asset_id: assetId })).status).toBe(201);
  const brief = await api<{ id: string }>(page, 'POST', studioPath('/briefs'), {
    objective: 'Video promosi singkat produk kopi.',
    audience: 'Pelanggan baru',
    key_messages: ['Kopi disangrai sendiri.'],
    target_duration_seconds: 15,
    profile: 'landscape_1080p',
    style_notes: null,
  });
  expect(brief.status).toBe(201);
  briefId = brief.body.id;
  const asset = await api<{ latest_version: { id: string } }>(page, 'GET', `/api/v1/assets/${assetId}`);
  assetVersionId = asset.body.latest_version.id;
});

test('The Owner approves the brief; the operator storyboards and the worker renders version 1', async ({ page, browser }) => {
  test.setTimeout(RENDER_TIMEOUT + 2 * 60_000);
  expect(briefId).not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  expect((await api(page, 'POST', studioPath(`/briefs/${briefId}/approve`))).status).toBe(200);

  const context = await browser.newContext();
  const operator = await context.newPage();
  await signIn(operator, 'client@kbt.test', 'Client Creative Demo');
  const storyboard = await api<{ storyboard: { id: string } }>(operator, 'POST', studioPath('/storyboards'), {
    profile: 'landscape_1080p',
    music: null,
    scenes: [
      {
        asset_version_id: assetVersionId,
        kind: 'IMAGE',
        duration_s: 1.5,
        fit: 'FIT',
        keep_audio: false,
        audio_volume: 1,
        transition: 'CUT',
        // Bounded 0,25–2 even when unused (the first scene has no transition); the editor's default.
        transition_s: 0.5,
      },
    ],
  });
  expect(storyboard.status).toBe(201);
  storyboardId = storyboard.body.storyboard.id;
  await renderAndWait(operator);
  await context.close();
});

test('Sales downloads the 720p watermarked preview; the Administrator\'s full-resolution download waits for payment', async ({
  page,
  browser,
}) => {
  test.setTimeout(PREVIEW_TIMEOUT + 2 * 60_000);
  await signIn(page, 'sales@kbt.test', 'Sales Demo');
  await page.goto(projectPage());
  const first = page.getByTestId('client-video').filter({ hasText: video?.code ?? 'missing' });
  await expect(first).toContainText('Review');
  await first.getByRole('button', { name: 'Preview' }).click();
  const row = first.getByTestId('preview-row').filter({ hasText: 'v1' });
  await expect(row).toContainText('Siap', { timeout: PREVIEW_TIMEOUT });
  const download = page.waitForEvent('download');
  await row.getByRole('button', { name: 'Unduh preview v1' }).click();
  const saved = await download;
  expect(saved.suggestedFilename()).toMatch(/\.mp4$/);
  expect((await readFile(await saved.path())).subarray(4, 8).toString('latin1')).toBe('ftyp');

  const context = await browser.newContext();
  const admin = await context.newPage();
  await signIn(admin, 'admin@kbt.test', 'Admin Demo');
  await admin.goto(`/studio/${studioId}?tab=versions`);
  const refused = admin.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname.endsWith('/media-url'),
  );
  await admin.getByRole('button', { name: 'Unduh MP4' }).click();
  expect((await refused).status()).toBe(409);
  await expect(admin.getByRole('alert').filter({ hasText: 'Proyek klien belum lunas' })).toContainText(
    'Proyek klien belum lunas: file final menunggu semua invoice dibayar, atau override Owner.',
  );
  await context.close();
});

test('The Owner\'s client change requests count against the allowance of two until it is used', async ({ page }) => {
  test.setTimeout(2 * RENDER_TIMEOUT + 3 * 60_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  for (const used of [1, 2]) {
    const { response } = await requestClientChanges(page);
    expect(response.status()).toBe(201);
    expect(response.request().postDataJSON()).toEqual({ decision: 'REQUEST_CHANGES', note: null, client_requested: true });
    await expect(page.getByTestId('client-link-banner')).toContainText(`${used} dari 2 revisi klien terpakai`);
    await renderAndWait(page);
  }

  const { dialog, response } = await requestClientChanges(page);
  expect(response.status()).toBe(409);
  await expect(dialog.getByRole('alert')).toContainText(
    'Klien sudah memakai 2 dari 2 putaran revisi video ini. Tambah putaran lewat penawaran tambahan, atau minta override Owner untuk satu putaran.',
  );
});

test('An Owner override lets one more client round through', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await grantOverride(page, 'REVISION_BEYOND_ALLOWANCE', 'Revisi di luar jatah', 'Klien minta ganti warna logo; disetujui sekali.');

  const { response } = await requestClientChanges(page);
  expect(response.status()).toBe(201);
  await expect(page.getByText('Perubahan diminta untuk v3. Proyek kembali ke penyuntingan (revisi ke-3).')).toBeVisible();
  await expect(page.getByTestId('client-link-banner')).toContainText('3 revisi klien terpakai: 2 dari jatah, 1 di luar jatah');
});
