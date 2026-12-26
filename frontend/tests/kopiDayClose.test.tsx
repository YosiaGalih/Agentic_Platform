import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { DayClosePanel } from '@/components/kopi/DayClosePanel';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { KopiDayClose, KopiDayClosePreview, Me } from '@/lib/types';

import { jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { dayClosePreviewFixture, drawerFixture, FINANCE_ID, finance, kasir, KOPI, kopiSettingsFixture, ORDER_ID, TODAY } from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

const search = vi.hoisted(() => ({ current: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/kopi/day-close',
  useSearchParams: () => new URLSearchParams(search.current),
}));

type Routes = Parameters<typeof stubApi>[0];
type Api = ReturnType<typeof stubApi>;

const PREVIEW = `${KOPI}/day-closes/${TODAY}/preview`;
const CLOSES = `${KOPI}/day-closes`;

function closeFixture(overrides: Partial<KopiDayClose> = {}): KopiDayClose {
  return {
    id: '82000000-0000-4000-8000-000000000001',
    business_unit_id: finance.business_units[0]!.id,
    business_date: TODAY,
    expected: { cash: '303000', qris: '35900', transfer: '0' },
    counted: { cash: '300000', qris: '35900', transfer: '0' },
    difference: { cash: '-3000', qris: '0', transfer: '0' },
    note: 'Kembalian kurang',
    closed_by: FINANCE_ID,
    closed_at: '2026-12-20T15:00:00Z',
    closed_by_recorder: false,
    ...overrides,
  };
}

function renderPanel(me: Me, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${KOPI}/cash-movements`]: () => jsonResponse(drawerFixture()),
    [`GET ${KOPI}/settings`]: () => jsonResponse(kopiSettingsFixture()),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <DayClosePanel />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function previewCalls(api: Api, path = PREVIEW) {
  return api.calls.filter((entry) => entry.method === 'GET' && entry.url.pathname === path);
}

/** Answers the preview the way the API would for what was counted: the differences are the stub's, not the page's. */
function answering(differences: (counted: URLSearchParams) => Partial<KopiDayClosePreview>) {
  return ({ url }: { url: URL }) => jsonResponse(dayClosePreviewFixture(differences(url.searchParams)));
}

beforeEach(() => {
  search.current = '';
  window.history.replaceState(null, '', '/kopi/day-close');
  window.sessionStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
  setNavigateForTesting(null);
});

describe('DayClosePanel', () => {
  it('shows what each method should hold on the current business date, with the parts of the cash', async () => {
    renderPanel(finance, { [`GET ${PREVIEW}`]: () => jsonResponse(dayClosePreviewFixture()) });
    const cash = await screen.findByTestId('kopi-close-row-cash');
    expect(within(cash).getByText('Rp 303.000')).toBeInTheDocument();
    expect(within(screen.getByTestId('kopi-close-row-qris')).getByText('Rp 35.900')).toBeInTheDocument();
    const parts = screen.getByTestId('kopi-close-parts');
    expect(parts).toHaveTextContent('Modal awal: Rp 200.000');
    expect(parts).toHaveTextContent('Tunai diterima: Rp 185.000');
    expect(parts).toHaveTextContent('Refund tunai: Rp 33.000');
    expect(parts).toHaveTextContent('Kas keluar: Rp 49.000');
    expect(screen.getByRole('heading', { name: `Tutup hari ${TODAY}` })).toBeInTheDocument();
  });

  it('asks the API for the differences of what was counted and shows its answer, never its own subtraction', async () => {
    const user = userEvent.setup();
    const api = renderPanel(finance, {
      [`GET ${PREVIEW}`]: answering((counted) =>
        counted.get('counted_cash') === '300000'
          ? {
              counted: { cash: '300000', qris: null, transfer: null },
              // Not 303000 − 300000: the page must show what the API says.
              differences: { cash: '-1234', qris: null, transfer: null },
              note_required: true,
            }
          : {},
      ),
    });
    await user.type(await screen.findByLabelText('Tunai dihitung (Rp)'), '300.000');
    const cash = screen.getByTestId('kopi-close-row-cash');
    await waitFor(() => expect(within(cash).getByText('−Rp 1.234 (kurang)')).toBeInTheDocument());
    expect(previewCalls(api).at(-1)?.url.searchParams.get('counted_cash')).toBe('300000');
    expect(previewCalls(api).at(-1)?.url.searchParams.get('business_unit_id')).toBe(finance.business_units[0]!.id);
  });

  it('keeps the close disabled while a difference has no note, and says so', async () => {
    const user = userEvent.setup();
    renderPanel(finance, {
      [`GET ${PREVIEW}`]: answering((counted) =>
        counted.get('counted_cash')
          ? {
              counted: { cash: '300000', qris: '35900', transfer: '0' },
              differences: { cash: '-3000', qris: '0', transfer: '0' },
              note_required: true,
            }
          : {},
      ),
    });
    await user.type(await screen.findByLabelText('Tunai dihitung (Rp)'), '300000');
    await user.type(screen.getByLabelText('QRIS menurut mutasi (Rp)'), '35900');
    await user.type(screen.getByLabelText('Transfer menurut mutasi (Rp)'), '0');
    await screen.findByText('Ada selisih: tulis catatan penjelasannya sebelum menutup hari.');
    expect(screen.getByRole('button', { name: 'Tutup hari…' })).toBeDisabled();
    await user.type(screen.getByLabelText('Catatan selisih'), 'Kembalian kurang');
    expect(screen.getByRole('button', { name: 'Tutup hari…' })).toBeEnabled();
    expect(screen.queryByText('Ada selisih: tulis catatan penjelasannya sebelum menutup hari.')).toBeNull();
  });

  it('links the open and unpaid orders the close waits for', async () => {
    renderPanel(finance, {
      [`GET ${PREVIEW}`]: () =>
        jsonResponse(
          dayClosePreviewFixture({
            open_orders: [{ id: ORDER_ID, number: 'PSN/20261220/0002' }],
            unpaid_direct_orders: [{ id: '70000000-0000-4000-8000-000000000009', number: 'PSN/20261220/0004', remaining: '15000' }],
          }),
        ),
    });
    const open = await screen.findByRole('link', { name: 'PSN/20261220/0002' });
    expect(open).toHaveAttribute('href', `/kopi/orders/${ORDER_ID}`);
    const unpaid = screen.getByRole('link', { name: 'PSN/20261220/0004' });
    expect(unpaid).toHaveAttribute('href', '/kopi/orders/70000000-0000-4000-8000-000000000009');
    expect(screen.getByTestId('kopi-close-unpaid')).toHaveTextContent('sisa Rp 15.000');
    expect(screen.getByRole('button', { name: 'Tutup hari…' })).toBeDisabled();
  });

  it('warns the closer who recorded payments or drawer entries that day', async () => {
    renderPanel(finance, { [`GET ${PREVIEW}`]: () => jsonResponse(dayClosePreviewFixture({ closer_recorded: true })) });
    expect(await screen.findByTestId('kopi-close-recorder')).toHaveTextContent('ditutup oleh pencatat');
  });

  it('closes the day with the counted amounts, the note and one Idempotency-Key', async () => {
    const user = userEvent.setup();
    let closed: KopiDayClose | null = null;
    const api = renderPanel(finance, {
      [`GET ${PREVIEW}`]: answering((counted) =>
        closed
          ? { closed: true, close: closed, counted: closed.counted, differences: closed.difference }
          : counted.get('counted_transfer') !== null
            ? {
                counted: { cash: '300000', qris: '35900', transfer: '0' },
                differences: { cash: '-3000', qris: '0', transfer: '0' },
                note_required: true,
              }
            : {},
      ),
      [`POST ${CLOSES}`]: () => {
        closed = closeFixture();
        return jsonResponse(closed, { status: 201 });
      },
    });
    await user.type(await screen.findByLabelText('Tunai dihitung (Rp)'), '300.000');
    await user.type(screen.getByLabelText('QRIS menurut mutasi (Rp)'), '35.900');
    await user.type(screen.getByLabelText('Transfer menurut mutasi (Rp)'), '0');
    await user.type(screen.getByLabelText('Catatan selisih'), 'Kembalian kurang');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Tutup hari…' })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: 'Tutup hari…' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Hari usaha yang sudah ditutup tidak bisa dibuka lagi');
    expect(within(dialog).getByTestId('kopi-day-close-current')).toHaveTextContent(
      'Ini hari usaha berjalan: setelah ditutup, tidak ada pesanan, pembayaran, refund atau kas laci yang bisa dicatat sampai hari usaha berikutnya dimulai pukul 04.00 WIB.',
    );
    expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus();
    await user.click(within(dialog).getByRole('button', { name: 'Tutup hari' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const post = api.calls.find((entry) => entry.method === 'POST' && entry.url.pathname === CLOSES);
    const body = JSON.parse(String(post?.init?.body));
    expect(body).toEqual({
      business_unit_id: finance.business_units[0]!.id,
      business_date: TODAY,
      counted: { cash: '300000', qris: '35900', transfer: '0' },
      note: 'Kembalian kurang',
    });
    expect(schemaErrors('KopiDayCloseIn', body)).toEqual([]);
    expect(new Headers(post?.init?.headers).get('Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
    expect(await screen.findByText(`Hari usaha ${TODAY} sudah ditutup.`)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tutup hari…' })).toBeNull();
  });

  it('sends the closer to the MFA step-up and back to the dialog with the counted amounts and the note', async () => {
    const user = userEvent.setup();
    const navigate = vi.fn();
    setNavigateForTesting(navigate);
    renderPanel(finance, {
      [`GET ${PREVIEW}`]: answering((counted) =>
        counted.get('counted_transfer') !== null
          ? { counted: { cash: '303000', qris: '35900', transfer: '0' }, differences: { cash: '0', qris: '0', transfer: '0' } }
          : {},
      ),
      [`POST ${CLOSES}`]: () => jsonResponse({ code: 'STEP_UP_REQUIRED', message: 'x', request_id: 'r' }, { status: 401 }),
    });
    await user.type(await screen.findByLabelText('Tunai dihitung (Rp)'), '303000');
    await user.type(screen.getByLabelText('QRIS menurut mutasi (Rp)'), '35900');
    await user.type(screen.getByLabelText('Transfer menurut mutasi (Rp)'), '0');
    await user.type(screen.getByLabelText('Catatan selisih'), 'Semua cocok');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Tutup hari…' })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: 'Tutup hari…' }));
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Tutup hari' }));
    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    expect(navigate).toHaveBeenCalledWith(
      `/api/v1/auth/login?step_up=1&return_to=${encodeURIComponent(`/kopi/day-close?date=${TODAY}&cash=303000&qris=35900&transfer=0&close=1`)}`,
    );
  });

  it('opens the dialog again from the address with the counted amounts and the note kept in this tab', async () => {
    search.current = `date=${TODAY}&cash=303000&qris=35900&transfer=0&close=1`;
    window.sessionStorage.setItem(`kbt.kopi.dayclose.note.${finance.business_units[0]!.id}.${TODAY}`, 'Semua cocok');
    const api = renderPanel(finance, {
      [`GET ${PREVIEW}`]: () =>
        jsonResponse(dayClosePreviewFixture({ counted: { cash: '303000', qris: '35900', transfer: '0' }, differences: { cash: '0', qris: '0', transfer: '0' } })),
    });
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus());
    expect(screen.getByLabelText('Tunai dihitung (Rp)')).toHaveValue('303000');
    expect(screen.getByLabelText('Catatan selisih')).toHaveValue('Semua cocok');
    expect(previewCalls(api).at(-1)?.url.searchParams.get('counted_qris')).toBe('35900');
  });

  it('shows a closed date with its close and no form', async () => {
    renderPanel(finance, {
      [`GET ${PREVIEW}`]: () => jsonResponse(dayClosePreviewFixture({ closed: true, close: closeFixture({ closed_by_recorder: true }) })),
    });
    expect(await screen.findByText(`Hari usaha ${TODAY} sudah ditutup.`)).toBeInTheDocument();
    expect(screen.getByTestId('kopi-close-row-cash')).toHaveTextContent('−Rp 3.000 (kurang)');
    expect(screen.getByText('Kembalian kurang')).toBeInTheDocument();
    expect(screen.getByTestId('kopi-close-recorder')).toHaveTextContent('ditutup oleh pencatat');
    expect(screen.queryByLabelText('Tunai dihitung (Rp)')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Tutup hari…' })).toBeNull();
  });

  it('takes the current business date from the unit settings, so the night before the cut-off is still that day', async () => {
    const night = `${KOPI}/day-closes/2026-12-19/preview`;
    const api = renderPanel(finance, {
      [`GET ${KOPI}/settings`]: () => jsonResponse(kopiSettingsFixture({ business_date: '2026-12-19' })),
      [`GET ${night}`]: () => jsonResponse(dayClosePreviewFixture({ business_date: '2026-12-19' })),
    });
    expect(await screen.findByRole('heading', { name: 'Tutup hari 2026-12-19' })).toBeInTheDocument();
    expect(previewCalls(api, night)).not.toHaveLength(0);
    expect(previewCalls(api)).toHaveLength(0);
  });

  it('does not warn about stopping sales when an earlier date is closed', async () => {
    const earlier = `${KOPI}/day-closes/2026-12-19/preview`;
    search.current = 'date=2026-12-19&cash=0&qris=0&transfer=0&close=1';
    renderPanel(finance, {
      [`GET ${earlier}`]: () =>
        jsonResponse(
          dayClosePreviewFixture({
            business_date: '2026-12-19',
            counted: { cash: '0', qris: '0', transfer: '0' },
            differences: { cash: '0', qris: '0', transfer: '0' },
          }),
        ),
    });
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Hari usaha yang sudah ditutup tidak bisa dibuka lagi');
    expect(within(dialog).queryByTestId('kopi-day-close-current')).toBeNull();
  });

  it('lists earlier dates still open, each opening its own preview', async () => {
    const user = userEvent.setup();
    const earlier = `${KOPI}/day-closes/2026-12-19/preview`;
    const api = renderPanel(finance, {
      [`GET ${PREVIEW}`]: () => jsonResponse(dayClosePreviewFixture({ unclosed_earlier_dates: ['2026-12-19'] })),
      [`GET ${earlier}`]: () => jsonResponse(dayClosePreviewFixture({ business_date: '2026-12-19' })),
    });
    await user.click(await screen.findByRole('button', { name: '2026-12-19' }));
    expect(await screen.findByRole('heading', { name: 'Tutup hari 2026-12-19' })).toBeInTheDocument();
    expect(previewCalls(api, earlier)).not.toHaveLength(0);
  });

  it('tells a reader without kopi.dayclose.manage that closing the day is not theirs', async () => {
    renderPanel(kasir, {});
    expect(await screen.findByText('Tutup hari dikerjakan Finance atau Owner KOPI BUKA TUTUP.')).toBeInTheDocument();
  });
});
