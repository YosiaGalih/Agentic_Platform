import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ApproveQuoteDialog } from '@/components/clients/ApproveQuoteDialog';
import { QuoteDetail } from '@/components/clients/QuoteDetail';
import { QuoteList } from '@/components/clients/QuoteList';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { jakartaToday } from '@/lib/clientFormat';
import { setBlobSaverForTesting } from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import type { Me, Quote } from '@/lib/types';

import {
  administrator,
  CLIENT_ID,
  clientFixture,
  owner,
  pendingQuote,
  PROJECT_REF,
  QUOTE_HASH,
  QUOTE_ID,
  quoteFixture,
  quoteSummary,
  rateCardFixture,
  sales,
  SALES_PERMISSIONS,
} from './clientFixtures';
import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.hoisted(() => vi.fn());
const search = vi.hoisted(() => ({ value: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/clients/quotes',
  useSearchParams: () => new URLSearchParams(search.value),
}));

type Routes = Parameters<typeof stubApi>[0];
const QUOTES = '/api/v1/client-quotes';
const QUOTE = `${QUOTES}/${QUOTE_ID}`;
const CARDS = '/api/v1/client-rate-cards';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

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

function callOf(api: ReturnType<typeof stubApi>, method: string, path: string) {
  const call = api.calls.find((entry) => entry.method === method && entry.url.pathname === path);
  if (!call) {
    throw new Error(`no ${method} ${path}`);
  }
  return call;
}

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string): unknown {
  return JSON.parse(String(callOf(api, method, path).init?.body));
}

function headerOf(api: ReturnType<typeof stubApi>, method: string, path: string, name: string): string | undefined {
  const headers = callOf(api, method, path).init?.headers as Record<string, string> | undefined;
  return headers?.[name];
}

/** The quote after the API saved a version with three videos: the totals come from here, never the browser. */
function threeVideos(): Quote {
  const [line] = quoteFixture().current_version.lines;
  if (!line) {
    throw new Error('the fixture has a line');
  }
  return quoteFixture(
    { version: 2 },
    {
      subtotal: '4500000',
      discount_amount: '450000',
      total: '4050000',
      dp_amount: '2025000',
      final_amount: '2025000',
      video_count: 3,
      lines: [{ ...line, quantity: 3, line_total: '4500000' }],
    },
  );
}

const approved = () =>
  pendingQuote(
    { status: 'APPROVED', display_status: 'APPROVED', version: 3, versions: [
      { version_no: 2, state: 'CURRENT', total: '2700000', submitted_at: '2026-12-21T09:00:00Z', approved_at: '2026-12-21T10:00:00Z', has_pdf: true },
      { version_no: 1, state: 'SUPERSEDED', total: '3000000', submitted_at: null, approved_at: null, has_pdf: false },
    ] },
    { version_no: 2, approved_at: '2026-12-21T10:00:00Z', has_pdf: true },
  );

beforeEach(() => {
  search.value = '';
  window.history.replaceState(null, '', '/clients/quotes');
});

afterEach(() => {
  setCsrfToken(null);
  setNavigateForTesting(null);
  setBlobSaverForTesting(null);
  push.mockReset();
});

describe('quote editor', () => {
  it('shows totals only from the API: an edit marks them stale and "Simpan draf" brings the new ones', async () => {
    const user = userEvent.setup();
    const api = renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(quoteFixture()),
      [`GET ${CARDS}`]: () => page([rateCardFixture()]),
      [`POST ${QUOTE}/versions`]: () => jsonResponse(threeVideos()),
    });

    await user.click(await screen.findByRole('button', { name: 'Ubah penawaran' }));
    const totals = await screen.findByTestId('quote-totals');
    expect(totals).toHaveTextContent('Rp 2.700.000');
    const line = screen.getByTestId('quote-line');
    await user.clear(within(line).getByLabelText('Jumlah'));
    await user.type(within(line).getByLabelText('Jumlah'), '3');

    // The browser computes nothing: the old total stays, marked as not recomputed.
    expect(screen.getByTestId('quote-totals')).toHaveTextContent('Rp 2.700.000');
    expect(screen.getByTestId('quote-totals')).toHaveTextContent('Total belum dihitung ulang');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));

    await waitFor(() => expect(screen.getByTestId('quote-totals')).toHaveTextContent('Rp 4.050.000'));
    expect(screen.getByTestId('quote-totals')).not.toHaveTextContent('Total belum dihitung ulang');
    const body = bodyOf(api, 'POST', `${QUOTE}/versions`);
    expect(schemaErrors('QuoteVersionSave', body)).toEqual([]);
    expect(body).toEqual({
      expected_version: 1,
      title: 'Video promosi produk',
      scope: 'Dua video promosi.',
      exclusions: null,
      client_note: null,
      discount_percent: 10,
      dp_percent: 50,
      delivery_due: '2027-01-31',
      valid_until: '2027-01-04',
      lines: [{ item_code: 'VIDEO_30S', quantity: 3, revision_allowance: 2, target_video_id: null }],
    });
  });

  it('names a discount above the active rate card', async () => {
    const user = userEvent.setup();
    renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(quoteFixture()),
      [`GET ${CARDS}`]: () => page([rateCardFixture()]),
      [`POST ${QUOTE}/versions`]: () => jsonResponse({ code: 'DISCOUNT_ABOVE_POLICY', message: 'x', request_id: 'req-d' }, { status: 409 }),
    });

    await user.click(await screen.findByRole('button', { name: 'Ubah penawaran' }));
    expect(await screen.findByText(/Maksimal 20%/)).toBeInTheDocument();
    await user.clear(screen.getByLabelText('Diskon (%)'));
    await user.type(screen.getByLabelText('Diskon (%)'), '30');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));

    expect(await screen.findByText(/Diskon melebihi batas rate card aktif/)).toBeInTheDocument();
  });

  it('refuses a discount, DP or quantity that is not a whole number instead of saving another value', async () => {
    const user = userEvent.setup();
    const api = renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(quoteFixture()),
      [`GET ${CARDS}`]: () => page([rateCardFixture()]),
    });

    await user.click(await screen.findByRole('button', { name: 'Ubah penawaran' }));
    await user.clear(await screen.findByLabelText('Diskon (%)'));
    await user.type(screen.getByLabelText('Diskon (%)'), '10%');
    await user.clear(screen.getByLabelText('DP (%)'));
    await user.type(screen.getByLabelText('DP (%)'), '12,5');
    const line = screen.getByTestId('quote-line');
    await user.clear(within(line).getByLabelText('Jumlah'));
    await user.type(within(line).getByLabelText('Jumlah'), '2x');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));

    // Nothing is sent: "10%" is not quietly saved as 0 % (a full-price quote) nor "12,5" as the default DP.
    // The first refused field in the form (the line comes before the discount) takes the focus.
    await waitFor(() => expect(within(line).getByLabelText('Jumlah')).toHaveFocus());
    expect(screen.getByLabelText('Diskon (%)')).toHaveAccessibleDescription(/bilangan bulat/);
    expect(screen.getByLabelText('DP (%)')).toHaveAccessibleDescription(/bilangan bulat/);
    expect(within(line).getByLabelText('Jumlah')).toHaveAccessibleDescription(/bilangan bulat/);
    expect(api.calls.filter((call) => call.method === 'POST')).toEqual([]);
  });

  it('creates a quote for the client in the address with an idempotency key, then opens it', async () => {
    const user = userEvent.setup();
    search.value = `new=1&client=${CLIENT_ID}`;
    const api = renderWith(sales, <QuoteList />, {
      [`GET ${QUOTES}`]: () => page([]),
      [`GET ${CARDS}`]: () => page([rateCardFixture()]),
      [`GET /api/v1/clients/${CLIENT_ID}`]: () => jsonResponse(clientFixture()),
      [`POST ${QUOTES}`]: () => jsonResponse(quoteFixture(), { status: 201 }),
    });

    const editor = await screen.findByTestId('quote-editor');
    expect(await within(editor).findByText('PT Contoh Jaya')).toBeInTheDocument();
    await user.type(within(editor).getByLabelText('Judul penawaran'), 'Video promosi produk');
    const line = within(editor).getByTestId('quote-line');
    await user.selectOptions(within(line).getByLabelText('Item'), 'VIDEO_30S');
    await user.clear(within(line).getByLabelText('Jumlah'));
    await user.type(within(line).getByLabelText('Jumlah'), '2');
    fireEvent.change(within(editor).getByLabelText('Tenggat pengiriman'), { target: { value: '2027-01-31' } });
    expect(within(editor).getByText(/Total dihitung sistem setelah draf disimpan/)).toBeInTheDocument();
    await user.click(within(editor).getByRole('button', { name: 'Simpan draf' }));

    await waitFor(() => expect(push).toHaveBeenCalledWith(`/clients/quotes/${QUOTE_ID}`));
    const body = bodyOf(api, 'POST', QUOTES);
    expect(schemaErrors('QuoteCreate', body)).toEqual([]);
    expect(body).toEqual({
      kind: 'BASE',
      client_id: CLIENT_ID,
      title: 'Video promosi produk',
      scope: null,
      exclusions: null,
      client_note: null,
      discount_percent: 0,
      dp_percent: 50,
      delivery_due: '2027-01-31',
      valid_until: null,
      lines: [{ item_code: 'VIDEO_30S', quantity: 2, revision_allowance: 2, target_video_id: null }],
    });
    expect(headerOf(api, 'POST', QUOTES, 'Idempotency-Key')).toMatch(UUID);
  });

  it('submits a draft for approval with the version it shows', async () => {
    const user = userEvent.setup();
    const api = renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(quoteFixture()),
      [`POST ${QUOTE}/submit`]: () => jsonResponse(pendingQuote()),
    });

    await user.click(await screen.findByRole('button', { name: 'Ajukan persetujuan' }));

    expect(await screen.findByText('PNW/2026/0001')).toBeInTheDocument();
    expect(bodyOf(api, 'POST', `${QUOTE}/submit`)).toEqual({ expected_version: 1 });
  });
});

describe('quote approval', () => {
  it('shows the Owner the total, the videos and the bank account, focuses "Batal" and approves the hash', async () => {
    const user = userEvent.setup();
    const api = renderWith(owner, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(pendingQuote()),
      [`POST ${QUOTE}/approve`]: () => jsonResponse(approved()),
    });

    await user.click(await screen.findByRole('button', { name: 'Tinjau persetujuan' }));
    const dialog = screen.getByTestId('approve-quote-dialog');
    expect(dialog).toHaveTextContent('Rp 2.700.000');
    expect(dialog).toHaveTextContent('2 video');
    expect(dialog).toHaveTextContent('BCA');
    expect(dialog).toHaveTextContent('1234567890');
    expect(dialog).toHaveTextContent('KBT Studio');
    expect(dialog).toHaveTextContent('Video promosi 30 detik');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    await user.click(within(dialog).getByRole('button', { name: 'Setujui penawaran' }));

    await waitFor(() => expect(screen.queryByTestId('approve-quote-dialog')).not.toBeInTheDocument());
    const body = bodyOf(api, 'POST', `${QUOTE}/approve`);
    expect(schemaErrors('QuoteApprove', body)).toEqual([]);
    expect(body).toEqual({ payload_hash: QUOTE_HASH });
    expect(screen.getAllByText('Disetujui').length).toBeGreaterThan(0);
  });

  it('says why a quote submitted before a bank account change cannot be approved, and what helps', async () => {
    const user = userEvent.setup();
    renderWith(owner, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(pendingQuote()),
      [`POST ${QUOTE}/approve`]: () =>
        jsonResponse({ code: 'DOCUMENT_PROFILE_CHANGED', message: 'x', request_id: 'req-p' }, { status: 409 }),
    });

    await user.click(await screen.findByRole('button', { name: 'Tinjau persetujuan' }));
    const dialog = screen.getByTestId('approve-quote-dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Setujui penawaran' }));

    // Not "reload and check again": a reload shows the same old account. Rejecting or a new version helps.
    expect(await within(dialog).findByText(/rekening atau profil dokumen sudah diganti/i)).toHaveTextContent(/versi baru/);
    expect(within(dialog).getByRole('button', { name: /Tolak penawaran/ })).toBeEnabled();
  });

  it('reopens the dialog from the address after the step-up sign-in', async () => {
    search.value = 'approve=1';
    renderWith(owner, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(pendingQuote()),
    });

    const dialog = await screen.findByTestId('approve-quote-dialog');
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus());
  });

  it('rejects with a reason', async () => {
    const user = userEvent.setup();
    const api = renderWith(owner, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(pendingQuote()),
      [`POST ${QUOTE}/reject`]: () => jsonResponse(pendingQuote({ status: 'REJECTED', display_status: 'REJECTED', version: 3 })),
    });

    await user.click(await screen.findByRole('button', { name: 'Tinjau persetujuan' }));
    await user.click(screen.getByRole('button', { name: 'Tolak penawaran…' }));
    await user.type(screen.getByLabelText('Alasan penolakan'), 'Harga paket salah');
    await user.click(screen.getByRole('button', { name: 'Kirim penolakan' }));

    await waitFor(() => expect(api.calls.some((call) => call.url.pathname === `${QUOTE}/reject`)).toBe(true));
    const body = bodyOf(api, 'POST', `${QUOTE}/reject`);
    expect(schemaErrors('QuoteReject', body)).toEqual([]);
    expect(body).toEqual({ reason: 'Harga paket salah' });
  });

  it('gives Sales no way to approve', async () => {
    renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(pendingQuote()),
    });

    expect(await screen.findByText('PNW/2026/0001')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tinjau persetujuan' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Setujui penawaran' })).not.toBeInTheDocument();
  });

  it('hides the approval from an approver who is not the Owner and submitted the quote', async () => {
    const user = userEvent.setup();
    const approver = makeMe({
      ...sales,
      business_units: [unit(BU.client, [...SALES_PERMISSIONS, 'clients.quotes.approve'])],
    });
    renderWith(approver, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(pendingQuote()),
    });

    await user.click(await screen.findByRole('button', { name: 'Tinjau persetujuan' }));
    const dialog = screen.getByTestId('approve-quote-dialog');
    expect(within(dialog).queryByRole('button', { name: 'Setujui penawaran' })).not.toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Tolak penawaran…' })).toBeInTheDocument();
    expect(dialog).toHaveTextContent('Ini penawaran yang Anda ajukan sendiri');
  });

  it('keeps the approve button out of the dialog when it is the reader\u2019s own request', () => {
    stubApi({});
    render(<ApproveQuoteDialog quote={pendingQuote()} ownRequest onCancel={() => undefined} onDecided={() => undefined} />);

    expect(screen.queryByRole('button', { name: 'Setujui penawaran' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Batal' })).toHaveFocus();
  });
});

describe('sending and the client answer', () => {
  it('marks an approved quote as sent with the channel and the Jakarta date', async () => {
    const user = userEvent.setup();
    const api = renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(approved()),
      [`POST ${QUOTE}/mark-sent`]: () => jsonResponse({ ...approved(), status: 'SENT', display_status: 'SENT', version: 4 }),
    });

    await user.click(await screen.findByRole('button', { name: 'Tandai terkirim' }));
    const dialog = screen.getByTestId('mark-sent-dialog');
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    await user.selectOptions(within(dialog).getByLabelText('Saluran'), 'EMAIL');
    await user.click(within(dialog).getByRole('button', { name: 'Simpan status terkirim' }));

    await waitFor(() => expect(screen.queryByTestId('mark-sent-dialog')).not.toBeInTheDocument());
    const body = bodyOf(api, 'POST', `${QUOTE}/mark-sent`);
    expect(schemaErrors('QuoteSend', body)).toEqual([]);
    expect(body).toEqual({ expected_version: 3, channel: 'EMAIL', sent_on: jakartaToday() });
  });

  it('records the acceptance once, and shows the client project it opened', async () => {
    const user = userEvent.setup();
    const sent = { ...approved(), status: 'SENT' as const, display_status: 'SENT' as const, version: 4 };
    const api = renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(sent),
      [`POST ${QUOTE}/accept`]: () => jsonResponse({ ...sent, status: 'ACCEPTED', display_status: 'ACCEPTED', version: 5, project: PROJECT_REF }),
    });

    await user.click(await screen.findByRole('button', { name: 'Catat jawaban klien' }));
    const dialog = screen.getByTestId('client-response-dialog');
    expect(dialog).toHaveTextContent('Versi 2');
    await user.click(within(dialog).getByRole('button', { name: 'Simpan jawaban' }));

    expect(await screen.findByText('PNW-2026-0001')).toBeInTheDocument();
    expect(screen.getAllByText('Diterima klien').length).toBeGreaterThan(0);
    const body = bodyOf(api, 'POST', `${QUOTE}/accept`);
    expect(schemaErrors('QuoteAccept', body)).toEqual([]);
    expect(body).toEqual({ version_no: 2, accepted_on: jakartaToday(), channel: 'WHATSAPP', note: null, proof_file_id: null });
    expect(headerOf(api, 'POST', `${QUOTE}/accept`, 'Idempotency-Key')).toMatch(UUID);
  });

  it('records a decline with the client note', async () => {
    const user = userEvent.setup();
    const sent = { ...approved(), status: 'SENT' as const, display_status: 'SENT' as const, version: 4 };
    const api = renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(sent),
      [`POST ${QUOTE}/decline`]: () => jsonResponse({ ...sent, status: 'DECLINED', display_status: 'DECLINED', version: 5 }),
    });

    await user.click(await screen.findByRole('button', { name: 'Catat jawaban klien' }));
    const dialog = screen.getByTestId('client-response-dialog');
    await user.click(within(dialog).getByLabelText('Klien menolak'));
    await user.type(within(dialog).getByLabelText('Catatan'), 'Anggaran belum ada');
    await user.click(within(dialog).getByRole('button', { name: 'Simpan jawaban' }));

    await waitFor(() => expect(api.calls.some((call) => call.url.pathname === `${QUOTE}/decline`)).toBe(true));
    const body = bodyOf(api, 'POST', `${QUOTE}/decline`);
    expect(schemaErrors('QuoteDecline', body)).toEqual([]);
    expect(body).toEqual({ version_no: 2, declined_on: jakartaToday(), channel: 'WHATSAPP', note: 'Anggaran belum ada', proof_file_id: null });
  });

  it('downloads the PDF of a version without leaving the page', async () => {
    const user = userEvent.setup();
    const saved: Array<{ filename: string }> = [];
    setBlobSaverForTesting((_blob, filename) => saved.push({ filename }));
    const api = renderWith(sales, <QuoteDetail quoteId={QUOTE_ID} />, {
      [`GET ${QUOTE}`]: () => jsonResponse(approved()),
      [`GET ${QUOTE}/pdf`]: () =>
        new Response('%PDF-1.4', {
          headers: { 'content-type': 'application/pdf', 'content-disposition': 'attachment; filename="PNW-2026-0001-v2.pdf"' },
        }),
    });

    const [newest, oldest, ...rest] = await screen.findAllByTestId('quote-version');
    expect(rest).toHaveLength(0);
    expect(within(oldest as HTMLElement).queryByRole('button', { name: /Unduh PDF/ })).not.toBeInTheDocument();
    await user.click(within(newest as HTMLElement).getByRole('button', { name: 'Unduh PDF v2' }));

    await waitFor(() => expect(saved).toEqual([{ filename: 'PNW-2026-0001-v2.pdf' }]));
    expect(callOf(api, 'GET', `${QUOTE}/pdf`).url.searchParams.get('version_no')).toBe('2');
  });
});

describe('quote list', () => {
  it('lists quotes per status for Sales', async () => {
    const user = userEvent.setup();
    const api = renderWith(sales, <QuoteList />, {
      [`GET ${QUOTES}`]: () => page([quoteSummary(pendingQuote())]),
    });

    const row = await screen.findByTestId('quote-row');
    expect(row).toHaveTextContent('PNW/2026/0001');
    expect(row).toHaveTextContent('Menunggu persetujuan');
    expect(row).toHaveTextContent('Rp 2.700.000');
    await user.selectOptions(screen.getByLabelText('Status penawaran'), 'PENDING_APPROVAL');

    await waitFor(() =>
      expect(api.calls.some((call) => call.url.pathname === QUOTES && call.url.searchParams.get('status') === 'PENDING_APPROVAL')).toBe(true),
    );
    expect(api.calls.find((call) => call.url.pathname === QUOTES)?.url.searchParams.get('business_unit_id')).toBe(BU.client.id);
  });

  it('is closed to the Administrator, who reads client names only', async () => {
    renderWith(administrator, <QuoteList />, {});

    expect(await screen.findByRole('alert')).toHaveTextContent('Akses ditolak');
  });
});
