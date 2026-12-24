import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { OrderDetail } from '@/components/kopi/OrderDetail';
import { OrderList } from '@/components/kopi/OrderList';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { KopiOrderSummary, Me } from '@/lib/types';

import { jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import {
  confirmedOrderFixture,
  finance,
  kasir,
  KOPI,
  kopiOwner,
  langsung,
  LANGSUNG_ID,
  ORDER_ID,
  orderFixture,
  orderLineFixture,
  paidOrderFixture,
  paymentFixture,
  PAYMENT_ID,
  refundFixture,
  refundListBody,
} from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/kopi/orders',
  useSearchParams: () => new URLSearchParams(''),
}));

type Routes = Parameters<typeof stubApi>[0];
type Api = ReturnType<typeof stubApi>;

const ORDER = `${KOPI}/orders/${ORDER_ID}`;

function renderWith(me: Me, view: ReactNode, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [langsung()] }),
    [`GET ${ORDER}/refunds`]: () => jsonResponse(refundListBody([])),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}

function callsTo(api: Api, method: string, path: string) {
  return api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
}

function bodyOf(api: Api, method: string, path: string): unknown {
  const [call] = callsTo(api, method, path);
  return JSON.parse(String(call?.init?.body));
}

const summary = (overrides: Partial<KopiOrderSummary> = {}): KopiOrderSummary => ({
  id: ORDER_ID,
  business_unit_id: kasir.business_units[0]!.id,
  number: 'PSN/20261220/0001',
  business_date: '2026-12-20',
  status: 'SELESAI',
  channel_id: LANGSUNG_ID,
  customer_id: null,
  total: '151000',
  payment_status: 'LUNAS',
  created_at: '2026-12-20T03:00:00Z',
  version: 3,
  ...overrides,
});

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
  setNavigateForTesting(null);
});

describe('OrderList', () => {
  it("lists the day's orders with their totals and payment status from the API", async () => {
    const api = renderWith(kasir, <OrderList />, {
      [`GET ${KOPI}/orders`]: () => jsonResponse({ items: [summary(), summary({ id: 'd2', number: null, status: 'MENUNGGU_DISKON', total: '120800', payment_status: 'BELUM_BAYAR' })] }),
    });
    const link = await screen.findByRole('link', { name: 'PSN/20261220/0001' });
    expect(link).toHaveAttribute('href', `/kopi/orders/${ORDER_ID}`);
    const rows = screen.getAllByTestId('kopi-order-row');
    expect(within(rows[0]!).getByText('Rp 151.000')).toBeInTheDocument();
    expect(within(rows[0]!).getByText('Lunas')).toBeInTheDocument();
    expect(within(rows[1]!).getByText('Menunggu diskon')).toBeInTheDocument();
    expect(within(rows[1]!).getByRole('link', { name: 'Draf' })).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'MENUNGGU_DISKON');
    await waitFor(() => expect(callsTo(api, 'GET', `${KOPI}/orders`).at(-1)?.url.searchParams.get('status')).toBe('MENUNGGU_DISKON'));
  });
});

describe('OrderDetail', () => {
  it('hides the HPP from Sales/CS and shows it to holders of kopi.costs.read', async () => {
    renderWith(kasir, <OrderDetail orderId={ORDER_ID} />, { [`GET ${ORDER}`]: () => jsonResponse(paidOrderFixture()) });
    expect(await screen.findByText('2 \u00d7 Kopi Susu (Besar, Susu oat)')).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'HPP' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('kopi-order-hpp')).not.toBeInTheDocument();
  });

  it('shows the channel and customer names as text, hidden characters made visible (M2 review)', async () => {
    const hidden = String.fromCodePoint(0x202e);
    renderWith(kasir, <OrderDetail orderId={ORDER_ID} />, {
      [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [{ ...langsung(), name: `Langsung${hidden}` }] }),
      [`GET ${ORDER}`]: () => jsonResponse(orderFixture({ customer_name: `Budi${hidden}` })),
    });
    expect(await screen.findByText(/Langsung\u27e6U\+202E\u27e7 · Budi\u27e6U\+202E\u27e7/)).toBeInTheDocument();
  });

  it('shows the HPP column to finance', async () => {
    const costed = paidOrderFixture({
      lines: [orderLineFixture({ hpp_unit: '9300.0000', hpp_total: '18600.0000' })],
      totals: { ...paidOrderFixture().totals!, hpp_total: '18600.0000' },
    });
    renderWith(finance, <OrderDetail orderId={ORDER_ID} />, { [`GET ${ORDER}`]: () => jsonResponse(costed) });
    expect(await screen.findByRole('columnheader', { name: 'HPP' })).toBeInTheDocument();
    expect(screen.getByTestId('kopi-order-hpp')).toHaveTextContent('Rp 18.600');
  });

  it('asks "Sudah dibuat?" when cancelling a confirmed order and sends the answer', async () => {
    const api = renderWith(kasir, <OrderDetail orderId={ORDER_ID} />, {
      [`GET ${ORDER}`]: () => jsonResponse(confirmedOrderFixture()),
      [`POST ${ORDER}/cancel`]: () => jsonResponse(confirmedOrderFixture({ status: 'DIBATALKAN', cancel_reason: 'Salah pesan', cancel_stock: 'BELUM_DIBUAT' })),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Batalkan pesanan' }));
    const dialog = await screen.findByTestId('kopi-cancel-order-dialog');
    expect(within(dialog).getByRole('button', { name: 'Kembali' })).toHaveFocus();
    expect(within(dialog).getByText('Sudah dibuat?')).toBeInTheDocument();
    const submit = within(dialog).getByRole('button', { name: 'Batalkan pesanan' });
    await userEvent.type(within(dialog).getByLabelText('Alasan pembatalan'), 'Salah pesan');
    expect(submit).toBeDisabled();
    await userEvent.click(within(dialog).getByRole('radio', { name: /^Belum dibuat/ }));
    await userEvent.click(submit);
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/cancel`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${ORDER}/cancel`);
    expect(body).toEqual({ reason: 'Salah pesan', stock: 'BELUM_DIBUAT' });
    expect(schemaErrors('OrderCancelIn', body)).toEqual([]);
    expect(await screen.findByText('Dibatalkan')).toBeInTheDocument();
  });

  it('offers a refund only on an order that holds payments', async () => {
    renderWith(kasir, <OrderDetail orderId={ORDER_ID} />, { [`GET ${ORDER}`]: () => jsonResponse(confirmedOrderFixture()) });
    expect(await screen.findByText('PSN/20261220/0001')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Minta refund' })).not.toBeInTheDocument();
  });

  it('asks for a refund on a paid order under an Idempotency-Key', async () => {
    const api = renderWith(kasir, <OrderDetail orderId={ORDER_ID} />, {
      [`GET ${ORDER}`]: () => jsonResponse(paidOrderFixture()),
      [`POST ${ORDER}/refunds`]: () => jsonResponse(refundFixture(), { status: 201 }),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Minta refund' }));
    const dialog = await screen.findByTestId('kopi-refund-dialog');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    expect(within(dialog).getByText('Bisa direfund: Rp 151.000')).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText('Jumlah refund (Rp)'), '33.000');
    await userEvent.type(within(dialog).getByLabelText('Alasan'), 'Minuman tumpah');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Kirim permintaan' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/refunds`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${ORDER}/refunds`);
    expect(body).toEqual({ amount: '33000', method: 'TUNAI', reason: 'Minuman tumpah' });
    expect(schemaErrors('KopiRefundIn', body)).toEqual([]);
    const [call] = callsTo(api, 'POST', `${ORDER}/refunds`);
    expect((call?.init?.headers as Record<string, string>)['Idempotency-Key']).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('lets the kasir reverse a payment with a reason', async () => {
    const api = renderWith(kasir, <OrderDetail orderId={ORDER_ID} />, {
      [`GET ${ORDER}`]: () => jsonResponse(paidOrderFixture()),
      [`POST ${KOPI}/payments/${PAYMENT_ID}/reverse`]: () =>
        jsonResponse(confirmedOrderFixture({ payments: [paymentFixture({ status: 'DIBALIK', reverse_reason: 'Salah catat' })] })),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Balik pembayaran Tunai Rp 151.000' }));
    await userEvent.type(screen.getByLabelText('Alasan pembalikan'), 'Salah catat');
    await userEvent.click(screen.getByRole('button', { name: 'Balik pembayaran' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${KOPI}/payments/${PAYMENT_ID}/reverse`)).toHaveLength(1));
    expect(bodyOf(api, 'POST', `${KOPI}/payments/${PAYMENT_ID}/reverse`)).toEqual({ reason: 'Salah catat' });
    expect(await screen.findByText('Dibalik')).toBeInTheDocument();
  });
});

describe('Discount approval', () => {
  const waiting = () =>
    orderFixture({
      status: 'MENUNGGU_DISKON',
      needs_discount_approval: true,
      discount: { kind: 'PERSEN', value: '20' },
      totals: { ...orderFixture().totals!, discount: '30200', total: '120800' },
    });

  it('shows the Owner the discount and the total, focus on Batal, and binds the decision to the payload hash', async () => {
    const api = renderWith(kopiOwner, <OrderDetail orderId={ORDER_ID} />, {
      [`GET ${ORDER}`]: () => jsonResponse(waiting()),
      [`POST ${ORDER}/discount-approval`]: () =>
        jsonResponse({ ...waiting(), discount_decision: { decision: 'APPROVED', reason: null, decided_by: 'x', decided_at: '2026-12-20T03:05:00Z', own_request: false } }),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Putuskan diskon' }));
    const dialog = await screen.findByTestId('kopi-discount-dialog');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    expect(within(dialog).getByText('Diskon 20%')).toBeInTheDocument();
    expect(within(dialog).getByText('Rp 30.200')).toBeInTheDocument();
    expect(within(dialog).getByText('Rp 120.800')).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Setujui diskon' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/discount-approval`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${ORDER}/discount-approval`);
    expect(body).toEqual({ decision: 'APPROVED', payload_hash: 'a'.repeat(64), reason: null });
    expect(schemaErrors('DiscountDecisionIn', body)).toEqual([]);
    expect(await screen.findByText('Diskon disetujui Owner.')).toBeInTheDocument();
  });

  it('needs a reason to reject', async () => {
    const api = renderWith(kopiOwner, <OrderDetail orderId={ORDER_ID} />, {
      [`GET ${ORDER}`]: () => jsonResponse(waiting()),
      [`POST ${ORDER}/discount-approval`]: () => jsonResponse(waiting()),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Putuskan diskon' }));
    const dialog = await screen.findByTestId('kopi-discount-dialog');
    expect(within(dialog).getByRole('button', { name: 'Tolak diskon' })).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText('Alasan penolakan'), 'Terlalu besar');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Tolak diskon' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/discount-approval`)).toHaveLength(1));
    expect(bodyOf(api, 'POST', `${ORDER}/discount-approval`)).toEqual({ decision: 'REJECTED', payload_hash: 'a'.repeat(64), reason: 'Terlalu besar' });
  });

  it('offers the decision on a saved draft that comes to need an approval (M2 review I1)', async () => {
    const draft = () => ({ ...waiting(), status: 'DRAFT' as const });
    const api = renderWith(kopiOwner, <OrderDetail orderId={ORDER_ID} />, {
      [`GET ${ORDER}`]: () => jsonResponse(draft()),
      [`POST ${ORDER}/discount-approval`]: () =>
        jsonResponse({ ...waiting(), discount_decision: { decision: 'APPROVED', reason: null, decided_by: 'x', decided_at: '2026-12-20T03:05:00Z', own_request: false } }),
    });
    expect(await screen.findByText('Menunggu persetujuan diskon Owner')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Putuskan diskon' }));
    const dialog = await screen.findByTestId('kopi-discount-dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Setujui diskon' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/discount-approval`)).toHaveLength(1));
    expect(await screen.findByText('Diskon disetujui Owner.')).toBeInTheDocument();
  });

  it('shows no decision on a waiting order whose discount no longer needs one (M2 review I1)', async () => {
    renderWith(kopiOwner, <OrderDetail orderId={ORDER_ID} />, { [`GET ${ORDER}`]: () => jsonResponse({ ...waiting(), needs_discount_approval: false }) });
    expect(await screen.findByText('Isi pesanan')).toBeInTheDocument();
    expect(screen.queryByText('Persetujuan diskon')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Putuskan diskon' })).not.toBeInTheDocument();
  });

  it('offers no decision to the kasir who took the order', async () => {
    renderWith(kasir, <OrderDetail orderId={ORDER_ID} />, { [`GET ${ORDER}`]: () => jsonResponse(waiting()) });
    expect(await screen.findByText('Menunggu persetujuan diskon Owner')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Putuskan diskon' })).not.toBeInTheDocument();
  });
});
