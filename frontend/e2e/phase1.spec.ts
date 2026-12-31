import { expect, test, type Page } from '@playwright/test';

import { signIn } from './support';

/**
 * Phase 1 end-to-end scenarios against the real stack, the worker and the scripted model provider
 * (docs/phase-1/DESIGN.md). Exit criterion: the Owner can create a task, see the plan, approve or
 * reject actions, track runs and audit the result. The scripted provider plans from keywords in the
 * task: "kampanye" adds a content brief (LOW), "pesan"/"klien" a client message (MEDIUM); two subtask drafts (LOW)
 * are always proposed. Client Services and KOPI BUKA TUTUP leave client messages to a person
 * (docs/phase-4/DESIGN.md and docs/phase-5/DESIGN.md section 10), so the MEDIUM action runs in Stock Video. No agent
 * posts anywhere: since Phase 8 there is no such tool and no HIGH one at all (docs/phase-8/BUILD_RULINGS.md). The
 * approval of a HIGH action with a second verification stays and is tested in the backend, with a tool made for it.
 */

test.describe.configure({ mode: 'serial' });

const STAMP = Date.now();
const FULL_TASK_TITLE = `E2E kampanye stock ${STAMP}`;
const LEFT_TO_PEOPLE_TITLE = `E2E kampanye jasa ${STAMP}`;
const REJECT_TASK_TITLE = `E2E pesan klien ${STAMP}`;
const PAUSE_TASK_TITLE = `E2E jeda ${STAMP}`;

let fullTaskId: string | null = null;
let fullRunId: string | null = null;
let fullApprovalIds: string[] = [];

/** Creates a draft task in a unit (Stock Video Business) through the tasks page and returns its id. */
async function createTask(page: Page, title: string, description = '', unit = 'Stock Video Business'): Promise<string> {
  await page.goto('/tasks');
  await page.locator('#task-bu').selectOption({ label: unit });
  await page.locator('#task-title').fill(title);
  if (description) {
    await page.locator('#task-description').fill(description);
  }
  const created = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/tasks',
  );
  await page.getByRole('button', { name: 'Simpan draft' }).click();
  const response = await created;
  expect(response.status()).toBe(201);
  return ((await response.json()) as { id: string }).id;
}

/** Starts the orchestrator from the task page in the given mode and returns the new run's id. */
async function startRun(page: Page, taskId: string, mode: RegExp): Promise<string> {
  await page.goto(`/tasks/${taskId}`);
  const form = page.getByTestId('start-run');
  await form.getByRole('radio', { name: mode }).check();
  const started = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/agent-runs',
  );
  await form.getByRole('button', { name: 'Jalankan AI Orchestrator' }).click();
  const response = await started;
  expect(response.status()).toBe(202);
  expect(response.request().headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
  const runId = ((await response.json()) as { id: string }).id;
  await page.waitForURL((url) => url.pathname === `/agents/runs/${runId}`);
  return runId;
}

/** Calls the API from the page with the session's CSRF token, as the UI would. */
async function apiPost(page: Page, path: string, body: unknown): Promise<number> {
  return page.evaluate(
    async ({ path, body }) => {
      const me = (await (await fetch('/api/v1/me')).json()) as { csrf_token: string };
      const response = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
        body: JSON.stringify(body),
      });
      return response.status;
    },
    { path, body },
  );
}

async function applyAuditFilter(page: Page, action: string) {
  await page.locator('#audit-action').fill(action);
  const loaded = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/audit-logs' &&
      new URL(response.url()).searchParams.get('action') === action,
  );
  await page.getByRole('button', { name: 'Terapkan' }).click();
  expect((await loaded).status()).toBe(200);
}

/**
 * Waits for the plan of a run, approves its only risky action with the hash that was shown and checks that every
 * step ran and is in the audit log. Returns the approval's id.
 */
async function approveAndFinish(page: Page, runId: string, stepCount: number): Promise<string> {
  // The worker plans; nothing runs before the risky action is decided.
  await expect(page.getByTestId('run-status')).toHaveText('Menunggu approval', { timeout: 30_000 });
  await expect(page.getByTestId('plan-summary')).not.toBeEmpty();
  await expect(page.getByTestId('run-step')).toHaveCount(stepCount);
  await expect(page.locator('[data-testid="run-step"][data-status="SUCCEEDED"]')).toHaveCount(0);

  const card = page.locator('[data-testid="approval-card"][data-status="PENDING"]');
  await expect(card).toHaveCount(1);
  const approvalId = await card.getAttribute('data-approval-id');
  if (!approvalId) throw new Error('the approval card names no approval');
  await expect(card.getByTestId('approval-payload')).not.toBeEmpty();
  await expect(card.getByTestId('payload-hash')).toHaveText(/^[0-9a-f]{64}$/);
  const shownHash = (await card.getByTestId('payload-hash').textContent())?.trim();
  const approval = await page.evaluate(async (id) => (await (await fetch(`/api/v1/approvals/${id}`)).json()) as { risk_level: string }, approvalId);
  expect(approval.risk_level).toBe('MEDIUM');

  const decided = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && /\/api\/v1\/approvals\/[^/]+\/approve$/.test(new URL(response.url()).pathname),
  );
  await card.getByRole('button', { name: 'Setujui' }).click();
  const response = await decided;
  expect(response.status()).toBe(200);
  expect((response.request().postDataJSON() as { payload_hash: string }).payload_hash).toBe(shownHash);

  await expect(page.getByTestId('run-status')).toHaveText('Selesai', { timeout: 30_000 });
  await expect(page.locator('[data-testid="run-step"][data-status="SUCCEEDED"]')).toHaveCount(stepCount);
  await expect(page.getByTestId('result-summary')).not.toBeEmpty();
  await expect(page.locator('[data-testid="run-event"][data-event="run.completed"]')).toHaveCount(1);

  // Audit: the decision, and every tool execution of the run.
  const steps = await page.evaluate(async (id) => {
    const run = await fetch(`/api/v1/agent-runs/${id}`);
    return ((await run.json()) as { steps: { id: string }[] }).steps.map((step) => step.id);
  }, runId);
  expect(steps).toHaveLength(stepCount);
  await page.goto('/audit');
  const rows = page.getByTestId('audit-rows');
  await applyAuditFilter(page, 'approval.approve');
  await expect(rows.locator(`tr[data-action="approval.approve"] [title="${approvalId}"]`)).toBeVisible();
  await applyAuditFilter(page, 'agent.tool.executed');
  for (const stepId of steps) {
    await expect(rows.locator(`tr[data-action="agent.tool.executed"] [title="${stepId}"]`)).toBeVisible();
  }
  return approvalId;
}

test('Owner plans a Stock Video task and approves the MEDIUM client message; no post is proposed there', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  // The description asks for a post as well: the agent is never offered one.
  fullTaskId = await createTask(page, FULL_TASK_TITLE, 'Kirim pesan ke klien lalu posting ke Instagram.');
  fullRunId = await startRun(page, fullTaskId, /Rencana & eksekusi/);
  fullApprovalIds = [await approveAndFinish(page, fullRunId, 4)];
});

test('In Client Services the message and the post are left to people: the run holds drafts only and asks for no approval', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const asked = 'Kirim pesan ke klien lalu posting ke Instagram.';
  const taskId = await createTask(page, LEFT_TO_PEOPLE_TITLE, asked, 'Client Video Services');
  await startRun(page, taskId, /Rencana & eksekusi/);

  await expect(page.getByTestId('run-status')).toHaveText('Selesai', { timeout: 30_000 });
  await expect(page.locator('[data-testid="run-step"][data-status="SUCCEEDED"]')).toHaveCount(3);
  await expect(page.getByTestId('run-step')).toHaveCount(3);
  await expect(page.getByTestId('approval-card')).toHaveCount(0);
});

test('Owner sees the finished run in notifications, the run list and the office', async ({ page }) => {
  expect(fullRunId, 'the run must have been completed by the previous scenario').not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');

  await expect(page.getByTestId('agent-panel').getByRole('article', { name: /^Meja Orchestrator: / })).toBeVisible();
  await expect(page.getByTestId('worker-status')).toBeVisible();

  await page.goto('/notifications');
  await expect(
    page.locator(`[data-testid="notification-row"] a[href="/agents/runs/${fullRunId}"]`).first(),
  ).toBeVisible();

  await page.goto(`/tasks/${fullTaskId}`);
  await expect(page.locator(`[data-testid="run-rows"] a[href="/agents/runs/${fullRunId}"]`)).toBeVisible();
});

test('A KOPI BUKA TUTUP cashier cannot open the Stock Video run or its approvals', async ({ page }) => {
  expect(fullRunId, 'the run must have been created by the first scenario').not.toBeNull();
  await signIn(page, 'kasir@kbt.test', 'Kasir Demo', { mfa: false });

  const statuses = await page.evaluate(
    async ({ runId, approvalIds }) => {
      const run = await fetch(`/api/v1/agent-runs/${runId}`);
      const approvals = await Promise.all(approvalIds.map((id) => fetch(`/api/v1/approvals/${id}`)));
      return [run.status, ...approvals.map((response) => response.status)];
    },
    { runId: fullRunId, approvalIds: fullApprovalIds },
  );
  expect(statuses).toEqual([404, 404]);

  await page.goto(`/agents/runs/${fullRunId}`);
  await expect(page.getByText('Data tidak ditemukan.')).toBeVisible();
  await expect(page.getByText(FULL_TASK_TITLE)).toHaveCount(0);
});

test('Owner rejects a client message with a reason: the run ends as rejected and nothing runs', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const taskId = await createTask(page, REJECT_TASK_TITLE);
  await startRun(page, taskId, /Rencana & eksekusi/);

  await expect(page.getByTestId('run-status')).toHaveText('Menunggu approval', { timeout: 30_000 });
  const card = page.locator('[data-testid="approval-card"][data-status="PENDING"]');
  await expect(card).toHaveCount(1);

  // A rejection needs a reason; without one nothing is sent.
  await card.getByRole('button', { name: 'Tolak' }).click();
  await expect(card.getByText('Alasan penolakan wajib diisi.')).toBeVisible();

  await card.getByLabel('Alasan (wajib untuk menolak)').fill('Nada pesan belum sesuai brand');
  const rejected = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && /\/api\/v1\/approvals\/[^/]+\/reject$/.test(new URL(response.url()).pathname),
  );
  await card.getByRole('button', { name: 'Tolak' }).click();
  expect((await rejected).status()).toBe(200);

  await expect(page.getByTestId('run-status')).toHaveText('Ditolak', { timeout: 30_000 });
  await expect(page.locator('[data-testid="approval-card"][data-status="REJECTED"]')).toContainText(
    'Nada pesan belum sesuai brand',
  );
  await expect(page.getByTestId('run-step')).toHaveCount(3);
  await expect(page.locator('[data-testid="run-step"][data-status="CANCELLED"]')).toHaveCount(3);
});

test('The kill switch stops new runs until the Owner resumes them', async ({ page }) => {
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const taskId = await createTask(page, PAUSE_TASK_TITLE);

  try {
    await page.goto('/agents');
    const killSwitch = page.getByTestId('kill-switch');
    await killSwitch.getByLabel('Alasan (opsional)').fill('Uji e2e kill switch');
    await killSwitch.getByRole('button', { name: 'Jeda semua run' }).click();
    await expect(killSwitch.getByText('Semua run agent dijeda.')).toBeVisible();

    await page.goto('/');
    await expect(page.getByTestId('agent-panel')).toContainText('Kill switch aktif');
    await expect(page.getByTestId('agent-panel')).toContainText('Uji e2e kill switch');

    await page.goto(`/tasks/${taskId}`);
    const form = page.getByTestId('start-run');
    await form.getByRole('button', { name: 'Jalankan AI Orchestrator' }).click();
    await expect(form.getByRole('alert')).toContainText('Semua agent sedang dijeda oleh kill switch.');

    await page.goto('/agents');
    await killSwitch.getByRole('button', { name: 'Izinkan run kembali' }).click();
    await expect(killSwitch.getByText('Run agent diizinkan kembali.')).toBeVisible();
  } finally {
    // Never leave the shared stack paused, whatever failed above (resume is idempotent).
    expect([200, 204]).toContain(await apiPost(page, '/api/v1/agent-controls/resume', { reason: null }));
  }

  const runId = await startRun(page, taskId, /Rencana saja/);
  await expect(page.getByTestId('run-status')).toHaveText('Selesai', { timeout: 30_000 });
  await expect(page.locator('[data-testid="run-step"][data-status="PROPOSED"]')).toHaveCount(2);
  expect(runId).toBeTruthy();
});

test('Phase 1 pages render under the nonce CSP without violations', async ({ page }) => {
  expect(fullRunId, 'the run must have been created by the first scenario').not.toBeNull();
  await signIn(page, 'owner@kbt.test', 'Owner Demo');
  const violations: string[] = [];
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) violations.push(message.text());
  });
  for (const path of [
    '/agents',
    '/approvals',
    '/notifications',
    `/tasks/${fullTaskId}`,
    `/agents/runs/${fullRunId}`,
    `/approvals/${fullApprovalIds[0]}`,
  ]) {
    await page.goto(path, { waitUntil: 'networkidle' });
    await expect(page.getByTestId('current-user-name')).toHaveText('Owner Demo');
  }
  expect(violations).toEqual([]);
});
