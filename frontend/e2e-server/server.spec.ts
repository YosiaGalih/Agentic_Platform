import { readFileSync } from 'node:fs';
import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { atTheLoginServer, firstTime, passwordAndCode, person, signIn, type Person } from './people';

/**
 * docs/phase-10/DESIGN.md section 7: an Owner signs in with password and code, registers a second person, does
 * something that asks for both again; later everything comes back from the backup. scripts/rehearse-server.sh
 * starts one part at a time and does on the server what stands between them.
 */
const OWNER = process.env.REHEARSE_OWNER ?? '';
const SECOND = process.env.REHEARSE_SECOND ?? '';
const TEMPORARY = process.env.REHEARSE_TEMPORARY ?? '';
const SCAN_TIMEOUT = 180_000;
const TITLE = 'Klip latihan server';
const LATER = 'Dicatat sesudah pembaruan';
const CLIP = path.resolve(__dirname, '../../backend/tests/fixtures/media/clip_a.mp4');

function somebody(email: string, name: string, password: string): Person {
  return { email, name, password, key: '', lastCode: '' };
}

function row(page: Page, email: string) {
  return page.getByTestId('user-row').filter({ hasText: email });
}

/** Asked from the page: only the browser knows where the two made-up addresses are. */
async function ask(page: Page, address: string): Promise<{ status: number; body: unknown }> {
  return page.evaluate(async (from) => {
    const answer = await fetch(from);
    return { status: answer.status, body: (await answer.json()) as unknown };
  }, address);
}

/** The original as it comes out of storage, compared with the file that was put in. */
async function expectTheOriginal(page: Page): Promise<void> {
  const assetId = await page.getByTestId('asset-card').filter({ hasText: TITLE }).getAttribute('data-asset-id');
  const signed = await page.evaluate(async (id) => {
    const me = (await (await fetch('/api/v1/me')).json()) as { csrf_token: string };
    const answer = await fetch(`/api/v1/assets/${id}/original-url`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
      body: JSON.stringify({ purpose: 'DOWNLOAD' }),
    });
    return { status: answer.status, body: (await answer.json()) as { url?: string } };
  }, assetId);
  expect(signed.status, JSON.stringify(signed.body)).toBe(200);
  const got = await page.evaluate(async (url) => {
    const answer = await fetch(url);
    return { status: answer.status, bytes: Array.from(new Uint8Array(await answer.arrayBuffer())) };
  }, signed.body.url ?? '');
  expect(got.status).toBe(200);
  expect(Buffer.from(got.bytes).equals(readFileSync(CLIP))).toBe(true);
}

test('1 the Owner arrives, invites, uploads and confirms again', async ({ page }) => {
  const problems: string[] = [];
  page.on('console', (message) => {
    if (/Content Security Policy|Mixed Content/i.test(message.text())) {
      problems.push(message.text());
    }
  });
  const owner = somebody(OWNER, 'Owner Latihan', 'kopi-pagi-buka-lagi-27');
  await firstTime(page, owner, TEMPORARY);
  // The code was set up after the password was asked for, so this sign-in does not show one yet.
  await expect(page.getByTestId('login-error')).toContainText('belum menunjukkan kode');
  await signIn(page, owner);
  const since = Date.now();

  const cookies = await page.context().cookies();
  const session = cookies.filter((one) => one.domain.includes(new URL(page.url()).hostname) && one.httpOnly);
  expect(session.length).toBeGreaterThan(0);
  for (const cookie of session) {
    expect(cookie.secure, cookie.name).toBe(true);
    expect(cookie.name.startsWith('__Host-'), cookie.name).toBe(true);
  }

  await page.goto('/settings/users');
  await page.locator('#invite-email').fill(SECOND);
  await page.locator('#invite-name').fill('Stock Latihan');
  await page.getByRole('button', { name: 'Undang' }).click();
  await expect(row(page, SECOND)).toBeVisible();

  await page.goto('/assets');
  const panel = page.getByTestId('upload-panel');
  await panel.locator('#upload-file').setInputFiles(CLIP);
  await panel.locator('#upload-bu').selectOption({ label: 'Stock Video Business' });
  await panel.locator('#upload-title').fill(TITLE);
  await panel.getByRole('button', { name: 'Upload' }).click();
  const card = page.getByTestId('asset-card').filter({ hasText: TITLE });
  await expect(card.getByTestId('asset-status')).toHaveText('Siap', { timeout: SCAN_TIMEOUT });
  await expectTheOriginal(page);

  // The rehearsal asks for a confirmation after one minute instead of fifteen.
  await page.waitForTimeout(Math.max(0, 62_000 - (Date.now() - since)));
  await page.goto('/settings/users');
  const second = row(page, SECOND);
  const grant = async () => {
    await second.getByRole('button', { name: 'Beri role' }).click();
    await second.getByLabel('Role', { exact: true }).selectOption({ label: 'Stock Operator' });
    await second.getByLabel('Unit bisnis').selectOption({ label: 'Stock Video Business' });
    await second.getByRole('button', { name: 'Berikan role' }).click();
  };
  await grant();
  await atTheLoginServer(page);
  await expect(page.locator('#password')).toBeVisible();
  await passwordAndCode(page, owner);
  await page.waitForURL((url) => url.pathname === '/settings/users');
  await grant();
  await expect(second.getByRole('list')).toContainText('Stock Operator');
  expect(problems).toEqual([]);
});

test('2 the second person arrives and sees their unit only', async ({ page }) => {
  const second = somebody(SECOND, 'Stock Latihan', 'stock-sore-tutup-rapi-31');
  await firstTime(page, second, TEMPORARY);
  await expect(page.getByTestId('current-user-name')).toHaveText(second.name);
  expect((await ask(page, '/api/v1/users')).status).toBe(403);
  const units = ((await ask(page, '/api/v1/me')).body as { business_units: { code: string }[] }).business_units;
  expect(units.map((unit) => unit.code)).toEqual(['STOCK_VIDEO']);
});

test('3 the health page knows the backup', async ({ page }) => {
  await signIn(page, person(OWNER));
  const answer = await ask(page, '/api/v1/system/health');
  expect(answer.status).toBe(200);
  const checks = (answer.body as { checks: { key: string; level: string }[] }).checks;
  const level = Object.fromEntries(checks.map((one) => [one.key, one.level]));
  console.log(JSON.stringify(level));
  for (const key of ['SCHEDULER', 'MEDIA_WORKER', 'SCANNER', 'SANDBOX', 'BACKUP_DATABASE', 'BACKUP_STORAGE', 'AUDIT_CHAIN']) {
    expect(level[key], key).toBe('BAIK');
  }
  expect(level.AI_WORKER).toBe('TIDAK_DIPASANG');
});

test('4 after the disaster everybody and everything is back', async ({ page }) => {
  await signIn(page, person(OWNER));
  await page.goto('/assets');
  await expect(page.getByTestId('asset-card').filter({ hasText: TITLE }).getByTestId('asset-status')).toHaveText('Siap');
  await expectTheOriginal(page);
  await page.goto('/settings/users');
  await expect(row(page, SECOND).getByRole('list')).toContainText('Stock Operator');
});

test('5 a lost telephone: the old password is gone, the account is the same', async ({ page }) => {
  const second = person(SECOND);
  await page.goto('/login');
  await page.getByRole('link', { name: 'Masuk dengan SSO' }).click();
  await page.locator('#username').fill(SECOND);
  await page.locator('#password').fill(second.password);
  await page.locator('#kc-login').click();
  await expect(page.locator('#password')).toBeVisible();
  await expect(page.locator('#otp')).toHaveCount(0);

  await firstTime(page, somebody(SECOND, second.name, 'stock-baru-hp-baru-58'), TEMPORARY);
  await expect(page.getByTestId('current-user-name')).toHaveText(second.name);
});

test('6 after the update the office works, and something new is written down', async ({ page }) => {
  await signIn(page, person(OWNER));
  await page.goto('/tasks');
  await page.locator('#task-title').fill(LATER);
  await page.getByRole('button', { name: 'Simpan draft' }).click();
  await expect(page.getByTestId('task-rows')).toContainText(LATER);
});

test('7 after going back everything of the backup is there, and what came later is not', async ({ page }) => {
  await signIn(page, person(OWNER));
  await page.goto('/assets');
  await expect(page.getByTestId('asset-card').filter({ hasText: TITLE }).getByTestId('asset-status')).toHaveText('Siap');
  await expectTheOriginal(page);
  const tasks = await ask(page, '/api/v1/tasks');
  expect(tasks.status).toBe(200);
  expect(JSON.stringify(tasks.body)).not.toContain(LATER);
});
