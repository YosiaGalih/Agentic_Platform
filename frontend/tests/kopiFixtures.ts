import type {
  KopiCashMovement,
  KopiChannel,
  KopiDailyReport,
  KopiDayClosePreview,
  KopiDrawer,
  KopiPayout,
  KopiPeriodReport,
  KopiSettings,
  KopiCustomer,
  KopiItem,
  KopiMenu,
  KopiMenuProduct,
  KopiOrder,
  KopiOrderLine,
  KopiPayment,
  KopiPrice,
  KopiProduct,
  KopiRecipe,
  KopiRecipeCost,
  KopiRefund,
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

// ---------------------------------------------------------------------------------------------- milestone 2
export const LANGSUNG_ID = '40000000-0000-4000-8000-000000000002';
export const ORDER_ID = '70000000-0000-4000-8000-000000000001';
export const PAYMENT_ID = '71000000-0000-4000-8000-000000000001';
export const REFUND_ID = '72000000-0000-4000-8000-000000000001';
export const CUSTOMER_ID = '73000000-0000-4000-8000-000000000001';
export const BOTTLE_ID = '20000000-0000-4000-8000-000000000002';
export const OPTION_IDS = {
  reguler: '60000000-0000-4000-8000-000000000001',
  besar: '60000000-0000-4000-8000-000000000002',
  sapi: '60000000-0000-4000-8000-000000000003',
  oat: '60000000-0000-4000-8000-000000000004',
  shot: '60000000-0000-4000-8000-000000000005',
} as const;

export const langsung = (): KopiChannel => channelFixture({ id: LANGSUNG_ID, code: 'LANGSUNG', name: 'Langsung', kind: 'LANGSUNG', fee_percent: '0.00' });

export function menuFixture(products?: KopiMenuProduct[]): KopiMenu {
  return {
    business_unit_id: BU.kopi.id,
    channel_id: LANGSUNG_ID,
    products: products ?? [
      {
        id: PRODUCT_ID,
        code: 'KOPI_SUSU',
        name: 'Kopi Susu',
        kind: 'RACIK',
        unit_price: '22000',
        sellable: true,
        on_hand: null,
        groups: [
          { code: 'UKURAN', name: 'Ukuran', rule: 'PILIH_SATU', max_select: 1, options: [
            { id: OPTION_IDS.reguler, code: 'REGULER', name: 'Reguler', is_default: true, add_on: null },
            { id: OPTION_IDS.besar, code: 'BESAR', name: 'Besar', is_default: false, add_on: '5000' },
          ] },
          { code: 'SUSU', name: 'Susu', rule: 'PILIH_SATU', max_select: 1, options: [
            { id: OPTION_IDS.sapi, code: 'SAPI', name: 'Susu sapi', is_default: true, add_on: null },
            { id: OPTION_IDS.oat, code: 'OAT', name: 'Susu oat', is_default: false, add_on: '6000' },
          ] },
          { code: 'TAMBAHAN', name: 'Tambahan', rule: 'TAMBAHAN', max_select: 1, options: [
            { id: OPTION_IDS.shot, code: 'EXTRA_SHOT', name: 'Extra shot', is_default: false, add_on: '5000' },
          ] },
        ],
      },
      { id: BOTTLE_ID, code: 'KOPI_BOTOL_1L', name: 'Kopi Botol 1L', kind: 'STOK', unit_price: '85000', sellable: true, on_hand: '12.000', groups: [] },
    ],
  };
}

export function orderLineFixture(overrides: Partial<KopiOrderLine> = {}): KopiOrderLine {
  return {
    id: null,
    line_no: 1,
    product_id: PRODUCT_ID,
    product_code: 'KOPI_SUSU',
    product_name: 'Kopi Susu',
    product_kind: 'RACIK',
    quantity: 2,
    options: [
      { option_id: OPTION_IDS.besar, option_code: 'BESAR', option_name: 'Besar', group_name: 'Ukuran', add_on: '5000' },
      { option_id: OPTION_IDS.oat, option_code: 'OAT', option_name: 'Susu oat', group_name: 'Susu', add_on: '6000' },
    ],
    unit_price: '33000',
    line_total: '66000',
    line_promo: '0',
    line_discount: '0',
    line_net: '66000',
    line_fee: '0',
    hpp_unit: null,
    hpp_total: null,
    ...overrides,
  };
}

const bottleLine = () =>
  orderLineFixture({
    line_no: 2,
    product_id: BOTTLE_ID,
    product_code: 'KOPI_BOTOL_1L',
    product_name: 'Kopi Botol 1L',
    product_kind: 'STOK',
    quantity: 1,
    options: [],
    unit_price: '85000',
    line_total: '85000',
    line_net: '85000',
  });

/** A priced draft: 2 × Kopi Susu (Besar, Susu oat) and a Kopi Botol 1L, Rp 151.000 on the direct channel. */
export function orderFixture(overrides: Partial<KopiOrder> = {}): KopiOrder {
  return {
    id: ORDER_ID,
    business_unit_id: BU.kopi.id,
    number: null,
    business_date: '2026-12-20',
    status: 'DRAFT',
    channel_id: LANGSUNG_ID,
    customer_id: null,
    customer_name: null,
    pay_later: false,
    discount: { kind: 'NONE', value: '0' },
    note: null,
    is_preview: true,
    pricing_error: null,
    lines: [orderLineFixture(), bottleLine()],
    totals: { subtotal: '151000', promo_percent: null, promo: '0', discount: '0', total: '151000', fee_percent: '0.00', platform_fee: '0', hpp_total: null },
    needs_discount_approval: false,
    payload_hash: 'a'.repeat(64),
    stock_warnings: [],
    discount_decision: null,
    money: { received: '0', refunded: '0', remaining: null, refundable: '0', status: 'BELUM_BAYAR' },
    payments: [],
    created_by: KASIR_ID,
    created_at: STAMP,
    confirmed_by: null,
    confirmed_at: null,
    fulfilled_at: null,
    cancelled_at: null,
    cancel_reason: null,
    cancel_stock: null,
    updated_at: STAMP,
    version: 1,
    ...overrides,
  };
}

/** The same order once confirmed: numbered, priced for good, nothing paid yet. */
export function confirmedOrderFixture(overrides: Partial<KopiOrder> = {}): KopiOrder {
  return orderFixture({
    number: 'PSN/20261220/0001',
    status: 'DIKONFIRMASI',
    is_preview: false,
    payload_hash: null,
    confirmed_by: KASIR_ID,
    confirmed_at: STAMP,
    money: { received: '0', refunded: '0', remaining: '151000', refundable: '0', status: 'BELUM_BAYAR' },
    version: 2,
    ...overrides,
  });
}

export function paymentFixture(overrides: Partial<KopiPayment> = {}): KopiPayment {
  return {
    id: PAYMENT_ID,
    order_id: ORDER_ID,
    business_date: '2026-12-20',
    method: 'TUNAI',
    amount: '151000',
    reference: null,
    status: 'TERCATAT',
    recorded_by: KASIR_ID,
    recorded_at: STAMP,
    reversed_by: null,
    reversed_at: null,
    reverse_reason: null,
    ...overrides,
  };
}

/** The confirmed order paid in full in cash. */
export function paidOrderFixture(overrides: Partial<KopiOrder> = {}): KopiOrder {
  return confirmedOrderFixture({
    money: { received: '151000', refunded: '0', remaining: '0', refundable: '151000', status: 'LUNAS' },
    payments: [paymentFixture()],
    version: 3,
    ...overrides,
  });
}

export function customerFixture(overrides: Partial<KopiCustomer> = {}): KopiCustomer {
  return {
    id: CUSTOMER_ID,
    business_unit_id: BU.kopi.id,
    name: 'Kantor Sebelah',
    phone: '0812 3456 789',
    status: 'ACTIVE',
    erased: false,
    created_at: STAMP,
    updated_at: STAMP,
    version: 1,
    ...overrides,
  };
}

export function refundFixture(overrides: Partial<KopiRefund> = {}): KopiRefund {
  return {
    id: REFUND_ID,
    business_unit_id: BU.kopi.id,
    order_id: ORDER_ID,
    order_number: 'PSN/20261220/0001',
    amount: '33000',
    method: 'TUNAI',
    reason: 'Minuman tumpah',
    status: 'REQUESTED',
    requested_by: KASIR_ID,
    requested_at: STAMP,
    decided_by: null,
    decided_at: null,
    decision_reason: null,
    own_request: false,
    completed_by: null,
    completed_at: null,
    completed_business_date: null,
    reference: null,
    cancelled_by: null,
    cancelled_at: null,
    cancel_reason: null,
    version: 1,
    ...overrides,
  };
}


/** The body of GET /kopi/refunds and GET /kopi/orders/{id}/refunds. */
export function refundListBody(refunds: KopiRefund[]) {
  return { refunds };
}

// ------------------------------------------------------------------------------------------------ milestone 3
export const TODAY = '2026-12-20';
export const MOVEMENT_ID = '80000000-0000-4000-8000-000000000001';
export const PAYOUT_ID = '81000000-0000-4000-8000-000000000001';
export const MARKETPLACE_ID = CHANNEL_ID;

export function cashMovementFixture(overrides: Partial<KopiCashMovement> = {}): KopiCashMovement {
  return {
    id: MOVEMENT_ID,
    business_unit_id: BU.kopi.id,
    business_date: TODAY,
    kind: 'MODAL_AWAL',
    amount: '200000',
    reason: 'Uang kembalian pagi',
    status: 'TERCATAT',
    source_type: null,
    source_id: null,
    recorded_by: KASIR_ID,
    recorded_at: STAMP,
    reversed_by: null,
    reversed_at: null,
    reverse_reason: null,
    version: 1,
    ...overrides,
  };
}

export function drawerFixture(movements: KopiCashMovement[] = [cashMovementFixture()]): KopiDrawer {
  return { business_unit_id: BU.kopi.id, business_date: TODAY, movements, truncated: false };
}

export function dayClosePreviewFixture(overrides: Partial<KopiDayClosePreview> = {}): KopiDayClosePreview {
  return {
    business_unit_id: BU.kopi.id,
    business_date: TODAY,
    closed: false,
    close: null,
    expected: { cash: '303000', qris: '35900', transfer: '0' },
    parts: {
      modal_awal: '200000',
      cash_payments: '185000',
      cash_refunds: '33000',
      cash_out: '49000',
      owner_in: '0',
      owner_out: '0',
      qris_payments: '35900',
      qris_refunds: '0',
      transfer_payments: '0',
      transfer_refunds: '0',
    },
    counted: null,
    differences: null,
    note_required: false,
    open_orders: [],
    unpaid_direct_orders: [],
    closer_recorded: false,
    unclosed_earlier_dates: [],
    ...overrides,
  };
}

export function payoutFixture(overrides: Partial<KopiPayout> = {}): KopiPayout {
  return {
    id: PAYOUT_ID,
    business_unit_id: BU.kopi.id,
    channel_id: MARKETPLACE_ID,
    channel_code: 'PESAN_ANTAR',
    channel_name: 'Pesan Antar',
    period_start: '2026-12-14',
    period_end: TODAY,
    amount: '68500',
    expected: '68000',
    difference: '500',
    currency_code: 'IDR',
    bank_reference: 'MUTASI-0042',
    note: null,
    recorded_by: FINANCE_ID,
    recorded_at: STAMP,
    ...overrides,
  };
}

const FIGURES = { gross: '201000', promo: '15000', discount: '15100', net: '170900', platform_fee: '7000', hpp: '74800.0000', gross_profit: '89100' };

export function dailyReportFixture(overrides: Partial<KopiDailyReport> = {}): KopiDailyReport {
  return {
    business_unit_id: BU.kopi.id,
    business_date: TODAY,
    status: 'provisional',
    summary_text: 'Sementara, hari belum ditutup. Penjualan bersih Rp170.900 dari 2 pesanan. Kopi di bawah minimum.',
    summary: { order_count: 2, ...FIGURES },
    by_product: [
      { product_code: 'KOPI_SUSU', product_name: 'Kopi Susu', quantity: 4, ...FIGURES, gross: '116000', net: '85900', gross_profit: '40900' },
    ],
    by_channel: [{ channel_code: 'LANGSUNG', channel_name: 'Langsung', order_count: 1, ...FIGURES }],
    payments_by_method: [
      { method: 'TUNAI', expected: '303000', counted: null, difference: null, verified_by_payout: null },
      { method: 'QRIS', expected: '35900', counted: null, difference: null, verified_by_payout: null },
      { method: 'TRANSFER', expected: '0', counted: null, difference: null, verified_by_payout: null },
      { method: 'MARKETPLACE', expected: '35000', counted: null, difference: null, verified_by_payout: false },
    ],
    cash_movements: [{ id: MOVEMENT_ID, kind: 'MODAL_AWAL', amount: '200000', reason: 'Uang kembalian pagi', status: 'TERCATAT', recorded_at: STAMP }],
    unpaid_orders: [{ order_id: ORDER_ID, number: 'PSN/20261220/0003', channel_code: 'LANGSUNG', total: '85000', received: '0', pay_later: true }],
    refunds_completed: [{ order_id: ORDER_ID, order_number: 'PSN/20261220/0001', method: 'TUNAI', amount: '33000', reason: 'Minuman tumpah' }],
    waste: [{ source: 'ORDER_CANCEL', item_code: 'PJ_KOPI_BOTOL_1L', item_name: 'Kopi Botol 1L', base_unit: 'PCS', quantity: '1.000', value: '30000.0000' }],
    adjustments: [{ item_code: 'GELAS_12OZ', item_name: 'Gelas 12oz', base_unit: 'PCS', quantity: '-3.000', value: '-2400.0000' }],
    current_stock: {
      as_of: STAMP,
      low_stock: [{ item_code: 'KOPI', item_name: 'Kopi', base_unit: 'GRAM', on_hand: '948.000', min_stock: '2000.000' }],
      negative_stock: [{ item_code: 'PJ_KOPI_BOTOL_1L', item_name: 'Kopi Botol 1L', base_unit: 'PCS', on_hand: '-2.000', min_stock: '0.000' }],
    },
    truncated: [],
    caveat: 'server caveat',
    ...overrides,
  };
}

export function kopiSettingsFixture(overrides: Partial<KopiSettings> = {}): KopiSettings {
  return { business_unit_id: BU.kopi.id, day_cutoff_hour: 4, business_date: TODAY, ...overrides };
}

export function periodReportFixture(overrides: Partial<KopiPeriodReport> = {}): KopiPeriodReport {
  return {
    business_unit_id: BU.kopi.id,
    start: '2026-12-19',
    end: TODAY,
    summary: { order_count: 3, gross: '180000', promo: '0', discount: '0', net: '180000', platform_fee: '17000', hpp: '75000.0000', gross_profit: '88000' },
    by_day: [
      { business_date: '2026-12-19', status: 'final', order_count: 1, gross: '85000', promo: '0', discount: '0', net: '85000', platform_fee: '0', hpp: '30000.0000', gross_profit: '55000' },
      { business_date: TODAY, status: 'provisional', order_count: 2, gross: '95000', promo: '0', discount: '0', net: '95000', platform_fee: '17000', hpp: '45000.0000', gross_profit: '33000' },
    ],
    by_product: [{ product_code: 'PJ_KOPI_BOTOL_1L', product_name: 'Kopi Botol 1L', quantity: 2, gross: '170000', promo: '0', discount: '0', net: '170000', platform_fee: '17000', hpp: '60000.0000', gross_profit: '93000' }],
    payouts: [{ channel_code: 'PESAN_ANTAR', channel_name: 'Pesan Antar', period_start: '2026-12-19', period_end: TODAY, expected: '68000', amount: '68500', difference: '500' }],
    caveat: 'server caveat',
    ...overrides,
  };
}
