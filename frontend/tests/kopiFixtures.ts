import type {
  KopiChannel,
  KopiItem,
  KopiPrice,
  KopiProduct,
  KopiRecipe,
  KopiRecipeCost,
  KopiStockCount,
  KopiStockRow,
  Me,
} from '@/lib/types';

import { BU, makeMe, OWNER_BU_PERMISSIONS, unit } from './fixtures';

/** What each role holds in the KOPI_RETAIL unit (backend policy.py `_KOPI_*`). */
const KOPI_ALL = [
  'kopi.catalog.read',
  'kopi.catalog.manage',
  'kopi.costs.read',
  'kopi.inventory.record',
  'kopi.inventory.approve',
  'kopi.orders.read',
  'kopi.orders.manage',
  'kopi.customers.read',
  'kopi.discounts.approve',
  'kopi.refunds.request',
  'kopi.refunds.approve',
  'kopi.cash.record',
  'kopi.dayclose.manage',
  'kopi.payouts.record',
  'kopi.reports.read',
];
const KOPI_SALES = [
  'kopi.catalog.read',
  'kopi.inventory.record',
  'kopi.orders.read',
  'kopi.orders.manage',
  'kopi.customers.read',
  'kopi.refunds.request',
  'kopi.cash.record',
];
const KOPI_FINANCE = [
  'kopi.catalog.read',
  'kopi.costs.read',
  'kopi.inventory.approve',
  'kopi.orders.read',
  'kopi.refunds.request',
  'kopi.cash.record',
  'kopi.dayclose.manage',
  'kopi.payouts.record',
  'kopi.reports.read',
];

export const KOPI_OWNER_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
export const KASIR_ID = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
export const FINANCE_ID = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';

export const kopiOwner: Me = makeMe({
  roles: [{ grant_id: 'g-owner', role: 'owner', role_name: 'Owner', scope_type: 'GLOBAL', business_unit_id: null }],
  business_units: [unit(BU.kopi, [...OWNER_BU_PERMISSIONS, ...KOPI_ALL])],
});

export const kasir: Me = makeMe({
  user: { id: KASIR_ID, email: 'kasir@kbt.test', display_name: 'Kasir Demo', status: 'ACTIVE' },
  global_permissions: [],
  business_units: [unit(BU.kopi, ['office.overview.read', 'tasks.read', ...KOPI_SALES])],
});

export const finance: Me = makeMe({
  user: { id: FINANCE_ID, email: 'finance@kbt.test', display_name: 'Finance Demo', status: 'ACTIVE' },
  global_permissions: [],
  business_units: [unit(BU.kopi, ['office.overview.read', 'tasks.read', ...KOPI_FINANCE])],
});

export const kopiAdministrator: Me = makeMe({
  global_permissions: ['users.read', 'users.manage', 'roles.assign', 'audit.read'],
  business_units: [unit(BU.kopi, ['office.overview.read', 'tasks.read', 'kopi.catalog.read'])],
});

export const KOPI = '/api/v1/kopi';
export const ITEM_IDS = {
  kopi: '10000000-0000-4000-8000-000000000001',
  susu: '10000000-0000-4000-8000-000000000002',
  oat: '10000000-0000-4000-8000-000000000003',
  gula: '10000000-0000-4000-8000-000000000004',
  sirup: '10000000-0000-4000-8000-000000000005',
  gelas12: '10000000-0000-4000-8000-000000000006',
  gelas16: '10000000-0000-4000-8000-000000000007',
  botol: '10000000-0000-4000-8000-000000000008',
} as const;
export const PRODUCT_ID = '20000000-0000-4000-8000-000000000001';
export const RECIPE_ID = '30000000-0000-4000-8000-000000000001';
export const DRAFT_ID = '30000000-0000-4000-8000-000000000002';
export const CHANNEL_ID = '40000000-0000-4000-8000-000000000001';
export const COUNT_ID = '50000000-0000-4000-8000-000000000001';

const STAMP = '2026-12-20T03:00:00Z';

export function itemFixture(overrides: Partial<KopiItem> = {}): KopiItem {
  return {
    id: ITEM_IDS.susu,
    business_unit_id: BU.kopi.id,
    code: 'SUSU_SAPI',
    name: 'Susu sapi',
    kind: 'BAHAN',
    base_unit: 'ML',
    purchase_unit_name: 'Karton 1 L',
    purchase_factor: '1000.000',
    min_stock: '2000.000',
    status: 'ACTIVE',
    version: 1,
    created_at: STAMP,
    updated_at: STAMP,
    ...overrides,
  };
}

export function stockRowFixture(overrides: Partial<KopiStockRow> = {}): KopiStockRow {
  return {
    item_id: ITEM_IDS.susu,
    business_unit_id: BU.kopi.id,
    code: 'SUSU_SAPI',
    name: 'Susu sapi',
    kind: 'BAHAN',
    base_unit: 'ML',
    on_hand: '12000.000',
    min_stock: '2000.000',
    below_min: false,
    negative: false,
    avg_cost: null,
    value: null,
    ...overrides,
  };
}

export function productFixture(overrides: Partial<KopiProduct> = {}): KopiProduct {
  return {
    id: PRODUCT_ID,
    business_unit_id: BU.kopi.id,
    code: 'KOPI_SUSU',
    name: 'Kopi Susu',
    kind: 'RACIK',
    position: 1,
    status: 'ACTIVE',
    stock_item_id: null,
    version: 1,
    created_at: STAMP,
    updated_at: STAMP,
    ...overrides,
  };
}

export function recipeFixture(overrides: Partial<KopiRecipe> = {}): KopiRecipe {
  return {
    id: RECIPE_ID,
    business_unit_id: BU.kopi.id,
    product_id: PRODUCT_ID,
    output_item_id: null,
    purpose: 'PENJUALAN',
    status: 'ACTIVE',
    version_number: 1,
    version: 2,
    waste_percent: '0.00',
    standard_yield: null,
    note: null,
    lines: [
      { item_id: ITEM_IDS.kopi, item_code: 'KOPI', quantity: '18.000', position: 1 },
      { item_id: ITEM_IDS.susu, item_code: 'SUSU_SAPI', quantity: '150.000', position: 2 },
      { item_id: ITEM_IDS.gelas12, item_code: 'GELAS_12OZ', quantity: '1.000', position: 3 },
    ],
    groups: [
      {
        id: '60000000-0000-4000-8000-000000000001',
        code: 'UKURAN',
        name: 'Ukuran',
        rule: 'PILIH_SATU',
        max_select: 1,
        position: 1,
        options: [
          { id: '61000000-0000-4000-8000-000000000001', code: 'REGULER', name: 'Reguler', is_default: true, position: 1, deltas: [] },
          {
            id: '61000000-0000-4000-8000-000000000002',
            code: 'BESAR',
            name: 'Besar',
            is_default: false,
            position: 2,
            deltas: [
              { item_id: ITEM_IDS.gelas12, item_code: 'GELAS_12OZ', delta: '-1.000' },
              { item_id: ITEM_IDS.gelas16, item_code: 'GELAS_16OZ', delta: '1.000' },
            ],
          },
        ],
      },
      {
        id: '60000000-0000-4000-8000-000000000002',
        code: 'TAMBAHAN',
        name: 'Tambahan',
        rule: 'TAMBAHAN',
        max_select: 1,
        position: 2,
        options: [
          {
            id: '61000000-0000-4000-8000-000000000003',
            code: 'EXTRA_SHOT',
            name: 'Extra shot',
            is_default: false,
            position: 1,
            deltas: [{ item_id: ITEM_IDS.kopi, item_code: 'KOPI', delta: '18.000' }],
          },
        ],
      },
    ],
    activated_at: STAMP,
    retired_at: null,
    created_at: STAMP,
    updated_at: STAMP,
    ...overrides,
  };
}

export function recipeCostFixture(overrides: Partial<KopiRecipeCost> = {}): KopiRecipeCost {
  return {
    recipe_id: RECIPE_ID,
    base_hpp: '9221.7391',
    standard_unit_cost: null,
    lines: [
      { item_id: ITEM_IDS.kopi, item_code: 'KOPI', quantity: '18.000', avg_cost: '250.000000', value: '4500.0000' },
      { item_id: ITEM_IDS.susu, item_code: 'SUSU_SAPI', quantity: '150.000', avg_cost: '20.000000', value: '3000.0000' },
      { item_id: ITEM_IDS.gelas12, item_code: 'GELAS_12OZ', quantity: '1.000', avg_cost: '1200.000000', value: '1200.0000' },
    ],
    options: [
      { code: 'REGULER', hpp_delta: '0.0000' },
      { code: 'BESAR', hpp_delta: '300.0000' },
      { code: 'EXTRA_SHOT', hpp_delta: '4500.0000' },
    ],
    ...overrides,
  };
}

export function priceFixture(overrides: Partial<KopiPrice> = {}): KopiPrice {
  return {
    id: '70000000-0000-4000-8000-000000000001',
    product_id: PRODUCT_ID,
    version_number: 1,
    currency_code: 'IDR',
    base_price: '22000',
    channel_prices: [],
    option_add_ons: [
      { option_code: 'BESAR', add_on: '5000' },
      { option_code: 'EXTRA_SHOT', add_on: '5000' },
    ],
    created_at: STAMP,
    ...overrides,
  };
}

export function channelFixture(overrides: Partial<KopiChannel> = {}): KopiChannel {
  return {
    id: CHANNEL_ID,
    business_unit_id: BU.kopi.id,
    code: 'PESAN_ANTAR',
    name: 'Pesan antar',
    kind: 'MARKETPLACE',
    fee_percent: '20.00',
    fee_version: 1,
    status: 'ACTIVE',
    version: 1,
    created_at: STAMP,
    updated_at: STAMP,
    ...overrides,
  };
}

export function stockCountFixture(overrides: Partial<KopiStockCount> = {}): KopiStockCount {
  return {
    id: COUNT_ID,
    business_unit_id: BU.kopi.id,
    status: 'PENDING',
    business_date: '2026-12-20',
    counted_at: STAMP,
    requested_by: KASIR_ID,
    note: 'Opname malam',
    decided_by: null,
    decided_at: null,
    decision_reason: null,
    decision_business_date: null,
    own_request: false,
    version: 1,
    lines: [
      {
        item_id: ITEM_IDS.susu,
        item_code: 'SUSU_SAPI',
        item_name: 'Susu sapi',
        base_unit: 'ML',
        counted_quantity: '900.000',
        system_quantity_at_count: '1000.000',
        difference_at_count: '-100.000',
        difference_at_approval: null,
        value_at_approval: null,
      },
    ],
    ...overrides,
  };
}
