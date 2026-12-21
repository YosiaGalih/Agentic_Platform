import { expect, test, type Page } from '@playwright/test';

/** Origin of the web app under test; it must match the API's APP_BASE_URL so CSRF origin checks pass. */
export const appOrigin = new URL(process.env.E2E_BASE_URL ?? 'http://localhost:3000').origin;

/**
 * The API allows 20 sign-ins a minute per address (rate_limit_login_per_minute, fixed windows aligned to the
 * clock minute, for the login start and the callback alike). The suite signs in more often than that, so a
 * refused sign-in waits for the next window and tries again instead of failing the test. The limit itself is
 * never raised for tests.
 */
const SIGN_IN_ATTEMPTS = 3;

function rateLimited(url: URL): boolean {
  return url.origin === appOrigin && url.pathname === '/login' && url.searchParams.get('error') === 'rate_limited';
}

async function waitForNextLoginWindow(page: Page) {
  const wait = 61_000 - (Date.now() % 60_000);
  test.info().setTimeout(test.info().timeout + wait + 10_000);
  await page.waitForTimeout(wait);
}

/** Starts SSO from /login and completes the dev IdP form for the given user. */
export async function signInAtIdp(page: Page, email: string, options: { mfa: boolean }) {
  for (let attempt = 1; ; attempt += 1) {
    await page.goto('/login');
    await page.getByRole('link', { name: 'Masuk dengan SSO' }).click();
    await page.waitForURL((url) => url.pathname === '/authorize' || rateLimited(url));
    if (!rateLimited(new URL(page.url()))) {
      break;
    }
    if (attempt === SIGN_IN_ATTEMPTS) {
      throw new Error('Sign-in is still rate limited after waiting for a new window.');
    }
    await waitForNextLoginWindow(page);
  }
  await page.getByLabel(email).check();
  const mfa = page.getByLabel('Simulasikan MFA berhasil');
  if (options.mfa) {
    await mfa.check();
  } else {
    await mfa.uncheck();
  }
  await page.locator('#login-button').click();
}

export async function signIn(
  page: Page,
  email: string,
  displayName: string,
  options: { mfa: boolean } = { mfa: true },
) {
  for (let attempt = 1; ; attempt += 1) {
    await signInAtIdp(page, email, options);
    await page.waitForURL((url) => (url.origin === appOrigin && url.pathname === '/') || rateLimited(url));
    if (!rateLimited(new URL(page.url()))) {
      break;
    }
    // The callback has its own bucket: a start at the end of one window can reach it in the next, full one.
    if (attempt === SIGN_IN_ATTEMPTS) {
      throw new Error('The sign-in callback is still rate limited after waiting for a new window.');
    }
    await waitForNextLoginWindow(page);
  }
  await expect(page.getByTestId('current-user-name')).toHaveText(displayName);
}
