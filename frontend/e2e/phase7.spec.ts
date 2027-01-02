import { expect, test, type Page } from '@playwright/test';

import { upload, waitUntilReady } from './media';
import { signIn } from './support';

/**
 * Phase 7 end-to-end scenarios against the real stack, the worker with the simulated director and the real
 * drawing sandbox (docs/phase-7/DESIGN.md section 16). Milestone 2: a Stock Operator types a script, watches the
 * video being made, plays it, asks for one change, gets a second version, makes it final with music and downloads it.
 * Milestone 3: a clip goes to TikTok by hand: the operator asks on a phone, the Owner approves exactly that, the operator
 * uploads it (outside) and records its address.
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
  // Its rights are fine now, but nobody publishes what the simulator drew.
  await expect(page.getByTestId('publish-blocks')).toHaveText(/Video simulasi tidak boleh dipublikasikan\./);
  await expect(page.getByRole('button', { name: 'Publikasikan…' })).toHaveCount(0);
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

async function fits(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test('a clip is published by hand: asked for on a phone, approved by the Owner, uploaded and recorded', async ({ page, browser, context }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 375, height: 740 });
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');
  const title = `Klip kedai ${Date.now()}`;
  const clip = await upload(page, 'clip_a.mp4', title);
  await waitUntilReady(page, clip);
  await page.goto(`/assets/${clip}`);
  await expect(page.getByTestId('publish-blocks')).toContainText('Hak pakainya belum dikonfirmasi.');

  const office = await browser.newContext();
  const owner = await office.newPage();
  await signIn(owner, 'owner@kbt.test', 'Owner Demo');
  await owner.goto(`/assets/${clip}`);
  await owner.locator('#rights-note').fill('Rekaman sendiri di kedai.');
  await owner.getByRole('button', { name: 'Simpan keputusan' }).click();
  await expect(owner.getByTestId('rights-status')).toHaveText('Dikonfirmasi');

  await page.reload();
  await page.getByRole('button', { name: 'Publikasikan…' }).click();
  await page.getByLabel('Nama akun atau halaman').fill('@kopibukatutup');
  const words = 'Pagi dimulai di sini. \u{1f469}\u{200d}\u{1f373}'; // a cook: two pictures and a joiner
  await page.getByLabel('Teks unggahan').fill(words);
  await page.getByLabel('Tagar (boleh kosong)').fill('#kopi pagi');
  await fits(page);
  await page.getByRole('button', { name: 'Minta persetujuan' }).click();
  await page.waitForURL(/\/publications\/[0-9a-f-]{36}$/);
  const address = new URL(page.url()).pathname;
  await expect(page.getByTestId('publication-status')).toHaveText('Menunggu persetujuan');
  await expect(page.getByText(/Menunggu Owner atau Administrator/)).toBeVisible();
  await expect(page.getByTestId('upload-steps')).toHaveCount(0);

  // The Owner finds it from the notification and approves what the page shows.
  await owner.goto('/notifications');
  await owner.getByRole('link', { name: /publikasi/i }).first().click();
  await owner.goto('/publications');
  await owner.getByRole('main').getByRole('link', { name: new RegExp(title) }).click();
  await expect(owner).toHaveURL(new RegExp(`${address}$`));
  await expect(owner.getByTestId('publication-text')).toHaveText(`${words}\n\n#kopi #pagi`);
  await owner.getByRole('button', { name: 'Putar videonya' }).click();
  const player = owner.getByTestId('video-player');
  await expect.poll(() => player.evaluate((video: HTMLVideoElement) => video.duration)).toBeGreaterThan(0);
  await owner.getByRole('button', { name: 'Setujui unggahan ini' }).click();
  await expect(owner.getByText('Disetujui. Sekarang boleh diunggah.')).toBeVisible();
  await office.close();

  await page.reload();
  const steps = page.getByTestId('upload-steps');
  const saved = page.waitForEvent('download');
  await steps.getByRole('button', { name: 'Unduh video' }).click();
  expect((await saved).suggestedFilename()).toMatch(/\.mp4$/);
  await steps.getByRole('button', { name: 'Salin teks' }).click();
  await expect(steps.getByText('Teks tersalin.')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`${words}\n\n#kopi #pagi`);
  await expect(steps.getByRole('link', { name: 'Buka halaman unggah TikTok' })).toHaveAttribute('href', /^https:\/\/www\.tiktok\.com\//);
  await fits(page);

  const field = steps.getByLabel('Alamat unggahan');
  await field.fill('https://contoh.example/video/1');
  await steps.getByRole('button', { name: 'Simpan alamat' }).click();
  await expect(steps.getByText(/Tempel alamat lengkap/)).toBeVisible();
  const post = `https://www.tiktok.com/@kopibukatutup/video/${Date.now()}`;
  await field.fill(post);
  await steps.getByRole('button', { name: 'Simpan alamat' }).click();
  await expect(page.getByTestId('publication-status')).toHaveText('Sudah tayang');
  await expect(page.getByTestId('post-address')).toHaveAttribute('href', post);
  await expect(page.getByTestId('publication-history').getByRole('listitem')).toHaveCount(3);

  // The wrong address was pasted: it is put right, and both stay in the history.
  await page.getByRole('button', { name: 'Alamatnya salah…' }).click();
  await page.getByLabel('Alamat yang benar').fill(`${post}7`);
  await fits(page);
  await page.getByRole('button', { name: 'Simpan alamat' }).click();
  await expect(page.getByText('Alamatnya sudah diperbaiki.')).toBeFocused();
  await expect(page.getByTestId('post-address')).toHaveAttribute('href', `${post}7`);
  await expect(page.getByTestId('publication-history').getByRole('listitem')).toHaveCount(4);

  await page.getByLabel('Kenapa diturunkan (boleh kosong)').fill('Selesai mencoba.');
  await page.getByRole('button', { name: 'Sudah saya turunkan' }).click();
  await expect(page.getByTestId('publication-status')).toHaveText('Sudah diturunkan');
});
