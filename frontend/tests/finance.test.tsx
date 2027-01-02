import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { CashFlow } from '@/components/finance/CashFlow';
import { FinanceHome } from '@/components/finance/FinanceHome';
import { Receivables } from '@/components/finance/Receivables';
import { setCsrfToken } from '@/lib/api';
import { daysOf, formatExactRupiah, sameDayIn, sourceHref, sourceWords } from '@/lib/financeFormat';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import { auditorMe, cashFlowFixture, FINANCE_PERMISSIONS, financeMe, kopiStatement, MONTHS, monthFixture, ORDER_ID, ownerMe, receivablesFixture, sourcesFixture, statementFixture } from './financeFixtures';
import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { schemaErrors } from './openapiSchema';

const search = vi.hoisted(() => ({ value: '' }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => '/finance', useSearchParams: () => new URLSearchParams(search.value) }));

const NOW = new Date('2026-12-31T05:00:00Z'); // noon in WIB
const STATEMENT = '/api/v1/finance/statement';
const MONTHS_PATH = '/api/v1/finance/months';
const SOURCES = '/api/v1/finance/sources';
const FLOW = '/api/v1/finance/cash-flow';
const OWED = '/api/v1/finance/receivables';

const [owner, finance, auditor] = [ownerMe, financeMe, auditorMe];
const cashier = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.orders.read'])] });

type Routes = Parameters<typeof stubApi>[0];
const refusal = (status: number, code: string) => jsonResponse({ code, message: 'x', request_id: 'r1', field_errors: [] }, { status });

function open(me: Me, view: React.ReactNode, routes: Routes = {}, address = '') {
  search.value = address;
  window.history.replaceState(null, '', `/finance${address === '' ? '' : `?${address}`}`);
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${MONTHS_PATH}`]: () => jsonResponse({ items: MONTHS }),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}
const asked = (api: ReturnType<typeof stubApi>, path: string) => api.calls.filter((call) => call.url.pathname === path).map((call) => Object.fromEntries(call.url.searchParams));

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ['Date'] });
  setCsrfToken('csrf-test-token');
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the data these pages are built on', () => {
  it('is what the API declares', () => {
    expect(schemaErrors('StatementOut', statementFixture())).toEqual([]);
    expect(schemaErrors('MoneyFlowOut', cashFlowFixture())).toEqual([]);
    expect(schemaErrors('SourcesOut', sourcesFixture())).toEqual([]);
    expect(schemaErrors('ReceivablesPageOut', receivablesFixture())).toEqual([]);
    for (const month of MONTHS) {
      expect(schemaErrors('MonthOut', month)).toEqual([]);
    }
  });
});

describe('words and days', () => {
  it('keeps a day in a shorter month and knows its last one', () => {
    expect(sameDayIn('2027-02', '2027-01-31')).toBe('2027-02-28');
    expect(sameDayIn('2028-02', '2027-01-31')).toBe('2028-02-29');
    expect(sameDayIn('2027-01', '2026-12-05')).toBe('2027-01-05');
    expect(daysOf('2027-02')).toEqual({ from: '2027-02-01', to: '2027-02-28' });
    expect(daysOf('2026-12')).toEqual({ from: '2026-12-01', to: '2026-12-31' });
  });

  it('writes stock values with the fractions they have', () => {
    expect(formatExactRupiah('-8600.5')).toBe('-Rp 8.600,5');
    expect(formatExactRupiah('45000')).toBe('Rp 45.000');
    expect(formatExactRupiah('45000.0000')).toBe('Rp 45.000');
    expect(formatExactRupiah('-0.6')).toBe('-Rp 0,6');
  });

  it('names the codes of a record in words, and leaves names as they were written', () => {
    expect(sourceWords({ type: 'EXPENSE', label: 'SEWA', detail: 'TRANSFER' })).toEqual({ name: 'Sewa', detail: 'TRANSFER' }); // a payee may be called anything
    expect(sourceWords({ type: 'KOPI_RECEIPT', label: 'Toko Sumber', detail: 'DIBATALKAN' })).toEqual({ name: 'Toko Sumber', detail: 'Dibatalkan' });
    expect(sourceWords({ type: 'KOPI_RECEIPT', label: 'Toko Sumber', detail: 'KAS_LACI' }).detail).toBe('Kas laci');
    expect(sourceWords({ type: 'KOPI_ORDER', label: 'KBT-0001', detail: 'TUNAI' }).detail).toBe('Tunai');
    expect(sourceWords({ type: 'KOPI_ORDER', label: 'KBT-0001', detail: null }).detail).toBeNull();
  });

  it('leads only through doors this person has', () => {
    const order = { type: 'KOPI_ORDER', id: ORDER_ID };
    expect(sourceHref(finance, order)).toBe(`/kopi/orders/${ORDER_ID}`);
    expect(sourceHref(auditor, order)).toBeNull();
    expect(sourceHref(finance, { type: 'SOMETHING_NEW', id: ORDER_ID })).toBeNull();
    expect(sourceHref(finance, { type: 'constructor', id: ORDER_ID })).toBeNull();
  });
});

describe('Keuangan', () => {
  const RUNNING = { [`GET ${STATEMENT}`]: () => jsonResponse(statementFixture()) };

  it('shows each unit beside the month before, what is missing and what waits, and no total over the units', async () => {
    const api = open(finance, <FinanceHome />, RUNNING, 'month=2026-11');
    const [kopi, stock] = await screen.findAllByTestId('finance-unit');
    expect(asked(api, STATEMENT)).toEqual([{ month: '2026-11' }]);
    expect(within(kopi!).getAllByTestId('finance-line')[0]).toHaveTextContent('PenjualanDasar Penjualan.Rp 9.000.000Rp 8.000.000');
    expect(within(kopi!).getByTestId('finance-total')).toHaveTextContent('Rp 7.500.000');
    expect(within(kopi!).queryByTestId('finance-no-costs')).not.toBeInTheDocument();
    expect(within(kopi!).getByRole('link', { name: 'Lihat semua biayanya' })).toHaveAttribute('href', `/finance/expenses?month=2026-11&unit=${BU.kopi.id}`);
    // Without a cost the result looks better than it is, and the page says so.
    expect(within(stock!).getByTestId('finance-no-costs')).toHaveTextContent('Biaya belum dicatat.');
    expect(within(stock!).getByRole('link', { name: 'Catat biaya' })).toHaveAttribute('href', `/finance/expenses/new?unit=${BU.stock.id}`);
    expect(within(stock!).getByTestId('finance-waiting')).toHaveTextContent('1 biaya, Rp 3.000.000, menunggu persetujuan dan belum dihitung.');
    expect(within(stock!).getByTestId('finance-currencies')).toHaveTextContent('USD 12,34');
    // What nobody knows the net of is never shown as zero.
    expect(within(stock!).getByTestId('finance-without-net')).toHaveTextContent('Belum dihitung: 2 baris royalti hanya punya nilai kotor, Rp 90.000.');
    expect(within(kopi!).queryByTestId('finance-without-net')).not.toBeInTheDocument();
    // The month beside it is not to be compared with either.
    expect(within(kopi!).getByTestId('finance-no-costs-before')).toHaveTextContent('Biaya Okt 2026 belum dicatat, jadi jangan dibandingkan langsung.');
    expect(within(stock!).queryByTestId('finance-no-costs-before')).not.toBeInTheDocument();
    expect(within(stock!).getByTestId('finance-total')).toHaveTextContent('-Rp 250.000');
    expect(screen.getByText(/Hasil ketiga unit tidak dijumlahkan/)).toBeVisible();
    expect(screen.getByTestId('finance-company')).toHaveTextContent('-Rp 400.000');
  });

  it('opens the records behind a figure, each a way to its own page', async () => {
    const user = userEvent.setup();
    const api = open(finance, <FinanceHome />, { ...RUNNING, [`GET ${SOURCES}`]: () => jsonResponse(sourcesFixture()) }, 'month=2026-11');
    await user.click(await screen.findByRole('button', { name: 'Lihat asal angka Penjualan, Rp 9.000.000' }));
    const dialog = await screen.findByTestId('finance-sources');
    const [order, item] = await within(dialog).findAllByTestId('finance-source');
    expect(within(order!).getByRole('link', { name: 'KBT-0001' })).toHaveAttribute('href', `/kopi/orders/${ORDER_ID}`);
    expect(item).toHaveTextContent('-Rp 8.600,5');
    expect(asked(api, SOURCES)).toEqual([{ line: 'KOPI_SALES', month: '2026-11', business_unit_id: BU.kopi.id }]);
    await user.click(within(dialog).getByRole('button', { name: 'Tutup' }));
    await user.click(screen.getByRole('button', { name: 'Lihat asal angka Biaya bersama, -Rp 400.000' }));
    await screen.findByTestId('finance-sources');
    expect(asked(api, SOURCES)[1]).toEqual({ line: 'COSTS', month: '2026-11', company: 'true' });
  });

  it('keeps a figure closed for who may not see its records', async () => {
    const lines = kopiStatement().lines.map((line) => ({ ...line, sources: false }));
    open(auditor, <FinanceHome />, { [`GET ${STATEMENT}`]: () => jsonResponse(statementFixture({ units: [kopiStatement({ lines, costs_recorded: false })], company: null, every_unit: false })) }, 'month=2026-11');
    await screen.findByTestId('finance-unit');
    expect(screen.queryByRole('button', { name: /Lihat asal angka/ })).not.toBeInTheDocument();
    // They cannot record one, so they are not sent to a closed page.
    expect(screen.getByTestId('finance-no-costs')).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Catat biaya' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('finance-company')).not.toBeInTheDocument();
    expect(screen.queryByText(/tidak dijumlahkan/)).not.toBeInTheDocument();
  });

  it('starts at the running month, says it is not over, and remembers the month chosen', async () => {
    const user = userEvent.setup();
    const api = open(owner, <FinanceHome />, { [`GET ${STATEMENT}`]: ({ url }) => jsonResponse(statementFixture({ month: url.searchParams.get('month') ?? '', running: url.searchParams.get('month') === '2026-12' })) });
    expect(await screen.findByText(/Des 2026 belum selesai/)).toBeVisible();
    expect(screen.getByTestId('finance-lock-state')).toHaveTextContent('masih berjalan');
    expect(screen.queryByRole('button', { name: /^Kunci/ })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Bulan'), 'Okt 2026 (terkunci)');
    await waitFor(() => expect(asked(api, STATEMENT)).toEqual([{ month: '2026-12' }, { month: '2026-10' }]));
    expect(window.location.search).toBe('?month=2026-10');
    expect(screen.getByTestId('finance-lock-state')).toHaveTextContent('Okt 2026 sudah dikunci oleh Owner Demo');
    expect(screen.queryByRole('button', { name: /^Kunci/ })).not.toBeInTheDocument();
  });

  it('locks a month once it is over, and the dialog survives a new sign-in', async () => {
    const user = userEvent.setup();
    let locked = false;
    const LOCK = `${MONTHS_PATH}/2026-11/lock`;
    const november = () => (locked ? monthFixture('2026-11', { locked_by: { id: owner.user.id, display_name: 'Owner Demo' }, locked_at: '2026-12-31T05:00:00Z' }) : monthFixture('2026-11'));
    const api = open(
      owner,
      <FinanceHome />,
      {
        ...RUNNING,
        [`GET ${MONTHS_PATH}`]: () => jsonResponse({ items: [monthFixture('2026-12'), november()] }),
        [`POST ${LOCK}`]: () => {
          locked = true;
          return jsonResponse(november());
        },
      },
      'month=2026-11',
    );
    await user.click(await screen.findByRole('button', { name: 'Kunci Nov 2026…' }));
    expect(window.location.search).toBe('?month=2026-11&do=lock');
    const dialog = screen.getByRole('dialog', { name: 'Kunci Nov 2026?' });
    expect(dialog).toHaveTextContent('tidak bisa dibuka kembali');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    await user.click(within(dialog).getByRole('button', { name: 'Kunci Nov 2026' }));
    await waitFor(() => expect(screen.getByTestId('finance-lock-state')).toHaveTextContent('sudah dikunci'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(window.location.search).toBe('?month=2026-11');
    expect(api.calls.filter((call) => call.url.pathname === LOCK)).toHaveLength(1);
  });

  it('opens the lock dialog from the address, and says why the month cannot be locked', async () => {
    const user = userEvent.setup();
    open(owner, <FinanceHome />, { ...RUNNING, [`POST ${MONTHS_PATH}/2026-11/lock`]: () => refusal(409, 'MONTH_WAITS') }, 'month=2026-11&do=lock');
    const dialog = await screen.findByRole('dialog', { name: 'Kunci Nov 2026?' });
    await user.click(within(dialog).getByRole('button', { name: 'Kunci Nov 2026' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('menunggu persetujuan');
  });

  it('never offers the lock to Finance, not even from the address', async () => {
    open(finance, <FinanceHome />, RUNNING, 'month=2026-11&do=lock');
    const state = await screen.findByTestId('finance-lock-state');
    expect(state).toHaveTextContent('masih menerima biaya');
    // Only the costs are locked: a royalty statement or a client's payment can still change the month.
    expect(state).toHaveTextContent('Yang dikunci hanya biayanya; royalti dan pembayaran klien masih bisa mengubah hasil bulan itu.');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Kunci/ })).not.toBeInTheDocument();
  });

  it('is closed to who reads no finance, and asks for nothing', async () => {
    const api = open(cashier, <FinanceHome />);
    expect(await screen.findByText(/Keuangan terbuka bagi/)).toBeVisible();
    expect(api.calls.some((call) => call.url.pathname.startsWith('/api/v1/finance'))).toBe(false);
  });
});

describe('Arus kas', () => {
  it('adds the money of all units and says what is left out', async () => {
    open(finance, <CashFlow />, { [`GET ${FLOW}`]: () => jsonResponse(cashFlowFixture()) });
    expect(await screen.findByTestId('cash-flow-total')).toHaveTextContent('Selisih-Rp 1.400.000');
    expect(screen.getByRole('heading', { name: 'Semua unit bersama' })).toBeVisible();
    expect(screen.getByTestId('cash-flow-company')).toHaveTextContent('-Rp 400.000');
    expect(screen.getByTestId('finance-currencies')).toHaveTextContent('Royalti menurut laporan bulan ini: Rp 250.000, USD 12,34.');
    expect(screen.getByTestId('finance-without-net')).toHaveTextContent('Belum dihitung: 1 baris royalti hanya punya nilai kotor, USD 20,00.');
    // Money that left and is no cost, or not yet, is named where it left.
    const kopi = screen.getByTestId('cash-flow-unit');
    expect(within(kopi).getByTestId('cash-flow-waiting')).toHaveTextContent('1 biaya, Rp 3.000.000, sudah dibayar tetapi menunggu persetujuan, jadi belum dihitung.');
    expect(within(kopi).getByRole('link', { name: 'Lihat yang menunggu' })).toHaveAttribute('href', `/finance/expenses?unit=${BU.kopi.id}&view=WAITING`);
    expect(within(kopi).getByTestId('cash-flow-declined')).toHaveTextContent('2 biaya, Rp 250.000, sudah dibayar tetapi ditolak, jadi tidak dihitung.');
    expect(within(screen.getByTestId('cash-flow-company')).getByTestId('cash-flow-waiting')).toHaveTextContent('Rp 7.000.000');
    expect(within(screen.getByTestId('cash-flow-company')).queryByTestId('cash-flow-declined')).not.toBeInTheDocument();
    expect(screen.getByTestId('cash-flow-unit')).toHaveTextContent('Biaya yang dibayar');
  });

  it('does not call the units of a one-unit reader all units', async () => {
    open(makeMe({ global_permissions: [], business_units: [unit(BU.kopi, FINANCE_PERMISSIONS)] }), <CashFlow />, { [`GET ${FLOW}`]: () => jsonResponse(cashFlowFixture({ company: null, every_unit: false, royalties_left_out: [], royalties_without_net: [] })) });
    expect(await screen.findByRole('heading', { name: 'Unit yang bisa Anda lihat' })).toBeVisible();
    expect(screen.queryByTestId('cash-flow-company')).not.toBeInTheDocument();
    expect(screen.queryByText(/Belum termasuk/)).not.toBeInTheDocument();
  });
});

describe('Piutang', () => {
  it('names who owes what, with the way to the order', async () => {
    open(finance, <Receivables />, { [`GET ${OWED}`]: () => jsonResponse(receivablesFixture()) });
    expect(await screen.findByTestId('receivables-amount')).toHaveTextContent('Rp 5.045.000');
    expect(screen.getByTestId('receivables-clients')).toHaveTextContent('INV-2026-0001 · jatuh tempo 20 Des 2026, lewat 11 hari');
    const kopi = screen.getByTestId('receivables-kopi');
    expect(within(kopi).getByRole('link', { name: 'KBT-0002' })).toHaveAttribute('href', `/kopi/orders/${ORDER_ID}`);
    expect(kopi).toHaveTextContent('Rp 45.000dari Rp 60.000');
  });

  it('gives the Auditor the amounts without the names', async () => {
    const owed = receivablesFixture();
    open(auditor, <Receivables />, { [`GET ${OWED}`]: () => jsonResponse({ ...owed, clients: { ...owed.clients, rows: null }, kopi: { ...owed.kopi, rows: null } }) });
    expect(await screen.findByTestId('receivables-kopi')).toHaveTextContent('1 pesanan belum lunas, sisanya Rp 45.000.');
    expect(screen.getAllByText(/hanya untuk yang boleh membukanya/)).toHaveLength(2);
    expect(screen.queryByTestId('receivable')).not.toBeInTheDocument();
  });

  it('says so when a file cannot be made', async () => {
    const user = userEvent.setup();
    open(finance, <Receivables />, { [`GET ${OWED}`]: () => jsonResponse(receivablesFixture()), [`GET ${OWED}.csv`]: () => refusal(503, 'SERVICE_UNAVAILABLE') });
    await user.click(await screen.findByRole('button', { name: 'Unduh CSV' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Layanan sedang tidak tersedia');
  });
});
