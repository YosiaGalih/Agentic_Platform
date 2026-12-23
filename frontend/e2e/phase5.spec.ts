import { expect, test, type Page } from '@playwright/test';

import { signIn } from './support';

/**
 * Phase 5 end-to-end scenario, milestone 1 (docs/phase-5/DESIGN.md): catalog, recipes and inventory of the
 * KOPI_RETAIL unit, through the pages people use.
 *
 * The Owner sets the business-day cutoff, creates the sales channels (Pesan antar with a 20 % platform fee) in
 * Pengaturan Kopi, creates the first item through the form and the rest through the API, the products Kopi Susu
 * (RACIK) and Kopi Botol 1L (STOK) and their three recipes, activates the Kopi Susu recipe from its page and
 * publishes its price there. Sales/CS (kasir) records a KAS_LACI receipt, which asks for a second confirmation
 * naming the cost per base unit, then a syrup batch and a bottle batch, and submits a stock count. Finance, who
 * cannot record any of it, approves the count with a fresh MFA, and the stock card shows the adjustment.
 *
 * The dev stack keeps its database between runs, so every code carries this run's suffix.
 */

test.describe.configure({ mode: 'serial' });

const SFX = Date.now().toString(36).toUpperCase();
const code = (base: string) => `${base}_${SFX}`;
const KOPI = '/api/v1/kopi';
const PESAN_ANTAR = `Pesan antar ${SFX}`;
const SUSU = code('SUSU_SAPI');

interface Created {
  id: string;
  version: number;
  stock_item_id?: string | null;
}

/** Ids of what the Owner created, read by the later tests. */
const ids: Record<string, string> = {};
let unitId = '';
let countId = '';

/** An id the Owner's test recorded; a missing one is a failure of that test, not of this one. */
function idOf(name: string): string {
  const id = ids[name];
  if (!id) {
    throw new Error(`no id recorded for ${name}`);
  }
  return id;
}

async function api<T>(page: Page, method: 'GET' | 'POST' | 'PUT', apiPath: string, body?: unknown): Promise<{ status: number; body: T }> {
  return page.evaluate(
    async ({ method, apiPath, body }) => {
      const me = (await (await fetch('/api/v1/me')).json()) as { csrf_token: string };
      const response = await fetch(apiPath, {
        method,
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const text = await response.text();
      return { status: response.status, body: (text ? JSON.parse(text) : null) as T };
    },
    { method, apiPath, body },
  );
}

async function created<T extends Created>(page: Page, apiPath: string, body: unknown): Promise<T> {
  const result = await api<T>(page, 'POST', apiPath, body);
  expect(result.status, `${apiPath} ${JSON.stringify(result.body)}`).toBe(201);
  return result.body;
}

async function kopiUnit(page: Page): Promise<string> {
  const me = await api<{ business_units: { id: string; code: string }[] }>(page, 'GET', '/api/v1/me');
  const unit = me.body.business_units.find((entry) => entry.code === 'KOPI_RETAIL');
  expect(unit, 'the Owner sees the KOPI_RETAIL unit').toBeTruthy();
  return unit!.id;
}

function mainNav(page: Page) {
  return page.getByRole('navigation', { name: 'Navigasi utama' });
}

test('The Owner sets the cutoff and the channels, and builds the catalog and its recipes', async ({ page }) => {
  test.setTimeout(180_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  unitId = await kopiUnit(page);

  // Pengaturan Kopi: the cutoff hour and the channels, through the page.
  await page.goto('/kopi/settings');
  await expect(page.getByRole('heading', { name: 'Pengaturan Kopi' })).toBeVisible();
  await page.getByLabel('Hari usaha dimulai pukul (WIB)').selectOption('4');
  await page.getByRole('button', { name: 'Simpan jam' }).click();
  await expect(page.getByText('Jam pergantian hari disimpan.')).toBeVisible();

  for (const [channelCode, name, kind] of [
    [code('LANGSUNG'), `Langsung ${SFX}`, 'LANGSUNG'],
    [code('PESAN_ANTAR'), PESAN_ANTAR, 'MARKETPLACE'],
  ] as const) {
    await page.getByLabel('Kode kanal').fill(channelCode);
    await page.getByLabel('Nama kanal').fill(name);
    await page.getByLabel('Jenis kanal').selectOption(kind);
    await page.getByRole('button', { name: 'Tambah kanal' }).click();
    await expect(page.getByText('Kanal ditambahkan.')).toBeVisible();
    await expect(page.locator(`[data-channel-code="${channelCode}"]`)).toBeVisible();
  }
  const pesanAntar = page.locator(`[data-channel-code="${code('PESAN_ANTAR')}"]`);
  await pesanAntar.getByLabel(`Potongan platform ${PESAN_ANTAR} (%)`).fill('20');
  await pesanAntar.getByRole('button', { name: 'Terbitkan potongan' }).click();
  await expect(page.getByText('Potongan platform diterbitkan.')).toBeVisible();
  await expect(pesanAntar).toContainText('potongan 20%');

  // The first item through the form, the rest through the API.
  await page.goto('/kopi/items');
  await page.getByRole('button', { name: 'Bahan baru' }).click();
  await page.getByLabel('Kode', { exact: true }).fill(code('KOPI'));
  await page.getByLabel('Nama', { exact: true }).fill(`Kopi ${SFX}`);
  await page.getByLabel('Satuan dasar', { exact: true }).selectOption('GRAM');
  await page.getByLabel('Nama satuan beli (opsional)').fill('KG');
  await page.getByLabel('Isi satuan beli (dalam satuan dasar)').fill('1000');
  await page.getByRole('button', { name: 'Simpan barang' }).click();
  await page.waitForURL(/\/kopi\/items\/[0-9a-f-]{36}$/);
  ids.KOPI = page.url().split('/').pop()!;
  await expect(page.getByTestId('kopi-item-balance')).toBeVisible();

  const items: [string, string, string, string | null, string | null][] = [
    ['SUSU_SAPI', 'BAHAN', 'ML', 'LITER', '1000'],
    ['SUSU_OAT', 'BAHAN', 'ML', 'LITER', '1000'],
    ['GULA_AREN', 'BAHAN', 'GRAM', 'KG', '1000'],
    ['AIR', 'BAHAN', 'ML', null, null],
    ['SIRUP_GULA_AREN', 'BAHAN_OLAHAN', 'ML', null, null],
    ['GELAS_12', 'KEMASAN', 'PCS', null, null],
    ['GELAS_16', 'KEMASAN', 'PCS', null, null],
    ['BOTOL_1L', 'KEMASAN', 'PCS', null, null],
  ];
  for (const [base, kind, unit, purchase, factor] of items) {
    const item = await created<Created>(page, `${KOPI}/items`, {
      business_unit_id: unitId,
      code: code(base),
      name: `${base.replace(/_/g, ' ').toLowerCase()} ${SFX}`,
      kind,
      base_unit: unit,
      purchase_unit_name: purchase,
      purchase_factor: factor,
      min_stock: '0',
    });
    ids[base] = item.id;
  }

  const kopiSusu = await created<Created>(page, `${KOPI}/products`, {
    business_unit_id: unitId, code: code('KOPI_SUSU'), name: `Kopi Susu ${SFX}`, kind: 'RACIK', position: 1,
  });
  const botol = await created<Created>(page, `${KOPI}/products`, {
    business_unit_id: unitId, code: code('KOPI_BOTOL_1L'), name: `Kopi Botol 1L ${SFX}`, kind: 'STOK', position: 2,
  });
  expect(botol.stock_item_id).toBeTruthy();
  ids.PRODUCT = kopiSusu.id;
  ids.BOTTLE_ITEM = botol.stock_item_id!;

  // Kopi Susu with sizes, a milk choice and an extra shot (a draft, activated from its page below).
  const option = (optionCode: string, name: string, isDefault: boolean, deltas: [string, string][] = []) => ({
    code: optionCode, name, is_default: isDefault, deltas: deltas.map(([item, delta]) => ({ item_id: idOf(item), delta })),
  });
  await created<Created>(page, `${KOPI}/products/${kopiSusu.id}/recipes`, {
    waste_percent: '0',
    note: null,
    lines: [
      { item_id: idOf('KOPI'), quantity: '18' },
      { item_id: idOf('SUSU_SAPI'), quantity: '150' },
      { item_id: idOf('GELAS_12'), quantity: '1' },
    ],
    groups: [
      { code: 'UKURAN', name: 'Ukuran', rule: 'PILIH_SATU', max_select: 1, options: [
        option('REGULER', 'Reguler', true),
        option('BESAR', 'Besar', false, [['SUSU_SAPI', '60'], ['GELAS_12', '-1'], ['GELAS_16', '1']]),
      ] },
      { code: 'SUSU', name: 'Susu', rule: 'PILIH_SATU', max_select: 1, options: [
        option('SAPI', 'Susu sapi', true),
        option('OAT', 'Susu oat', false, [['SUSU_SAPI', '-150'], ['SUSU_OAT', '150']]),
      ] },
      { code: 'TAMBAHAN', name: 'Tambahan', rule: 'TAMBAHAN', max_select: 1, options: [
        option('EXTRA_SHOT', 'Extra shot', false, [['KOPI', '18']]),
      ] },
    ],
  });

  // The two production recipes, activated through the API.
  for (const [output, yieldPerBatch, lines] of [
    ['SIRUP_GULA_AREN', '1000', [['GULA_AREN', '500'], ['AIR', '500']]],
    ['BOTTLE_ITEM', '1', [['KOPI', '30'], ['SUSU_SAPI', '600'], ['SIRUP_GULA_AREN', '100'], ['BOTOL_1L', '1']]],
  ] as const) {
    const recipe = await created<Created>(page, `${KOPI}/items/${idOf(output)}/recipes`, {
      waste_percent: '0',
      standard_yield: yieldPerBatch,
      note: null,
      lines: lines.map(([item, quantity]) => ({ item_id: idOf(item), quantity })),
      groups: [],
    });
    const activated = await api(page, 'POST', `${KOPI}/recipes/${recipe.id}/activate`, { expected_version: recipe.version });
    expect(activated.status, JSON.stringify(activated.body)).toBe(200);
  }

  // On the product page: activate the draft and publish the price, with an add-on for every option code.
  await page.goto(`/kopi/products/${kopiSusu.id}`);
  const recipePanel = page.getByTestId('kopi-recipe').first();
  await recipePanel.getByRole('button', { name: 'Aktifkan resep' }).click();
  await expect(recipePanel.getByRole('button', { name: 'Buat versi baru' })).toBeVisible();
  await page.getByRole('button', { name: 'Ubah harga' }).click();
  await page.getByLabel('Harga dasar (Rp)').fill('22.000');
  await page.getByLabel(`Harga ${PESAN_ANTAR} (Rp, opsional)`).fill('26000');
  await page.getByLabel('Tambahan BESAR (Rp)').fill('5000');
  await page.getByLabel('Tambahan EXTRA_SHOT (Rp)').fill('5000');
  await page.getByRole('button', { name: 'Terbitkan harga' }).click();
  await expect(page.getByTestId('kopi-current-price')).toContainText('Rp 22.000');
  // The Owner holds kopi.costs.read: the HPP of the active recipe is computed by the API.
  await expect(page.getByTestId('kopi-recipe-cost')).toContainText('HPP per unit');
});

test('Sales/CS records a receipt after the second confirmation, two batches and a stock count', async ({ page }) => {
  test.setTimeout(180_000);
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');

  await page.goto('/kopi/receipts');
  await expect(page.getByRole('heading', { name: 'Pembelian' })).toBeVisible();
  // Sales/CS records stock but does not manage the catalog.
  await expect(mainNav(page).getByRole('link', { name: 'Pembelian' })).toBeVisible();
  await expect(mainNav(page).getByRole('link', { name: 'Pengaturan Kopi' })).toHaveCount(0);
  const lines: [string, 'BASE' | 'PURCHASE', string, string][] = [
    ['SUSU_SAPI', 'PURCHASE', '10', '180.000'],
    ['KOPI', 'PURCHASE', '1', '250000'],
    ['GULA_AREN', 'PURCHASE', '2', '60000'],
    ['AIR', 'BASE', '5000', '10000'],
    ['BOTOL_1L', 'BASE', '10', '50000'],
  ];
  for (const [index, [base, unit, quantity, total]] of lines.entries()) {
    const n = index + 1;
    if (n > 1) {
      await page.getByRole('button', { name: 'Tambah baris' }).click();
    }
    await page.getByLabel(`Barang baris ${n}`).selectOption(idOf(base));
    await page.getByLabel(`Satuan baris ${n}`).selectOption(unit);
    await page.getByLabel(`Jumlah baris ${n}`).fill(quantity);
    await page.getByLabel(`Total biaya baris ${n} (Rp)`).fill(total);
  }
  await page.getByRole('button', { name: 'Periksa penerimaan' }).click();
  const preview = page.getByTestId('kopi-receipt-preview');
  await expect(preview).toContainText('Rp 550.000');
  await expect(preview.getByTestId('kopi-receipt-preview-line').first()).toContainText('10.000 ml');
  await expect(preview.getByTestId('kopi-receipt-preview-line').first()).toContainText('Rp 18 per ml');

  const posted = page.waitForResponse((response) => response.request().method() === 'POST' && new URL(response.url()).pathname === `${KOPI}/receipts`);
  await page.getByRole('button', { name: 'Simpan penerimaan' }).click();
  await expect(page.getByTestId('kopi-receipt-confirm')).toContainText(`${SUSU}: Rp 18 per ml`);
  await page.getByRole('button', { name: 'Ya, harga per satuan sudah benar' }).click();
  expect((await posted).status()).toBe(201);
  await expect(page.getByText('Penerimaan dicatat: total Rp 550.000.')).toBeVisible();

  await page.goto('/kopi/production');
  for (const [output, actual] of [['SIRUP_GULA_AREN', '980'], ['BOTTLE_ITEM', '1']] as const) {
    await page.getByLabel('Barang hasil').selectOption(idOf(output));
    await expect(page.getByText(/Hasil standar per batch/)).toBeVisible();
    await page.getByLabel(/^Hasil sebenarnya/).fill(actual);
    const batch = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === `${KOPI}/production-batches`);
    await page.getByRole('button', { name: 'Catat produksi' }).click();
    expect((await batch).status()).toBe(201);
    await expect(page.getByText(/^Produksi dicatat:/)).toBeVisible();
  }

  // 10 000 ml received and 600 ml used by the bottle leave 9 400 ml; the counter finds 9 300 ml.
  await page.goto('/kopi/stock-counts');
  await page.getByLabel(`Hitungan ${SUSU} (ml)`).fill('9300');
  const submitted = page.waitForResponse((response) => response.request().method() === 'POST' && new URL(response.url()).pathname === `${KOPI}/stock-counts`);
  await page.getByRole('button', { name: 'Ajukan opname' }).click();
  const response = await submitted;
  expect(response.status()).toBe(201);
  countId = ((await response.json()) as { id: string }).id;
  await expect(page.getByText('Opname diajukan dan menunggu persetujuan.')).toBeVisible();
  // The counter cannot approve, even their own count.
  await expect(page.getByRole('button', { name: 'Setujui opname' })).toHaveCount(0);
});

test('Finance approves the count with a fresh MFA and the stock card shows the adjustment', async ({ page }) => {
  test.setTimeout(120_000);
  expect(countId).not.toBe('');
  await signIn(page, 'finance@kbt.test', 'Finance Demo');

  await page.goto('/kopi/stock-counts');
  // Finance approves counts but records no stock.
  await expect(mainNav(page).getByRole('link', { name: 'Stock Opname' })).toBeVisible();
  await expect(mainNav(page).getByRole('link', { name: 'Pembelian' })).toHaveCount(0);
  const row = page.locator(`[data-count-id="${countId}"]`);
  await row.getByRole('button', { name: /^Buka opname/ }).click();
  const review = page.getByTestId('kopi-count-review');
  await expect(review.getByTestId('kopi-count-line')).toContainText('9.300 ml');
  await expect(review.getByTestId('kopi-count-line')).toContainText('9.400 ml');
  await expect(review.getByTestId('kopi-count-line')).toContainText('\u2212100 ml');
  await review.getByRole('button', { name: 'Setujui opname' }).click();
  await expect(review.getByText('Disetujui', { exact: true })).toBeVisible();

  await page.goto(`/kopi/items/${idOf('SUSU_SAPI')}`);
  await expect(page.getByTestId('kopi-item-balance')).toContainText('9.300 ml');
  await expect(page.locator('[data-testid="kopi-movement"][data-kind="PENYESUAIAN"]')).toContainText('\u2212100 ml');
});
