import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AutomationsView } from '@/components/agents/automations/AutomationsView';
import { AppShell } from '@/components/AppShell';
import { setCsrfToken } from '@/lib/api';
import { firingReason, periodLabel } from '@/lib/automationFormat';
import { formatDateTime } from '@/lib/format';
import { SessionProvider } from '@/lib/session';
import type { Automation, AutomationList, Me } from '@/lib/types';

import {
  automationAdmin,
  automationAuditor,
  automationOwner,
  automationsFixture,
  firingFixture,
  kopiSummary,
  LIVE,
  morning,
  weeklyIdeas,
} from './automationFixtures';
import { SIMULATED_ENGINE } from './evalFixtures';
import { jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

let search = '';
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/agents/automations',
  useSearchParams: () => new URLSearchParams(search),
}));

type Routes = Parameters<typeof stubApi>[0];

const PATH = '/api/v1/automations';
const RLO = String.fromCodePoint(0x202e);

function show(items: Automation[], { me = automationOwner, routes = {}, page = {} }: { me?: Me; routes?: Routes; page?: Partial<AutomationList> } = {}) {
  const stub = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${PATH}`]: () => jsonResponse(automationsFixture(items, page)),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <AutomationsView />
      </AppShell>
    </SessionProvider>,
  );
  return stub;
}

const card = (key: string) => screen.findByTestId(`automation-${key}`);
const problem = (status: number, code: string, details?: unknown) => () =>
  jsonResponse({ code, message: 'server text', request_id: 'r', ...(details ? { details } : {}) }, { status });

beforeEach(() => {
  search = '';
  window.history.replaceState(null, '', '/agents/automations');
});
afterEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

describe('Otomatisasi', () => {
  it('shows of each automation its stage, when it fires next, what it cost and its last results', async () => {
    show([
      weeklyIdeas({
        ...LIVE,
        next_at: '2026-12-28T01:00:00Z',
        spent_today_usd: '0.06120000',
        evidence: { needed: 6, done: 4, used: 1, needed_percent: 50, enough: false, missing: ['4 dari 6 ide dinilai', '25 % ide dipakai, minimal 50 %'] },
        latest: [
          firingFixture({ period_key: '2026-W52', status: 'SUCCEEDED', task_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1', cost_usd: '0.06120000' }),
          firingFixture({ id: '88888888-8888-4888-8888-888888888802', period_key: '2026-W51', status: 'FAILED', reason_code: 'NO_DRAFTS' }),
        ],
      }),
    ]);
    const ideas = await card('stock_weekly_ideas');
    expect(within(ideas).getByTestId('automation-stage')).toHaveTextContent('Uji coba');
    expect(within(ideas).getByTestId('automation-next')).toHaveTextContent(formatDateTime('2026-12-28T01:00:00Z'));
    expect(ideas).toHaveTextContent('US$0.0612 dari batas US$1.00 per hari');
    expect(ideas).toHaveTextContent('Dinyalakan oleh Owner Demo');

    const rows = within(ideas).getAllByTestId('firing-row');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Minggu ke-52, 2026');
    expect(rows[0]).toHaveTextContent('Berhasil');
    expect(within(rows[0] as HTMLElement).getByRole('link', { name: 'Buka tugas' })).toHaveAttribute('href', '/tasks/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1');
    expect(rows[1]).toHaveTextContent('Gagal');
    expect(rows[1]).toHaveTextContent('tidak menghasilkan satu draf pun');
  });

  it('says what activation still lacks, with its numbers, and does not offer it before that', async () => {
    show([
      weeklyIdeas({
        ...LIVE,
        evidence: { needed: 6, done: 4, used: 1, needed_percent: 50, enough: false, missing: ['4 dari 6 ide dinilai', '25 % ide dipakai, minimal 50 %'] },
      }),
      kopiSummary({ ...LIVE, evidence: { needed: 3, done: 3, used: null, needed_percent: null, enough: true, missing: [] } }),
    ]);
    const ideas = await card('stock_weekly_ideas');
    const lacking = within(ideas).getByTestId('automation-evidence');
    expect(lacking).toHaveTextContent('4 dari 6 ide dinilai');
    expect(lacking).toHaveTextContent('25 % ide dipakai, minimal 50 %');
    expect(within(ideas).getByRole('button', { name: 'Aktifkan…' })).toBeDisabled();

    const kopi = await card('kopi_daily_summary');
    expect(within(kopi).getByTestId('automation-evidence')).toHaveTextContent('Syarat sudah terpenuhi');
    expect(within(kopi).getByRole('button', { name: 'Aktifkan…' })).toBeEnabled();
    // It has no time of its own: it waits for a business day to close.
    expect(within(kopi).getByTestId('automation-next')).toHaveTextContent('Setelah tutup hari Kopi berikutnya');
  });

  it('switches off with one click and no dialog', async () => {
    let stopped = false;
    const { calls } = show([], {
      routes: {
        [`GET ${PATH}`]: () => jsonResponse(automationsFixture([kopiSummary(stopped ? { version: 4 } : LIVE)])),
        [`POST ${PATH}/kopi_daily_summary/stop`]: () => {
          stopped = true;
          return jsonResponse(kopiSummary({ version: 4 }));
        },
      },
    });
    await userEvent.click(within(await card('kopi_daily_summary')).getByRole('button', { name: 'Matikan' }));
    expect(await screen.findByText('“Ringkasan harian Kopi” dimatikan.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(1);
    await waitFor(async () => expect(within(await card('kopi_daily_summary')).getByTestId('automation-stage')).toHaveTextContent('Mati'));
    expect(within(await card('kopi_daily_summary')).queryByRole('button', { name: 'Matikan' })).not.toBeInTheDocument();
  });

  it('starts a trial after saying who is told and how long the consent lasts', async () => {
    const { calls } = show([weeklyIdeas()], {
      routes: { [`POST ${PATH}/stock_weekly_ideas/start-trial`]: () => jsonResponse(weeklyIdeas(LIVE)) },
    });
    await userEvent.click(within(await card('stock_weekly_ideas')).getByRole('button', { name: 'Mulai uji coba…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Mulai uji coba: Ide stock mingguan' });
    expect(dialog).toHaveTextContent('hanya diberitahukan kepada Anda');
    expect(dialog).toHaveTextContent('90 hari');
    expect(dialog).toHaveTextContent('US$1.00 per hari');
    // The address holds the choice, for the return from an MFA step-up.
    expect(new URLSearchParams(window.location.search).get('do')).toBe('start-trial');
    expect(new URLSearchParams(window.location.search).get('key')).toBe('stock_weekly_ideas');

    await userEvent.click(within(dialog).getByRole('button', { name: 'Mulai uji coba' }));
    expect(await screen.findByText('Uji coba “Ide stock mingguan” dimulai.')).toBeInTheDocument();
    const post = calls.find((call) => call.method === 'POST');
    const body = JSON.parse(String(post?.init?.body)) as unknown;
    expect(body).toEqual({ version: 0 });
    expect(schemaErrors('VersionIn', body)).toEqual([]);
    expect(window.location.search).toBe('');
  });

  it('opens the same dialog again after the step-up, but only for something still possible', async () => {
    search = 'do=activate&key=kopi_daily_summary';
    show([kopiSummary({ ...LIVE, evidence: { needed: 3, done: 3, used: null, needed_percent: null, enough: true, missing: [] } })]);
    const dialog = await screen.findByRole('dialog', { name: 'Aktifkan: Ringkasan harian Kopi' });
    expect(dialog).toHaveTextContent('Owner dan pemegang izin laporan Kopi');
  });

  it.each(['do=activate&key=kopi_daily_summary', 'do=hapus&key=kopi_daily_summary', 'do=renew&key=constructor'])('ignores an address that asks for %s', async (address) => {
    search = address;
    show([kopiSummary()]);
    await card('kopi_daily_summary');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('loads the card again when the stage changed under the dialog, and says so', async () => {
    let changed = false;
    show([], {
      routes: {
        [`GET ${PATH}`]: () =>
          jsonResponse(automationsFixture([changed ? kopiSummary({ ...LIVE, stage: 'SUSPENDED', stage_before_suspension: 'TRIAL', suspension_reason: 'REPEATED_FAILURES' }) : kopiSummary(LIVE)])),
        [`POST ${PATH}/kopi_daily_summary/renew`]: () => {
          changed = true;
          return problem(409, 'AUTOMATION_STAGE_CHANGED')();
        },
      },
    });
    await userEvent.click(within(await card('kopi_daily_summary')).getByRole('button', { name: 'Perpanjang izin…' }));
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Perpanjang 90 hari' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(await screen.findByText(/baru saja berubah/)).toBeInTheDocument();
    await waitFor(async () => expect(within(await card('kopi_daily_summary')).getByTestId('automation-stage')).toHaveTextContent('Ditangguhkan'));
  });

  it('keeps the dialog with the reason when the server refuses for the evidence or the evaluation', async () => {
    show([kopiSummary({ ...LIVE, evidence: { needed: 3, done: 3, used: null, needed_percent: null, enough: true, missing: [] } })], {
      routes: { [`POST ${PATH}/kopi_daily_summary/activate`]: problem(409, 'TRIAL_EVIDENCE_MISSING', { evidence: ['2 dari 3 kali berhasil'] }) },
    });
    await userEvent.click(within(await card('kopi_daily_summary')).getByRole('button', { name: 'Aktifkan…' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Aktifkan' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Uji coba belum cukup');
    expect(dialog).not.toHaveTextContent('server text');
  });

  it('explains a suspension in plain words and what can be done about it', async () => {
    show([
      weeklyIdeas({ ...LIVE, stage: 'SUSPENDED', stage_before_suspension: 'ACTIVE', suspension_reason: 'POLICY_VIOLATION' }),
      kopiSummary({ ...LIVE, stage: 'SUSPENDED', stage_before_suspension: 'ACTIVE', suspension_reason: 'APPROVAL_EXPIRED' }),
    ]);
    const ideas = await card('stock_weekly_ideas');
    expect(within(ideas).getByTestId('automation-suspension')).toHaveTextContent('AI mengusulkan tindakan di luar daftar');
    expect(ideas).not.toHaveTextContent('POLICY_VIOLATION');
    expect(within(ideas).getByRole('button', { name: 'Mulai uji coba lagi…' })).toBeEnabled();
    expect(within(ideas).queryByRole('button', { name: 'Perpanjang izin…' })).not.toBeInTheDocument();
    // An expired consent is the one suspension a renewal lifts, back to the stage it had.
    const kopi = await card('kopi_daily_summary');
    await userEvent.click(within(kopi).getByRole('button', { name: 'Perpanjang izin…' }));
    expect(await screen.findByRole('dialog')).toHaveTextContent('kembali ke tahap Aktif');
  });

  it('warns when the scheduler has been silent, because nothing fires then', async () => {
    show([kopiSummary(LIVE)], { page: { scheduler: { alive: false, last_seen_at: '2026-12-25T03:00:00Z' } } });
    const warning = await screen.findByTestId('scheduler-warning');
    expect(warning).toHaveTextContent('Penjadwal tidak aktif');
    expect(warning).toHaveTextContent(formatDateTime('2026-12-25T03:00:00Z'));
  });

  it('gives no warning while the scheduler lives', async () => {
    show([kopiSummary(LIVE)]);
    await card('kopi_daily_summary');
    expect(screen.queryByTestId('scheduler-warning')).not.toBeInTheDocument();
  });

  it('asks for a passed evaluation before an automation with AI, and links to it', async () => {
    show([weeklyIdeas({ evaluation_passed: false })]);
    const ideas = await card('stock_weekly_ideas');
    expect(within(ideas).getByTestId('automation-evaluation')).toHaveTextContent('belum lulus evaluasi');
    expect(within(ideas).getByRole('link', { name: 'Evaluasi AI' })).toHaveAttribute('href', '/agents/evals');
    expect(within(ideas).getByRole('button', { name: 'Mulai uji coba…' })).toBeDisabled();
  });

  it('says that no worker answers instead of blaming the evaluation', async () => {
    show([weeklyIdeas({ evaluation_passed: false })], { page: { engine: null } });
    expect(within(await card('stock_weekly_ideas')).getByTestId('automation-evaluation')).toHaveTextContent('Tidak ada worker AI yang aktif');
  });

  it.each(['TRIAL', 'ACTIVE'] as const)('tells what a missing evaluation means for one that is on (%s)', async (stage) => {
    show([weeklyIdeas({ ...LIVE, stage, evaluation_passed: false })]);
    const note = within(await card('stock_weekly_ideas')).getByTestId('automation-evaluation');
    expect(note).toHaveTextContent('belum lulus evaluasi');
    expect(note).toHaveTextContent('ditangguhkan pada jadwal berikutnya');
    expect(note).not.toHaveTextContent('belum bisa dinyalakan');
  });

  it('says that one that is on waits while no worker answers', async () => {
    show([weeklyIdeas({ ...LIVE, evaluation_passed: false })], { page: { engine: null } });
    const note = within(await card('stock_weekly_ideas')).getByTestId('automation-evaluation');
    expect(note).toHaveTextContent('Tidak ada worker AI yang aktif');
    expect(note).toHaveTextContent('menunggu');
    expect(note).not.toHaveTextContent('belum bisa dinyalakan');
  });

  it('labels an automation of the simulator as a simulation', async () => {
    show([weeklyIdeas(LIVE), morning()], { page: { engine: SIMULATED_ENGINE } });
    expect(await card('stock_weekly_ideas')).toHaveTextContent('Simulasi');
    expect(await card('morning_recommendations')).not.toHaveTextContent('Simulasi');
  });

  it('says that the morning recommendations are about every unit, not about the one whose name carries them', async () => {
    show([morning(), kopiSummary()]);
    expect(await card('morning_recommendations')).toHaveTextContent('UnitSemua unit');
    expect(await card('kopi_daily_summary')).toHaveTextContent('UnitKopi');
  });

  it('gives an Administrator only the switch-off', async () => {
    show([kopiSummary(LIVE), weeklyIdeas()], { me: automationAdmin });
    const kopi = await card('kopi_daily_summary');
    expect(within(kopi).getAllByRole('button').map((button) => button.textContent)).toEqual(['Matikan']);
    expect(within(await card('stock_weekly_ideas')).queryAllByRole('button')).toEqual([]);
    expect(screen.getByText('Hanya Owner yang dapat menyalakan otomatisasi.')).toBeInTheDocument();
  });

  it('gives an Auditor nothing to press, and everybody else nothing to see', async () => {
    show([kopiSummary(LIVE)], { me: automationAuditor });
    expect(within(await card('kopi_daily_summary')).queryAllByRole('button')).toEqual([]);
  });

  it('refuses the page without the permission and asks the API nothing', async () => {
    const { calls } = show([], { me: makeMe() });
    expect(await screen.findByText('Anda tidak memiliki akses ke otomatisasi.')).toBeInTheDocument();
    expect(calls.map((call) => call.url.pathname)).not.toContain(PATH);
  });

  it('pages through the older results on demand', async () => {
    const latest = Array.from({ length: 10 }, (_, day) =>
      firingFixture({ id: `88888888-8888-4888-8888-8888888888${String(10 + day)}`, period_key: `2026-12-${String(24 - day).padStart(2, '0')}` }),
    );
    show([morning({ ...LIVE, latest })], {
      routes: {
        [`GET ${PATH}/morning_recommendations/firings`]: () =>
          jsonResponse({
            items: [...latest, firingFixture({ id: '88888888-8888-4888-8888-888888888899', period_key: '2026-12-14', status: 'MISSED', recommendation_count: null })],
            next_cursor: null,
          }),
      },
    });
    const automation = await card('morning_recommendations');
    expect(within(automation).getAllByTestId('firing-row')).toHaveLength(10);
    await userEvent.click(within(automation).getByRole('button', { name: 'Riwayat lengkap' }));
    await waitFor(() => expect(within(automation).getAllByTestId('firing-row')).toHaveLength(11));
    expect(within(automation).getAllByTestId('firing-row')[10]).toHaveTextContent('Terlewat');
  });

  it('shows names as text with hidden characters made visible', async () => {
    show([kopiSummary({ ...LIVE, activated_by: { id: '99999999-9999-4999-8999-999999999991', display_name: `Owner${RLO}` } })]);
    expect((await card('kopi_daily_summary')).textContent).not.toContain(RLO);
  });
});

describe('automationFormat', () => {
  it('writes periods as people say them', () => {
    expect(periodLabel('2026-W53')).toBe('Minggu ke-53, 2026');
    expect(periodLabel('2026-12-24')).toBe('24 Des 2026');
    expect(periodLabel('lain')).toBe('lain');
  });

  it('explains every reason the backend can write', () => {
    for (const code of ['UNIT_INACTIVE', 'AGENTS_PAUSED', 'AGENT_DISABLED', 'AGENT_WORKER_OFFLINE', 'DAILY_LIMIT', 'COST_LIMIT', 'BUDGET_EXCEEDED', 'NOT_LIVE', 'NO_DRAFTS', 'INTERNAL_ERROR', 'ACTIVATOR_NOT_AUTHORIZED', 'APPROVAL_EXPIRED', 'EVALUATION_REQUIRED', 'POLICY_VIOLATION', 'REPEATED_FAILURES', 'LOW_USE', 'MODEL_ERROR', 'CANCELLED']) {
      expect(firingReason(code), code).not.toBe(code);
    }
    expect(firingReason('BARU')).toBe('BARU');
    expect(firingReason(null)).toBe('');
  });
});
