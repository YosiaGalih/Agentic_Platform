import { expect, test, type Page } from '@playwright/test';

import { SCAN_TIMEOUT, upload, waitUntilReady } from './media';
import { signIn } from './support';

/**
 * Phase 3 milestone 1 end-to-end scenarios (docs/phase-3/DESIGN.md): the stock catalogue. A Stock Operator
 * plans an idea, turns a clean upload into a stock item, attests its content facts, writes a metadata version
 * and reads the Adobe Stock checklist, which passes every automatic check and leaves the attestations to a
 * person. Stock data stays in STOCK_VIDEO units: other operators see no Stock menu and get 404 by id.
 * Runs against the whole stack, the media worker included (the clip must be scanned and probed first).
 */

test.describe.configure({ mode: 'serial' });

const STAMP = Date.now();
const IDEA_TITLE = `E2E ide bar warna ${STAMP}`;
const TASK_TITLE = `E2E task klip stock ${STAMP}`;
const CLIP_TITLE = `E2E klip stock ${STAMP}`;
const METADATA_TITLE = 'Bar warna SMPTE untuk uji siaran televisi';
const KEYWORDS = 'bar warna, smpte, uji siaran, televisi, kalibrasi, sinyal';

let itemId: string | null = null;

function mainNav(page: Page) {
  return page.getByRole('navigation', { name: 'Navigasi utama' }).first();
}

test('A Stock Operator goes from idea to an item whose Adobe checklist passes all but the attestations', async ({
  page,
}) => {
  test.setTimeout(SCAN_TIMEOUT + 90_000);
  await signIn(page, 'stock@kbt.test', 'Stock Operator Demo');

  // The Stock menu leads to the idea board; a new idea is proposed and then accepted.
  await mainNav(page).getByRole('link', { name: 'Stock Video Business' }).click();
  await page.waitForURL((url) => url.pathname === '/stock');
  await mainNav(page).getByRole('link', { name: 'Ide', exact: true }).click();
  await page.waitForURL((url) => url.pathname === '/stock/ideas');
  await page.getByLabel('Judul ide').fill(IDEA_TITLE);
  await page.getByLabel('Konsep').fill('Bar warna standar untuk menguji layar dan siaran.');
  await page.getByLabel('Adobe Stock').check();
  await page.getByRole('button', { name: 'Tambah ide' }).click();
  // A person's idea starts accepted (DESIGN 5.1); only an agent's waits for someone to accept it.
  const idea = page.locator('[data-testid="idea-card"]').filter({ hasText: IDEA_TITLE });
  await expect(idea.getByTestId('idea-status')).toHaveText('Diterima');
  await expect(idea.getByTestId('agent-idea-label')).toHaveCount(0);
  await expect(idea.getByRole('button', { name: 'Terima' })).toHaveCount(0);

  // A task in the stock unit, to link the item to later (the item page's Task panel).
  await page.goto('/tasks');
  await page.locator('#task-bu').selectOption({ label: 'Stock Video Business' });
  await page.locator('#task-title').fill(TASK_TITLE);
  const taskCreated = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/tasks',
  );
  await page.getByRole('button', { name: 'Simpan draft' }).click();
  const taskResponse = await taskCreated;
  expect(taskResponse.status()).toBe(201);
  const taskId = ((await taskResponse.json()) as { id: string }).id;

  // A 1080p clip is uploaded into the stock unit and scanned by the worker.
  const assetId = await upload(page, 'clip_stock_1080p.mp4', CLIP_TITLE);
  await waitUntilReady(page, assetId);

  // The asset page offers to make it a stock item, linked to the accepted idea.
  await page.goto(`/assets/${assetId}`);
  await page.getByRole('button', { name: 'Jadikan item stock' }).click();
  const ideaSelect = page.getByLabel('Ide stock (opsional)');
  const ideaOption = ideaSelect.locator('option').filter({ hasText: IDEA_TITLE });
  await expect(ideaOption).toHaveText(`${IDEA_TITLE} (Diterima)`);
  await ideaSelect.selectOption((await ideaOption.getAttribute('value')) ?? '');
  const created = page.waitForResponse(
    (response) => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/stock/items',
  );
  await page.getByRole('button', { name: 'Buat item stock' }).click();
  const response = await created;
  expect(response.status()).toBe(201);
  itemId = ((await response.json()) as { id: string }).id;
  await page.waitForURL((url) => url.pathname === `/stock/items/${itemId}`);
  await expect(page.getByRole('heading', { level: 1 })).toContainText(CLIP_TITLE);

  // The rights gate is read live: the upload's rights are not confirmed yet, which blocks only submissions.
  await expect(page.getByTestId('rights-blocks')).toContainText('Hak pakai aset belum dikonfirmasi');

  // A person attests the content facts: no identifiable people or property.
  const facts = page.getByTestId('content-facts-form');
  await facts.getByRole('group', { name: /orang/i }).getByLabel('Tidak').check();
  await facts.getByRole('group', { name: /properti/i }).getByLabel('Tidak').check();
  await facts.getByRole('button', { name: 'Simpan fakta konten' }).click();
  await expect(page.getByText('Fakta konten tersimpan.')).toBeVisible();

  // A metadata version is written by a person.
  const editor = page.getByTestId('metadata-editor');
  await editor.getByLabel(/^Judul/).fill(METADATA_TITLE);
  await editor.getByLabel('Deskripsi').fill('Bar warna SMPTE sebagai sinyal uji untuk kalibrasi layar dan siaran.');
  await editor.getByLabel(/^Kata kunci/).fill(KEYWORDS);
  await editor.getByRole('button', { name: 'Simpan versi metadata' }).click();
  await expect(page.getByText('Versi metadata tersimpan.')).toBeVisible();
  await expect(page.getByTestId('agent-draft-label')).toHaveCount(0);

  // The Adobe Stock checklist: every automatic check passes; the attestations are left for a person.
  const checklist = page.getByTestId('checklist');
  await checklist.getByRole('tab', { name: 'Adobe Stock' }).click();
  await expect(checklist.getByTestId('checklist-passed')).toHaveText('Semua pemeriksaan otomatis lulus');
  const result = (code: string) => checklist.locator(`[data-testid="checklist-item"][data-code="${code}"]`);
  for (const code of ['CONTENT_FACTS', 'DURATION', 'CODEC', 'RESOLUTION', 'TITLE', 'KEYWORDS', 'FILENAME', 'RELEASES']) {
    await expect(result(code), code).toHaveAttribute('data-result', 'PASS');
  }
  for (const code of ['CATEGORY', 'NOT_UPSCALED', 'NO_UNRELEASED_MARKS']) {
    await expect(result(code), code).toHaveAttribute('data-result', 'ATTEST_REQUIRED');
  }
  await expect(checklist.locator('[data-testid="checklist-item"][data-result="FAIL"]')).toHaveCount(0);
  await expect(checklist.getByTestId('checklist-disclaimer')).toHaveText(
    'Checklist lulus tidak menjamin diterima marketplace.',
  );

  // The item is linked to the task after it was made (the API checks the task's unit and the item's version).
  const taskPanel = page.getByTestId('item-task');
  const taskSelect = taskPanel.getByLabel('Task');
  const taskOption = taskSelect.locator('option').filter({ hasText: TASK_TITLE });
  await expect(taskOption).toHaveCount(1);
  await taskSelect.selectOption((await taskOption.getAttribute('value')) ?? '');
  const linked = page.waitForResponse(
    (response) => response.request().method() === 'PUT' && new URL(response.url()).pathname === `/api/v1/stock/items/${itemId}/task`,
  );
  await taskPanel.getByRole('button', { name: 'Simpan task' }).click();
  expect((await linked).status()).toBe(200);
  await expect(page.getByText('Task item tersimpan.')).toBeVisible();
  await expect(page.getByTestId('item-task').getByRole('link', { name: TASK_TITLE })).toHaveAttribute('href', `/tasks/${taskId}`);

  // Linking the first item moved the idea into production, and the catalogue lists the item.
  await page.goto('/stock/ideas');
  await expect(idea.getByTestId('idea-status')).toHaveText('Produksi');
  await page.goto('/stock/items');
  await expect(page.locator(`a[href="/stock/items/${itemId}"]`)).toBeVisible();
});

/** Status and error code of GET requests made from the page with the signed-in session. */
async function statusesOf(page: Page, paths: string[]): Promise<[number, string | undefined][]> {
  return page.evaluate(
    async (urls) =>
      Promise.all(
        urls.map(async (url) => {
          const response = await fetch(url);
          const body = (await response.json().catch(() => ({}))) as { code?: string };
          return [response.status, body.code] as [number, string | undefined];
        }),
      ),
    paths,
  );
}

test('A Creative Operator sees no Stock menu and is refused alike for a real and a made-up item', async ({ page }) => {
  expect(itemId, 'the item must have been created by the previous scenario').not.toBeNull();
  await signIn(page, 'client@kbt.test', 'Client Creative Demo');

  const nav = mainNav(page);
  await expect(nav.getByRole('link', { name: 'Stock Video Business' })).toHaveCount(0);
  await expect(nav.locator('[aria-disabled="true"]').filter({ hasText: 'Stock Video Business' })).toHaveAttribute(
    'title',
    'Anda tidak memiliki akses ke modul ini',
  );

  // No stock permission anywhere: the same 403 whether or not the item exists, so its existence does not leak.
  // (An operator holding stock.read in another unit gets 404; test_stock_items.py covers that, since no dev user
  // has such a role.)
  const madeUp = '00000000-0000-4000-8000-000000000000';
  expect(
    await statusesOf(page, [
      `/api/v1/stock/items/${itemId}`,
      `/api/v1/stock/items/${madeUp}`,
      `/api/v1/stock/items/${itemId}/metadata-versions`,
      `/api/v1/stock/ideas`,
    ]),
  ).toEqual([
    [403, 'PERMISSION_DENIED'],
    [403, 'PERMISSION_DENIED'],
    [403, 'PERMISSION_DENIED'],
    [403, 'PERMISSION_DENIED'],
  ]);

  await page.goto(`/stock/items/${itemId}`);
  await expect(page.getByText('Akses ditolak. Anda tidak memiliki izin untuk tindakan ini.')).toBeVisible();
  await expect(page.getByText(METADATA_TITLE)).toHaveCount(0);
  await expect(page.getByText(CLIP_TITLE)).toHaveCount(0);
});

test('A KOPI marketing operator is refused the stock item too', async ({ page }) => {
  expect(itemId).not.toBeNull();
  await signIn(page, 'kopi@kbt.test', 'Kopi Marketing Demo');
  expect(await statusesOf(page, [`/api/v1/stock/items/${itemId}`])).toEqual([[403, 'PERMISSION_DENIED']]);
  await expect(mainNav(page).getByRole('link', { name: 'Stock Video Business' })).toHaveCount(0);
});
