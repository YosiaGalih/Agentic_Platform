import { readFile } from 'node:fs/promises';
import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { apiCall, SCAN_TIMEOUT, upload, waitUntilReady } from './media';
import { signIn } from './support';

/**
 * Phase 3 end-to-end scenarios (docs/phase-3/DESIGN.md).
 *
 * Milestone 1, the stock catalogue: a Stock Operator plans an idea, turns a clean upload into a stock item,
 * attests its content facts, writes a metadata version and reads the Adobe Stock checklist, which passes every
 * automatic check and leaves the attestations to a person. Stock data stays in STOCK_VIDEO units: other
 * operators see no Stock menu and get 404 by id.
 *
 * Milestone 2, submissions: the Owner enables Adobe Stock and confirms the clip's rights; the operator asks for
 * approval with the attestations checked and cannot approve; the Owner approves with a fresh MFA; the operator
 * downloads the package file and CSV, records the upload and the acceptance, and the item's timeline shows
 * them; the Owner revokes the clip's rights and the accepted clip must come down.
 *
 * Milestone 3, royalties: the operator imports an Adobe-like sales report (the fixture, with this run's
 * marketplace asset id and the current month put in) through a new mapping into a preview and asks for posting,
 * and cannot approve it; Finance approves with a fresh MFA exactly the totals the dialog shows; the line of the
 * accepted clip matches by itself, the operator matches the other by hand; the monthly report grows by the
 * file's total, the item report and its CSV show the clip, and the item's timeline runs from the idea through
 * the acceptance to the royalty.
 *
 * Runs against the whole stack, the media worker included (the clip must be scanned and probed first).
 */

test.describe.configure({ mode: 'serial' });

const STAMP = Date.now();
const IDEA_TITLE = `E2E ide bar warna ${STAMP}`;
const TASK_TITLE = `E2E task klip stock ${STAMP}`;
const CLIP_TITLE = `E2E klip stock ${STAMP}`;
const METADATA_TITLE = 'Bar warna SMPTE untuk uji siaran televisi';
const KEYWORDS = 'bar warna, smpte, uji siaran, televisi, kalibrasi, sinyal';

let itemId: string | null = null;
let clipAssetId: string | null = null;
let submissionId: string | null = null;
let importId: string | null = null;
const TAKEDOWN_TEXT = 'Hak pakai dicabut — turunkan klip ini di marketplace, lalu tandai Diturunkan.';

function mainNav(page: Page) {
  return page.getByRole('navigation', { name: 'Navigasi utama' }).first();
}

test('A Stock Operator goes from idea to an item whose Adobe checklist passes all but the attestations', async ({
  page,
}) => {
  test.setTimeout(SCAN_TIMEOUT + 90_000);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');

  // The Stock menu leads to the idea board; a new idea is proposed and then accepted.
  await mainNav(page).getByRole('link', { name: 'Stock Video Business' }).click();
  await page.waitForURL((url) => url.pathname === '/stock');
  await mainNav(page).getByRole('link', { name: 'Ide', exact: true }).click();
  await page.waitForURL((url) => url.pathname === '/stock/ideas');
  await page.getByLabel('Judul ide').fill(IDEA_TITLE);
  await page.getByLabel('Konsep').fill('Bar warna standar untuk menguji layar dan siaran.');
  await page.getByLabel('Adobe Stock').check();
  await page.getByRole('button', { name: 'Tambah ide' }).click();
  // A person's idea starts accepted (DESIGN 5.1); only an agent's waits for someone to accept it.
  const idea = page.locator('[data-testid="idea-card"]').filter({ hasText: IDEA_TITLE });
  await expect(idea.getByTestId('idea-status')).toHaveText('Diterima');
  await expect(idea.getByTestId('agent-idea-label')).toHaveCount(0);
  await expect(idea.getByRole('button', { name: 'Terima' })).toHaveCount(0);

  // A task in the stock unit, to link the item to later (the item page's Task panel).
  await page.goto('/tasks');
  await page.locator('#task-bu').selectOption({ label: 'Stock Video Business' });
  await page.locator('#task-title').fill(TASK_TITLE);
  const taskCreated = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/tasks',
  );
  await page.getByRole('button', { name: 'Simpan draft' }).click();
  const taskResponse = await taskCreated;
  expect(taskResponse.status()).toBe(201);
  const taskId = ((await taskResponse.json()) as { id: string }).id;

  // A 1080p clip is uploaded into the stock unit and scanned by the worker.
  const assetId = await upload(page, 'clip_stock_1080p.mp4', CLIP_TITLE);
  clipAssetId = assetId;
  await waitUntilReady(page, assetId);

  // The asset page offers to make it a stock item, linked to the accepted idea.
  await page.goto(`/assets/${assetId}`);
  await page.getByRole('button', { name: 'Jadikan item stock' }).click();
  const ideaSelect = page.getByLabel('Ide stock (opsional)');
  const ideaOption = ideaSelect.locator('option').filter({ hasText: IDEA_TITLE });
  await expect(ideaOption).toHaveText(`${IDEA_TITLE} (Diterima)`);
  await ideaSelect.selectOption((await ideaOption.getAttribute('value')) ?? '');
  const created = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/stock/items',
  );
  await page.getByRole('button', { name: 'Buat item stock' }).click();
  const response = await created;
  expect(response.status()).toBe(201);
  itemId = ((await response.json()) as { id: string }).id;
  await page.waitForURL((url) => url.pathname === `/stock/items/${itemId}`);
  await expect(page.getByRole('heading', { level: 1 })).toContainText(CLIP_TITLE);

  // The rights gate is read live: the upload's rights are not confirmed yet, which blocks only submissions.
  await expect(page.getByTestId('rights-blocks')).toContainText('Hak pakai aset belum dikonfirmasi');

  // A person attests the content facts: no identifiable people or property.
  const facts = page.getByTestId('content-facts-form');
  await facts.getByRole('group', { name: /orang/i }).getByLabel('Tidak').check();
  await facts.getByRole('group', { name: /properti/i }).getByLabel('Tidak').check();
  await facts.getByRole('button', { name: 'Simpan fakta konten' }).click();
  await expect(page.getByText('Fakta konten tersimpan.')).toBeVisible();

  // A metadata version is written by a person.
  const editor = page.getByTestId('metadata-editor');
  await editor.getByLabel(/^Judul/).fill(METADATA_TITLE);
  await editor.getByLabel('Deskripsi').fill('Bar warna SMPTE sebagai sinyal uji untuk kalibrasi layar dan siaran.');
  await editor.getByLabel(/^Kata kunci/).fill(KEYWORDS);
  await editor.getByRole('button', { name: 'Simpan versi metadata' }).click();
  await expect(page.getByText('Versi metadata tersimpan.')).toBeVisible();
  await expect(page.getByTestId('agent-draft-label')).toHaveCount(0);

  // The Adobe Stock checklist: every automatic check passes; the attestations are left for a person.
  const checklist = page.getByTestId('checklist');
  await checklist.getByRole('tab', { name: 'Adobe Stock' }).click();
  await expect(checklist.getByTestId('checklist-passed')).toHaveText('Semua pemeriksaan otomatis lulus');
  const result = (code: string) => checklist.locator(`[data-testid="checklist-item"][data-code="${code}"]`);
  for (const code of ['CONTENT_FACTS', 'DURATION', 'CODEC', 'RESOLUTION', 'TITLE', 'KEYWORDS', 'FILENAME', 'RELEASES']) {
    await expect(result(code), code).toHaveAttribute('data-result', 'PASS');
  }
  for (const code of ['CATEGORY', 'NOT_UPSCALED', 'NO_UNRELEASED_MARKS']) {
    await expect(result(code), code).toHaveAttribute('data-result', 'ATTEST_REQUIRED');
  }
  await expect(checklist.locator('[data-testid="checklist-item"][data-result="FAIL"]')).toHaveCount(0);
  await expect(checklist.getByTestId('checklist-disclaimer')).toHaveText(
    'Checklist lulus tidak menjamin diterima marketplace.',
  );

  // The item is linked to the task after it was made (the API checks the task's unit and the item's version).
  const taskPanel = page.getByTestId('item-task');
  const taskSelect = taskPanel.getByLabel('Task');
  const taskOption = taskSelect.locator('option').filter({ hasText: TASK_TITLE });
  await expect(taskOption).toHaveCount(1);
  await taskSelect.selectOption((await taskOption.getAttribute('value')) ?? '');
  const linked = page.waitForResponse(
    (response) => response.request().method() === 'PUT' && new URL(response.url()).pathname === `/api/v1/stock/items/${itemId}/task`,
  );
  await taskPanel.getByRole('button', { name: 'Simpan task' }).click();
  expect((await linked).status()).toBe(200);
  await expect(page.getByText('Task item tersimpan.')).toBeVisible();
  await expect(page.getByTestId('item-task').getByRole('link', { name: TASK_TITLE })).toHaveAttribute('href', `/tasks/${taskId}`);

  // Linking the first item moved the idea into production, and the catalogue lists the item.
  await page.goto('/stock/ideas');
  await expect(idea.getByTestId('idea-status')).toHaveText('Produksi');
  await page.goto('/stock/items');
  await expect(page.locator(`a[href="/stock/items/${itemId}"]`)).toBeVisible();
});

/** Status and error code of GET requests made from the page with the signed-in session. */
async function statusesOf(page: Page, paths: string[]): Promise<[number, string | undefined][]> {
  return page.evaluate(
    async (urls) =>
      Promise.all(
        urls.map(async (url) => {
          const response = await fetch(url);
          const body = (await response.json().catch(() => ({}))) as { code?: string };
          return [response.status, body.code] as [number, string | undefined];
        }),
      ),
    paths,
  );
}

test('A Creative Operator sees no Stock menu and is refused alike for a real and a made-up item', async ({ page }) => {
  expect(itemId, 'the item must have been created by the previous scenario').not.toBeNull();
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');

  const nav = mainNav(page);
  await expect(nav.getByRole('link', { name: 'Stock Video Business' })).toHaveCount(0);
  await expect(nav.locator('[aria-disabled="true"]').filter({ hasText: 'Stock Video Business' })).toHaveAttribute(
    'title',
    'Anda tidak memiliki akses ke modul ini',
  );

  // No stock permission anywhere: the same 403 whether or not the item exists, so its existence does not leak.
  // (An operator holding stock.read in another unit gets 404; test_stock_items.py covers that, since no dev user
  // has such a role.)
  const madeUp = '00000000-0000-4000-8000-000000000000';
  expect(
    await statusesOf(page, [
      `/api/v1/stock/items/${itemId}`,
      `/api/v1/stock/items/${madeUp}`,
      `/api/v1/stock/items/${itemId}/metadata-versions`,
      `/api/v1/stock/ideas`,
    ]),
  ).toEqual([
    [403, 'PERMISSION_DENIED'],
    [403, 'PERMISSION_DENIED'],
    [403, 'PERMISSION_DENIED'],
    [403, 'PERMISSION_DENIED'],
  ]);

  await page.goto(`/stock/items/${itemId}`);
  await expect(page.getByText('Akses ditolak. Anda tidak memiliki izin untuk tindakan ini.')).toBeVisible();
  await expect(page.getByText(METADATA_TITLE)).toHaveCount(0);
  await expect(page.getByText(CLIP_TITLE)).toHaveCount(0);
});

test('A KOPI marketing operator is refused the stock item too', async ({ page }) => {
  expect(itemId).not.toBeNull();
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  expect(await statusesOf(page, [`/api/v1/stock/items/${itemId}`])).toEqual([[403, 'PERMISSION_DENIED']]);
  await expect(mainNav(page).getByRole('link', { name: 'Stock Video Business' })).toHaveCount(0);
});

/** Decides the asset's rights on its Asset Library page (the only decision offered is the one that changes it). */
async function decideRights(page: Page, assetId: string, note: string, status: string) {
  await page.goto(`/assets/${assetId}`);
  const form = page.getByTestId('rights-form');
  await form.locator('#rights-note').fill(note);
  await form.getByRole('button', { name: 'Simpan keputusan' }).click();
  await expect(page.getByTestId('rights-status')).toHaveText(status);
}

test('The Owner enables Adobe Stock and confirms the clip’s rights', async ({ page }) => {
  expect(clipAssetId, 'the clip must have been uploaded by the first scenario').not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');

  await page.goto('/settings/stock-platforms');
  const adobe = page.locator('[data-testid="platform-row"][data-platform="adobe_stock"]');
  if ((await adobe.getByTestId('platform-state').textContent()) !== 'Aktif') {
    await adobe.getByRole('button', { name: 'Aktifkan' }).click();
  }
  await expect(adobe.getByTestId('platform-state')).toHaveText('Aktif');

  await decideRights(page, clipAssetId ?? '', 'Direkam sendiri oleh tim stock.', 'Dikonfirmasi');
});

test('A Stock Operator asks for approval with every attestation checked and cannot approve it', async ({ page }) => {
  expect(itemId).not.toBeNull();
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await page.goto(`/stock/items/${itemId}`);
  await expect(page.getByTestId('rights-ok')).toBeVisible();

  const panel = page.getByTestId('item-submissions');
  await panel.getByRole('button', { name: 'Minta persetujuan Adobe Stock…' }).click();
  const dialog = page.getByRole('dialog');
  const send = dialog.getByRole('button', { name: 'Kirim ke penyetuju' });
  await expect(dialog.getByRole('checkbox')).toHaveCount(3);
  await expect(send).toBeDisabled();
  for (const box of await dialog.getByRole('checkbox').all()) {
    await box.check();
  }
  const requested = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/stock/submissions',
  );
  await send.click();
  const response = await requested;
  expect(response.status()).toBe(201);
  expect(response.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  expect(Object.keys((response.request().postDataJSON() as { attestations: Record<string, boolean> }).attestations).sort()).toEqual([
    'CATEGORY',
    'NOT_UPSCALED',
    'NO_UNRELEASED_MARKS',
  ]);
  submissionId = ((await response.json()) as { id: string }).id;
  await expect(page.getByText('Pengajuan dikirim ke penyetuju.')).toBeVisible();
  // One open submission per item and marketplace: no second request is offered.
  await expect(panel.getByRole('button', { name: 'Minta persetujuan Adobe Stock…' })).toHaveCount(0);

  // The queue shows it waiting; the operator holds no stock.approve, so there is nothing to approve with.
  await panel.getByRole('link', { name: 'Buka pengajuan' }).click();
  await page.waitForURL((url) => url.pathname === '/stock/submissions' && url.searchParams.get('id') === submissionId);
  await expect(page.getByTestId('submission-status')).toHaveText('Menunggu persetujuan');
  await expect(page.getByRole('button', { name: 'Tinjau & setujui…' })).toHaveCount(0);
  await expect(page.getByText('Menunggu Owner atau Administrator meninjau dan menyetujui pengajuan ini.')).toBeVisible();
  expect(await apiCall(page, 'POST', `/api/v1/stock/submissions/${submissionId}/approve`, { payload_hash: '0'.repeat(64) })).toBe(403);
});

test('The Owner approves with a fresh MFA what the dialog shows', async ({ page }) => {
  expect(submissionId).not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/stock');
  await expect(page.getByTestId('summary-pending')).toHaveText(/^[1-9]\d*\+?$/);
  await page.goto(`/stock/submissions?id=${submissionId}`);

  await page.getByRole('button', { name: 'Tinjau & setujui…' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByTestId('approve-filename')).toHaveText(/^kbt_[a-z0-9]{12}\.mp4$/);
  await expect(dialog.getByTestId('approve-title')).toHaveText(METADATA_TITLE);
  await expect(dialog.getByTestId('approve-keywords')).toContainText('kalibrasi');
  await expect(dialog.getByTestId('approve-attestations')).toContainText('Klip tidak di-upscale dari resolusi lebih rendah.');
  // The dialog is in the address, so the return from a step-up opens it again.
  expect(new URL(page.url()).searchParams.get('approve')).toBe('1');

  const approved = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === `/api/v1/stock/submissions/${submissionId}/approve`,
  );
  await dialog.getByRole('button', { name: 'Setujui pengajuan' }).click();
  const response = await approved;
  expect(response.status()).toBe(200);
  const detail = (await response.json()) as { payload_hash: string; status: string };
  expect(response.request().postDataJSON()).toEqual({ payload_hash: detail.payload_hash });
  await expect(page.getByText('Pengajuan disetujui. File dan CSV siap diunduh.')).toBeVisible();
  await expect(page.getByTestId('submission-status')).toHaveText('Disetujui untuk diunggah');
});

test('The Stock Operator downloads the package, records the upload and the acceptance; the timeline shows them', async ({ page }) => {
  expect(submissionId).not.toBeNull();
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await page.goto(`/stock/submissions?id=${submissionId}`);
  await expect(page.getByTestId('upload-guide')).toContainText('SFTP');

  const fileDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: /^Unduh file kbt_/ }).click();
  const file = await fileDownload;
  expect(file.suggestedFilename()).toMatch(/^kbt_[a-z0-9]{12}\.mp4$/);
  expect(await file.failure()).toBeNull();

  const csvDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh CSV metadata' }).click();
  const csv = await csvDownload;
  expect(csv.suggestedFilename()).toMatch(/^kbt_adobe_stock_\d{8}\.csv$/);
  const text = await readFile((await csv.path()) ?? '', 'utf8');
  expect(text.split('\r\n')[0]).toBe('"Filename","Title","Keywords","Category","Releases"');
  expect(text).toContain(`"${file.suggestedFilename()}","${METADATA_TITLE}"`);

  await page.getByRole('button', { name: 'Tandai sudah dikirim' }).click();
  await expect(page.getByTestId('submission-status')).toHaveText('Diunggah ke marketplace');
  await page.getByLabel('ID aset di marketplace').fill(`E2E-${STAMP}`);
  await page.getByRole('button', { name: 'Tandai diterima' }).click();
  await expect(page.getByTestId('submission-status')).toHaveText('Diterima marketplace');

  await page.goto(`/stock/items/${itemId}`);
  const submissions = page.locator('[data-testid="timeline-entry"][data-event="SUBMISSION_STATUS"]');
  await expect(submissions).toHaveText([
    /Adobe Stock: Menunggu persetujuan/,
    /Adobe Stock: Disetujui untuk diunggah/,
    /Adobe Stock: Diunggah ke marketplace/,
    /Adobe Stock: Diterima marketplace/,
  ]);
  await expect(page.getByTestId('item-submission')).toContainText(`E2E-${STAMP}`);
});

test('The Owner revokes the clip’s rights and the accepted clip must come down', async ({ page }) => {
  expect(clipAssetId).not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await decideRights(page, clipAssetId ?? '', 'Lisensi musik latar ternyata tidak mencakup stock.', 'Dicabut');

  await page.goto(`/stock/items/${itemId}`);
  await expect(page.getByTestId('takedown-banner')).toContainText(TAKEDOWN_TEXT);
  await page.goto(`/stock/submissions?id=${submissionId}`);
  await expect(page.getByTestId('takedown-banner')).toContainText(TAKEDOWN_TEXT);
  await expect(page.getByRole('button', { name: 'Tandai diturunkan' })).toBeVisible();
});

// ---------------------------------------------------------------- Milestone 3: royalties

const MARKETPLACE_ID = `E2E-${STAMP}`;
const SALE_DATE = `${new Date().toISOString().slice(0, 7)}-01`;
const SALE_MONTH = SALE_DATE.slice(0, 7);

/** The fixture report with this run's asset id and sale date, so its SHA-256 and its lines are new. */
async function royaltyReport(): Promise<Buffer> {
  const template = await readFile(path.resolve(__dirname, 'fixtures/royalty_adobe_like.csv'), 'utf8');
  return Buffer.from(template.replaceAll('{{ASSET}}', MARKETPLACE_ID).replaceAll('{{DATE}}', SALE_DATE), 'utf8');
}

/** The UI's money text of a 4-decimal API amount: `USD 1.204,50`. */
function money(amount: string, currency: string): string {
  const [whole = '0', fraction = ''] = amount.split('.');
  let decimals = fraction.replace(/0+$/, '');
  decimals = decimals.padEnd(2, '0');
  return `${currency} ${whole.replace(/\B(?=(\d{3})+(?!\d))/g, '.')},${decimals}`;
}

/** A 4-decimal amount as ten-thousandths, to compare sums without floats. */
function units4(amount: string | null | undefined): bigint {
  return amount ? BigInt(amount.replace('.', '')) : 0n;
}

type ReportRow = { key: string | null; label: string; currency: string; gross: string | null; net: string | null; lines: number };

/** The signed-in reader's report rows of the stock unit (the API computes them; the test only compares). */
async function reportRows(page: Page, groupBy: string): Promise<ReportRow[]> {
  return page.evaluate(
    async ({ groupBy, month }) => {
      const me = (await (await fetch('/api/v1/me')).json()) as { business_units: { id: string; code: string }[] };
      const stock = me.business_units.find((unit) => unit.code === 'STOCK_VIDEO');
      const query = new URLSearchParams({ business_unit_id: stock?.id ?? '', group_by: groupBy, from: month, to: month });
      const response = await fetch(`/api/v1/stock/reports/performance?${query.toString()}`);
      return ((await response.json()) as { rows: ReportRow[] }).rows;
    },
    { groupBy, month: SALE_MONTH },
  );
}

test('A Stock Operator imports a marketplace report into a preview, asks for posting and cannot approve it', async ({ page }) => {
  expect(submissionId, 'the accepted submission comes from milestone 2').not.toBeNull();
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await mainNav(page).getByRole('link', { name: 'Royalti', exact: true }).click();
  await page.waitForURL((url) => url.pathname === '/stock/royalties');

  await page.getByLabel('File laporan (CSV)').setInputFiles({
    name: `adobe-sales-${STAMP}.csv`,
    mimeType: 'text/csv',
    buffer: await royaltyReport(),
  });
  await expect(page.getByTestId('header-columns')).toContainText('8 kolom di file');

  // A new mapping offers only the file's own columns.
  await page.getByLabel('Pemetaan', { exact: true }).selectOption({ label: 'Buat pemetaan baru…' });
  await page.getByLabel('Nama pemetaan').fill(`E2E Adobe ${STAMP}`);
  const choose = async (field: string, column: string) => page.getByLabel(field, { exact: true }).selectOption({ label: column });
  await choose('Tanggal penjualan', 'Sale Date');
  await choose('ID aset di marketplace', 'Content ID');
  await choose('Bruto', 'Gross Revenue');
  await choose('Neto', 'Royalty');
  await choose('Mata uang', 'Currency');
  await choose('Jumlah unit', 'Units');
  await choose('Jenis lisensi', 'License Type');
  await choose('Judul', 'Title');
  await page.getByLabel('Format tanggal').selectOption('YYYY-MM-DD');
  await page.getByRole('button', { name: 'Simpan pemetaan' }).click();
  await expect(page.getByText(`Pemetaan "E2E Adobe ${STAMP}" v1 disimpan.`)).toBeVisible();
  await expect(page.getByTestId('mapping-summary')).toContainText('Content ID');

  const imported = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/stock/royalties/imports',
  );
  await page.getByRole('button', { name: 'Impor ke pratinjau' }).click();
  const response = await imported;
  expect(response.status()).toBe(201);
  expect(response.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  importId = ((await response.json()) as { id: string }).id;
  await page.waitForURL((url) => url.pathname === `/stock/royalties/${importId}`);

  await expect(page.getByTestId('count-OK')).toHaveText('2');
  await expect(page.getByTestId('count-ERROR')).toHaveText('0');
  await expect(page.getByTestId('line-row')).toHaveCount(2);
  await expect(page.getByTestId('line-net').first()).toHaveText('USD 3,30');

  await page.getByRole('button', { name: 'Ajukan posting' }).click();
  await expect(page.getByText('Posting diajukan. Menunggu Finance atau Owner menyetujuinya.')).toBeVisible();
  await expect(page.getByText('Menunggu Finance atau Owner menyetujui posting.')).toBeVisible();
  await expect(page.getByRole('button', { name: /setujui posting/ })).toHaveCount(0);
  expect(await apiCall(page, 'POST', `/api/v1/stock/royalties/imports/${importId}/approve`, { approval_hash: '0'.repeat(64) })).toBe(403);
});

test('Finance approves with a fresh MFA exactly the totals it reviewed; the reports grow by the file', async ({ page }) => {
  expect(importId).not.toBeNull();
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  const monthBefore = (await reportRows(page, 'month')).find((row) => row.key === SALE_MONTH && row.currency === 'USD');

  await page.goto('/stock');
  await expect(page.getByTestId('summary-royalty-pending')).toHaveText(/^[1-9]\d*\+?$/);
  await page.goto(`/stock/royalties/${importId}`);
  const pending = (await page.evaluate(async (id) => (await fetch(`/api/v1/stock/royalties/imports/${id}`)).json(), importId)) as {
    approval_hash: string;
  };

  await page.getByRole('button', { name: 'Tinjau & setujui posting…' }).click();
  const dialog = page.getByRole('dialog');
  const usd = dialog.locator('[data-testid="approve-total"][data-currency="USD"]');
  await expect(usd.getByTestId('total-gross')).toHaveText('USD 15,00');
  await expect(usd.getByTestId('total-net')).toHaveText('USD 4,95');
  await expect(dialog.getByTestId('approve-counts')).toHaveText('OK 2 · Error 0 · Duplikat 0 · Dilewati 0');
  expect(new URL(page.url()).searchParams.get('approve')).toBe('1');

  const approved = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === `/api/v1/stock/royalties/imports/${importId}/approve`,
  );
  await dialog.getByRole('button', { name: 'Setujui posting' }).click();
  const response = await approved;
  expect(response.status()).toBe(200);
  expect(response.request().postDataJSON()).toEqual({ approval_hash: pending.approval_hash });
  await expect(page.getByText('Posting disetujui. Baris royalti dicocokkan ke pengajuan yang diterima.')).toBeVisible();
  // The clip's line matched the accepted submission by its marketplace id; the other waits for a person.
  await expect(page.locator('[data-testid="line-row"]').filter({ hasText: 'Cocok otomatis' })).toHaveCount(1);
  await expect(page.locator('[data-testid="line-row"]').filter({ hasText: 'Belum dicocokkan' })).toHaveCount(1);

  // The month grew by exactly the file's net total (other runs may have posted in the same month).
  const monthAfter = (await reportRows(page, 'month')).find((row) => row.key === SALE_MONTH && row.currency === 'USD');
  expect(units4(monthAfter?.net) - units4(monthBefore?.net)).toBe(49500n);
  await page.goto('/stock/reports');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Laporan performa');
  const monthRow = page.locator('[data-testid="report-row"]').filter({ hasText: SALE_MONTH }).filter({ hasText: 'USD' });
  await expect(monthRow.getByTestId('report-net')).toHaveText(money(monthAfter?.net ?? '0', 'USD'));

  // Per item: the clip links to its page with its own line; the CSV holds the same report.
  await page.getByLabel('Kelompokkan').selectOption({ label: 'Per item' });
  const itemRow = page.locator('[data-testid="report-row"]').filter({ has: page.locator(`a[href="/stock/items/${itemId}"]`) });
  await expect(itemRow.getByTestId('report-net')).toHaveText('USD 3,30');
  await expect(page.locator('[data-testid="report-row"]').filter({ hasText: 'Belum dicocokkan' }).first()).toBeVisible();
  const csvDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh CSV' }).click();
  const csv = await csvDownload;
  expect(csv.suggestedFilename()).toMatch(/^performa-item-.+\.csv$/);
  expect(await csv.failure()).toBeNull();
});

test('The Stock Operator matches the other line by hand; the item runs from the idea to its royalty', async ({ page }) => {
  expect(importId).not.toBeNull();
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await page.goto(`/stock/royalties/${importId}`);

  const unmatched = page.getByTestId('unmatched-line');
  await expect(unmatched).toHaveCount(1);
  const select = unmatched.getByLabel(/^Pengajuan untuk baris/);
  const option = select.locator('option').filter({ hasText: MARKETPLACE_ID });
  await select.selectOption((await option.first().getAttribute('value')) ?? '');
  await unmatched.getByRole('button', { name: 'Cocokkan' }).click();
  await expect(page.getByText(/^Baris \d+ dicocokkan\.$/)).toBeVisible();
  await expect(page.getByTestId('unmatched-line')).toHaveCount(0);
  await expect(page.locator('[data-testid="line-row"]').filter({ hasText: 'Dicocokkan manual' })).toHaveCount(1);

  await page.goto(`/stock/items/${itemId}`);
  const royalty = page.locator('[data-testid="item-royalty-row"]');
  await expect(royalty).toHaveCount(1);
  await expect(royalty.getByTestId('item-royalty-gross')).toHaveText('USD 15,00');
  await expect(royalty.getByTestId('item-royalty-net')).toHaveText('USD 4,95');
  const timeline = page.getByTestId('timeline-entry');
  await expect(timeline.first()).toHaveAttribute('data-event', 'IDEA_CREATED');
  await expect(page.locator('[data-testid="timeline-entry"][data-event="SUBMISSION_STATUS"]').filter({ hasText: 'Diterima marketplace' })).toHaveCount(1);
  await expect(page.locator('[data-testid="timeline-entry"][data-event="ROYALTY_POSTED"]')).toHaveText([/Royalti diposting Adobe Stock: 2 baris/]);
});
