import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { CashDrawer } from '@/components/kopi/CashDrawer';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import { jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { cashMovementFixture, drawerFixture, finance, kasir, KOPI, MOVEMENT_ID } from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/kopi/cash',
  useSearchParams: () => new URLSearchParams(''),
}));

type Routes = Parameters<typeof stubApi>[0];
type Api = ReturnType<typeof stubApi>;

const DRAWER = `${KOPI}/cash-movements`;

function renderDrawer(me: Me, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <CashDrawer />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function lastBody(api: Api, method: string, path: string): unknown {
  const call = api.calls.filter((entry) => entry.method === method && entry.url.pathname === path).at(-1);
  return call?.init?.body === undefined ? undefined : JSON.parse(String(call.init.body));
}

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
  setNavigateForTesting(null);
});

describe('CashDrawer', () => {
  it('offers the cashier the opening float and cash out, never the Owner deposit or drawing', async () => {
    renderDrawer(kasir, { [`GET ${DRAWER}`]: () => jsonResponse(drawerFixture()) });
    const kind = await screen.findByLabelText('Jenis');
    const options = within(kind).getAllByRole('option').map((option) => option.textContent);
    expect(options).toEqual(['Modal awal', 'Kas keluar']);
  });

  it('offers Finance the Owner deposit and drawing too', async () => {
    renderDrawer(finance, { [`GET ${DRAWER}`]: () => jsonResponse(drawerFixture()) });
    const kind = await screen.findByLabelText('Jenis');
    expect(within(kind).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Modal awal',
      'Kas keluar',
      'Setoran Owner',
      'Pengambilan Owner',
    ]);
  });

  it('records an entry with its reason and one Idempotency-Key', async () => {
    const user = userEvent.setup();
    const recorded = cashMovementFixture({ id: '80000000-0000-4000-8000-000000000002', kind: 'KAS_KELUAR', amount: '15000', reason: 'Beli es batu' });
    const api = renderDrawer(kasir, {
      [`GET ${DRAWER}`]: () => jsonResponse(drawerFixture()),
      [`POST ${DRAWER}`]: () => jsonResponse(recorded, { status: 201 }),
    });
    await user.selectOptions(await screen.findByLabelText('Jenis'), 'KAS_KELUAR');
    await user.type(screen.getByLabelText('Jumlah (Rp)'), '15.000');
    await user.type(screen.getByLabelText('Alasan'), 'Beli es batu');
    await user.click(screen.getByRole('button', { name: 'Catat' }));
    await screen.findByText('Kas keluar dicatat: Rp 15.000.');
    const body = lastBody(api, 'POST', DRAWER);
    expect(body).toEqual({ business_unit_id: kasir.business_units[0]!.id, kind: 'KAS_KELUAR', amount: '15000', reason: 'Beli es batu' });
    expect(schemaErrors('KopiCashIn', body)).toEqual([]);
    const post = api.calls.find((entry) => entry.method === 'POST' && entry.url.pathname === DRAWER);
    expect(new Headers(post?.init?.headers).get('Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('offers a reversal only for recorded entries of the day that the reader may reverse', async () => {
    const reversed = cashMovementFixture({
      id: '80000000-0000-4000-8000-000000000003',
      kind: 'KAS_KELUAR',
      amount: '5000',
      reason: 'Parkir',
      status: 'DIBALIK',
      reversed_by: 'x',
      reversed_at: '2026-12-20T04:00:00Z',
      reverse_reason: 'Salah catat',
    });
    const fromReceipt = cashMovementFixture({
      id: '80000000-0000-4000-8000-000000000004',
      kind: 'KAS_KELUAR',
      amount: '49000',
      reason: 'Penerimaan barang',
      source_type: 'RECEIPT',
      source_id: '90000000-0000-4000-8000-000000000001',
    });
    const deposit = cashMovementFixture({ id: '80000000-0000-4000-8000-000000000005', kind: 'SETORAN_OWNER', amount: '100000', reason: 'Tambah kembalian' });
    renderDrawer(kasir, { [`GET ${DRAWER}`]: () => jsonResponse(drawerFixture([cashMovementFixture(), reversed, fromReceipt, deposit])) });
    const rows = await screen.findAllByTestId('kopi-cash-row');
    expect(rows).toHaveLength(4);
    expect(within(rows[0]!).getByRole('button', { name: 'Balik' })).toBeInTheDocument();
    expect(within(rows[1]!).queryByRole('button', { name: 'Balik' })).toBeNull();
    expect(within(rows[1]!).getByText('Dibalik: Salah catat')).toBeInTheDocument();
    expect(within(rows[2]!).queryByRole('button', { name: 'Balik' })).toBeNull();
    expect(within(rows[2]!).getByText('Dari penerimaan barang (salah? Batalkan penerimaannya di Pembelian).')).toBeInTheDocument();
    // An Owner deposit is reversed by Finance or the Owner only.
    expect(within(rows[3]!).queryByRole('button', { name: 'Balik' })).toBeNull();
  });

  it('reverses an entry with a reason', async () => {
    const user = userEvent.setup();
    const reversed = cashMovementFixture({ status: 'DIBALIK', reversed_by: 'x', reversed_at: '2026-12-20T04:00:00Z', reverse_reason: 'Dobel' });
    let current = drawerFixture();
    const api = renderDrawer(kasir, {
      [`GET ${DRAWER}`]: () => jsonResponse(current),
      [`POST ${DRAWER}/${MOVEMENT_ID}/reverse`]: () => {
        current = drawerFixture([reversed]);
        return jsonResponse(reversed);
      },
    });
    const row = await screen.findByTestId('kopi-cash-row');
    await user.click(within(row).getByRole('button', { name: 'Balik' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'Balik entri' })).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Alasan pembalikan'), 'Dobel');
    await user.click(within(dialog).getByRole('button', { name: 'Balik entri' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(lastBody(api, 'POST', `${DRAWER}/${MOVEMENT_ID}/reverse`)).toEqual({ reason: 'Dobel' });
    expect(await screen.findByText('Dibalik: Dobel')).toBeInTheDocument();
  });

  it('tells a reader without kopi.cash.record that the drawer is not theirs', async () => {
    const viewer: Me = { ...kasir, business_units: [{ ...kasir.business_units[0]!, permissions: ['kopi.catalog.read'] }] };
    renderDrawer(viewer, {});
    expect(await screen.findByText('Kas laci terbuka bagi kasir, Finance dan Owner KOPI BUKA TUTUP.')).toBeInTheDocument();
  });
});
