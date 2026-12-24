import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { RefundList } from '@/components/kopi/RefundList';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import { jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { kasir, KOPI, kopiOwner, ORDER_ID, REFUND_ID, refundFixture, refundListBody } from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/kopi/refunds',
  useSearchParams: () => new URLSearchParams(''),
}));

type Routes = Parameters<typeof stubApi>[0];
type Api = ReturnType<typeof stubApi>;

const REFUND = `${KOPI}/refunds/${REFUND_ID}`;

function renderList(me: Me, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <RefundList />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function callsTo(api: Api, method: string, path: string) {
  return api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
}

function bodyOf(api: Api, method: string, path: string): unknown {
  const call = callsTo(api, method, path).at(-1);
  return call?.init?.body === undefined ? undefined : JSON.parse(String(call.init.body));
}

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
  setNavigateForTesting(null);
});

describe('RefundList', () => {
  it('lists the refunds waiting for a decision, linked to their order', async () => {
    const api = renderList(kasir, { [`GET ${KOPI}/refunds`]: () => jsonResponse(refundListBody([refundFixture()])) });
    const row = await screen.findByTestId('kopi-refund-row');
    expect(within(row).getByRole('link', { name: 'PSN/20261220/0001' })).toHaveAttribute('href', `/kopi/orders/${ORDER_ID}`);
    expect(within(row).getByText('Rp 33.000')).toBeInTheDocument();
    expect(within(row).getByText('Menunggu persetujuan')).toBeInTheDocument();
    expect(within(row).getByText('Alasan: Minuman tumpah')).toBeInTheDocument();
    expect(callsTo(api, 'GET', `${KOPI}/refunds`)[0]?.url.searchParams.get('status')).toBe('REQUESTED');
    // The kasir asks for refunds and cancels them; only the Owner decides.
    expect(within(row).queryByRole('button', { name: 'Setujui refund' })).not.toBeInTheDocument();
    expect(within(row).getByRole('button', { name: 'Batalkan' })).toBeInTheDocument();
  });

  it('lets the Owner approve a request (the API asks for the fresh MFA)', async () => {
    const api = renderList(kopiOwner, {
      [`GET ${KOPI}/refunds`]: () => jsonResponse(refundListBody([refundFixture()])),
      [`POST ${REFUND}/approve`]: () => jsonResponse(refundFixture({ status: 'APPROVED' })),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Setujui refund' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${REFUND}/approve`)).toHaveLength(1));
    expect(schemaErrors('KopiRefundApproveIn', bodyOf(api, 'POST', `${REFUND}/approve`))).toEqual([]);
    await waitFor(() => expect(callsTo(api, 'GET', `${KOPI}/refunds`).length).toBeGreaterThan(1));
  });

  it('needs a reason to reject', async () => {
    const api = renderList(kopiOwner, {
      [`GET ${KOPI}/refunds`]: () => jsonResponse(refundListBody([refundFixture()])),
      [`POST ${REFUND}/reject`]: () => jsonResponse(refundFixture({ status: 'REJECTED', decision_reason: 'Tidak sesuai' })),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Tolak' }));
    const submit = screen.getByRole('button', { name: 'Tolak refund' });
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Alasan penolakan'), 'Tidak sesuai');
    await userEvent.click(submit);
    await waitFor(() => expect(callsTo(api, 'POST', `${REFUND}/reject`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${REFUND}/reject`);
    expect(body).toEqual({ reason: 'Tidak sesuai' });
    expect(schemaErrors('KopiRefundRejectIn', body)).toEqual([]);
  });

  it('records an approved transfer refund as paid with its bank reference', async () => {
    const approved = refundFixture({ status: 'APPROVED', method: 'TRANSFER', decided_by: 'x', decided_at: '2026-12-20T04:00:00Z' });
    const api = renderList(kasir, {
      [`GET ${KOPI}/refunds`]: () => jsonResponse(refundListBody([approved])),
      [`POST ${REFUND}/complete`]: () => jsonResponse({ ...approved, status: 'COMPLETED', reference: 'TRF-1' }),
    });
    await userEvent.selectOptions(await screen.findByLabelText('Status'), 'APPROVED');
    expect(within(await screen.findByTestId('kopi-refund-row')).getByText('Disetujui, belum dibayar')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Sudah dibayar' }));
    const submit = screen.getByRole('button', { name: 'Catat sudah dibayar' });
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Referensi pembayaran'), 'TRF-1');
    await userEvent.click(submit);
    await waitFor(() => expect(callsTo(api, 'POST', `${REFUND}/complete`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${REFUND}/complete`);
    expect(body).toEqual({ reference: 'TRF-1' });
    expect(schemaErrors('KopiRefundCompleteIn', body)).toEqual([]);
  });

  it('lets the global Owner decide a request of their own (the API audits it as own_request)', async () => {
    const own = refundFixture({ requested_by: kopiOwner.user.id });
    renderList(kopiOwner, { [`GET ${KOPI}/refunds`]: () => jsonResponse(refundListBody([own])) });
    expect(await screen.findByRole('button', { name: 'Setujui refund' })).toBeInTheDocument();
  });

  it('cancels a request with a reason', async () => {
    const api = renderList(kasir, {
      [`GET ${KOPI}/refunds`]: () => jsonResponse(refundListBody([refundFixture()])),
      [`POST ${REFUND}/cancel`]: () => jsonResponse(refundFixture({ status: 'CANCELLED', cancel_reason: 'Salah input' })),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Batalkan' }));
    await userEvent.type(screen.getByLabelText('Alasan pembatalan refund'), 'Salah input');
    await userEvent.click(screen.getByRole('button', { name: 'Batalkan refund' }));
    await waitFor(() => expect(callsTo(api, 'POST', `${REFUND}/cancel`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${REFUND}/cancel`);
    expect(body).toEqual({ reason: 'Salah input' });
    expect(schemaErrors('KopiRefundCancelIn', body)).toEqual([]);
  });
});
