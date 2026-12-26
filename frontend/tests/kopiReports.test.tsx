import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { KopiPayouts } from '@/components/kopi/KopiPayouts';
import { KopiReports } from '@/components/kopi/KopiReports';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { GROSS_PROFIT_NOTE } from '@/lib/kopiFormat';
import { setBlobSaverForTesting } from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import { jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import {
  channelFixture,
  dailyReportFixture,
  drawerFixture,
  finance,
  kasir,
  KOPI,
  kopiSettingsFixture,
  langsung,
  MARKETPLACE_ID,
  ORDER_ID,
  payoutFixture,
  periodReportFixture,
  TODAY,
} from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/kopi/reports',
  useSearchParams: () => new URLSearchParams(''),
}));

type Routes = Parameters<typeof stubApi>[0];
type Api = ReturnType<typeof stubApi>;

const DAILY = `${KOPI}/reports/daily/${TODAY}`;
const PERIOD = `${KOPI}/reports/period`;
const PAYOUTS = `${KOPI}/payouts`;
const UNIT_ID = finance.business_units[0]!.id;

function renderWith(me: Me, node: React.ReactNode, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${KOPI}/cash-movements`]: () => jsonResponse(drawerFixture()),
    [`GET ${KOPI}/settings`]: () => jsonResponse(kopiSettingsFixture()),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{node}</AppShell>
    </SessionProvider>,
  );
  return api;
}

function callsOf(api: Api, method: string, path: string) {
  return api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
}

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
  setNavigateForTesting(null);
  setBlobSaverForTesting(null);
});

describe('KopiReports — daily', () => {
  it('opens on the day a notice links to, and on today for an address that is no date', async () => {
    const past = `${KOPI}/reports/daily/2026-12-24`;
    const linked = renderWith(finance, <KopiReports initialDay="2026-12-24" />, {
      [`GET ${past}`]: () => jsonResponse(dailyReportFixture({ business_date: '2026-12-24', status: 'final' })),
    });
    expect(await screen.findByRole('heading', { name: 'Laporan harian 2026-12-24' })).toBeInTheDocument();
    expect(screen.getByLabelText('Tanggal')).toHaveValue('2026-12-24');
    expect(callsOf(linked, 'GET', DAILY)).toHaveLength(0);
  });

  it.each(['2026-13-40', '../../audit', '2026-02-30'])('ignores the address %s', async (address) => {
    renderWith(finance, <KopiReports initialDay={address} />, { [`GET ${DAILY}`]: () => jsonResponse(dailyReportFixture()) });
    expect(await screen.findByRole('heading', { name: `Laporan harian ${TODAY}` })).toBeInTheDocument();
  });

  it('shows the day in sentences and copies them as they are', async () => {
    const user = userEvent.setup();
    const copied = vi.spyOn(navigator.clipboard, 'writeText');
    renderWith(finance, <KopiReports />, { [`GET ${DAILY}`]: () => jsonResponse(dailyReportFixture()) });
    const panel = await screen.findByRole('region', { name: 'Ringkasan kalimat' });
    const sentence = 'Sementara, hari belum ditutup. Penjualan bersih Rp170.900 dari 2 pesanan. Kopi di bawah minimum.';
    expect(panel).toHaveTextContent(sentence);
    await user.click(within(panel).getByRole('button', { name: 'Salin' }));
    expect(await within(panel).findByText('Teks disalin. Periksa dulu sebelum dibagikan.')).toBeInTheDocument();
    expect(copied).toHaveBeenCalledWith(sentence);
  });

  it('shows item names in the sentences as text, and copies nothing that hides characters', async () => {
    const hidden = `Penjualan bersih Rp1. <b>Susu</b>${String.fromCodePoint(0x202e)} di bawah minimum.`;
    renderWith(finance, <KopiReports />, { [`GET ${DAILY}`]: () => jsonResponse(dailyReportFixture({ summary_text: hidden })) });
    const panel = await screen.findByRole('region', { name: 'Ringkasan kalimat' });
    expect(panel).toHaveTextContent('<b>Susu</b>⟦U+202E⟧ di bawah minimum.');
    expect(panel.querySelector('b')).toBeNull();
    expect(within(panel).queryByRole('button', { name: 'Salin' })).toBeNull();
    expect(within(panel).getByRole('alert')).toHaveTextContent('karakter tersembunyi');
  });

  it('says so when the browser refuses to copy', async () => {
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'));
    renderWith(finance, <KopiReports />, { [`GET ${DAILY}`]: () => jsonResponse(dailyReportFixture()) });
    const panel = await screen.findByRole('region', { name: 'Ringkasan kalimat' });
    await user.click(within(panel).getByRole('button', { name: 'Salin' }));
    expect(await within(panel).findByRole('alert')).toHaveTextContent('salin secara manual');
  });

  it('shows the report of the current business date as provisional, with the gross-profit note wherever gross profit shows', async () => {
    const api = renderWith(finance, <KopiReports />, { [`GET ${DAILY}`]: () => jsonResponse(dailyReportFixture()) });
    expect(await screen.findByRole('heading', { name: `Laporan harian ${TODAY}` })).toBeInTheDocument();
    expect(screen.getByTestId('kopi-report-status')).toHaveTextContent('Sementara');
    const summary = screen.getByTestId('kopi-report-summary');
    expect(summary).toHaveTextContent('Penjualan bersihRp 170.900');
    expect(summary).toHaveTextContent('Laba kotorRp 89.100');
    expect(summary).toHaveTextContent('HPPRp 74.800');
    // Summary, by product and by channel each show gross profit, so each carries the note.
    expect(screen.getAllByText(GROSS_PROFIT_NOTE)).toHaveLength(3);
    expect(screen.queryByText('server caveat')).toBeNull();
    expect(callsOf(api, 'GET', DAILY).at(-1)?.url.searchParams.get('business_unit_id')).toBe(UNIT_ID);
  });

  it('marks a closed day Final and shows what was counted per method and whether a payout matched the marketplace', async () => {
    renderWith(finance, <KopiReports />, {
      [`GET ${DAILY}`]: () =>
        jsonResponse(
          dailyReportFixture({
            status: 'final',
            payments_by_method: [
              { method: 'TUNAI', expected: '303000', counted: '300000', difference: '-3000', verified_by_payout: null },
              { method: 'QRIS', expected: '35900', counted: '35900', difference: '0', verified_by_payout: null },
              { method: 'TRANSFER', expected: '0', counted: '0', difference: '0', verified_by_payout: null },
              { method: 'MARKETPLACE', expected: '35000', counted: null, difference: null, verified_by_payout: true },
            ],
          }),
        ),
    });
    expect(await screen.findByTestId('kopi-report-status')).toHaveTextContent('Final');
    const cash = screen.getByTestId('kopi-report-method-TUNAI');
    expect(cash).toHaveTextContent('Rp 300.000');
    expect(cash).toHaveTextContent('−Rp 3.000 (kurang)');
    expect(screen.getByTestId('kopi-report-method-MARKETPLACE')).toHaveTextContent('Sudah ada pencairan yang mencakup tanggal ini');
  });

  it('links the unpaid orders and lists the refunds, waste, adjustments and stock to watch', async () => {
    renderWith(finance, <KopiReports />, { [`GET ${DAILY}`]: () => jsonResponse(dailyReportFixture()) });
    const unpaid = await screen.findByRole('link', { name: 'PSN/20261220/0003' });
    expect(unpaid).toHaveAttribute('href', `/kopi/orders/${ORDER_ID}`);
    expect(screen.getByTestId('kopi-report-unpaid')).toHaveTextContent('bayar nanti');
    expect(screen.getByTestId('kopi-report-refunds')).toHaveTextContent('Minuman tumpah');
    expect(screen.getByTestId('kopi-report-waste')).toHaveTextContent('Kopi Botol 1L');
    expect(screen.getByTestId('kopi-report-waste')).toHaveTextContent('Pesanan batal');
    expect(screen.getByTestId('kopi-report-adjustments')).toHaveTextContent('Gelas 12oz');
    expect(screen.getByTestId('kopi-report-low-stock')).toHaveTextContent('Kopi');
    expect(screen.getByTestId('kopi-report-negative-stock')).toHaveTextContent('Kopi Botol 1L');
  });

  it('says which lists stop at 200 rows, so a final report is not read as complete', async () => {
    renderWith(finance, <KopiReports />, {
      [`GET ${DAILY}`]: () => jsonResponse(dailyReportFixture({ status: 'final', truncated: ['unpaid_orders', 'cash_movements'] })),
    });
    const note = 'Hanya 200 baris pertama yang ditampilkan; jumlah di ringkasan dan per metode tetap lengkap.';
    expect(await screen.findByTestId('kopi-report-truncated-unpaid_orders')).toHaveTextContent(note);
    expect(screen.getByTestId('kopi-report-truncated-cash_movements')).toHaveTextContent(note);
    expect(screen.queryByTestId('kopi-report-truncated-refunds_completed')).toBeNull();
  });

  it('tells a reader without kopi.reports.read that the reports are not theirs', async () => {
    renderWith(kasir, <KopiReports />, {});
    expect(await screen.findByText('Laporan Kopi terbuka bagi Finance dan Owner KOPI BUKA TUTUP.')).toBeInTheDocument();
  });
});

describe('KopiReports — period', () => {
  it('shows each day of the period with its badge and downloads the CSV of the same period', async () => {
    const user = userEvent.setup();
    const saved: Array<{ blob: Blob; filename: string }> = [];
    setBlobSaverForTesting((blob, filename) => saved.push({ blob, filename }));
    const api = renderWith(finance, <KopiReports />, {
      [`GET ${DAILY}`]: () => jsonResponse(dailyReportFixture()),
      [`GET ${PERIOD}`]: () => jsonResponse(periodReportFixture()),
      [`GET ${PERIOD}.csv`]: () =>
        new Response('Tanggal,Status\n2026-12-19,Final\n', {
          status: 200,
          headers: { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="kopi-laporan-2026-12-19-2026-12-20.csv"' },
        }),
    });
    await user.click(await screen.findByRole('tab', { name: 'Periode' }));
    fireEvent.change(screen.getByLabelText('Dari'), { target: { value: '2026-12-19' } });
    fireEvent.change(screen.getByLabelText('Sampai'), { target: { value: TODAY } });
    const rows = await screen.findAllByTestId('kopi-report-day');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('2026-12-19');
    expect(rows[0]).toHaveTextContent('Final');
    expect(rows[1]).toHaveTextContent('Sementara');
    expect(screen.getAllByText(GROSS_PROFIT_NOTE).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByTestId('kopi-report-payouts')).toHaveTextContent('+Rp 500 (lebih)');
    const query = callsOf(api, 'GET', PERIOD).at(-1)?.url.searchParams;
    expect([query?.get('from'), query?.get('to'), query?.get('business_unit_id')]).toEqual(['2026-12-19', TODAY, UNIT_ID]);

    await user.click(screen.getByRole('button', { name: 'Unduh CSV' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]?.filename).toBe('kopi-laporan-2026-12-19-2026-12-20.csv');
    const csv = callsOf(api, 'GET', `${PERIOD}.csv`).at(-1)?.url.searchParams;
    expect([csv?.get('from'), csv?.get('to'), csv?.get('business_unit_id')]).toEqual(['2026-12-19', TODAY, UNIT_ID]);
  });
});

describe('KopiPayouts', () => {
  const pesanAntar = () => channelFixture({ id: MARKETPLACE_ID, code: 'PESAN_ANTAR', name: 'Pesan Antar', kind: 'MARKETPLACE', fee_percent: '20.00' });

  it('lists the payouts with what was expected and the difference the API computed', async () => {
    renderWith(finance, <KopiPayouts />, {
      [`GET ${PAYOUTS}`]: () => jsonResponse({ items: [payoutFixture()] }),
      [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [langsung(), pesanAntar()] }),
    });
    const row = await screen.findByTestId('kopi-payout-row');
    expect(row).toHaveTextContent('Pesan Antar');
    expect(row).toHaveTextContent('2026-12-14 – 2026-12-20');
    expect(row).toHaveTextContent('Rp 68.500');
    expect(row).toHaveTextContent('Rp 68.000');
    expect(row).toHaveTextContent('+Rp 500 (lebih)');
    expect(row).toHaveTextContent('MUTASI-0042');
  });

  it('records a payout for a marketplace channel with one Idempotency-Key', async () => {
    const user = userEvent.setup();
    const api = renderWith(finance, <KopiPayouts />, {
      [`GET ${PAYOUTS}`]: () => jsonResponse({ items: [] }),
      [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [langsung(), pesanAntar()] }),
      [`POST ${PAYOUTS}`]: () => jsonResponse(payoutFixture(), { status: 201 }),
    });
    const channel = await screen.findByLabelText('Kanal marketplace');
    await waitFor(() => expect(within(channel).getAllByRole('option').map((option) => option.textContent)).toEqual(['Pesan Antar']));
    fireEvent.change(screen.getByLabelText('Periode dari'), { target: { value: '2026-12-14' } });
    fireEvent.change(screen.getByLabelText('Periode sampai'), { target: { value: TODAY } });
    await user.type(screen.getByLabelText('Jumlah masuk rekening (Rp)'), '68.500');
    await user.type(screen.getByLabelText('Referensi mutasi bank'), 'MUTASI-0042');
    await user.click(screen.getByRole('button', { name: 'Catat pencairan' }));
    await screen.findByText('Pencairan Pesan Antar dicatat: Rp 68.500 (harapan Rp 68.000, +Rp 500 (lebih)).');
    const post = callsOf(api, 'POST', PAYOUTS)[0];
    const body = JSON.parse(String(post?.init?.body));
    expect(body).toEqual({
      business_unit_id: UNIT_ID,
      channel_id: MARKETPLACE_ID,
      period_start: '2026-12-14',
      period_end: TODAY,
      amount: '68500',
      bank_reference: 'MUTASI-0042',
    });
    expect(schemaErrors('KopiPayoutIn', body)).toEqual([]);
    expect(new Headers(post?.init?.headers).get('Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('says in words that the period overlaps a recorded payout', async () => {
    const user = userEvent.setup();
    renderWith(finance, <KopiPayouts />, {
      [`GET ${PAYOUTS}`]: () => jsonResponse({ items: [] }),
      [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [pesanAntar()] }),
      [`POST ${PAYOUTS}`]: () => jsonResponse({ code: 'PAYOUT_PERIOD_OVERLAP', message: 'x', request_id: 'r' }, { status: 409 }),
    });
    await screen.findByLabelText('Kanal marketplace');
    fireEvent.change(screen.getByLabelText('Periode dari'), { target: { value: '2026-12-14' } });
    fireEvent.change(screen.getByLabelText('Periode sampai'), { target: { value: TODAY } });
    await user.type(screen.getByLabelText('Jumlah masuk rekening (Rp)'), '68500');
    await user.type(screen.getByLabelText('Referensi mutasi bank'), 'MUTASI-0042');
    await user.click(screen.getByRole('button', { name: 'Catat pencairan' }));
    expect(await screen.findByText(/^Kanal ini sudah punya pencairan untuk sebagian tanggal tersebut\./)).toBeInTheDocument();
  });

  it('tells a reader without kopi.payouts.record that payouts are not theirs', async () => {
    renderWith(kasir, <KopiPayouts />, {});
    expect(await screen.findByText('Pencairan marketplace dicatat Finance atau Owner KOPI BUKA TUTUP.')).toBeInTheDocument();
  });
});
