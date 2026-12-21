import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { InvoiceList } from '@/components/clients/InvoiceList';
import { PaymentsPage } from '@/components/clients/PaymentsPage';
import { ProjectDetail } from '@/components/clients/ProjectDetail';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import {
  CLIENT_PROJECT_ID,
  clientProjectFixture,
  FILE_ID,
  finance,
  FINANCE_REF,
  INVOICE_ID,
  invoiceFixture,
  PAYMENT_ID,
  paymentFixture,
  projectOwner,
  QUOTE_ID,
  quoteFixture,
  quoteSummary,
  receiptFixture,
  sales,
  videoFixture,
} from './clientFixtures';
import { BU, jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.hoisted(() => vi.fn());
const search = vi.hoisted(() => ({ value: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace: push }),
  usePathname: () => '/clients/payments',
  useSearchParams: () => new URLSearchParams(search.value),
}));

type Routes = Parameters<typeof stubApi>[0];
const INVOICES = '/api/v1/client-invoices';
const PAYMENTS = '/api/v1/client-payments';
const RECEIPTS = '/api/v1/client-receipts';
const FILES = '/api/v1/client-document-files';
const PROJECT = `/api/v1/client-projects/${CLIENT_PROJECT_ID}`;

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

/** The payments page asks for three lists of the same path; the answer follows the query. */
function paymentLists({ pending = [], missing = [], all = [] }: { pending?: unknown[]; missing?: unknown[]; all?: unknown[] }) {
  return ({ url }: { url: URL }) => {
    if (url.searchParams.get('withholding_ref_missing') === 'true') {
      return page(missing);
    }
    if (url.searchParams.get('status') === 'PENDING_VERIFICATION') {
      return page(pending);
    }
    return page(all);
  };
}

beforeEach(() => {
  search.value = '';
  push.mockReset();
  setCsrfToken('csrf-test-token');
});

afterEach(() => {
  setNavigateForTesting(null);
  vi.unstubAllGlobals();
});

describe('InvoiceList and the payment form', () => {
  it('records cash and PPh 23 as strings of whole rupiah and shows what the API says was paid', async () => {
    const invoice = invoiceFixture({ kind: 'FINAL', number: 'INV/2026/0002', amount: '10000000', outstanding: '10000000' });
    const recorded = paymentFixture({
      invoice: { id: INVOICE_ID, number: 'INV/2026/0002', kind: 'FINAL' },
      cash_amount: '9800000',
      withholding_amount: '200000',
      applied_amount: '10000000',
    });
    const api = renderWith(sales, <InvoiceList />, {
      [`GET ${INVOICES}`]: () => page([invoice]),
      [`POST ${FILES}`]: () => jsonResponse({ id: FILE_ID, purpose: 'PAYMENT_PROOF', scan_status: 'SCANNING' }, { status: 201 }),
      [`POST ${PAYMENTS}`]: () => jsonResponse(recorded, { status: 201 }),
    });
    const user = userEvent.setup();

    const row = await screen.findByTestId('invoice-row');
    await user.click(within(row).getByRole('button', { name: 'Catat pembayaran' }));
    const dialog = await screen.findByTestId('record-payment-dialog');
    await user.type(within(dialog).getByLabelText('Uang diterima (Rp)'), '9800000');
    await user.clear(within(dialog).getByLabelText('PPh 23 dipotong (Rp)'));
    await user.type(within(dialog).getByLabelText('PPh 23 dipotong (Rp)'), '200000');
    await user.upload(within(dialog).getByLabelText('Bukti transfer (opsional)'), new File(['%PDF-1.4'], 'bukti.pdf', { type: 'application/pdf' }));
    await user.click(within(dialog).getByRole('button', { name: 'Simpan pembayaran' }));

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Pembayaran untuk INV/2026/0002 tercatat dan menunggu verifikasi Finance. Lunas dengan Rp 10.000.000 (uang Rp 9.800.000 + PPh 23 Rp 200.000).',
    );
    const body = bodyOf(api, 'POST', PAYMENTS);
    expect(body).toMatchObject({ invoice_id: INVOICE_ID, cash_amount: '9800000', withholding_amount: '200000', payment_proof_file_id: FILE_ID });
    expect(typeof body.cash_amount).toBe('string');
    expect(schemaErrors('PaymentCreate', body)).toEqual([]);
    expect(headerOf(api, 'POST', PAYMENTS, 'Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
    const [upload] = callsOf(api, 'POST', FILES);
    expect(upload?.url.searchParams.get('purpose')).toBe('PAYMENT_PROOF');
    expect(upload?.url.searchParams.get('business_unit_id')).toBe(BU.client.id);
    expect((upload?.init?.headers as Record<string, string>)['Content-Type']).toBe('application/octet-stream');
  });

  it('offers no payment on a paid or void invoice', async () => {
    renderWith(sales, <InvoiceList />, {
      [`GET ${INVOICES}`]: () => page([invoiceFixture({ payment_status: 'PAID', outstanding: '0', paid_amount: '1500000' })]),
    });
    const row = await screen.findByTestId('invoice-row');
    expect(within(row).getByText('Lunas')).toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: 'Catat pembayaran' })).not.toBeInTheDocument();
  });
});

describe('PaymentsPage', () => {
  it('warns when the PPh 23 matches neither 2 % nor 4 % and needs the bank reference', async () => {
    const odd = paymentFixture({
      cash_amount: '9850000',
      withholding_amount: '150000',
      applied_amount: '10000000',
      withholding_reference: { two_percent: '200000', four_percent: '400000', matches: false },
    });
    const api = renderWith(finance, <PaymentsPage />, {
      [`GET ${PAYMENTS}`]: paymentLists({ pending: [odd] }),
      [`GET ${RECEIPTS}`]: () => page([]),
      [`POST ${PAYMENTS}/${PAYMENT_ID}/verify`]: () => jsonResponse({ ...odd, status: 'VERIFIED' }),
    });
    const user = userEvent.setup();

    const row = await screen.findByTestId('pending-payment-row');
    await user.click(within(row).getByRole('button', { name: 'Verifikasi…' }));
    const dialog = await screen.findByTestId('verify-payment-dialog');
    expect(within(dialog).getByTestId('withholding-warning')).toHaveTextContent(
      'PPh 23 yang dipotong (Rp 150.000) tidak sama dengan 2 % (Rp 200.000) atau 4 % (Rp 400.000)',
    );
    const verify = within(dialog).getByRole('button', { name: 'Verifikasi pembayaran' });
    expect(verify).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Referensi mutasi bank/kas'), 'TRF-77');
    await user.click(verify);
    await waitFor(() => expect(callsOf(api, 'POST', `${PAYMENTS}/${PAYMENT_ID}/verify`)).toHaveLength(1));
    expect(bodyOf(api, 'POST', `${PAYMENTS}/${PAYMENT_ID}/verify`)).toEqual({ bank_reference: 'TRF-77' });
  });

  it('starts the verify dialog on "Batal"', async () => {
    renderWith(finance, <PaymentsPage />, {
      [`GET ${PAYMENTS}`]: paymentLists({ pending: [paymentFixture()] }),
      [`GET ${RECEIPTS}`]: () => page([]),
    });
    const user = userEvent.setup();
    await user.click(within(await screen.findByTestId('pending-payment-row')).getByRole('button', { name: 'Verifikasi…' }));
    const dialog = await screen.findByTestId('verify-payment-dialog');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
  });

  it('hides the verify button from the person who recorded the payment, except the Owner', async () => {
    const ownEntry = paymentFixture({ recorded_by: FINANCE_REF });
    renderWith(finance, <PaymentsPage />, {
      [`GET ${PAYMENTS}`]: paymentLists({ pending: [ownEntry] }),
      [`GET ${RECEIPTS}`]: () => page([]),
    });
    const row = await screen.findByTestId('pending-payment-row');
    expect(within(row).queryByRole('button', { name: 'Verifikasi…' })).not.toBeInTheDocument();
    expect(within(row).getByText('Anda yang mencatat; orang lain yang memverifikasi.')).toBeInTheDocument();
  });

  it('lets the global Owner verify an entry they recorded', async () => {
    const ownEntry = paymentFixture({ recorded_by: { id: projectOwner.user.id, display_name: 'Owner Demo' } });
    renderWith(projectOwner, <PaymentsPage />, {
      [`GET ${PAYMENTS}`]: paymentLists({ pending: [ownEntry] }),
      [`GET ${RECEIPTS}`]: () => page([]),
    });
    const row = await screen.findByTestId('pending-payment-row');
    expect(within(row).getByRole('button', { name: 'Verifikasi…' })).toBeInTheDocument();
  });

  it('names the other invoices of a reused bank reference and verifies again only when confirmed', async () => {
    let attempts = 0;
    const api = renderWith(finance, <PaymentsPage />, {
      [`GET ${PAYMENTS}`]: paymentLists({ pending: [paymentFixture()] }),
      [`GET ${RECEIPTS}`]: () => page([]),
      [`POST ${PAYMENTS}/${PAYMENT_ID}/verify`]: () => {
        attempts += 1;
        return attempts === 1
          ? jsonResponse(
              { code: 'DUPLICATE_BANK_REFERENCE', message: 'x', request_id: 'r', details: { invoice_numbers: ['INV/2026/0007', 'INV/2026/0009'] } },
              { status: 409 },
            )
          : jsonResponse(paymentFixture({ status: 'VERIFIED', receipt: { id: 'r1', number: 'KWT/2026/0001', status: 'ISSUED' } }));
      },
    });
    const user = userEvent.setup();
    await user.click(within(await screen.findByTestId('pending-payment-row')).getByRole('button', { name: 'Verifikasi…' }));
    const dialog = await screen.findByTestId('verify-payment-dialog');
    await user.type(within(dialog).getByLabelText('Referensi mutasi bank/kas'), 'TRF-1');
    await user.click(within(dialog).getByRole('button', { name: 'Verifikasi pembayaran' }));

    const confirm = await within(dialog).findByRole('alertdialog');
    expect(confirm).toHaveTextContent('Referensi TRF-1 sudah dipakai untuk INV/2026/0007, INV/2026/0009.');
    await user.click(within(confirm).getByRole('button', { name: 'Tetap verifikasi' }));

    await waitFor(() => expect(callsOf(api, 'POST', `${PAYMENTS}/${PAYMENT_ID}/verify`)).toHaveLength(2));
    const second = bodyOf(api, 'POST', `${PAYMENTS}/${PAYMENT_ID}/verify`, 1);
    expect(second).toEqual({ bank_reference: 'TRF-1', acknowledge_duplicate_reference: true });
    expect(schemaErrors('PaymentVerify', second)).toEqual([]);
    expect(await screen.findByRole('status')).toHaveTextContent('Pembayaran terverifikasi. Kwitansi KWT/2026/0001 terbit.');
  });

  it('lists the verified payments still waiting for their withholding slip, for Finance only', async () => {
    const missing = paymentFixture({ status: 'VERIFIED', withholding_amount: '200000', invoice: { id: INVOICE_ID, number: 'INV/2026/0002', kind: 'FINAL' } });
    const api = renderWith(finance, <PaymentsPage />, {
      [`GET ${PAYMENTS}`]: paymentLists({ missing: [missing] }),
      [`GET ${RECEIPTS}`]: () => page([receiptFixture()]),
      [`POST ${PAYMENTS}/${PAYMENT_ID}/withholding-ref`]: () => jsonResponse({ ...missing, withholding_ref: 'BP-9' }),
    });
    const user = userEvent.setup();

    const row = await screen.findByTestId('missing-slip-row');
    expect(row).toHaveTextContent('INV/2026/0002');
    expect(row).toHaveTextContent('Rp 200.000');
    const query = callsOf(api, 'GET', PAYMENTS).find((call) => call.url.searchParams.get('withholding_ref_missing') === 'true');
    expect(query?.url.searchParams.get('status')).toBe('VERIFIED');

    await user.click(within(row).getByRole('button', { name: 'Tambah nomor bukti potong' }));
    const dialog = await screen.findByTestId('withholding-ref-dialog');
    await user.type(within(dialog).getByLabelText('Nomor bukti potong'), 'BP-9');
    await user.click(within(dialog).getByRole('button', { name: 'Simpan' }));
    await waitFor(() => expect(callsOf(api, 'POST', `${PAYMENTS}/${PAYMENT_ID}/withholding-ref`)).toHaveLength(1));
    expect(bodyOf(api, 'POST', `${PAYMENTS}/${PAYMENT_ID}/withholding-ref`)).toEqual({ withholding_ref: 'BP-9' });
  });

  it('shows Sales no verification queue and no slip list', async () => {
    const api = renderWith(sales, <PaymentsPage />, {
      [`GET ${PAYMENTS}`]: paymentLists({ all: [paymentFixture()] }),
      [`GET ${RECEIPTS}`]: () => page([]),
    });
    await screen.findByTestId('payment-row');
    expect(screen.queryByTestId('missing-slips')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Verifikasi…' })).not.toBeInTheDocument();
    expect(callsOf(api, 'GET', PAYMENTS).some((call) => call.url.searchParams.get('withholding_ref_missing') === 'true')).toBe(false);
  });
});

describe('ProjectDetail money panel', () => {
  function projectRoutes(invoices: unknown[]): Routes {
    const base = quoteFixture({ status: 'ACCEPTED', number: 'PNW/2026/0001' });
    return {
      [`GET ${PROJECT}`]: () =>
        jsonResponse(clientProjectFixture({ stage: 'REVIEW', video_stages: { REVIEW: 1 }, videos: [videoFixture({ stage: 'REVIEW' })] })),
      [`GET ${PROJECT}/overrides`]: () => jsonResponse({ items: [] }),
      [`GET /api/v1/client-projects/${CLIENT_PROJECT_ID}/videos/${videoFixture().id}/previews`]: () => jsonResponse({ items: [] }),
      [`GET ${INVOICES}`]: () => page(invoices),
      [`GET ${PAYMENTS}`]: () => page([]),
      'GET /api/v1/client-quotes': () => page([quoteSummary(base)]),
      [`POST ${INVOICES}`]: () => jsonResponse(invoiceFixture({ kind: 'FINAL', number: 'INV/2026/0002' }), { status: 201 }),
    };
  }

  it('suggests the final invoice once the first video is in review and none was issued', async () => {
    const api = renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, projectRoutes([invoiceFixture({ payment_status: 'PAID' })]));
    const user = userEvent.setup();

    const suggestion = await screen.findByTestId('final-invoice-suggestion');
    expect(suggestion).toHaveTextContent('Video pertama sudah masuk review');
    await user.click(within(suggestion).getByRole('button', { name: 'Terbitkan invoice pelunasan' }));
    const dialog = await screen.findByTestId('issue-invoice-dialog');
    expect(within(dialog).getByLabelText('Jatuh tempo (hari setelah terbit)')).toHaveValue(7);
    await user.click(within(dialog).getByRole('button', { name: 'Terbitkan invoice' }));

    await waitFor(() => expect(callsOf(api, 'POST', INVOICES)).toHaveLength(1));
    const body = bodyOf(api, 'POST', INVOICES);
    expect(body).toEqual({ quote_id: QUOTE_ID, kind: 'FINAL', due_in_days: 7 });
    expect(schemaErrors('InvoiceCreate', body)).toEqual([]);
    expect(headerOf(api, 'POST', INVOICES, 'Idempotency-Key')).toBeTruthy();
  });

  it('makes no suggestion once a final invoice exists', async () => {
    renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, projectRoutes([invoiceFixture(), invoiceFixture({ id: 'x', kind: 'FINAL', number: 'INV/2026/0002' })]));
    await screen.findAllByTestId('invoice-row');
    expect(screen.queryByTestId('final-invoice-suggestion')).not.toBeInTheDocument();
  });
});
