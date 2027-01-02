import { readFile } from 'node:fs/promises';

import { expect, test, type Page } from '@playwright/test';

import { upload, waitUntilReady } from './media';
import { signIn } from './support';

/**
 * Phase 10 end-to-end scenarios against the real stack (docs/phase-10/DESIGN.md). Milestones 1 and 2: the marketing operator
 * uploads a photo of the shop themselves; the cashier corrects a customer who was typed wrong; the Owner answers what
 * that customer asks about their own data, first with a copy and then by erasing it for good; the health of the system itself.
 */

test.describe.configure({ mode: 'serial' });

const RUN = Date.now();
const CUSTOMER = `Bu Rina ${RUN}`;
/** Digits only this run has, so the search finds one person. */
const PHONE = `08${String(RUN).slice(-10)}`;

async function fits(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test('the marketing operator uploads a photo of the shop, and somebody else answers for its rights', async ({ page }) => {
  test.setTimeout(240_000);
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  const id = await upload(page, 'photo.png', `Teras kedai ${RUN}`);
  await waitUntilReady(page, id);
  await page.goto(`/assets/${id}`);
  await expect(page.getByRole('heading', { name: `Teras kedai ${RUN}` })).toBeVisible();
  await expect(page.getByRole('button', { name: /Konfirmasi hak/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: /Arsip/ })).toHaveCount(0);
});

test('the cashier corrects a customer who was typed wrong', async ({ page }) => {
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');
  await page.goto('/kopi/customers');
  await page.getByRole('button', { name: 'Pelanggan baru' }).click();
  await page.getByLabel('Nama pelanggan').fill(`Bu Rima ${RUN}`);
  await page.getByLabel('Telepon (opsional)').fill(PHONE);
  await page.getByRole('button', { name: 'Simpan pelanggan' }).click();
  await page.getByRole('link', { name: `Bu Rima ${RUN}` }).first().click();
  await page.getByRole('button', { name: 'Ubah', exact: true }).click();
  await page.getByLabel('Nama pelanggan').fill(CUSTOMER);
  await page.getByRole('button', { name: 'Simpan perubahan' }).click();
  await expect(page.getByRole('heading', { name: CUSTOMER })).toBeVisible();
  // Answering requests about personal data is the Owner's.
  await page.goto('/privacy');
  await expect(page.getByText('dijawab oleh Owner')).toBeVisible();
});

test('the list of customers fits on a telephone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');
  await page.goto('/kopi/customers');
  const table = page.getByRole('table');
  await expect(table.getByTestId('kopi-customer-row').first()).toBeVisible();
  await expect(table.getByRole('columnheader', { name: 'Status' })).toBeInViewport({ ratio: 1 });
  await fits(page);
});

test('the Owner hands out a copy and then erases the customer for good, on a phone', async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 375, height: 740 });
  await signIn(page, 'owner@kbt.test', 'Owner Demo');

  const ask = async (kind: string) => {
    await page.goto('/privacy');
    await fits(page);
    await page.getByLabel('Nama, nomor telepon, atau email').fill(PHONE.slice(2));
    await page.getByRole('button', { name: 'Cari', exact: true }).click();
    await expect(page.getByTestId('privacy-person')).toHaveCount(1);
    expect(new URL(page.url()).search).toBe('');
    await page.getByRole('button', { name: `Catat permintaan dari ${CUSTOMER}` }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Apa yang diminta').selectOption(kind);
    await fits(page);
    await dialog.getByRole('button', { name: 'Catat permintaan' }).click();
    await page.waitForURL(/\/privacy\/[0-9a-f-]{36}$/);
  };

  await ask('SALINAN');
  await expect(page.getByRole('button', { name: 'Unduh salinannya' })).toBeDisabled();
  await page.getByRole('button', { name: 'Sudah saya pastikan' }).click();
  const downloading = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Unduh salinannya' }).click();
  const file = await downloading;
  expect(file.suggestedFilename()).not.toContain('Rina');
  const copy = await readFile(await file.path(), 'utf8');
  expect(copy).toContain(CUSTOMER);
  expect(copy).toContain(PHONE);
  await page.getByRole('button', { name: 'Salinannya sudah dikirim' }).click();
  await expect(page.getByText('Permintaannya selesai.')).toBeVisible();
  await fits(page);

  await ask('HAPUS');
  const request = page.url();
  await page.getByRole('button', { name: 'Sudah saya pastikan' }).click();
  await page.getByRole('button', { name: 'Hapus datanya' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('checkbox').check();
  await fits(page);
  await dialog.getByRole('button', { name: 'Hapus datanya' }).click();
  await expect(page.getByText('Datanya sudah dihapus.')).toBeVisible();
  await expect(page.getByText(/Pelanggan dihapus/).first()).toBeVisible();

  // Nothing of the person is left to find, in the page, in the list of customers or in the search.
  await page.goto(request);
  await expect(page.getByText(/Pelanggan dihapus/).first()).toBeVisible();
  await expect(page.getByText(CUSTOMER)).toHaveCount(0);
  await page.goto('/privacy');
  await page.getByLabel('Nama, nomor telepon, atau email').fill(PHONE.slice(2));
  await page.getByRole('button', { name: 'Cari', exact: true }).click();
  await expect(page.getByText('Tidak ada pelanggan atau klien yang cocok.')).toBeVisible();
});

test('the Owner sees what runs, what waits and what to do about it, and the cashier does not', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/system');
  const services = page.getByRole('region', { name: 'Layanan' });
  // Every worker of this stack runs and says so itself; the media worker speaks for the scanner and the sandbox too.
  for (const part of ['Pekerja AI', 'Penjadwal', 'Pekerja media', 'Pemindai virus', 'Ruang olah video']) {
    await expect(services.getByRole('listitem').filter({ hasText: part }).getByText('Baik', { exact: true })).toBeVisible();
  }
  const login = page.getByRole('region', { name: 'Keamanan' }).getByRole('listitem').filter({ hasText: 'Login' });
  await expect(login.getByText('Perlu perhatian', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Periksa lagi' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Diperiksa' })).toBeVisible();
  await page.setViewportSize({ width: 375, height: 800 });
  await fits(page);

  // Nothing is serious, so the home page says nothing about it.
  await page.goto('/');
  await expect(page.getByRole('heading', { name: /Owner Demo/ })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Lihat Kesehatan Sistem' })).toHaveCount(0);

  await page.context().clearCookies();
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo');
  await page.goto('/system');
  await expect(page.getByText('Akses ditolak')).toBeVisible();
});
