import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { apiCall, MEDIA, SCAN_TIMEOUT, upload, waitUntilReady } from './media';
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
 * Milestone 2 and 3, the money flow from the start (no money helpers): the creative operator cannot start video 1
 * before the DP; Sales issues the DP invoice and records the payment, which Sales cannot verify; Finance verifies
 * it with a fresh MFA and the receipt is issued; the operator starts production and the studio names the client
 * video; the media worker renders it and makes a 720p watermarked preview, which Sales downloads while the
 * Administrator's full-resolution download waits for payment; the Owner's client change requests count against
 * the video's allowance of two until it is used, and an Owner override lets one more through; the Owner approves
 * the last version; Sales issues the final invoice the project page suggests and records it paid with PPh 23
 * withheld and both proofs; Finance verifies it; the Owner makes a delivery link and the client redeems it
 * without an account; the receivables report no longer lists the client and the cash-flow report shows the money
 * and the tax withheld.
 *
 * Cancellation and refund: a second project of the client with its DP paid is cancelled by the Owner; Finance
 * asks for a refund, the Owner approves it, Finance records the transfer, and the cash-flow report shows it.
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
/** The client and the business unit of the project, read once the project is open. */
let clientId: string | null = null;
let unitId: string | null = null;

interface Invoice {
  id: string;
  number: string;
  amount: string;
}
interface Payment {
  id: string;
  cash_amount: string;
  withholding_amount: string;
  receipt: { id: string; number: string } | null;
}
interface CashFlow {
  rows: { month: string; cash_in: string; withholding: string; refunds: string }[];
}
interface Receivables {
  rows: { number: string; client: { id: string; display_name: string } }[];
}

let dpInvoice: Invoice | null = null;
let dpPayment: Payment | null = null;
let finalInvoice: Invoice | null = null;
let finalPayment: Payment | null = null;
/** The final payment: the money received and the PPh 23 withheld (2 % of the invoice). */
let finalCash = 0;
let finalWithholding = 0;
/** The delivery link's address, shown once to the Owner who made it. */
let deliveryUrl: string | null = null;
/** The second project, cancelled after its DP was paid. */
let cancelled: { id: string; code: string } | null = null;
const REFUND_REASON = `E2E refund ${STAMP}: klien membatalkan sebelum produksi.`;
let refundId: string | null = null;

const UUID = /^[0-9a-f-]{36}$/;
/** A 1,5 s still at 1080p: rendering and checking it is quick, even on a cold runner. */
const RENDER_TIMEOUT = 180_000;
/** The preview is made by the media worker after the render. */
const PREVIEW_TIMEOUT = 120_000;

/** A date some weeks ahead (ISO), inside the API's bounds for a delivery date. */
function weeksAhead(weeks: number): string {
  return new Date(Date.now() + weeks * 7 * 24 * 3600 * 1000).toISOString().slice(0, 10);
}

/** Today in Jakarta (ISO), the day the API checks payment and transfer dates against. */
function jakartaToday(): string {
  return new Date(Date.now() + 7 * 3600 * 1000).toISOString().slice(0, 10);
}

/** The whole rupiah of an API amount ("1500000" or "1500000.0000"). */
function whole(amount: string): number {
  return Number(amount.split('.')[0]);
}

/** As the UI shows an amount: "Rp 1.470.000". */
function rupiah(amount: number): string {
  return `Rp ${String(amount).replace(/\B(?=(\d{3})+(?!\d))/g, '.')}`;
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

/** This month's cash-flow figures of the unit, as Finance reads them from the API. */
async function cashFlowThisMonth(page: Page): Promise<{ cash_in: number; withholding: number; refunds: number }> {
  const month = jakartaToday().slice(0, 7);
  const report = await api<CashFlow>(
    page,
    'GET',
    `/api/v1/client-reports/cash-flow?business_unit_id=${unitId ?? ''}&from=${month}&to=${month}`,
  );
  expect(report.status).toBe(200);
  const row = report.body.rows.find((candidate) => candidate.month === month);
  return { cash_in: whole(row?.cash_in ?? '0'), withholding: whole(row?.withholding ?? '0'), refunds: whole(row?.refunds ?? '0') };
}

/** The invoice numbers of the client still in the receivables report, as Finance reads it from the API. */
async function receivablesOfClient(page: Page): Promise<string[]> {
  const report = await api<Receivables>(page, 'GET', `/api/v1/client-reports/receivables?business_unit_id=${unitId ?? ''}`);
  expect(report.status).toBe(200);
  return report.body.rows.filter((row) => row.client.id === clientId).map((row) => row.number);
}

/** Records a payment for an invoice from the project page and answers the API's payment. */
async function recordPayment(
  page: Page,
  invoice: Invoice,
  fill: (form: ReturnType<Page['getByTestId']>) => Promise<void>,
): Promise<{ payment: Payment; body: Record<string, unknown> }> {
  const row = page.getByTestId('invoice-row').filter({ hasText: invoice.number });
  await row.getByRole('button', { name: 'Catat pembayaran' }).click();
  const form = page.getByTestId('record-payment-dialog');
  await expect(form.getByLabel('Tanggal terima')).toHaveValue(jakartaToday());
  await fill(form);
  const recorded = waitForPost(page, '/api/v1/client-payments');
  await form.getByRole('button', { name: 'Simpan pembayaran' }).click();
  const response = await recorded;
  expect(response.status()).toBe(201);
  expect(response.request().headers()['idempotency-key']).toMatch(UUID);
  return { payment: (await response.json()) as Payment, body: response.request().postDataJSON() as Record<string, unknown> };
}

/** Finance verifies a pending payment from the payments page (fresh MFA from sign-in) and answers the receipt. */
async function verifyPayment(
  page: Page,
  invoice: Invoice,
  payment: Payment,
  reference: string,
  inDialog: (dialog: ReturnType<Page['getByTestId']>) => Promise<void> = async () => {},
): Promise<string> {
  await page.goto('/clients/payments');
  await page.getByTestId('pending-payment-row').filter({ hasText: invoice.number }).getByRole('button', { name: 'Verifikasi…' }).click();
  // The dialog is in the address, so the return from a step-up opens it again.
  expect(new URL(page.url()).searchParams.get('verify')).toBe(payment.id);
  const dialog = page.getByTestId('verify-payment-dialog');
  await expect(dialog.getByRole('button', { name: 'Batal', exact: true })).toBeFocused();
  await expect(dialog.getByTestId('withholding-warning')).toHaveCount(0);
  await inDialog(dialog);
  await expect(dialog.getByRole('button', { name: 'Verifikasi pembayaran' })).toBeDisabled();
  await dialog.getByLabel('Referensi mutasi bank/kas').fill(reference);
  const verified = waitForPost(page, `/api/v1/client-payments/${payment.id}/verify`);
  await dialog.getByRole('button', { name: 'Verifikasi pembayaran' }).click();
  const response = await verified;
  expect(response.status()).toBe(200);
  expect(response.request().postDataJSON()).toEqual({ bank_reference: reference });
  const receipt = ((await response.json()) as Payment).receipt;
  expect(receipt?.number).toMatch(/^KWT\/\d{4}\/\d{4}$/);
  await expect(page.getByText(`Pembayaran terverifikasi. Kwitansi ${receipt?.number} terbit.`)).toBeVisible();
  return receipt?.number ?? '';
}

/** Downloads a PDF from a row's "Unduh PDF" button and checks it is one. */
async function downloadPdf(page: Page, row: ReturnType<Page['getByTestId']>) {
  const download = page.waitForEvent('download');
  await row.getByRole('button', { name: 'Unduh PDF' }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/\.pdf$/);
  expect((await readFile(await file.path())).subarray(0, 5).toString('latin1')).toBe('%PDF-');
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
  await expect(dialog.getByRole('button', { name: 'Batal', exact: true })).toBeFocused();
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

  const project = await api<{ business_unit_id: string; client: { id: string }; videos: { id: string; code: string }[] }>(
    page,
    'GET',
    `/api/v1/client-projects/${clientProjectId}`,
  );
  expect(project.status).toBe(200);
  video = project.body.videos[0] ?? null;
  unitId = project.body.business_unit_id;
  clientId = project.body.client.id;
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

test('Sales issues the DP invoice and records the payment, which Sales cannot verify', async ({ page }) => {
  await signIn(page, 'sales@kbt.test', 'Sales Demo');
  await page.goto(projectPage());
  await expect(page.getByText('Belum ada invoice.')).toBeVisible();

  await page.getByRole('button', { name: 'Terbitkan invoice DP' }).click();
  const dialog = page.getByTestId('issue-invoice-dialog');
  // A DP is due when issued: no due date to choose.
  await expect(dialog.getByLabel('Jatuh tempo (hari setelah terbit)')).toHaveCount(0);
  const issued = waitForPost(page, '/api/v1/client-invoices');
  await dialog.getByRole('button', { name: 'Terbitkan invoice' }).click();
  const response = await issued;
  expect(response.status()).toBe(201);
  expect(response.request().headers()['idempotency-key']).toMatch(UUID);
  expect(response.request().postDataJSON()).toEqual({ quote_id: quoteId, kind: 'DP' });
  dpInvoice = (await response.json()) as Invoice;
  expect(dpInvoice.number).toMatch(/^INV\/\d{4}\/\d{4}$/);
  // 50 % of Rp 3.000.000, computed by the API.
  expect(whole(dpInvoice.amount)).toBe(1_500_000);
  await expect(page.getByText(`Invoice ${dpInvoice.number} terbit.`, { exact: false })).toBeVisible();
  const row = page.getByTestId('invoice-row').filter({ hasText: dpInvoice.number });
  await expect(row).toContainText('Belum dibayar');
  await expect(page.getByRole('button', { name: 'Terbitkan invoice DP' })).toHaveCount(0);
  await downloadPdf(page, row);

  const { payment, body } = await recordPayment(page, dpInvoice, async (form) => {
    await form.getByLabel('Uang diterima (Rp)').fill('1.500.000');
  });
  dpPayment = payment;
  expect(body).toMatchObject({ invoice_id: dpInvoice.id, cash_amount: '1500000', withholding_amount: '0', method: 'BANK_TRANSFER' });
  await expect(
    page.getByText(
      `Pembayaran untuk ${dpInvoice.number} tercatat dan menunggu verifikasi Finance. Lunas dengan Rp 1.500.000 (uang Rp 1.500.000).`,
    ),
  ).toBeVisible();
  // A recorded payment pays nothing until it is verified.
  await expect(row).toContainText('Belum dibayar');

  // The recorder verifies nothing: Sales has no verify button, and the API refuses.
  await page.goto('/clients/payments');
  await expect(page.getByTestId('payment-row').filter({ hasText: dpInvoice.number })).toContainText('Menunggu verifikasi');
  await expect(page.getByRole('button', { name: 'Verifikasi…' })).toHaveCount(0);
  expect(await apiCall(page, 'POST', `/api/v1/client-payments/${payment.id}/verify`, { bank_reference: 'E2E' })).toBe(403);
});

test('Finance verifies the DP with a fresh MFA: the invoice is paid and the receipt is issued', async ({ page }) => {
  expect(dpInvoice).not.toBeNull();
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  const receipt = await verifyPayment(page, dpInvoice as Invoice, dpPayment as Payment, `E2E-DP-${STAMP}`);
  const receiptRow = page.getByTestId('receipt-row').filter({ hasText: receipt });
  await expect(receiptRow).toContainText('Rp 1.500.000');
  await downloadPdf(page, receiptRow);

  await page.goto(projectPage());
  await expect(page.getByTestId('invoice-row').filter({ hasText: dpInvoice?.number ?? 'missing' })).toContainText('Lunas');
  await expect(page.getByTestId('client-video').first()).toContainText('Siap produksi');
});

test('The operator starts production of video 1, and the studio names the client video and its revisions', async ({ page }) => {
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');
  await page.goto(projectPage());
  const first = page.getByTestId('client-video').filter({ hasText: video?.code ?? 'missing' });
  const started = waitForPost(page, `/api/v1/client-projects/${clientProjectId}/videos/${video?.id}/studio-project`);
  await first.getByRole('button', { name: 'Buat proyek studio' }).click();
  expect((await started).status()).toBe(201);
  await expect(first).toContainText('Produksi');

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

test('The Owner renders version 4 and approves it with a fresh MFA', async ({ page }) => {
  test.setTimeout(RENDER_TIMEOUT + 2 * 60_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await renderAndWait(page);
  await page.goto(`/studio/${studioId}?tab=versions`);
  await page.getByRole('button', { name: 'Setujui v4…' }).click();
  const dialog = page.getByTestId('decision-dialog');
  // Approving asks nothing about the client.
  await expect(dialog.getByRole('group', { name: 'Permintaan klien?' })).toHaveCount(0);
  const decided = page.waitForResponse(
    (response) => response.request().method() === 'POST' && /\/decisions$/.test(new URL(response.url()).pathname),
  );
  await dialog.getByRole('button', { name: 'Setujui v4' }).click();
  expect((await decided).status()).toBe(201);
  await expect(page.getByText(/^Versi v4 disetujui\./)).toBeVisible();

  await page.goto(projectPage());
  await expect(page.getByTestId('client-video').filter({ hasText: video?.code ?? 'missing' })).toContainText('Disetujui');
});

test('Sales issues the suggested final invoice and records it paid with PPh 23 withheld and both proofs', async ({ page }) => {
  test.setTimeout(3 * 60_000);
  await signIn(page, 'sales@kbt.test', 'Sales Demo');
  await page.goto(projectPage());
  const suggestion = page.getByTestId('final-invoice-suggestion');
  await expect(suggestion).toContainText('Video pertama sudah masuk review.');
  await suggestion.getByRole('button', { name: 'Terbitkan invoice pelunasan' }).click();
  const dialog = page.getByTestId('issue-invoice-dialog');
  await expect(dialog.getByLabel('Jatuh tempo (hari setelah terbit)')).toHaveValue('7');
  const issued = waitForPost(page, '/api/v1/client-invoices');
  await dialog.getByRole('button', { name: 'Terbitkan invoice' }).click();
  const response = await issued;
  expect(response.status()).toBe(201);
  expect(response.request().postDataJSON()).toEqual({ quote_id: quoteId, kind: 'FINAL', due_in_days: 7 });
  finalInvoice = (await response.json()) as Invoice;
  expect(whole(finalInvoice.amount)).toBe(1_500_000);
  await expect(suggestion).toHaveCount(0);

  finalWithholding = (whole(finalInvoice.amount) * 2) / 100;
  finalCash = whole(finalInvoice.amount) - finalWithholding;
  const slip = `BP-${STAMP}`;
  const { payment, body } = await recordPayment(page, finalInvoice, async (form) => {
    await form.getByLabel('Uang diterima (Rp)').fill(rupiah(finalCash).slice(3));
    await form.getByLabel('PPh 23 dipotong (Rp)').fill(String(finalWithholding));
    await form.getByLabel('Nomor bukti potong (opsional)').fill(slip);
    await form.getByLabel('Bukti transfer (opsional)', { exact: true }).setInputFiles(path.join(MEDIA, 'photo.png'));
    await form.getByLabel('Bukti potong (opsional)', { exact: true }).setInputFiles(path.join(MEDIA, 'photo.png'));
  });
  finalPayment = payment;
  expect(body).toMatchObject({
    invoice_id: finalInvoice.id,
    cash_amount: String(finalCash),
    withholding_amount: String(finalWithholding),
    withholding_ref: slip,
  });
  expect(body.payment_proof_file_id).toMatch(UUID);
  expect(body.withholding_proof_file_id).toMatch(UUID);
  expect(body.payment_proof_file_id).not.toBe(body.withholding_proof_file_id);
  await expect(
    page.getByText(
      `Pembayaran untuk ${finalInvoice.number} tercatat dan menunggu verifikasi Finance. ` +
        `Lunas dengan Rp 1.500.000 (uang ${rupiah(finalCash)} + PPh 23 ${rupiah(finalWithholding)}).`,
    ),
  ).toBeVisible();
  await expect(page.getByTestId('project-payment-row').filter({ hasText: finalInvoice.number })).toContainText('Menunggu verifikasi');
});

test('Finance verifies the final payment: the client owes nothing and the receipt covers the money received', async ({ page }) => {
  expect(finalInvoice).not.toBeNull();
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  expect(await receivablesOfClient(page)).toEqual([finalInvoice?.number]);
  const before = await cashFlowThisMonth(page);

  // The media worker scans both proofs; once clean, the verifier can open them from the dialog.
  await expect
    .poll(
      async () => {
        const entry = await api<{ payment_proof: { scan_status: string } | null; withholding_proof: { scan_status: string } | null }>(
          page,
          'GET',
          `/api/v1/client-payments/${finalPayment?.id}`,
        );
        return [entry.body.payment_proof?.scan_status, entry.body.withholding_proof?.scan_status];
      },
      { timeout: SCAN_TIMEOUT, intervals: [1_000, 2_000] },
    )
    .toEqual(['CLEAN', 'CLEAN']);
  const receipt = await verifyPayment(page, finalInvoice as Invoice, finalPayment as Payment, `E2E-FINAL-${STAMP}`, async (dialog) => {
    await expect(dialog.getByRole('button', { name: 'Buka bukti transfer' })).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Buka bukti potong' })).toBeVisible();
  });
  // The receipt is for the money received, never the tax withheld.
  await expect(page.getByTestId('receipt-row').filter({ hasText: receipt })).toContainText(rupiah(finalCash));
  // The slip number came with the payment: nothing is missing.
  await expect(page.getByTestId('missing-slip-row').filter({ hasText: finalInvoice?.number ?? 'missing' })).toHaveCount(0);

  expect(await receivablesOfClient(page)).toEqual([]);
  const after = await cashFlowThisMonth(page);
  expect(after.cash_in - before.cash_in).toBe(finalCash);
  expect(after.withholding - before.withholding).toBe(finalWithholding);

  await page.goto('/clients/reports');
  await expect(page.getByTestId('receivables-total')).toBeVisible();
  await expect(page.getByTestId('receivable-row').filter({ hasText: CLIENT_NAME })).toHaveCount(0);
  const month = page.getByTestId('cash-flow-row').filter({ hasText: rupiah(after.cash_in) });
  await expect(month).toContainText(rupiah(after.withholding));
});

test('The Owner confirms the rights and makes a delivery link now that the project is paid', async ({ page }) => {
  test.setTimeout(3 * 60_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto(`/studio/${studioId}?tab=delivery`);
  // Each input without confirmed rights links to its asset, where the approver decides.
  await expect(page.getByTestId('rights-summary')).toContainText('0 dari 1 input');
  const open = page.getByRole('link', { name: 'Buka aset di Asset Library' });
  while ((await open.count()) > 0) {
    await open.first().click();
    await page.waitForURL((url) => /^\/assets\/[0-9a-f-]{36}$/.test(url.pathname));
    const form = page.getByTestId('rights-form');
    await form.locator('#rights-note').fill('Foto produk milik klien, izin tertulis ada di surat penawaran.');
    await form.getByRole('button', { name: 'Simpan keputusan' }).click();
    await expect(page.getByTestId('rights-status')).toHaveText('Dikonfirmasi');
    await page.goto(`/studio/${studioId}?tab=delivery`);
    await expect(page.getByTestId('rights-summary')).toBeVisible();
  }
  await expect(page.getByTestId('rights-summary')).toContainText('1 dari 1 input');
  await expect(page.getByTestId('delivery-blocked')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Buat link delivery' })).toBeEnabled();

  await page.getByLabel('Maksimal unduhan').fill('3');
  const created = page.waitForResponse(
    (response) => response.request().method() === 'POST' && /\/creative-projects\/[0-9a-f-]{36}\/deliveries$/.test(new URL(response.url()).pathname),
  );
  await page.getByRole('button', { name: 'Buat link delivery' }).click();
  expect((await created).status()).toBe(201);
  deliveryUrl = await page.getByTestId('delivery-url').inputValue();
  expect(new URL(deliveryUrl).pathname).toMatch(/^\/d\/[0-9a-f-]{36}$/);
  await page.getByRole('button', { name: 'Selesai' }).click();

  // A link alone delivers nothing: the video counts as delivered once the client downloads it.
  await page.goto(projectPage());
  await expect(page.getByTestId('client-video').filter({ hasText: video?.code ?? 'missing' })).toContainText('Disetujui');
});

test('The client downloads the final video with the link, without an account', async ({ browser }) => {
  expect(deliveryUrl, 'the delivery link must have been made').not.toBeNull();
  const context = await browser.newContext({ locale: 'id-ID', timezoneId: 'Asia/Jakarta' });
  try {
    const page = await context.newPage();
    await page.goto(deliveryUrl as string);
    await expect(page.getByRole('heading', { name: 'Unduh video' })).toBeVisible();
    const redeemed = page.waitForResponse(
      (response) => response.request().method() === 'POST' && /^\/api\/v1\/deliveries\/[0-9a-f-]{36}\/redeem$/.test(new URL(response.url()).pathname),
    );
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Unduh video' }).click();
    expect((await redeemed).status()).toBe(200);
    const saved = await download;
    expect(saved.suggestedFilename()).toMatch(/\.mp4$/);
    expect((await readFile(await saved.path())).subarray(4, 8).toString('latin1')).toBe('ftyp');
    await expect(page.getByTestId('redeem-done')).toBeVisible();
  } finally {
    await context.close();
  }
});

test('A second project of the client gets its DP paid', async ({ page, browser }) => {
  expect(clientId).not.toBeNull();
  const today = jakartaToday();
  await signIn(page, 'sales@kbt.test', 'Sales Demo');
  // The first project's video counts as delivered now that the client downloaded it.
  await page.goto(projectPage());
  await expect(page.getByTestId('client-video').filter({ hasText: video?.code ?? 'missing' })).toContainText('Terkirim');

  const created = await api<{ id: string; version: number; current_version: { payload_hash: string; version_no: number } }>(
    page,
    'POST',
    '/api/v1/client-quotes',
    {
      kind: 'BASE',
      client_id: clientId,
      title: `E2E batal ${STAMP}`,
      delivery_due: weeksAhead(6),
      lines: [{ item_code: 'VIDEO_30S', quantity: 1 }],
    },
    { 'Idempotency-Key': randomUUID() },
  );
  expect(created.status, JSON.stringify(created.body)).toBe(201);
  const id = created.body.id;
  const submitted = await api<{ version: number }>(page, 'POST', `/api/v1/client-quotes/${id}/submit`, {
    expected_version: created.body.version,
  });
  expect(submitted.status, JSON.stringify(submitted.body)).toBe(200);

  const ownerContext = await browser.newContext();
  const owner = await ownerContext.newPage();
  await signIn(owner, 'owner@kbt.test', 'Owner Demo');
  // The Owner approves what the API shows now, as the approval dialog does.
  const reviewed = await api<{ current_version: { payload_hash: string } }>(owner, 'GET', `/api/v1/client-quotes/${id}`);
  expect(reviewed.status).toBe(200);
  const approved = await api<{ version: number; current_version: { version_no: number } }>(owner, 'POST', `/api/v1/client-quotes/${id}/approve`, {
    payload_hash: reviewed.body.current_version.payload_hash,
  });
  expect(approved.status, JSON.stringify(approved.body)).toBe(200);
  await ownerContext.close();

  const sent = await api<{ version: number }>(page, 'POST', `/api/v1/client-quotes/${id}/mark-sent`, {
    expected_version: approved.body.version,
    channel: 'EMAIL',
  });
  expect(sent.status, JSON.stringify(sent.body)).toBe(200);
  const accepted = await api<{ project: { id: string; code: string } | null }>(
    page,
    'POST',
    `/api/v1/client-quotes/${id}/accept`,
    { version_no: approved.body.current_version.version_no, accepted_on: today, channel: 'EMAIL' },
    { 'Idempotency-Key': randomUUID() },
  );
  expect(accepted.status, JSON.stringify(accepted.body)).toBe(200);
  cancelled = accepted.body.project;
  expect(cancelled).not.toBeNull();

  const invoice = await api<Invoice>(page, 'POST', '/api/v1/client-invoices', { quote_id: id, kind: 'DP' }, { 'Idempotency-Key': randomUUID() });
  expect(invoice.status, JSON.stringify(invoice.body)).toBe(201);
  const payment = await api<Payment>(
    page,
    'POST',
    '/api/v1/client-payments',
    { invoice_id: invoice.body.id, cash_amount: String(whole(invoice.body.amount)), received_on: today, method: 'BANK_TRANSFER' },
    { 'Idempotency-Key': randomUUID() },
  );
  expect(payment.status, JSON.stringify(payment.body)).toBe(201);

  const financeContext = await browser.newContext();
  const finance = await financeContext.newPage();
  await signIn(finance, 'finance@kbt.test', 'Finance Demo');
  const verified = await api<Payment>(finance, 'POST', `/api/v1/client-payments/${payment.body.id}/verify`, {
    bank_reference: `E2E-DP2-${STAMP}`,
  });
  expect(verified.status, JSON.stringify(verified.body)).toBe(200);
  await financeContext.close();
});

test('The Owner cancels the second project with a fresh MFA, after reading what it does', async ({ page }) => {
  expect(cancelled).not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto(`/clients/projects/${cancelled?.id}`);
  await page.getByRole('button', { name: 'Batalkan proyek…' }).click();
  expect(new URL(page.url()).searchParams.get('cancel')).toBe('1');
  const dialog = page.getByTestId('cancel-project-dialog');
  await expect(dialog.getByRole('button', { name: 'Batal', exact: true })).toBeFocused();
  await expect(dialog).toContainText('DP yang sudah diterima tidak dikembalikan otomatis');
  await dialog.getByLabel('Alasan pembatalan').fill('Klien membatalkan kampanye sebelum produksi.');
  const cancelledResponse = waitForPost(page, `/api/v1/client-projects/${cancelled?.id}/cancel`);
  await dialog.getByRole('button', { name: 'Batalkan proyek' }).click();
  const response = await cancelledResponse;
  expect(response.status()).toBe(200);
  expect(response.request().headers()['idempotency-key']).toMatch(UUID);
  await expect(page.getByText('Proyek dibatalkan.', { exact: false })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Batalkan proyek…' })).toHaveCount(0);
  // The DP stays paid: refunds are separate and need the Owner's approval.
  await expect(page.getByTestId('refund-panel')).toBeVisible();
});

test('Finance asks for a refund of part of the DP', async ({ page }) => {
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  await page.goto(`/clients/projects/${cancelled?.id}`);
  const panel = page.getByTestId('refund-panel');
  await panel.getByRole('button', { name: 'Minta refund…' }).click();
  const dialog = page.getByTestId('refund-request-dialog');
  await dialog.getByLabel('Jumlah refund (Rp)').fill('500.000');
  await dialog.getByLabel('Alasan refund').fill(REFUND_REASON);
  const requested = waitForPost(page, '/api/v1/client-refunds');
  await dialog.getByRole('button', { name: 'Ajukan refund' }).click();
  const response = await requested;
  expect(response.status()).toBe(201);
  expect(response.request().postDataJSON()).toEqual({ client_project_id: cancelled?.id, amount: '500000', reason: REFUND_REASON });
  refundId = ((await response.json()) as { id: string }).id;
  await expect(page.getByText('Refund Rp 500.000 diajukan dan menunggu persetujuan Owner.')).toBeVisible();
  await expect(panel.getByTestId('refund-row').filter({ hasText: REFUND_REASON })).toContainText('Menunggu persetujuan');
  // Finance cannot approve its own request.
  expect(await apiCall(page, 'POST', `/api/v1/client-refunds/${refundId}/approve`)).toBe(403);
});

test('The Owner approves the refund with a fresh MFA before any transfer', async ({ page }) => {
  expect(refundId).not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/clients/refunds');
  const row = page.getByTestId('refund-row').filter({ hasText: REFUND_REASON });
  await row.getByRole('button', { name: 'Setujui…' }).click();
  expect(new URL(page.url()).searchParams.get('approve')).toBe(refundId);
  const dialog = page.getByTestId('approve-refund-dialog');
  const approved = waitForPost(page, `/api/v1/client-refunds/${refundId}/approve`);
  await dialog.getByRole('button', { name: 'Setujui refund' }).click();
  expect((await approved).status()).toBe(200);
  await expect(page.getByText('Refund disetujui. Transfer dilakukan di luar aplikasi, lalu Finance mencatatnya.')).toBeVisible();
  await expect(row).toContainText('Disetujui, belum ditransfer');
});

test('Finance records the transfer and the cash-flow report shows the refund', async ({ page }) => {
  expect(refundId).not.toBeNull();
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  const before = await cashFlowThisMonth(page);
  await page.goto('/clients/refunds');
  const row = page.getByTestId('refund-row').filter({ hasText: REFUND_REASON });
  await row.getByRole('button', { name: 'Catat transfer…' }).click();
  const dialog = page.getByTestId('complete-refund-dialog');
  await expect(dialog.getByLabel('Tanggal transfer')).toHaveValue(jakartaToday());
  await dialog.getByLabel('Referensi transfer bank').fill(`E2E-RF-${STAMP}`);
  const completed = waitForPost(page, `/api/v1/client-refunds/${refundId}/complete`);
  await dialog.getByRole('button', { name: 'Catat transfer' }).click();
  const response = await completed;
  expect(response.status()).toBe(200);
  expect(response.request().postDataJSON()).toEqual({ paid_on: jakartaToday(), bank_reference: `E2E-RF-${STAMP}` });
  await expect(page.getByText('Transfer refund dicatat.')).toBeVisible();
  await expect(row).toContainText('Selesai ditransfer');

  const after = await cashFlowThisMonth(page);
  expect(after.refunds - before.refunds).toBe(500_000);
  await page.goto('/clients/reports');
  await expect(page.getByTestId('cash-flow-row').filter({ hasText: rupiah(after.cash_in) })).toContainText(rupiah(after.refunds));
});

test('Sales links a task to the project; the orchestrator drafts an update that Sales fills and copies', async ({ page }) => {
  expect(clientProjectId).not.toBeNull();
  expect(video).not.toBeNull();
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  await signIn(page, 'sales@kbt.test', 'Sales Demo');

  await page.goto('/tasks');
  await page.locator('#task-bu').selectOption({ label: 'Client Video Services' });
  await page.locator('#task-title').fill(`E2E kabar proyek ${STAMP}`);
  const created = waitForPost(page, '/api/v1/tasks');
  await page.getByRole('button', { name: 'Simpan draft' }).click();
  const createdResponse = await created;
  expect(createdResponse.status()).toBe(201);
  const taskId = ((await createdResponse.json()) as { id: string }).id;

  // A task is linked to the client first, then to one of its open projects.
  await page.goto(`/tasks/${taskId}`);
  const linkPanel = page.getByRole('region', { name: 'Klien' });
  await expect(linkPanel.getByText('Task ini belum ditautkan ke klien.')).toBeVisible();
  await linkPanel.getByLabel('Klien').selectOption({ label: CLIENT_NAME });
  await linkPanel.getByRole('button', { name: 'Tautkan klien' }).click();
  await linkPanel.getByLabel('Proyek').selectOption(clientProjectId ?? '');
  await linkPanel.getByRole('button', { name: 'Tautkan proyek' }).click();
  await expect(linkPanel.getByText(projectCode, { exact: false })).toBeVisible();

  // The scripted provider drafts a project update: fixed text with placeholders, nothing sent.
  const form = page.getByTestId('start-run');
  await form.getByRole('radio', { name: /Rencana & eksekusi/ }).check();
  const started = waitForPost(page, '/api/v1/agent-runs');
  await form.getByRole('button', { name: 'Jalankan AI Orchestrator' }).click();
  const runId = ((await (await started).json()) as { id: string }).id;
  await page.waitForURL((url) => url.pathname === `/agents/runs/${runId}`);
  await expect(page.getByTestId('run-status')).toHaveText('Selesai', { timeout: 60_000 });

  await page.goto(`/tasks/${taskId}`);
  const drafts = page.getByRole('region', { name: 'Draf untuk klien' });
  await expect(drafts.getByText('Kabar proyek')).toBeVisible();
  await expect(drafts.getByText(/menargetkan pengiriman pada \{\{tenggat\}\}/)).toBeVisible();
  await drafts.getByLabel('Video').selectOption(video?.id ?? '');
  const filled = page.waitForResponse(
    (response) => response.request().method() === 'POST' && /\/api\/v1\/client-drafts\/[^/]+\/fill$/.test(new URL(response.url()).pathname),
  );
  await drafts.getByRole('button', { name: 'Isi placeholder' }).click();
  const fillResponse = await filled;
  expect(fillResponse.status()).toBe(200);
  expect(fillResponse.request().postDataJSON()).toEqual({ video_id: video?.id });
  const result = (await fillResponse.json()) as { text: string; unfilled: string[] };
  expect(result.text).toContain(`Halo ${CLIENT_NAME},`);
  expect(result.text).not.toContain('{{');
  expect(result.unfilled).toEqual([]);

  await drafts.getByRole('button', { name: 'Salin teks' }).click();
  await expect(drafts.getByText('Teks disalin. Periksa lalu kirim sendiri.')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(result.text);
});
