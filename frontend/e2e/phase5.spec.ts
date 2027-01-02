import { randomUUID } from 'node:crypto';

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
 * Milestone 2, at the cashier screen: Sales/CS takes a direct order of 2 × Kopi Susu (Besar, Susu oat) and a Kopi
 * Botol 1L, priced by the API at Rp 151.000 and paid in cash; a Pesan antar order with the channel's promo paid
 * through the marketplace; an order with a 20 % discount, above the policy, that waits for the Owner; and a
 * confirmed order cancelled "belum dibuat", which puts its stock back. Sales/CS asks for a refund on the first
 * order; the Owner approves the discount and the refund with a fresh MFA; Sales/CS confirms the discounted order
 * and records the refund as paid out.
 *
 * Milestone 3: the milk price rises (a receipt at Rp 25 per ml) and the report of the orders already confirmed
 * keeps its HPP; the cashier records the opening float and a cash out in Kas Laci; Finance closes the business
 * day with a cash shortfall and a note; the daily report, now Final, matches the figures worked out by hand
 * below; Finance records the Pesan antar payout. A closed day refuses every later cash entry.
 *
 * The dev stack keeps its database between runs, so every code carries this run's suffix. A closed business day
 * cannot be reopened, so the scenario runs once per business day on one database: a second run on the same day
 * stops at the first test and says so (docs/runbooks/KOPI_OPERATIONS.md, resetting the dev data).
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
/** Orders of milestone 2: the paid direct order (refunded later) and the order waiting for its discount. */
const orders = { paid: '', paidNumber: '', discounted: '' };

/** An id the Owner's test recorded; a missing one is a failure of that test, not of this one. */
function idOf(name: string): string {
  const id = ids[name];
  if (!id) {
    throw new Error(`no id recorded for ${name}`);
  }
  return id;
}

async function api<T>(
  page: Page,
  method: 'GET' | 'POST' | 'PUT',
  apiPath: string,
  body?: unknown,
  idempotencyKey?: string,
): Promise<{ status: number; body: T }> {
  return page.evaluate(
    async ({ method, apiPath, body, idempotencyKey }) => {
      const me = (await (await fetch('/api/v1/me')).json()) as { csrf_token: string };
      const headers: Record<string, string> = { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token };
      if (idempotencyKey) {
        headers['Idempotency-Key'] = idempotencyKey;
      }
      const response = await fetch(apiPath, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const text = await response.text();
      return { status: response.status, body: (text ? JSON.parse(text) : null) as T };
    },
    { method, apiPath, body, idempotencyKey },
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
  // Milestone 3 closes today's business day, which nothing can reopen: an earlier run on this database today
  // leaves nothing for this one to record, so say that instead of failing somewhere later.
  const today = await api<{ business_date: string }>(page, 'GET', `${KOPI}/settings?business_unit_id=${unitId}`);
  const preview = await api<{ closed: boolean }>(page, 'GET', `${KOPI}/day-closes/${today.body.business_date}/preview?business_unit_id=${unitId}`);
  expect(preview.status).toBe(200);
  expect(
    preview.body.closed,
    `business day ${today.body.business_date} of the dev KOPI_RETAIL unit is already closed by an earlier run; reset the dev data (KOPI_OPERATIONS.md) or run again on the next business day`,
  ).toBe(false);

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
  await page.getByLabel('Tambahan OAT (Rp)').fill('6000');
  await page.getByRole('button', { name: 'Terbitkan harga' }).click();
  await expect(page.getByTestId('kopi-current-price')).toContainText('Rp 22.000');
  // The Owner holds kopi.costs.read: the HPP of the active recipe is computed by the API.
  await expect(page.getByTestId('kopi-recipe-cost')).toContainText('HPP per unit');

  // For milestone 2: the bottle's price, and a 10 % promo on Pesan antar for today's business day.
  await created<Created>(page, `${KOPI}/products/${botol.id}/prices`, { base_price: '85000', channel_prices: [], option_add_ons: [] });
  const settings = await api<{ business_date: string }>(page, 'GET', `${KOPI}/settings?business_unit_id=${unitId}`);
  const channels = await api<{ items: { id: string; code: string }[] }>(page, 'GET', `${KOPI}/channels?business_unit_id=${unitId}`);
  const pesanAntarId = channels.body.items.find((channel) => channel.code === code('PESAN_ANTAR'))!.id;
  await created<Created>(page, `${KOPI}/channels/${pesanAntarId}/promos`, {
    promo_percent: 10,
    starts_on: settings.body.business_date,
    ends_on: settings.body.business_date,
  });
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

test('the Owner calls off a receipt that was typed wrong, and the stock is as if it never came', async ({ page, browser }) => {
  test.setTimeout(120_000);
  const till = await browser.newContext();
  const cashier = await till.newPage();
  await signIn(cashier, 'kasir@kbt.test', 'Kasir Demo');
  const today = (await api<{ business_date: string }>(cashier, 'GET', `${KOPI}/settings?business_unit_id=${unitId}`)).body.business_date;
  // Ten cartons of milk for Rp 1.800.000: a nought too many.
  const wrong = {
    business_unit_id: unitId,
    supplier_id: null,
    received_on: today,
    payment_source: 'TRANSFER',
    note: null,
    lines: [{ item_id: idOf('SUSU_SAPI'), entered_in: 'PURCHASE', quantity: '10', total_cost: '1800000' }],
  };
  const receipt = await api<Created>(cashier, 'POST', `${KOPI}/receipts`, wrong, randomUUID());
  expect(receipt.status, JSON.stringify(receipt.body)).toBe(201);
  await cashier.goto('/kopi/receipts');
  await expect(cashier.getByTestId('kopi-receipt-row').filter({ hasText: 'Rp 1.800.000' })).toBeVisible();
  await expect(cashier.getByRole('button', { name: /^Batalkan penerimaan/ })).toHaveCount(0);
  await till.close();

  await page.setViewportSize({ width: 375, height: 740 });
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/kopi/receipts');
  const row = page.getByTestId('kopi-receipt-row').filter({ hasText: 'Rp 1.800.000' });
  await row.getByRole('button', { name: /^Batalkan penerimaan/ }).click();
  const dialog = page.getByRole('dialog', { name: 'Batalkan penerimaan Rp 1.800.000?' });
  await dialog.getByLabel('Alasan').fill('Kelebihan satu nol');
  await dialog.getByRole('button', { name: 'Batalkan penerimaan' }).click();
  await expect(row).toContainText('Kelebihan satu nol');
  await expect(row.getByRole('button')).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);

  await page.goto(`/kopi/items/${idOf('SUSU_SAPI')}`);
  await expect(page.getByTestId('kopi-item-balance')).toContainText('9.300 ml');
  await expect(page.getByTestId('kopi-item-balance')).toContainText('Rp 18');
  await expect(page.locator('[data-testid="kopi-movement"][data-kind="PENERIMAAN_BATAL"]')).toContainText('Penerimaan dibatalkan');
});

// ---------------------------------------------------------------------------------------------- milestone 2
function productButton(page: Page, name: string) {
  return page.getByTestId('kopi-product-grid').getByRole('button', { name: new RegExp(`^${name} ${SFX}`) });
}

/** Taps a product with options, picks the given choices (the defaults stay for the rest) and adds it. */
async function addWithOptions(page: Page, name: string, choices: RegExp[] = []) {
  await productButton(page, name).click();
  const panel = page.getByTestId('kopi-option-panel');
  for (const choice of choices) {
    await panel.getByRole('radio', { name: choice }).check();
  }
  await panel.getByRole('button', { name: 'Tambah ke pesanan' }).click();
  await expect(panel).toHaveCount(0);
}

/** The draft the screen created, named in the address so a reloaded tablet carries on with it. */
async function draftId(page: Page): Promise<string> {
  await page.waitForURL(/[?&]order=[0-9a-f-]{36}/);
  return new URL(page.url()).searchParams.get('order')!;
}

async function confirmOrder(page: Page): Promise<string> {
  await page.getByRole('button', { name: 'Konfirmasi' }).click();
  const number = page.getByTestId('kopi-order-number');
  await expect(number).toHaveText(/^PSN\//);
  return (await number.textContent())!;
}

async function payAndFinish(page: Page, method: 'Tunai' | 'Marketplace', amount: string) {
  const bar = page.getByTestId('kopi-payment-bar');
  await bar.getByRole('button', { name: method }).click();
  await expect(bar.getByLabel('Jumlah (Rp)')).toHaveValue(amount);
  await bar.getByRole('button', { name: 'Catat pembayaran' }).click();
  await expect(bar.getByText('Lunas', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Tandai selesai' }).click();
  await expect(page.getByText(/^Pesanan PSN\/.+ selesai\.$/)).toBeVisible();
}

async function onHand(page: Page, itemId: string): Promise<number> {
  const stock = await api<{ items: { item_id: string; on_hand: string }[] }>(page, 'GET', `${KOPI}/stock?business_unit_id=${unitId}`);
  return Number(stock.body.items.find((row) => row.item_id === itemId)!.on_hand);
}

test('Sales/CS takes orders at the cashier screen and asks for a refund', async ({ page }) => {
  test.setTimeout(240_000);
  expect(unitId).not.toBe('');
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');
  await page.goto('/kopi/kasir');
  await expect(page.getByRole('heading', { name: 'Kasir' })).toBeVisible();
  await expect(mainNav(page).getByRole('link', { name: 'Kasir' })).toBeVisible();
  const channel = page.getByLabel('Kanal', { exact: true });

  // 1. Direct: 2 × Kopi Susu (Besar, Susu oat) and a Kopi Botol 1L; the API prices it at Rp 151.000.
  await channel.selectOption({ label: `Langsung ${SFX}` });
  await addWithOptions(page, 'Kopi Susu', [/^Besar/, /^Susu oat/]);
  orders.paid = await draftId(page);
  await page.getByRole('button', { name: new RegExp(`^Tambah 1 \u00d7 Kopi Susu ${SFX}`) }).click();
  await productButton(page, 'Kopi Botol 1L').click();
  await expect(page.getByTestId('kopi-order-total')).toHaveText('Rp 151.000');
  // No oat milk was ever received: the order still goes through, with a warning.
  await expect(page.getByTestId('kopi-stock-warnings')).toContainText('akan negatif (\u2212300 ml)');
  orders.paidNumber = await confirmOrder(page);
  await payAndFinish(page, 'Tunai', '151.000');

  // 2. Pesan antar: its own price (Rp 26.000), the 10 % promo and the platform fee, paid through the marketplace.
  await channel.selectOption({ label: PESAN_ANTAR });
  await addWithOptions(page, 'Kopi Susu');
  const totals = page.getByTestId('kopi-order-totals');
  await expect(page.getByTestId('kopi-order-total')).toHaveText('Rp 23.400');
  await expect(totals).toContainText('Promo kanal 10%');
  await expect(totals).toContainText('Potongan platform 20%');
  await confirmOrder(page);
  await expect(page.getByTestId('kopi-payment-bar').getByRole('button', { name: 'Tunai' })).toHaveCount(0);
  await payAndFinish(page, 'Marketplace', '23.400');

  // 3. A 20 % discount is above the policy (10 %): the order waits for the Owner; the cashier moves on.
  await channel.selectOption({ label: `Langsung ${SFX}` });
  await addWithOptions(page, 'Kopi Susu');
  orders.discounted = await draftId(page);
  await expect(page.getByTestId('kopi-order-total')).toHaveText('Rp 22.000');
  await page.getByLabel('Diskon', { exact: true }).selectOption('PERSEN');
  await page.getByLabel('Nilai diskon (%)').fill('20');
  await page.getByRole('button', { name: 'Terapkan diskon' }).click();
  await expect(page.getByText('Menunggu persetujuan diskon Owner')).toBeVisible();
  await expect(page.getByTestId('kopi-order-total')).toHaveText('Rp 17.600');
  await expect(page.getByRole('button', { name: 'Konfirmasi' })).toBeDisabled();
  await page.getByRole('button', { name: 'Tunda, pesanan baru' }).click();
  await expect(page.getByText('Draf disimpan; buka lagi dari daftar Pesanan.')).toBeVisible();

  // 4. A confirmed order cancelled before it was made puts its stock back.
  await channel.selectOption({ label: `Langsung ${SFX}` });
  await addWithOptions(page, 'Kopi Susu');
  await expect(page.getByTestId('kopi-order-total')).toHaveText('Rp 22.000');
  const before = await onHand(page, idOf('SUSU_SAPI'));
  await confirmOrder(page);
  expect(await onHand(page, idOf('SUSU_SAPI'))).toBe(before - 150);
  await page.getByRole('button', { name: 'Batalkan pesanan' }).click();
  const cancel = page.getByTestId('kopi-cancel-order-dialog');
  await cancel.getByLabel('Alasan pembatalan').fill('Pelanggan tidak jadi');
  await cancel.getByRole('radio', { name: /^Belum dibuat/ }).check();
  await cancel.getByRole('button', { name: 'Batalkan pesanan' }).click();
  await expect(page.getByText('Pesanan dibatalkan.')).toBeVisible();
  expect(await onHand(page, idOf('SUSU_SAPI'))).toBe(before);

  // 5. A refund on the paid order waits for the Owner.
  await page.goto(`/kopi/orders/${orders.paid}`);
  await expect(page.getByRole('heading', { name: orders.paidNumber })).toBeVisible();
  // Sales/CS sees no HPP.
  await expect(page.getByRole('columnheader', { name: 'HPP' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Minta refund' }).click();
  const refund = page.getByTestId('kopi-refund-dialog');
  await expect(refund).toContainText('Bisa direfund: Rp 151.000');
  await refund.getByLabel('Jumlah refund (Rp)').fill('33.000');
  await refund.getByLabel('Alasan').fill('Satu minuman tumpah');
  await refund.getByRole('button', { name: 'Kirim permintaan' }).click();
  await expect(page.getByText('Refund diminta; menunggu persetujuan Owner.')).toBeVisible();
  await expect(page.getByTestId('kopi-refund-row')).toContainText('Menunggu persetujuan');
});

test('The Owner approves the discount and the refund with a fresh MFA', async ({ page }) => {
  test.setTimeout(120_000);
  expect(orders.discounted).not.toBe('');
  await signIn(page, 'owner@kbt.test', 'Owner Demo');

  await page.goto(`/kopi/orders/${orders.discounted}`);
  await page.getByRole('button', { name: 'Putuskan diskon' }).click();
  const decision = page.getByTestId('kopi-discount-dialog');
  await expect(decision.getByRole('button', { name: 'Batal' })).toBeFocused();
  await expect(decision).toContainText('Diskon 20%');
  await expect(decision).toContainText('Rp 4.400');
  await expect(decision).toContainText('Rp 17.600');
  await decision.getByRole('button', { name: 'Setujui diskon' }).click();
  await expect(page.getByText('Diskon disetujui Owner.')).toBeVisible();

  await page.goto('/kopi/refunds');
  const row = page.getByTestId('kopi-refund-row').filter({ hasText: orders.paidNumber });
  await expect(row).toContainText('Rp 33.000');
  const approved = page.waitForResponse((r) => r.request().method() === 'POST' && /\/refunds\/[0-9a-f-]{36}\/approve$/.test(new URL(r.url()).pathname));
  await row.getByRole('button', { name: 'Setujui refund' }).click();
  expect((await approved).status()).toBe(200);
  await page.getByLabel('Status').selectOption('APPROVED');
  await expect(row).toContainText('Disetujui, belum dibayar');
});

test('Sales/CS confirms the approved discount and records the refund as paid out', async ({ page }) => {
  test.setTimeout(120_000);
  expect(orders.discounted).not.toBe('');
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');

  await page.goto(`/kopi/kasir?order=${orders.discounted}`);
  await expect(page.getByText('Diskon disetujui Owner. Pesanan bisa dikonfirmasi.')).toBeVisible();
  await expect(page.getByTestId('kopi-order-total')).toHaveText('Rp 17.600');
  await confirmOrder(page);
  await payAndFinish(page, 'Tunai', '17.600');

  await page.goto('/kopi/refunds');
  await page.getByLabel('Status').selectOption('APPROVED');
  const row = page.getByTestId('kopi-refund-row').filter({ hasText: orders.paidNumber });
  await row.getByRole('button', { name: 'Sudah dibayar' }).click();
  const completed = page.waitForResponse((r) => r.request().method() === 'POST' && /\/refunds\/[0-9a-f-]{36}\/complete$/.test(new URL(r.url()).pathname));
  await row.getByRole('button', { name: 'Catat sudah dibayar' }).click();
  expect((await completed).status()).toBe(200);
  await page.getByLabel('Status').selectOption('COMPLETED');
  await expect(row).toContainText('Selesai dibayar');
});


// ---------------------------------------------------------------------------------------------- milestone 3
/*
 * The day's figures, worked out by hand from the scenario above (costs per base unit: Kopi Rp 250 per gram,
 * Susu sapi Rp 18 per ml, Gula aren Rp 30 per gram, Air Rp 2 per ml, Botol Rp 5.000; Susu oat and the cups were
 * never received, so they cost nothing yet):
 *
 * - Sirup gula aren: (500 g x 30 + 500 ml x 2) / 980 ml = Rp 16,326531 per ml.
 * - Kopi Botol 1L: 30 g x 250 + 600 ml x 18 + 100 ml x 16,326531 + 5.000 = Rp 24.932,6531.
 * - Kopi Susu Besar, Susu oat: 18 g x 250 + 60 ml x 18 = Rp 5.580; Kopi Susu (Reguler, Susu sapi): Rp 7.200.
 * - Orders: 2 x 5.580 + 24.932,6531 (Rp 151.000, cash), 7.200 (Pesan antar, Rp 23.400, fee 20 % = Rp 4.680),
 *   7.200 (Rp 17.600 after the approved discount, cash); the cancelled order is not a sale.
 * - Net sales Rp 192.000; HPP Rp 50.492,6531, shown Rp 50.493; gross profit 192.000 - 4.680 - 50.492,6531,
 *   shown Rp 136.827.
 * - Cash expected: float 500.000 + cash received 168.600 - cash refund 33.000 - cash out (the receipt paid from
 *   the drawer, 550.000, and 15.000 for ice) = Rp 70.600; Finance counts Rp 70.000, Rp 600 short.
 * - Pesan antar should pay 23.400 - 4.680 = Rp 18.720.
 */
const HAND = {
  net: 'Rp 192.000',
  fee: 'Rp 4.680',
  hpp: 'Rp 50.493',
  grossProfit: 'Rp 136.827',
  expectedCash: 'Rp 70.600',
  payout: 'Rp 18.720',
};
let businessDate = '';

interface DailyReport {
  status: string;
  summary: { order_count: number; net: string; platform_fee: string; hpp: string; gross_profit: string };
}

async function dailyReport(page: Page): Promise<DailyReport> {
  const report = await api<DailyReport>(page, 'GET', `${KOPI}/reports/daily/${businessDate}?business_unit_id=${unitId}`);
  expect(report.status, JSON.stringify(report.body)).toBe(200);
  return report.body;
}

test('The milk price rises and the report of the orders already confirmed keeps its HPP', async ({ page }) => {
  test.setTimeout(120_000);
  expect(orders.paid).not.toBe('');
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const settings = await api<{ business_date: string }>(page, 'GET', `${KOPI}/settings?business_unit_id=${unitId}`);
  businessDate = settings.body.business_date;

  const before = await dailyReport(page);
  expect(before.status).toBe('provisional');
  expect(before.summary.order_count).toBe(3);

  // 10 litres at Rp 250.000 (Rp 25 per ml), paid by transfer: the moving average of Susu sapi rises.
  const receipt = await api(page, 'POST', `${KOPI}/receipts`, {
    business_unit_id: unitId,
    received_on: businessDate,
    payment_source: 'TRANSFER',
    lines: [{ item_id: idOf('SUSU_SAPI'), quantity: '10', entered_in: 'PURCHASE', total_cost: '250000' }],
  }, `milk-${SFX}`);
  expect(receipt.status, JSON.stringify(receipt.body)).toBe(201);
  const stock = await api<{ items: { item_id: string; avg_cost: string | null }[] }>(page, 'GET', `${KOPI}/stock?business_unit_id=${unitId}`);
  const milk = Number(stock.body.items.find((row) => row.item_id === idOf('SUSU_SAPI'))!.avg_cost);
  expect(milk).toBeGreaterThan(18);

  // The orders kept the HPP of the moment they were confirmed.
  const after = await dailyReport(page);
  expect(after.summary).toEqual(before.summary);

  await page.goto('/kopi/reports');
  await expect(page.getByRole('heading', { name: `Laporan harian ${businessDate}` })).toBeVisible();
  await expect(page.getByTestId('kopi-report-status')).toHaveText('Sementara');
  const summary = page.getByTestId('kopi-report-summary');
  await expect(summary).toContainText(`HPP${HAND.hpp}`);
  await expect(summary).toContainText(`Laba kotor${HAND.grossProfit}`);
});

test('Sales/CS records the opening float and a cash out in Kas Laci', async ({ page }) => {
  test.setTimeout(120_000);
  expect(businessDate).not.toBe('');
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');

  await page.goto('/kopi/cash');
  await expect(page.getByRole('heading', { name: 'Kas laci' })).toBeVisible();
  // The receipt paid from the drawer in milestone 1 is already there, and it is not reversed here.
  const receiptRow = page.getByTestId('kopi-cash-row').filter({ hasText: 'Dari penerimaan barang' });
  await expect(receiptRow).toContainText('Rp 550.000');
  await expect(receiptRow.getByRole('button', { name: 'Balik' })).toHaveCount(0);

  for (const [kind, amount, reason, done] of [
    ['Modal awal', '500.000', 'Modal awal shift pagi', 'Modal awal dicatat: Rp 500.000.'],
    ['Kas keluar', '15.000', 'Beli es batu', 'Kas keluar dicatat: Rp 15.000.'],
  ] as const) {
    await page.getByLabel('Jenis', { exact: true }).selectOption({ label: kind });
    await page.getByLabel('Jumlah (Rp)', { exact: true }).fill(amount);
    await page.getByLabel('Alasan', { exact: true }).fill(reason);
    await page.getByRole('button', { name: 'Catat', exact: true }).click();
    await expect(page.getByText(done)).toBeVisible();
    await expect(page.getByTestId('kopi-cash-row').filter({ hasText: reason })).toContainText(`Rp ${amount}`);
  }
  // The cashier cannot close the day.
  await expect(mainNav(page).getByRole('link', { name: 'Tutup Hari' })).toHaveCount(0);
});

test('Finance closes the business day with a cash shortfall and a note', async ({ page }) => {
  test.setTimeout(120_000);
  expect(businessDate).not.toBe('');
  await signIn(page, 'finance@kbt.test', 'Finance Demo');

  await page.goto('/kopi/day-close');
  await expect(page.getByRole('heading', { name: `Tutup hari ${businessDate}` })).toBeVisible();
  await expect(page.getByTestId('kopi-close-parts')).toContainText('Modal awal: Rp 500.000');
  await expect(page.getByTestId('kopi-close-parts')).toContainText('Tunai diterima: Rp 168.600');
  await expect(page.getByTestId('kopi-close-parts')).toContainText('Refund tunai: Rp 33.000');
  await expect(page.getByTestId('kopi-close-parts')).toContainText('Kas keluar: Rp 565.000');
  await expect(page.getByTestId('kopi-close-row-cash')).toContainText(HAND.expectedCash);

  await page.getByLabel('Tunai dihitung (Rp)').fill('70.000');
  await page.getByLabel('QRIS menurut mutasi (Rp)').fill('0');
  await page.getByLabel('Transfer menurut mutasi (Rp)').fill('0');
  await expect(page.getByTestId('kopi-close-row-cash')).toContainText('\u2212Rp 600 (kurang)');
  await expect(page.getByTestId('kopi-close-row-qris')).toContainText('Rp 0 (cocok)');
  await expect(page.getByText('Ada selisih: tulis catatan penjelasannya sebelum menutup hari.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Tutup hari…' })).toBeDisabled();
  await page.getByLabel('Catatan selisih').fill('Kembalian salah hitung saat ramai');
  await page.getByRole('button', { name: 'Tutup hari…' }).click();

  const closed = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === `${KOPI}/day-closes`);
  await page.getByRole('button', { name: 'Tutup hari', exact: true }).click();
  expect((await closed).status()).toBe(201);
  await expect(page.getByText(`Hari usaha ${businessDate} sudah ditutup.`)).toBeVisible();

  // A closed day takes no more cash entries, not even from Finance.
  const late = await api<{ code: string }>(page, 'POST', `${KOPI}/cash-movements`, {
    business_unit_id: unitId, kind: 'KAS_KELUAR', amount: '1000', reason: 'Terlambat',
  }, `late-cash-${SFX}`);
  expect(late.status).toBe(409);
  expect(late.body.code).toBe('DAY_CLOSED');
});

test('Finance reads the Final daily report, which matches the figures worked out by hand', async ({ page }) => {
  test.setTimeout(120_000);
  expect(businessDate).not.toBe('');
  await signIn(page, 'finance@kbt.test', 'Finance Demo');

  await page.goto('/kopi/reports');
  await expect(page.getByRole('heading', { name: `Laporan harian ${businessDate}` })).toBeVisible();
  await expect(page.getByTestId('kopi-report-status')).toHaveText('Final');
  const summary = page.getByTestId('kopi-report-summary');
  await expect(summary).toContainText(`Pesanan3`);
  await expect(summary).toContainText(`Penjualan bersih${HAND.net}`);
  await expect(summary).toContainText(`Potongan platform${HAND.fee}`);
  await expect(summary).toContainText(`HPP${HAND.hpp}`);
  await expect(summary).toContainText(`Laba kotor${HAND.grossProfit}`);
  const cash = page.getByTestId('kopi-report-method-TUNAI');
  await expect(cash).toContainText(HAND.expectedCash);
  await expect(cash).toContainText('Rp 70.000');
  await expect(cash).toContainText('\u2212Rp 600 (kurang)');
  await expect(page.getByTestId('kopi-report-refunds')).toContainText('Satu minuman tumpah');
});

test('Finance records the Pesan antar payout against what its orders should pay', async ({ page }) => {
  test.setTimeout(120_000);
  expect(businessDate).not.toBe('');
  await signIn(page, 'finance@kbt.test', 'Finance Demo');

  await page.goto('/kopi/payouts');
  await expect(page.getByRole('heading', { name: 'Pencairan marketplace' })).toBeVisible();
  await page.getByLabel('Kanal marketplace').selectOption({ label: PESAN_ANTAR });
  await page.getByLabel('Periode dari').fill(businessDate);
  await page.getByLabel('Periode sampai').fill(businessDate);
  await page.getByLabel('Jumlah masuk rekening (Rp)').fill('18.720');
  await page.getByLabel('Referensi mutasi bank').fill(`MUTASI-${SFX}`);
  await page.getByRole('button', { name: 'Catat pencairan' }).click();
  await expect(page.getByText(`Pencairan ${PESAN_ANTAR} dicatat: ${HAND.payout} (harapan ${HAND.payout}, Rp 0 (cocok)).`)).toBeVisible();
  const row = page.getByTestId('kopi-payout-row').filter({ hasText: `MUTASI-${SFX}` });
  await expect(row).toContainText(`${businessDate} – ${businessDate}`);

  // The daily report now says a payout covers the date.
  await page.goto('/kopi/reports');
  await expect(page.getByTestId('kopi-report-method-MARKETPLACE')).toContainText('Sudah ada pencairan yang mencakup tanggal ini');
});

test('Sales/CS records a customer and finds them; Finance reads the name but no phone number', async ({ page }) => {
  const name = `Kantor Sebelah ${SFX}`;
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');
  await mainNav(page).getByRole('link', { name: 'Pelanggan' }).click();
  await expect(page.getByRole('heading', { name: 'Pelanggan', level: 1 })).toBeVisible();
  await page.getByRole('button', { name: 'Pelanggan baru' }).click();
  const form = page.getByTestId('kopi-customer-form');
  await form.getByLabel('Nama pelanggan').fill(name);
  await form.getByLabel('Telepon (opsional)').fill('12');
  await form.getByRole('button', { name: 'Simpan pelanggan' }).click();
  await expect(form.getByText('Nomor telepon 6–30 karakter: angka, spasi, + ( ) -.')).toBeVisible();
  await form.getByLabel('Telepon (opsional)').fill('0812-0000-1111');
  await form.getByRole('button', { name: 'Simpan pelanggan' }).click();
  await expect(page.getByText(`${name} tersimpan.`)).toBeVisible();

  await page.getByLabel('Cari nama').fill(SFX);
  await page.getByRole('button', { name: 'Cari', exact: true }).click();
  const row = page.getByTestId('kopi-customer-row');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText('0812-0000-1111');
  await row.getByRole('link', { name }).click();
  await expect(page.getByTestId('kopi-customer-owed')).toHaveText('Tidak ada');
  await expect(page.getByText('Belum ada pesanan atas nama ini.')).toBeVisible();
  const address = page.url();

  await page.context().clearCookies();
  await signIn(page, 'finance@kbt.test', 'Finance Demo');
  await page.goto(address);
  await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible();
  await expect(page.getByText('Telepon')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Arsipkan' })).toHaveCount(0);
});
