import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { RunDetailView } from '@/components/agents/RunDetailView';
import { StartRunForm } from '@/components/agents/StartRunForm';
import { AppShell } from '@/components/AppShell';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { AgentRun, AgentRunDetail } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, OWNER_BU_PERMISSIONS, stubApi, unit } from './fixtures';

const push = vi.fn<(href: string) => void>();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/tasks',
}));

const TASK_ID = '55555555-5555-4555-8555-555555555555';
const RUN_ID = '44444444-4444-4444-8444-444444444444';
const RLO = String.fromCodePoint(0x202e);

function run(overrides: Partial<AgentRun> = {}): AgentRun {
  return {
    id: RUN_ID,
    business_unit_id: BU.kopi.id,
    task_id: TASK_ID,
    task_title: 'Kampanye kopi susu',
    agent_key: 'orchestrator',
    agent_version: 1,
    prompt_version: 'orchestrator-2026-12-01',
    model_alias: 'planner',
    model_id: 'scripted-planner',
    mode: 'PLAN_AND_EXECUTE',
    status: 'WAITING_APPROVAL',
    requested_by: { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' },
    plan_summary: `Rencana <script>alert(1)</script> ${RLO}aman`,
    result_summary: null,
    failure_code: null,
    model_calls: 1,
    tool_call_count: 2,
    input_tokens: 1200,
    output_tokens: 200,
    cost_usd: '0.00000000',
    can_cancel: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    started_at: '2026-01-01T00:00:01Z',
    finished_at: null,
    ...overrides,
  };
}

function detail(overrides: Partial<AgentRunDetail> = {}): AgentRunDetail {
  return {
    run: run(),
    steps: [
      {
        id: '88888888-8888-4888-8888-888888888888',
        step_index: 1, // the API numbers steps from 1
        tool_name: 'create_subtask_draft',
        tool_version: 1,
        risk_level: 'LOW',
        policy_decision: 'ALLOW',
        policy_reason: null,
        requires_approval: false,
        status: 'PENDING',
        input: { title: `<b>Riset</b> ${RLO}x`, description: null, priority: 2 },
        input_hash: 'b'.repeat(64),
        output: null,
        error_code: null,
        feedback: null,
        can_rate: false,
        created_at: '2026-01-01T00:00:01Z',
        started_at: null,
        finished_at: null,
      },
    ],
    approvals: [],
    events: [
      {
        seq: 2,
        event_type: 'plan.recorded',
        trust_level: 'UNTRUSTED',
        actor_type: 'AGENT',
        actor_user_id: null,
        payload: { steps: 1 },
        created_at: '2026-01-01T00:00:02Z',
      },
    ],
    usage: [
      {
        id: '99999999-9999-4999-8999-999999999999',
        status: 'SETTLED',
        outcome: 'ok',
        model_id: 'scripted-planner',
        reserved_usd: '0.25000000',
        cost_usd: '0.00012300',
        input_tokens: 1200,
        output_tokens: 200,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        stop_reason: 'tool_use',
        created_at: '2026-01-01T00:00:01Z',
        settled_at: '2026-01-01T00:00:02Z',
      },
    ],
    documents: [],
    ...overrides,
  };
}

const me = () => makeMe({ business_units: [unit(BU.kopi, OWNER_BU_PERMISSIONS)] });

function renderInShell(children: React.ReactNode, routes: Parameters<typeof stubApi>[0]) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me()),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{children}</AppShell>
    </SessionProvider>,
  );
  return api;
}

beforeEach(() => {
  push.mockReset();
});

afterEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

describe('Starting a run', () => {
  it('sends the mode with an Idempotency-Key and opens the new run', async () => {
    const { calls } = renderInShell(<StartRunForm taskId={TASK_ID} />, {
      'POST /api/v1/agent-runs': () => jsonResponse(run({ status: 'RECEIVED' }), { status: 202 }),
    });

    await userEvent.click(await screen.findByLabelText(/Rencana & eksekusi/));
    await userEvent.click(screen.getByRole('button', { name: 'Jalankan AI Orchestrator' }));

    const post = calls.find((call) => call.method === 'POST');
    expect(JSON.parse(String(post?.init?.body))).toEqual({
      task_id: TASK_ID,
      agent_key: 'orchestrator',
      mode: 'PLAN_AND_EXECUTE',
    });
    const headers = post?.init?.headers as Record<string, string>;
    expect(headers['Idempotency-Key']).toMatch(/^[0-9a-f-]{36}$/);
    expect(headers['X-CSRF-Token']).toBe('csrf-test-token');
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/agents/runs/${RUN_ID}`));
  });

  it('retries with the same key after a lost response, and uses a new key for a new request', async () => {
    let attempts = 0;
    const { calls } = renderInShell(<StartRunForm taskId={TASK_ID} />, {
      'POST /api/v1/agent-runs': () => {
        attempts += 1;
        if (attempts === 1) {
          throw new TypeError('network down');
        }
        return jsonResponse(run(), { status: 202 });
      },
    });

    const submit = await screen.findByRole('button', { name: 'Jalankan AI Orchestrator' });
    await userEvent.click(submit);
    expect(await screen.findByText('Tidak dapat terhubung ke server.')).toBeInTheDocument();
    await userEvent.click(submit);
    await waitFor(() => expect(push).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(submit).toBeEnabled());
    await userEvent.click(submit);
    await waitFor(() => expect(push).toHaveBeenCalledTimes(2));

    const keys = calls
      .filter((call) => call.method === 'POST')
      .map((call) => (call.init?.headers as Record<string, string>)['Idempotency-Key']);
    expect(keys).toHaveLength(3);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it('shows why the API refused to start a run', async () => {
    renderInShell(<StartRunForm taskId={TASK_ID} />, {
      'POST /api/v1/agent-runs': () =>
        jsonResponse({ code: 'BUDGET_EXHAUSTED', message: 'x', request_id: 'req-9' }, { status: 409 }),
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Jalankan AI Orchestrator' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Budget AI untuk hari ini sudah habis. (ID permintaan: req-9)');
    expect(push).not.toHaveBeenCalled();
  });
});

describe('Run detail', () => {
  it('shows the plan and proposed arguments as untrusted text', async () => {
    renderInShell(<RunDetailView runId={RUN_ID} />, {
      [`GET /api/v1/agent-runs/${RUN_ID}`]: () => jsonResponse(detail()),
    });

    expect(await screen.findByTestId('run-status')).toHaveTextContent('Menunggu approval');
    const plan = screen.getByTestId('plan-summary');
    expect(plan).toHaveTextContent('Rencana <script>alert(1)</script> ⟦U+202E⟧aman');
    expect(document.querySelector('script:not([src])')).toBeNull();
    expect(screen.getByTestId('run-step')).toHaveTextContent(/^1\. /);
    const input = screen.getByTestId('step-input');
    expect(input.querySelector('b')).toBeNull();
    expect(input.textContent).toContain('<b>Riset</b> ⟦U+202E⟧x');
    expect(screen.getByTestId('run-cost')).toHaveTextContent('US$0.00');
    expect(within(screen.getByTestId('run-events')).getByText('Keluaran model (tidak tepercaya)')).toBeInTheDocument();
    // Ledger amounts are decimal strings shown exactly (no float rounding).
    expect(screen.getByText('US$0.000123')).toBeInTheDocument();
    expect(screen.getByText('US$0.25')).toBeInTheDocument();
  });

  it('lets the reader say whether a finished draft was used', async () => {
    const [step] = detail().steps;
    renderInShell(<RunDetailView runId={RUN_ID} />, {
      [`GET /api/v1/agent-runs/${RUN_ID}`]: () =>
        jsonResponse(
          detail({
            run: run({ status: 'COMPLETED', can_cancel: false }),
            steps: step ? [{ ...step, status: 'SUCCEEDED', can_rate: true }, { ...step, id: 'other', step_index: 2 }] : [],
          }),
        ),
    });
    const [draft, other] = await screen.findAllByTestId('run-step');
    expect(within(draft as HTMLElement).getByRole('button', { name: 'Dipakai' })).toBeInTheDocument();
    expect(within(other as HTMLElement).queryByRole('button', { name: 'Dipakai' })).not.toBeInTheDocument();
  });

  it('names the documents the model was shown, once each, with what was read of it', async () => {
    const [document, version] = ['12121212-1212-4212-8212-121212121212', '34343434-3434-4434-8434-343434343434'];
    renderInShell(<RunDetailView runId={RUN_ID} />, {
      [`GET /api/v1/agent-runs/${RUN_ID}`]: () =>
        jsonResponse(
          detail({
            documents: ['', 'Sapaan', 'Sapaan', 'Penutup'].map((heading) => ({ document_id: document, version_id: version, version: 2, title: `Gaya${RLO} caption`, heading })),
          }),
        ),
    });
    const list = await screen.findByTestId('run-documents');
    expect(within(list).getByRole('link')).toHaveAttribute('href', `/knowledge/${document}?version=${version}`);
    expect(list).toHaveTextContent('versi 2 · pembukanya, bagian “Sapaan”, bagian “Penutup”');
    expect(list.textContent).not.toContain(RLO);
  });

  it('cancels an active run and reloads it', async () => {
    let cancelled = false;
    const { calls } = renderInShell(<RunDetailView runId={RUN_ID} />, {
      [`GET /api/v1/agent-runs/${RUN_ID}`]: () =>
        jsonResponse(
          cancelled
            ? detail({ run: run({ status: 'CANCELLED', can_cancel: false, result_summary: 'Dibatalkan oleh Owner Demo' }) })
            : detail(),
        ),
      [`POST /api/v1/agent-runs/${RUN_ID}/cancel`]: () => {
        cancelled = true;
        return jsonResponse(run({ status: 'CANCELLED', can_cancel: false }));
      },
    });

    await userEvent.type(await screen.findByLabelText('Alasan pembatalan (opsional)'), 'Salah task');
    await userEvent.click(screen.getByRole('button', { name: 'Batalkan run' }));

    const post = calls.find((call) => call.method === 'POST');
    expect(JSON.parse(String(post?.init?.body))).toEqual({ reason: 'Salah task' });
    expect(await screen.findByText('Dibatalkan')).toBeInTheDocument();
    expect(screen.queryByTestId('cancel-run')).toBeNull();
  });

  it('explains a failure code in Indonesian', async () => {
    renderInShell(<RunDetailView runId={RUN_ID} />, {
      [`GET /api/v1/agent-runs/${RUN_ID}`]: () =>
        jsonResponse(detail({ run: run({ status: 'FAILED', can_cancel: false, failure_code: 'PLAN_REJECTED_BY_POLICY' }) })),
    });

    expect(await screen.findByTestId('failure-code')).toHaveTextContent('PLAN_REJECTED_BY_POLICY');
    expect(screen.getByText(/Rencana ditolak policy/)).toBeInTheDocument();
  });
});
