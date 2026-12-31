import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { TaskDetailView } from '@/components/tasks/TaskDetailView';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { ClientDraft, Task, TaskClientLink } from '@/lib/types';

import {
  ADMIN_PERMISSIONS,
  CLIENT_ID,
  CLIENT_PROJECT_ID,
  clientFixture,
  invoiceFixture,
  projectCardFixture,
  QUOTE_ID,
  quoteFixture,
  quoteSummary,
  SALES_PERMISSIONS,
} from './clientFixtures';
import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/tasks',
}));

const TASK_ID = '55555555-5555-4555-8555-555555555556';
const TASK_PATH = `/api/v1/tasks/${TASK_ID}`;
const LINK_PATH = `/api/v1/client-task-links/${TASK_ID}`;
const DRAFT_ID = '99999999-9999-4999-8999-999999999991';
const RUN_ID = '99999999-9999-4999-8999-999999999992';
const INVOICE_ID = '99999999-9999-4999-8999-999999999993';
/** Sales in Client Services also edits tasks there (policy.py `_OPERATOR`). */
const EDITOR = [...SALES_PERMISSIONS, 'tasks.update'];
const RLO = String.fromCodePoint(0x202e);

function task(overrides: Partial<Task> = {}): Task {
  return {
    id: TASK_ID,
    business_unit_id: BU.client.id,
    title: 'Brief klien baru',
    description: null,
    task_type: 'GENERAL',
    status: 'DRAFT',
    priority: 3,
    requested_by: { id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', display_name: 'Sales Demo' },
    due_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    version: 1,
    assigned_agent_key: null,
    parent_task_id: null,
    ...overrides,
  };
}

function link(overrides: Partial<TaskClientLink> = {}): TaskClientLink {
  return {
    task_id: TASK_ID,
    client_id: null,
    client_name: null,
    client_project_id: null,
    project_code: null,
    project_title: null,
    ...overrides,
  };
}

const LINKED_CLIENT = link({ client_id: CLIENT_ID, client_name: 'PT Kopi Nusantara' });
const LINKED_PROJECT = link({
  client_id: CLIENT_ID,
  client_name: 'PT Kopi Nusantara',
  client_project_id: CLIENT_PROJECT_ID,
  project_code: 'PNW-2026-0001',
  project_title: 'Video promosi kedai',
});

function messageDraft(overrides: Partial<ClientDraft> = {}): ClientDraft {
  return {
    id: DRAFT_ID,
    kind: 'MESSAGE',
    message_kind: 'INVOICE_REMINDER',
    content: { text: 'Halo {{nama_klien}}, sisa tagihan {{sisa_tagihan}} jatuh tempo {{jatuh_tempo}}.' },
    created_by_run_id: RUN_ID,
    created_at: '2026-01-02T00:00:00Z',
    ...overrides,
  };
}

function renderTask(permissions: string[], routes: Parameters<typeof stubApi>[0], current: Task = task()) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(makeMe({ business_units: [unit(BU.client, permissions), unit(BU.kopi)] })),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/agent-runs': () => jsonResponse({ items: [], next_cursor: null }),
    'GET /api/v1/agent-draft-ratings': () => jsonResponse({ items: [] }),
    [`GET ${TASK_PATH}`]: () => jsonResponse(current),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <TaskDetailView taskId={TASK_ID} />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function bodies(calls: ReturnType<typeof stubApi>['calls'], method: string, path: string): unknown[] {
  return calls
    .filter((call) => call.method === method && call.url.pathname === path)
    .map((call) => (call.init?.body ? JSON.parse(String(call.init.body)) : null));
}

afterEach(() => {
  setCsrfToken(null);
  vi.unstubAllGlobals();
});

describe('Client panel on a task', () => {
  it('links a task to a client, then to one of its projects', async () => {
    let current = link();
    const { calls } = renderTask(EDITOR, {
      [`GET ${LINK_PATH}`]: () => jsonResponse(current),
      [`PUT ${LINK_PATH}`]: ({ init }) => {
        const body = JSON.parse(String(init?.body)) as { client_project_id: string | null };
        current = body.client_project_id ? LINKED_PROJECT : LINKED_CLIENT;
        return jsonResponse(current);
      },
      'GET /api/v1/clients': () => jsonResponse({ items: [clientFixture()], next_cursor: null }),
      'GET /api/v1/client-projects': () => jsonResponse({ items: [projectCardFixture()], next_cursor: null }),
      'GET /api/v1/client-drafts': () => jsonResponse({ items: [] }),
    });

    const panel = await screen.findByRole('region', { name: 'Klien' });
    expect(await within(panel).findByText('Task ini belum ditautkan ke klien.')).toBeInTheDocument();
    // The choices arrive after the select itself.
    await within(panel).findByRole('option', { name: 'PT Contoh Jaya' });
    await userEvent.selectOptions(within(panel).getByLabelText('Klien'), CLIENT_ID);
    await userEvent.click(within(panel).getByRole('button', { name: 'Tautkan klien' }));

    await within(panel).findByRole('option', { name: /PNW-2026-0001/ });
    expect(within(panel).getByText('PT Kopi Nusantara')).toBeInTheDocument();
    await userEvent.selectOptions(within(panel).getByLabelText('Proyek'), CLIENT_PROJECT_ID);
    await userEvent.click(within(panel).getByRole('button', { name: 'Tautkan proyek' }));

    expect(await within(panel).findByText(/PNW-2026-0001/)).toBeInTheDocument();
    expect(bodies(calls, 'PUT', LINK_PATH)).toEqual([
      { client_id: CLIENT_ID, client_project_id: null },
      { client_id: null, client_project_id: CLIENT_PROJECT_ID },
    ]);
    const clientQuery = calls.find((call) => call.url.pathname === '/api/v1/clients')?.url.searchParams;
    expect(clientQuery?.get('business_unit_id')).toBe(BU.client.id);
    expect(clientQuery?.get('status')).toBe('ACTIVE');
    const projectQuery = calls.find((call) => call.url.pathname === '/api/v1/client-projects')?.url.searchParams;
    expect([projectQuery?.get('client_id'), projectQuery?.get('lifecycle')]).toEqual([CLIENT_ID, 'OPEN']);
  });

  it('unlinks a linked task', async () => {
    let current = LINKED_PROJECT;
    const { calls } = renderTask(EDITOR, {
      [`GET ${LINK_PATH}`]: () => jsonResponse(current),
      [`DELETE ${LINK_PATH}`]: () => {
        current = link();
        return new Response(null, { status: 204 });
      },
      'GET /api/v1/clients': () => jsonResponse({ items: [clientFixture()], next_cursor: null }),
      'GET /api/v1/client-drafts': () => jsonResponse({ items: [] }),
    });

    const panel = await screen.findByRole('region', { name: 'Klien' });
    await userEvent.click(await within(panel).findByRole('button', { name: 'Lepas tautan' }));

    expect(await within(panel).findByText('Task ini belum ditautkan ke klien.')).toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'DELETE')).toHaveLength(1);
  });

  it('shows the link without controls to a person who may not change it', async () => {
    const { calls } = renderTask(ADMIN_PERMISSIONS, {
      [`GET ${LINK_PATH}`]: () => jsonResponse(LINKED_PROJECT),
      'GET /api/v1/client-drafts': () => jsonResponse({ items: [] }),
    });

    const panel = await screen.findByRole('region', { name: 'Klien' });
    expect(await within(panel).findByText('PT Kopi Nusantara')).toBeInTheDocument();
    expect(within(panel).queryByRole('button')).not.toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname === '/api/v1/clients')).toBe(false);
  });

  it('is not shown on a task outside Client Services', async () => {
    const { calls } = renderTask(EDITOR, {}, task({ business_unit_id: BU.kopi.id }));

    expect(await screen.findByRole('heading', { name: 'Brief klien baru' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Klien' })).not.toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname.startsWith('/api/v1/client-'))).toBe(false);
  });
});

describe('Drafts for the client', () => {
  it('fills a reminder for the chosen invoice and copies the text', async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const filled = 'Halo PT Kopi Nusantara, sisa tagihan Rp 675.000 jatuh tempo {{jatuh_tempo}}.';
    const { calls } = renderTask(EDITOR, {
      [`GET ${LINK_PATH}`]: () => jsonResponse(LINKED_PROJECT),
      'GET /api/v1/client-drafts': () => jsonResponse({ items: [messageDraft()] }),
      'GET /api/v1/client-invoices': () =>
        jsonResponse({ items: [invoiceFixture({ id: INVOICE_ID, number: 'INV/2026/0007' })], next_cursor: null }),
      [`POST /api/v1/client-drafts/${DRAFT_ID}/fill`]: () =>
        jsonResponse({ text: filled, filled: ['nama_klien', 'sisa_tagihan'], unfilled: ['jatuh_tempo'] }),
    });

    const panel = await screen.findByRole('region', { name: 'Draf untuk klien' });
    expect(await within(panel).findByText('Pengingat invoice')).toBeInTheDocument();
    expect(within(panel).getByText(/sisa tagihan \{\{sisa_tagihan\}\}/)).toBeInTheDocument();
    // The invoice list loads on its own request: choose only once its option is there (a loaded machine was
    // seen to select before it arrived).
    expect(await within(panel).findByRole('option', { name: /INV\/2026\/0007/ })).toBeInTheDocument();
    await userEvent.selectOptions(within(panel).getByLabelText('Invoice'), INVOICE_ID);
    await userEvent.click(within(panel).getByRole('button', { name: 'Isi placeholder' }));

    expect(await within(panel).findByText(filled)).toBeInTheDocument();
    expect(within(panel).getByText(/Belum terisi: \{\{jatuh_tempo\}\}/)).toBeInTheDocument();
    expect(bodies(calls, 'POST', `/api/v1/client-drafts/${DRAFT_ID}/fill`)).toEqual([{ invoice_id: INVOICE_ID }]);
    const invoiceQuery = calls.find((call) => call.url.pathname === '/api/v1/client-invoices')?.url.searchParams;
    expect(invoiceQuery?.get('client_project_id')).toBe(CLIENT_PROJECT_ID);

    await userEvent.click(within(panel).getByRole('button', { name: 'Salin teks' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(filled));
    expect(await within(panel).findByText('Teks disalin. Periksa lalu kirim sendiri.')).toBeInTheDocument();
  });

  it('offers only quotes the Owner approved that are still valid, and explains a refused quote', async () => {
    const approved = quoteSummary(quoteFixture({ id: QUOTE_ID, number: 'PNW/2026/0003', status: 'SENT', display_status: 'SENT' }));
    const hidden = [
      quoteSummary(quoteFixture({ id: `${QUOTE_ID.slice(0, -1)}1`, number: null, status: 'DRAFT', display_status: 'DRAFT' })),
      quoteSummary(quoteFixture({ id: `${QUOTE_ID.slice(0, -1)}2`, status: 'PENDING_APPROVAL', display_status: 'PENDING_APPROVAL' })),
      quoteSummary(quoteFixture({ id: `${QUOTE_ID.slice(0, -1)}3`, status: 'REJECTED', display_status: 'REJECTED' })),
      quoteSummary(quoteFixture({ id: `${QUOTE_ID.slice(0, -1)}5`, status: 'APPROVED', display_status: 'EXPIRED' })),
    ];
    renderTask(EDITOR, {
      [`GET ${LINK_PATH}`]: () => jsonResponse(LINKED_CLIENT),
      'GET /api/v1/clients': () => jsonResponse({ items: [clientFixture()], next_cursor: null }),
      'GET /api/v1/client-projects': () => jsonResponse({ items: [], next_cursor: null }),
      'GET /api/v1/client-drafts': () =>
        jsonResponse({
          items: [messageDraft({ message_kind: 'QUOTE_COVER', content: { text: 'Penawaran {{nomor_penawaran}} sebesar {{total_penawaran}}.' } })],
        }),
      'GET /api/v1/client-quotes': () => jsonResponse({ items: [...hidden, approved], next_cursor: null }),
      [`POST /api/v1/client-drafts/${DRAFT_ID}/fill`]: () =>
        jsonResponse({ code: 'QUOTE_EXPIRED', message: 'expired', request_id: 'r' }, { status: 409 }),
    });

    const panel = await screen.findByRole('region', { name: 'Draf untuk klien' });
    const picker = await within(panel).findByLabelText('Penawaran');
    await within(picker).findByRole('option', { name: /PNW\/2026\/0003/ });
    const offered = within(picker)
      .getAllByRole('option')
      .map((option) => option.getAttribute('value'))
      .filter(Boolean);
    expect(offered).toEqual([QUOTE_ID]);

    await userEvent.selectOptions(picker, QUOTE_ID);
    await userEvent.click(within(panel).getByRole('button', { name: 'Isi placeholder' }));
    expect(await within(panel).findByText(/melewati tanggal berlaku/)).toBeInTheDocument();
  });

  it('shows an intake as text and reveals hidden characters', async () => {
    renderTask(EDITOR, {
      [`GET ${LINK_PATH}`]: () => jsonResponse(LINKED_CLIENT),
      'GET /api/v1/clients': () => jsonResponse({ items: [clientFixture()], next_cursor: null }),
      'GET /api/v1/client-projects': () => jsonResponse({ items: [], next_cursor: null }),
      'GET /api/v1/client-drafts': () =>
        jsonResponse({
          items: [
            {
              id: DRAFT_ID,
              kind: 'INTAKE',
              message_kind: null,
              content: {
                objective: `Video profil ${RLO}kedai`,
                audience: 'Pekerja kantor',
                key_message: null,
                deadline_text: 'Akhir bulan',
                budget_text: null,
                duration_s: 30,
                formats: ['vertical_1080p'],
                open_questions: ['Siapa pengisi suara?'],
                suggested_packages: [{ code: 'VIDEO_30S', video_count: 2 }],
              },
              created_by_run_id: RUN_ID,
              created_at: '2026-01-02T00:00:00Z',
            },
          ],
        }),
    });

    const panel = await screen.findByRole('region', { name: 'Draf untuk klien' });
    expect(await within(panel).findByText('Draf intake')).toBeInTheDocument();
    expect(within(panel).getByText('Video profil \u27e6U+202E\u27e7kedai')).toBeInTheDocument();
    expect(within(panel).getByText('Siapa pengisi suara?')).toBeInTheDocument();
    expect(within(panel).getByText('VIDEO_30S × 2 video')).toBeInTheDocument();
    expect(within(panel).getByText('30 detik')).toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: 'Isi placeholder' })).not.toBeInTheDocument();
  });

  it('never copies text that holds hidden characters', async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    renderTask(EDITOR, {
      [`GET ${LINK_PATH}`]: () => jsonResponse(LINKED_PROJECT),
      'GET /api/v1/client-drafts': () =>
        jsonResponse({ items: [messageDraft({ message_kind: 'CLARIFICATION', content: { text: `Halo ${RLO}{{nama_klien}}` } })] }),
    });

    const panel = await screen.findByRole('region', { name: 'Draf untuk klien' });
    expect(await within(panel).findByText('Teks ini berisi karakter tersembunyi dan tidak dapat disalin.')).toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: 'Salin teks' })).not.toBeInTheDocument();
    expect(writeText).not.toHaveBeenCalled();
  });

  it('is rated next to the draft itself, by someone who may work with agents there', async () => {
    const STEP_ID = '88888888-8888-4888-8888-888888888888';
    const ratable = { run_id: RUN_ID, step_id: STEP_ID, tool_name: 'draft_client_message', title: null, draft_id: DRAFT_ID, post_ids: [], finished_at: '2026-01-02T00:00:00Z', feedback: null, can_rate: true };
    const { calls } = renderTask([...EDITOR, 'agent_runs.read', 'agent_runs.create'], {
      [`GET ${LINK_PATH}`]: () => jsonResponse(LINKED_PROJECT),
      'GET /api/v1/client-drafts': () => jsonResponse({ items: [messageDraft()] }),
      'GET /api/v1/client-invoices': () => jsonResponse({ items: [], next_cursor: null }),
      'GET /api/v1/agent-draft-ratings': () => jsonResponse({ items: [ratable] }),
      [`PUT /api/v1/agent-runs/${RUN_ID}/steps/${STEP_ID}/feedback`]: () =>
        jsonResponse({ verdict: 'USED', reason: null, note: null, source: 'BUTTON', decided_by: { id: 'e', display_name: 'Sales Demo' }, decided_at: '2026-01-02T01:00:00Z', version: 1 }),
    });
    const panel = await screen.findByRole('region', { name: 'Draf untuk klien' });
    await userEvent.click(await within(panel).findByRole('button', { name: 'Dipakai' }));
    expect(await within(panel).findByTestId('draft-verdict')).toHaveTextContent('Dipakai');
    expect(bodies(calls, 'PUT', `/api/v1/agent-runs/${RUN_ID}/steps/${STEP_ID}/feedback`)).toEqual([{ verdict: 'USED', expected_version: 0 }]);
    // Listed once: the general list of drafts leaves it to this panel.
    expect(screen.queryByTestId('task-draft')).not.toBeInTheDocument();
  });

  it('is not loaded for a person without the client summary', async () => {
    const { calls } = renderTask(['office.overview.read', 'tasks.read'], {});

    expect(await screen.findByRole('heading', { name: 'Brief klien baru' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Draf untuk klien' })).not.toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname.startsWith('/api/v1/client-'))).toBe(false);
  });
});
