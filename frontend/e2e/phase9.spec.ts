import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { apiRequest, MEDIA } from './media';
import { signIn } from './support';

/**
 * Phase 9 end-to-end scenarios against the real stack (docs/phase-9/DESIGN.md section 12). Milestone 1: Finance writes
 * down a cost of the coffee shop with its receipt and a large bill for the whole company, the Owner approves the bill,
 * Finance pays it, the figures follow and open their records, and the Owner locks an old month that then takes nothing.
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
