import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { CampaignList } from '@/components/marketing/CampaignList';
import { CampaignView } from '@/components/marketing/CampaignView';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Campaign, CampaignCost, Me } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { CAMPAIGN_ID, campaignFixture, campaignRow, COST_ID, costFixture, MARKETER_PERMISSIONS, POST_ID, postRow } from './marketingFixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }), usePathname: () => '/marketing/campaigns' }));

const NOW = new Date('2026-12-31T05:00:00Z'); // noon in WIB
const ALL = '/api/v1/marketing/campaigns';
const ONE = `${ALL}/${CAMPAIGN_ID}`;
const COSTS = `${ONE}/costs`;
const CHANNEL = '55555555-5555-4555-8555-555555555551';
const PROMO = '55555555-5555-4555-8555-555555555552';

const of = (...permissions: string[]) => makeMe({ global_permissions: [], business_units: [unit(BU.kopi, permissions)] });
const marketer = of(...MARKETER_PERMISSIONS);
const cashier = of('marketing.read', 'kopi.orders.read');
const finance = of('marketing.costs.read', 'marketing.costs.record', 'kopi.reports.read');
const owner = of(...MARKETER_PERMISSIONS, 'kopi.reports.read');

type Routes = Parameters<typeof stubApi>[0];
const errorResponse = (status: number, code: string, fields: { field: string; code: string }[] = []) =>
  jsonResponse({ code, message: 'x', request_id: 'r1', field_errors: fields.map((one) => ({ ...one, message: 'x' })) }, { status });
const costs = (items: CampaignCost[] = [], spent = '0', planned: string | null = null, waiting = '0') => jsonResponse({ items, truncated: false, spent, waiting, planned_cost: planned });

function open(me: Me, view: React.ReactNode, routes: Routes = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/kopi/channels': () => jsonResponse({ items: [{ id: CHANNEL, business_unit_id: BU.kopi.id, code: 'GOFOOD', name: 'GoFood', kind: 'MARKETPLACE', status: 'ACTIVE', fee_percent: '20.00', fee_version: 1, version: 1 }] }),
    [`GET /api/v1/kopi/channels/${CHANNEL}/promos`]: () =>
      jsonResponse({ items: [{ id: PROMO, business_unit_id: BU.kopi.id, channel_id: CHANNEL, promo_percent: 15, starts_on: '2026-12-28', ends_on: '2027-01-10', status: 'ACTIVE' }] }),
    [`GET ${COSTS}`]: () => costs(),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}
type Api = ReturnType<typeof stubApi>;
const bodies = (api: Api, method: string, path: string) =>
  api.calls.filter((call) => call.method === method && call.url.pathname === path).map((call) => (call.init?.body ? (JSON.parse(String(call.init.body)) as Record<string, unknown>) : undefined));
const keysOf = (api: Api, path: string) => api.calls.filter((call) => call.method === 'POST' && call.url.pathname === path).map((call) => new Headers(call.init?.headers).get('Idempotency-Key'));
const openOne = (me: Me, campaign: Campaign | (() => Campaign), routes: Routes = {}) =>
  open(me, <CampaignView campaignId={CAMPAIGN_ID} />, { [`GET ${ONE}`]: () => jsonResponse(typeof campaign === 'function' ? campaign() : campaign), ...routes });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: NOW });
  setCsrfToken('csrf');
});
afterEach(() => {
  vi.useRealTimers();
  setCsrfToken(null);
  push.mockReset();
  vi.restoreAllMocks();
});

describe('the campaigns', () => {
  it('says of each when it runs, how many posts it has and what it cost', async () => {
    open(marketer, <CampaignList />, {
      [`GET ${ALL}`]: () => jsonResponse({ items: [campaignRow(), campaignRow({ id: COST_ID, name: 'Tanpa rencana', phase: 'ENDED', planned_cost: null, spent: '0', post_count: 0 })], truncated: false }),
    });
    const [first, second] = await screen.findAllByTestId('campaign-row');
    expect(within(first!).getByRole('link', { name: /Tahun baru di kedai/ })).toHaveAttribute('href', `/marketing/campaigns/${CAMPAIGN_ID}`);
    expect(first).toHaveTextContent('28 Des 2026 – 10 Jan 2027');
    expect(first).toHaveTextContent('2 kiriman');
    expect(first).toHaveTextContent('Rp 150.000 dari rencana Rp 500.000');
    expect(first).toHaveTextContent('Berjalan');
    expect(second).toHaveTextContent('Selesai');
    expect(second).toHaveTextContent('Rp 0, tanpa rencana biaya');
  });

  it('tells a reader without the costs nothing of them, and offers no new one', async () => {
    open(cashier, <CampaignList />, { [`GET ${ALL}`]: () => jsonResponse({ items: [campaignRow({ planned_cost: null, spent: null, waiting: null })], truncated: false }) });
    expect(await screen.findByTestId('campaign-row')).not.toHaveTextContent(/Rp|rencana/);
    expect(screen.queryByRole('button', { name: 'Kampanye baru' })).not.toBeInTheDocument();
  });

  it('tells Finance nothing of the posts', async () => {
    open(finance, <CampaignList />, { [`GET ${ALL}`]: () => jsonResponse({ items: [campaignRow({ post_count: null })], truncated: false }) });
    expect(await screen.findByTestId('campaign-row')).not.toHaveTextContent('kiriman');
  });

  it('shows those that were put away', async () => {
    const user = userEvent.setup();
    const api = open(marketer, <CampaignList />, {
      [`GET ${ALL}`]: ({ url }) => jsonResponse({ items: url.searchParams.get('archived') === 'true' ? [campaignRow({ name: 'Tahun lalu', archived: true })] : [], truncated: true }),
    });
    expect(await screen.findByText(/Belum ada kampanye/)).toBeVisible();
    await user.selectOptions(screen.getByLabelText('Tampilkan'), 'Diarsipkan');
    expect(await screen.findByText('Tahun lalu')).toBeVisible();
    expect(screen.getByText(/Hanya 100 kampanye terbaru/)).toBeVisible();
    expect(api.calls.some((call) => call.url.pathname === ALL && call.url.searchParams.get('archived') === 'true')).toBe(true);
  });

  it('is closed to who may neither read marketing nor its costs', async () => {
    const api = open(of('kopi.reports.read'), <CampaignList />);
    expect(await screen.findByRole('heading', { name: 'Akses ditolak' })).toBeVisible();
    expect(api.calls.some((call) => call.url.pathname.startsWith('/api/v1/marketing'))).toBe(false);
  });

  it('makes one, with what the API declares', async () => {
    const user = userEvent.setup();
    const api = open(marketer, <CampaignList />, {
      [`GET ${ALL}`]: () => jsonResponse({ items: [], truncated: false }),
      [`POST ${ALL}`]: () => jsonResponse(campaignFixture(), { status: 201 }),
    });
    await user.click(await screen.findByRole('button', { name: 'Kampanye baru' }));
    const save = screen.getByRole('button', { name: 'Simpan kampanye' });
    expect(save).toBeDisabled();
    await user.type(screen.getByLabelText('Nama kampanye'), 'Tahun baru di kedai');
    await user.type(screen.getByLabelText('Tujuannya, dalam satu kalimat'), 'Lebih banyak orang datang');
    await user.type(screen.getByLabelText('Mulai'), '2026-12-28');
    await user.type(screen.getByLabelText('Selesai'), '2027-01-10');
    await user.selectOptions(await screen.findByLabelText('Promo yang menyertai (boleh kosong)'), await screen.findByRole('option', { name: '15%, 28 Des 2026 – 10 Jan 2027' }));
    await user.type(screen.getByLabelText('Rencana biaya (Rp, boleh kosong)'), '500.000');
    await user.click(save);
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/marketing/campaigns/${CAMPAIGN_ID}`));
    const [sent] = bodies(api, 'POST', ALL);
    expect(sent).toEqual({
      business_unit_id: BU.kopi.id,
      name: 'Tahun baru di kedai',
      goal: 'Lebih banyak orang datang',
      starts_on: '2026-12-28',
      ends_on: '2027-01-10',
      promo_id: PROMO,
      planned_cost: '500000',
    });
    expect(schemaErrors('CampaignCreate', sent)).toEqual([]);
  });

  it('puts a refusal at its field and sends no amount it cannot read', async () => {
    const user = userEvent.setup();
    const api = open(marketer, <CampaignList />, {
      [`GET ${ALL}`]: () => jsonResponse({ items: [], truncated: false }),
      [`POST ${ALL}`]: () => errorResponse(400, 'VALIDATION_FAILED', [{ field: 'ends_on', code: 'OUT_OF_RANGE' }]),
    });
    await user.click(await screen.findByRole('button', { name: 'Kampanye baru' }));
    await user.type(screen.getByLabelText('Nama kampanye'), 'A');
    await user.type(screen.getByLabelText('Tujuannya, dalam satu kalimat'), 'B');
    await user.type(screen.getByLabelText('Mulai'), '2027-01-10');
    await user.type(screen.getByLabelText('Selesai'), '2027-01-01');
    await user.type(screen.getByLabelText('Rencana biaya (Rp, boleh kosong)'), 'lima ratus');
    await user.click(screen.getByRole('button', { name: 'Simpan kampanye' }));
    expect(screen.getByLabelText('Rencana biaya (Rp, boleh kosong)')).toHaveAttribute('aria-invalid', 'true');
    expect(bodies(api, 'POST', ALL)).toEqual([]);
    await user.clear(screen.getByLabelText('Rencana biaya (Rp, boleh kosong)'));
    await user.click(screen.getByRole('button', { name: 'Simpan kampanye' }));
    await waitFor(() => expect(screen.getByLabelText('Selesai')).toHaveAccessibleDescription(/paling lama satu tahun/));
    expect(bodies(api, 'POST', ALL)[0]).toMatchObject({ planned_cost: null, promo_id: null });
  });
});

describe('one campaign', () => {
  const online = { ...postRow({ state: 'PUBLISHED', title: 'Kopi susu sore' }), numbers: { views: 1200, likes: 90, comments: null, shares: null, clicks: null } };
  const silent = { ...postRow({ id: COST_ID, state: 'PUBLISHED', title: 'Biji baru' }), numbers: null };
  const draft = { ...postRow({ id: PROMO, title: 'Masih draf' }), numbers: null };

  it('says what is not known instead of a zero', async () => {
    openOne(marketer, campaignFixture({ posts: [online, silent, draft], numbers: { views: 1200, likes: 90, comments: null, shares: null, clicks: null, posts_online: 2, posts_with_numbers: 1, posts_counted: { views: 1, likes: 1, comments: 0, shares: 0, clicks: 0 } } }));
    const results = await screen.findByTestId('campaign-numbers');
    // Each sum says of how many posts it is: one whose views nobody wrote down is not one without any.
    expect(results).toHaveTextContent('Dilihat1.200dari 1 kiriman');
    expect(results).toHaveTextContent('Komentarbelum dicatatDibagikan');
    expect(results).toHaveTextContent('1 dari 2 kiriman yang tayang sudah dicatat angkanya.');
    const rows = screen.getAllByTestId('post-row');
    expect(rows[0]).toHaveTextContent('1.200 dilihat, 90 suka; belum dicatat: komentar, dibagikan, klik');
    expect(rows[1]).toHaveTextContent('Angkanya belum dicatat');
    expect(rows[2]).not.toHaveTextContent('dicatat');
    expect(within(rows[0]!).getByRole('link')).toHaveAttribute('href', `/marketing/posts/${POST_ID}`);
    expect(screen.getByRole('link', { name: 'Kiriman baru untuk kampanye ini' })).toHaveAttribute('href', `/marketing/posts/new?campaign=${CAMPAIGN_ID}`);
  });

  it('says when not every post is in the list', async () => {
    openOne(marketer, campaignFixture({ posts: [draft], posts_truncated: true }));
    expect(await screen.findByText('Hanya 500 kiriman pertama yang tampil; jumlahnya tetap menghitung semuanya.')).toBeVisible();
  });

  it('puts the sales beside it without claiming that it brought them', async () => {
    openOne(owner, campaignFixture({ sales: { from: '2026-12-28', to: '2026-12-31', order_count: 12, net: '780000' } }));
    const sales = await screen.findByTestId('campaign-sales');
    expect(sales).toHaveTextContent('Rp 780.000');
    expect(sales).toHaveTextContent('12 pesanan');
    expect(sales).toHaveTextContent('28 Des 2026 – 31 Des 2026');
    expect(sales).toHaveTextContent('bukan bukti bahwa kampanye ini penyebabnya');
  });

  it('shows no sales to who reads no sales report, and says when it has not begun', async () => {
    openOne(marketer, campaignFixture());
    await screen.findByTestId('campaign-numbers');
    expect(screen.queryByText(/Penjualan/)).not.toBeInTheDocument();
  });

  it('says that the sales come once it has begun', async () => {
    openOne(owner, campaignFixture({ phase: 'UPCOMING' }));
    expect(await screen.findByTestId('campaign-sales')).toHaveTextContent('Kampanye ini belum mulai.');
  });

  it('does not hide the sales between midnight and the hour the business day turns', async () => {
    openOne(owner, campaignFixture({ phase: 'RUNNING', sales: null }));
    expect(await screen.findByTestId('campaign-sales')).toHaveTextContent('Hari usaha pertamanya belum mulai');
  });

  it('shows Finance the costs and neither posts nor numbers', async () => {
    const api = openOne(finance, campaignFixture({ posts: null, numbers: null, post_count: null }), { [`GET ${COSTS}`]: () => costs([costFixture()], '150000', '500000') });
    expect(await screen.findByTestId('campaign-cost')).toHaveTextContent('Iklan berbayar');
    expect(screen.queryByTestId('campaign-numbers')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Kiriman baru/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ubah' })).not.toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.startsWith('/api/v1/kopi/channels'))).toBe(false);
  });

  it('asks for no costs for who may not know them', async () => {
    const api = openOne(cashier, campaignFixture({ planned_cost: null, spent: null, waiting: null }));
    await screen.findByTestId('campaign-numbers');
    expect(screen.queryByTestId('campaign-costs')).not.toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname === COSTS)).toBe(false);
  });

  it('records a cost once however often the button is pressed, and says which profit it lowers', async () => {
    const user = userEvent.setup();
    let refuse = true;
    let list: CampaignCost[] = [];
    const api = openOne(marketer, campaignFixture({ spent: '0' }), {
      [`GET ${COSTS}`]: () => costs(list, list.length > 0 ? '150000' : '0', '500000'),
      [`POST ${COSTS}`]: () => {
        if (refuse) return errorResponse(503, 'SERVICE_UNAVAILABLE');
        list = [costFixture({ note: 'Iklan Instagram' })];
        return jsonResponse(list[0], { status: 201 });
      },
    });
    const panel = await screen.findByTestId('campaign-costs');
    expect(panel).toHaveTextContent('mengurangi hasil bulanan di Keuangan, bukan laba kotor di Laporan Kopi');
    expect(await within(panel).findByText(/Belum ada biaya/)).toBeVisible();
    await user.selectOptions(within(panel).getByLabelText('Jenis biaya'), 'Iklan berbayar');
    expect(within(panel).getByLabelText('Tanggal bayar')).toHaveValue('2026-12-31');
    await user.type(within(panel).getByLabelText('Jumlah (Rp)'), '150.000');
    await user.type(within(panel).getByLabelText('Catatan (boleh kosong)'), 'Iklan Instagram');
    await user.click(within(panel).getByRole('button', { name: 'Catat biaya' }));
    expect(await within(panel).findByRole('alert')).toBeVisible();
    refuse = false;
    await user.click(within(panel).getByRole('button', { name: 'Catat biaya' }));
    expect(await within(panel).findByTestId('campaign-cost')).toHaveTextContent('Rp 150.000');
    expect(panel).toHaveTextContent('Sudah keluar Rp 150.000 dari rencana Rp 500.000');
    const sent = bodies(api, 'POST', COSTS);
    expect(sent[1]).toEqual({ kind: 'IKLAN', spent_on: '2026-12-31', amount: '150000', note: 'Iklan Instagram' });
    expect(schemaErrors('CostCreate', sent[1])).toEqual([]);
    const keys = keysOf(api, COSTS);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(within(panel).getByLabelText('Jumlah (Rp)')).toHaveValue('');
  });

  it('says nothing of the last success once the next cost fails, and leads to the field that is wrong', async () => {
    const user = userEvent.setup();
    let answer = () => jsonResponse(costFixture(), { status: 201 });
    openOne(marketer, campaignFixture(), { [`POST ${COSTS}`]: () => answer() });
    const panel = await screen.findByTestId('campaign-costs');
    const record = async () => {
      await user.type(within(panel).getByLabelText('Jumlah (Rp)'), '150.000');
      await user.click(within(panel).getByRole('button', { name: 'Catat biaya' }));
    };
    await record();
    expect(await within(panel).findByText('Iklan berbayar Rp 150.000 dicatat.')).toBeVisible();
    answer = () => errorResponse(503, 'SERVICE_UNAVAILABLE');
    await record();
    expect(await within(panel).findByRole('alert')).toBeVisible();
    expect(within(panel).queryByText(/Rp 150.000 dicatat/)).not.toBeInTheDocument();
    answer = () => errorResponse(400, 'VALIDATION_FAILED', [{ field: 'spent_on', code: 'OUT_OF_RANGE' }]);
    await user.click(within(panel).getByRole('button', { name: 'Catat biaya' }));
    await waitFor(() => expect(within(panel).getByLabelText('Tanggal bayar')).toHaveFocus());
  });

  it('says that a large cost waits for the Owner, and lets its writer withdraw it', async () => {
    const user = userEvent.setup();
    const WITHDRAW = `/api/v1/marketing/costs/${COST_ID}/withdraw`;
    const large = costFixture({ amount: '3000000', status: 'WAITING', approval_required: true, recorded_by: { id: marketer.user.id, display_name: 'Kopi Marketing Demo' } });
    let list: CampaignCost[] = [];
    const api = openOne(marketer, campaignFixture({ spent: '0' }), {
      [`GET ${COSTS}`]: () => costs(list, '0', '500000', list[0]?.status === 'WAITING' ? '3000000' : '0'),
      [`POST ${COSTS}`]: () => {
        list = [large];
        return jsonResponse(large, { status: 201 });
      },
      [`POST ${WITHDRAW}`]: () => {
        list = [{ ...large, status: 'WITHDRAWN' }];
        return jsonResponse(list[0]);
      },
    });
    const panel = await screen.findByTestId('campaign-costs');
    await user.type(within(panel).getByLabelText('Jumlah (Rp)'), '3.000.000');
    await user.click(within(panel).getByRole('button', { name: 'Catat biaya' }));
    expect(await within(panel).findByText('Iklan berbayar Rp 3.000.000 dicatat dan menunggu persetujuan Owner.')).toBeVisible();
    await waitFor(() => expect(panel).toHaveTextContent('Sudah keluar Rp 0 dari rencana Rp 500.000, dan Rp 3.000.000 menunggu persetujuan.'));
    expect(within(panel).getByText('Menunggu persetujuan Owner')).toBeVisible();
    // It does not count yet, so there is nothing to take back.
    expect(within(panel).queryByRole('button', { name: /^Balik biaya/ })).not.toBeInTheDocument();
    await user.click(within(panel).getByRole('button', { name: 'Tarik kembali Iklan berbayar Rp 3.000.000' }));
    expect(await within(panel).findByText('Ditarik kembali')).toBeVisible();
    expect(within(panel).queryByRole('button', { name: /^Tarik kembali/ })).not.toBeInTheDocument();
    expect(api.calls.filter((call) => call.url.pathname === WITHDRAW)).toHaveLength(1);
  });

  it('leaves a cost of somebody else, and one the Owner had to approve, to who may change it', async () => {
    const approved = costFixture({ amount: '3000000', approval_required: true });
    openOne(marketer, campaignFixture(), { [`GET ${COSTS}`]: () => costs([costFixture({ id: PROMO, status: 'WAITING' }), approved], '3000000') });
    const panel = await screen.findByTestId('campaign-costs');
    await waitFor(() => expect(within(panel).getAllByTestId('campaign-cost')).toHaveLength(2));
    expect(within(panel).queryByRole('button', { name: /^(Tarik kembali|Balik biaya)/ })).not.toBeInTheDocument();
  });

  it('takes a cost back with a reason, and keeps it in the list', async () => {
    const user = userEvent.setup();
    let cost = costFixture();
    const REVERSE = `/api/v1/marketing/costs/${COST_ID}/reverse`;
    const api = openOne(marketer, campaignFixture(), {
      [`GET ${COSTS}`]: () => costs([cost], cost.reversal ? '0' : '150000'),
      [`POST ${REVERSE}`]: () => {
        cost = costFixture({ reversal: { by: cost.recorded_by, at: '2026-12-31T05:00:00Z', reason: 'Salah kampanye' } });
        return jsonResponse(cost);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Balik biaya Iklan berbayar Rp 150.000' }));
    const dialog = screen.getByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Balik biaya' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Alasan pembalikan'), 'Salah kampanye');
    await user.click(confirm);
    await waitFor(() => expect(screen.getByTestId('campaign-cost')).toHaveTextContent('Dibalik: Salah kampanye'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Balik biaya/ })).not.toBeInTheDocument();
    const [sent] = bodies(api, 'POST', REVERSE);
    expect(sent).toEqual({ reason: 'Salah kampanye' });
    expect(schemaErrors('CostReverse', sent)).toEqual([]);
    expect(keysOf(api, REVERSE)[0]).toBeTruthy();
  });

  it('changes only what was changed, and keeps a promo that is over', async () => {
    const user = userEvent.setup();
    const old = { id: COST_ID, channel_name: 'GrabFood', promo_percent: 10, starts_on: '2026-12-01', ends_on: '2026-12-20', ended: true };
    let campaign = campaignFixture({ promo: old });
    const api = openOne(marketer, () => campaign, {
      [`PATCH ${ONE}`]: () => {
        campaign = campaignFixture({ promo: old, goal: 'Sore lebih ramai', version: 2 });
        return jsonResponse(campaign);
      },
    });
    expect(await screen.findByText(/GrabFood 10%/)).toHaveTextContent('sudah berakhir');
    await user.click(screen.getByRole('button', { name: 'Ubah' }));
    expect(await screen.findByLabelText('Promo yang menyertai (boleh kosong)')).toHaveValue(COST_ID);
    const goal = screen.getByLabelText('Tujuannya, dalam satu kalimat');
    await user.clear(goal);
    await user.type(goal, 'Sore lebih ramai');
    await user.click(screen.getByRole('button', { name: 'Simpan perubahan' }));
    expect(await screen.findByText('Sore lebih ramai')).toBeVisible();
    expect(screen.getByText('Perubahan tersimpan.')).toBeVisible();
    const [sent] = bodies(api, 'PATCH', ONE);
    expect(sent).toEqual({ expected_version: 1, goal: 'Sore lebih ramai' });
    expect(schemaErrors('CampaignUpdate', sent)).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Ubah' }));
    expect(screen.queryByText('Perubahan tersimpan.')).not.toBeInTheDocument();
  });

  it('marks a promo that is past its last day, and still lets an older campaign take it', async () => {
    const user = userEvent.setup();
    openOne(marketer, campaignFixture(), {
      [`GET /api/v1/kopi/channels/${CHANNEL}/promos`]: () =>
        jsonResponse({ items: [{ id: PROMO, business_unit_id: BU.kopi.id, channel_id: CHANNEL, promo_percent: 15, starts_on: '2026-12-01', ends_on: '2026-12-30', status: 'ACTIVE' }] }),
    });
    await user.click(await screen.findByRole('button', { name: 'Ubah' }));
    expect(await screen.findByRole('option', { name: '15%, 1 Des 2026 – 30 Des 2026, sudah berakhir' })).toBeInTheDocument();
  });

  it('never writes over what somebody else saved while the form was open', async () => {
    const user = userEvent.setup();
    let campaign = campaignFixture();
    const api = openOne(marketer, () => campaign, {
      [`POST ${COSTS}`]: () => jsonResponse(costFixture(), { status: 201 }),
      [`PATCH ${ONE}`]: () => errorResponse(409, 'VERSION_CONFLICT'),
    });
    await user.click(await screen.findByRole('button', { name: 'Ubah' }));
    await user.type(screen.getByLabelText('Nama kampanye'), ' 2');
    campaign = campaignFixture({ goal: 'Tujuan orang lain', version: 2 });
    await user.type(screen.getByLabelText('Jumlah (Rp)'), '1.000');
    await user.click(screen.getByRole('button', { name: 'Catat biaya' })); // the page reads the campaign again
    expect(await screen.findByText('Tujuan orang lain')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Simpan perubahan' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Kampanye ini baru saja diubah orang lain');
    expect(bodies(api, 'PATCH', ONE)).toEqual([{ expected_version: 1, name: 'Tahun baru di kedai 2' }]);
    // What was typed stays; the rest becomes what somebody else saved.
    await user.click(screen.getByRole('button', { name: 'Muat yang terbaru' }));
    await waitFor(() => expect(screen.getByLabelText('Tujuannya, dalam satu kalimat')).toHaveValue('Tujuan orang lain'));
    expect(screen.getByLabelText('Nama kampanye')).toHaveValue('Tahun baru di kedai 2');
    await user.click(screen.getByRole('button', { name: 'Simpan perubahan' }));
    await waitFor(() => expect(bodies(api, 'PATCH', ONE)[1]).toEqual({ expected_version: 2, name: 'Tahun baru di kedai 2' }));
  });

  it('is put away and brought back; while it is away it does not change, but a forgotten cost still fits', async () => {
    const user = userEvent.setup();
    let campaign = campaignFixture();
    const api = openOne(marketer, () => campaign, {
      [`POST ${ONE}/archive`]: () => jsonResponse((campaign = campaignFixture({ archived: true, version: 2 }))),
      [`POST ${ONE}/restore`]: () => jsonResponse((campaign = campaignFixture({ version: 3 }))),
    });
    await user.click(await screen.findByRole('button', { name: 'Arsipkan' }));
    expect(await screen.findByRole('button', { name: 'Pakai lagi' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Ubah' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Kiriman baru/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Catat biaya' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Pakai lagi' }));
    expect(await screen.findByRole('button', { name: 'Ubah' })).toBeVisible();
    expect(bodies(api, 'POST', `${ONE}/archive`)).toEqual([{ expected_version: 1 }]);
    expect(bodies(api, 'POST', `${ONE}/restore`)).toEqual([{ expected_version: 2 }]);
  });

  it('says that somebody else changed it and loads theirs', async () => {
    const user = userEvent.setup();
    let campaign = campaignFixture();
    openOne(marketer, () => campaign, {
      [`POST ${ONE}/archive`]: () => {
        campaign = campaignFixture({ name: 'Nama orang lain', version: 4 });
        return errorResponse(409, 'VERSION_CONFLICT');
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Arsipkan' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Kampanye ini baru saja diubah orang lain');
    await user.click(screen.getByRole('button', { name: 'Muat yang terbaru' }));
    expect(await screen.findByRole('heading', { name: 'Nama orang lain' })).toBeVisible();
  });
});
