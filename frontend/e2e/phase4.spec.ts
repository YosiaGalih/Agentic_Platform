import { expect, test, type Page } from '@playwright/test';

import { apiCall } from './media';
import { signIn } from './support';

/**
 * Phase 4 end-to-end scenarios (docs/phase-4/DESIGN.md).
 *
 * Milestone 1, clients and quotes: the Owner writes and activates a rate card and a document profile (with a
 * fresh MFA); Sales creates a client and a quote for two videos, sees the totals the API computed and submits
 * it, and has no way to approve it; the Owner approves with a fresh MFA exactly what the dialog shows (total,
 * videos, the bank account to print) and downloads the PDF as an attachment; Sales marks it sent and records the
 * acceptance, which opens the client project for the two videos.
 */

test.describe.configure({ mode: 'serial' });

const STAMP = Date.now();
const CLIENT_NAME = `E2E Klien ${STAMP}`;
const QUOTE_TITLE = `E2E video promosi ${STAMP}`;
const ACCOUNT = '1234567890';

let quoteId: string | null = null;

/** A date some weeks ahead (ISO), inside the API's bounds for a delivery date. */
function weeksAhead(weeks: number): string {
  return new Date(Date.now() + weeks * 7 * 24 * 3600 * 1000).toISOString().slice(0, 10);
}

function quotePath(path = ''): string {
  return `/api/v1/client-quotes/${quoteId ?? ''}${path}`;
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
  const detail = (await response.json()) as { status: string; project: { code: string } | null; current_version: { video_count: number } };
  expect(detail.status).toBe('ACCEPTED');
  expect(detail.current_version.video_count).toBe(2);
  expect(detail.project).not.toBeNull();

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
