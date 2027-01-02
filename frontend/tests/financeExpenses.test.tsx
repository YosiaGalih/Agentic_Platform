import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ExpenseList } from '@/components/finance/ExpenseList';
import { ExpenseView } from '@/components/finance/ExpenseView';
import { NewExpense } from '@/components/finance/NewExpense';
import { setCsrfToken } from '@/lib/api';
import { expenseState } from '@/lib/financeFormat';
import { SessionProvider } from '@/lib/session';
import type { Expense, Me } from '@/lib/types';

import { auditorMe, EXPENSE_ID, expenseFixture, FINANCE, FINANCE_PERMISSIONS, financeMe, MONTHS, OWNER, ownerMe, PROOF_ID } from './financeFixtures';
import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { schemaErrors } from './openapiSchema';

const nav = vi.hoisted(() => ({ search: '', push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: nav.push }), usePathname: () => '/finance/expenses', useSearchParams: () => new URLSearchParams(nav.search) }));

const NOW = new Date('2026-12-31T05:00:00Z'); // noon in WIB
const TODAY = '2026-12-31';
const ALL = '/api/v1/finance/expenses';
const ONE = `${ALL}/${EXPENSE_ID}`;
const PROOFS = '/api/v1/finance/expense-proofs';

type Routes = Parameters<typeof stubApi>[0];
const refusal = (status: number, code: string, fields: { field: string; code: string }[] = []) =>
  jsonResponse({ code, message: 'x', request_id: 'r1', field_errors: fields.map((one) => ({ ...one, message: 'x' })) }, { status });
const list = (items: Expense[], booked = '0', waiting = '0') => jsonResponse({ items, truncated: false, booked, waiting });

function open(me: Me, view: React.ReactNode, routes: Routes = {}, address = '') {
  nav.search = address;
  window.history.replaceState(null, '', `/finance/expenses${address === '' ? '' : `?${address}`}`);
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/finance/months': () => jsonResponse({ items: MONTHS }),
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
const asked = (api: Api, path: string) => api.calls.filter((call) => call.method === 'GET' && call.url.pathname === path).map((call) => Object.fromEntries(call.url.searchParams));
const sent = (api: Api, path: string) => api.calls.filter((call) => call.method === 'POST' && call.url.pathname === path).map((call) => (call.init?.body ? (JSON.parse(String(call.init.body)) as Record<string, unknown>) : undefined));
const keys = (api: Api, path: string) => api.calls.filter((call) => call.method === 'POST' && call.url.pathname === path).map((call) => new Headers(call.init?.headers).get('Idempotency-Key'));
const openOne = (me: Me, expense: Expense, routes: Routes = {}, address = '') => open(me, <ExpenseView id={EXPENSE_ID} />, { [`GET ${ONE}`]: () => jsonResponse(expense), ...routes }, address);

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ['Date'] });
  setCsrfToken('csrf-test-token');
  nav.push.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('builds on data the API declares', () => {
  expect(schemaErrors('ExpenseOut', expenseFixture())).toEqual([]);
});

describe('where a cost stands', () => {
  it.each([
    [{}, 'Sudah dibayar'],
    [{ paid_on: null, payment_method: null, due_on: TODAY }, 'Belum dibayar'],
    [{ paid_on: null, payment_method: null, due_on: '2026-12-30' }, 'Lewat jatuh tempo'],
    [{ status: 'WAITING' }, 'Menunggu persetujuan'],
    [{ status: 'DECLINED' }, 'Ditolak'],
    [{ status: 'WITHDRAWN' }, 'Ditarik kembali'],
    [{ reversal: { by: FINANCE, at: '2026-12-03T04:00:00Z', reason: 'Dobel', spent_on: '2026-12-01', paid_on: '2026-12-02' } }, 'Dibalik'],
  ] satisfies [Partial<Expense>, string][])('%j is "%s"', (overrides, label) => {
    expect(expenseState(expenseFixture(overrides), TODAY).label).toBe(label);
  });
});

describe('Biaya & tagihan', () => {
  it('starts with the costs of this month, and keeps every choice in the address', async () => {
    const user = userEvent.setup();
    const bill = expenseFixture({ id: PROOF_ID, business_unit_id: null, kind: 'LANGGANAN', payee: 'Adobe', paid_on: null, payment_method: null, due_on: '2026-12-20' });
    const api = open(financeMe, <ExpenseList />, { [`GET ${ALL}`]: () => list([expenseFixture(), bill], '3000000', '2500000') });
    const [rent, adobe] = await screen.findAllByTestId('expense-row');
    expect(asked(api, ALL)).toEqual([{ view: 'ALL', from: '2026-12-01', to: '2026-12-31' }]);
    expect(within(rent!).getByRole('link')).toHaveAttribute('href', `/finance/expenses/${EXPENSE_ID}`);
    expect(rent).toHaveTextContent('Sewa · Ibu Sri');
    expect(rent).toHaveTextContent('KOPI BUKA TUTUP · 1 Des 2026 · dibayar 2 Des 2026, Transfer');
    expect(adobe).toHaveTextContent('Bersama');
    expect(adobe).toHaveTextContent('Lewat jatuh tempo');
    expect(screen.getByTestId('expense-sums')).toHaveTextContent('Terhitung Rp 3.000.000, menunggu persetujuan Rp 2.500.000.');
    await user.selectOptions(screen.getByLabelText('Unit'), 'Bersama (semua unit)');
    await user.selectOptions(screen.getByLabelText('Jenis'), 'Langganan');
    // What is unpaid is asked about over all months.
    await user.selectOptions(screen.getByLabelText('Tampilkan'), 'Tagihan belum dibayar');
    await waitFor(() => expect(asked(api, ALL).at(-1)).toEqual({ view: 'BILLS', kind: 'LANGGANAN', company: 'true' }));
    expect(screen.getByLabelText('Bulan biaya')).toHaveValue('all');
    expect(window.location.search).toBe('?unit=company&kind=LANGGANAN&view=BILLS');
    expect(screen.getByRole('link', { name: 'Catat biaya' })).toHaveAttribute('href', '/finance/expenses/new?unit=company');
  });

  it('reads the choice from the address, as the recommendations of the Owner link it', async () => {
    const api = open(financeMe, <ExpenseList />, { [`GET ${ALL}`]: () => list([]) }, `month=2026-11&unit=${BU.stock.id}`);
    expect(await screen.findByText('Belum ada biaya yang dicatat.')).toBeVisible();
    expect(asked(api, ALL)).toEqual([{ view: 'ALL', business_unit_id: BU.stock.id, from: '2026-11-01', to: '2026-11-30' }]);
    expect(screen.getByLabelText('Unit')).toHaveValue(BU.stock.id);
  });

  it('lets the Auditor read and not write', async () => {
    open(auditorMe, <ExpenseList />, { [`GET ${ALL}`]: () => list([expenseFixture()], '1500000') });
    await screen.findByTestId('expense-row');
    expect(screen.queryByRole('link', { name: 'Catat biaya' })).not.toBeInTheDocument();
  });

  it('does not offer "Bersama" to who sees only one unit', async () => {
    open(makeMe({ global_permissions: [], roles: [{ grant_id: PROOF_ID, role: 'finance', role_name: 'Finance', scope_type: 'BUSINESS_UNIT', business_unit_id: BU.kopi.id }], business_units: [unit(BU.kopi, FINANCE_PERMISSIONS)] }), <ExpenseList />, { [`GET ${ALL}`]: () => list([]) });
    const units = await screen.findByLabelText('Unit');
    expect(within(units).getAllByRole('option').map((option) => option.textContent)).toEqual(['Semua', 'KOPI BUKA TUTUP']);
  });
});

describe('a new cost', () => {
  it('is sent once with what was paid, and opens on its own page', async () => {
    const user = userEvent.setup();
    let refuse = true;
    const api = open(financeMe, <NewExpense />, { [`POST ${ALL}`]: () => (refuse ? refusal(503, 'SERVICE_UNAVAILABLE') : jsonResponse(expenseFixture(), { status: 201 })) }, `unit=${BU.kopi.id}`);
    expect(await screen.findByLabelText('Untuk unit')).toHaveValue(BU.kopi.id);
    await user.selectOptions(screen.getByLabelText('Jenis biaya'), 'Sewa');
    await user.type(screen.getByLabelText('Jumlah (Rp)'), '1.500.000');
    await user.type(screen.getByLabelText('Dibayar ke'), ' Ibu Sri ');
    await user.click(screen.getByRole('button', { name: 'Catat biaya' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Layanan sedang tidak tersedia');
    refuse = false;
    await user.click(screen.getByRole('button', { name: 'Catat biaya' }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith(`/finance/expenses/${EXPENSE_ID}?new=1`));
    const [, body] = sent(api, ALL);
    expect(body).toEqual({ business_unit_id: BU.kopi.id, kind: 'SEWA', amount: '1500000', spent_on: TODAY, due_on: null, paid_on: TODAY, payment_method: 'TRANSFER', payee: 'Ibu Sri', note: null });
    expect(schemaErrors('ExpenseCreate', body)).toEqual([]);
    expect(keys(api, ALL)[0]).toBeTruthy();
    expect(keys(api, ALL)[1]).toBe(keys(api, ALL)[0]);
  });

  it('is a bill when it is not paid yet, for the whole company if it is for all units', async () => {
    const user = userEvent.setup();
    const api = open(financeMe, <NewExpense />, { [`POST ${ALL}`]: () => jsonResponse(expenseFixture(), { status: 201 }) }, 'unit=company');
    expect(await screen.findByLabelText('Untuk unit')).toHaveValue('company');
    await user.click(screen.getByLabelText('Belum dibayar (tagihan)'));
    expect(screen.queryByLabelText('Tanggal bayar')).not.toBeInTheDocument();
    await user.type(screen.getByLabelText('Jumlah (Rp)'), '400000');
    await user.type(screen.getByLabelText('Jatuh tempo'), '2027-01-10');
    await user.click(screen.getByRole('button', { name: 'Catat biaya' }));
    await waitFor(() => expect(sent(api, ALL)).toHaveLength(1));
    expect(sent(api, ALL)[0]).toMatchObject({ business_unit_id: null, due_on: '2027-01-10', paid_on: null, payment_method: null, payee: null });
    expect(schemaErrors('ExpenseCreate', sent(api, ALL)[0])).toEqual([]);
  });

  it('shows what is wrong beside its field, and sends no amount it cannot read', async () => {
    const user = userEvent.setup();
    const api = open(financeMe, <NewExpense />, { [`POST ${ALL}`]: () => refusal(400, 'VALIDATION_FAILED', [{ field: 'payee', code: 'required' }, { field: 'note', code: 'required' }]) });
    await user.type(await screen.findByLabelText('Jumlah (Rp)'), 'satu juta');
    await user.click(screen.getByRole('button', { name: 'Catat biaya' }));
    expect(screen.getByLabelText('Jumlah (Rp)')).toHaveFocus();
    expect(sent(api, ALL)).toHaveLength(0);
    await user.clear(screen.getByLabelText('Jumlah (Rp)'));
    await user.type(screen.getByLabelText('Jumlah (Rp)'), '50000');
    await user.selectOptions(screen.getByLabelText('Jenis biaya'), 'Lain-lain');
    await user.click(screen.getByRole('button', { name: 'Catat biaya' }));
    expect(await screen.findByText('Tulis dibayar ke siapa.')).toBeVisible();
    expect(screen.getByText('Untuk jenis “Lain-lain”, tulis ini biaya apa.')).toBeVisible();
    expect(screen.getByLabelText('Dibayar ke')).toHaveFocus();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says that a month is locked', async () => {
    const user = userEvent.setup();
    open(financeMe, <NewExpense />, { [`POST ${ALL}`]: () => refusal(409, 'MONTH_LOCKED') });
    await user.type(await screen.findByLabelText('Jumlah (Rp)'), '50000');
    await user.click(screen.getByRole('button', { name: 'Catat biaya' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Bulan itu sudah dikunci');
  });

  it('copies an earlier one into this month and leaves the sending to a person', async () => {
    const earlier = expenseFixture({ business_unit_id: null, kind: 'LANGGANAN', amount: '400000', spent_on: '2026-11-30', due_on: '2026-11-30', paid_on: '2026-11-29', payment_method: 'KARTU', payee: 'Adobe', note: 'Paket foto' });
    const api = open(financeMe, <NewExpense />, { [`GET ${ONE}`]: () => jsonResponse(earlier) }, `copy=${EXPENSE_ID}`);
    expect(await screen.findByLabelText('Jumlah (Rp)')).toHaveValue('400000');
    expect(screen.getByLabelText('Untuk unit')).toHaveValue('company');
    expect(screen.getByLabelText('Tanggal biaya')).toHaveValue('2026-12-30');
    expect(screen.getByLabelText('Jatuh tempo')).toHaveValue('2026-12-30');
    expect(screen.getByLabelText('Belum dibayar (tagihan)')).toBeChecked();
    expect(screen.getByLabelText('Dibayar ke')).toHaveValue('Adobe');
    expect(screen.getByText(/Salinan dari Langganan Rp 400.000/)).toBeVisible();
    expect(sent(api, ALL)).toHaveLength(0);
  });

  it('keeps the time a copied bill leaves to pay it', async () => {
    const earlier = expenseFixture({ kind: 'UTILITAS', spent_on: '2026-10-25', due_on: '2026-11-30', paid_on: null, payment_method: null });
    open(financeMe, <NewExpense />, { [`GET ${ONE}`]: () => jsonResponse(earlier) }, `copy=${EXPENSE_ID}`);
    expect(await screen.findByLabelText('Tanggal biaya')).toHaveValue('2026-12-25');
    expect(screen.getByLabelText('Jatuh tempo')).toHaveValue('2027-01-30');
  });

  it('is not offered to the Auditor, not even as a copy', async () => {
    const api = open(auditorMe, <NewExpense />, {}, `copy=${EXPENSE_ID}`);
    expect(await screen.findByText('Biaya dicatat oleh Owner dan Finance.')).toBeVisible();
    expect(api.calls.some((call) => call.url.pathname.startsWith(ALL))).toBe(false);
  });
});

describe('one cost', () => {
  const waiting = expenseFixture({ amount: '3000000', status: 'WAITING', approval_required: true });
  const actions = async () => within(await screen.findByTestId('expense-actions'));

  it('lets the Owner approve what Finance wrote, in a dialog that survives a new sign-in', async () => {
    const user = userEvent.setup();
    const APPROVE = `${ONE}/approve`;
    const approved = expenseFixture({ ...waiting, status: 'BOOKED', events: [{ kind: 'APPROVED', by: OWNER, at: '2026-12-31T05:00:00Z', note: null, own_request: false }] });
    const api = openOne(ownerMe, waiting, { [`POST ${APPROVE}`]: () => jsonResponse(approved) });
    const buttons = await actions();
    expect(buttons.getByRole('button', { name: 'Tolak…' })).toBeVisible();
    // Only its writer takes it back out of the queue, and nothing is reversed that does not count yet.
    expect(buttons.queryByRole('button', { name: /^(Tarik|Balik|Tandai)/ })).not.toBeInTheDocument();
    await user.click(buttons.getByRole('button', { name: 'Setujui…' }));
    expect(window.location.search).toBe('?do=approve');
    const dialog = screen.getByRole('dialog', { name: 'Setujui Sewa Rp 3.000.000?' });
    expect(dialog).toHaveTextContent('Untuk Ibu Sri, dicatat oleh Finance Demo.');
    expect(dialog).not.toHaveTextContent('catatan Anda sendiri');
    await user.click(within(dialog).getByRole('button', { name: 'Setujui' }));
    expect(await screen.findByText('Biaya disetujui dan sekarang dihitung.')).toBeVisible();
    expect(screen.getAllByTestId('expense-event')[1]).toHaveTextContent('DisetujuiOwner Demo');
    expect(window.location.search).toBe('');
    expect(sent(api, APPROVE)).toEqual([undefined]);
  });

  it('opens that dialog from the address after the sign-in, and says when it is their own cost', async () => {
    openOne(ownerMe, expenseFixture({ ...waiting, recorded_by: { id: ownerMe.user.id, display_name: 'Owner Demo' } }), {}, 'do=approve');
    expect(await screen.findByRole('dialog')).toHaveTextContent('Ini catatan Anda sendiri, dan itu ikut tercatat.');
  });

  it('declines with a reason on one line', async () => {
    const user = userEvent.setup();
    const DECLINE = `${ONE}/decline`;
    const api = openOne(ownerMe, waiting, { [`POST ${DECLINE}`]: () => jsonResponse(expenseFixture({ ...waiting, status: 'DECLINED', events: [{ kind: 'DECLINED', by: OWNER, at: '2026-12-31T05:00:00Z', note: 'Terlalu mahal', own_request: false }] })) });
    await user.click((await actions()).getByRole('button', { name: 'Tolak…' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'Tolak biaya' })).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Alasan'), 'Terlalu mahal');
    await user.click(within(dialog).getByRole('button', { name: 'Tolak biaya' }));
    expect(await screen.findByText('Biaya ditolak.')).toBeVisible();
    expect(sent(api, DECLINE)).toEqual([{ reason: 'Terlalu mahal' }]);
    expect(schemaErrors('ExpenseReason', sent(api, DECLINE)[0])).toEqual([]);
    expect(screen.getAllByTestId('expense-event')[1]).toHaveTextContent('Terlalu mahal');
  });

  it('gives its writer only the way to withdraw it while it waits', async () => {
    const user = userEvent.setup();
    const WITHDRAW = `${ONE}/withdraw`;
    openOne(financeMe, waiting, { [`POST ${WITHDRAW}`]: () => refusal(409, 'INVALID_EXPENSE_TRANSITION') }, 'do=approve');
    const buttons = await actions();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument(); // the address opens nothing they may not do
    expect(buttons.queryByRole('button', { name: /^(Setujui|Tolak)/ })).not.toBeInTheDocument();
    await user.click(buttons.getByRole('button', { name: 'Tarik kembali…' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Tarik kembali' }));
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('Keadaan biaya ini sudah berubah');
  });

  it('marks a bill as paid with the day and the way it was paid', async () => {
    const user = userEvent.setup();
    const PAY = `${ONE}/pay`;
    const bill = expenseFixture({ paid_on: null, payment_method: null, due_on: '2026-12-30' });
    const api = openOne(financeMe, bill, { [`POST ${PAY}`]: () => jsonResponse(expenseFixture({ due_on: '2026-12-30', paid_on: TODAY, payment_method: 'QRIS' })) });
    expect(await screen.findByText('Lewat jatuh tempo')).toBeVisible();
    await user.click((await actions()).getByRole('button', { name: 'Tandai sudah dibayar…' }));
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('Aplikasi tidak mengirim uang.');
    await user.selectOptions(within(dialog).getByLabelText('Cara bayar'), 'QRIS');
    await user.click(within(dialog).getByRole('button', { name: 'Sudah dibayar' }));
    expect(await screen.findByText('Dicatat sudah dibayar.')).toBeVisible();
    expect(sent(api, PAY)).toEqual([{ paid_on: TODAY, payment_method: 'QRIS' }]);
    expect(schemaErrors('ExpensePay', sent(api, PAY)[0])).toEqual([]);
    expect((await actions()).queryByRole('button', { name: /^Tandai/ })).not.toBeInTheDocument();
  });

  it('takes a wrong cost back once, and keeps it readable', async () => {
    const user = userEvent.setup();
    const REVERSE = `${ONE}/reverse`;
    const back = expenseFixture({ reversal: { by: FINANCE, at: '2026-12-31T05:00:00Z', reason: 'Dobel', spent_on: TODAY, paid_on: TODAY } });
    const api = openOne(financeMe, expenseFixture(), { [`POST ${REVERSE}`]: () => jsonResponse(back) });
    await user.click((await actions()).getByRole('button', { name: 'Balik…' }));
    await user.type(within(screen.getByRole('dialog')).getByLabelText('Alasan'), 'Dobel');
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Balik biaya' }));
    expect(await screen.findByText('Dibalik')).toBeVisible();
    expect(screen.getAllByTestId('expense-event')[1]).toHaveTextContent('Dibalik, dikurangkan dari 31 Des 2026Dobel');
    expect((await actions()).queryByRole('button')).not.toBeInTheDocument();
    expect(sent(api, REVERSE)).toEqual([{ reason: 'Dobel' }]);
    expect(schemaErrors('ExpenseReverse', sent(api, REVERSE)[0])).toEqual([]);
    expect(keys(api, REVERSE)[0]).toBeTruthy();
  });

  it('leaves what the Owner approved to the Owner, and lets the Auditor only read', async () => {
    openOne(financeMe, expenseFixture({ approval_required: true }));
    expect((await actions()).queryByRole('button', { name: 'Balik…' })).not.toBeInTheDocument();
    expect((await actions()).getByRole('link', { name: 'Salin untuk bulan ini' })).toHaveAttribute('href', `/finance/expenses/new?copy=${EXPENSE_ID}`);
  });

  it('gives the Auditor the cost and its proof, and nothing to press', async () => {
    const proof = { id: PROOF_ID, mime_type: 'image/jpeg', size_bytes: 204800, scan_status: 'CLEAN' as const, added_by: FINANCE, added_at: '2026-12-02T04:05:00Z' };
    openOne(auditorMe, expenseFixture({ proofs: [proof] }));
    expect((await actions()).queryByRole('button')).not.toBeInTheDocument();
    expect((await actions()).queryByRole('link')).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Tambah foto/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Unduh bukti 1' })).toBeVisible();
  });

  it('adds a proof to the cost it was just written for', async () => {
    const user = userEvent.setup();
    const proof = { id: PROOF_ID, mime_type: 'image/png', size_bytes: 9, scan_status: 'SCANNING' as const, added_by: FINANCE, added_at: '2026-12-31T05:00:00Z' };
    const api = openOne(financeMe, expenseFixture(), { [`POST ${PROOFS}`]: () => jsonResponse({ id: PROOF_ID, expense: expenseFixture({ proofs: [proof] }) }, { status: 201 }) }, 'new=1');
    expect(await screen.findByText(/^Dicatat\. Tambahkan foto struk/)).toBeVisible();
    const file = new File(['png bytes'], 'struk.png', { type: 'image/png' });
    await user.upload(screen.getByLabelText(/Tambah foto atau PDF/), file);
    await user.click(screen.getByRole('button', { name: 'Unggah bukti' }));
    expect(await screen.findByTestId('expense-proof')).toHaveTextContent('Sedang dipindai');
    const [call] = api.calls.filter((one) => one.url.pathname === PROOFS);
    expect(call!.url.searchParams.get('expense_id')).toBe(EXPENSE_ID);
    expect(call!.init?.body).toBe(file);
    expect(new Headers(call!.init?.headers).get('Content-Type')).toBe('application/octet-stream');
    // Not clean yet: nobody can save it, and the way to another file is empty again.
    expect(screen.queryByRole('button', { name: /Unduh bukti/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Unggah bukti' })).toBeDisabled();
  });

  it('shows the names people typed as text, invisible characters included', async () => {
    openOne(financeMe, expenseFixture({ payee: `Ibu${String.fromCodePoint(0x202e)}Sri` }));
    expect((await screen.findByText(/Ibu.*Sri/)).textContent).not.toContain(String.fromCodePoint(0x202e));
  });

  it('asks for nothing when the address holds no id', async () => {
    const api = open(financeMe, <ExpenseView id="../me" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('tidak ditemukan');
    expect(api.calls.some((call) => call.url.pathname.startsWith(ALL))).toBe(false);
  });
});
