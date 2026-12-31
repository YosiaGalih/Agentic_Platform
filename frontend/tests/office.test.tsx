import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { OfficeDashboard } from '@/components/office/OfficeDashboard';
import { setCsrfToken } from '@/lib/api';
import { GROSS_PROFIT_NOTE } from '@/lib/kopiFormat';
import { SessionProvider } from '@/lib/session';
import type { ActivityItem, AgentsOverview, OfficeOverview, OfficeOverviewUnit, RosterState } from '@/lib/types';

import { agentsOverview, BU, jsonResponse, makeMe, NO_NOTIFICATIONS, OWNER_BU_PERMISSIONS, stubApi, unit } from './fixtures';

function overviewUnit(base: (typeof BU)[keyof typeof BU], counts: OfficeOverviewUnit['task_counts'] = {}): OfficeOverviewUnit {
  const open = Object.values(counts).reduce((sum, value) => sum + (value ?? 0), 0);
  return { ...base, task_counts: counts, open_task_count: open };
}

function overview(units: OfficeOverviewUnit[], agents: AgentsOverview = agentsOverview()): OfficeOverview {
  return {
    generated_at: '2026-01-01T00:00:00Z',
    business_units: units,
    totals: { task_counts: {}, open_task_count: 0 },
    agents,
  };
}

const ownerMe = () =>
  makeMe({ business_units: [unit(BU.stock, OWNER_BU_PERMISSIONS), unit(BU.client, OWNER_BU_PERMISSIONS), unit(BU.kopi, OWNER_BU_PERMISSIONS)] });

/** The Owner as the API describes them: every module of every unit. */
const everything = () =>
  makeMe({
    business_units: [
      unit(BU.stock, [...OWNER_BU_PERMISSIONS, 'finance.read', 'stock.read', 'stock.edit', 'creative.read']),
      unit(BU.client, [...OWNER_BU_PERMISSIONS, 'clients.summary.read', 'creative.read']),
      unit(BU.kopi, [...OWNER_BU_PERMISSIONS, 'kopi.catalog.read', 'kopi.orders.read', 'kopi.dayclose.manage', 'marketing.read', 'marketing.edit']),
    ],
  });

function activity(overrides: Partial<ActivityItem>): ActivityItem {
  return {
    seq: 1,
    run_id: '44444444-4444-4444-8444-444444444444',
    task_id: '55555555-5555-4555-8555-555555555555',
    task_title: 'Kampanye kopi susu',
    agent_key: 'orchestrator',
    business_unit_id: BU.kopi.id,
    event_type: 'run.created',
    trust_level: 'USER',
    actor_type: 'USER',
    payload: {},
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function renderOffice(data: OfficeOverview, me = ownerMe(), items: ActivityItem[] = []) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/office/overview': () => jsonResponse(data),
    'GET /api/v1/office/activity': () => jsonResponse({ items, next_cursor: null }),
    'GET /api/v1/tasks': () => jsonResponse({ items: [], next_cursor: null }),
  });
  render(
    <SessionProvider>
      <AppShell>
        <OfficeDashboard />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

afterEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

const ROSTER_LABELS: Record<RosterState, string> = {
  IDLE: 'Idle',
  PLANNING: 'Menyusun rencana',
  WORKING: 'Bekerja',
  WAITING_APPROVAL: 'Menunggu approval',
  BLOCKED: 'Terblokir',
  FAILED: 'Gagal',
  PAUSED: 'Dijeda',
  DISABLED: 'Nonaktif',
};

describe('Office dashboard', () => {
  it.each(Object.entries(ROSTER_LABELS))('shows the orchestrator in the state the API derived: %s', async (state, label) => {
    const base = agentsOverview();
    renderOffice(
      overview([], agentsOverview({ roster: [{ ...base.roster[0]!, state: state as RosterState, active_runs: 2 }] })),
    );

    const desk = await screen.findByTestId('roster-entry');
    expect(desk).toHaveAttribute('data-state', state);
    expect(within(desk).getByTestId('roster-state')).toHaveTextContent(label);
    expect(within(desk).getByTestId('active-runs')).toHaveTextContent('2');
    // Only a desk where something is happening animates (and only when motion is allowed: motion-safe).
    const busy = within(desk).queryByTestId('busy-indicator');
    if (state === 'PLANNING' || state === 'WORKING') {
      expect(busy).toHaveClass('motion-safe:animate-ping');
    } else {
      expect(busy).toBeNull();
    }
  });

  it('shows an idle office without fabricated activity or numbers', async () => {
    renderOffice(overview([overviewUnit(BU.stock), overviewUnit(BU.client), overviewUnit(BU.kopi)]), everything());

    const panel = await screen.findByTestId('agent-panel');
    expect(within(panel).getByTestId('roster-state')).toHaveTextContent('Idle');
    expect(within(panel).getByTestId('pending-count')).toHaveTextContent('Tidak ada approval tertunda');
    expect(within(panel).getByTestId('worker-status')).toHaveTextContent('Worker aktif');
    expect(await screen.findByText('Belum ada aktivitas agent.')).toBeInTheDocument();
    // Department zones are doors to their module, never invented workloads.
    const zones = within(panel).getByRole('list', { name: 'Zona departemen' });
    expect(within(zones).getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Creative Studio', '/studio'],
      ['Stock Video', '/stock'],
      ['Client Projects', '/clients'],
      ['Marketing & Sosial', '/marketing'],
      ['KOPI BUKA TUTUP', '/kopi'],
      ['Sales & Finance', '/finance'],
    ]);
    expect(panel).not.toHaveTextContent(/Phase|belum aktif/);
  });

  it('opens only the doors the viewer has a key for, in the list as well', async () => {
    const user = userEvent.setup();
    const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['office.overview.read', 'marketing.read', 'marketing.edit'])] });
    renderOffice(overview([overviewUnit(BU.kopi)]), viewer);
    const zones = await screen.findByRole('list', { name: 'Zona departemen' });
    expect(within(zones).getAllByRole('link').map((link) => link.textContent)).toEqual(['Marketing & Sosial']);
    expect(within(zones).getByText('Creative Studio').closest('li')).toHaveTextContent('Bukan bagian Anda');
    await user.click(screen.getByRole('button', { name: 'Tampilan daftar' }));
    expect(within(screen.getByTestId('office-list')).getByRole('link', { name: 'Marketing & Sosial' })).toHaveAttribute('href', '/marketing');
  });

  it('says when the kill switch pauses every run, with the recorded reason', async () => {
    const base = agentsOverview();
    renderOffice(
      overview(
        [],
        agentsOverview({
          enabled: false,
          paused_reason: 'Insiden \u202Eabc',
          roster: [{ ...base.roster[0]!, state: 'PAUSED' }],
        }),
      ),
    );

    const panel = await screen.findByTestId('agent-panel');
    expect(panel).toHaveTextContent('Kill switch aktif');
    // The reason is shown as text with the bidi override made visible.
    expect(panel).toHaveTextContent('Alasan: Insiden ⟦U+202E⟧abc');
    expect(within(panel).getByTestId('roster-state')).toHaveTextContent('Dijeda');
  });

  it('reports a worker that has not been seen and links pending approvals', async () => {
    renderOffice(
      overview(
        [],
        agentsOverview({ pending_approvals: 3, worker: { alive: false, last_seen_at: null, provider: null } }),
      ),
    );

    const panel = await screen.findByTestId('agent-panel');
    expect(within(panel).getByTestId('worker-status')).toHaveTextContent('Worker tidak terlihat');
    const pending = within(panel).getByTestId('pending-count');
    expect(pending).toHaveTextContent('3 approval tertunda');
    expect(pending).toHaveAttribute('href', '/approvals');
  });

  it('offers a list view with the same facts and no animation', async () => {
    const base = agentsOverview();
    renderOffice(overview([], agentsOverview({ roster: [{ ...base.roster[0]!, state: 'WORKING' }] })));

    await screen.findByTestId('office-floor');
    expect(screen.getByTestId('busy-indicator')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Tampilan daftar' }));

    const list = screen.getByTestId('office-list');
    expect(within(list).getByTestId('roster-state')).toHaveTextContent('Bekerja');
    expect(screen.queryByTestId('busy-indicator')).toBeNull();
    expect(screen.getByRole('button', { name: 'Tampilan kantor' })).toHaveAttribute('aria-pressed', 'true');
    expect(window.localStorage.getItem('kbt.officeView')).toBe('list');
  });

  it('labels model output in the activity feed as untrusted and reveals hidden characters', async () => {
    renderOffice(overview([]), ownerMe(), [
      activity({ seq: 3, event_type: 'step.failed', trust_level: 'SYSTEM', payload: { step_index: 1, tool: 'run\u202E_sql', error: 'x' } }),
      activity({ seq: 2, event_type: 'plan.recorded', trust_level: 'UNTRUSTED', payload: { steps: 4 } }),
    ]);

    const items = await screen.findAllByTestId('activity-item');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('Langkah gagal · Langkah 1: run⟦U+202E⟧_sql (x)');
    expect(items[1]).toHaveTextContent('Rencana dicatat · 4 langkah diusulkan');
    expect(items[1]).toHaveTextContent('Keluaran model (tidak tepercaya)');
    expect(within(items[1]!).getByRole('link', { name: 'Kampanye kopi susu' })).toHaveAttribute(
      'href',
      '/agents/runs/44444444-4444-4444-8444-444444444444',
    );
  });

  it('renders no task numbers when every task count is zero', async () => {
    renderOffice(
      overview([
        overviewUnit(BU.stock, { DRAFT: 0, QUEUED: 0 }),
        overviewUnit(BU.client),
        overviewUnit(BU.kopi, { COMPLETED: 0 }),
      ]),
    );

    const cards = await screen.findAllByTestId('unit-card');
    expect(cards).toHaveLength(3);
    for (const card of cards) {
      expect(card).toHaveTextContent('Belum ada task di unit ini.');
      expect(card.textContent ?? '').not.toMatch(/\d/);
    }
    expect(screen.queryAllByTestId('kpi-count')).toHaveLength(0);
    expect(await screen.findByText('Belum ada task.')).toBeInTheDocument();
  });

  it('renders an empty state when the overview has no business units', async () => {
    renderOffice(overview([]));

    expect(await screen.findByText('Belum ada unit bisnis yang dapat ditampilkan.')).toBeInTheDocument();
    expect(screen.queryAllByTestId('kpi-count')).toHaveLength(0);
    expect(screen.queryAllByTestId('unit-card')).toHaveLength(0);
  });

  it('shows real counts from the API when they exist (positive control)', async () => {
    renderOffice(overview([overviewUnit(BU.kopi, { DRAFT: 2, WAITING_APPROVAL: 1 })]));

    const card = await screen.findByTestId('unit-card');
    expect(within(card).getAllByTestId('kpi-count').map((node) => node.textContent)).toEqual(['3', '2', '1']);
  });

  it('shows the client service cards with links and hides the counts the API withholds', async () => {
    const client: OfficeOverviewUnit = {
      ...overviewUnit(BU.client),
      client_cards: {
        quotes_pending_approval: 2,
        payments_pending_verification: 3,
        refunds_pending_approval: 1,
        withholding_refs_missing: 0,
        receivables_overdue: 4,
        milestones_overdue: null,
      },
    };
    renderOffice(overview([client]));

    const card = await screen.findByTestId('unit-card');
    const items = within(card).getAllByTestId('client-card');
    expect(items.map((item) => item.textContent)).toEqual([
      'Penawaran menunggu persetujuan2',
      'Pembayaran menunggu verifikasi3',
      'Refund menunggu persetujuan1',
      'Bukti potong PPh 23 belum dicatat0',
      'Invoice lewat jatuh tempo4',
    ]);
    expect(within(card).getByRole('link', { name: /Penawaran menunggu persetujuan/ })).toHaveAttribute('href', '/clients/quotes');
    expect(within(card).getByRole('link', { name: /Pembayaran menunggu verifikasi/ })).toHaveAttribute('href', '/clients/payments');
    expect(within(card).getByRole('link', { name: /Refund menunggu persetujuan/ })).toHaveAttribute('href', '/clients/refunds');
    expect(within(card).getByRole('link', { name: /Bukti potong PPh 23/ })).toHaveAttribute('href', '/clients/payments');
    expect(within(card).getByRole('link', { name: /Invoice lewat jatuh tempo/ })).toHaveAttribute('href', '/clients/reports');
    expect(within(card).queryByText(/Milestone lewat tenggat/)).not.toBeInTheDocument();
  });

  it('links overdue milestones to the project board and shows no client cards without them', async () => {
    const client: OfficeOverviewUnit = {
      ...overviewUnit(BU.client),
      client_cards: {
        quotes_pending_approval: null,
        payments_pending_verification: null,
        refunds_pending_approval: null,
        withholding_refs_missing: null,
        receivables_overdue: null,
        milestones_overdue: 5,
      },
    };
    renderOffice(overview([client, overviewUnit(BU.kopi)]));

    const [clientCard, kopiCard] = await screen.findAllByTestId('unit-card');
    if (!clientCard || !kopiCard) throw new Error('expected two unit cards');
    expect(within(clientCard).getByRole('link', { name: /Milestone lewat tenggat/ })).toHaveAttribute('href', '/clients/projects');
    expect(within(clientCard).getAllByTestId('client-card')).toHaveLength(1);
    expect(within(kopiCard).queryAllByTestId('client-card')).toHaveLength(0);
  });

  it('shows the Owner every Kopi card with the money, the gross-profit note and where to act', async () => {
    const kopi: OfficeOverviewUnit = {
      ...overviewUnit(BU.kopi),
      kopi_cards: {
        net_sales_today: '66000',
        gross_profit_yesterday: '55000',
        yesterday_closed: true,
        low_stock: 1,
        pending_discounts: 2,
        pending_stock_counts: 1,
        pending_refunds: 3,
      },
    };
    renderOffice(overview([kopi]));

    const card = await screen.findByTestId('unit-card');
    expect(within(card).getAllByTestId('kopi-card').map((item) => item.textContent)).toEqual([
      'Penjualan bersih hari iniRp 66.000',
      'Laba kotor kemarinRp 55.000',
      'Tutup hari kemarinSudah',
      'Stok menipis atau minus1',
      'Diskon menunggu persetujuan2',
      'Opname menunggu persetujuan1',
      'Refund menunggu persetujuan3',
    ]);
    expect(within(card).getByText(GROSS_PROFIT_NOTE)).toBeInTheDocument();
    expect(within(card).getByRole('link', { name: /Penjualan bersih hari ini/ })).toHaveAttribute('href', '/kopi/reports');
    expect(within(card).getByRole('link', { name: /Laba kotor kemarin/ })).toHaveAttribute('href', '/kopi/reports');
    expect(within(card).getByRole('link', { name: /Tutup hari kemarin/ })).toHaveAttribute('href', '/kopi/day-close');
    expect(within(card).getByRole('link', { name: /Stok menipis/ })).toHaveAttribute('href', '/kopi/items');
    expect(within(card).getByRole('link', { name: /Diskon menunggu/ })).toHaveAttribute('href', '/kopi/orders');
    expect(within(card).getByRole('link', { name: /Opname menunggu/ })).toHaveAttribute('href', '/kopi/stock-counts');
    expect(within(card).getByRole('link', { name: /Refund menunggu/ })).toHaveAttribute('href', '/kopi/refunds');
  });

  it('shows what the calendar needs, with where to act', async () => {
    renderOffice(overview([{ ...overviewUnit(BU.kopi), marketing_cards: { missed: 2, waiting: 1, online_this_week: 5 } }]));
    const card = await screen.findByTestId('unit-card');
    expect(within(card).getAllByTestId('marketing-card').map((item) => item.textContent)).toEqual(['Kiriman terlewat2', 'Kiriman menunggu persetujuan1', 'Tayang minggu ini5']);
    expect(within(card).getByRole('link', { name: /Kiriman terlewat/ })).toHaveAttribute('href', `/marketing?view=MISSED&unit=${BU.kopi.id}`);
    expect(within(card).getByRole('link', { name: /menunggu persetujuan/ })).toHaveAttribute('href', `/marketing?view=WAITING&unit=${BU.kopi.id}`);
    expect(within(card).getByRole('link', { name: /Tayang minggu ini/ })).toHaveAttribute('href', `/marketing?view=ONLINE_THIS_WEEK&unit=${BU.kopi.id}`);
  });

  it('shows the cashier only the low-stock card', async () => {
    const cashier: OfficeOverviewUnit = {
      ...overviewUnit(BU.kopi),
      kopi_cards: {
        net_sales_today: null,
        gross_profit_yesterday: null,
        yesterday_closed: null,
        low_stock: 4,
        pending_discounts: null,
        pending_stock_counts: null,
        pending_refunds: null,
      },
    };
    renderOffice(overview([cashier]));
    const card = await screen.findByTestId('unit-card');
    expect(within(card).getAllByTestId('kopi-card').map((item) => item.textContent)).toEqual(['Stok menipis atau minus4']);
    expect(within(card).queryByText(GROSS_PROFIT_NOTE)).toBeNull();
  });

  it('says yesterday is not closed yet, and shows no gross profit until it is', async () => {
    const finance: OfficeOverviewUnit = {
      ...overviewUnit(BU.kopi),
      kopi_cards: {
        net_sales_today: '0',
        gross_profit_yesterday: null,
        yesterday_closed: false,
        low_stock: 0,
        pending_discounts: null,
        pending_stock_counts: 0,
        pending_refunds: null,
      },
    };
    renderOffice(overview([finance]));
    const card = await screen.findByTestId('unit-card');
    expect(within(card).getAllByTestId('kopi-card').map((item) => item.textContent)).toEqual([
      'Penjualan bersih hari iniRp 0',
      'Tutup hari kemarinBelum',
      'Stok menipis atau minus0',
      'Opname menunggu persetujuan0',
    ]);
    expect(within(card).queryByText(GROSS_PROFIT_NOTE)).toBeNull();
  });

  it('greets the signed-in user and leads to what they may do', async () => {
    renderOffice(overview([]), everything());

    expect(await screen.findByRole('heading', { level: 1, name: /Owner Demo/ })).toBeInTheDocument();
    const actions = screen.getByRole('list', { name: 'Aksi cepat' });
    expect(within(actions).getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Buat Task Draft', '/tasks#buat-task'],
      ['Buat Motion Graphic', '/stock/videos'],
      ['Buat Video Promosi Produk', '/studio'],
      ['Buat Client Project', '/clients/projects'],
      ['Siapkan Stock Submission', '/stock/items'],
      ['Buat Draft Konten Sosial', '/marketing/posts/new'],
      ['Lihat Pesanan', '/kopi/orders'],
      ['Lihat Keuangan', '/finance'],
    ]);
    expect(within(actions).queryByRole('button')).not.toBeInTheDocument();
  });

  it('offers no quick action that ends at a closed door', async () => {
    const cashier = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.orders.read', 'marketing.read'])] });
    renderOffice(overview([]), cashier);
    const actions = await screen.findByRole('list', { name: 'Aksi cepat' });
    // They may read the calendar, not write a post.
    expect(within(actions).getAllByRole('link').map((link) => link.textContent)).toEqual(['Lihat Pesanan']);
  });

  it('does not request the overview or the activity feed without permission', async () => {
    const { calls } = renderOffice(overview([]), makeMe({ global_permissions: [], business_units: [] }));

    expect(await screen.findByText('Akses ditolak')).toBeInTheDocument();
    // The bell's request can start a tick after the page renders, so wait for it.
    await waitFor(() =>
      expect(calls.map((call) => call.url.pathname)).toEqual(['/api/v1/me', '/api/v1/notifications/summary']),
    );
  });

  it('does not request the activity feed for a unit user without agent_runs.read', async () => {
    const { calls } = renderOffice(overview([]), makeMe({ global_permissions: [], business_units: [unit(BU.stock)] }));

    expect(await screen.findByText('Anda tidak memiliki akses untuk melihat aktivitas agent di unit ini.')).toBeInTheDocument();
    expect(calls.map((call) => call.url.pathname)).not.toContain('/api/v1/office/activity');
  });
});
