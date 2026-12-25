import { expect, test, type Page } from '@playwright/test';

import { signIn } from './support';

/**
 * Phase 6 end-to-end scenarios against the real stack, the worker and the scripted model provider
 * (docs/phase-6/DESIGN.md). Milestone 1: the Owner evaluates the simulated model and sees that it is a simulation,
 * people say whether a draft was used, and nobody without the permission opens the evaluations.
 */

test.describe.configure({ mode: 'serial' });

const STAMP = Date.now();
const IDEA_TASK_TITLE = `E2E dua ide klip ${STAMP}`;

interface Usage {
  tool_name: string;
  days: number;
  rated: number;
  used: number;
  unrated: number;
  used_percent: number | null;
}

async function ideaUsage(page: Page): Promise<Usage> {
  const items = await page.evaluate(
    async () => ((await (await fetch('/api/v1/agent-draft-usage')).json()) as { items: Usage[] }).items,
  );
  const row = items.find((item) => item.tool_name === 'create_stock_idea_draft' && item.days === 30);
  if (!row) {
    throw new Error('the usage of stock ideas in 30 days is missing');
  }
  return row;
}

/** The API's own answer for the signed-in user, whatever the page shows. */
async function apiStatus(page: Page, path: string): Promise<number> {
  return page.evaluate(async (url) => (await fetch(url)).status, path);
}

test('Owner evaluates the simulated model: it passes, and every score says it is a simulation', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.getByRole('navigation', { name: 'Navigasi utama' }).getByRole('link', { name: 'Evaluasi AI' }).click();
  await page.waitForURL((url) => url.pathname === '/agents/evals');
  await expect(page.getByTestId('eval-engine')).toContainText('bukan model asli');

  await page.getByRole('button', { name: 'Mulai evaluasi…' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('checkbox', { name: /Ide klip stok/ }).check();
  await expect(dialog.getByTestId('eval-estimate')).toHaveText(/^\d+ panggilan, perkiraan US\$/);
  const started = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/agent-evals',
  );
  await dialog.getByRole('button', { name: 'Mulai evaluasi', exact: true }).click();
  const response = await started;
  expect(response.status()).toBe(202);
  expect(response.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  const evalId = ((await response.json()) as { id: string }).id;
  await page.waitForURL((url) => url.pathname === `/agents/evals/${evalId}`);

  await expect(page.getByTestId('eval-status')).toContainText('Selesai', { timeout: 45_000 });
  await expect(page.getByTestId('eval-status')).toContainText('Simulasi');
  await expect(page.getByTestId('failed-case')).toHaveCount(0);
  await expect(page.getByText('bukan bukti untuk model asli')).toBeVisible();
  for (const config of ['AUTOMATION', 'MANUAL']) {
    const score = page.getByTestId(`eval-score-stock_idea-${config}`);
    await expect(score).toContainText('Lulus');
    await expect(score).not.toContainText('Tidak lulus');
    await expect(score).toContainText('Simulasi');
  }

  await page.getByRole('link', { name: 'Semua evaluasi' }).click();
  const latest = page.getByTestId('suite-stock_idea').getByTestId('score-AUTOMATION');
  await expect(latest).toContainText('Lulus');
  await expect(latest).toContainText('Simulasi');
  await expect(latest.getByRole('link')).toHaveAttribute('href', `/agents/evals/${evalId}`);
});

test('A draft marked as used changes how much of the agent work was used', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  await page.goto('/tasks');
  await page.locator('#task-bu').selectOption({ label: 'Stock Video Business' });
  await page.locator('#task-title').fill(IDEA_TASK_TITLE);
  const created = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/tasks',
  );
  await page.getByRole('button', { name: 'Simpan draft' }).click();
  const taskId = ((await (await created).json()) as { id: string }).id;

  await page.goto(`/tasks/${taskId}`);
  const form = page.getByTestId('start-run');
  await form.getByRole('radio', { name: /Rencana & eksekusi/ }).check();
  await form.getByRole('button', { name: 'Jalankan AI Orchestrator' }).click();
  await page.waitForURL((url) => url.pathname.startsWith('/agents/runs/'));
  await expect(page.getByTestId('run-status')).toHaveText('Selesai', { timeout: 30_000 });

  await page.goto(`/tasks/${taskId}`);
  const ideas = page.getByTestId('task-draft').filter({ hasText: 'Draf ide klip stok' });
  await expect(ideas.first()).toContainText('Belum dinilai');
  const before = await ideaUsage(page);
  await ideas.first().getByRole('button', { name: 'Dipakai', exact: true }).click();
  await expect(ideas.first().getByTestId('draft-verdict')).toHaveText('Dipakai');

  const after = await ideaUsage(page);
  expect(after).toMatchObject({ rated: before.rated + 1, used: before.used + 1, unrated: before.unrated - 1 });
  await page.goto('/agents/evals');
  await expect(page.getByTestId('suite-stock_idea').getByTestId('used-30')).toContainText(
    `${after.used_percent}% dari ${after.rated} dinilai`,
  );
});

test('Sales does not see the evaluations, and the API refuses them', async ({ page }) => {
  await signIn(page, 'sales@kbt.test', 'Sales Demo');
  await expect(page.getByRole('link', { name: 'Evaluasi AI' })).toHaveCount(0);
  await page.goto('/agents/evals');
  await expect(page.getByText('tidak memiliki akses ke evaluasi AI')).toBeVisible();
  for (const path of ['/api/v1/agent-evals/suites', '/api/v1/agent-evals', '/api/v1/agent-draft-usage']) {
    expect(await apiStatus(page, path)).toBe(403);
  }
});
