import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { PerformanceReport } from '@/components/stock/PerformanceReport';
import { StockOverview } from '@/components/stock/StockOverview';
import { setCsrfToken } from '@/lib/api';
import { setBlobSaverForTesting } from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import type { Me, StockReport, StockReportRow } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { FINANCE_PERMISSIONS, FINANCE_REF, importFixture, pendingImportFixture } from './royaltyFixtures';
import { ITEM_ID } from './stockFixtures';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/stock/reports',
  useSearchParams: () => new URLSearchParams(''),
}));

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);
const IMG = '<img src=x onerror=alert(1)>';

const REPORT = '/api/v1/stock/reports/performance';
const IMPORTS = '/api/v1/stock/royalties/imports';

const finance = makeMe({
  user: { id: FINANCE_REF.id, email: 'finance@kbt.test', display_name: FINANCE_REF.display_name, status: 'ACTIVE' },
  global_permissions: [],
  roles: [{ grant_id: 'g-fin', role: 'finance', role_name: 'Finance', scope_type: 'GLOBAL', business_unit_id: null }],
  business_units: [unit(BU.stock, FINANCE_PERMISSIONS)],
});
const creative = makeMe({
  global_permissions: [],
  business_units: [unit(BU.stock, ['office.overview.read', 'stock.read'])],
});

type Routes = Parameters<typeof stubApi>[0];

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

function row(overrides: Partial<StockReportRow> = {}): StockReportRow {
  return { key: '2026-11', label: '2026-11', currency: 'USD', gross: '1234.5000', withholding: '30.0000', net: '1204.5000', units: 3, lines: 2, ...overrides };
}

function report(rows: StockReportRow[], overrides: Partial<StockReport> = {}): StockReport {
  return { business_unit_id: BU.stock.id, group_by: 'month', from: '2026-01', to: '2026-12', rows, ...overrides };
}

function reportCalls(api: ReturnType<typeof stubApi>) {
  return api.calls.filter((entry) => entry.method === 'GET' && entry.url.pathname === REPORT);
}

function lastQuery(api: ReturnType<typeof stubApi>): Record<string, string> {
  const calls = reportCalls(api);
  const call = calls[calls.length - 1];
  if (!call) {
    throw new Error('no report request');
  }
  return Object.fromEntries(call.url.searchParams.entries());
}

beforeEach(() => {
  // Only the clock: the report's first range is the twelve months up to "now" in UTC.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-20T10:00:00Z'));
});

afterEach(() => {
  vi.useRealTimers();
  setCsrfToken(null);
  setBlobSaverForTesting(null);
});

describe('performance report', () => {
  it('reads the twelve months up to this one per month, with money per currency from strings', async () => {
    const api = renderWith(finance, <PerformanceReport />, {
      [`GET ${REPORT}`]: () => jsonResponse(report([row({ currency: 'EUR', gross: null, withholding: null, net: '5.5000', units: 1, lines: 1 }), row()])),
    });

    const rows = await screen.findAllByTestId('report-row');
    expect(lastQuery(api)).toEqual({ business_unit_id: BU.stock.id, group_by: 'month', from: '2026-01', to: '2026-12' });
    const usd = within(rows[1] as HTMLElement);
    expect(usd.getByTestId('report-label')).toHaveTextContent('2026-11');
    expect(usd.getByTestId('report-currency')).toHaveTextContent('USD');
    expect(usd.getByTestId('report-gross')).toHaveTextContent('USD 1.234,50');
    expect(usd.getByTestId('report-withholding')).toHaveTextContent('USD 30,00');
    expect(usd.getByTestId('report-net')).toHaveTextContent('USD 1.204,50');
    expect(usd.getByTestId('report-units')).toHaveTextContent('3');
    expect(usd.getByTestId('report-lines')).toHaveTextContent('2');
    const eur = within(rows[0] as HTMLElement);
    expect(eur.getByTestId('report-gross')).toHaveTextContent('—');
    expect(eur.getByTestId('report-net')).toHaveTextContent('EUR 5,50');
    expect(screen.getByText('Angka dijumlahkan per mata uang dan tidak dikonversi.')).toBeInTheDocument();
  });

  it('groups by item with a link per item, unmatched lines without one, and labels as text', async () => {
    const user = userEvent.setup();
    const api = renderWith(finance, <PerformanceReport />, {
      [`GET ${REPORT}`]: ({ url }) =>
        url.searchParams.get('group_by') === 'item'
          ? jsonResponse(
              report(
                [
                  row({ key: ITEM_ID, label: `${IMG}${RLO}` }),
                  row({ key: null, label: 'Belum dicocokkan', units: 1, lines: 4 }),
                  row({ key: 'not-a-uuid', label: 'Aneh' }),
                ],
                { group_by: 'item' },
              ),
            )
          : jsonResponse(report([])),
    });

    await screen.findByText('Belum ada royalti terposting pada rentang ini.');
    await user.selectOptions(screen.getByLabelText('Kelompokkan'), 'Per item');

    const rows = await screen.findAllByTestId('report-row');
    expect(lastQuery(api).group_by).toBe('item');
    const link = within(rows[0] as HTMLElement).getByRole('link');
    expect(link).toHaveAttribute('href', `/stock/items/${ITEM_ID}`);
    expect(link).toHaveTextContent(`${IMG}\u27e6U+202E\u27e7`);
    expect(document.querySelector('img')).toBeNull();
    expect(within(rows[1] as HTMLElement).queryByRole('link')).not.toBeInTheDocument();
    expect(within(rows[1] as HTMLElement).getByTestId('report-label')).toHaveTextContent('Belum dicocokkan');
    expect(within(rows[2] as HTMLElement).queryByRole('link')).not.toBeInTheDocument();
  });

  it('applies a month range on Tampilkan and shows why the API refused it', async () => {
    const user = userEvent.setup();
    const api = renderWith(finance, <PerformanceReport />, {
      [`GET ${REPORT}`]: ({ url }) =>
        url.searchParams.get('from') === '2026-06'
          ? jsonResponse({ code: 'VALIDATION_FAILED', message: 'x', request_id: 'r-7', field_errors: [{ field: 'to', code: 'BEFORE_FROM' }] }, { status: 400 })
          : jsonResponse(report([row()])),
    });

    await screen.findAllByTestId('report-row');
    fireEvent.change(screen.getByLabelText('Dari bulan'), { target: { value: '2026-06' } });
    fireEvent.change(screen.getByLabelText('Sampai bulan'), { target: { value: '2026-03' } });
    // Typing alone reads nothing: the range applies with the button.
    expect(reportCalls(api)).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Tampilkan' }));

    expect(await screen.findByText('Bulan akhir tidak boleh sebelum bulan awal.')).toBeInTheDocument();
    expect(lastQuery(api)).toMatchObject({ from: '2026-06', to: '2026-03' });
    expect(screen.queryAllByTestId('report-row')).toHaveLength(0);
  });

  it('downloads the CSV of the report it shows', async () => {
    const user = userEvent.setup();
    const saved: Array<{ blob: Blob; filename: string }> = [];
    setBlobSaverForTesting((blob, filename) => saved.push({ blob, filename }));
    const api = renderWith(finance, <PerformanceReport />, {
      [`GET ${REPORT}`]: ({ url }) =>
        url.searchParams.get('format') === 'csv'
          ? new Response('period,currency\n2026-11,USD\n', {
              status: 200,
              headers: { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="performa-platform-2026-01-01-2026-12-01.csv"' },
            })
          : jsonResponse(report([row({ key: 'adobe_stock', label: 'Adobe Stock' })], { group_by: 'platform' })),
    });

    await screen.findAllByTestId('report-row');
    await user.selectOptions(screen.getByLabelText('Kelompokkan'), 'Per marketplace');
    await waitFor(() => expect(lastQuery(api).group_by).toBe('platform'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Unduh CSV' })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: 'Unduh CSV' }));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]?.filename).toBe('performa-platform-2026-01-01-2026-12-01.csv');
    expect(await saved[0]?.blob.text()).toBe('period,currency\n2026-11,USD\n');
    expect(lastQuery(api)).toEqual({ business_unit_id: BU.stock.id, group_by: 'platform', from: '2026-01', to: '2026-12', format: 'csv' });
  });

  it('refuses a reader without the royalty permission and asks nothing', async () => {
    const api = renderWith(creative, <PerformanceReport />, {});
    expect(await screen.findByText('Anda belum memiliki akses royalti di unit Stock Video mana pun.')).toBeInTheDocument();
    expect(reportCalls(api)).toHaveLength(0);
  });
});

describe('stock overview for royalty readers', () => {
  it('counts imports waiting for approval and unmatched posted lines of the last twelve months', async () => {
    const api = renderWith(finance, <StockOverview />, {
      [`GET ${IMPORTS}`]: ({ url }) =>
        url.searchParams.get('status') === 'PENDING_APPROVAL'
          ? jsonResponse({ items: [pendingImportFixture()], next_cursor: null })
          : jsonResponse({ items: [importFixture()], next_cursor: null }),
      [`GET ${REPORT}`]: () =>
        jsonResponse(
          report(
            [
              row({ key: ITEM_ID, label: 'Uap kopi', lines: 7 }),
              row({ key: null, label: 'Belum dicocokkan', currency: 'USD', lines: 3 }),
              row({ key: null, label: 'Belum dicocokkan', currency: 'EUR', lines: 1 }),
            ],
            { group_by: 'item' },
          ),
        ),
    });

    await waitFor(() => expect(screen.getByTestId('summary-royalty-pending')).toHaveTextContent(/^1$/));
    await waitFor(() => expect(screen.getByTestId('summary-unmatched')).toHaveTextContent(/^4$/));
    expect(lastQuery(api)).toEqual({ business_unit_id: BU.stock.id, group_by: 'item', from: '2026-01', to: '2026-12' });
    expect(screen.getByRole('link', { name: /Impor royalti/ })).toHaveAttribute('href', '/stock/royalties');
    expect(screen.getByRole('link', { name: /Laporan performa/ })).toHaveAttribute('href', '/stock/reports');
    // Finance reads no catalogue: no submission queue is asked for.
    expect(api.calls.some((entry) => entry.url.pathname === '/api/v1/stock/submissions')).toBe(false);
  });

  it('shows no royalty summary to a catalogue reader without the royalty permission', async () => {
    renderWith(creative, <StockOverview />, {
      'GET /api/v1/stock/submissions': () => jsonResponse({ items: [], next_cursor: null }),
    });
    await screen.findByTestId('summary-pending');
    expect(screen.queryByTestId('summary-unmatched')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Laporan performa/ })).not.toBeInTheDocument();
  });
});
