import { defineConfig, devices } from '@playwright/test';

/**
 * End-to-end tests run against the real Docker Compose stack (web + api + dev
 * IdP + PostgreSQL + Redis). They never start servers themselves.
 *
 * E2E_BASE_URL      origin of the web app (default http://localhost:3000); it must
 *                   match the API's APP_BASE_URL so CSRF origin checks pass.
 * PW_CHROMIUM_PATH  optional path to a preinstalled Chromium binary.
 */
const baseURL = process.env.E2E_BASE_URL ?? 'http://localhost:3000';
const executablePath = process.env.PW_CHROMIUM_PATH || undefined;

export default defineConfig({
  testDir: './e2e',
  // The scenarios share one database and build on each other (create, then check isolation).
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL,
    locale: 'id-ID',
    timezoneId: 'Asia/Jakarta',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    video: 'off',
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        launchOptions: executablePath ? { executablePath } : {},
      },
    },
  ],
});
