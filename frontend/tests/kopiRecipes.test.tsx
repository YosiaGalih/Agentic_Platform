import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { PriceEditor } from '@/components/kopi/PriceEditor';
import { RecipeEditor } from '@/components/kopi/RecipeEditor';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';

import { jsonResponse, stubApi } from './fixtures';
import {
  CHANNEL_ID,
  channelFixture,
  DRAFT_ID,
  ITEM_IDS,
  itemFixture,
  KOPI,
  priceFixture,
  PRODUCT_ID,
  productFixture,
  RECIPE_ID,
  recipeFixture,
} from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => `/kopi/products/${PRODUCT_ID}`,
  useSearchParams: () => new URLSearchParams(''),
}));

type Routes = Parameters<typeof stubApi>[0];

function renderWith(view: ReactNode, routes: Routes) {
  const api = stubApi(routes);
  render(view);
  return api;
}

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string): unknown {
  const call = api.calls.find((entry) => entry.method === method && entry.url.pathname === path);
  if (!call) {
    throw new Error(`no ${method} ${path}`);
  }
  return JSON.parse(String(call.init?.body));
}

const ITEMS = [
  itemFixture({ id: ITEM_IDS.kopi, code: 'KOPI', name: 'Kopi bubuk', base_unit: 'GRAM' }),
  itemFixture(),
  itemFixture({ id: ITEM_IDS.gelas12, code: 'GELAS_12OZ', name: 'Gelas 12 oz', kind: 'KEMASAN', base_unit: 'PCS' }),
  itemFixture({ id: ITEM_IDS.gelas16, code: 'GELAS_16OZ', name: 'Gelas 16 oz', kind: 'KEMASAN', base_unit: 'PCS' }),
];

const DRAFT = recipeFixture({ id: DRAFT_ID, status: 'DRAFT', version_number: 2, version: 3, activated_at: null });

afterEach(() => {
  setCsrfToken(null);
  setNavigateForTesting(null);
});

describe('recipe editor', () => {
  it('shows each RECIPE_INVALID problem of a draft in Indonesian, per item', async () => {
    const user = userEvent.setup();
    const api = renderWith(
      <RecipeEditor recipe={DRAFT} items={ITEMS} canManage createPath={`${KOPI}/products/${PRODUCT_ID}/recipes`} onChanged={vi.fn()} />,
      {
        [`POST ${KOPI}/recipes/${DRAFT_ID}/activate`]: () =>
          jsonResponse(
            {
              code: 'RECIPE_INVALID',
              message: 'not activatable',
              request_id: 'req-7',
              details: { problems: ['NO_LINES', 'ITEM_INACTIVE item=SUSU_OAT group=SUSU option=OAT'] },
            },
            { status: 409 },
          ),
      },
    );

    await user.click(screen.getByRole('button', { name: 'Aktifkan resep' }));

    const problems = await screen.findByTestId('kopi-recipe-problems');
    expect(within(problems).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Resep belum punya baris bahan.',
      'Barang SUSU_OAT sudah diarsipkan (pilihan OAT, grup SUSU).',
    ]);
    expect(screen.getByText(/Resep belum dapat diaktifkan/)).toHaveTextContent('req-7');
    const body = bodyOf(api, 'POST', `${KOPI}/recipes/${DRAFT_ID}/activate`);
    expect(body).toEqual({ expected_version: 3 });
    expect(schemaErrors('VersionedCommand', body)).toEqual([]);
  });

  it('saves a draft as one body with its version', async () => {
    const user = userEvent.setup();
    const onChanged = vi.fn();
    const api = renderWith(
      <RecipeEditor recipe={DRAFT} items={ITEMS} canManage createPath={`${KOPI}/products/${PRODUCT_ID}/recipes`} onChanged={onChanged} />,
      { [`PUT ${KOPI}/recipes/${DRAFT_ID}`]: () => jsonResponse({ ...DRAFT, version: 4 }) },
    );

    const quantity = screen.getByLabelText('Jumlah baris 2 (ml)');
    await user.clear(quantity);
    await user.type(quantity, '160');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    const body = bodyOf(api, 'PUT', `${KOPI}/recipes/${DRAFT_ID}`) as Record<string, unknown>;
    expect(body.expected_version).toBe(3);
    expect(body.lines).toEqual([
      { item_id: ITEM_IDS.kopi, quantity: '18.000' },
      { item_id: ITEM_IDS.susu, quantity: '160' },
      { item_id: ITEM_IDS.gelas12, quantity: '1.000' },
    ]);
    expect(schemaErrors('RecipeReplace', body)).toEqual([]);
  });

  it('keeps an ACTIVE recipe read-only and starts a new version from its content', async () => {
    const user = userEvent.setup();
    const onChanged = vi.fn();
    const api = renderWith(
      <RecipeEditor
        recipe={recipeFixture()}
        items={ITEMS}
        canManage
        createPath={`${KOPI}/products/${PRODUCT_ID}/recipes`}
        onChanged={onChanged}
      />,
      { [`POST ${KOPI}/products/${PRODUCT_ID}/recipes`]: () => jsonResponse(DRAFT, { status: 201 }) },
    );

    const view = screen.getByTestId('kopi-recipe');
    expect(within(view).queryAllByRole('textbox')).toEqual([]);
    expect(within(view).queryByRole('button', { name: 'Simpan draf' })).not.toBeInTheDocument();
    expect(view).toHaveTextContent('Aktif');
    expect(view).toHaveTextContent('BESAR');

    await user.click(screen.getByRole('button', { name: 'Buat versi baru' }));

    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(DRAFT));
    const body = bodyOf(api, 'POST', `${KOPI}/products/${PRODUCT_ID}/recipes`) as Record<string, unknown>;
    expect(body.lines).toEqual([
      { item_id: ITEM_IDS.kopi, quantity: '18.000' },
      { item_id: ITEM_IDS.susu, quantity: '150.000' },
      { item_id: ITEM_IDS.gelas12, quantity: '1.000' },
    ]);
    expect((body.groups as { options: unknown[] }[])[0]?.options).toHaveLength(2);
    expect(body).not.toHaveProperty('standard_yield');
    expect(schemaErrors('RecipeContentIn', body)).toEqual([]);
  });

  it('shows no editing button to a reader without kopi.catalog.manage', () => {
    renderWith(
      <RecipeEditor recipe={DRAFT} items={ITEMS} canManage={false} createPath={`${KOPI}/products/${PRODUCT_ID}/recipes`} onChanged={vi.fn()} />,
      {},
    );

    expect(screen.queryByRole('button', { name: 'Simpan draf' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Aktifkan resep' })).not.toBeInTheDocument();
    expect(within(screen.getByTestId('kopi-recipe')).queryAllByRole('textbox')).toEqual([]);
  });
});

describe('price editor', () => {
  it('fills an add-on row for each option code of the active and draft recipes and publishes the API body', async () => {
    const user = userEvent.setup();
    const onPublished = vi.fn();
    const draftWithOat = recipeFixture({
      id: DRAFT_ID,
      status: 'DRAFT',
      groups: [
        ...recipeFixture().groups,
        {
          id: '60000000-0000-4000-8000-000000000003',
          code: 'SUSU',
          name: 'Susu',
          rule: 'PILIH_SATU',
          max_select: 1,
          position: 3,
          options: [
            { id: '61000000-0000-4000-8000-000000000009', code: 'SAPI', name: 'Sapi', is_default: true, position: 1, deltas: [] },
            { id: '61000000-0000-4000-8000-000000000010', code: 'OAT', name: 'Oat', is_default: false, position: 2, deltas: [] },
          ],
        },
      ],
    });
    const api = renderWith(
      <PriceEditor
        product={productFixture()}
        recipes={[recipeFixture({ id: RECIPE_ID }), draftWithOat]}
        channels={[channelFixture()]}
        current={priceFixture()}
        onPublished={onPublished}
      />,
      { [`POST ${KOPI}/products/${PRODUCT_ID}/prices`]: () => jsonResponse(priceFixture({ version_number: 2 }), { status: 201 }) },
    );

    expect(screen.getByLabelText('Harga dasar (Rp)')).toHaveValue('22000');
    expect(screen.getByLabelText('Tambahan REGULER (Rp)')).toHaveValue('0');
    expect(screen.getByLabelText('Tambahan BESAR (Rp)')).toHaveValue('5000');
    expect(screen.getByLabelText('Tambahan EXTRA_SHOT (Rp)')).toHaveValue('5000');
    expect(screen.getByLabelText('Tambahan SAPI (Rp)')).toHaveValue('0');
    expect(screen.getByLabelText('Tambahan OAT (Rp)')).toHaveValue('0');

    await user.type(screen.getByLabelText('Harga Pesan antar (Rp, opsional)'), '26.000');
    await user.clear(screen.getByLabelText('Tambahan OAT (Rp)'));
    await user.type(screen.getByLabelText('Tambahan OAT (Rp)'), '3000');
    await user.click(screen.getByRole('button', { name: 'Terbitkan harga' }));

    await waitFor(() => expect(onPublished).toHaveBeenCalled());
    const body = bodyOf(api, 'POST', `${KOPI}/products/${PRODUCT_ID}/prices`);
    expect(body).toEqual({
      base_price: '22000',
      channel_prices: [{ channel_id: CHANNEL_ID, price: '26000' }],
      option_add_ons: [
        { option_code: 'REGULER', add_on: '0' },
        { option_code: 'BESAR', add_on: '5000' },
        { option_code: 'EXTRA_SHOT', add_on: '5000' },
        { option_code: 'SAPI', add_on: '0' },
        { option_code: 'OAT', add_on: '3000' },
      ],
    });
    expect(schemaErrors('PriceCreate', body)).toEqual([]);
  });
});
