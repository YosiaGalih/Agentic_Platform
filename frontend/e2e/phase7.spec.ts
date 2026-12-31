import { expect, test, type Page } from '@playwright/test';

import { upload, waitUntilReady } from './media';
import { signIn } from './support';

/**
 * Phase 7 end-to-end scenarios against the real stack, the worker with the simulated director and the real
 * drawing sandbox (docs/phase-7/DESIGN.md section 16). Milestone 2: a Stock Operator types a script, watches the
 * video being made, plays it, asks for one change, gets a second version, makes it final with music and downloads it.
 */

test.describe.configure({ mode: 'serial' });

const SCRIPT = `Matahari terbit di atas kebun kopi. Biji kopi jatuh ke cangkir. Uap naik pelan. Uji ${Date.now()}`;
/** Drawing a simulated video takes the sandbox under a minute; a busy CI machine gets three. */
const MADE = 180_000;

/** Music goes through the sandbox twice (mix, check) and through the scanner. */
const FINAL = 120_000;
const MUSIC = `Musik uji ${Date.now()}`;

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

test('the Owner confirms the right to a sound the operator uploaded', async ({ page, browser }) => {
  test.setTimeout(240_000);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  const sound = await upload(page, 'music.mp3', MUSIC);
  await waitUntilReady(page, sound);

  const office = await browser.newContext();
  const owner = await office.newPage();
  await signIn(owner, 'owner@kbt.test', 'Owner Demo');
  await owner.goto(`/assets/${sound}`);
  await owner.locator('#rights-note').fill('Musik buatan sendiri.');
  await owner.getByRole('button', { name: 'Simpan keputusan' }).click();
  await expect(owner.getByTestId('rights-status')).toHaveText('Dikonfirmasi');
  await office.close();
});

test('the operator makes a version final with that music and downloads the file', async ({ page }) => {
  test.setTimeout(FINAL + 90_000);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  await page.goto(videoPath);
  await page.getByRole('button', { name: 'Jadikan final' }).click();
  const dialog = page.getByRole('dialog', { name: 'Jadikan versi 2 final' });
  const send = dialog.getByRole('button', { name: 'Jadikan final' });
  await expect(send).toBeDisabled();
  for (const promise of await dialog.getByRole('checkbox').all()) {
    await promise.check();
  }
  const music = dialog.getByLabel('Musik (opsional)');
  await music.selectOption(await music.getByRole('option', { name: MUSIC }).getAttribute('value'));
  await send.click();
  await expect(page.getByText('Menyiapkan file final dari versi 2…')).toBeVisible();

  const final = page.getByTestId('video-final');
  const download = final.getByRole('button', { name: 'Unduh video final' });
  await expect(download).toBeVisible({ timeout: FINAL }); // nobody reloads the page
  await expect(final).toContainText(`musik: ${MUSIC}`);
  await expect(page.getByRole('heading', { name: 'Perbaiki' })).toHaveCount(0);
  const saved = page.waitForEvent('download');
  await download.click();
  expect((await saved).suggestedFilename()).toMatch(/ v2\.mp4$/);
  await final.getByRole('button', { name: 'Putar pratinjau' }).click();
  const player = final.locator('video');
  await expect.poll(() => player.evaluate((video: HTMLVideoElement) => video.duration)).toBeGreaterThan(5);
  // An operator does not decide on rights.
  await expect(final.getByTestId('rights-status')).toHaveText('Belum dikonfirmasi');
  await expect(final.getByTestId('rights-form')).toHaveCount(0);
});

test('the Owner confirms the right to the final video on its page, and it can be opened again', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto(videoPath);
  const final = page.getByTestId('video-final');
  await final.locator('#rights-note').fill('Ditonton sampai selesai; tidak ada merek orang lain.');
  await final.getByRole('button', { name: 'Simpan keputusan' }).click();
  await expect(final.getByTestId('rights-status')).toHaveText('Dikonfirmasi');
  await page.getByRole('button', { name: 'Buka lagi untuk diperbaiki' }).click();
  await expect(final.getByTestId('earlier-final')).toContainText('Hak pakai: Dikonfirmasi');
  await expect(page.getByRole('heading', { name: 'Perbaiki' })).toBeVisible();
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
