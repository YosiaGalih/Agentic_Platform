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
