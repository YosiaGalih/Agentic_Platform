import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';

import { expect, test, type Page } from '@playwright/test';

/**
 * Phase 0 end-to-end scenarios (docs/phase-0/DESIGN.md §12) against the real
 * stack and the development IdP (http://localhost:9000). Each test gets a fresh
 * browser context, so every scenario signs in on its own.
 */

test.describe.configure({ mode: 'serial' });

const appOrigin = new URL(process.env.E2E_BASE_URL ?? 'http://localhost:3000').origin;

const KOPI_TASK_TITLE = `E2E kopi draft ${Date.now()}`;
let kopiTaskId: string | null = null;

/** Starts SSO from /login and completes the dev IdP form for the given user. */
async function signInAtIdp(page: Page, email: string, options: { mfa: boolean }) {
  await page.goto('/login');
  await page.getByRole('link', { name: 'Masuk dengan SSO' }).click();
  await page.waitForURL((url) => url.pathname === '/authorize');
  await page.getByLabel(email).check();
  const mfa = page.getByLabel('Simulasikan MFA berhasil');
  if (options.mfa) {
    await mfa.check();
  } else {
    await mfa.uncheck();
  }
  await page.locator('#login-button').click();
}

async function signIn(page: Page, email: string, displayName: string, options: { mfa: boolean } = { mfa: true }) {
  await signInAtIdp(page, email, options);
  await page.waitForURL((url) => url.origin === appOrigin && url.pathname === '/');
  await expect(page.getByTestId('current-user-name')).toHaveText(displayName);
}

async function expectLoginError(page: Page, code: string, text: string) {
  await page.waitForURL((url) => url.origin === appOrigin && url.pathname === '/login');
  expect(new URL(page.url()).searchParams.get('error')).toBe(code);
  await expect(page.getByTestId('login-error')).toContainText(text);
}

test('an unauthenticated visit to / ends on /login', async ({ page }) => {
  await page.goto('/');
  await page.waitForURL((url) => url.pathname === '/login');
  expect(new URL(page.url()).searchParams.get('return_to')).toBe('/');
  await expect(page.getByRole('link', { name: 'Masuk dengan SSO' })).toBeVisible();
});

test('Owner signs in with MFA and sees the office', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Owner Demo');
  await expect(page.getByTestId('agent-panel')).toContainText('Belum aktif');
});

test('The session cookie is host-only, HttpOnly, Secure and SameSite=Lax', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const cookies = await page.context().cookies(appOrigin);
  const session = cookies.find((cookie) => cookie.name === '__Host-session');
  expect(session).toMatchObject({
    domain: new URL(appOrigin).hostname,
    path: '/',
    httpOnly: true,
    secure: true,
    sameSite: 'Lax',
  });
  expect(await page.evaluate(() => document.cookie)).not.toContain('__Host-session');
});

test('A page on another origin of the same site cannot use the session (CSRF)', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');

  // A real page on another port of localhost: a different ORIGIN but the same SITE as the app, so
  // SameSite=Lax does not stop the browser from attaching the session cookie. Only the API's
  // Origin / CSRF-token check stands between this page and a forged, body-less POST /logout.
  const server = createServer((_request, response) => {
    response.writeHead(200, { 'Content-Type': 'text/html' });
    response.end('<!doctype html><title>probe</title>');
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const attackerOrigin = `http://localhost:${(server.address() as AddressInfo).port}`;
  const target = `${appOrigin}/api/v1/auth/logout`;

  try {
    const attacker = await page.context().newPage();
    // The API's response is unreadable to the attacker page (no CORS, CORP same-origin), so the
    // status and the headers actually sent are taken from the browser's network layer.
    const cdp = await page.context().newCDPSession(attacker);
    await cdp.send('Network.enable');
    const probeIds = new Set<string>();
    const sentHeaders = new Map<string, Record<string, string>>();
    const sessionCookieSent = new Map<string, boolean>();
    const statuses = new Map<string, number>();
    cdp.on('Network.requestWillBeSent', (event) => {
      if (event.request.url === target) probeIds.add(event.requestId);
    });
    cdp.on('Network.requestWillBeSentExtraInfo', (event) => {
      sentHeaders.set(event.requestId, event.headers as Record<string, string>);
      sessionCookieSent.set(
        event.requestId,
        event.associatedCookies.some(
          (entry) => entry.cookie.name === '__Host-session' && entry.blockedReasons.length === 0,
        ),
      );
    });
    cdp.on('Network.responseReceivedExtraInfo', (event) => statuses.set(event.requestId, event.statusCode));

    await attacker.goto(`${attackerOrigin}/`);
    await attacker.evaluate(async (url) => {
      // A "simple" request (no body, no custom header): the browser sends it without a preflight.
      await fetch(url, { method: 'POST', mode: 'no-cors', credentials: 'include' }).catch(() => undefined);
    }, target);

    const answered = () => [...probeIds].find((id) => statuses.has(id) && sentHeaders.has(id));
    await expect.poll(answered).toBeTruthy();
    const id = answered() as string;
    const headers = Object.fromEntries(
      Object.entries(sentHeaders.get(id) ?? {}).map(([name, value]) => [name.toLowerCase(), value]),
    );
    expect(headers['origin']).toBe(attackerOrigin);
    expect(sessionCookieSent.get(id)).toBe(true);
    expect(statuses.get(id)).toBe(403);
    await attacker.close();
  } finally {
    server.close();
  }

  // The forged logout was refused: the session still works in the application.
  expect(await page.evaluate(async () => (await fetch('/api/v1/me')).status)).toBe(200);
});

test('A client-supplied X-Forwarded-For is not trusted as the client address', async ({ browser }) => {
  // Every request of this context claims to come from 203.0.113.9. The edge overwrites
  // X-Forwarded-For with the real peer address, and the API trusts that header only from the edge.
  const spoofed = '203.0.113.9';
  const context = await browser.newContext({ extraHTTPHeaders: { 'X-Forwarded-For': spoofed } });
  try {
    const page = await context.newPage();
    await signIn(page, 'owner@kbt.test', 'Owner Demo');
    const sessions = await page.evaluate(async () => {
      const response = await fetch('/api/v1/sessions');
      return (await response.json()) as { items: { current: boolean; ip_address: string | null }[] };
    });
    const current = sessions.items.find((session) => session.current);
    expect(current?.ip_address).toBeTruthy();
    expect(current?.ip_address).not.toBe(spoofed);
  } finally {
    await context.close();
  }
});

test('Pages carry a per-response nonce CSP and anti-framing headers, and the app runs under it', async ({
  page,
}) => {
  const first = await page.request.get('/login');
  const second = await page.request.get('/login');
  expect(first.status()).toBe(200);
  const headers = first.headers();
  const csp = headers['content-security-policy'] ?? '';
  for (const directive of ["default-src 'self'", "object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'"]) {
    expect(csp).toContain(directive);
  }
  expect(csp).not.toContain("'unsafe-inline'");
  expect(csp).not.toContain("'unsafe-eval'");
  const nonce = /'nonce-([^']+)'/.exec(csp)?.[1];
  expect(nonce).toBeTruthy();
  expect(second.headers()['content-security-policy']).not.toContain(`'nonce-${nonce}'`);
  expect(headers['x-frame-options']).toBe('DENY');
  expect(headers['x-content-type-options']).toBe('nosniff');
  expect(headers['referrer-policy']).toBe('no-referrer');

  // Every Phase 0 page renders under that policy: Chromium reports no violation on the console.
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const violations: string[] = [];
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) violations.push(message.text());
  });
  for (const path of ['/', '/tasks', '/audit', '/settings/sessions', '/settings/users']) {
    await page.goto(path, { waitUntil: 'networkidle' });
    await expect(page.getByTestId('current-user-name')).toHaveText('Owner Demo');
  }
  expect(violations).toEqual([]);
});

test('Owner creates a task in KOPI BUKA TUTUP, sees it audited, then signs out', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');

  await page.goto('/tasks');
  await page.locator('#task-bu').selectOption({ label: 'KOPI BUKA TUTUP' });
  await page.locator('#task-title').fill(KOPI_TASK_TITLE);
  const created = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/tasks',
  );
  await page.getByRole('button', { name: 'Simpan draft' }).click();
  const response = await created;
  expect(response.status()).toBe(201);
  const task = (await response.json()) as { id: string; status: string };
  expect(task.status).toBe('DRAFT');
  kopiTaskId = task.id;
  await expect(page.getByText('Task draft berhasil dibuat.')).toBeVisible();
  await expect(page.locator(`[data-testid="task-rows"] tr[data-task-id="${task.id}"]`)).toContainText(
    KOPI_TASK_TITLE,
  );

  await page.goto('/audit');
  const rows = page.getByTestId('audit-rows');
  await expect(rows.locator(`tr[data-action="task.create"] [title="${task.id}"]`)).toBeVisible();
  await expect(rows.locator('tr[data-action="auth.login"]').first()).toBeVisible();

  await page.getByRole('button', { name: 'Keluar' }).click();
  await page.waitForURL((url) => url.pathname === '/login');
  // The server-side session is gone: the office redirects to /login again.
  await page.goto('/');
  await page.waitForURL((url) => url.pathname === '/login');
});

test('Stock operator cannot see or open the KOPI task', async ({ page }) => {
  expect(kopiTaskId, 'the KOPI task must have been created by the previous scenario').not.toBeNull();
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo', { mfa: false });

  await page.goto('/tasks');
  await expect(page.getByRole('heading', { name: 'Daftar task' })).toBeVisible();
  await expect(page.getByText('Memuat task…')).toHaveCount(0);
  await expect(page.locator(`tr[data-task-id="${kopiTaskId}"]`)).toHaveCount(0);
  await expect(page.getByText(KOPI_TASK_TITLE)).toHaveCount(0);

  const status = await page.evaluate(async (id) => {
    const result = await fetch(`/api/v1/tasks/${id}`, { credentials: 'same-origin' });
    return result.status;
  }, kopiTaskId);
  expect(status).toBe(404);

  await page.goto('/audit');
  await expect(page.getByText('Akses ditolak')).toBeVisible();
});

test('Owner without MFA is refused with mfa_required', async ({ page }) => {
  await signInAtIdp(page, 'owner@kbt.test', { mfa: false });
  await expectLoginError(page, 'mfa_required', 'wajib menggunakan MFA');
});

test('A user unknown to the application is refused with access_denied', async ({ page }) => {
  await signInAtIdp(page, 'outsider@kbt.test', { mfa: true });
  await expectLoginError(page, 'access_denied', 'tidak terdaftar');
});
