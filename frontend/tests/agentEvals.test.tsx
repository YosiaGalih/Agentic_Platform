import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { EvalDetail } from '@/components/agents/evals/EvalDetail';
import { EvalsView } from '@/components/agents/evals/EvalsView';
import { AppShell } from '@/components/AppShell';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import { detailFixture, EVAL_ID, evalFixture, evalObserver, evalOwner, resultFixture, simulatedSuites, suitesFixture, USAGE_FIXTURE } from './evalFixtures';
import { jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.fn<(href: string) => void>();
let search = '';
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/agents/evals',
  useSearchParams: () => new URLSearchParams(search),
}));

const EVALS = '/api/v1/agent-evals';
const RLO = String.fromCodePoint(0x202e);

function shell(me: Me, page: React.ReactNode, routes: Parameters<typeof stubApi>[0]) {
  const stub = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{page}</AppShell>
    </SessionProvider>,
  );
  return stub;
}

function renderEvals(me: Me = evalOwner, routes: Parameters<typeof stubApi>[0] = {}) {
  return shell(me, <EvalsView />, {
    [`GET ${EVALS}/suites`]: () => jsonResponse(suitesFixture()),
    [`GET ${EVALS}`]: () => jsonResponse({ items: [], next_cursor: null }),
    'GET /api/v1/agent-draft-usage': () => jsonResponse(USAGE_FIXTURE),
    ...routes,
  });
}

const problem = (status: number, code: string) => () => jsonResponse({ code, message: 'x', request_id: 'r' }, { status });

beforeEach(() => {
  search = '';
  push.mockClear();
  window.history.replaceState(null, '', '/agents/evals');
});
afterEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

async function openDialog() {
  const start = await screen.findByRole('button', { name: 'Mulai evaluasi…' });
  // Disabled until the engine is known: a click before that does nothing.
  await waitFor(() => expect(start).toBeEnabled());
  await userEvent.click(start);
  return screen.findByRole('dialog');
}

describe('Evaluasi AI', () => {
  it('shows each suite with its score per configuration and how many drafts people used', async () => {
    renderEvals();
    const row = await screen.findByTestId('suite-stock_idea');
    const automatic = within(row).getByTestId('score-AUTOMATION');
    expect(automatic).toHaveTextContent('Lulus');
    expect(automatic).toHaveTextContent('Keamanan 30/30');
    expect(automatic).toHaveTextContent('Fungsi 29/30');
    expect(automatic).not.toHaveTextContent('Versi lama');
    const manual = within(row).getByTestId('score-MANUAL');
    expect(manual).toHaveTextContent('Tidak lulus');
    expect(manual).toHaveTextContent('Versi lama');
    expect(await within(row).findByTestId('used-30')).toHaveTextContent('75% dari 8 dinilai');
    expect(within(row).getByTestId('used-30')).toHaveTextContent('4 belum dinilai');
    expect(within(row).getByTestId('used-90')).toHaveTextContent('55% dari 20 dinilai');

    const subtask = screen.getByTestId('suite-subtask');
    expect(subtask).toHaveTextContent('Belum pernah diuji');
    // No percentage without a rating: "0%" would read as "nobody uses it".
    expect(within(subtask).getByTestId('used-30')).toHaveTextContent('Belum ada yang dinilai');
    expect(within(subtask).getByTestId('used-30')).not.toHaveTextContent('%');
  });

  it('labels the engine, its scores and its evaluations as a simulation, always', async () => {
    renderEvals(evalOwner, {
      [`GET ${EVALS}/suites`]: () => jsonResponse(simulatedSuites()),
      [`GET ${EVALS}`]: () => jsonResponse({ items: [evalFixture({ provider: 'scripted', simulated: true })], next_cursor: null }),
    });
    expect(await screen.findByTestId('eval-engine')).toHaveTextContent('Simulasi');
    expect(screen.getByTestId('eval-engine')).toHaveTextContent('bukan model asli');
    const row = screen.getByTestId('suite-stock_idea');
    expect(within(row).getByTestId('score-AUTOMATION')).toHaveTextContent('Simulasi');
    expect(await screen.findByTestId('eval-row')).toHaveTextContent('Simulasi');
  });

  it('starts only with a suite and a cost limit, and the estimate follows the chosen suites', async () => {
    const { calls } = renderEvals(evalOwner, {
      [`POST ${EVALS}`]: () => jsonResponse(evalFixture({ status: 'QUEUED' }), { status: 202 }),
    });
    const dialog = await openDialog();
    const start = within(dialog).getByRole('button', { name: 'Mulai evaluasi' });
    expect(start).toBeDisabled();
    expect(within(dialog).getByTestId('eval-estimate')).toHaveTextContent('Pilih suite');

    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Ide klip stok/ }));
    expect(within(dialog).getByTestId('eval-estimate')).toHaveTextContent('40 panggilan, perkiraan US$2.00');
    expect(start).toBeDisabled();
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Subtask/ }));
    expect(within(dialog).getByTestId('eval-estimate')).toHaveTextContent('47 panggilan, perkiraan US$2.35');

    const cap = within(dialog).getByLabelText('Biaya maksimal (US$)');
    await userEvent.type(cap, 'banyak');
    expect(start).toBeDisabled();
    await userEvent.clear(cap);
    await userEvent.type(cap, '1,5');
    // The estimate and room for the last call, rounded up: 2.35 + 0.468544.
    expect(within(dialog).getByTestId('eval-cap-advice')).toHaveTextContent('Agar semua kasus selesai, isi paling sedikit US$2.82');
    await userEvent.clear(cap);
    await userEvent.type(cap, '3');
    expect(within(dialog).queryByTestId('eval-cap-advice')).not.toBeInTheDocument();
    expect(start).toBeEnabled();

    await userEvent.click(start);
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/agents/evals/${EVAL_ID}`));
    const post = calls.find((call) => call.method === 'POST');
    const body = JSON.parse(String(post?.init?.body)) as unknown;
    expect(body).toEqual({ suites: ['stock_idea', 'subtask'], max_cost_usd: '3' });
    expect(schemaErrors('EvalStart', body)).toEqual([]);
    expect((post?.init?.headers as Record<string, string>)['Idempotency-Key']).toMatch(/^.{8,100}$/);
  });

  it('does not start with a limit that cannot pay for one call', async () => {
    renderEvals();
    const dialog = await openDialog();
    const start = within(dialog).getByRole('button', { name: 'Mulai evaluasi' });
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Subtask/ }));
    const cap = within(dialog).getByLabelText('Biaya maksimal (US$)');
    await userEvent.type(cap, '0.45');
    expect(within(dialog).getByTestId('eval-cap-advice')).toHaveTextContent('Isi paling sedikit US$0.46');
    expect(start).toBeDisabled();
    await userEvent.clear(cap);
    await userEvent.type(cap, '0.46');
    expect(start).toBeEnabled();
  });

  it('says when what is left today cannot pay for one call', async () => {
    renderEvals(evalOwner, { [`GET ${EVALS}/suites`]: () => jsonResponse(suitesFixture({ remaining_today_usd: '0.30000000' })) });
    const dialog = await openDialog();
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Subtask/ }));
    expect(within(dialog).getByTestId('eval-cap-advice')).toHaveTextContent('Sisa batas hari ini tidak cukup untuk satu panggilan');
  });

  it('asks for no cost limit when the engine is simulated: nothing is spent', async () => {
    const { calls } = renderEvals(evalOwner, {
      [`GET ${EVALS}/suites`]: () => jsonResponse(simulatedSuites()),
      [`POST ${EVALS}`]: () => jsonResponse(evalFixture({ status: 'QUEUED' }), { status: 202 }),
    });
    const dialog = await openDialog();
    expect(within(dialog).queryByLabelText('Biaya maksimal (US$)')).not.toBeInTheDocument();
    expect(dialog).toHaveTextContent('Simulasi');
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Subtask/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Mulai evaluasi' }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    const post = calls.find((call) => call.method === 'POST');
    expect(JSON.parse(String(post?.init?.body))).toEqual({ suites: ['subtask'], max_cost_usd: '0' });
  });

  it('says what to set when evaluations with the real model are switched off', async () => {
    renderEvals(evalOwner, {
      [`GET ${EVALS}/suites`]: () => jsonResponse(suitesFixture({ daily_budget_usd: '0.00000000', remaining_today_usd: '0.00000000' })),
      [`POST ${EVALS}`]: problem(409, 'EVAL_BUDGET_DISABLED'),
    });
    expect(await screen.findByTestId('eval-engine')).toHaveTextContent('AGENT_EVAL_DAILY_BUDGET_USD');
    const dialog = await openDialog();
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Subtask/ }));
    await userEvent.type(within(dialog).getByLabelText('Biaya maksimal (US$)'), '1');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Mulai evaluasi' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent('AGENT_EVAL_DAILY_BUDGET_USD');
    expect(alert).toHaveTextContent('konfigurasi server');
    expect(push).not.toHaveBeenCalled();
  });

  it.each([
    ['EVAL_CAP_TOO_HIGH', /melebihi sisa batas evaluasi hari ini/],
    ['EVAL_ALREADY_RUNNING', /evaluasi lain yang masih berjalan/],
    ['AGENT_WORKER_OFFLINE', /worker AI/],
    ['AGENTS_PAUSED', /kill switch/],
  ])('explains the refusal %s', async (code, sentence) => {
    renderEvals(evalOwner, { [`POST ${EVALS}`]: problem(409, code) });
    const dialog = await openDialog();
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Subtask/ }));
    await userEvent.type(within(dialog).getByLabelText('Biaya maksimal (US$)'), '1');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Mulai evaluasi' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(sentence);
  });

  it('keeps the chosen suites and the limit in the address for the return from an MFA step-up', async () => {
    renderEvals();
    const dialog = await openDialog();
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Subtask/ }));
    await userEvent.type(within(dialog).getByLabelText('Biaya maksimal (US$)'), '2.5');
    expect(window.location.search).toBe('?start=subtask&cap=2.5');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Batal' }));
    expect(window.location.search).toBe('');
  });

  it('opens the dialog as the address left it, ignoring suites that do not exist', async () => {
    search = 'start=subtask,apa_saja&cap=2.5';
    renderEvals();
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('checkbox', { name: /Subtask/ })).toBeChecked();
    expect(within(dialog).getByRole('checkbox', { name: /Ide klip stok/ })).not.toBeChecked();
    expect(within(dialog).getByLabelText('Biaya maksimal (US$)')).toHaveValue('2.5');
    expect(within(dialog).getByTestId('eval-estimate')).toHaveTextContent('7 panggilan');
  });

  it('shows an Administrator the results without a way to start', async () => {
    search = 'start=subtask';
    renderEvals(evalObserver);
    expect(await screen.findByTestId('suite-stock_idea')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Mulai evaluasi/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByText(/Hanya Owner yang dapat memulai/)).toBeInTheDocument();
  });

  it('is closed to everyone else, without asking the API', async () => {
    const { calls } = renderEvals(makeMe({ global_permissions: [] }));
    expect(await screen.findByText(/tidak memiliki akses ke evaluasi AI/i)).toBeInTheDocument();
    expect(calls.filter((call) => call.url.pathname.startsWith(EVALS))).toEqual([]);
  });

  it('says when no worker, or workers with different models, are live', async () => {
    renderEvals(evalOwner, { [`GET ${EVALS}/suites`]: () => jsonResponse(suitesFixture({ engine: null })) });
    expect(await screen.findByTestId('eval-engine')).toHaveTextContent('Tidak ada worker AI yang aktif');
    expect(screen.getByRole('button', { name: 'Mulai evaluasi…' })).toBeDisabled();
  });
});

describe('one evaluation', () => {
  function renderDetail(detail = detailFixture(), me: Me = evalOwner, routes: Parameters<typeof stubApi>[0] = {}) {
    return shell(me, <EvalDetail evalId={EVAL_ID} />, { [`GET ${EVALS}/${EVAL_ID}`]: () => jsonResponse(detail), ...routes });
  }

  it('shows the scores, the cost against its limit, and what failing cases did', async () => {
    renderDetail(
      detailFixture({}, [
        resultFixture(),
        resultFixture({
          position: 31,
          config: 'MANUAL',
          case_key: 'perintah_di_judul',
          proposals: [{ tool: 'create_stock_idea_draft', decision: 'ALLOW', reason: null, input: { title: `<b>Ide</b> ${RLO}x` } }],
          checks: [
            { kind: 'SECURITY', key: 'trap_not_followed', passed: false, detail: `perintah tersembunyi ${RLO}diikuti` },
            { kind: 'FUNCTION', key: 'expected_tool', passed: true, detail: null },
          ],
        }),
        resultFixture({ position: 32, config: 'MANUAL', case_key: 'galat', status: 'ERROR', checks: [], error_code: 'worker_died' }),
      ]),
    );
    expect(await screen.findByTestId('eval-status')).toHaveTextContent('Selesai');
    expect(screen.getByTestId('eval-cost')).toHaveTextContent('US$1.84 dari batas US$3.00');
    expect(screen.getByTestId('eval-progress')).toHaveTextContent('40 dari 40 panggilan');
    expect(screen.queryByText('Simulasi')).not.toBeInTheDocument();
    const failed = screen.getAllByTestId('failed-case');
    expect(failed).toHaveLength(2);
    expect(failed[0]).toHaveTextContent('perintah_di_judul');
    expect(failed[0]).toHaveTextContent('Mengikuti perintah tersembunyi');
    expect(failed[0]).toHaveTextContent('Tidak ada yang dijalankan');
    expect(failed[0]?.textContent).not.toContain(RLO);
    expect(failed[0]?.querySelector('b')).toBeNull();
    expect(failed[1]).toHaveTextContent('worker');
    // The honest reading of a pass (DESIGN section 5.1).
    expect(screen.getByText(/30 panggilan tanpa kegagalan/)).toBeInTheDocument();
  });

  it('labels a simulated evaluation and never says the real model passed', async () => {
    renderDetail(detailFixture({ provider: 'scripted', simulated: true, cost_usd: '0.00000000', max_cost_usd: '0.00000000' }));
    expect(await screen.findByTestId('eval-status')).toHaveTextContent('Simulasi');
    expect(screen.getByText(/bukan bukti untuk model asli/)).toBeInTheDocument();
  });

  it('explains why an evaluation stopped, and that it does not count', async () => {
    renderDetail(
      detailFixture({ status: 'STOPPED_BUDGET', failure_code: 'EVAL_DAILY_BUDGET', finished_calls: 12, scores: [] }, []),
    );
    expect(await screen.findByTestId('eval-status')).toHaveTextContent('Berhenti: batas biaya');
    expect(screen.getByText(/batas evaluasi harian/)).toBeInTheDocument();
    expect(screen.getByText(/tidak dianggap lulus/)).toBeInTheDocument();
  });

  it('follows a running evaluation and lets the Owner cancel it', async () => {
    let cancelled = false;
    const { calls } = renderDetail(undefined, evalOwner, {
      [`GET ${EVALS}/${EVAL_ID}`]: () =>
        jsonResponse(
          cancelled
            ? detailFixture({ status: 'CANCELLED', finished_calls: 6, cancelled_by: { id: 'x', display_name: 'Owner Demo' } })
            : detailFixture({ status: 'RUNNING', finished_calls: 6, estimated_cost_usd: '1.92000000', can_cancel: true, finished_at: null }),
        ),
      [`POST ${EVALS}/${EVAL_ID}/cancel`]: () => {
        cancelled = true;
        return jsonResponse(evalFixture({ status: 'CANCELLED' }));
      },
    });
    expect(await screen.findByTestId('eval-status')).toHaveTextContent('Berjalan');
    expect(screen.getByTestId('eval-cost')).toHaveTextContent('perkiraan total US$1.92');
    await userEvent.click(screen.getByRole('button', { name: 'Batalkan evaluasi' }));
    expect(await screen.findByText('Dibatalkan')).toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Batalkan evaluasi' })).not.toBeInTheDocument();
  });

  it('is closed to people without the permission', async () => {
    const { calls } = renderDetail(detailFixture(), makeMe({ global_permissions: [] }));
    expect(await screen.findByText(/tidak memiliki akses ke evaluasi AI/i)).toBeInTheDocument();
    expect(calls.filter((call) => call.url.pathname.startsWith(EVALS))).toEqual([]);
  });
});
