import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { PrivacyHome } from '@/components/privacy/PrivacyHome';
import { RequestView } from '@/components/privacy/RequestView';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { navigationFor } from '@/lib/nav';
import { SessionProvider } from '@/lib/session';
import type { Me, PrivacyPerson, PrivacyRequestDetail } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  usePathname: () => '/privacy',
  useSearchParams: () => new URLSearchParams(''),
}));

const API = '/api/v1/privacy';
const REQUEST_ID = '99999999-9999-4999-8999-999999999991';
const OWNER = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' };
const RINA: PrivacyPerson = {
  kind: 'KOPI_CUSTOMER',
  id: '99999999-9999-4999-8999-999999999992',
  business_unit_id: BU.kopi.id,
  name: 'Bu Rina',
  contact_name: null,
  phone: '0812 3456 789',
  email: null,
  archived: false,
  erased: false,
};
const SAGARA: PrivacyPerson = { ...RINA, kind: 'CLIENT', id: '99999999-9999-4999-8999-999999999993', business_unit_id: BU.client.id, name: 'PT Sagara', contact_name: 'Dian', email: 'dian@sagara.example' };
const ownerMe = makeMe({ global_permissions: ['privacy.manage'] });
const adminMe = makeMe({ global_permissions: ['users.read', 'system.health.read'] });

const requestFixture = (overrides: Partial<PrivacyRequestDetail> = {}): PrivacyRequestDetail => ({
  id: REQUEST_ID,
  kind: 'HAPUS',
  person: RINA,
  received_at: '2027-01-01T02:00:00Z',
  received_via: 'WHATSAPP',
  due_at: '2027-01-04T02:00:00Z',
  overdue: false,
  status: 'OPEN',
  refusal: null,
  identity_checked_by: OWNER,
  identity_checked_at: '2027-01-01T03:00:00Z',
  copied_at: null,
  closed_by: null,
  closed_at: null,
  created_by: OWNER,
  created_at: '2027-01-01T03:00:00Z',
  version: 2,
  open_work: [],
  remains: [
    { code: 'ORDERS', count: 3 },
    { code: 'NOTES', count: 2 },
  ],
  places: [],
  ...overrides,
});

type Routes = Parameters<typeof stubApi>[0];
const QUIET: Routes = {
  [`GET ${API}/requests`]: () => jsonResponse({ items: [] }),
  [`GET ${API}/idle-customers`]: () => jsonResponse({ items: [] }),
};

function show(me: Me, view: ReactNode, routes: Routes) {
  const api = stubApi({ 'GET /api/v1/me': () => jsonResponse(me), 'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS), ...routes });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}
const sent = (api: ReturnType<typeof stubApi>, path: string): unknown => JSON.parse(String(api.calls.filter((call) => call.method === 'POST' && call.url.pathname === path).at(-1)?.init?.body));

beforeEach(() => push.mockClear());
afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
  setNavigateForTesting(null);
});

describe('who opens Data Pribadi', () => {
  const labels = (me: Me) => navigationFor(me).flatMap((module) => (module.children ?? []).map((child) => child.label));

  it('stands in the menu of the Owner only', () => {
    expect(labels(ownerMe)).toContain('Data Pribadi');
    expect(labels(adminMe)).not.toContain('Data Pribadi');
  });

  it('asks the server nothing for somebody else, on both pages', async () => {
    const api = show(adminMe, <PrivacyHome />, {});
    expect(await screen.findByText('Permintaan orang tentang datanya sendiri dijawab oleh Owner.')).toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.startsWith(API))).toBe(false);
  });

  it('refuses the page of one request the same way, and an address that is no id', async () => {
    const api = show(adminMe, <RequestView id={REQUEST_ID} />, {});
    expect(await screen.findByText('Permintaan orang tentang datanya sendiri dijawab oleh Owner.')).toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.startsWith(API))).toBe(false);
  });

  it('refuses an address that is no id', async () => {
    const api = show(ownerMe, <RequestView id="../people" />, {});
    expect(await screen.findByText('Data tidak ditemukan.')).toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.startsWith(API))).toBe(false);
  });
});

describe('PrivacyHome', () => {
  it('finds who asked and records the request, without the words in the address', async () => {
    const api = show(ownerMe, <PrivacyHome />, {
      ...QUIET,
      [`GET ${API}/people`]: () => jsonResponse({ items: [RINA, SAGARA] }),
      [`POST ${API}/requests`]: () => jsonResponse(requestFixture(), { status: 201 }),
    });
    await userEvent.type(await screen.findByLabelText('Nama, nomor telepon, atau email'), '0812');
    await userEvent.click(screen.getByRole('button', { name: 'Cari' }));
    const people = await screen.findAllByTestId('privacy-person');
    expect(within(people[0]!).getByText('Pelanggan kopi · 0812 3456 789')).toBeInTheDocument();
    expect(within(people[1]!).getByText('Klien · Dian · 0812 3456 789 · dian@sagara.example')).toBeInTheDocument();
    expect(within(people[1]!).getByRole('link', { name: 'PT Sagara' })).toHaveAttribute('href', `/clients/${SAGARA.id}`);
    expect(window.location.search).toBe('');

    await userEvent.click(within(people[0]!).getByRole('button', { name: 'Catat permintaan dari Bu Rina' }));
    const dialog = screen.getByRole('dialog', { name: 'Permintaan dari Bu Rina' });
    await userEvent.selectOptions(within(dialog).getByLabelText('Apa yang diminta'), 'HAPUS');
    await userEvent.clear(within(dialog).getByLabelText('Tanggal diminta'));
    await userEvent.type(within(dialog).getByLabelText('Tanggal diminta'), '2027-01-01');
    await userEvent.clear(within(dialog).getByLabelText('Jam diminta (WIB)'));
    await userEvent.type(within(dialog).getByLabelText('Jam diminta (WIB)'), '09:00');
    await userEvent.click(within(dialog).getByRole('checkbox'));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Catat permintaan' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/privacy/${REQUEST_ID}`));
    const body = sent(api, `${API}/requests`);
    expect(schemaErrors('PrivacyRequestCreate', body)).toEqual([]);
    expect(body).toEqual({ person_kind: 'KOPI_CUSTOMER', person_id: RINA.id, kind: 'HAPUS', received_at: '2027-01-01T02:00:00.000Z', received_via: 'WHATSAPP', identity_checked: true });
  });

  it('puts a refused moment at its field and names a request that is still open', async () => {
    let code: 'future' | 'REQUEST_OPEN' = 'future';
    show(ownerMe, <PrivacyHome />, {
      ...QUIET,
      [`GET ${API}/people`]: () => jsonResponse({ items: [RINA] }),
      [`POST ${API}/requests`]: () =>
        code === 'future'
          ? jsonResponse({ code: 'VALIDATION_FAILED', message: 'x', request_id: 'req-1', field_errors: [{ field: 'received_at', code }] }, { status: 400 })
          : jsonResponse({ code, message: 'x', request_id: null }, { status: 409 }),
    });
    await userEvent.type(await screen.findByLabelText('Nama, nomor telepon, atau email'), 'rina');
    await userEvent.click(screen.getByRole('button', { name: 'Cari' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Catat permintaan dari Bu Rina' }));
    await userEvent.click(screen.getByRole('button', { name: 'Catat permintaan' }));
    expect(await screen.findByText('Waktu ini belum terjadi.')).toBeInTheDocument();
    expect(screen.getByLabelText('Tanggal diminta')).toHaveAttribute('aria-invalid', 'true');
    code = 'REQUEST_OPEN';
    await userEvent.click(screen.getByRole('button', { name: 'Catat permintaan' }));
    expect(await screen.findByText(/masih terbuka/)).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it('lists what waits with its deadline, and what was closed when asked', async () => {
    const api = show(ownerMe, <PrivacyHome />, {
      ...QUIET,
      [`GET ${API}/requests`]: ({ url }) =>
        jsonResponse({
          items: url.searchParams.get('closed')
            ? [requestFixture({ status: 'REFUSED', refusal: 'WITHDRAWN', closed_at: '2027-01-02T02:00:00Z', closed_by: OWNER })]
            : [requestFixture({ overdue: true }), requestFixture({ id: RINA.id, kind: 'SALINAN', person: SAGARA })],
        }),
    });
    const rows = await screen.findAllByTestId('privacy-request');
    expect(within(rows[0]!).getByText('Lewat tenggat')).toBeInTheDocument();
    expect(within(rows[0]!).getByText(/Minta datanya dihapus · Tenggatnya sudah lewat/)).toBeInTheDocument();
    expect(within(rows[1]!).getByText(/Minta salinan datanya · Jawab sebelum/)).toBeInTheDocument();
    expect(within(rows[0]!).getByRole('link')).toHaveAttribute('href', `/privacy/${REQUEST_ID}`);
    await userEvent.click(screen.getByRole('button', { name: 'Lihat yang sudah ditutup' }));
    expect(await screen.findByText('Ditolak')).toBeInTheDocument();
    expect(api.calls.at(-1)?.url.searchParams.get('closed')).toBe('true');
  });

  it('suggests customers who stopped coming; choosing one only opens a request', async () => {
    const api = show(ownerMe, <PrivacyHome />, {
      ...QUIET,
      [`GET ${API}/idle-customers`]: () => jsonResponse({ items: [{ person: RINA, last_order_on: '2024-11-02' }, { person: { ...RINA, id: SAGARA.id, name: 'Pak Joko' }, last_order_on: null }] }),
      [`POST ${API}/requests`]: () => jsonResponse(requestFixture({ received_via: 'RETENSI' }), { status: 201 }),
    });
    const rows = await screen.findAllByTestId('privacy-idle');
    expect(within(rows[0]!).getByText('pesanan terakhir 2 Nov 2024')).toBeInTheDocument();
    expect(within(rows[1]!).getByText('belum pernah memesan')).toBeInTheDocument();
    await userEvent.click(within(rows[0]!).getByRole('button', { name: 'Periksa dan hapus data Bu Rina' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/privacy/${REQUEST_ID}`));
    const body = sent(api, `${API}/requests`);
    expect(schemaErrors('PrivacyRequestCreate', body)).toEqual([]);
    expect(body).toMatchObject({ kind: 'HAPUS', received_via: 'RETENSI', identity_checked: false });
  });
});

describe('RequestView', () => {
  const at = `${API}/requests/${REQUEST_ID}`;

  it('does not offer the erasure before the person is known or while something is open', async () => {
    show(ownerMe, <RequestView id={REQUEST_ID} />, {
      [`GET ${at}`]: () => jsonResponse(requestFixture({ identity_checked_at: null, identity_checked_by: null, open_work: [{ code: 'ORDERS', count: 1 }, { code: 'DEBT', count: 2 }] })),
      [`POST ${at}/identity`]: () => jsonResponse(requestFixture({ version: 3, open_work: [{ code: 'ORDERS', count: 1 }] })),
    });
    expect(await screen.findByTestId('privacy-open-work')).toHaveTextContent('1 pesanan belum selesai2 pesanan belum lunas');
    expect(screen.getByRole('button', { name: 'Hapus datanya' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Sudah saya pastikan' }));
    expect(await screen.findByText('Tercatat: orangnya sudah dipastikan.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Hapus datanya' })).toBeDisabled();
  });

  it('erases after a second word, and says what stays', async () => {
    const erased = requestFixture({ status: 'DONE', version: 3, closed_at: '2027-01-01T04:00:00Z', closed_by: OWNER, person: { ...RINA, name: 'Pelanggan dihapus A1B2', phone: null, archived: true, erased: true } });
    const api = show(ownerMe, <RequestView id={REQUEST_ID} />, {
      [`GET ${at}`]: () => jsonResponse(requestFixture({ places: [{ kind: 'TASK', id: SAGARA.id, title: 'Antar ke Bu Rina' }] })),
      [`POST ${at}/erase`]: () => jsonResponse(erased),
    });
    const remains = await screen.findByTestId('privacy-remains');
    expect(remains).toHaveTextContent('3 pesanan tetap ada di laporan, tanpa namanya');
    expect(remains).toHaveTextContent('2 catatan, alasan, atau referensi bayar yang kami ketik');
    expect(remains).toHaveTextContent('Cadangan (backup) lama masih memuatnya');
    expect(within(remains).getByRole('link', { name: 'Tugas: Antar ke Bu Rina' })).toHaveAttribute('href', `/tasks/${SAGARA.id}`);
    await userEvent.click(screen.getByRole('button', { name: 'Hapus datanya' }));
    const dialog = screen.getByRole('dialog', { name: 'Hapus data Bu Rina?' });
    expect(within(dialog).getByRole('button', { name: 'Hapus datanya' })).toBeDisabled();
    await userEvent.click(within(dialog).getByRole('checkbox'));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Hapus datanya' }));
    expect(await screen.findByText('Datanya sudah dihapus.')).toBeInTheDocument();
    expect(screen.getByText('Pelanggan dihapus A1B2')).toBeInTheDocument();
    expect(screen.queryByText('Bu Rina')).not.toBeInTheDocument();
    expect(screen.queryByText('Langkahnya')).not.toBeInTheDocument();
    const body = sent(api, `${at}/erase`);
    expect(schemaErrors('RequestStep', body)).toEqual([]);
    expect(body).toEqual({ expected_version: 2 });
  });

  it('names an order that came in after the page was read', async () => {
    show(ownerMe, <RequestView id={REQUEST_ID} />, {
      [`GET ${at}`]: () => jsonResponse(requestFixture()),
      [`POST ${at}/erase`]: () => jsonResponse({ code: 'WORK_STILL_OPEN', message: 'x', request_id: null, details: { open: ['ORDERS:1'] } }, { status: 409 }),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Hapus datanya' }));
    const dialog = screen.getByRole('dialog');
    await userEvent.click(within(dialog).getByRole('checkbox'));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Hapus datanya' }));
    expect(await within(dialog).findByText(/Masih ada yang berjalan untuk orang ini.*1 pesanan belum selesai/)).toBeInTheDocument();
  });

  it('hands out the copy first and lets the request be closed after it', async () => {
    const saved: string[] = [];
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:copy', revokeObjectURL: () => undefined }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(this.download);
    });
    let copied = false;
    const copy = (overrides: Partial<PrivacyRequestDetail> = {}) => requestFixture({ kind: 'SALINAN', copied_at: copied ? '2027-01-01T04:00:00Z' : null, version: copied ? 3 : 2, ...overrides });
    const api = show(ownerMe, <RequestView id={REQUEST_ID} />, {
      [`GET ${at}`]: () => jsonResponse(copy()),
      [`POST ${at}/copy`]: () => {
        copied = true;
        return new Response('"bagian"\r\n', { headers: { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="data-pribadi-20270101.csv"' } });
      },
      [`POST ${at}/close`]: () => jsonResponse(copy({ status: 'DONE', closed_at: '2027-01-01T05:00:00Z', closed_by: OWNER, version: 4 })),
    });
    expect(await screen.findByRole('button', { name: 'Salinannya sudah dikirim' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Unduh salinannya' }));
    await waitFor(() => expect(saved).toEqual(['data-pribadi-20270101.csv']));
    await userEvent.click(await screen.findByRole('button', { name: 'Salinannya sudah dikirim' }));
    expect(await screen.findByText('Permintaannya selesai.')).toBeInTheDocument();
    expect(sent(api, `${at}/close`)).toEqual({ expected_version: 3 });
    expect(screen.queryByTestId('privacy-remains')).not.toBeInTheDocument();
  });

  it('closes without granting for a reason from the list', async () => {
    const api = show(ownerMe, <RequestView id={REQUEST_ID} />, {
      [`GET ${at}`]: () => jsonResponse(requestFixture({ kind: 'PERBAIKAN' })),
      [`POST ${at}/close`]: () => jsonResponse(requestFixture({ kind: 'PERBAIKAN', status: 'REFUSED', refusal: 'KEPT_BY_LAW', closed_by: OWNER, closed_at: '2027-01-01T05:00:00Z' })),
    });
    expect(await screen.findByRole('link', { name: 'halaman Bu Rina' })).toHaveAttribute('href', `/kopi/customers/${RINA.id}`);
    await userEvent.click(screen.getByRole('button', { name: 'Tutup dengan alasan' }));
    await userEvent.selectOptions(screen.getByLabelText('Alasannya'), 'KEPT_BY_LAW');
    await userEvent.click(screen.getByRole('button', { name: 'Tutup permintaan' }));
    expect(await screen.findByText('Yang diminta wajib disimpan untuk pembukuan')).toBeInTheDocument();
    const body = sent(api, `${at}/close`);
    expect(schemaErrors('RequestClose', body)).toEqual([]);
    expect(body).toEqual({ expected_version: 2, refusal: 'KEPT_BY_LAW' });
  });

  it('asks for no identity when nobody asked, and can keep the data', async () => {
    const api = show(ownerMe, <RequestView id={REQUEST_ID} />, {
      [`GET ${at}`]: () => jsonResponse(requestFixture({ received_via: 'RETENSI', identity_checked_at: null, identity_checked_by: null })),
      [`POST ${at}/close`]: () => jsonResponse(requestFixture({ received_via: 'RETENSI', status: 'REFUSED', refusal: 'WITHDRAWN', closed_by: OWNER, closed_at: '2027-01-01T05:00:00Z' })),
    });
    expect(await screen.findByRole('heading', { name: 'Hapus pelanggan yang lama tidak memesan' })).toBeInTheDocument();
    expect(screen.queryByText(/Pastikan siapa yang meminta/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Hapus datanya' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Simpan datanya' }));
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Simpan datanya' }));
    expect(await screen.findByText('Datanya tetap disimpan.')).toBeInTheDocument();
    expect(sent(api, `${at}/close`)).toEqual({ expected_version: 2, refusal: 'WITHDRAWN' });
  });
});
