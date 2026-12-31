import { expect, test, type Page } from '@playwright/test';

import { apiRequest, upload, waitUntilReady } from './media';
import { signIn } from './support';

/**
 * Phase 8 end-to-end scenarios against the real stack (docs/phase-8/DESIGN.md section 14). Milestone 1: the coffee shop's
 * marketing operator plans a post of two photos on a phone, with a price that follows the price list; the Owner reads and
 * approves exactly that; the operator saves the cleaned photos, uploads them (outside) and records the address.
 */

test.describe.configure({ mode: 'serial' });

const RUN = Date.now();
const CODE = `ES_KOPI_${RUN}`;
const PRODUCT = `Es Kopi ${RUN}`;
const TITLE = `Promo es kopi ${RUN}`;
/** Scanning, then the copy that goes out, through the real scanner and sandbox. */
const COPIED = 120_000;

let postPath = '';

async function fits(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

/** Tomorrow in WIB, as the date field takes it. */
const tomorrow = () => new Date(Date.now() + 7 * 3_600_000 + 86_400_000).toISOString().slice(0, 10);

test('the Owner prepares two photos and a price', async ({ page }) => {
  test.setTimeout(240_000);
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const me = await apiRequest<{ business_units: { id: string; code: string }[] }>(page, 'GET', '/api/v1/me');
  const unitId = me.body.business_units.find((unit) => unit.code === 'KOPI_RETAIL')!.id;
  const product = await apiRequest<{ id: string }>(page, 'POST', '/api/v1/kopi/products', {
    business_unit_id: unitId, code: CODE, name: PRODUCT, kind: 'RACIK', position: 90,
  });
  expect(product.status, JSON.stringify(product.body)).toBe(201);
  const price = await apiRequest(page, 'POST', `/api/v1/kopi/products/${product.body.id}/prices`, { base_price: '18000', channel_prices: [], option_add_ons: [] });
  expect(price.status, JSON.stringify(price.body)).toBe(201);

  for (const [file, title] of [['photo.png', `Gelas ${RUN}`], ['photo_rotated.jpg', `Biji ${RUN}`]] as const) {
    const photo = await upload(page, file, title, 'KOPI BUKA TUTUP');
    await waitUntilReady(page, photo);
    await page.goto(`/assets/${photo}`);
    await page.locator('#rights-note').fill('Foto sendiri di kedai.');
    await page.getByRole('button', { name: 'Simpan keputusan' }).click();
    await expect(page.getByTestId('rights-status')).toHaveText('Dikonfirmasi');
  }

  // Every door of the office is open to the Owner.
  await page.goto('/');
  await page.getByRole('list', { name: 'Zona departemen' }).getByRole('link', { name: 'Marketing & Sosial' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Kalender konten' })).toBeVisible();
});

test('the marketing operator plans it on a phone and asks for approval', async ({ page }) => {
  test.setTimeout(COPIED + 90_000);
  await page.setViewportSize({ width: 375, height: 740 });
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  await page.goto('/marketing');
  await fits(page);
  await page.getByRole('link', { name: 'Kiriman baru', exact: true }).click();

  await page.getByLabel('Judul').fill(TITLE);
  await page.getByLabel('Diunggah ke').selectOption('instagram');
  await page.getByLabel('Nama akun atau halaman').fill('@kopibukatutup');
  await page.getByLabel('Tanggal').fill(tomorrow());
  await page.getByLabel('Jam (WIB)').fill('16:30');
  await page.getByRole('button', { name: 'Pilih dari Aset…' }).click();
  for (const title of [`Gelas ${RUN}`, `Biji ${RUN}`]) {
    await page.getByLabel('Cari di Aset').fill(title);
    await page.getByRole('button', { name: 'Cari', exact: true }).click();
    await page.getByRole('button', { name: `Pilih ${title}` }).click();
  }
  await page.getByRole('button', { name: `Majukan Biji ${RUN}` }).click();
  await page.getByLabel('Produk yang diangkat (boleh kosong)').selectOption({ label: PRODUCT });
  await page.getByLabel('Teks unggahan').fill('Sore ini cukup ');
  await page.getByRole('button', { name: `Sisipkan harga ${PRODUCT}` }).click();
  await page.getByLabel('Tagar (boleh kosong)').fill('#eskopi sore');
  await fits(page);
  await page.getByRole('button', { name: 'Simpan draf' }).click();

  await page.waitForURL(/\/marketing\/posts\/[0-9a-f-]{36}$/);
  postPath = new URL(page.url()).pathname;
  await expect(page.getByTestId('post-text')).toHaveText('Sore ini cukup Rp 18.000\n\n#eskopi #sore');
  await expect(page.getByRole('list', { name: 'File kiriman ini' }).getByRole('listitem')).toHaveCount(2);
  await expect(page.getByRole('list', { name: 'File kiriman ini' }).getByRole('listitem').first()).toContainText(`Biji ${RUN}`);
  // The copies that go out are being made; nobody reloads the page.
  const promise = page.getByRole('checkbox', { name: /wajah atau data pelanggan/ });
  await expect(promise).toBeVisible({ timeout: COPIED });
  await expect(page.getByRole('button', { name: 'Minta persetujuan' })).toBeDisabled();
  await promise.check();
  await fits(page);
  await page.getByRole('button', { name: 'Minta persetujuan' }).click();
  await page.waitForURL(/\/publications\/[0-9a-f-]{36}$/);
  await expect(page.getByTestId('publication-status')).toHaveText('Menunggu persetujuan');
  await expect(page.getByTestId('publication-prices')).toContainText('Rp 18.000');
  await fits(page);

  // What was asked for is what is approved: nothing of it can be changed any more.
  await page.getByRole('link', { name: 'buka kirimannya di kalender' }).click();
  await expect(page.getByRole('link', { name: 'Buka permintaannya' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Ubah' })).toHaveCount(0);
});

test('the Owner approves what they see, and the operator uploads and records it', async ({ page, browser, context }) => {
  test.setTimeout(240_000);
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const office = await browser.newContext();
  const owner = await office.newPage();
  await signIn(owner, 'owner@kbt.test', 'Owner Demo');
  await owner.goto('/publications');
  await owner.getByRole('main').getByRole('link', { name: new RegExp(TITLE) }).click();
  await owner.getByRole('button', { name: 'Lihat fotonya' }).click();
  const first = owner.getByRole('img', { name: `Foto 1 dari 2: Biji ${RUN}` });
  await expect.poll(() => first.evaluate((image: HTMLImageElement) => [image.naturalWidth, image.naturalHeight])).toEqual([40, 80]); // upright
  await owner.getByRole('button', { name: 'Foto berikutnya' }).click();
  await expect(owner.getByRole('img', { name: `Foto 2 dari 2: Gelas ${RUN}` })).toBeVisible();
  await owner.getByRole('button', { name: 'Setujui unggahan ini' }).click();
  await expect(owner.getByText('Disetujui. Sekarang boleh diunggah.')).toBeVisible();
  await office.close();

  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  await page.goto('/marketing');
  // Tomorrow is in this week or the next.
  const card = page.getByRole('main').getByRole('link', { name: new RegExp(TITLE) });
  await page.waitForLoadState('networkidle');
  if ((await card.count()) === 0) {
    await page.getByRole('button', { name: /Minggu berikutnya/ }).click();
  }
  await expect(card).toContainText('16.30');
  await expect(card).toContainText('Siap diunggah');
  await fits(page);
  await card.click();
  await expect(page).toHaveURL(new RegExp(`${postPath}$`));
  await page.getByRole('link', { name: 'Buka langkah mengunggahnya' }).click();

  const steps = page.getByTestId('upload-steps');
  for (const position of [1, 2]) {
    const saved = page.waitForEvent('download');
    await steps.getByRole('button', { name: `Unduh foto ${position}` }).click();
    expect((await saved).suggestedFilename()).toMatch(new RegExp(`^publikasi_instagram_[0-9a-f]{8}_${position}\\.jpg$`));
  }
  await steps.getByRole('button', { name: 'Salin teks' }).click();
  await expect(steps.getByText('Teks tersalin.')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('Sore ini cukup Rp 18.000\n\n#eskopi #sore');
  await expect(steps.getByRole('link', { name: 'Buka halaman unggah Instagram' })).toHaveAttribute('href', 'https://www.instagram.com/');

  const field = steps.getByLabel('Alamat unggahan');
  await field.fill('https://www.instagram.com/kopibukatutup/');
  await steps.getByRole('button', { name: 'Simpan alamat' }).click();
  await expect(steps.getByText(/Tempel alamat lengkap/)).toBeVisible(); // a profile is not a post
  const address = `https://www.instagram.com/p/E2E${RUN}/`;
  await field.fill(address);
  await steps.getByRole('button', { name: 'Simpan alamat' }).click();
  await expect(page.getByTestId('publication-status')).toHaveText('Sudah tayang');
  await expect(page.getByTestId('post-address')).toHaveAttribute('href', address);

  await page.goto(postPath);
  await expect(page.getByTestId('post-state')).toHaveText('Tayang');
  await expect(page.getByRole('link', { name: 'Buka catatan tayangnya' })).toBeVisible();
});

test('the Stock Video operator does not find the coffee shop’s post', async ({ page }) => {
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await page.goto('/publications');
  await expect(page.getByRole('heading', { level: 1, name: 'Publikasi' })).toBeVisible();
  await expect(page.getByLabel('Status publikasi')).toBeVisible();
  await expect(page.getByRole('main').getByText(TITLE)).toHaveCount(0);
  await page.goto(postPath);
  await expect(page.getByRole('main').getByRole('alert')).toContainText('tidak ditemukan');
});
