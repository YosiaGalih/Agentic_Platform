import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ImportDetail } from '@/components/stock/ImportDetail';
import { RoyaltyImports } from '@/components/stock/RoyaltyImports';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me, RoyaltyLine } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { schemaErrors } from './openapiSchema';
import {
  APPROVAL_HASH,
  FINANCE_PERMISSIONS,
  FINANCE_REF,
  IMPORT_ID,
  importFixture,
  LINE_ID,
  lineFixture,
  MAPPING_ID,
  mappingFixture,
  pendingImportFixture,
} from './royaltyFixtures';
import { OPERATOR, STOCK_OPERATOR_PERMISSIONS, SUBMISSION_ID, submissionFixture } from './stockFixtures';

const push = vi.hoisted(() => vi.fn());
const search = vi.hoisted(() => ({ current: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/stock/royalties',
  useSearchParams: () => new URLSearchParams(search.current),
}));

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);
const IMG = '<img src=x onerror=alert(1)>';

const operator = makeMe({
  user: { id: OPERATOR.id, email: 'stock@kbt.test', display_name: OPERATOR.display_name, status: 'ACTIVE' },
  global_permissions: [],
  business_units: [unit(BU.stock, STOCK_OPERATOR_PERMISSIONS)],
});
const finance = makeMe({
  user: { id: FINANCE_REF.id, email: 'finance@kbt.test', display_name: FINANCE_REF.display_name, status: 'ACTIVE' },
  global_permissions: [],
  roles: [{ grant_id: 'g-fin', role: 'finance', role_name: 'Finance', scope_type: 'GLOBAL', business_unit_id: null }],
  business_units: [unit(BU.stock, FINANCE_PERMISSIONS)],
});

type Routes = Parameters<typeof stubApi>[0];
const ROYALTIES = '/api/v1/stock/royalties';
const IMPORTS = `${ROYALTIES}/imports`;
const IMPORT = `${IMPORTS}/${IMPORT_ID}`;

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

function callsOf(api: ReturnType<typeof stubApi>, method: string, path: string) {
  return api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
}

function callOf(api: ReturnType<typeof stubApi>, method: string, path: string) {
  const call = callsOf(api, method, path)[0];
  if (!call) {
    throw new Error(`no ${method} ${path}`);
  }
  return call;
}

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string): unknown {
  return JSON.parse(String(callOf(api, method, path).init?.body));
}

function headersOf(api: ReturnType<typeof stubApi>, method: string, path: string): Record<string, string> {
  return (callOf(api, method, path).init?.headers ?? {}) as Record<string, string>;
}

function linesPage(items: RoyaltyLine[]) {
  return jsonResponse({ items, next_cursor: null });
}

function csvFile(content = 'Date,Asset ID,Net,Currency\n2026-11-03,E-100,12.50,USD\n', name = 'adobe-2026-11.csv') {
  return new File([content], name, { type: 'text/csv' });
}

beforeEach(() => {
  search.current = '';
  window.history.replaceState(null, '', '/stock/royalties');
});

afterEach(() => {
  setCsrfToken(null);
  setNavigateForTesting(null);
  push.mockReset();
});

describe('royalty import upload and mapping', () => {
  const HEADER = ['Date', 'Asset ID', IMG, `Net${RLO}`, 'Currency'];

  function uploadRoutes(overrides: Routes = {}): Routes {
    return {
      [`GET ${IMPORTS}`]: () => jsonResponse({ items: [], next_cursor: null }),
      [`GET ${ROYALTIES}/mappings`]: () => jsonResponse({ items: [] }),
      [`POST ${ROYALTIES}/header`]: () => jsonResponse({ header: HEADER }),
      ...overrides,
    };
  }

  it('offers only the column names of the file header, as text, and saves the mapping it shows', async () => {
    const user = userEvent.setup();
    const saved = mappingFixture({
      id: MAPPING_ID,
      name: 'Adobe baru',
      columns: { period_date: 'Date', external_asset_id: 'Asset ID', net_amount: `Net${RLO}`, currency: 'Currency' },
    });
    const api = renderWith(
      operator,
      <RoyaltyImports />,
      uploadRoutes({ [`POST ${ROYALTIES}/mappings`]: () => jsonResponse(saved, { status: 201 }) }),
    );

    const file = csvFile();
    await user.upload(await screen.findByLabelText('File laporan (CSV)'), file);

    // The header is read by the API from the file itself, sent as text/csv.
    await screen.findByLabelText('Nama pemetaan');
    const header = callOf(api, 'POST', `${ROYALTIES}/header`);
    expect(header.init?.body).toBe(file);
    expect((header.init?.headers as Record<string, string>)['Content-Type']).toBe('text/csv');
    expect(header.url.searchParams.get('delimiter')).toBe(',');

    const select = screen.getByLabelText('Neto');
    const options = within(select).getAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual([
      '— tidak dipetakan —',
      'Date',
      'Asset ID',
      IMG,
      'Net\u27e6U+202E\u27e7',
      'Currency',
    ]);
    expect(document.querySelector('img')).toBeNull();

    await user.type(screen.getByLabelText('Nama pemetaan'), 'Adobe baru');
    await user.selectOptions(screen.getByLabelText('Tanggal penjualan'), 'Date');
    await user.selectOptions(screen.getByLabelText('ID aset di marketplace'), 'Asset ID');
    await user.selectOptions(select, `Net${RLO}`);
    await user.selectOptions(screen.getByLabelText('Mata uang'), 'Currency');
    await user.click(screen.getByRole('button', { name: 'Simpan pemetaan' }));

    await screen.findByText('Pemetaan "Adobe baru" v1 disimpan.');
    const body = bodyOf(api, 'POST', `${ROYALTIES}/mappings`);
    expect(body).toEqual({
      business_unit_id: BU.stock.id,
      platform_key: 'adobe_stock',
      name: 'Adobe baru',
      columns: { period_date: 'Date', external_asset_id: 'Asset ID', net_amount: `Net${RLO}`, currency: 'Currency' },
      fixed_currency: null,
      date_format: 'YYYY-MM-DD',
      decimal_separator: '.',
      delimiter: ',',
    });
    expect(schemaErrors('RoyaltyMappingCreate', body)).toEqual([]);
  });

  it('shows why the API refused a mapping next to the field', async () => {
    const user = userEvent.setup();
    renderWith(
      operator,
      <RoyaltyImports />,
      uploadRoutes({
        [`POST ${ROYALTIES}/mappings`]: () =>
          jsonResponse(
            { code: 'VALIDATION_FAILED', message: 'x', request_id: 'r', field_errors: [{ field: 'columns.net_amount', code: 'MAPPING_REQUIRED_FIELD' }] },
            { status: 400 },
          ),
      }),
    );
    await user.upload(await screen.findByLabelText('File laporan (CSV)'), csvFile());
    await user.type(await screen.findByLabelText('Nama pemetaan'), 'Kurang');
    await user.click(screen.getByRole('button', { name: 'Simpan pemetaan' }));

    expect(
      await screen.findByText('Petakan tanggal, ID aset atau nama file, bruto atau neto, dan mata uang (atau pilih mata uang tetap).'),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Neto')).toHaveAttribute('aria-invalid', 'true');
  });

  it('imports the file with a saved mapping into a preview, once per click', async () => {
    const user = userEvent.setup();
    const api = renderWith(
      operator,
      <RoyaltyImports />,
      uploadRoutes({
        [`GET ${ROYALTIES}/mappings`]: () => jsonResponse({ items: [mappingFixture()] }),
        [`POST ${IMPORTS}`]: () => jsonResponse(importFixture(), { status: 201 }),
      }),
    );
    const file = csvFile();
    await user.upload(await screen.findByLabelText('File laporan (CSV)'), file);
    await user.selectOptions(await screen.findByLabelText('Pemetaan'), MAPPING_ID);
    await user.click(screen.getByRole('button', { name: 'Impor ke pratinjau' }));

    await waitFor(() => expect(push).toHaveBeenCalledWith(`/stock/royalties/${IMPORT_ID}`));
    const call = callOf(api, 'POST', IMPORTS);
    expect(call.init?.body).toBe(file);
    expect(Object.fromEntries(call.url.searchParams)).toEqual({
      business_unit_id: BU.stock.id,
      platform_key: 'adobe_stock',
      mapping_id: MAPPING_ID,
      filename: 'adobe-2026-11.csv',
    });
    const headers = headersOf(api, 'POST', IMPORTS);
    expect(headers['Content-Type']).toBe('text/csv');
    expect(headers['Idempotency-Key']).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('refuses a file over 1,000,000 bytes before sending it', async () => {
    const user = userEvent.setup();
    const api = renderWith(operator, <RoyaltyImports />, uploadRoutes());
    await user.upload(await screen.findByLabelText('File laporan (CSV)'), csvFile('x'.repeat(1_000_001)));

    expect(await screen.findByText('File lebih dari 1.000.000 byte.')).toBeInTheDocument();
    expect(callsOf(api, 'POST', `${ROYALTIES}/header`)).toHaveLength(0);
  });

  it('names the file problem the API found', async () => {
    const user = userEvent.setup();
    renderWith(
      operator,
      <RoyaltyImports />,
      uploadRoutes({
        [`POST ${ROYALTIES}/header`]: () =>
          jsonResponse({ code: 'VALIDATION_FAILED', message: 'x', request_id: 'r-9', field_errors: [{ field: 'file', code: 'ENCODING' }] }, { status: 400 }),
      }),
    );
    await user.upload(await screen.findByLabelText('File laporan (CSV)'), csvFile());
    expect(
      await screen.findByText('File bukan teks UTF-8. Di Excel, simpan ulang lewat Save As → "CSV UTF-8 (Comma delimited)". (ID permintaan: r-9)'),
    ).toBeInTheDocument();
  });

  it('lists imports with their status and offers no upload to a reader without the import permission', async () => {
    renderWith(finance, <RoyaltyImports />, {
      [`GET ${IMPORTS}`]: () => jsonResponse({ items: [pendingImportFixture({ original_filename: `${IMG}.csv` })], next_cursor: null }),
    });

    const link = await screen.findByRole('link', { name: `${IMG}.csv` });
    expect(link).toHaveAttribute('href', `/stock/royalties/${IMPORT_ID}`);
    expect(within(screen.getByTestId('import-row')).getByText('Menunggu persetujuan')).toBeInTheDocument();
    expect(screen.queryByLabelText('File laporan (CSV)')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Input baris manual…' })).not.toBeInTheDocument();
  });
});

describe('manual entry', () => {
  it('sends typed lines as a manual import and shows a refused field where it is', async () => {
    const user = userEvent.setup();
    let attempt = 0;
    const api = renderWith(operator, <RoyaltyImports />, {
      [`GET ${IMPORTS}`]: () => jsonResponse({ items: [], next_cursor: null }),
      [`GET ${ROYALTIES}/mappings`]: () => jsonResponse({ items: [] }),
      [`POST ${IMPORTS}/manual`]: () => {
        attempt += 1;
        return attempt === 1
          ? jsonResponse(
              { code: 'VALIDATION_FAILED', message: 'x', request_id: 'r', field_errors: [{ field: 'lines.0.net_amount', code: 'MISSING_AMOUNT' }] },
              { status: 400 },
            )
          : jsonResponse(importFixture({ kind: 'MANUAL', original_filename: null, mapping: null }), { status: 201 });
      },
    });

    await user.click(await screen.findByRole('button', { name: 'Input baris manual…' }));
    const row = screen.getByTestId('manual-line-0');
    await user.type(within(row).getByLabelText('Tanggal baris 1'), '2026-11-03');
    await user.selectOptions(within(row).getByLabelText('Mata uang baris 1'), 'USD');
    await user.type(within(row).getByLabelText('ID aset baris 1'), 'E-100');
    await user.click(screen.getByRole('button', { name: 'Simpan ke pratinjau' }));

    expect(await within(row).findByText('Isi bruto atau neto.')).toBeInTheDocument();
    expect(within(row).getByLabelText('Neto baris 1')).toHaveAttribute('aria-invalid', 'true');

    await user.type(within(row).getByLabelText('Neto baris 1'), '12.50');
    await user.type(within(row).getByLabelText('Unit baris 1'), '2');
    await user.click(screen.getByRole('button', { name: 'Simpan ke pratinjau' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/stock/royalties/${IMPORT_ID}`));

    const calls = callsOf(api, 'POST', `${IMPORTS}/manual`);
    const body = JSON.parse(String(calls[1]?.init?.body));
    expect(body).toEqual({
      business_unit_id: BU.stock.id,
      platform_key: 'adobe_stock',
      lines: [{ period_date: '2026-11-03', currency: 'USD', external_asset_id: 'E-100', net_amount: '12.50', units: 2 }],
    });
    expect(schemaErrors('RoyaltyManualImportCreate', body)).toEqual([]);
    // A changed body is a new intent: it gets its own idempotency key.
    const keys = calls.map((call) => (call.init?.headers as Record<string, string>)['Idempotency-Key']);
    expect(keys[0]).not.toBe(keys[1]);
  });
});

describe('import preview', () => {
  function previewRoutes(detail = importFixture(), lines: RoyaltyLine[] = [lineFixture()], overrides: Routes = {}): Routes {
    return {
      [`GET ${IMPORT}`]: () => jsonResponse(detail),
      [`GET ${IMPORT}/lines`]: () => linesPage(lines),
      ...overrides,
    };
  }

  it('shows the counts per line status, money from strings, and keeps posting closed while a line has an error', async () => {
    renderWith(
      operator,
      <ImportDetail importId={IMPORT_ID} />,
      previewRoutes(importFixture({ line_counts: { OK: 3, ERROR: 2, DUPLICATE: 1, SKIPPED: 1 } }), [
        lineFixture(),
        lineFixture({ id: 'l-2', row_number: 3, parse_status: 'ERROR', error_code: 'BAD_DATE', external_asset_id: `${IMG}`, net_amount: null, gross_amount: null }),
      ]),
    );

    expect(await screen.findByTestId('count-OK')).toHaveTextContent('3');
    expect(screen.getByTestId('count-ERROR')).toHaveTextContent('2');
    expect(screen.getByTestId('count-DUPLICATE')).toHaveTextContent('1');
    expect(screen.getByTestId('count-SKIPPED')).toHaveTextContent('1');
    const rows = await screen.findAllByTestId('line-row');
    expect(within(rows[0] as HTMLElement).getByTestId('line-gross')).toHaveTextContent('USD 1.234,50');
    expect(within(rows[1] as HTMLElement).getByText('Tanggal tidak sesuai format pemetaan.')).toBeInTheDocument();
    expect(within(rows[1] as HTMLElement).getByText(IMG)).toBeInTheDocument();
    expect(document.querySelector('img')).toBeNull();

    expect(screen.getByRole('button', { name: 'Ajukan posting' })).toBeDisabled();
    expect(screen.getByText('Ada 2 baris error: perbaiki file lalu impor ulang. Impor ini dapat dibuang.')).toBeInTheDocument();
    expect(screen.queryByTestId('overlap-warning')).not.toBeInTheDocument();
  });

  it('warns the importer about lines whose clip, day and currency were already posted with other amounts', async () => {
    renderWith(operator, <ImportDetail importId={IMPORT_ID} />, previewRoutes(importFixture({ overlapping_lines: 2 }), [lineFixture()]));

    expect(await screen.findByTestId('overlap-warning')).toHaveTextContent(
      '2 baris OK punya klip, tanggal dan mata uang yang sama dengan royalti yang sudah diposting dari impor lain, tetapi angkanya berbeda. Pastikan laporannya tidak meliput penjualan yang sama (mis. laporan setengah bulan dan laporan sebulan penuh).',
    );
    expect(screen.getByRole('button', { name: 'Ajukan posting' })).toBeEnabled();
  });

  it('asks for posting when every line is readable', async () => {
    const user = userEvent.setup();
    const api = renderWith(
      operator,
      <ImportDetail importId={IMPORT_ID} />,
      previewRoutes(importFixture(), [lineFixture()], {
        [`POST ${IMPORT}/request-posting`]: () => jsonResponse(pendingImportFixture()),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Ajukan posting' }));
    await screen.findByText('Posting diajukan. Menunggu Finance atau Owner menyetujuinya.');
    expect(callsOf(api, 'POST', `${IMPORT}/request-posting`)).toHaveLength(1);
    expect(screen.getByText('Menunggu persetujuan')).toBeInTheDocument();
    // The operator holds no approval permission: no approval button.
    expect(screen.queryByRole('button', { name: /setujui posting/ })).not.toBeInTheDocument();
  });

  it('forgets an approval dialog the address asks for while the import is still a preview', async () => {
    const user = userEvent.setup();
    search.current = 'approve=1';
    window.history.replaceState(null, '', `/stock/royalties/${IMPORT_ID}?approve=1`);
    const admin = makeMe({
      user: { id: FINANCE_REF.id, email: 'admin@kbt.test', display_name: FINANCE_REF.display_name, status: 'ACTIVE' },
      global_permissions: [],
      business_units: [unit(BU.stock, [...STOCK_OPERATOR_PERMISSIONS, 'stock.royalties.approve'])],
    });
    renderWith(
      admin,
      <ImportDetail importId={IMPORT_ID} />,
      previewRoutes(importFixture(), [lineFixture()], {
        [`POST ${IMPORT}/request-posting`]: () => jsonResponse(pendingImportFixture({ requested_by: FINANCE_REF })),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Ajukan posting' }));
    await screen.findByText('Posting diajukan. Menunggu Finance atau Owner menyetujuinya.');
    // The stale request does not open the dialog once the import waits for approval.
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(window.location.search).toBe('');
  });

  it('shows the approver note of a rejected posting as text', async () => {
    renderWith(
      operator,
      <ImportDetail importId={IMPORT_ID} />,
      previewRoutes(importFixture({ rejected_by: FINANCE_REF, rejected_at: '2026-12-20T10:00:00Z', rejection_note: `Cek kurs${RLO}` })),
    );
    const note = await screen.findByTestId('rejection-note');
    expect(note).toHaveTextContent(/Cek kurs.U\+202E/);
    expect(note.textContent).not.toContain(RLO);
  });
});

describe('approve posting dialog', () => {
  function pendingRoutes(overrides: Routes = {}): Routes {
    return {
      [`GET ${IMPORT}`]: () => jsonResponse(pendingImportFixture()),
      [`GET ${IMPORT}/lines`]: () => linesPage([lineFixture()]),
      ...overrides,
    };
  }

  it('shows the totals per currency with gross, withholding and net apart, and sends the approval hash', async () => {
    const user = userEvent.setup();
    const api = renderWith(
      finance,
      <ImportDetail importId={IMPORT_ID} />,
      pendingRoutes({
        [`POST ${IMPORT}/approve`]: () =>
          jsonResponse(pendingImportFixture({ status: 'POSTED', approved_by: FINANCE_REF, approved_at: '2026-12-20T11:00:00Z' })),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui posting…' }));
    const dialog = screen.getByRole('dialog');
    expect(window.location.search).toBe('?approve=1');
    const totals = within(dialog).getAllByTestId('approve-total');
    expect(totals.map((row) => row.getAttribute('data-currency'))).toEqual(['EUR', 'USD']);
    const usd = totals[1] as HTMLElement;
    expect(within(usd).getByTestId('total-gross')).toHaveTextContent('USD 1.234,50');
    expect(within(usd).getByTestId('total-withholding')).toHaveTextContent('USD 30,00');
    expect(within(usd).getByTestId('total-net')).toHaveTextContent('USD 1.204,50');
    const eur = totals[0] as HTMLElement;
    expect(within(eur).getByTestId('total-gross')).toHaveTextContent('—');
    expect(within(eur).getByTestId('total-net')).toHaveTextContent('EUR 5,50');
    expect(within(dialog).getByTestId('approve-counts')).toHaveTextContent('OK 3 · Error 0 · Duplikat 1 · Dilewati 1');
    expect(within(dialog).queryByTestId('approve-overlap')).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Setujui posting' }));
    await screen.findByText('Posting disetujui. Baris royalti dicocokkan ke pengajuan yang diterima.');
    const body = bodyOf(api, 'POST', `${IMPORT}/approve`);
    expect(body).toEqual({ approval_hash: APPROVAL_HASH });
    expect(schemaErrors('RoyaltyPostingApprove', body)).toEqual([]);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => expect(window.location.search).toBe(''));
  });

  it('shows the approver the lines that may report sales already posted', async () => {
    const user = userEvent.setup();
    renderWith(finance, <ImportDetail importId={IMPORT_ID} />, pendingRoutes({ [`GET ${IMPORT}`]: () => jsonResponse(pendingImportFixture({ overlapping_lines: 1 })) }));

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui posting…' }));
    expect(within(screen.getByRole('dialog')).getByTestId('approve-overlap')).toHaveTextContent(
      '1 baris OK punya klip, tanggal dan mata uang yang sama dengan royalti yang sudah diposting dari impor lain, tetapi angkanya berbeda.',
    );
  });

  it('sends the approver to the MFA step-up and back to the dialog', async () => {
    const user = userEvent.setup();
    const navigate = vi.fn();
    setNavigateForTesting(navigate);
    window.history.replaceState(null, '', `/stock/royalties/${IMPORT_ID}`);
    renderWith(
      finance,
      <ImportDetail importId={IMPORT_ID} />,
      pendingRoutes({
        [`POST ${IMPORT}/approve`]: () => jsonResponse({ code: 'STEP_UP_REQUIRED', message: 'x', request_id: 'r' }, { status: 401 }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui posting…' }));
    await user.click(screen.getByRole('button', { name: 'Setujui posting' }));
    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    expect(navigate).toHaveBeenCalledWith(
      `/api/v1/auth/login?step_up=1&return_to=${encodeURIComponent(`/stock/royalties/${IMPORT_ID}?approve=1`)}`,
    );
  });

  it('opens again from the address with the first focus on Batal', async () => {
    search.current = 'approve=1';
    renderWith(finance, <ImportDetail importId={IMPORT_ID} />, pendingRoutes());
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus());
  });

  it('gives an approver who imported the file only the rejection, with a note', async () => {
    const user = userEvent.setup();
    const importer = makeMe({
      user: { id: OPERATOR.id, email: 'admin@kbt.test', display_name: OPERATOR.display_name, status: 'ACTIVE' },
      global_permissions: [],
      roles: [{ grant_id: 'g-admin', role: 'administrator', role_name: 'Administrator', scope_type: 'GLOBAL', business_unit_id: null }],
      business_units: [unit(BU.stock, [...STOCK_OPERATOR_PERMISSIONS, 'stock.royalties.approve'])],
    });
    const api = renderWith(
      importer,
      <ImportDetail importId={IMPORT_ID} />,
      pendingRoutes({
        [`POST ${IMPORT}/reject`]: () =>
          jsonResponse(importFixture({ rejected_by: OPERATOR, rejected_at: '2026-12-20T11:00:00Z', rejection_note: 'Salah bulan' })),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau…' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).queryByRole('button', { name: 'Setujui posting' })).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Tolak posting…' }));
    await user.type(within(dialog).getByLabelText('Alasan penolakan'), 'Salah bulan');
    await user.click(within(dialog).getByRole('button', { name: 'Kirim penolakan' }));

    await screen.findByText('Posting ditolak; impor kembali ke pratinjau.');
    const body = bodyOf(api, 'POST', `${IMPORT}/reject`);
    expect(body).toEqual({ note: 'Salah bulan' });
    expect(schemaErrors('RoyaltyPostingReject', body)).toEqual([]);
  });

  it('explains a posting whose duplicates changed: the import still waits, to be rejected back to preview', async () => {
    const user = userEvent.setup();
    renderWith(
      finance,
      <ImportDetail importId={IMPORT_ID} />,
      pendingRoutes({
        // The API leaves the import waiting: duplicates are only recounted in preview.
        [`GET ${IMPORT}`]: () => jsonResponse(pendingImportFixture()),
        [`POST ${IMPORT}/approve`]: () => jsonResponse({ code: 'DUPLICATES_CHANGED', message: 'x', request_id: 'r-5' }, { status: 409 }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui posting…' }));
    await user.click(screen.getByRole('button', { name: 'Setujui posting' }));
    expect(await screen.findByText(/Impor ini masih menunggu persetujuan: tolak posting ini ke pratinjau/)).toBeInTheDocument();
    expect(screen.queryByText(/dikembalikan ke pratinjau/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tolak posting…' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Batal' }));
    expect(await screen.findByText('Menunggu persetujuan')).toBeInTheDocument();
  });
});

describe('void and manual matching', () => {
  const posted = importFixture({ status: 'POSTED', approved_by: FINANCE_REF, approved_at: '2026-12-20T11:00:00Z', approval_hash: APPROVAL_HASH });

  it('voids a posted import with a reason after an approver confirms it', async () => {
    const user = userEvent.setup();
    const api = renderWith(finance, <ImportDetail importId={IMPORT_ID} />, {
      [`GET ${IMPORT}`]: () => jsonResponse(posted),
      [`GET ${IMPORT}/lines`]: () => linesPage([lineFixture({ match_status: 'MATCHED', submission_id: SUBMISSION_ID })]),
      [`POST ${IMPORT}/void`]: () => jsonResponse({ ...posted, status: 'VOIDED', void_reason: 'Laporan salah', voided_by: FINANCE_REF }),
    });

    await user.click(await screen.findByRole('button', { name: 'Void impor…' }));
    expect(window.location.search).toBe('?void=1');
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).queryByTestId('void-dependents')).not.toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Void impor' })).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Alasan void'), 'Laporan salah');
    await user.click(within(dialog).getByRole('button', { name: 'Void impor' }));

    await screen.findByText('Impor di-void; barisnya keluar dari laporan.');
    const body = bodyOf(api, 'POST', `${IMPORT}/void`);
    expect(body).toEqual({ reason: 'Laporan salah' });
    expect(schemaErrors('RoyaltyImportVoid', body)).toEqual([]);
    expect(screen.getByTestId('void-reason')).toHaveTextContent('Laporan salah');
  });

  it('offers no void to the approver who imported the file, even from the address', async () => {
    window.history.replaceState(null, '', '?void=1');
    const importer = makeMe({
      user: { id: OPERATOR.id, email: 'admin@kbt.test', display_name: OPERATOR.display_name, status: 'ACTIVE' },
      global_permissions: [],
      roles: [{ grant_id: 'g-admin', role: 'administrator', role_name: 'Administrator', scope_type: 'GLOBAL', business_unit_id: null }],
      business_units: [unit(BU.stock, [...STOCK_OPERATOR_PERMISSIONS, 'stock.royalties.approve'])],
    });
    renderWith(importer, <ImportDetail importId={IMPORT_ID} />, {
      [`GET ${IMPORT}`]: () => jsonResponse(posted),
      [`GET ${IMPORT}/lines`]: () => linesPage([lineFixture({ match_status: 'MATCHED', submission_id: SUBMISSION_ID })]),
      ['GET /api/v1/stock/submissions']: () => jsonResponse({ items: [], next_cursor: null }),
    });

    expect(await screen.findByText('Diposting')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Void impor…' })).not.toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByText('Void dilakukan Finance atau Owner lain, bukan pengunggah impor ini.')).toBeInTheDocument();
  });

  it('warns before a void that lines of later posted imports flagged as its duplicates will count nowhere', async () => {
    const user = userEvent.setup();
    const later = '55555555-5555-4555-8555-555555555559';
    renderWith(finance, <ImportDetail importId={IMPORT_ID} />, {
      [`GET ${IMPORT}`]: () =>
        jsonResponse({
          ...posted,
          dependent_duplicates: [
            { import_id: later, original_filename: `${IMG}${RLO}.csv`, lines: 2 },
            { import_id: IMPORT_ID.replace(/1$/, '8'), original_filename: null, lines: 1 },
          ],
        }),
      [`GET ${IMPORT}/lines`]: () => linesPage([lineFixture({ match_status: 'MATCHED', submission_id: SUBMISSION_ID })]),
    });

    await user.click(await screen.findByRole('button', { name: 'Void impor…' }));
    const warning = within(screen.getByRole('dialog')).getByTestId('void-dependents');
    expect(warning).toHaveTextContent(
      '3 baris di 2 impor lain yang sudah diposting tercatat sebagai duplikat impor ini. Setelah void, baris itu tidak dihitung di laporan mana pun sampai impor tersebut juga di-void lalu diimpor ulang.',
    );
    expect(within(warning).getByRole('link', { name: `${IMG}\u27e6U+202E\u27e7.csv (2 baris)` })).toHaveAttribute(
      'href',
      `/stock/royalties/${later}`,
    );
    expect(within(warning).getByRole('link', { name: 'Impor tanpa nama file (1 baris)' })).toBeInTheDocument();
  });

  it('matches an unmatched line to an accepted submission of the same marketplace', async () => {
    const user = userEvent.setup();
    const unmatched = lineFixture({ external_asset_id: 'E-999', match_status: 'UNMATCHED' });
    const accepted = submissionFixture({ status: 'ACCEPTED', external_asset_id: 'E-123', item_title: `Uap${RLO} kopi` });
    const api = renderWith(operator, <ImportDetail importId={IMPORT_ID} />, {
      [`GET ${IMPORT}`]: () => jsonResponse(posted),
      [`GET ${IMPORT}/lines`]: ({ url }) => linesPage(url.searchParams.get('match_status') === 'UNMATCHED' ? [unmatched] : [unmatched]),
      ['GET /api/v1/stock/submissions']: ({ url }) =>
        jsonResponse({ items: url.searchParams.get('status') === 'ACCEPTED' ? [accepted] : [], next_cursor: null }),
      [`POST ${ROYALTIES}/lines/${LINE_ID}/match`]: () => jsonResponse({ ...unmatched, match_status: 'MANUAL', submission_id: SUBMISSION_ID }),
    });

    const panel = await screen.findByTestId('unmatched-lines');
    const choice = await within(panel).findByLabelText('Pengajuan untuk baris 2');
    expect(within(choice).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Pilih pengajuan…',
      'Uap\u27e6U+202E\u27e7 kopi — E-123',
    ]);
    await user.selectOptions(choice, SUBMISSION_ID);
    await user.click(within(panel).getByRole('button', { name: 'Cocokkan' }));

    await screen.findByText('Baris 2 dicocokkan.');
    const body = bodyOf(api, 'POST', `${ROYALTIES}/lines/${LINE_ID}/match`);
    expect(body).toEqual({ submission_id: SUBMISSION_ID });
    expect(schemaErrors('RoyaltyLineMatch', body)).toEqual([]);
    const lookups = callsOf(api, 'GET', '/api/v1/stock/submissions').map((call) => Object.fromEntries(call.url.searchParams));
    expect(lookups).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ business_unit_id: BU.stock.id, platform_key: 'adobe_stock', status: 'ACCEPTED' }),
        expect.objectContaining({ business_unit_id: BU.stock.id, platform_key: 'adobe_stock', status: 'REMOVED' }),
      ]),
    );
  });

  it('replaces the match of an already matched line once the person shows every OK line', async () => {
    const user = userEvent.setup();
    const other = '88888888-8888-4888-8888-888888888889';
    const matched = lineFixture({ external_asset_id: 'E-123', match_status: 'MATCHED', submission_id: SUBMISSION_ID });
    const wrong = submissionFixture({ status: 'ACCEPTED', external_asset_id: 'E-123', item_title: 'Uap kopi' });
    const right = submissionFixture({ id: other, status: 'REMOVED', external_asset_id: 'E-777', item_title: 'Biji kopi' });
    const api = renderWith(operator, <ImportDetail importId={IMPORT_ID} />, {
      [`GET ${IMPORT}`]: () => jsonResponse(posted),
      [`GET ${IMPORT}/lines`]: ({ url }) => linesPage(url.searchParams.get('match_status') === 'UNMATCHED' ? [] : [matched]),
      ['GET /api/v1/stock/submissions']: ({ url }) =>
        jsonResponse({ items: url.searchParams.get('status') === 'ACCEPTED' ? [wrong] : [right], next_cursor: null }),
      [`POST ${ROYALTIES}/lines/${LINE_ID}/match`]: () => jsonResponse({ ...matched, match_status: 'MANUAL', submission_id: other }),
    });

    const panel = await screen.findByTestId('unmatched-lines');
    expect(await within(panel).findByText('Semua baris sudah dicocokkan.')).toBeInTheDocument();
    await user.selectOptions(within(panel).getByLabelText('Tampilkan baris'), 'Semua baris OK');
    const row = await within(panel).findByTestId('unmatched-line');
    expect(row).toHaveTextContent('Cocok otomatis: Uap kopi — E-123');
    await user.selectOptions(within(row).getByLabelText('Pengajuan untuk baris 2'), other);
    await user.click(within(row).getByRole('button', { name: 'Ganti kecocokan' }));

    expect(await within(panel).findByText('Baris 2 dicocokkan.')).toBeInTheDocument();
    expect(within(panel).getByTestId('unmatched-line')).toHaveTextContent('Dicocokkan manual: Biji kopi — E-777');
    expect(bodyOf(api, 'POST', `${ROYALTIES}/lines/${LINE_ID}/match`)).toEqual({ submission_id: other });
  });
});
