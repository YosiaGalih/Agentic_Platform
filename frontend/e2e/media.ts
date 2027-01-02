import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

import { expect, type Locator, type Page } from '@playwright/test';

import { appOrigin } from './support';

/** The backend's generated media fixtures (backend/tests/fixtures/media/README.md says what each one is). */
export const MEDIA = path.resolve(__dirname, '../../backend/tests/fixtures/media');

/** The worker scans and probes before an asset is ready; ClamAV on a cold CI runner is the slow part. */
export const SCAN_TIMEOUT = 120_000;

export type UploadFile = string | { name: string; mimeType: string; buffer: Buffer };

/**
 * Uploads through an upload form that is already on the page (the Asset Library's or a project's client
 * material form) and returns the new asset's id once the upload is completed.
 */
export async function uploadThrough(page: Page, panel: Locator, file: UploadFile, title: string, unit?: string): Promise<string> {
  await panel.locator('#upload-file').setInputFiles(typeof file === 'string' ? path.join(MEDIA, file) : file);
  if (unit) {
    await panel.locator('#upload-bu').selectOption({ label: unit });
  }
  await panel.locator('#upload-title').fill(title);
  const declared = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/assets/upload-intents',
  );
  const sent = page.waitForResponse(
    (response) => response.request().method() === 'PUT' && new URL(response.url()).pathname.startsWith('/kbt-incoming/'),
  );
  const completed = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      /^\/api\/v1\/assets\/upload-intents\/[0-9a-f-]{36}\/complete$/.test(new URL(response.url()).pathname),
  );
  await panel.getByRole('button', { name: 'Upload' }).click();

  const intent = await declared;
  expect(intent.status()).toBe(201);
  expect(intent.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  const put = await sent;
  expect(put.status()).toBe(200);
  expect(new URL(put.url()).origin).toBe(appOrigin);
  const done = await completed;
  expect(done.status()).toBe(200);
  return ((await done.json()) as { id: string }).id;
}

/** Uploads through the Asset Library form and returns the new asset's id once the upload is completed. */
export async function upload(page: Page, file: UploadFile, title: string, unit?: string): Promise<string> {
  await page.goto('/assets');
  return uploadThrough(page, page.getByTestId('upload-panel'), file, title, unit);
}

/** The asset as the API shows it to the signed-in user. */
export async function fetchAsset(page: Page, assetId: string): Promise<{ status: string; bound_project_id: string | null; source: string }> {
  const response = await page.request.get(`/api/v1/assets/${assetId}`);
  expect(response.status()).toBe(200);
  return (await response.json()) as { status: string; bound_project_id: string | null; source: string };
}

/** Waits until the media worker has scanned and probed the asset. */
export async function waitUntilReady(page: Page, assetId: string): Promise<void> {
  await expect
    .poll(async () => (await fetchAsset(page, assetId)).status, { timeout: SCAN_TIMEOUT, intervals: [1_000, 2_000] })
    .toBe('READY');
}

/** Calls the API from the page with the session's CSRF token, as the UI would. */
export async function apiCall(page: Page, method: 'GET' | 'POST', apiPath: string, body?: unknown): Promise<number> {
  return page.evaluate(
    async ({ method, apiPath, body }) => {
      const me = (await (await fetch('/api/v1/me')).json()) as { csrf_token: string };
      const response = await fetch(apiPath, {
        method,
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      return response.status;
    },
    { method, apiPath, body },
  );
}

export async function sha256Of(file: string): Promise<string> {
  return createHash('sha256')
    .update(await readFile(file))
    .digest('hex');
}

/** Collects the browser's Content Security Policy violation reports for the rest of the test. */
export function collectCspViolations(page: Page): string[] {
  const violations: string[] = [];
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) violations.push(message.text());
  });
  return violations;
}

/** As `apiCall`, with the answer. */
export async function apiRequest<T>(page: Page, method: 'GET' | 'POST', apiPath: string, body?: unknown): Promise<{ status: number; body: T }> {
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
