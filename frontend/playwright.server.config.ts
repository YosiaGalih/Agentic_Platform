import { defineConfig, devices } from '@playwright/test';

/**
 * The browser part of scripts/rehearse-server.sh: the whole server package in production mode, with the real
 * login server and HTTPS. It is started by that script only, once per part of the rehearsal (--grep).
 */
const office = process.env.REHEARSE_OFFICE ?? 'kantor.latihan.internal';
const login = process.env.REHEARSE_LOGIN ?? 'masuk.latihan.internal';
const executablePath = process.env.PW_CHROMIUM_PATH || undefined;

export default defineConfig({
  testDir: './e2e-server',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 240_000,
  expect: { timeout: 15_000 },
  reporter: 'list',
  // No trace and no picture: they would hold a password.
  use: {
    baseURL: `https://${office}`,
    locale: 'id-ID',
    timezoneId: 'Asia/Jakarta',
    actionTimeout: 30_000,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    // The trial signs its own certificates. That they are the right ones is checked by the script, with curl.
    ignoreHTTPSErrors: true,
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        launchOptions: {
          ...(executablePath ? { executablePath } : {}),
          args: ['--no-proxy-server', `--host-resolver-rules=MAP ${office} 127.0.0.1, MAP ${login} 127.0.0.1`],
        },
      },
    },
  ],
});
