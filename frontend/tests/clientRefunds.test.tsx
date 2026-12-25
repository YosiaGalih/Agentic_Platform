import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ProjectDetail } from '@/components/clients/ProjectDetail';
import { RefundsPage } from '@/components/clients/RefundsPage';
import { ReportsPage } from '@/components/clients/ReportsPage';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { jakartaToday, monthsBefore } from '@/lib/clientFormat';
import { setBlobSaverForTesting } from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import type { CashFlowReport, Me, PipelineReport, ReceivablesReport } from '@/lib/types';

import {
  CLIENT_ID,
  CLIENT_PROJECT_ID,
  clientProjectFixture,
  finance,
  INVOICE_ID,
  invoiceFixture,
  OWNER_REF,
  projectOwner,
  REFUND_ID,
  refundFixture,
  sales,
} from './clientFixtures';
import { BU, jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.hoisted(() => vi.fn());
const search = vi.hoisted(() => ({ value: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace: push }),
  usePathname: () => '/clients/refunds',
  useSearchParams: () => new URLSearchParams(search.value),
}));

type Routes = Parameters<typeof stubApi>[0];
const PROJECT = `/api/v1/client-projects/${CLIENT_PROJECT_ID}`;
const REFUNDS = '/api/v1/client-refunds';
const REPORTS = '/api/v1/client-reports';

function renderWith(me: Me, view: ReactNode, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}

function page(items: unknown[]) {
  return jsonResponse({ items, next_cursor: null });
}

function callsOf(api: ReturnType<typeof stubApi>, method: string, path: string) {
  return api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
}

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string, index = 0): Record<string, unknown> {
  const call = callsOf(api, method, path)[index];
  if (!call) {
    throw new Error(`no ${method} ${path} #${index}`);
  }
  return JSON.parse(String(call.init?.body)) as Record<string, unknown>;
}

function headerOf(api: ReturnType<typeof stubApi>, method: string, path: string, name: string, index = 0): string | undefined {
  const headers = callsOf(api, method, path)[index]?.init?.headers as Record<string, string> | undefined;
  return headers?.[name];
}

/** The lists a project page asks for besides the project itself. */
function projectLists(extra: Routes = {}): Routes {
  return {
    [`GET ${PROJECT}/overrides`]: () => jsonResponse({ items: [] }),
    'GET /api/v1/client-invoices': () => page([]),
    'GET /api/v1/client-payments': () => page([]),
    'GET /api/v1/client-quotes': () => page([]),
    [`GET ${REFUNDS}`]: () => page([]),
    ...extra,
  };
}

beforeEach(() => {
  search.value = '';
  push.mockReset();
  setCsrfToken('csrf-test-token');
});

afterEach(() => {
  setNavigateForTesting(null);
  setBlobSaverForTesting(null);
  vi.unstubAllGlobals();
});

describe('Cancelling a project', () => {
  it('names what cancelling does and starts on "Batal"', async () => {
    const api = renderWith(projectOwner, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      [`GET ${PROJECT}`]: () => jsonResponse(clientProjectFixture({ videos: [] })),
      ...projectLists(),
      [`POST ${PROJECT}/cancel`]: () => jsonResponse(clientProjectFixture({ videos: [], lifecycle: 'CANCELLED', cancelled_at: '2026-12-21T03:00:00Z' })),
    });
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Batalkan proyek…' }));
    const dialog = await screen.findByTestId('cancel-project-dialog');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    expect(dialog).toHaveTextContent('Invoice yang belum dibayar menjadi void');
    expect(dialog).toHaveTextContent('invoice yang sudah dibayar sebagian ditutup');
    expect(dialog).toHaveTextContent('Link pengiriman video proyek ini dicabut');
    expect(dialog).toHaveTextContent('DP yang sudah diterima tidak dikembalikan otomatis');

    const confirm = within(dialog).getByRole('button', { name: 'Batalkan proyek' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Alasan pembatalan'), 'Klien membatalkan kampanye.');
    await user.click(confirm);

    await waitFor(() => expect(callsOf(api, 'POST', `${PROJECT}/cancel`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${PROJECT}/cancel`);
    expect(body).toEqual({ reason: 'Klien membatalkan kampanye.' });
    expect(schemaErrors('ProjectCancel', body)).toEqual([]);
    expect(headerOf(api, 'POST', `${PROJECT}/cancel`, 'Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
    expect(await screen.findByRole('status')).toHaveTextContent('Proyek dibatalkan.');
  });

  it('shows the invoices as the cancellation left them', async () => {
    let cancelled = false;
    renderWith(projectOwner, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      [`GET ${PROJECT}`]: () => jsonResponse(clientProjectFixture({ videos: [] })),
      ...projectLists({
        'GET /api/v1/client-invoices': () => page([cancelled ? invoiceFixture({ state: 'VOID', void_reason: 'proyek dibatalkan' }) : invoiceFixture()]),
      }),
      [`POST ${PROJECT}/cancel`]: () => {
        cancelled = true;
        return jsonResponse(clientProjectFixture({ videos: [], lifecycle: 'CANCELLED', cancelled_at: '2026-12-21T03:00:00Z' }));
      },
    });
    const user = userEvent.setup();

    expect(within(await screen.findByTestId('invoice-row')).getByText('Belum dibayar')).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Batalkan proyek…' }));
    const dialog = await screen.findByTestId('cancel-project-dialog');
    await user.type(within(dialog).getByLabelText('Alasan pembatalan'), 'Klien membatalkan kampanye.');
    await user.click(within(dialog).getByRole('button', { name: 'Batalkan proyek' }));

    await waitFor(() => expect(within(screen.getByTestId('invoice-row')).getByText('Void')).toBeInTheDocument());
  });

  it('says a payment still waits for verification', async () => {
    renderWith(projectOwner, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      [`GET ${PROJECT}`]: () => jsonResponse(clientProjectFixture({ videos: [] })),
      ...projectLists(),
      [`POST ${PROJECT}/cancel`]: () => jsonResponse({ code: 'PAYMENT_PENDING', message: 'x', request_id: 'r' }, { status: 409 }),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Batalkan proyek…' }));
    const dialog = await screen.findByTestId('cancel-project-dialog');
    await user.type(within(dialog).getByLabelText('Alasan pembatalan'), 'Batal.');
    await user.click(within(dialog).getByRole('button', { name: 'Batalkan proyek' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Masih ada pembayaran yang menunggu verifikasi.');
  });

  it('offers no cancel to Sales', async () => {
    renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      [`GET ${PROJECT}`]: () => jsonResponse(clientProjectFixture({ videos: [] })),
      ...projectLists(),
    });
    await screen.findByText('Ringkasan');
    expect(screen.queryByRole('button', { name: 'Batalkan proyek…' })).not.toBeInTheDocument();
  });
});

describe('Refunds of a cancelled project', () => {
  const cancelled = () => clientProjectFixture({ videos: [], lifecycle: 'CANCELLED', cancelled_at: '2026-12-21T03:00:00Z' });

  it('asks for a refund with a string amount and shows how much may still be refunded', async () => {
    let attempts = 0;
    const api = renderWith(finance, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      [`GET ${PROJECT}`]: () => jsonResponse(cancelled()),
      ...projectLists(),
      [`POST ${REFUNDS}`]: () => {
        attempts += 1;
        return attempts === 1
          ? jsonResponse({ code: 'REFUND_EXCEEDS_PAID', message: 'x', request_id: 'r', details: { refundable: ['1000000'] } }, { status: 409 })
          : jsonResponse(refundFixture({ amount: '500000' }), { status: 201 });
      },
    });
    const user = userEvent.setup();

    const panel = await screen.findByTestId('refund-panel');
    await user.click(within(panel).getByRole('button', { name: 'Minta refund…' }));
    const dialog = await screen.findByTestId('refund-request-dialog');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    await user.type(within(dialog).getByLabelText('Jumlah refund (Rp)'), '1500000');
    await user.type(within(dialog).getByLabelText('Alasan refund'), 'Sebagian DP dikembalikan.');
    await user.click(within(dialog).getByRole('button', { name: 'Ajukan refund' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Jumlah refund melebihi uang yang diterima. Paling banyak Rp 1.000.000.');

    await user.clear(within(dialog).getByLabelText('Jumlah refund (Rp)'));
    await user.type(within(dialog).getByLabelText('Jumlah refund (Rp)'), '500.000');
    await user.click(within(dialog).getByRole('button', { name: 'Ajukan refund' }));
    await waitFor(() => expect(callsOf(api, 'POST', REFUNDS)).toHaveLength(2));
    const body = bodyOf(api, 'POST', REFUNDS, 1);
    expect(body).toEqual({ client_project_id: CLIENT_PROJECT_ID, amount: '500000', reason: 'Sebagian DP dikembalikan.' });
    expect(schemaErrors('RefundCreate', body)).toEqual([]);
    expect(headerOf(api, 'POST', REFUNDS, 'Idempotency-Key', 1)).toMatch(/^[0-9a-f-]{36}$/);
    expect(headerOf(api, 'POST', REFUNDS, 'Idempotency-Key', 1)).toBe(headerOf(api, 'POST', REFUNDS, 'Idempotency-Key', 0));
    expect(await screen.findByRole('status')).toHaveTextContent('Refund Rp 500.000 diajukan dan menunggu persetujuan Owner.');
  });

  it('refuses a refund amount with decimals instead of asking for a hundred times more', async () => {
    const api = renderWith(finance, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      [`GET ${PROJECT}`]: () => jsonResponse(cancelled()),
      ...projectLists(),
    });
    const user = userEvent.setup();

    await user.click(within(await screen.findByTestId('refund-panel')).getByRole('button', { name: 'Minta refund…' }));
    const dialog = await screen.findByTestId('refund-request-dialog');
    await user.type(within(dialog).getByLabelText('Jumlah refund (Rp)'), '500000.00');
    await user.type(within(dialog).getByLabelText('Alasan refund'), 'Sebagian DP dikembalikan.');
    await user.click(within(dialog).getByRole('button', { name: 'Ajukan refund' }));

    expect(await within(dialog).findByText('Tulis rupiah utuh tanpa desimal, misalnya 1500000 atau 1.500.000.')).toBeInTheDocument();
    expect(callsOf(api, 'POST', REFUNDS)).toHaveLength(0);
  });

  it('lists the refunds of a cancelled project and offers Sales no request', async () => {
    const api = renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      [`GET ${PROJECT}`]: () => jsonResponse(cancelled()),
      ...projectLists({ [`GET ${REFUNDS}`]: () => page([refundFixture({ status: 'COMPLETED', paid_on: '2026-12-20', bank_reference: 'TRF-R1' })]) }),
    });
    const row = await screen.findByTestId('refund-row');
    expect(row).toHaveTextContent('Rp 500.000');
    expect(row).toHaveTextContent('Selesai ditransfer');
    expect(screen.queryByRole('button', { name: 'Minta refund…' })).not.toBeInTheDocument();
    const [list] = callsOf(api, 'GET', REFUNDS);
    expect(list?.url.searchParams.get('client_project_id')).toBe(CLIENT_PROJECT_ID);
  });

  it('asks for no refunds of an open project', async () => {
    const api = renderWith(finance, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      [`GET ${PROJECT}`]: () => jsonResponse(clientProjectFixture({ videos: [] })),
      ...projectLists(),
    });
    await screen.findByText('Ringkasan');
    expect(screen.queryByTestId('refund-panel')).not.toBeInTheDocument();
    expect(callsOf(api, 'GET', REFUNDS)).toHaveLength(0);
  });
});

describe('RefundsPage', () => {
  it('lets the Owner approve a refund after a dialog that starts on "Batal"', async () => {
    const api = renderWith(projectOwner, <RefundsPage />, {
      [`GET ${REFUNDS}`]: () => page([refundFixture()]),
      [`POST ${REFUNDS}/${REFUND_ID}/approve`]: () => jsonResponse(refundFixture({ status: 'APPROVED', decided_by: OWNER_REF, decided_at: '2026-12-21T03:00:00Z' })),
    });
    const user = userEvent.setup();

    const row = await screen.findByTestId('refund-row');
    await user.click(within(row).getByRole('button', { name: 'Setujui…' }));
    const dialog = await screen.findByTestId('approve-refund-dialog');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    expect(dialog).toHaveTextContent('Rp 500.000');
    await user.click(within(dialog).getByRole('button', { name: 'Setujui refund' }));

    await waitFor(() => expect(callsOf(api, 'POST', `${REFUNDS}/${REFUND_ID}/approve`)).toHaveLength(1));
    expect(await screen.findByRole('status')).toHaveTextContent('Refund disetujui. Transfer dilakukan di luar aplikasi, lalu Finance mencatatnya.');
  });

  it('gives Finance no approval and records the transfer of an approved refund', async () => {
    const approved = refundFixture({ id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', status: 'APPROVED', decided_by: OWNER_REF, decided_at: '2026-12-20T03:00:00Z' });
    const api = renderWith(finance, <RefundsPage />, {
      [`GET ${REFUNDS}`]: () => page([refundFixture(), approved]),
      [`POST ${REFUNDS}/${approved.id}/complete`]: () => jsonResponse({ ...approved, status: 'COMPLETED', paid_on: '2026-12-21', bank_reference: 'TRF-R1' }),
    });
    const user = userEvent.setup();

    const rows = await screen.findAllByTestId('refund-row');
    expect(screen.queryByRole('button', { name: 'Setujui…' })).not.toBeInTheDocument();
    await user.click(within(rows[1]!).getByRole('button', { name: 'Catat transfer…' }));
    const dialog = await screen.findByTestId('complete-refund-dialog');
    await user.clear(within(dialog).getByLabelText('Tanggal transfer'));
    await user.type(within(dialog).getByLabelText('Tanggal transfer'), '2026-12-21');
    await user.type(within(dialog).getByLabelText('Referensi transfer bank'), 'TRF-R1');
    await user.click(within(dialog).getByRole('button', { name: 'Catat transfer' }));

    await waitFor(() => expect(callsOf(api, 'POST', `${REFUNDS}/${approved.id}/complete`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${REFUNDS}/${approved.id}/complete`);
    expect(body).toEqual({ paid_on: '2026-12-21', bank_reference: 'TRF-R1' });
    expect(schemaErrors('RefundComplete', body)).toEqual([]);
  });
});

describe('ReportsPage', () => {
  const receivables: ReceivablesReport = {
    business_unit_id: BU.client.id,
    as_of: '2026-12-21',
    rows: [
      {
        invoice_id: INVOICE_ID,
        number: 'INV/2026/0003',
        client: { id: CLIENT_ID, display_name: 'PT Nusantara Wisata' },
        due_on: '2026-11-01',
        days_overdue: 50,
        bucket: 'D31_60',
        outstanding: '2500000',
      },
    ],
    totals: { NOT_DUE: '0', D1_30: '0', D31_60: '2500000', D61_90: '0', D90_PLUS: '0', ALL: '2500000' },
    clients: [{ id: CLIENT_ID, display_name: 'PT Nusantara Wisata', outstanding: '2500000' }],
  };
  const cashFlow: CashFlowReport = {
    business_unit_id: BU.client.id,
    from_month: '2026-11',
    to_month: '2026-12',
    rows: [
      { month: '2026-11', cash_in: '9800000', withholding: '200000', withholding_without_ref: '200000', refunds: '0', net: '9800000' },
      { month: '2026-12', cash_in: '0', withholding: '0', withholding_without_ref: '0', refunds: '500000', net: '-500000' },
    ],
    totals: { cash_in: '9800000', withholding: '200000', withholding_without_ref: '200000', refunds: '500000', net: '9300000' },
  };
  const pipeline: PipelineReport = {
    business_unit_id: BU.client.id,
    from_month: '2026-11',
    to_month: '2026-12',
    rows: [{ month: '2026-12', status: 'ACCEPTED', count: 2, total: '25000000' }],
  };

  function reportRoutes(): Routes {
    return {
      [`GET ${REPORTS}/receivables`]: ({ url }) =>
        url.searchParams.get('format') === 'csv'
          ? new Response('number,outstanding\nINV/2026/0003,2500000\n', {
              status: 200,
              headers: { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="piutang-2026-12-21.csv"' },
            })
          : jsonResponse(receivables),
      [`GET ${REPORTS}/cash-flow`]: () => jsonResponse(cashFlow),
      [`GET ${REPORTS}/quote-pipeline`]: () => jsonResponse(pipeline),
    };
  }

  it('shows receivables by age, money in with PPh 23 apart and a negative net, and the pipeline', async () => {
    const api = renderWith(finance, <ReportsPage />, reportRoutes());

    const receivable = await screen.findByTestId('receivable-row');
    expect(receivable).toHaveTextContent('INV/2026/0003');
    expect(receivable).toHaveTextContent('31–60 hari');
    expect(screen.getByTestId('receivables-total')).toHaveTextContent('Rp 2.500.000');

    const months = await screen.findAllByTestId('cash-flow-row');
    expect(months).toHaveLength(2);
    expect(months[0]).toHaveTextContent('Rp 9.800.000');
    expect(months[0]).toHaveTextContent('Rp 200.000');
    expect(months[1]).toHaveTextContent('-Rp 500.000');
    expect(screen.getByTestId('cash-flow-total')).toHaveTextContent('Rp 9.300.000');

    expect(await screen.findByTestId('pipeline-row')).toHaveTextContent('Rp 25.000.000');

    const thisMonth = jakartaToday().slice(0, 7);
    const [cash] = callsOf(api, 'GET', `${REPORTS}/cash-flow`);
    expect(cash?.url.searchParams.get('to')).toBe(thisMonth);
    expect(cash?.url.searchParams.get('from')).toBe(monthsBefore(thisMonth, 5));
    expect(cash?.url.searchParams.get('business_unit_id')).toBe(BU.client.id);
  });

  it('downloads the receivables CSV under the name the server gives', async () => {
    const saved: Array<{ blob: Blob; filename: string }> = [];
    setBlobSaverForTesting((blob, filename) => saved.push({ blob, filename }));
    const api = renderWith(finance, <ReportsPage />, reportRoutes());
    const user = userEvent.setup();

    await screen.findByTestId('receivable-row');
    await user.click(screen.getByRole('button', { name: 'Unduh CSV piutang' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]?.filename).toBe('piutang-2026-12-21.csv');
    expect(callsOf(api, 'GET', `${REPORTS}/receivables`).some((call) => call.url.searchParams.get('format') === 'csv')).toBe(true);
  });

  it('shows Sales no report and asks for none', async () => {
    const api = renderWith(sales, <ReportsPage />, reportRoutes());
    expect(await screen.findByText(/Laporan terbuka bagi Finance dan Owner/)).toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.startsWith(REPORTS))).toBe(false);
  });
});
