import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ItemList } from '@/components/kopi/ItemList';
import { KopiSettings } from '@/components/kopi/KopiSettings';
import { ProductDetail } from '@/components/kopi/ProductDetail';
import { ProductList } from '@/components/kopi/ProductList';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import { BU, jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import {
  finance,
  ITEM_IDS,
  itemFixture,
  kasir,
  KOPI,
  kopiAdministrator,
  kopiOwner,
  priceFixture,
  PRODUCT_ID,
  productFixture,
  RECIPE_ID,
  channelFixture,
  CHANNEL_ID,
  recipeCostFixture,
  recipeFixture,
  stockRowFixture,
} from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/kopi/items',
  useSearchParams: () => new URLSearchParams(''),
}));

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);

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

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string): unknown {
  const call = api.calls.find((entry) => entry.method === method && entry.url.pathname === path);
  if (!call) {
    throw new Error(`no ${method} ${path}`);
  }
  return JSON.parse(String(call.init?.body));
}

const STOCK_ROWS = [
  stockRowFixture(),
  stockRowFixture({
    item_id: ITEM_IDS.oat,
    code: 'SUSU_OAT',
    name: `Susu ${RLO}oat`,
    on_hand: '-120.000',
    negative: true,
    below_min: true,
  }),
];

beforeEach(() => {
  window.history.replaceState(null, '', '/kopi/items');
});

afterEach(() => {
  setCsrfToken(null);
  setNavigateForTesting(null);
  push.mockReset();
});

describe('Bahan & Stok', () => {
  it('shows Sales/CS the stock and its flags without any cost column or new-item button', async () => {
    const api = renderWith(kasir, <ItemList />, {
      [`GET ${KOPI}/stock`]: () => jsonResponse({ items: STOCK_ROWS }),
    });

    const rows = await screen.findAllByTestId('kopi-stock-row');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('12.000 ml');
    expect(rows[1]).toHaveTextContent('\u2212120 ml');
    expect(within(rows[1] as HTMLElement).getByText('Negatif')).toBeInTheDocument();
    expect(rows[1]?.textContent).not.toContain(RLO);
    expect(screen.queryByRole('columnheader', { name: 'Biaya rata-rata' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Nilai' })).not.toBeInTheDocument();
    expect(screen.queryByText(/Rp/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Bahan baru' })).not.toBeInTheDocument();
    const call = api.calls.find((entry) => entry.url.pathname === `${KOPI}/stock`);
    expect(call?.url.searchParams.get('business_unit_id')).toBe(BU.kopi.id);
  });

  it('shows Finance the moving average and the value of each item', async () => {
    renderWith(finance, <ItemList />, {
      [`GET ${KOPI}/stock`]: () =>
        jsonResponse({ items: [stockRowFixture({ avg_cost: '26.086957', value: '313043.4840' })] }),
    });

    const row = await screen.findByTestId('kopi-stock-row');
    expect(screen.getByRole('columnheader', { name: 'Biaya rata-rata' })).toBeInTheDocument();
    expect(row).toHaveTextContent('Rp 26,09');
    expect(row).toHaveTextContent('Rp 313.043');
  });

  it('lets the Administrator read the stock without values', async () => {
    renderWith(kopiAdministrator, <ItemList />, {
      [`GET ${KOPI}/stock`]: () => jsonResponse({ items: [stockRowFixture()] }),
    });

    await screen.findByTestId('kopi-stock-row');
    expect(screen.queryByRole('columnheader', { name: 'Nilai' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Bahan baru' })).not.toBeInTheDocument();
  });

  it('lets the Owner create an item with the body the API declares', async () => {
    const user = userEvent.setup();
    const created = itemFixture({ id: ITEM_IDS.gula, code: 'GULA_AREN', name: 'Gula aren', base_unit: 'GRAM' });
    const api = renderWith(kopiOwner, <ItemList />, {
      [`GET ${KOPI}/stock`]: () => jsonResponse({ items: [] }),
      [`POST ${KOPI}/items`]: () => jsonResponse(created, { status: 201 }),
    });

    await user.click(await screen.findByRole('button', { name: 'Bahan baru' }));
    await user.type(screen.getByLabelText('Kode'), 'GULA_AREN');
    await user.type(screen.getByLabelText('Nama'), 'Gula aren');
    await user.selectOptions(screen.getByLabelText('Satuan dasar'), 'GRAM');
    await user.type(screen.getByLabelText('Nama satuan beli (opsional)'), 'KG');
    await user.type(screen.getByLabelText('Isi satuan beli (dalam satuan dasar)'), '1000');
    await user.clear(screen.getByLabelText('Stok minimum'));
    await user.type(screen.getByLabelText('Stok minimum'), '500');
    await user.click(screen.getByRole('button', { name: 'Simpan barang' }));

    await waitFor(() => expect(push).toHaveBeenCalledWith(`/kopi/items/${ITEM_IDS.gula}`));
    const body = bodyOf(api, 'POST', `${KOPI}/items`);
    expect(body).toEqual({
      business_unit_id: BU.kopi.id,
      code: 'GULA_AREN',
      name: 'Gula aren',
      kind: 'BAHAN',
      base_unit: 'GRAM',
      purchase_unit_name: 'KG',
      purchase_factor: '1000',
      min_stock: '500',
    });
    expect(schemaErrors('ItemCreate', body)).toEqual([]);
  });
});

describe('Produk & Harga', () => {
  it('lists products for the Administrator without a new-product button', async () => {
    renderWith(kopiAdministrator, <ProductList />, {
      [`GET ${KOPI}/products`]: () =>
        jsonResponse({ items: [productFixture(), productFixture({ id: 'p2', code: 'KOPI_BOTOL_1L', name: 'Kopi Botol 1L', kind: 'STOK', position: 2 })] }),
    });

    const rows = await screen.findAllByTestId('kopi-product-row');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Kopi Susu');
    expect(within(rows[0] as HTMLElement).getByRole('link')).toHaveAttribute('href', `/kopi/products/${PRODUCT_ID}`);
    expect(rows[1]).toHaveTextContent('Stok (produksi batch)');
    expect(screen.queryByRole('button', { name: 'Produk baru' })).not.toBeInTheDocument();
  });

  it('shows Finance the HPP of the active recipe', async () => {
    const api = renderWith(finance, <ProductDetail productId={PRODUCT_ID} />, {
      [`GET ${KOPI}/products`]: () => jsonResponse({ items: [productFixture()] }),
      [`GET ${KOPI}/products/${PRODUCT_ID}/recipes`]: () => jsonResponse({ items: [recipeFixture()] }),
      [`GET ${KOPI}/products/${PRODUCT_ID}/prices`]: () => jsonResponse({ items: [priceFixture()] }),
      [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [] }),
      [`GET ${KOPI}/items`]: () => jsonResponse({ items: [itemFixture()] }),
      [`GET ${KOPI}/recipes/${RECIPE_ID}/cost`]: () => jsonResponse(recipeCostFixture()),
    });

    const hpp = await screen.findByTestId('kopi-recipe-cost');
    expect(hpp).toHaveTextContent('Rp 9.222');
    expect(hpp).toHaveTextContent('BESAR');
    expect(hpp).toHaveTextContent('+Rp 300');
    expect(screen.getByTestId('kopi-current-price')).toHaveTextContent('Rp 22.000');
    expect(api.calls.some((call) => call.url.pathname === `${KOPI}/recipes/${RECIPE_ID}/cost`)).toBe(true);
  });

  it('never asks Sales/CS for an HPP and shows no HPP panel', async () => {
    const api = renderWith(kasir, <ProductDetail productId={PRODUCT_ID} />, {
      [`GET ${KOPI}/products`]: () => jsonResponse({ items: [productFixture()] }),
      [`GET ${KOPI}/products/${PRODUCT_ID}/recipes`]: () => jsonResponse({ items: [recipeFixture()] }),
      [`GET ${KOPI}/products/${PRODUCT_ID}/prices`]: () => jsonResponse({ items: [priceFixture()] }),
      [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [] }),
      [`GET ${KOPI}/items`]: () => jsonResponse({ items: [itemFixture()] }),
    });

    await screen.findByTestId('kopi-recipe');
    expect(screen.queryByTestId('kopi-recipe-cost')).not.toBeInTheDocument();
    expect(screen.queryByText('HPP per unit')).not.toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.endsWith('/cost'))).toBe(false);
  });
});

describe('Pengaturan Kopi', () => {
  const settingsRoutes = (extra: Routes = {}): Routes => ({
    [`GET ${KOPI}/settings`]: () => jsonResponse({ business_unit_id: BU.kopi.id, day_cutoff_hour: 4, business_date: '2026-12-23' }),
    [`GET ${KOPI}/channels`]: () => jsonResponse({ items: [channelFixture()] }),
    [`GET ${KOPI}/channels/${CHANNEL_ID}/promos`]: () => jsonResponse({ items: [] }),
    [`GET ${KOPI}/discount-policy`]: () => jsonResponse({ business_unit_id: BU.kopi.id, max_manual_percent: 10, version_number: null }),
    [`GET ${KOPI}/suppliers`]: () => jsonResponse({ items: [] }),
    ...extra,
  });

  it('is closed to Sales/CS, who cannot manage the catalog', async () => {
    const api = renderWith(kasir, <KopiSettings />, settingsRoutes());
    expect(await screen.findByText(/Pengaturan Kopi hanya terbuka/)).toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.startsWith(KOPI))).toBe(false);
  });

  it('lets the Owner move the cutoff hour and publish a platform fee with the bodies the API declares', async () => {
    const user = userEvent.setup();
    const api = renderWith(kopiOwner, <KopiSettings />, settingsRoutes({
      [`PUT ${KOPI}/settings`]: () => jsonResponse({ business_unit_id: BU.kopi.id, day_cutoff_hour: 5, business_date: '2026-12-23' }),
      [`POST ${KOPI}/channels/${CHANNEL_ID}/fees`]: () => jsonResponse(channelFixture({ fee_percent: '15.00', fee_version: 2 }), { status: 201 }),
    }));

    expect(await screen.findByText(/Tanggal usaha hari ini: 2026-12-23/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Hari usaha dimulai pukul (WIB)'), '5');
    await user.click(screen.getByRole('button', { name: 'Simpan jam' }));
    await screen.findByText('Jam pergantian hari disimpan.');
    const cutoff = bodyOf(api, 'PUT', `${KOPI}/settings`);
    expect(cutoff).toEqual({ business_unit_id: BU.kopi.id, day_cutoff_hour: 5 });
    expect(schemaErrors('SettingsUpdate', cutoff)).toEqual([]);

    const fee = screen.getByLabelText('Potongan platform Pesan antar (%)');
    await user.clear(fee);
    await user.type(fee, '15');
    await user.click(screen.getByRole('button', { name: 'Terbitkan potongan' }));
    await screen.findByText('Potongan platform diterbitkan.');
    const feeBody = bodyOf(api, 'POST', `${KOPI}/channels/${CHANNEL_ID}/fees`);
    expect(feeBody).toEqual({ fee_percent: '15' });
    expect(schemaErrors('FeeCreate', feeBody)).toEqual([]);
  });

  it('says the store pays for a channel promo, as the order total and net sales count it', async () => {
    renderWith(kopiOwner, <KopiSettings />, settingsRoutes());

    // docs/phase-5/DESIGN.md section 5.1 #8: the promo comes off the order total and the store's net sales.
    expect(await screen.findByText(/Promo ditanggung toko/)).toBeInTheDocument();
    expect(screen.queryByText(/ditanggung platform/)).toBeNull();
  });

  it('refuses a discount limit that is not a whole percent without calling the API', async () => {
    const user = userEvent.setup();
    const api = renderWith(kopiOwner, <KopiSettings />, settingsRoutes());

    const limit = await screen.findByLabelText('Diskon manual tanpa persetujuan, paling banyak (%)');
    await user.clear(limit);
    await user.type(limit, '12,5');
    await user.click(screen.getByRole('button', { name: 'Terbitkan kebijakan' }));

    expect(await screen.findByText('Nilai tidak valid.')).toBeInTheDocument();
    expect(api.calls.some((call) => call.method === 'POST' && call.url.pathname === `${KOPI}/discount-policy`)).toBe(false);
  });
});
