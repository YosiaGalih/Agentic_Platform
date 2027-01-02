import type { Expense, FinanceCashFlow, FinanceLine, FinanceMonth, FinanceReceivables, FinanceSources, FinanceStatement, Me, UnitStatement } from '@/lib/types';

import { BU, makeMe, unit } from './fixtures';

export const EXPENSE_ID = '99999999-9999-4999-8999-999999999991';
export const PROOF_ID = '99999999-9999-4999-8999-999999999992';
export const ORDER_ID = '99999999-9999-4999-8999-999999999993';
export const FINANCE = { id: '11111111-1111-4111-8111-111111111120', display_name: 'Finance Demo' };
export const OWNER = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' };

/** What Finance and the Owner hold (policy.py), as far as these pages ask. */
export const FINANCE_PERMISSIONS = ['finance.read', 'finance.expenses.record', 'kopi.orders.read', 'kopi.reports.read', 'stock.read', 'stock.royalties.read'];
export const OWNER_PERMISSIONS = [...FINANCE_PERMISSIONS, 'finance.expenses.approve'];

const everyUnit = (permissions: string[]) => [unit(BU.stock, permissions), unit(BU.client, permissions), unit(BU.kopi, permissions)];
const holder = (role: string, permissions: string[], overrides: Partial<Me> = {}): Me =>
  makeMe({ roles: [{ grant_id: PROOF_ID, role, role_name: role, scope_type: 'GLOBAL', business_unit_id: null }], global_permissions: [], business_units: everyUnit(permissions), ...overrides });
/** The three roles that read finance, each for the whole company. */
export const ownerMe = holder('owner', OWNER_PERMISSIONS, { global_permissions: ['finance.periods.close'] });
export const financeMe = holder('finance', FINANCE_PERMISSIONS, { user: { ...ownerMe.user, id: FINANCE.id, display_name: FINANCE.display_name } });
export const auditorMe = holder('viewer_auditor', ['finance.read']);

export const expenseFixture = (overrides: Partial<Expense> = {}): Expense => ({
  id: EXPENSE_ID,
  business_unit_id: BU.kopi.id,
  kind: 'SEWA',
  amount: '1500000',
  currency_code: 'IDR',
  spent_on: '2026-12-01',
  due_on: null,
  paid_on: '2026-12-02',
  payment_method: 'TRANSFER',
  payee: 'Ibu Sri',
  note: null,
  status: 'BOOKED',
  approval_required: false,
  campaign: null,
  recorded_by: FINANCE,
  recorded_at: '2026-12-02T04:00:00Z',
  reversal: null,
  events: [],
  proofs: [],
  ...overrides,
});

export const monthFixture = (month: string, overrides: Partial<FinanceMonth> = {}): FinanceMonth => ({ month, over: month < '2026-12', waits: false, locked_by: null, locked_at: null, ...overrides });
export const MONTHS = [monthFixture('2026-12'), monthFixture('2026-11'), monthFixture('2026-10', { locked_by: OWNER, locked_at: '2026-11-03T03:00:00Z' })];

export const lineFixture = (key: string, title: string, amount: string, overrides: Partial<FinanceLine> = {}): FinanceLine => ({ key, title, basis: `Dasar ${title}.`, amount, previous: '0', sources: true, ...overrides });

export const kopiStatement = (overrides: Partial<UnitStatement> = {}): UnitStatement => ({
  business_unit_id: BU.kopi.id,
  code: 'KOPI_RETAIL',
  name: BU.kopi.name,
  lines: [lineFixture('KOPI_SALES', 'Penjualan', '9000000', { previous: '8000000' }), lineFixture('COSTS', 'Biaya', '-1500000')],
  result: '7500000',
  previous_result: '8000000',
  costs_recorded: true,
  previous_costs_recorded: false,
  waiting: { amount: '0', count: 0 },
  costs: [{ kind: 'SEWA', amount: '1500000' }],
  other_currencies: [],
  royalties_without_net: [],
  ...overrides,
});

export const stockStatement = (overrides: Partial<UnitStatement> = {}): UnitStatement => ({
  ...kopiStatement(),
  business_unit_id: BU.stock.id,
  code: 'STOCK_VIDEO',
  name: BU.stock.name,
  lines: [lineFixture('STOCK_ROYALTIES', 'Royalti', '0'), lineFixture('COSTS', 'Biaya', '0')],
  result: '0',
  previous_result: '-250000',
  costs_recorded: false,
  waiting: { amount: '3000000', count: 1 },
  costs: [],
  other_currencies: [{ currency: 'USD', amount: '12.3400', previous: null }],
  royalties_without_net: [{ currency: 'IDR', lines: 2, gross: '90000.0000' }],
  ...overrides,
});

export const statementFixture = (overrides: Partial<FinanceStatement> = {}): FinanceStatement => ({
  month: '2026-11',
  running: false,
  locked: false,
  units: [kopiStatement(), stockStatement()],
  company: { amount: '-400000', previous: '0', waiting: { amount: '0', count: 0 }, costs: [{ kind: 'LANGGANAN', amount: '400000' }], sources: true },
  every_unit: true,
  ...overrides,
});

export const cashFlowFixture = (overrides: Partial<FinanceCashFlow> = {}): FinanceCashFlow => ({
  month: '2026-12',
  running: true,
  units: [
    {
      business_unit_id: BU.kopi.id,
      code: 'KOPI_RETAIL',
      name: BU.kopi.name,
      lines: [lineFixture('KOPI_PAYMENTS', 'Pembayaran pesanan', '9000000'), lineFixture('COSTS_PAID', 'Biaya yang dibayar', '-10000000')],
      money_in: '9000000',
      money_out: '-10000000',
      net: '-1000000',
      previous_in: '8000000',
      previous_out: '0',
      previous_net: '8000000',
      waiting: { amount: '3000000', count: 1 },
      declined: { amount: '250000', count: 2 },
    },
  ],
  company: { amount: '-400000', previous: '0', waiting: { amount: '7000000', count: 1 }, declined: { amount: '0', count: 0 }, sources: true },
  total: { money_in: '9000000', money_out: '-10400000', net: '-1400000', previous_in: '8000000', previous_out: '0', previous_net: '8000000' },
  royalties_left_out: [
    { currency: 'IDR', amount: '250000.0000', previous: null },
    { currency: 'EUR', amount: null, previous: '3.0000' },
    { currency: 'USD', amount: '12.3400', previous: '0.0000' },
  ],
  royalties_without_net: [{ currency: 'USD', lines: 1, gross: '20.0000' }],
  every_unit: true,
  ...overrides,
});

export const sourcesFixture = (overrides: Partial<FinanceSources> = {}): FinanceSources => ({
  line: 'KOPI_SALES',
  title: 'Penjualan',
  basis: 'Dasar Penjualan.',
  amount: '9000000',
  items: [
    { day: '2026-11-20', type: 'KOPI_ORDER', id: ORDER_ID, label: 'KBT-0001', detail: 'Bawa pulang', amount: '45000' },
    { day: '2026-11-19', type: 'KOPI_ITEM', id: PROOF_ID, label: 'Susu', detail: null, amount: '-8600.5' },
  ],
  truncated: false,
  ...overrides,
});

export const receivablesFixture = (overrides: Partial<FinanceReceivables> = {}): FinanceReceivables => ({
  as_of: '2026-12-31',
  amount: '5045000',
  clients: {
    business_unit_id: BU.client.id,
    totals: { NOT_DUE: '0', D1_30: '5000000', D31_60: '0', D61_90: '0', D90_PLUS: '0', ALL: '5000000' },
    rows: [{ invoice_id: PROOF_ID, client_name: 'PT Maju', number: 'INV-2026-0001', due_on: '2026-12-20', days_overdue: 11, age: 'D1_30', outstanding: '5000000' }],
  },
  kopi: { business_unit_id: BU.kopi.id, amount: '45000', orders: 1, rows: [{ order_id: ORDER_ID, number: 'KBT-0002', business_date: '2026-12-30', customer_name: 'Bu Ani', total: '60000', outstanding: '45000' }], truncated: false },
  ...overrides,
});
