import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AgentsView } from '@/components/agents/AgentsView';
import { AppShell } from '@/components/AppShell';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { AgentControls, AgentInfo, AgentUsage, Me } from '@/lib/types';

import { suitesFixture } from './evalFixtures';
import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, OWNER_BU_PERMISSIONS, stubApi, unit } from './fixtures';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/agents',
}));

const RLO = String.fromCodePoint(0x202e);

const ORCHESTRATOR: AgentInfo = {
  key: 'orchestrator',
  name: 'AI Orchestrator',
  description: 'Menyusun rencana kerja dari task.',
  version: 1,
  model_alias: 'planner',
  model_id: 'scripted-planner',
  prompt_version: 'orchestrator-2026-12-01',
  max_turns: 1,
  max_tool_calls: 8,
  max_runtime_seconds: 120,
  is_enabled: true,
  prohibited_actions: ['Menjalankan kode buatan model'],
  tools: [
    {
      name: 'create_subtask_draft',
      description: 'Membuat draft subtask.',
      risk_level: 'LOW',
      requires_approval: false,
      permission: 'tasks.create',
      version: 1,
    },
    {
      name: 'publish_social_post',
      description: 'Mengusulkan posting media sosial.',
      risk_level: 'HIGH',
      requires_approval: true,
      permission: 'tasks.create',
      version: 1,
    },
  ],
  updated_at: null,
};

function controls(overrides: Partial<AgentControls> = {}): AgentControls {
  return {
    all_runs_paused: false,
    reason: null,
    updated_at: '2026-01-01T00:00:00Z',
    updated_by_name: null,
    ...overrides,
  };
}

const USAGE: AgentUsage = {
  day_start: '2025-12-31T17:00:00Z',
  day_end: '2026-01-01T17:00:00Z',
  daily_budget_usd: '5.00000000',
  run_budget_usd: '1.00000000',
  spent_today_usd: '0.12345600',
  remaining_today_usd: '4.87654400',
  by_business_unit: [{ business_unit_id: BU.kopi.id, code: 'KOPI_RETAIL', model_calls: 3, spent_usd: '0.12345600' }],
  videos_daily_budget_usd: '8.00000000',
  videos_spent_today_usd: '7.25000000',
};

const OWNER = () =>
  makeMe({
    global_permissions: ['users.read', 'audit.read', 'agents.manage', 'agent_usage.read', 'approvals.decide_high'],
    business_units: [unit(BU.kopi, OWNER_BU_PERMISSIONS)],
  });

function renderAgents(me: Me, routes: Parameters<typeof stubApi>[0] = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/agents': () => jsonResponse({ items: [ORCHESTRATOR] }),
    'GET /api/v1/agent-controls': () => jsonResponse(controls()),
    'GET /api/v1/agent-usage': () => jsonResponse(USAGE),
    'GET /api/v1/agent-runs': () => jsonResponse({ items: [], next_cursor: null }),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <AgentsView />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

afterEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

describe('AI Agents Office page', () => {
  it('shows the agent contract, the budget, and the controls an Owner may use', async () => {
    renderAgents(OWNER());

    const card = await screen.findByTestId('agent-card');
    expect(within(card).getByText('scripted-planner')).toBeInTheDocument();
    const tools = within(card).getAllByTestId('agent-tool');
    expect(tools).toHaveLength(2);
    expect(tools[1]).toHaveTextContent('publish_social_post');
    expect(tools[1]).toHaveTextContent('Perlu approval');
    expect(within(card).getByRole('button', { name: 'Nonaktifkan agent' })).toBeInTheDocument();

    expect(await screen.findByTestId('spent-today')).toHaveTextContent('US$0.123456');
    expect(within(screen.getByTestId('kill-switch')).getByRole('button', { name: 'Jeda semua run' })).toBeInTheDocument();
  });

  it('shows what evaluations spent apart from the budget of the runs', async () => {
    const reader = OWNER();
    renderAgents(
      { ...reader, global_permissions: [...reader.global_permissions, 'agent_evals.read'] },
      { 'GET /api/v1/agent-evals/suites': () => jsonResponse(suitesFixture()) },
    );
    const apart = await screen.findByTestId('eval-spend');
    expect(apart).toHaveTextContent('Evaluasi AI punya batas sendiri');
    expect(screen.getByTestId('video-spend')).toHaveTextContent('Video otomatis punya batas sendiri dan tidak termasuk angka di atas: hari ini US$7.25 dari US$8.00.');
    expect(apart).toHaveTextContent('US$1.50 dari US$10.00');
    expect(screen.getByTestId('spent-today')).toHaveTextContent('US$0.123456');
  });

  it('says that evaluations of the real model are off instead of nothing out of nothing', async () => {
    const reader = OWNER();
    renderAgents(
      { ...reader, global_permissions: [...reader.global_permissions, 'agent_evals.read'] },
      { 'GET /api/v1/agent-evals/suites': () => jsonResponse(suitesFixture({ daily_budget_usd: '0.00000000', spent_today_usd: '0.00000000' })) },
    );
    const apart = await screen.findByTestId('eval-spend');
    expect(apart).toHaveTextContent('Evaluasi dengan model asli sedang dimatikan');
    expect(apart).not.toHaveTextContent('US$0.00 dari');
  });

  it('pauses every run with the reason the Owner typed', async () => {
    let paused = false;
    const { calls } = renderAgents(OWNER(), {
      'GET /api/v1/agent-controls': () =>
        jsonResponse(controls(paused ? { all_runs_paused: true, reason: 'Audit vendor' } : {})),
      'POST /api/v1/agent-controls/pause': () => {
        paused = true;
        return jsonResponse(controls({ all_runs_paused: true, reason: 'Audit vendor' }));
      },
    });

    const killSwitch = await screen.findByTestId('kill-switch');
    await userEvent.type(await within(killSwitch).findByLabelText('Alasan (opsional)'), 'Audit vendor');
    await userEvent.click(within(killSwitch).getByRole('button', { name: 'Jeda semua run' }));

    expect(await within(killSwitch).findByText('Semua run agent dijeda.')).toBeInTheDocument();
    expect(await within(killSwitch).findByRole('button', { name: 'Izinkan run kembali' })).toBeInTheDocument();
    const post = calls.find((call) => call.method === 'POST');
    expect(JSON.parse(String(post?.init?.body))).toEqual({ reason: 'Audit vendor' });
    expect((post?.init?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-test-token');
  });

  it('reveals hidden characters in the kill-switch reason', async () => {
    renderAgents(OWNER(), {
      'GET /api/v1/agent-controls': () => jsonResponse(controls({ all_runs_paused: true, reason: `aman${RLO}exe.txt` })),
    });

    const killSwitch = await screen.findByTestId('kill-switch');
    expect(await within(killSwitch).findByText(/Alasan:/)).toHaveTextContent('Alasan: aman⟦U+202E⟧exe.txt');
    expect(killSwitch.textContent).not.toContain(RLO);
  });

  it('shows no management controls and no budget to a unit member with only agents.read', async () => {
    const { calls } = renderAgents(
      makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['office.overview.read', 'agents.read'])] }),
    );

    const card = await screen.findByTestId('agent-card');
    expect(within(card).queryByRole('button')).not.toBeInTheDocument();
    expect(await screen.findByText('Run agent diizinkan')).toBeInTheDocument();
    expect(within(screen.getByTestId('kill-switch')).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByTestId('usage-panel')).not.toBeInTheDocument();
    expect(screen.getByText('Anda tidak memiliki akses untuk melihat run agent di unit ini.')).toBeInTheDocument();
    const paths = calls.map((call) => call.url.pathname);
    expect(paths).not.toContain('/api/v1/agent-usage');
    expect(paths).not.toContain('/api/v1/agent-runs');
  });

  it('refuses the page without agents.read and asks the API for nothing', async () => {
    const { calls } = renderAgents(makeMe({ global_permissions: [], business_units: [unit(BU.kopi)] }));

    expect(await screen.findByText('Anda belum memiliki akses untuk melihat AI agents.')).toBeInTheDocument();
    const paths = calls.map((call) => call.url.pathname);
    expect(paths).not.toContain('/api/v1/agents');
    expect(paths).not.toContain('/api/v1/agent-controls');
  });
});
