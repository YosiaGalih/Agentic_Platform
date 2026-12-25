import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { Kasir } from '@/components/kopi/Kasir';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';

import { jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import {
  BOTTLE_ID,
  channelFixture,
  confirmedOrderFixture,
  kasir,
  KOPI,
  langsung,
  LANGSUNG_ID,
  menuFixture,
  OPTION_IDS,
  ORDER_ID,
  orderFixture,
  orderLineFixture,
  paymentFixture,
  PRODUCT_ID,
} from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

const replace = vi.fn();
let search = '';
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace }),
  usePathname: () => '/kopi/kasir',
  useSearchParams: () => new URLSearchParams(search),
}));

type Routes = Parameters<typeof stubApi>[0];
type Api = ReturnType<typeof stubApi>;

const ORDER = `${KOPI}/orders/${ORDER_ID}`;

function renderKasir(routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(kasir),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [langsung(), channelFixture()] }),
    [`GET ${KOPI}/menu`]: () => jsonResponse(menuFixture()),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <Kasir />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function callsTo(api: Api, method: string, path: string) {
  return api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
}

function bodiesOf(api: Api, method: string, path: string): unknown[] {
  return callsTo(api, method, path).map((call) => JSON.parse(String(call.init?.body)));
}

function keysOf(api: Api, method: string, path: string): (string | undefined)[] {
  return callsTo(api, method, path).map((call) => (call.init?.headers as Record<string, string> | undefined)?.['Idempotency-Key']);
}

async function product(name: RegExp) {
  return screen.findByRole('button', { name });
}

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
  setNavigateForTesting(null);
  replace.mockReset();
  search = '';
});

describe('Kasir: adding lines', () => {
  it('puts a product without options in the order with one tap, priced by the API', async () => {
    const api = renderKasir({ [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture({ lines: [], totals: null }), { status: 201 }) });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await waitFor(() => expect(callsTo(api, 'POST', `${KOPI}/orders`)).toHaveLength(1));
    const [body] = bodiesOf(api, 'POST', `${KOPI}/orders`);
    expect(body).toEqual({
      business_unit_id: kasir.business_units[0]!.id,
      channel_id: LANGSUNG_ID,
      customer_id: null,
      note: null,
      lines: [{ product_id: BOTTLE_ID, quantity: 1, option_ids: [] }],
      discount: { kind: 'NONE', value: '0' },
    });
    expect(schemaErrors('OrderCreate', body)).toEqual([]);
    // A reloaded tablet carries on with the same draft.
    await waitFor(() => expect(replace).toHaveBeenCalledWith(`/kopi/kasir?order=${ORDER_ID}`));
  });

  it('opens the options with the defaults chosen and adds the choice to the order', async () => {
    const api = renderKasir({ [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }) });
    await userEvent.click(await product(/^Kopi Susu/));
    const panel = await screen.findByTestId('kopi-option-panel');
    expect(within(panel).getByRole('radio', { name: /^Reguler/ })).toBeChecked();
    expect(within(panel).getByRole('radio', { name: /^Susu sapi/ })).toBeChecked();
    expect(within(panel).getByRole('checkbox', { name: /^Extra shot/ })).not.toBeChecked();
    expect(within(panel).getByRole('radio', { name: 'Besar +Rp 5.000' })).not.toBeChecked();
    await userEvent.click(within(panel).getByRole('radio', { name: /^Besar/ }));
    await userEvent.click(within(panel).getByRole('radio', { name: /^Susu oat/ }));
    await userEvent.click(within(panel).getByRole('button', { name: 'Tambah ke pesanan' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${KOPI}/orders`)).toHaveLength(1));
    expect((bodiesOf(api, 'POST', `${KOPI}/orders`)[0] as { lines: unknown }).lines).toEqual([
      { product_id: PRODUCT_ID, quantity: 1, option_ids: [OPTION_IDS.besar, OPTION_IDS.oat].sort() },
    ]);
    expect(screen.queryByTestId('kopi-option-panel')).not.toBeInTheDocument();
  });

  it('sends the same choice made twice as one line of two', async () => {
    const api = renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture({ lines: [orderLineFixture({ quantity: 1 })] }), { status: 201 }),
      [`PUT ${ORDER}`]: () => jsonResponse(orderFixture({ version: 2 })),
    });
    for (let round = 0; round < 2; round += 1) {
      await userEvent.click(await product(/^Kopi Susu/));
      const panel = await screen.findByTestId('kopi-option-panel');
      await userEvent.click(within(panel).getByRole('button', { name: 'Tambah ke pesanan' }));
      await waitFor(() => expect(callsTo(api, round === 0 ? 'POST' : 'PUT', round === 0 ? `${KOPI}/orders` : ORDER)).toHaveLength(1));
    }
    const [body] = bodiesOf(api, 'PUT', ORDER);
    expect(body).toMatchObject({
      expected_version: 1,
      lines: [{ product_id: PRODUCT_ID, quantity: 2, option_ids: [OPTION_IDS.reguler, OPTION_IDS.sapi].sort() }],
    });
    expect(schemaErrors('OrderUpdate', body)).toEqual([]);
  });

  it('removes a line when its quantity of 1 is taken down', async () => {
    const api = renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture({ lines: [orderLineFixture({ product_id: BOTTLE_ID, options: [], quantity: 1 })] }), { status: 201 }),
      [`PUT ${ORDER}`]: ({ init }) => {
        const version = callsTo(api, 'PUT', ORDER).length + 1;
        return jsonResponse(orderFixture({ version, lines: JSON.parse(String(init?.body)).lines.length === 2 ? orderFixture().lines : [] }));
      },
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await waitFor(() => expect(callsTo(api, 'POST', `${KOPI}/orders`)).toHaveLength(1));
    await userEvent.click(await product(/^Kopi Susu/));
    await userEvent.click(within(await screen.findByTestId('kopi-option-panel')).getByRole('button', { name: 'Tambah ke pesanan' }));
    await waitFor(() => expect(callsTo(api, 'PUT', ORDER)).toHaveLength(1));
    await userEvent.click(screen.getByRole('button', { name: 'Kurangi 1 × Kopi Botol 1L' }));
    await waitFor(() => expect(callsTo(api, 'PUT', ORDER)).toHaveLength(2));
    expect((bodiesOf(api, 'PUT', ORDER)[1] as { lines: { product_id: string }[] }).lines.map((line) => line.product_id)).toEqual([PRODUCT_ID]);
  });
});

describe('Kasir: a menu that changed (M2 review I2)', () => {
  function unsellableBottle() {
    return menuFixture(menuFixture().products.map((entry) => (entry.id === BOTTLE_ID ? { ...entry, sellable: false, unit_price: null } : entry)));
  }

  it('reloads the menu when the API refuses the cart for it, and takes out the lines it no longer sells', async () => {
    let menus = 0;
    const api = renderKasir({
      [`GET ${KOPI}/menu`]: () => {
        menus += 1;
        return jsonResponse(menus === 1 ? menuFixture() : unsellableBottle());
      },
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }),
      [`PUT ${ORDER}`]: () => jsonResponse({ code: 'PRODUCT_NOT_SELLABLE', message: 'x', request_id: 'r', details: { product_ids: [BOTTLE_ID] } }, { status: 409 }),
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await waitFor(() => expect(callsTo(api, 'GET', `${KOPI}/menu`)).toHaveLength(2));
    expect(await screen.findByText('Menu berubah: 1 baris tidak dijual lagi.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Konfirmasi' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Hapus baris yang tidak dijual' }));
    expect(screen.getByText('Ketuk produk untuk menambah pesanan.')).toBeInTheDocument();
    expect(screen.queryByText('Menu berubah: 1 baris tidak dijual lagi.')).not.toBeInTheDocument();
  });

  it('reads the menu again for the next order', async () => {
    const api = renderKasir({ [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }) });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    expect(callsTo(api, 'GET', `${KOPI}/menu`)).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: 'Tunda, pesanan baru' }));
    await waitFor(() => expect(callsTo(api, 'GET', `${KOPI}/menu`)).toHaveLength(2));
  });
});

describe('Kasir: the order note (M2 review)', () => {
  it('saves the note on request and keeps it with every later save', async () => {
    const api = renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }),
      [`PUT ${ORDER}`]: () => jsonResponse(orderFixture({ note: 'Tanpa gula', version: 2 })),
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    expect((bodiesOf(api, 'POST', `${KOPI}/orders`)[0] as { note: unknown }).note).toBeNull();
    await userEvent.type(screen.getByLabelText('Catatan (opsional)'), 'Tanpa gula');
    await userEvent.click(screen.getByRole('button', { name: 'Simpan catatan' }));
    await waitFor(() => expect(callsTo(api, 'PUT', ORDER)).toHaveLength(1));
    const [saved] = bodiesOf(api, 'PUT', ORDER);
    expect((saved as { note: unknown }).note).toBe('Tanpa gula');
    expect(schemaErrors('OrderUpdate', saved)).toEqual([]);
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await waitFor(() => expect(callsTo(api, 'PUT', ORDER)).toHaveLength(2));
    expect((bodiesOf(api, 'PUT', ORDER)[1] as { note: unknown }).note).toBe('Tanpa gula');
  });

  it('carries on with the note of a draft opened from the order list', async () => {
    search = `order=${ORDER_ID}`;
    renderKasir({ [`GET ${ORDER}`]: () => jsonResponse(orderFixture({ note: 'Tanpa gula' })) });
    await waitFor(() => expect(screen.getByLabelText('Catatan (opsional)')).toHaveValue('Tanpa gula'));
  });
});

describe('Kasir: amounts and warnings come from the API', () => {
  it('shows the total the API worked out and its stock warnings', async () => {
    renderKasir({
      [`POST ${KOPI}/orders`]: () =>
        jsonResponse(
          orderFixture({
            stock_warnings: [{ item_id: 'x', item_code: 'SUSU_OAT', item_name: 'Susu Oat', base_unit: 'ML', after: '-120.000' }],
          }),
          { status: 201 },
        ),
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    expect(await screen.findByTestId('kopi-order-total')).toHaveTextContent('Rp 151.000');
    expect(screen.getByText('Stok Susu Oat akan negatif (\u2212120 ml)')).toBeInTheDocument();
  });
});

describe('Kasir: confirming', () => {
  it('confirms at the total shown, under an Idempotency-Key', async () => {
    const api = renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }),
      [`POST ${ORDER}/confirm`]: () => jsonResponse(confirmedOrderFixture()),
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    await userEvent.click(screen.getByRole('button', { name: 'Konfirmasi' }));
    expect(await screen.findByText('PSN/20261220/0001')).toBeInTheDocument();
    const [body] = bodiesOf(api, 'POST', `${ORDER}/confirm`);
    expect(body).toEqual({ expected_total: '151000' });
    expect(schemaErrors('OrderConfirmIn', body)).toEqual([]);
    expect(keysOf(api, 'POST', `${ORDER}/confirm`)[0]).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('retries a confirmation lost to the network with the same Idempotency-Key (Review Focus 2)', async () => {
    let attempts = 0;
    const api = renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }),
      [`POST ${ORDER}/confirm`]: () => {
        attempts += 1;
        if (attempts === 1) {
          throw new TypeError('Failed to fetch');
        }
        return jsonResponse(confirmedOrderFixture());
      },
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    await userEvent.click(screen.getByRole('button', { name: 'Konfirmasi' }));
    expect(await screen.findByText(/Tidak dapat terhubung ke server/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Konfirmasi' }));
    expect(await screen.findByText('PSN/20261220/0001')).toBeInTheDocument();
    const keys = keysOf(api, 'POST', `${ORDER}/confirm`);
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
  });

  it('reloads the total when the price changed before the confirmation (Review Focus 4)', async () => {
    const api = renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }),
      [`POST ${ORDER}/confirm`]: () =>
        jsonResponse({ code: 'ORDER_TOTAL_CHANGED', message: 'x', request_id: 'r', details: { total: ['156000'] } }, { status: 409 }),
      [`GET ${ORDER}`]: () =>
        jsonResponse(orderFixture({ totals: { ...orderFixture().totals!, subtotal: '156000', total: '156000' }, version: 1 })),
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    await userEvent.click(screen.getByRole('button', { name: 'Konfirmasi' }));
    expect(await screen.findByText(/Harga berubah, periksa total baru/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('kopi-order-total')).toHaveTextContent('Rp 156.000'));
    expect(callsTo(api, 'GET', ORDER)).toHaveLength(1);
  });

  it('keeps Konfirmasi off while a discount above the policy waits for the Owner', async () => {
    const api = renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }),
      [`PUT ${ORDER}`]: () =>
        jsonResponse(
          orderFixture({
            status: 'MENUNGGU_DISKON',
            needs_discount_approval: true,
            discount: { kind: 'PERSEN', value: '20' },
            totals: { ...orderFixture().totals!, discount: '30200', total: '120800' },
            version: 2,
          }),
        ),
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    await userEvent.selectOptions(screen.getByLabelText('Diskon'), 'PERSEN');
    await userEvent.type(screen.getByLabelText('Nilai diskon (%)'), '20');
    await userEvent.click(screen.getByRole('button', { name: 'Terapkan diskon' }));
    await waitFor(() => expect(callsTo(api, 'PUT', ORDER)).toHaveLength(1));
    expect((bodiesOf(api, 'PUT', ORDER)[0] as { discount: unknown }).discount).toEqual({ kind: 'PERSEN', value: '20' });
    expect(await screen.findByText('Menunggu persetujuan diskon Owner')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Konfirmasi' })).toBeDisabled();
  });
  it('waits for the Owner when a saved draft comes to need an approval (M2 review I1)', async () => {
    // A price, a promo or the policy changed after the draft was saved: the API keeps it a DRAFT but says it needs one.
    renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture({ status: 'DRAFT', needs_discount_approval: true }), { status: 201 }),
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    expect(await screen.findByText('Menunggu persetujuan diskon Owner')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Konfirmasi' })).toBeDisabled();
  });

  it('confirms a waiting draft once the discount no longer needs an approval (M2 review I1)', async () => {
    // The Owner raised the policy: the order still reads MENUNGGU_DISKON, and the API confirms it as it stands.
    renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture({ status: 'MENUNGGU_DISKON', needs_discount_approval: false }), { status: 201 }),
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    expect(screen.queryByText('Menunggu persetujuan diskon Owner')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Konfirmasi' })).toBeEnabled();
  });
});

describe('Kasir: a draft waiting for the Owner', () => {
  it('parks the draft on the server and starts the next order', async () => {
    const api = renderKasir({ [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture({ status: 'MENUNGGU_DISKON', needs_discount_approval: true }), { status: 201 }) });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    expect(await screen.findByText('Menunggu persetujuan diskon Owner')).toBeInTheDocument();
    replace.mockClear();
    await userEvent.click(screen.getByRole('button', { name: 'Tunda, pesanan baru' }));
    expect(screen.getByText('Ketuk produk untuk menambah pesanan.')).toBeInTheDocument();
    expect(screen.getByText('Draf disimpan; buka lagi dari daftar Pesanan.')).toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith('/kopi/kasir');
    expect(callsTo(api, 'POST', `${ORDER}/cancel`)).toHaveLength(0);
  });
});

describe('Kasir: paying', () => {
  async function confirmed(routes: Routes) {
    const api = renderKasir({
      [`POST ${KOPI}/orders`]: () => jsonResponse(orderFixture(), { status: 201 }),
      [`POST ${ORDER}/confirm`]: () => jsonResponse(confirmedOrderFixture()),
      ...routes,
    });
    await userEvent.click(await product(/^Kopi Botol 1L/));
    await screen.findByTestId('kopi-order-total');
    await userEvent.click(screen.getByRole('button', { name: 'Konfirmasi' }));
    await screen.findByText('PSN/20261220/0001');
    return api;
  }

  it('retries a payment lost to the network under the same Idempotency-Key (Review Focus 2)', async () => {
    let attempts = 0;
    const api = await confirmed({
      [`POST ${ORDER}/payments`]: () => {
        attempts += 1;
        if (attempts === 1) {
          throw new TypeError('Failed to fetch');
        }
        return jsonResponse(confirmedOrderFixture({ money: { received: '151000', refunded: '0', remaining: '0', refundable: '151000', status: 'LUNAS' }, payments: [paymentFixture()] }), { status: 201 });
      },
    });
    const bar = screen.getByTestId('kopi-payment-bar');
    await userEvent.click(within(bar).getByRole('button', { name: 'Tunai' }));
    await userEvent.click(within(bar).getByRole('button', { name: 'Catat pembayaran' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/payments`)).toHaveLength(1));
    // The button names itself again once the lost request has failed.
    await userEvent.click(await within(bar).findByRole('button', { name: 'Catat pembayaran' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/payments`)).toHaveLength(2));
    const [first, second] = keysOf(api, 'POST', `${ORDER}/payments`);
    expect(first).toMatch(/^[0-9a-f-]{36}$/);
    expect(second).toBe(first);
    expect(await within(bar).findByText('Lunas')).toBeInTheDocument();
  });

  it('offers Tunai, QRIS and Transfer on a direct channel, and QRIS asks for its reference', async () => {
    const api = await confirmed({
      [`POST ${ORDER}/payments`]: () =>
        jsonResponse(confirmedOrderFixture({ money: { received: '151000', refunded: '0', remaining: '0', refundable: '151000', status: 'LUNAS' }, payments: [paymentFixture({ method: 'QRIS', reference: 'QR-001' })] }), { status: 201 }),
    });
    const bar = screen.getByTestId('kopi-payment-bar');
    for (const name of ['Tunai', 'QRIS', 'Transfer']) {
      expect(within(bar).getByRole('button', { name })).toBeInTheDocument();
    }
    expect(within(bar).queryByRole('button', { name: 'Marketplace' })).not.toBeInTheDocument();
    await userEvent.click(within(bar).getByRole('button', { name: 'QRIS' }));
    expect(within(bar).getByLabelText('Jumlah (Rp)')).toHaveValue('151.000');
    await userEvent.click(within(bar).getByRole('button', { name: 'Catat pembayaran' }));
    expect(callsTo(api, 'POST', `${ORDER}/payments`)).toHaveLength(0);
    expect(within(bar).getByText('Referensi wajib untuk QRIS dan transfer.')).toBeInTheDocument();
    await userEvent.type(within(bar).getByLabelText('Referensi'), 'QR-001');
    await userEvent.click(within(bar).getByRole('button', { name: 'Catat pembayaran' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/payments`)).toHaveLength(1));
    const [body] = bodiesOf(api, 'POST', `${ORDER}/payments`);
    expect(body).toEqual({ method: 'QRIS', amount: '151000', reference: 'QR-001' });
    expect(schemaErrors('KopiPaymentIn', body)).toEqual([]);
    expect(keysOf(api, 'POST', `${ORDER}/payments`)[0]).toMatch(/^[0-9a-f-]{36}$/);
    expect(await within(bar).findByText('Lunas')).toBeInTheDocument();
  });

  it('cancels a confirmed, unpaid order from the payment stage after asking "Sudah dibuat?"', async () => {
    const api = await confirmed({
      [`POST ${ORDER}/cancel`]: () => jsonResponse(confirmedOrderFixture({ status: 'DIBATALKAN', cancel_reason: 'Pelanggan batal', cancel_stock: 'BELUM_DIBUAT' })),
    });
    await userEvent.click(screen.getByRole('button', { name: 'Batalkan pesanan' }));
    const dialog = await screen.findByTestId('kopi-cancel-order-dialog');
    expect(within(dialog).getByText('Sudah dibuat?')).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText('Alasan pembatalan'), 'Pelanggan batal');
    await userEvent.click(within(dialog).getByRole('radio', { name: /^Belum dibuat/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Batalkan pesanan' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/cancel`)).toHaveLength(1));
    expect(bodiesOf(api, 'POST', `${ORDER}/cancel`)[0]).toEqual({ reason: 'Pelanggan batal', stock: 'BELUM_DIBUAT' });
    expect(await screen.findByText('Pesanan dibatalkan.')).toBeInTheDocument();
    expect(screen.queryByTestId('kopi-payment-bar')).not.toBeInTheDocument();
  });

  it('takes a split payment and shows what is left from the API', async () => {
    const api = await confirmed({
      [`POST ${ORDER}/payments`]: () =>
        jsonResponse(confirmedOrderFixture({ money: { received: '100000', refunded: '0', remaining: '51000', refundable: '100000', status: 'BELUM_BAYAR' }, payments: [paymentFixture({ amount: '100000' })] }), { status: 201 }),
    });
    const bar = screen.getByTestId('kopi-payment-bar');
    await userEvent.click(within(bar).getByRole('button', { name: 'Tunai' }));
    const amount = within(bar).getByLabelText('Jumlah (Rp)');
    await userEvent.clear(amount);
    await userEvent.type(amount, '100.000');
    await userEvent.click(within(bar).getByRole('button', { name: 'Catat pembayaran' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${ORDER}/payments`)).toHaveLength(1));
    expect(bodiesOf(api, 'POST', `${ORDER}/payments`)[0]).toEqual({ method: 'TUNAI', amount: '100000', reference: null });
    await waitFor(() => expect(within(bar).getByTestId('kopi-remaining')).toHaveTextContent('Sisa Rp 51.000'));
  });
});
