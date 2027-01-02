import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { TaskDetailView } from '@/components/tasks/TaskDetailView';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { KopiDraft, KopiFilledDraft, Me, Task } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, OWNER_BU_PERMISSIONS, stubApi, unit } from './fixtures';
import { finance, kasir, kopiOwner } from './kopiFixtures';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/tasks',
}));

const TASK_ID = '55555555-5555-4555-8555-555555555557';
const TASK_PATH = `/api/v1/tasks/${TASK_ID}`;
const DRAFTS = '/api/v1/kopi-drafts';
const PREVIEW_ID = '99999999-9999-4999-8999-999999999981';
const SUMMARY_ID = '99999999-9999-4999-8999-999999999982';
const RUN_ID = '99999999-9999-4999-8999-999999999983';
const RLO = String.fromCodePoint(0x202e);

/** Reads the daily report, not costs (no "Hitung" for this reader). */
const reportsReader: Me = makeMe({
  global_permissions: [],
  business_units: [unit(BU.kopi, ['office.overview.read', 'tasks.read', 'kopi.catalog.read', 'kopi.reports.read'])],
});

function task(overrides: Partial<Task> = {}): Task {
  return {
    id: TASK_ID,
    business_unit_id: BU.kopi.id,
    title: 'Ringkas hari ini',
    description: null,
    task_type: 'GENERAL',
    status: 'DRAFT',
    priority: 3,
    requested_by: { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' },
    due_at: null,
    created_at: '2026-12-10T00:00:00Z',
    updated_at: '2026-12-10T00:00:00Z',
    version: 1,
    assigned_agent_key: null,
    parent_task_id: null,
    ...overrides,
  };
}

function previewDraft(overrides: Partial<KopiDraft> = {}): KopiDraft {
  return {
    id: PREVIEW_ID,
    kind: 'HPP_PREVIEW',
    business_date: '2026-12-10',
    content: {
      product_code: 'KOPI_SUSU',
      option_codes: ['BESAR'],
      cost_changes: [{ item_code: 'SUSU', percent: 10 }],
      new_price: 30000,
    },
    created_by_run_id: RUN_ID,
    created_at: '2026-12-10T03:00:00Z',
    ...overrides,
  };
}

function summaryDraft(text: string): KopiDraft {
  return {
    id: SUMMARY_ID,
    kind: 'DAILY_SUMMARY',
    business_date: '2026-12-09',
    content: { text },
    created_by_run_id: RUN_ID,
    created_at: '2026-12-10T03:00:00Z',
  };
}

const FILLED_PREVIEW: KopiFilledDraft = {
  kind: 'HPP_PREVIEW',
  preview: {
    product: { code: 'KOPI_SUSU', name: `Kopi ${RLO}Susu`, kind: 'RACIK' },
    options: [{ code: 'BESAR', name: 'Besar', group: 'UKURAN' }],
    cost_changes: [{ item_code: 'SUSU', item_name: 'Susu Segar', percent: 10 }],
    new_price: '30000',
    current_hpp: '8500.5000',
    what_if_hpp: '9100.2500',
    channels: [
      {
        code: 'GOFOOD',
        name: 'GoFood',
        fee_percent: '20.00',
        price_now: null,
        price_new: '30000',
        margin_now: null,
        margin_new: '14899.7500',
      },
      {
        code: 'LANGSUNG',
        name: 'Langsung',
        fee_percent: '0.00',
        price_now: '28000',
        price_new: '30000',
        margin_now: '19499.5000',
        margin_new: '20899.7500',
      },
    ],
    computed_at: '2026-12-10T04:00:00Z',
  },
  summary: null,
};

function renderTask(me: Me, routes: Parameters<typeof stubApi>[0], current: Task = task()) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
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

afterEach(() => {
  setCsrfToken(null);
  vi.unstubAllGlobals();
});

describe('Kopi drafts on a task', () => {
  it('computes an HPP preview for a cost reader, with every name shown as visible text', async () => {
    const { calls } = renderTask(kopiOwner, {
      [`GET ${DRAFTS}`]: () => jsonResponse({ items: [previewDraft()] }),
      [`POST ${DRAFTS}/${PREVIEW_ID}/fill`]: () => jsonResponse(FILLED_PREVIEW),
    });

    const panel = await screen.findByRole('region', { name: 'Draf agent Kopi' });
    // What the agent asked, before anything is computed: codes, percentages and a price only.
    expect(await within(panel).findByText('KOPI_SUSU')).toBeInTheDocument();
    expect(within(panel).getByText('BESAR')).toBeInTheDocument();
    expect(within(panel).getByText('SUSU +10%')).toBeInTheDocument();
    expect(within(panel).getByText('Rp 30.000')).toBeInTheDocument();

    await userEvent.click(within(panel).getByRole('button', { name: 'Hitung' }));

    expect(await within(panel).findByText('Kopi \u27e6U+202E\u27e7Susu')).toBeInTheDocument();
    expect(within(panel).getByText('Rp 8.501')).toBeInTheDocument();
    expect(within(panel).getByText('Rp 9.100')).toBeInTheDocument();
    expect(within(panel).getByText('Susu Segar +10%')).toBeInTheDocument();
    const table = within(panel).getByRole('table');
    const [, gofood, langsung] = within(table).getAllByRole('row');
    if (!gofood || !langsung) {
      throw new Error('two channel rows expected');
    }
    expect(within(gofood).getByText('GoFood')).toBeInTheDocument();
    expect(within(gofood).getAllByText('—')).toHaveLength(2); // never priced: no price and no margin now
    expect(within(langsung).getByText('Rp 28.000')).toBeInTheDocument();
    expect(within(langsung).getByText('Rp 19.500')).toBeInTheDocument();
    expect(within(langsung).getByText('Rp 20.900')).toBeInTheDocument();
    const fills = calls.filter((call) => call.method === 'POST' && call.url.pathname === `${DRAFTS}/${PREVIEW_ID}/fill`);
    expect(fills.map((call) => JSON.parse(String(call.init?.body)))).toEqual([{}]);
    const listed = calls.find((call) => call.url.pathname === DRAFTS)?.url.searchParams;
    expect(listed?.get('task_id')).toBe(TASK_ID);
  });

  it('leaves out the new-price column when the agent asked for no new price', async () => {
    const unpriced = previewDraft({
      content: { product_code: 'KOPI_SUSU', option_codes: [], cost_changes: [], new_price: null },
    });
    const preview = FILLED_PREVIEW.preview && { ...FILLED_PREVIEW.preview, new_price: null, cost_changes: [] };
    renderTask(kopiOwner, {
      [`GET ${DRAFTS}`]: () => jsonResponse({ items: [unpriced] }),
      [`POST ${DRAFTS}/${PREVIEW_ID}/fill`]: () =>
        jsonResponse({ ...FILLED_PREVIEW, preview } satisfies KopiFilledDraft),
    });

    const panel = await screen.findByRole('region', { name: 'Draf agent Kopi' });
    expect(await within(panel).findByText('Harga hari ini')).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole('button', { name: 'Hitung' }));

    const table = await within(panel).findByRole('table');
    expect(within(table).getByRole('columnheader', { name: 'Margin pratinjau' })).toBeInTheDocument();
    expect(within(table).queryByRole('columnheader', { name: 'Harga baru' })).not.toBeInTheDocument();
  });

  it('says why a preview can no longer be computed', async () => {
    renderTask(kopiOwner, {
      [`GET ${DRAFTS}`]: () => jsonResponse({ items: [previewDraft()] }),
      [`POST ${DRAFTS}/${PREVIEW_ID}/fill`]: () =>
        jsonResponse({ code: 'DRAFT_STALE', message: 'x', request_id: 'r' }, { status: 409 }),
    });

    const panel = await screen.findByRole('region', { name: 'Draf agent Kopi' });
    await userEvent.click(await within(panel).findByRole('button', { name: 'Hitung' }));

    expect(await within(panel).findByText(/Menu sudah berubah sejak draf ini ditulis/)).toBeInTheDocument();
  });

  it('fills a daily summary from the report and copies the filled text', async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const filled = 'Penjualan bersih Rp 10.000, waste {{waste}}.';
    renderTask(reportsReader, {
      [`GET ${DRAFTS}`]: () =>
        jsonResponse({ items: [summaryDraft('Penjualan bersih {{penjualan_bersih}}, waste {{waste}}.')] }),
      [`POST ${DRAFTS}/${SUMMARY_ID}/fill`]: () =>
        jsonResponse({
          kind: 'DAILY_SUMMARY',
          preview: null,
          summary: { text: filled, filled: ['penjualan_bersih'], unfilled: ['waste'] },
        } satisfies KopiFilledDraft),
    });

    const panel = await screen.findByRole('region', { name: 'Draf agent Kopi' });
    expect(await within(panel).findByText('Penjualan bersih {{penjualan_bersih}}, waste {{waste}}.')).toBeInTheDocument();
    expect(within(panel).getByText(/2026-12-09/)).toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: 'Hitung' })).not.toBeInTheDocument();

    await userEvent.click(within(panel).getByRole('button', { name: 'Isi angka' }));
    expect(await within(panel).findByText(filled)).toBeInTheDocument();
    expect(within(panel).getByText(/Belum terisi: \{\{waste\}\}/)).toBeInTheDocument();

    await userEvent.click(within(panel).getByRole('button', { name: 'Salin' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(filled));
    expect(await within(panel).findByText(/Teks disalin/)).toBeInTheDocument();
  });

  it('never fills or copies a summary that holds hidden characters', async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const { calls } = renderTask(finance, {
      [`GET ${DRAFTS}`]: () => jsonResponse({ items: [summaryDraft(`Hari ini ${RLO}{{penjualan_bersih}}`)] }),
    });

    const panel = await screen.findByRole('region', { name: 'Draf agent Kopi' });
    expect(await within(panel).findByText('Hari ini \u27e6U+202E\u27e7{{penjualan_bersih}}')).toBeInTheDocument();
    expect(within(panel).getByText(/karakter tersembunyi/)).toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: 'Isi angka' })).not.toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(0);
    expect(writeText).not.toHaveBeenCalled();
  });

  it('shows whether a draft was used next to the draft itself', async () => {
    const feedback = { verdict: 'NOT_USED', reason: 'INACCURATE', note: null, source: 'BUTTON', decided_by: { id: 'e', display_name: 'Owner Demo' }, decided_at: '2026-12-10T05:00:00Z', version: 1 };
    renderTask(kopiOwner, {
      [`GET ${DRAFTS}`]: () => jsonResponse({ items: [previewDraft()] }),
      'GET /api/v1/agent-draft-ratings': () =>
        jsonResponse({
          items: [{ run_id: RUN_ID, step_id: '88888888-8888-4888-8888-888888888888', tool_name: 'request_hpp_preview', title: null, draft_id: PREVIEW_ID, post_ids: [], finished_at: '2026-12-10T03:00:00Z', feedback, can_rate: true }],
        }),
    });
    const panel = await screen.findByRole('region', { name: 'Draf agent Kopi' });
    expect(await within(panel).findByTestId('draft-verdict')).toHaveTextContent('Tidak dipakai');
    expect(within(panel).getByText(/Tidak akurat/)).toBeInTheDocument();
  });

  it('is not shown to a cashier, who reads neither costs nor reports', async () => {
    const { calls } = renderTask(kasir, {});

    expect(await screen.findByRole('heading', { name: 'Ringkas hari ini' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Draf agent Kopi' })).not.toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname === DRAFTS)).toBe(false);
  });

  it('is not shown on a task of another unit', async () => {
    const both: Me = makeMe({
      business_units: [
        unit(BU.client, [...OWNER_BU_PERMISSIONS]),
        unit(BU.kopi, [...OWNER_BU_PERMISSIONS, 'kopi.catalog.read', 'kopi.costs.read', 'kopi.reports.read']),
      ],
    });
    const { calls } = renderTask(both, {}, task({ business_unit_id: BU.client.id }));

    expect(await screen.findByRole('heading', { name: 'Ringkas hari ini' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Draf agent Kopi' })).not.toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname === DRAFTS)).toBe(false);
  });
});
