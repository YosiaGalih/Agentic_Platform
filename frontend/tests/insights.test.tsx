import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { InsightsView } from '@/components/insights/InsightsView';
import { RecommendationRow } from '@/components/insights/RecommendationList';
import { OfficeDashboard } from '@/components/office/OfficeDashboard';
import { setCsrfToken } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { RULE_INFO } from '@/lib/insightFormat';
import { GROSS_PROFIT_NOTE } from '@/lib/kopiFormat';
import { SessionProvider } from '@/lib/session';
import type { InsightOverview, Me, Recommendation } from '@/lib/types';

import { agentsOverview, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { insightOwner, overviewFixture, recommendationFixture, RECOMMENDATIONS, RULES } from './insightFixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/insights',
  useSearchParams: () => new URLSearchParams(''),
}));

type Routes = Parameters<typeof stubApi>[0];

const INSIGHTS = '/api/v1/insights';
const RLO = String.fromCodePoint(0x202e);

function shell(me: Me, page: React.ReactNode, routes: Routes) {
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

const listOf = (items: Recommendation[], truncated: string[] = []) => () => jsonResponse({ items, truncated_unit_codes: truncated });

function renderInsights(overview: Partial<InsightOverview> = {}, routes: Routes = {}, me: Me = insightOwner) {
  return shell(me, <InsightsView />, {
    [`GET ${INSIGHTS}/overview`]: () => jsonResponse(overviewFixture(overview)),
    [`GET ${INSIGHTS}/recommendations`]: listOf(RECOMMENDATIONS),
    [`GET ${INSIGHTS}/rules`]: () => jsonResponse({ items: RULES }),
    ...routes,
  });
}

const problem = (status: number, code: string, field_errors?: unknown) => () =>
  jsonResponse({ code, message: 'x', request_id: 'r', field_errors }, { status });

/** The browser's clock on 25 December 2026 in Jakarta, so "the month still runs" is decided the same way every day. */
function onChristmas() {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-25T05:00:00Z'));
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  setCsrfToken(null);
  window.localStorage.clear();
});

describe('the month over the units', () => {
  it('names how each column counts and until when its data runs', async () => {
    onChristmas();
    renderInsights();
    const kopi = await screen.findByTestId('column-kopi');
    expect(kopi).toHaveTextContent('Dasar: penjualan');
    expect(kopi).toHaveTextContent('Penjualan bersihRp 9.000.000');
    expect(kopi).toHaveTextContent('HPPRp 3.600.000');
    expect(kopi).toHaveTextContent('Laba kotorRp 4.800.000');
    expect(kopi).toHaveTextContent(GROSS_PROFIT_NOTE);
    expect(kopi).toHaveTextContent('Data s.d. 24 Des 2026');

    const clients = screen.getByTestId('column-clients');
    expect(clients).toHaveTextContent('Dasar: uang masuk');
    expect(clients).toHaveTextContent('Uang diterimaRp 12.000.000');
    expect(clients).toHaveTextContent('RefundRp 500.000');
    expect(clients).toHaveTextContent('BersihRp 11.500.000');
    expect(clients).toHaveTextContent('Data s.d. 25 Des 2026');

    const stock = screen.getByTestId('column-stock');
    expect(stock).toHaveTextContent('Dasar: royalti');
    expect(stock).toHaveTextContent(`Data s.d. impor terakhir, ${formatDateTime('2026-12-05T03:00:00Z')}`);

    const ai = screen.getByTestId('column-ai');
    expect(ai).toHaveTextContent('Dasar: biaya model AI');
    expect(ai).toHaveTextContent('Menjalankan agentUS$1.2345');
    expect(ai).toHaveTextContent('EvaluasiUS$0.50');
    expect(ai).toHaveTextContent('Video otomatisUS$7.25');
    expect(ai).toHaveTextContent('60 %');
    expect(ai).toHaveTextContent('6 dari 10 draf yang dinilai, 30 hari terakhir');
    expect(ai).toHaveTextContent('Data s.d. 25 Des 2026');
  });

  it('compares only the coffee shop in percent, against the same dates', async () => {
    renderInsights();
    const kopi = await screen.findByTestId('column-kopi');
    expect(kopi).toHaveTextContent('+8 % dibanding 1–24 Nov 2026 (Rp 8.333.000)');
    for (const column of ['column-clients', 'column-stock']) {
      expect(screen.getByTestId(column)).not.toHaveTextContent('%');
    }
  });

  it.each([
    [-3, '−3 % dibanding'],
    [0, '0 % dibanding'],
  ])('writes a change of %i with its sign', async (change_percent, expected) => {
    renderInsights({ kopi: { ...overviewFixture().kopi!, change_percent } });
    expect(await screen.findByTestId('column-kopi')).toHaveTextContent(expected);
  });

  it('says why there is no percentage: nothing sold then, or the first day still runs', async () => {
    const kopi = overviewFixture().kopi!;
    renderInsights({ kopi: { ...kopi, change_percent: null, previous: { ...kopi.previous!, net: '0' } } });
    const column = await screen.findByTestId('column-kopi');
    expect(column).toHaveTextContent('Belum ada penjualan pada 1–24 Nov 2026 untuk dibandingkan.');
    expect(column).not.toHaveTextContent('%');
  });

  it('does not compare the first day of a month while it runs', async () => {
    renderInsights({ kopi: { ...overviewFixture().kopi!, to: '2026-12-01', running: true, previous: null, change_percent: null } });
    const column = await screen.findByTestId('column-kopi');
    expect(column).toHaveTextContent('Hari pertama bulan ini masih berjalan, jadi belum dibandingkan.');
    expect(column).not.toHaveTextContent('%');
  });

  it('marks open business days as provisional, and only then', async () => {
    renderInsights();
    const column = await screen.findByTestId('column-kopi');
    expect(column).toHaveTextContent('Sementara');
    expect(column).toHaveTextContent('2 hari belum ditutup');
  });

  it('shows no provisional mark once every day is closed', async () => {
    renderInsights({ kopi: { ...overviewFixture().kopi!, open_days: 0 } });
    const column = await screen.findByTestId('column-kopi');
    expect(column).not.toHaveTextContent('Sementara');
    expect(column).not.toHaveTextContent('belum ditutup');
  });

  it('shows the month before as a whole month and warns that the running month is not', async () => {
    onChristmas();
    renderInsights();
    const clients = await screen.findByTestId('column-clients');
    expect(clients).toHaveTextContent('Nov 2026, sebulan penuh: Rp 20.000.000');
    expect(clients).toHaveTextContent('Des 2026 belum selesai, jadi jangan dibandingkan langsung dengan sebulan penuh.');
    const stock = screen.getByTestId('column-stock');
    expect(stock).toHaveTextContent('Nov 2026, sebulan penuh: USD 49,50');
    expect(stock).toHaveTextContent('Des 2026 belum selesai');
  });

  it('leaves that warning out for a past month, and still dates the receivables today', async () => {
    onChristmas();
    const clients = overviewFixture().clients!;
    renderInsights({ month: '2026-10', clients: { ...clients, to: '2026-10-31', current: { ...clients.current, month: '2026-10' } } });
    const column = await screen.findByTestId('column-clients');
    expect(column).not.toHaveTextContent('belum selesai');
    expect(column).toHaveTextContent('Piutang hari ini');
    expect(column).toHaveTextContent('Rp 4.500.000');
    expect(column).toHaveTextContent('Posisi 25 Des 2026, bukan Okt 2026');
    expect(screen.getByTestId('column-ai')).toHaveTextContent('Data s.d. 31 Okt 2026');
  });

  it('keeps royalties apart per currency, never as one total', async () => {
    renderInsights();
    const rows = within(await screen.findByTestId('column-stock')).getAllByTestId('royalty-row');
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringContaining('EUR 9,00'),
      expect.stringContaining('USD 36,00'),
    ]);
    expect(screen.getByTestId('insight-columns')).not.toHaveTextContent(/total/i);
    expect(screen.getByTestId('insight-columns')).not.toHaveTextContent('45,00');
  });

  it('says what a marketplace left out when a currency has no net amount', async () => {
    const stock = overviewFixture().stock!;
    renderInsights({ stock: { ...stock, current: [{ currency: 'USD', gross: '40.0000', withholding: null, net: null, units: 11 }] } });
    const row = within(await screen.findByTestId('column-stock')).getByTestId('royalty-row');
    expect(row).toHaveTextContent('USD: bersih tidak dilaporkan, kotor USD 40,00');
  });

  it('says there is no data yet instead of showing zeros', async () => {
    onChristmas();
    const { kopi, clients, stock } = overviewFixture();
    const zero = { gross: '0', promo: '0', discount: '0', net: '0', platform_fee: '0', hpp: '0.0000', gross_profit: '0', order_count: 0 };
    const none = { cash_in: '0', withholding: '0', refunds: '0', net: '0' };
    renderInsights({
      kopi: { ...kopi!, summary: zero, open_days: 0, previous: { ...kopi!.previous!, net: '0' }, change_percent: null },
      clients: { ...clients!, current: { month: '2026-12', ...none }, previous: { month: '2026-11', ...none }, receivables: '0' },
      stock: { ...stock!, current: [], previous: [], last_posted_at: null },
      ai: { runs_usd: '0.00000000', evals_usd: '0.00000000', videos_usd: '0.00000000', drafts_days: 30, drafts_rated: 0, drafts_used: 0, drafts_used_percent: null },
    });
    expect(await screen.findByTestId('column-kopi')).toHaveTextContent('Belum ada data penjualan');
    expect(screen.getByTestId('column-kopi')).not.toHaveTextContent('Rp 0');
    expect(screen.getByTestId('column-clients')).toHaveTextContent('Belum ada data uang masuk');
    expect(screen.getByTestId('column-clients')).toHaveTextContent('Piutang hari ini');
    expect(screen.getByTestId('column-stock')).toHaveTextContent('Belum ada data royalti');
    expect(screen.getByTestId('column-stock')).toHaveTextContent('Belum ada laporan royalti yang diposting.');
    expect(screen.getByTestId('column-ai')).toHaveTextContent('Belum ada draf yang dinilai');
  });

  it('keeps a column for a unit that is switched off or has not begun the month', async () => {
    renderInsights({ kopi: null, clients: null, stock: null });
    for (const column of ['column-kopi', 'column-clients', 'column-stock']) {
      expect(await screen.findByTestId(column)).toHaveTextContent('Belum ada data');
    }
  });

  it('links every column to the report it comes from', async () => {
    renderInsights();
    const kopi = await screen.findByTestId('column-kopi');
    expect(within(kopi).getByRole('link', { name: 'Buka laporan Kopi' })).toHaveAttribute('href', '/kopi/reports');
    expect(screen.getByRole('link', { name: 'Buka laporan klien' })).toHaveAttribute('href', '/clients/reports');
    expect(screen.getByRole('link', { name: 'Buka laporan royalti' })).toHaveAttribute('href', '/stock/reports');
    expect(screen.getByRole('link', { name: 'Buka pemakaian AI' })).toHaveAttribute('href', '/agents');
  });

  it('asks for the running month without naming it, and for the month the Owner picks', async () => {
    onChristmas();
    const api = renderInsights();
    const select = await screen.findByLabelText('Bulan');
    const months = () => api.calls.filter((call) => call.url.pathname === `${INSIGHTS}/overview`).map((call) => call.url.searchParams.get('month'));
    await waitFor(() => expect(months()).toEqual([null]));
    expect(within(select).getAllByRole('option').slice(0, 3).map((option) => option.textContent)).toEqual(['Des 2026', 'Nov 2026', 'Okt 2026']);
    await userEvent.selectOptions(select, 'Nov 2026');
    await waitFor(() => expect(months()).toEqual([null, '2026-11']));
  });
});

describe('what needs a person', () => {
  it('lists each recommendation with its level, unit and page, in the order of the API', async () => {
    renderInsights();
    const panel = await screen.findByRole('region', { name: 'Perlu dikerjakan (4)' });
    const rows = within(panel).getAllByTestId('recommendation');
    expect(rows.map((row) => within(row).getByRole('link').textContent)).toEqual(RECOMMENDATIONS.map((item) => item.title));
    expect(rows[0]).toHaveTextContent('PENTING');
    expect(rows[0]).toHaveTextContent('Klien');
    expect(rows[0]).toHaveTextContent('Sisa Rp4.500.000 dari PT Contoh');
    expect(within(rows[0]!).getByRole('link')).toHaveAttribute('href', RECOMMENDATIONS[0]!.link);
    expect(rows[2]).toHaveTextContent('PERIKSA');
    expect(rows[3]).toHaveTextContent('IDE');
  });

  it('shows names people typed as text, with hidden characters revealed', async () => {
    renderInsights(
      {},
      { [`GET ${INSIGHTS}/recommendations`]: listOf([recommendationFixture({ title: '<img src=x onerror=alert(1)> minus', detail: `Susu${RLO}gpj` })]) },
    );
    const row = await screen.findByTestId('recommendation');
    expect(row).toHaveTextContent('<img src=x onerror=alert(1)> minus');
    expect(row.querySelector('img')).toBeNull();
    expect(row).toHaveTextContent('Susu⟦U+202E⟧gpj');
  });

  it('never links outside the application', async () => {
    renderInsights({}, { [`GET ${INSIGHTS}/recommendations`]: listOf([recommendationFixture({ link: '//jahat.example/x' })]) });
    const row = await screen.findByTestId('recommendation');
    expect(within(row).queryByRole('link')).toBeNull();
    expect(row).toHaveTextContent('Tagihan INV/2026/0012 lewat 9 hari');
  });

  it('snoozes one for seven days and takes it off the list', async () => {
    let items = RECOMMENDATIONS;
    const api = renderInsights(
      {},
      {
        [`GET ${INSIGHTS}/recommendations`]: () => jsonResponse({ items, truncated_unit_codes: [] }),
        [`POST ${INSIGHTS}/recommendations/dismiss`]: () => {
          items = RECOMMENDATIONS.slice(1);
          return jsonResponse({ until: '2027-01-01T05:00:00Z' });
        },
      },
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Tunda 7 hari: Tagihan INV/2026/0012 lewat 9 hari' }));
    await screen.findByRole('region', { name: 'Perlu dikerjakan (3)' });
    expect(screen.queryByRole('link', { name: /INV\/2026\/0012/ })).toBeNull();
    const notice = screen.getByText(`“Tagihan INV/2026/0012 lewat 9 hari” ditunda sampai ${formatDateTime('2027-01-01T05:00:00Z')}.`);
    await waitFor(() => expect(notice).toHaveFocus());
    const sent = api.calls.find((call) => call.method === 'POST')!;
    const body: unknown = JSON.parse(String(sent.init!.body));
    expect(body).toEqual({ rule: 'CLIENT_INVOICE_OVERDUE', subject_id: RECOMMENDATIONS[0]!.subject_id, kind: 'SNOOZE' });
    expect(schemaErrors('DismissIn', body)).toEqual([]);
  });

  it('asks for a reason before it dismisses one', async () => {
    const api = renderInsights({}, { [`POST ${INSIGHTS}/recommendations/dismiss`]: () => jsonResponse({ until: '2027-03-25T05:00:00Z' }) });
    await userEvent.click(await screen.findByRole('button', { name: 'Abaikan…: Margin Kopi Susu di GoFood 18%' }));
    const dialog = await screen.findByRole('dialog', { name: 'Abaikan rekomendasi' });
    expect(dialog).toHaveTextContent('Margin Kopi Susu di GoFood 18%');
    expect(dialog).toHaveTextContent('90 hari');
    // A panel blurs what is behind it, and a fixed box inside a blurred one covers the panel, not the screen.
    expect(screen.getByRole('region', { name: /Perlu dikerjakan/ })).not.toContainElement(dialog);
    const confirm = within(dialog).getByRole('button', { name: 'Abaikan 90 hari' });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText('Alasan'), '   ');
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText('Alasan'), 'Harga promo pembukaan');
    await userEvent.click(confirm);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await waitFor(() => expect(screen.getByText(/“Margin Kopi Susu di GoFood 18%” diabaikan sampai/)).toHaveFocus());
    const body: unknown = JSON.parse(String(api.calls.find((call) => call.method === 'POST')!.init!.body));
    expect(body).toEqual({ rule: 'KOPI_THIN_MARGIN', subject_id: RECOMMENDATIONS[2]!.subject_id, kind: 'DISMISS', reason: 'Harga promo pembukaan' });
    expect(schemaErrors('DismissIn', body)).toEqual([]);
  });

  it('keeps the dialog open with the field error of the API', async () => {
    renderInsights(
      {},
      { [`POST ${INSIGHTS}/recommendations/dismiss`]: problem(400, 'VALIDATION_FAILED', [{ field: 'reason', code: 'invisible_characters' }]) },
    );
    await userEvent.click(await screen.findByRole('button', { name: /^Abaikan…: Tagihan/ }));
    await userEvent.type(screen.getByLabelText('Alasan'), 'sudah dibayar');
    await userEvent.click(screen.getByRole('button', { name: 'Abaikan 90 hari' }));
    expect(await screen.findByText('Mengandung karakter tak terlihat yang tidak diizinkan.')).toBeInTheDocument();
    expect(screen.getByLabelText('Alasan')).toHaveValue('sudah dibayar');
  });

  it('reloads when somebody else already dealt with it', async () => {
    let asked = 0;
    renderInsights(
      {},
      {
        [`GET ${INSIGHTS}/recommendations`]: () => {
          asked += 1;
          return jsonResponse({ items: asked === 1 ? RECOMMENDATIONS : RECOMMENDATIONS.slice(1), truncated_unit_codes: [] });
        },
        [`POST ${INSIGHTS}/recommendations/dismiss`]: problem(404, 'NOT_FOUND'),
      },
    );
    await userEvent.click(await screen.findByRole('button', { name: /^Tunda 7 hari: Tagihan/ }));
    expect(await screen.findByText(/sudah tidak ada di daftar/)).toBeInTheDocument();
    expect(await screen.findByRole('region', { name: 'Perlu dikerjakan (3)' })).toBeInTheDocument();
  });

  it('shows the ten most urgent first and the rest on request', async () => {
    const many = Array.from({ length: 12 }, (_, index) => recommendationFixture({ subject_id: `subjek-${index}`, title: `Tagihan ${index}` }));
    renderInsights({}, { [`GET ${INSIGHTS}/recommendations`]: listOf(many, ['CLIENT_SERVICES']) });
    expect(await screen.findAllByTestId('recommendation')).toHaveLength(10);
    expect(screen.getByText('Unit Klien punya lebih dari 50 hal; yang ditampilkan 50, yang paling mendesak dari setiap jenis.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Tampilkan 2 lainnya' }));
    expect(screen.getAllByTestId('recommendation')).toHaveLength(12);
  });

  it('says so when nothing needs a person', async () => {
    renderInsights({}, { [`GET ${INSIGHTS}/recommendations`]: listOf([]) });
    expect(await screen.findByText('Tidak ada yang perlu dikerjakan saat ini.')).toBeInTheDocument();
  });

  it('shows one part when the other cannot be loaded', async () => {
    renderInsights({}, { [`GET ${INSIGHTS}/recommendations`]: problem(503, 'SERVICE_UNAVAILABLE') });
    expect(await screen.findByTestId('column-kopi')).toBeInTheDocument();
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });
});

describe('the rules behind it', () => {
  async function openRules(routes: Routes = {}) {
    const api = renderInsights({}, routes);
    await userEvent.click(await screen.findByRole('button', { name: 'Atur aturan' }));
    await screen.findAllByTestId('rule');
    return api;
  }
  const rule = (key: string) => screen.getAllByTestId('rule').find((entry) => entry.dataset.rule === key)!;

  it('knows every rule of the API by name', () => {
    // backend/app/domains/insights/catalog.py; a key missing here would show as it is.
    expect(Object.keys(RULE_INFO)).toEqual([
      'KOPI_STOCK_LOW',
      'KOPI_STOCK_NEGATIVE',
      'KOPI_THIN_MARGIN',
      'KOPI_DAY_NOT_CLOSED',
      'KOPI_CASH_SHORT',
      'KOPI_PAYOUT_LATE',
      'MARKETING_POST_MISSED',
      'MARKETING_WEEK_EMPTY',
      'CLIENT_INVOICE_OVERDUE',
      'CLIENT_QUOTE_EXPIRING',
      'CLIENT_MILESTONE_OVERDUE',
      'CLIENT_SLIP_MISSING',
      'CLIENT_PAYMENT_UNVERIFIED',
      'STOCK_READY_NOT_SUBMITTED',
      'STOCK_REVIEW_STALE',
      'STOCK_REJECTED_OPEN',
      'STOCK_BEST_SELLER',
      'FINANCE_BILL_DUE',
      'FINANCE_COST_WAITING',
      'FINANCE_NO_COSTS',
      'FINANCE_LOSS',
      'PRIVACY_REQUEST_DUE',
    ]);
  });

  it('says "Bersama" about what belongs to the whole company', () => {
    const bill = recommendationFixture({ rule: 'FINANCE_BILL_DUE', business_unit_id: null, business_unit_code: 'COMPANY', link: '/finance/expenses/99999999-9999-4999-8999-999999999991' });
    expect(schemaErrors('RecommendationOut', bill)).toEqual([]);
    render(<RecommendationRow item={bill} />);
    expect(screen.getByTestId('recommendation')).toHaveTextContent('Bersama');
    expect(screen.getByRole('link')).toHaveAttribute('href', bill.link);
  });

  it('loads them only when asked, with their bounds and defaults', async () => {
    const api = renderInsights();
    await screen.findByTestId('column-kopi');
    expect(api.calls.some((call) => call.url.pathname === `${INSIGHTS}/rules`)).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: 'Atur aturan' }));
    await screen.findAllByTestId('rule');
    expect(within(rule('KOPI_STOCK_LOW')).getByRole('checkbox')).toBeChecked();
    expect(within(rule('KOPI_STOCK_LOW')).getByRole('textbox')).toHaveValue('7');
    expect(rule('KOPI_STOCK_LOW')).toHaveTextContent('1–30, bawaan 7');
    expect(within(rule('KOPI_STOCK_NEGATIVE')).queryByRole('textbox')).toBeNull();
    expect(within(rule('STOCK_BEST_SELLER')).getByRole('checkbox')).not.toBeChecked();
  });

  it('saves a switch and a threshold with the version it read, and refreshes the list', async () => {
    const api = await openRules({
      [`PUT ${INSIGHTS}/rules`]: () => jsonResponse({ ...RULES[2], enabled: true, threshold: 9, version: 5 }),
    });
    const lists = () => api.calls.filter((call) => call.url.pathname === `${INSIGHTS}/recommendations`).length;
    const before = lists();
    const entry = rule('STOCK_BEST_SELLER');
    await userEvent.click(within(entry).getByRole('checkbox'));
    await userEvent.clear(within(entry).getByRole('textbox'));
    await userEvent.type(within(entry).getByRole('textbox'), '9');
    await userEvent.click(within(entry).getByRole('button', { name: /^Simpan/ }));
    expect(await within(entry).findByText('Tersimpan.')).toBeInTheDocument();
    const body: unknown = JSON.parse(String(api.calls.find((call) => call.method === 'PUT')!.init!.body));
    expect(body).toEqual({ rule: 'STOCK_BEST_SELLER', enabled: true, threshold: 9, version: 4 });
    expect(schemaErrors('RuleIn', body)).toEqual([]);
    expect(within(entry).getByRole('textbox')).toHaveValue('9');
    await waitFor(() => expect(lists()).toBe(before + 1));
  });

  it('refuses a threshold outside the bounds before it asks the API', async () => {
    const api = await openRules();
    const entry = rule('KOPI_STOCK_LOW');
    await userEvent.clear(within(entry).getByRole('textbox'));
    await userEvent.type(within(entry).getByRole('textbox'), '31');
    await userEvent.click(within(entry).getByRole('button', { name: /^Simpan/ }));
    expect(within(entry).getByText('Isi bilangan bulat dari 1 sampai 30.')).toBeInTheDocument();
    expect(api.calls.some((call) => call.method === 'PUT')).toBe(false);
  });

  it('loads the newer value when another Owner saved first', async () => {
    let saved = RULES;
    await openRules({
      [`GET ${INSIGHTS}/rules`]: () => jsonResponse({ items: saved }),
      [`PUT ${INSIGHTS}/rules`]: () => {
        saved = RULES.map((item) => (item.rule === 'KOPI_STOCK_LOW' ? { ...item, threshold: 14, version: 1 } : item));
        return jsonResponse({ code: 'VERSION_CONFLICT', message: 'x', request_id: 'r' }, { status: 409 });
      },
    });
    const entry = rule('KOPI_STOCK_LOW');
    await userEvent.clear(within(entry).getByRole('textbox'));
    await userEvent.type(within(entry).getByRole('textbox'), '10');
    await userEvent.click(within(entry).getByRole('button', { name: /^Simpan/ }));
    expect(await within(entry).findByText(/baru saja diubah orang lain/)).toBeInTheDocument();
    await waitFor(() => expect(within(entry).getByRole('textbox')).toHaveValue('14'));
  });
});

describe('who sees it', () => {
  it('refuses everyone but the Owner without asking the API', async () => {
    const api = renderInsights({}, {}, makeMe({ global_permissions: ['agent_evals.read'] }));
    expect(await screen.findByText('Akses ditolak')).toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.startsWith(INSIGHTS))).toBe(false);
  });

  it('puts the three most urgent on the start page of the Owner', async () => {
    shell(insightOwner, <OfficeDashboard />, {
      [`GET ${INSIGHTS}/recommendations`]: listOf(RECOMMENDATIONS),
      'GET /api/v1/office/overview': () =>
        jsonResponse({ generated_at: '2026-01-01T00:00:00Z', business_units: [], totals: { task_counts: {}, open_task_count: 0 }, agents: agentsOverview() }),
      'GET /api/v1/office/activity': () => jsonResponse({ items: [], next_cursor: null }),
      'GET /api/v1/tasks': () => jsonResponse({ items: [], next_cursor: null }),
    });
    const panel = await screen.findByRole('region', { name: 'Perlu dikerjakan (4)' });
    expect(within(panel).getAllByTestId('recommendation')).toHaveLength(3);
    expect(within(panel).getByRole('link', { name: 'Lihat semua' })).toHaveAttribute('href', '/insights');
    expect(within(panel).queryByRole('button')).toBeNull();
  });
});
