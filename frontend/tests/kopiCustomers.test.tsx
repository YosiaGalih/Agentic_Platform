import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { CustomerDetail } from '@/components/kopi/CustomerDetail';
import { CustomerList } from '@/components/kopi/CustomerList';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { KopiCustomerDetail, KopiCustomerRow, Me } from '@/lib/types';

import { jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { customerFixture, finance, kasir, KOPI, ORDER_ID } from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/kopi/customers',
  useSearchParams: () => new URLSearchParams(''),
}));

type Routes = Parameters<typeof stubApi>[0];

const LIST = `${KOPI}/customers`;

function row(overrides: Partial<KopiCustomerRow> = {}): KopiCustomerRow {
  return { ...customerFixture(), owed: '0.00', unpaid_orders: 0, ...overrides };
}

function detail(overrides: Partial<KopiCustomerDetail> = {}): KopiCustomerDetail {
  return {
    ...row({ owed: '60000.00', unpaid_orders: 1 }),
    orders: [
      {
        id: ORDER_ID,
        number: 'PSN/20261220/0001',
        business_date: '2026-12-20',
        status: 'SELESAI',
        channel_name: 'Langsung',
        total: '85000.00',
        remaining: '60000.00',
        payment_status: 'BELUM_BAYAR',
        created_at: '2026-12-20T03:00:00Z',
      },
    ],
    more_orders: false,
    ...overrides,
  };
}

function show(me: Me, screenUnderTest: ReactNode, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{screenUnderTest}</AppShell>
    </SessionProvider>,
  );
  return api;
}

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
  setNavigateForTesting(null);
});

describe('CustomerList', () => {
  it('shows who still owes, and searches only when asked', async () => {
    const api = show(kasir, <CustomerList />, {
      [`GET ${LIST}`]: () => jsonResponse({ items: [row({ name: 'Kantor Pak Dedi', phone: '0812-3456', owed: '60000.00', unpaid_orders: 2 }), row({ id: '7c1f7b7e-6d0e-4b42-9a55-000000000077', name: 'Bu Rina', phone: null }), row({ id: '7c1f7b7e-6d0e-4b42-9a55-000000000078', name: 'Pelanggan 7c1f', phone: null, status: 'ARCHIVED', erased: true })] }),
    });
    const rows = await screen.findAllByTestId('kopi-customer-row');
    expect(within(rows[0]!).getByText('Rp 60.000 · 2 pesanan')).toBeInTheDocument();
    expect(within(rows[0]!).getByText('0812-3456')).toBeInTheDocument();
    expect(within(rows[2]!).getByText('Dihapus')).toBeInTheDocument();
    // Three columns fit on a telephone; the number stands under the name.
    expect(screen.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual(['Nama', 'Belum dibayar', 'Status']);
    expect(within(rows[1]!).queryByText(/Rp/)).not.toBeInTheDocument();
    const queries = () => api.calls.filter((call) => call.url.pathname === LIST).map((call) => call.url.searchParams);
    expect(queries().at(-1)?.get('status')).toBe('ACTIVE');
    const before = queries().length;
    await userEvent.type(screen.getByLabelText('Cari nama'), 'dedi');
    expect(queries()).toHaveLength(before);
    await userEvent.click(screen.getByRole('button', { name: 'Cari' }));
    await waitFor(() => expect(queries().at(-1)?.get('q')).toBe('dedi'));
    await userEvent.click(screen.getByLabelText('Hanya yang belum lunas'));
    await waitFor(() => expect(queries().at(-1)?.get('owing')).toBe('true'));
  });

  it('gives Finance the names and debts, without phone numbers or a way to add one', async () => {
    show(finance, <CustomerList />, { [`GET ${LIST}`]: () => jsonResponse({ items: [row({ phone: null, owed: '60000.00', unpaid_orders: 1 })] }) });
    await screen.findByTestId('kopi-customer-row');
    expect(screen.queryByTestId('kopi-customer-phone')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Pelanggan baru' })).not.toBeInTheDocument();
  });

  it('records a customer and puts the refusal of a phone number at its field', async () => {
    let refuse = true;
    const api = show(kasir, <CustomerList />, {
      [`GET ${LIST}`]: () => jsonResponse({ items: [] }),
      [`POST ${LIST}`]: () =>
        refuse
          ? jsonResponse({ code: 'VALIDATION_FAILED', message: 'x', request_id: 'req-1', field_errors: [{ field: 'phone', code: 'invalid_phone' }] }, { status: 400 })
          : jsonResponse(customerFixture({ name: 'Bu Rina' }), { status: 201 }),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Pelanggan baru' }));
    await userEvent.type(screen.getByLabelText('Nama pelanggan'), 'Bu Rina');
    await userEvent.type(screen.getByLabelText('Telepon (opsional)'), '12');
    await userEvent.click(screen.getByRole('button', { name: 'Simpan pelanggan' }));
    await waitFor(() => expect(screen.getByLabelText('Telepon (opsional)')).toHaveAttribute('aria-invalid', 'true'));
    expect(screen.getByText('Nomor telepon 6–30 karakter: angka, spasi, + ( ) -.')).toBeInTheDocument();
    refuse = false;
    await userEvent.clear(screen.getByLabelText('Telepon (opsional)'));
    await userEvent.click(screen.getByRole('button', { name: 'Simpan pelanggan' }));
    expect(await screen.findByText('Bu Rina tersimpan.')).toBeInTheDocument();
    const sent = api.calls.filter((call) => call.method === 'POST' && call.url.pathname === LIST).at(-1);
    const body: unknown = JSON.parse(String(sent?.init?.body));
    expect(schemaErrors('CustomerCreate', body)).toEqual([]);
    expect(body).toMatchObject({ name: 'Bu Rina', phone: null });
  });
});

describe('CustomerDetail', () => {
  const id = customerFixture().id;

  it('shows the debt and the orders behind it', async () => {
    show(kasir, <CustomerDetail customerId={id} />, { [`GET ${LIST}/${id}`]: () => jsonResponse(detail()) });
    expect(await screen.findByTestId('kopi-customer-owed')).toHaveTextContent('Rp 60.000 · 1 pesanan');
    const order = screen.getByTestId('kopi-customer-order');
    expect(within(order).getByRole('link', { name: 'PSN/20261220/0001' })).toHaveAttribute('href', `/kopi/orders/${ORDER_ID}`);
    expect(within(order).getByText('Belum lunas')).toBeInTheDocument();
  });

  it('says that a marketplace pays for its own order', async () => {
    const [order] = detail().orders;
    show(kasir, <CustomerDetail customerId={id} />, {
      [`GET ${LIST}/${id}`]: () => jsonResponse(detail({ owed: '0.00', unpaid_orders: 0, orders: [{ ...order!, channel_name: 'Pesan antar', remaining: null }] })),
    });
    expect(await screen.findByText('Lewat platform')).toBeInTheDocument();
    expect(screen.queryByText('Belum lunas')).not.toBeInTheDocument();
  });

  it('corrects a name and a number that were typed wrong', async () => {
    let name = 'Kantor Sebelah';
    const api = show(kasir, <CustomerDetail customerId={id} />, {
      [`GET ${LIST}/${id}`]: () => jsonResponse(detail({ name, version: 4 })),
      [`PATCH ${LIST}/${id}`]: () => {
        name = 'Kantor Seberang';
        return jsonResponse(customerFixture({ name, version: 5 }));
      },
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Ubah' }));
    const field = screen.getByLabelText('Nama pelanggan');
    expect(field).toHaveValue('Kantor Sebelah');
    await userEvent.clear(field);
    await userEvent.type(field, 'Kantor Seberang');
    await userEvent.clear(screen.getByLabelText('Telepon (opsional)'));
    await userEvent.click(screen.getByRole('button', { name: 'Simpan perubahan' }));
    expect(await screen.findByRole('heading', { name: 'Kantor Seberang' })).toBeInTheDocument();
    const body: unknown = JSON.parse(String(api.calls.find((call) => call.method === 'PATCH')?.init?.body));
    expect(schemaErrors('CustomerUpdate', body)).toEqual([]);
    expect(body).toEqual({ expected_version: 4, name: 'Kantor Seberang', phone: null });
    expect(screen.queryByTestId('kopi-customer-form')).not.toBeInTheDocument();
  });

  it('offers no correction to Finance, or for somebody who was erased', async () => {
    const first = show(finance, <CustomerDetail customerId={id} />, { [`GET ${LIST}/${id}`]: () => jsonResponse(detail({ phone: null })) });
    await screen.findByTestId('kopi-customer-owed');
    expect(screen.queryByRole('button', { name: 'Ubah' })).not.toBeInTheDocument();
    expect(first.calls.length).toBeGreaterThan(0);
    cleanup();
    show(kasir, <CustomerDetail customerId={id} />, { [`GET ${LIST}/${id}`]: () => jsonResponse(detail({ status: 'ARCHIVED', erased: true })) });
    await screen.findByTestId('kopi-customer-owed');
    expect(screen.getByText('Dihapus')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ubah' })).not.toBeInTheDocument();
  });

  it('still corrects somebody who was archived, and archives nobody twice', async () => {
    show(kasir, <CustomerDetail customerId={id} />, { [`GET ${LIST}/${id}`]: () => jsonResponse(detail({ status: 'ARCHIVED' })) });
    await userEvent.click(await screen.findByRole('button', { name: 'Ubah' }));
    expect(screen.getByLabelText('Nama pelanggan')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Arsipkan' })).not.toBeInTheDocument();
  });

  it('asks before archiving and warns about an open debt', async () => {
    let archived = false;
    const api = show(kasir, <CustomerDetail customerId={id} />, {
      [`GET ${LIST}/${id}`]: () => jsonResponse(detail(archived ? { status: 'ARCHIVED' } : {})),
      [`POST ${LIST}/${id}/archive`]: () => {
        archived = true;
        return jsonResponse(customerFixture({ status: 'ARCHIVED' }));
      },
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Arsipkan' }));
    expect(screen.getByText(/masih punya 1 pesanan yang belum lunas/)).toBeInTheDocument();
    expect(api.calls.some((call) => call.method === 'POST')).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: 'Ya, arsipkan' }));
    expect(await screen.findByText('Diarsipkan')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Arsipkan' })).not.toBeInTheDocument();
  });

  it('refuses an address that is no id without asking the server', async () => {
    const api = show(kasir, <CustomerDetail customerId="../orders" />, {});
    expect(await screen.findByText('Data tidak ditemukan.')).toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.startsWith(LIST))).toBe(false);
  });
});
