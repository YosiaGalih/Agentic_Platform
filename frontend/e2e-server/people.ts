import { createHmac } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';

import { expect, type Page } from '@playwright/test';

/** What a person of the rehearsal remembers between its parts: the password in the head, the key in the telephone. */
export interface Person {
  email: string;
  name: string;
  password: string;
  key: string;
  lastCode: string;
}

const FILE = process.env.REHEARSE_STATE ?? '';

type Memory = { people: Record<string, Person> };

function memory(): Memory {
  return existsSync(FILE) ? (JSON.parse(readFileSync(FILE, 'utf8')) as Memory) : { people: {} };
}

function remember(change: (kept: Memory) => void): void {
  const kept = memory();
  change(kept);
  writeFileSync(FILE, JSON.stringify(kept), { mode: 0o600 });
}

export function person(email: string): Person {
  const found = memory().people[email];
  if (!found) {
    throw new Error(`${email} has not signed in yet in this rehearsal.`);
  }
  return found;
}

/** What an authenticator application shows now (RFC 6238, thirty seconds, six digits). */
function codeNow(key: string): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
  const digest = createHmac('sha1', key).update(counter).digest();
  const at = (digest.at(-1) ?? 0) & 15;
  return String((digest.readUInt32BE(at) & 0x7fffffff) % 1_000_000).padStart(6, '0');
}

/** A code works once: a person waits for the next one, and so does this. */
async function freshCode(page: Page, who: Person): Promise<string> {
  while (codeNow(who.key) === who.lastCode) {
    await page.waitForTimeout(1_000);
  }
  who.lastCode = codeNow(who.key);
  remember((kept) => {
    kept.people[who.email] = who;
  });
  return who.lastCode;
}

const LOGIN_HOST = process.env.REHEARSE_LOGIN ?? 'masuk.latihan.internal';

export async function atTheLoginServer(page: Page): Promise<void> {
  await page.waitForURL((url) => url.hostname === LOGIN_HOST && url.protocol === 'https:');
}

async function typePassword(page: Page, who: Person): Promise<void> {
  await atTheLoginServer(page);
  await page.locator('#username').fill(who.email);
  await page.locator('#password').fill(who.password);
  await page.locator('#kc-login').click();
}

/** Password and code on the pages of the login server, wherever the application sent the browser from. */
export async function passwordAndCode(page: Page, who: Person): Promise<void> {
  await typePassword(page, who);
  await page.locator('#otp').fill(await freshCode(page, who));
  await page.locator('#kc-login').click();
}

/** The very first time: the temporary password, the code put into the telephone, a password of one's own. */
export async function firstTime(page: Page, who: Person, temporary: string): Promise<void> {
  await page.goto('/login');
  await page.getByRole('link', { name: 'Masuk dengan SSO' }).click();
  await typePassword(page, { ...who, password: temporary });
  who.key = await page.locator('#totpSecret').inputValue();
  await page.locator('#totp').fill(await freshCode(page, who));
  await page.locator('#userLabel').fill('HP latihan');
  await page.locator('#saveTOTPBtn').click();
  await page.locator('#password-new').fill(who.password);
  await page.locator('#password-confirm').fill(who.password);
  await page.locator('input[type=submit], button[type=submit]').first().click();
}

export async function signIn(page: Page, who: Person): Promise<void> {
  await page.goto('/login');
  await page.getByRole('link', { name: 'Masuk dengan SSO' }).click();
  await passwordAndCode(page, who);
  await expect(page.getByTestId('current-user-name')).toHaveText(who.name);
}
