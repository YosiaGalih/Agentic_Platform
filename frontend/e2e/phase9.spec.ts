import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { apiRequest, MEDIA } from './media';
import { signIn } from './support';

/**
 * Phase 9 end-to-end scenarios against the real stack (docs/phase-9/DESIGN.md section 12). Milestone 1: Finance writes
 * down a cost of the coffee shop with its receipt and a large bill for the whole company, the Owner approves the bill,
 * Finance pays it, the figures follow and open their records, and the Owner locks an old month that then takes nothing.
 * Milestone 2: the operator writes a document, the Owner sends it back once and then approves it, a colleague finds it
 * by its words while another unit does not, and the AI follows it and says so. Milestone 3: one question from the top
 * bar finds what a person may open in every module and nothing of another unit, and the page of outside services says
 * what is simulated or done by hand.
 */

test.describe.configure({ mode: 'serial' });

const RUN = Date.now();
const LANDLORD = `Ibu Sri ${RUN}`;
const VENDOR = `Studio Peralatan ${RUN}`;
const SCANNED = 90_000;

/** A day in WIB, as the date field takes it. */
const day = (ahead: number) => new Date(Date.now() + 7 * 3_600_000 + ahead * 86_400_000).toISOString().slice(0, 10);
const thisMonth = () => day(0).slice(0, 7);

let billPath = '';
let documentPath = '';
const GUIDE = `Kiriman teman ngopi ${RUN}`;
/** The scripted provider ends its caption with what a document puts in quotes, so the page shows that it was read. */
const CLOSING = 'Sampai jumpa di kedai';

async function fits(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

interface Statement {
  units: { code: string; result: string; lines: { key: string; amount: string }[] }[];
  company: { amount: string; waiting: { amount: string; count: number } } | null;
}
const statement = async (page: Page) => (await apiRequest<Statement>(page, 'GET', `/api/v1/finance/statement?month=${thisMonth()}`)).body;
const shop = (of: Statement) => of.units.find((unit) => unit.code === 'KOPI_RETAIL')!;

test('Finance writes down a cost of the shop on a phone, with its receipt', async ({ page }) => {
  test.setTimeout(SCANNED + 90_000);
  await page.setViewportSize({ width: 375, height: 740 });
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  const before = shop(await statement(page));
  await page.goto('/finance');
  await expect(page.getByTestId('finance-unit')).toHaveCount(3);
  await fits(page);
  await page.goto('/finance/expenses');
  await fits(page);
  await page.getByRole('link', { name: 'Catat biaya' }).click();
  await page.getByLabel('Untuk unit').selectOption({ label: 'KOPI BUKA TUTUP' });
  await page.getByLabel('Jenis biaya').selectOption('SEWA');
  await page.getByLabel('Jumlah (Rp)').fill('1.500.000');
  await page.getByRole('button', { name: 'Catat biaya' }).click();
  await expect(page.getByText('Tulis dibayar ke siapa.')).toBeVisible();
  await page.getByLabel('Dibayar ke').fill(LANDLORD);
  await fits(page);
  await page.getByRole('button', { name: 'Catat biaya' }).click();
  await page.waitForURL(/\/finance\/expenses\/[0-9a-f-]{36}\?new=1$/);
  await expect(page.getByText(/^Dicatat\. Tambahkan foto struk/)).toBeVisible();
  await expect(page.getByText('Sudah dibayar', { exact: true })).toBeVisible();

  await page.getByLabel(/Tambah foto atau PDF/).setInputFiles(path.join(MEDIA, 'photo.png'));
  await page.getByRole('button', { name: 'Unggah bukti' }).click();
  await expect(page.getByTestId('expense-proof')).toContainText('Bukti 1: foto');
  await fits(page);
  // The real virus scanner looks at it before anyone can save it.
  await expect(async () => {
    await page.reload();
    await expect(page.getByTestId('expense-proof')).toContainText('Bersih', { timeout: 2_000 });
  }).toPass({ timeout: SCANNED });
  const opened = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh bukti 1' }).click();
  expect((await opened).suggestedFilename()).toMatch(/\.png$/);

  // One more cost of the shop, and its result is lower by just that.
  const after = shop(await statement(page));
  expect(Number(after.result)).toBe(Number(before.result) - 1_500_000);
});

test('a large bill for the whole company waits for the Owner', async ({ page }) => {
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  const before = (await statement(page)).company!;
  await page.goto('/finance/expenses/new?unit=company');
  await expect(page.getByLabel('Untuk unit')).toHaveValue('company');
  await page.getByLabel('Jenis biaya').selectOption('PERALATAN');
  await page.getByLabel('Jumlah (Rp)').fill('3.250.000');
  await page.getByLabel('Belum dibayar (tagihan)').check();
  await page.getByLabel('Jatuh tempo').fill(day(2));
  await page.getByLabel('Dibayar ke').fill(VENDOR);
  await page.getByRole('button', { name: 'Catat biaya' }).click();
  await page.waitForURL(/\/finance\/expenses\/[0-9a-f-]{36}\?new=1$/);
  billPath = new URL(page.url()).pathname;
  await expect(page.getByText('Dicatat. Biaya ini menunggu persetujuan Owner sebelum dihitung.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Setujui…' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Tarik kembali…' })).toBeVisible();
  const after = (await statement(page)).company!;
  expect(after.amount).toBe(before.amount);
  expect(after.waiting.count).toBe(before.waiting.count + 1);
});

test('the Owner approves it from the list of what waits, and it counts', async ({ page }) => {
  test.setTimeout(90_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const before = (await statement(page)).company!;
  await page.goto('/');
  await page.getByRole('list', { name: 'Zona departemen' }).getByRole('link', { name: 'Sales & Finance' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Keuangan' })).toBeVisible();
  await page.getByTestId('finance-company').getByRole('link', { name: 'Lihat', exact: true }).click();
  await page.getByTestId('expense-row').filter({ hasText: VENDOR }).getByRole('link').click();
  await page.getByRole('button', { name: 'Setujui…' }).click();
  await expect(page.getByRole('dialog')).toContainText(`Untuk ${VENDOR}, dicatat oleh Finance Demo.`);
  await page.getByRole('dialog').getByRole('button', { name: 'Setujui' }).click();
  await expect(page.getByText('Biaya disetujui dan sekarang dihitung.')).toBeVisible();
  await expect(page.getByText('Belum dibayar', { exact: true })).toBeVisible();
  expect(Number((await statement(page)).company!.amount)).toBe(Number(before.amount) - 3_250_000);

  // It is due soon, so the page of the Owner names it, without saying who is paid.
  await page.goto('/insights');
  const bill = page.getByTestId('recommendation').filter({ hasText: 'Peralatan Rp 3.250.000' }).first();
  await expect(bill).toContainText('Bersama');
  await expect(bill).not.toContainText(VENDOR);
});

test('Finance pays the bill, and every figure opens the records behind it', async ({ page }) => {
  test.setTimeout(90_000);
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  await page.goto(billPath);
  await page.getByRole('button', { name: 'Tandai sudah dibayar…' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Sudah dibayar' }).click();
  await expect(page.getByText('Dicatat sudah dibayar.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Balik…' })).toHaveCount(0); // the Owner approved it

  await page.goto('/finance/cash-flow');
  await page.getByTestId('cash-flow-company').getByRole('button', { name: /Lihat asal angka Biaya bersama yang dibayar/ }).click();
  const rows = page.getByTestId('finance-sources').getByTestId('finance-source');
  await expect(rows.filter({ hasText: '-Rp 3.250.000' }).first()).toBeVisible();
  await page.getByRole('button', { name: 'Tutup', exact: true }).click();

  await page.goto('/finance');
  const saved = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh CSV' }).click();
  expect((await saved).suggestedFilename()).toMatch(/\.csv$/);
  await page.locator('[data-unit="KOPI_RETAIL"] [data-line="COSTS"]').getByRole('button').click();
  await page.getByTestId('finance-source').filter({ hasText: LANDLORD }).getByRole('link').click();
  await expect(page.getByRole('heading', { level: 1, name: 'Sewa Rp 1.500.000' })).toBeVisible();

  // Next month it is copied, checked and sent by a person.
  await page.getByRole('link', { name: 'Salin untuk bulan ini' }).click();
  await expect(page.getByLabel('Jumlah (Rp)')).toHaveValue('1500000');
  await expect(page.getByLabel('Dibayar ke')).toHaveValue(LANDLORD);
  await page.goto('/finance/receivables');
  await expect(page.getByTestId('receivables-amount')).toBeVisible();
});

test('the Owner locks an old month, and nothing is written into it any more', async ({ page, browser }) => {
  test.setTimeout(120_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const months = await apiRequest<{ items: { month: string; over: boolean; locked_at: string | null }[] }>(page, 'GET', '/api/v1/finance/months');
  const month = months.body.items.filter((item) => item.over && item.locked_at === null).at(-1)!.month;
  await page.goto(`/finance?month=${month}`);
  await page.getByRole('button', { name: /^Kunci / }).click();
  await expect(page.getByRole('dialog')).toContainText('tidak bisa dibuka kembali');
  await page.getByRole('dialog').getByRole('button', { name: /^Kunci / }).click();
  await expect(page.getByTestId('finance-lock-state')).toContainText('sudah dikunci oleh Owner Demo');

  const desk = await browser.newContext();
  const finance = await desk.newPage();
  await signIn(finance, 'finance@kbt.test', 'Finance Demo');
  await finance.goto('/finance/expenses/new');
  await finance.getByLabel('Jumlah (Rp)').fill('50.000');
  await finance.getByLabel('Tanggal biaya').fill(`${month}-15`);
  await finance.getByLabel('Dibayar ke').fill(LANDLORD);
  await finance.getByRole('button', { name: 'Catat biaya' }).click();
  await expect(finance.getByRole('main').getByRole('alert')).toContainText('Bulan itu sudah dikunci');
  await desk.close();
});

test('the Auditor reads without writing, and an operator finds the door closed', async ({ page, browser }) => {
  test.setTimeout(90_000);
  await signIn(page, 'auditor@kbt.test', 'Auditor Demo');
  await page.goto(billPath);
  await expect(page.getByRole('heading', { level: 1, name: 'Peralatan Rp 3.250.000' })).toBeVisible();
  await expect(page.getByTestId('expense-actions').getByRole('button')).toHaveCount(0);
  await page.goto('/finance/expenses');
  await expect(page.getByRole('link', { name: 'Catat biaya' })).toHaveCount(0);

  const desk = await browser.newContext();
  const operator = await desk.newPage();
  await signIn(operator, 'stock@kbt.test', 'Stock Operator Demo');
  await operator.goto('/finance');
  await expect(operator.getByText('Keuangan terbuka bagi Owner, Finance, dan Auditor.')).toBeVisible();
  await operator.goto(billPath);
  await expect(operator.getByText('Biaya terbuka bagi Owner, Finance, dan Auditor.')).toBeVisible();
  await desk.close();
});

test('the operator writes a document on a phone and sends it for approval', async ({ page }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 375, height: 740 });
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  await page.goto('/knowledge');
  await fits(page);
  await page.getByRole('link', { name: 'Tulis dokumen' }).click();
  await page.getByLabel('Judul').fill(GUIDE);
  await page.getByLabel('Jenis').selectOption('MEREK');
  await page.getByLabel('Isi', { exact: true }).fill(`# Penutup\nKiriman untuk teman ngopi ditutup dengan "${CLOSING}".\n\n# Sapaan\n- Sapa dengan kamu\n- <b>Jangan</b> huruf besar semua`);
  await page.getByText('Lihat hasilnya').click();
  await expect(page.getByRole('heading', { name: 'Penutup' })).toBeVisible();
  await fits(page);
  await page.getByRole('button', { name: 'Simpan draf' }).click();
  await page.waitForURL(/\/knowledge\/[0-9a-f-]{36}\?saved=1$/);
  documentPath = new URL(page.url()).pathname;
  await expect(page.getByText('Draf tersimpan. Belum berlaku: kirim dulu untuk disetujui.')).toBeVisible();
  await expect(page.getByText('<b>Jangan</b> huruf besar semua')).toBeVisible();
  await fits(page);
  await page.getByRole('button', { name: 'Kirim untuk disetujui…' }).click();
  await fits(page);
  await page.getByRole('dialog').getByRole('button', { name: 'Kirim' }).click();
  await expect(page.getByText('Draf dikirim dan menunggu persetujuan.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Setujui…' })).toHaveCount(0);
});

test('the Owner sends it back once, then approves what was corrected', async ({ page, browser }) => {
  test.setTimeout(120_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/notifications');
  await expect(page.getByText(new RegExp(`${GUIDE}.*menunggu|menunggu.*${GUIDE}`)).first()).toBeVisible();
  await page.goto('/knowledge');
  await page.getByRole('button', { name: 'Lihat drafnya' }).click();
  await page.getByRole('link', { name: new RegExp(GUIDE) }).click();
  await page.getByRole('button', { name: 'Kembalikan…' }).click();
  await page.getByRole('dialog').getByLabel('Alasan').fill('Sapaannya ditulis lengkap');
  await page.getByRole('dialog').getByRole('button', { name: 'Kembalikan' }).click();
  await expect(page.getByText('Draf dikembalikan kepada penulisnya.')).toBeVisible();

  const desk = await browser.newContext();
  const writer = await desk.newPage();
  await signIn(writer, 'kopi@kbt.test', 'Kopi Marketing Demo');
  await writer.goto(documentPath);
  await expect(writer.getByText(/^Dikembalikan oleh Owner Demo/)).toContainText('Sapaannya ditulis lengkap');
  await writer.getByRole('link', { name: 'Ubah draf' }).click();
  await writer.getByLabel('Isi', { exact: true }).fill(`# Penutup\nKiriman untuk teman ngopi ditutup dengan "${CLOSING}".\n\n# Sapaan\nSapa pembaca dengan kamu, seperti teman satu meja.`);
  await writer.getByRole('button', { name: 'Simpan draf' }).click();
  await writer.getByRole('button', { name: 'Kirim untuk disetujui…' }).click();
  await writer.getByRole('dialog').getByRole('button', { name: 'Kirim' }).click();
  await expect(writer.getByText('Draf dikirim dan menunggu persetujuan.')).toBeVisible();

  await page.reload();
  await expect(page.getByText('Sapa pembaca dengan kamu, seperti teman satu meja.')).toBeVisible();
  await page.getByRole('button', { name: 'Setujui…' }).click();
  await expect(page.getByRole('dialog')).toContainText('langsung berlaku');
  await page.getByRole('dialog').getByRole('button', { name: 'Setujui' }).click();
  await expect(page.getByText('Versi 1 disetujui.')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Yang berlaku sekarang' })).toContainText('Berlaku');
  await writer.reload();
  await expect(writer.getByRole('region', { name: 'Yang berlaku sekarang' })).toBeVisible();
  await desk.close();
});

test('a colleague finds it by its words, and another unit does not', async ({ page, browser }) => {
  test.setTimeout(90_000);
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  await page.goto('/knowledge');
  await expect(page.getByRole('link', { name: 'Tulis dokumen' })).toHaveCount(0);
  await page.getByLabel('Cari di dokumen yang berlaku').fill(`teman ngopi ${RUN}`);
  await page.getByRole('button', { name: 'Cari', exact: true }).click();
  await page.getByRole('link', { name: new RegExp(GUIDE) }).click();
  await expect(page.getByRole('heading', { level: 1, name: GUIDE })).toBeVisible();
  await expect(page.getByTestId('knowledge-actions')).toHaveCount(0);

  const desk = await browser.newContext();
  const other = await desk.newPage();
  await signIn(other, 'stock@kbt.test', 'Stock Operator Demo');
  await other.goto(`/knowledge?q=${RUN}`);
  await expect(other.getByText(`Tidak ada dokumen berlaku yang memuat “${RUN}”.`)).toBeVisible();
  await other.goto(documentPath);
  await expect(other.getByText('Dokumen ini tidak ditemukan.')).toBeVisible();
  await desk.close();
});

test('the AI follows the document in its draft and says which one it read', async ({ page }) => {
  test.setTimeout(120_000);
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  await page.goto('/marketing');
  await page.getByRole('button', { name: 'Minta AI' }).click();
  const form = page.getByTestId('ask-ai');
  await form.getByLabel('Tentang apa').fill('Teman ngopi petang');
  await form.getByRole('button', { name: 'Minta sekarang' }).click();
  await page.waitForURL(/\/agents\/runs\/[0-9a-f-]{36}$/);
  const run = new URL(page.url()).pathname;
  await expect(page.getByTestId('run-status')).toHaveText('Selesai', { timeout: 60_000 });
  const read = page.getByRole('region', { name: 'Dokumen yang dibaca AI' }).getByRole('link', { name: new RegExp(GUIDE) });
  await expect(read).toBeVisible();
  await page.getByRole('link', { name: 'Buka drafnya di kalender' }).click();
  await expect(page.getByTestId('post-state')).toHaveText('Draf');
  await expect(page.getByTestId('post-text')).toContainText(CLOSING);
  await page.goto(run);
  await read.click();
  await expect(page.getByRole('region', { name: 'Yang berlaku sekarang' })).toContainText(CLOSING);
});

test('one question from the top bar finds a customer, an order and a document, each only for who may open it', async ({ page, browser }) => {
  test.setTimeout(120_000);
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');
  const name = `Pelanggan Petang ${RUN}`;
  const units = await apiRequest<{ business_units: { id: string; code: string }[] }>(page, 'GET', '/api/v1/me');
  const shopId = units.body.business_units.find((unit) => unit.code === 'KOPI_RETAIL')!.id;
  const made = await apiRequest<{ id: string }>(page, 'POST', '/api/v1/kopi/customers', { business_unit_id: shopId, name, phone: '6281234567890' });
  expect(made.status, JSON.stringify(made.body)).toBe(201);
  await page.goto('/');
  const box = page.getByRole('search', { name: 'Cari di seluruh kantor' }).getByRole('searchbox');
  await box.fill(String(RUN));
  await box.press('Enter');
  await page.waitForURL(/\/search\?q=/);
  await expect(page.getByRole('link', { name: new RegExp(GUIDE) })).toBeVisible();
  await page.getByRole('link', { name: new RegExp(name) }).click();
  await expect(page.getByRole('heading', { name })).toBeVisible();

  // A telephone number is in no index, also for who may read it on the customer's own page.
  await page.goto('/search?q=6281234567890');
  await expect(page.getByText('Tidak ada yang cocok dengan “6281234567890”.')).toBeVisible();

  const desk = await browser.newContext();
  const other = await desk.newPage();
  await signIn(other, 'stock@kbt.test', 'Stock Operator Demo');
  await other.goto(`/search?q=${RUN}`);
  await expect(other.getByText(`Tidak ada yang cocok dengan “${RUN}”.`)).toBeVisible();
  await expect(other.getByText(/Dicari di:/)).not.toContainText('Pelanggan');

  await other.setViewportSize({ width: 375, height: 760 });
  await other.goto('/');
  await fits(other);
  await expect(other.getByRole('button', { name: 'Keluar' })).toBeInViewport({ ratio: 1 });
  await other.getByRole('link', { name: 'Cari di seluruh kantor' }).click();
  await expect(other.getByRole('heading', { level: 1, name: 'Cari' })).toBeVisible();
  await fits(other);
  await desk.close();
});

test('the page of outside services says what is simulated and what is done by hand', async ({ page, browser }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/settings/integrations');
  await expect(page.getByRole('article', { name: /Claude/ })).toContainText('Simulasi');
  await expect(page.getByRole('article', { name: /Facebook/ })).toContainText('Dengan tangan');
  await expect(page.locator('main').getByRole('textbox')).toHaveCount(0); // no key is typed here
  await page.setViewportSize({ width: 375, height: 760 });
  await fits(page);

  const desk = await browser.newContext();
  const other = await desk.newPage();
  await signIn(other, 'kopi@kbt.test', 'Kopi Marketing Demo');
  await other.goto('/settings/integrations');
  await expect(other.getByRole('article')).toHaveCount(0);
  await desk.close();
});
