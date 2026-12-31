import { expect, test, type Page } from '@playwright/test';

import { signIn } from './support';

/**
 * Phase 7 end-to-end scenarios against the real stack, the worker with the simulated director and the real
 * drawing sandbox (docs/phase-7/DESIGN.md section 16). Milestone 2: a Stock Operator types a script, watches the
 * video being made, plays it, asks for one change and gets a second version.
 */

test.describe.configure({ mode: 'serial' });

const SCRIPT = `Matahari terbit di atas kebun kopi. Biji kopi jatuh ke cangkir. Uap naik pelan. Uji ${Date.now()}`;
/** Drawing a simulated video takes the sandbox under a minute; a busy CI machine gets three. */
const MADE = 180_000;

let videoPath = '';

async function made(page: Page, version: number) {
  await expect(page.getByRole('button', { name: `Putar versi ${version}` })).toBeVisible({ timeout: MADE });
}

test('an operator starts a video from a script, watches it being made and plays it', async ({ page }) => {
  test.setTimeout(MADE + 60_000);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await page.goto('/stock');
  await page.getByRole('main').getByRole('link', { name: /Video Otomatis/ }).click();
  await page.getByLabel('Naskah').fill(SCRIPT);
  await page.getByLabel('Durasi').selectOption('10');
  await expect(page.getByTestId('video-estimate')).toHaveText('Mesin simulasi: gratis, tanpa AI.');
  await page.getByRole('button', { name: 'Buat video' }).click();

  await page.waitForURL(/\/stock\/videos\/[0-9a-f-]{36}$/);
  videoPath = new URL(page.url()).pathname;
  await expect(page.getByTestId('video-script-text')).toContainText('Biji kopi jatuh');
  await made(page, 1); // nobody reloads the page
  await expect(page.getByText(/Video simulasi/)).toBeVisible();
  await expect(page.getByTestId('video-scene').first()).toBeVisible();

  await page.getByRole('button', { name: 'Putar versi 1' }).click();
  const player = page.getByTestId('video-player');
  await expect.poll(() => player.evaluate((video: HTMLVideoElement) => video.videoHeight)).toBe(1920);
  await expect.poll(() => player.evaluate((video: HTMLVideoElement) => video.duration)).toBeGreaterThan(5);
});

test('one sentence makes a second version and leaves the first as it was', async ({ page }) => {
  test.setTimeout(MADE + 60_000);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await page.goto(videoPath);
  await page.getByLabel('Apa yang perlu diperbaiki?').fill('Mataharinya lebih besar.');
  await page.getByLabel('Tentang adegan').selectOption('1');
  await page.getByRole('button', { name: 'Buat versi 2 dari versi 1' }).click();
  await made(page, 2);
  await expect(page.getByRole('paragraph').filter({ hasText: 'Mataharinya lebih besar.' })).toBeVisible();
  await expect(page.getByTestId('video-scene').first()).toContainText('diubah');
  await page.getByLabel('Versi', { exact: true }).selectOption('1');
  await expect(page.getByRole('button', { name: 'Putar versi 1' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Buat versi 3 dari versi 1' })).toBeVisible();
});

test('a video that is being made can be stopped, and the page fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 });
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await page.goto('/stock/videos');
  await page.getByLabel('Naskah').fill('Hujan turun di jendela kedai kopi sampai malam.');
  await page.getByLabel('Durasi').selectOption('60');
  await page.getByRole('button', { name: 'Buat video' }).click();
  await page.waitForURL(/\/stock\/videos\/[0-9a-f-]{36}$/);
  await page.getByRole('button', { name: 'Batalkan' }).click();
  await page.getByRole('button', { name: 'Ya, batalkan' }).click();
  await expect(page.getByText('Dibatalkan', { exact: true })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
