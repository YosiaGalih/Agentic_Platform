import type { InsightOverview, InsightRule, Me, Recommendation } from '@/lib/types';

import { BU, makeMe, OWNER_BU_PERMISSIONS, unit } from './fixtures';

/** What only the Owner holds (policy.py `_AUTONOMY_OWNER_ONLY`), with the reports the columns link to. */
export const insightOwner: Me = makeMe({
  global_permissions: ['insights.read', 'insights.manage', 'agent_usage.read', 'agent_evals.read'],
  business_units: [unit(BU.stock, OWNER_BU_PERMISSIONS), unit(BU.client, OWNER_BU_PERMISSIONS), unit(BU.kopi, OWNER_BU_PERMISSIONS)],
});

export function recommendationFixture(overrides: Partial<Recommendation> = {}): Recommendation {
  return {
    rule: 'CLIENT_INVOICE_OVERDUE',
    level: 'PENTING',
    business_unit_id: BU.client.id,
    business_unit_code: 'CLIENT_SERVICES',
    subject_id: '88888888-8888-4888-8888-888888888881',
    title: 'Tagihan INV/2026/0012 lewat 9 hari',
    detail: 'Sisa Rp4.500.000 dari PT Contoh, jatuh tempo 16 Des.',
    amount: '4500000',
    age_days: 9,
    link: '/clients/projects/88888888-8888-4888-8888-888888888882',
    ...overrides,
  };
}

/** The API's order: the most urgent first. */
export const RECOMMENDATIONS: Recommendation[] = [
  recommendationFixture(),
  recommendationFixture({
    rule: 'KOPI_STOCK_LOW',
    business_unit_id: BU.kopi.id,
    business_unit_code: 'KOPI_RETAIL',
    subject_id: '88888888-8888-4888-8888-888888888883',
    title: 'Susu segar di bawah minimum',
    detail: 'Stok 900 ml, minimum 2.000 ml. Beli ± 6 karton.',
    amount: null,
    age_days: null,
    link: '/kopi/items/88888888-8888-4888-8888-888888888883',
  }),
  recommendationFixture({
    rule: 'KOPI_THIN_MARGIN',
    level: 'PERIKSA',
    business_unit_id: BU.kopi.id,
    business_unit_code: 'KOPI_RETAIL',
    subject_id: '88888888-8888-4888-8888-888888888884:88888888-8888-4888-8888-888888888885',
    title: 'Margin Kopi Susu di GoFood 18%',
    detail: 'Batas 30%. Dari harga Rp18.000, sisa setelah komisi dan HPP Rp3.300.',
    amount: null,
    age_days: null,
    link: '/kopi/products/88888888-8888-4888-8888-888888888884',
  }),
  recommendationFixture({
    rule: 'STOCK_BEST_SELLER',
    level: 'IDE',
    business_unit_id: BU.stock.id,
    business_unit_code: 'STOCK_VIDEO',
    subject_id: '88888888-8888-4888-8888-888888888886',
    title: '“Barista tuang latte” termasuk paling laku',
    detail: 'Terjual 12 unit dalam 90 hari terakhir. Pertimbangkan variasi dengan tema serupa.',
    amount: null,
    age_days: null,
    link: '/stock/items/88888888-8888-4888-8888-888888888886',
  }),
];

export function overviewFixture(overrides: Partial<InsightOverview> = {}): InsightOverview {
  return {
    month: '2026-12',
    kopi: {
      business_unit_id: BU.kopi.id,
      from: '2026-12-01',
      to: '2026-12-24',
      summary: {
        gross: '9200000',
        promo: '100000',
        discount: '100000',
        net: '9000000',
        platform_fee: '600000',
        hpp: '3600000.0000',
        gross_profit: '4800000',
        order_count: 310,
      },
      open_days: 2,
      running: false,
      previous: { from: '2026-11-01', to: '2026-11-24', net: '8333000' },
      change_percent: 8,
      caveat: 'server caveat',
    },
    clients: {
      business_unit_id: BU.client.id,
      to: '2026-12-25',
      current: { month: '2026-12', cash_in: '12000000', withholding: '240000', refunds: '500000', net: '11500000' },
      previous: { month: '2026-11', cash_in: '20000000', withholding: '0', refunds: '0', net: '20000000' },
      receivables: '4500000',
      receivables_as_of: '2026-12-25',
    },
    stock: {
      business_unit_id: BU.stock.id,
      current: [
        { currency: 'EUR', gross: '10.0000', withholding: null, net: '9.0000', units: 3 },
        { currency: 'USD', gross: '40.0000', withholding: '4.0000', net: '36.0000', units: 11 },
      ],
      previous: [{ currency: 'USD', gross: '55.0000', withholding: '5.5000', net: '49.5000', units: 15 }],
      previous_month: '2026-11',
      last_posted_at: '2026-12-05T03:00:00Z',
    },
    ai: {
      runs_usd: '1.23450000',
      evals_usd: '0.50000000',
      videos_usd: '7.25000000',
      drafts_days: 30,
      drafts_rated: 10,
      drafts_used: 6,
      drafts_used_percent: 60,
    },
    ...overrides,
  };
}

export const RULES: InsightRule[] = [
  { rule: 'KOPI_STOCK_LOW', business_unit_code: 'KOPI_RETAIL', level: 'PENTING', enabled: true, threshold: 7, default: 7, minimum: 1, maximum: 30, version: 0 },
  {
    rule: 'KOPI_STOCK_NEGATIVE',
    business_unit_code: 'KOPI_RETAIL',
    level: 'PENTING',
    enabled: true,
    threshold: null,
    default: null,
    minimum: null,
    maximum: null,
    version: 0,
  },
  {
    rule: 'STOCK_BEST_SELLER',
    business_unit_code: 'STOCK_VIDEO',
    level: 'IDE',
    enabled: false,
    threshold: 5,
    default: 3,
    minimum: 1,
    maximum: 50,
    version: 4,
  },
];
