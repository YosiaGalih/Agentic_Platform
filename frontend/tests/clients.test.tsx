import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ClientDetail } from '@/components/clients/ClientDetail';
import { ClientList } from '@/components/clients/ClientList';
import { ClientSettings } from '@/components/clients/ClientSettings';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import {
  administrator,
  CARD_ID,
  CLIENT_ID,
  CLIENT_PROJECT_ID,
  clientFixture,
  invoiceFixture,
  owner,
  profileFixture,
  PROFILE_ID,
  projectCardFixture,
  quoteFixture,
  quoteSummary,
  rateCardFixture,
  sales,
} from './clientFixtures';
import { BU, jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/clients',
  useSearchParams: () => new URLSearchParams(''),
}));

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);

type Routes = Parameters<typeof stubApi>[0];
const CLIENTS = '/api/v1/clients';
const CLIENT = `${CLIENTS}/${CLIENT_ID}`;
const CARDS = '/api/v1/client-rate-cards';
const PROFILES = '/api/v1/client-document-profiles';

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

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string): unknown {
  const call = api.calls.find((entry) => entry.method === method && entry.url.pathname === path);
  if (!call) {
    throw new Error(`no ${method} ${path}`);
  }
  return JSON.parse(String(call.init?.body));
}

beforeEach(() => {
  window.history.replaceState(null, '', '/clients');
});

afterEach(() => {
  setCsrfToken(null);
  setNavigateForTesting(null);
  push.mockReset();
});

describe('client list', () => {
  it('shows the Administrator names and statuses only: no contacts, no money, no new-client button', async () => {
    const api = renderWith(administrator, <ClientList />, {
      [`GET ${CLIENTS}`]: () => page([clientFixture({ details: null, display_name: `PT ${RLO}Rahasia` })]),
    });

    const row = await screen.findByTestId('client-row');
    expect(row).toHaveTextContent('PT');
    expect(row.textContent).not.toContain(RLO);
    expect(within(row).getByText('Aktif')).toBeInTheDocument();
    expect(screen.queryByText('Kontak')).not.toBeInTheDocument();
    expect(screen.queryByText(/budi@contoh/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Rp/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Klien baru' })).not.toBeInTheDocument();
    const listCall = api.calls.find((call) => call.url.pathname === CLIENTS);
    expect(listCall?.url.searchParams.get('business_unit_id')).toBe(BU.client.id);
  });

  it('shows Sales the contacts and creates a client with the API body', async () => {
    const user = userEvent.setup();
    const created = clientFixture({ id: CLIENT_ID, display_name: 'CV Baru' });
    const api = renderWith(sales, <ClientList />, {
      [`GET ${CLIENTS}`]: () => page([clientFixture()]),
      [`POST ${CLIENTS}`]: () => jsonResponse(created, { status: 201 }),
    });

    const row = await screen.findByTestId('client-row');
    expect(row).toHaveTextContent('Budi');
    expect(row).toHaveTextContent('budi@contoh.co.id');

    await user.click(screen.getByRole('button', { name: 'Klien baru' }));
    await user.type(screen.getByLabelText('Nama klien'), 'CV Baru');
    await user.type(screen.getByLabelText('Email'), 'halo@baru.id');
    await user.click(screen.getByRole('button', { name: 'Simpan klien' }));

    await waitFor(() => expect(push).toHaveBeenCalledWith(`/clients/${CLIENT_ID}`));
    const body = bodyOf(api, 'POST', CLIENTS);
    expect(schemaErrors('ClientCreate', body)).toEqual([]);
    expect(body).toEqual({
      business_unit_id: BU.client.id,
      display_name: 'CV Baru',
      contact_name: null,
      phone: null,
      email: 'halo@baru.id',
      billing_address: null,
      npwp: null,
      note: null,
    });
  });

  it('names the refused field in Indonesian', async () => {
    const user = userEvent.setup();
    renderWith(sales, <ClientList />, {
      [`GET ${CLIENTS}`]: () => page([]),
      [`POST ${CLIENTS}`]: () =>
        jsonResponse(
          { code: 'VALIDATION_FAILED', message: 'x', request_id: null, field_errors: [{ field: 'email', code: 'invalid_email' }] },
          { status: 400 },
        ),
    });

    await user.click(await screen.findByRole('button', { name: 'Klien baru' }));
    await user.type(screen.getByLabelText('Nama klien'), 'CV Baru');
    await user.type(screen.getByLabelText('Email'), 'bukan-email');
    await user.click(screen.getByRole('button', { name: 'Simpan klien' }));

    expect(await screen.findByText('Format email tidak valid.')).toBeInTheDocument();
    expect(screen.getByLabelText('Email')).toHaveAttribute('aria-invalid', 'true');
  });
});

const NO_CLIENT_MONEY = {
  'GET /api/v1/client-projects': () => page([]),
  'GET /api/v1/client-invoices': () => page([]),
};

describe('client detail', () => {
  it('shows Sales the projects of the client and what it still owes, per invoice', async () => {
    const api = renderWith(sales, <ClientDetail clientId={CLIENT_ID} />, {
      [`GET ${CLIENT}`]: () => jsonResponse(clientFixture()),
      'GET /api/v1/client-quotes': () => page([]),
      'GET /api/v1/client-projects': () => page([projectCardFixture({ title: 'Video Lebaran' })]),
      'GET /api/v1/client-invoices': () =>
        page([invoiceFixture({ number: 'INV/2026/0007', payment_status: 'PARTIALLY_PAID', paid_amount: '500000', outstanding: '1000000' })]),
    });

    const projects = (await screen.findByRole('heading', { name: 'Proyek' })).closest('section') as HTMLElement;
    expect(await within(projects).findByRole('link', { name: 'Video Lebaran' })).toHaveAttribute('href', `/clients/projects/${CLIENT_PROJECT_ID}`);
    const owed = (screen.getByRole('heading', { name: 'Piutang' })).closest('section') as HTMLElement;
    const row = await within(owed).findByTestId('invoice-row');
    expect(row).toHaveTextContent('INV/2026/0007');
    expect(row).toHaveTextContent('sisa Rp 1.000.000');
    expect(within(row).queryByRole('button', { name: 'Catat pembayaran' })).not.toBeInTheDocument();
    const projectCall = api.calls.find((call) => call.url.pathname === '/api/v1/client-projects');
    expect(projectCall?.url.searchParams.get('client_id')).toBe(CLIENT_ID);
    const invoiceCall = api.calls.find((call) => call.url.pathname === '/api/v1/client-invoices');
    expect(invoiceCall?.url.searchParams.get('client_id')).toBe(CLIENT_ID);
    expect(invoiceCall?.url.searchParams.get('state')).toBe('ISSUED');
  });

  it('shows the Administrator the name only and never asks for quotes', async () => {
    renderWith(administrator, <ClientDetail clientId={CLIENT_ID} />, {
      [`GET ${CLIENT}`]: () => jsonResponse(clientFixture({ details: null })),
    });

    expect(await screen.findByRole('heading', { name: 'PT Contoh Jaya' })).toBeInTheDocument();
    expect(screen.queryByText('Kontak')).not.toBeInTheDocument();
    expect(screen.queryByText('Penawaran')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ubah data klien' })).not.toBeInTheDocument();
  });

  it('offers no change of a client who was erased', async () => {
    renderWith(sales, <ClientDetail clientId={CLIENT_ID} />, {
      [`GET ${CLIENT}`]: () => jsonResponse(clientFixture({ display_name: 'Klien dihapus A1B2', status: 'ARCHIVED', erased: true })),
      'GET /api/v1/client-quotes': () => page([]),
      'GET /api/v1/client-invoices': () => page([]),
      'GET /api/v1/client-projects': () => page([]),
    });
    expect(await screen.findByRole('heading', { name: 'Klien dihapus A1B2' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ubah data klien' })).not.toBeInTheDocument();
  });

  it('shows Sales the contacts, the client quotes and the way to a new quote', async () => {
    const quote = quoteFixture({ number: 'PNW/2026/0001', status: 'SENT', display_status: 'SENT' });
    const api = renderWith(sales, <ClientDetail clientId={CLIENT_ID} />, {
      [`GET ${CLIENT}`]: () => jsonResponse(clientFixture()),
      'GET /api/v1/client-quotes': () => page([quoteSummary(quote)]),
      ...NO_CLIENT_MONEY,
    });

    expect(await screen.findByText('budi@contoh.co.id')).toBeInTheDocument();
    const row = await screen.findByTestId('quote-row');
    expect(row).toHaveTextContent('PNW/2026/0001');
    expect(row).toHaveTextContent('Rp 2.700.000');
    expect(row).toHaveTextContent('Terkirim');
    const quotesCall = api.calls.find((call) => call.url.pathname === '/api/v1/client-quotes');
    expect(quotesCall?.url.searchParams.get('client_id')).toBe(CLIENT_ID);
    expect(screen.getByRole('link', { name: 'Buat penawaran' })).toHaveAttribute(
      'href',
      `/clients/quotes?new=1&client=${CLIENT_ID}`,
    );
  });

  it('sends only the changed fields with the expected version', async () => {
    const user = userEvent.setup();
    const api = renderWith(sales, <ClientDetail clientId={CLIENT_ID} />, {
      [`GET ${CLIENT}`]: () => jsonResponse(clientFixture({ version: 3 })),
      'GET /api/v1/client-quotes': () => page([]),
      ...NO_CLIENT_MONEY,
      [`PATCH ${CLIENT}`]: () => jsonResponse(clientFixture({ version: 4, details: { ...clientFixture().details!, phone: null } })),
    });

    await user.click(await screen.findByRole('button', { name: 'Ubah data klien' }));
    await user.clear(screen.getByLabelText('Telepon'));
    await user.click(screen.getByRole('button', { name: 'Simpan klien' }));

    await waitFor(() => expect(api.calls.some((call) => call.method === 'PATCH')).toBe(true));
    const body = bodyOf(api, 'PATCH', CLIENT);
    expect(schemaErrors('ClientUpdate', body)).toEqual([]);
    expect(body).toEqual({ expected_version: 3, phone: null });
  });
});

/** A new version starts from the active one, so its button works only once the versions have loaded. */
async function findEnabledButton(name: string) {
  const button = await screen.findByRole('button', { name });
  await waitFor(() => expect(button).toBeEnabled());
  return button;
}

describe('client settings', () => {
  function settingsRoutes(overrides: Routes = {}): Routes {
    return {
      [`GET ${CARDS}`]: () => page([rateCardFixture()]),
      [`GET ${PROFILES}`]: () => page([profileFixture()]),
      ...overrides,
    };
  }

  it('shows the active rate card and the bank account that quotes print', async () => {
    renderWith(owner, <ClientSettings />, settingsRoutes());

    const card = await screen.findByTestId('rate-card-version');
    expect(card).toHaveTextContent('Versi 1');
    expect(card).toHaveTextContent('Aktif');
    expect(card).toHaveTextContent('Video promosi 30 detik');
    expect(card).toHaveTextContent('Rp 1.500.000');
    const profile = await screen.findByTestId('profile-version');
    expect(profile).toHaveTextContent('BCA');
    expect(profile).toHaveTextContent('1234567890');
    expect(profile).toHaveTextContent('KBT Studio');
  });

  it('saves a new rate card draft with prices as strings and activates it', async () => {
    const user = userEvent.setup();
    const draft = rateCardFixture({ id: CARD_ID, status: 'DRAFT', version_number: 2, version: 1, activated_at: null, activated_by: null });
    const api = renderWith(owner, <ClientSettings />, settingsRoutes({
      [`GET ${CARDS}`]: () => page([]),
      [`POST ${CARDS}`]: () => jsonResponse(draft, { status: 201 }),
      [`POST ${CARDS}/${CARD_ID}/activate`]: () => jsonResponse({ ...draft, status: 'ACTIVE', version: 2 }),
    }));

    await user.click(await findEnabledButton('Buat rate card'));
    const item = screen.getByTestId('rate-card-item');
    await user.type(within(item).getByLabelText('Kode'), 'VIDEO_30S');
    await user.type(within(item).getByLabelText('Nama'), 'Video promosi 30 detik');
    await user.type(within(item).getByLabelText('Harga (Rp)'), '1.500.000');
    await user.type(within(item).getByLabelText('Durasi dasar (detik)'), '30');
    await user.clear(within(item).getByLabelText('Jatah revisi'));
    await user.type(within(item).getByLabelText('Jatah revisi'), '2');
    await user.click(screen.getByRole('button', { name: 'Simpan draf rate card' }));

    await screen.findByText('Versi 2');
    const body = bodyOf(api, 'POST', CARDS);
    expect(schemaErrors('RateCardCreate', body)).toEqual([]);
    expect(body).toEqual({
      business_unit_id: BU.client.id,
      max_discount_percent: 20,
      default_dp_percent: 50,
      items: [
        {
          code: 'VIDEO_30S',
          kind: 'PACKAGE',
          name: 'Video promosi 30 detik',
          description: null,
          unit_price: '1500000',
          unit: 'PER_PACKAGE',
          base_duration_s: 30,
          revision_allowance: 2,
          creates_video: true,
        },
      ],
    });

    await user.click(screen.getByRole('button', { name: 'Aktifkan versi 2' }));
    await waitFor(() => expect(bodyOf(api, 'POST', `${CARDS}/${CARD_ID}/activate`)).toEqual({ expected_version: 1 }));
  });

  it('refuses a price with decimals instead of saving a hundred times more', async () => {
    const user = userEvent.setup();
    const api = renderWith(owner, <ClientSettings />, settingsRoutes({ [`GET ${CARDS}`]: () => page([]) }));

    await user.click(await findEnabledButton('Buat rate card'));
    const item = screen.getByTestId('rate-card-item');
    await user.type(within(item).getByLabelText('Kode'), 'VIDEO_30S');
    await user.type(within(item).getByLabelText('Nama'), 'Video promosi 30 detik');
    await user.type(within(item).getByLabelText('Harga (Rp)'), '1500000.00');
    await user.click(screen.getByRole('button', { name: 'Simpan draf rate card' }));

    expect(await within(item).findByText('Tulis rupiah utuh tanpa desimal, misalnya 1500000 atau 1.500.000.')).toBeInTheDocument();
    expect(api.calls.some((call) => call.method === 'POST' && call.url.pathname === CARDS)).toBe(false);
  });

  it('creates a document profile draft with the bank account to print', async () => {
    const user = userEvent.setup();
    const draft = profileFixture({ id: PROFILE_ID, status: 'DRAFT', version_number: 2, version: 1 });
    const api = renderWith(owner, <ClientSettings />, settingsRoutes({
      [`POST ${PROFILES}`]: () => jsonResponse(draft, { status: 201 }),
    }));

    await user.click(await findEnabledButton('Buat profil baru'));
    const form = screen.getByTestId('profile-form');
    // The form starts from the active profile, so a correction changes only what differs.
    expect(within(form).getByLabelText('Nama usaha')).toHaveValue('KOPI BUKA TUTUP Studio');
    await user.clear(within(form).getByLabelText('Nomor rekening'));
    await user.type(within(form).getByLabelText('Nomor rekening'), '9876543210');
    await user.click(within(form).getByRole('button', { name: 'Simpan draf profil' }));

    await waitFor(() => expect(api.calls.some((call) => call.method === 'POST' && call.url.pathname === PROFILES)).toBe(true));
    const body = bodyOf(api, 'POST', PROFILES);
    expect(schemaErrors('DocumentProfileCreate', body)).toEqual([]);
    expect(body).toMatchObject({ business_unit_id: BU.client.id, bank_account_number: '9876543210', bank_name: 'BCA' });
  });

  it.each([
    ['Buat rate card', CARDS],
    ['Buat profil baru', PROFILES],
  ])('offers "%s" only once the active version is known, so its form never starts empty', async (name, path) => {
    let answer: () => void = () => undefined;
    const loaded = new Promise<void>((resolve) => (answer = resolve));
    const routes = settingsRoutes();
    renderWith(owner, <ClientSettings />, {
      ...routes,
      [`GET ${path}`]: async (request) => {
        await loaded;
        return routes[`GET ${path}`]!(request);
      },
    });

    expect(await screen.findByRole('button', { name })).toBeDisabled();
    answer();
    await findEnabledButton(name);
  });

  it('is closed to Sales, who cannot manage the rate card', async () => {
    renderWith(sales, <ClientSettings />, {});

    expect(await screen.findByRole('alert')).toHaveTextContent('Akses ditolak');
  });
});
