import { expect, type Page } from '@playwright/test';

/** Origin of the web app under test; it must match the API's APP_BASE_URL so CSRF origin checks pass. */
export const appOrigin = new URL(process.env.E2E_BASE_URL ?? 'http://localhost:3000').origin;

/** Starts SSO from /login and completes the dev IdP form for the given user. */
export async function signInAtIdp(page: Page, email: string, options: { mfa: boolean }) {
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

export async function signIn(
  page: Page,
  email: string,
  displayName: string,
  options: { mfa: boolean } = { mfa: true },
) {
  await signInAtIdp(page, email, options);
  await page.waitForURL((url) => url.origin === appOrigin && url.pathname === '/');
  await expect(page.getByTestId('current-user-name')).toHaveText(displayName);
}
