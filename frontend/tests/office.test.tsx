import { render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { OfficeDashboard } from '@/components/office/OfficeDashboard';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { OfficeOverview, OfficeOverviewUnit } from '@/lib/types';

import { BU, jsonResponse, makeMe, stubApi } from './fixtures';

function overviewUnit(base: (typeof BU)[keyof typeof BU], counts: OfficeOverviewUnit['task_counts'] = {}): OfficeOverviewUnit {
  const open = Object.values(counts).reduce((sum, value) => sum + (value ?? 0), 0);
  return { ...base, task_counts: counts, open_task_count: open };
}

function overview(units: OfficeOverviewUnit[]): OfficeOverview {
  return {
    generated_at: '2026-01-01T00:00:00Z',
    business_units: units,
    totals: { task_counts: {}, open_task_count: 0 },
    agents: { enabled: false, phase: 1 },
  };
}

function renderOffice(data: OfficeOverview, me = makeMe()) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/office/overview': () => jsonResponse(data),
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

describe('Office dashboard', () => {
  it('shows the agents as not active yet (Phase 1) without fabricated activity', async () => {
    renderOffice(overview([overviewUnit(BU.stock), overviewUnit(BU.client), overviewUnit(BU.kopi)]));

    const panel = await screen.findByTestId('agent-panel');
    expect(await within(panel).findByText('Belum aktif')).toBeInTheDocument();
    expect(panel).toHaveTextContent('AI agents belum aktif');
    expect(panel).toHaveTextContent('Phase 1');
    // Apart from the phase label, the agent panel contains no numbers at all.
    expect((panel.textContent ?? '').replace('Phase 1', '')).not.toMatch(/\d/);
  });

  it('renders no numbers when every task count is zero', async () => {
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

  it('greets the signed-in user and only enables the task draft quick action', async () => {
    renderOffice(overview([]));

    expect(await screen.findByRole('heading', { level: 1, name: /Owner Demo/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Buat Task Draft' })).toHaveAttribute('href', '/tasks#buat-task');
    for (const label of ['Buat Motion Graphic', 'Siapkan Stock Submission', 'Lihat Keuangan']) {
      expect(screen.getByRole('button', { name: new RegExp(label) })).toBeDisabled();
    }
  });

  it('does not request the overview for a user without office.overview.read', async () => {
    const { calls } = renderOffice(overview([]), makeMe({ global_permissions: [], business_units: [] }));

    expect(await screen.findByText('Akses ditolak')).toBeInTheDocument();
    expect(calls.map((call) => call.url.pathname)).toEqual(['/api/v1/me']);
  });
});
