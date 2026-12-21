import type { Client, DocumentProfile, Me, Quote, QuoteSummary, QuoteVersion, RateCard } from '@/lib/types';

import { BU, makeMe, unit } from './fixtures';

export const CLIENT_ID = '88888888-8888-4888-8888-888888888881';
export const CARD_ID = '88888888-8888-4888-8888-888888888882';
export const PROFILE_ID = '88888888-8888-4888-8888-888888888883';
export const QUOTE_ID = '88888888-8888-4888-8888-888888888884';
export const QUOTE_VERSION_ID = '88888888-8888-4888-8888-888888888885';
export const PROJECT_REF = { id: '88888888-8888-4888-8888-888888888886', code: 'PNW-2026-0001' };
export const QUOTE_HASH = 'a'.repeat(64);

export const SALES_REF = { id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', display_name: 'Sales Demo' };
export const OWNER_REF = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' };

/** What Sales/CS holds in the CLIENT_SERVICES unit (backend policy.py `_CLIENTS_SALES`). */
export const SALES_PERMISSIONS = [
  'office.overview.read',
  'tasks.read',
  'clients.summary.read',
  'clients.read',
  'clients.edit',
  'clients.quotes.edit',
  'clients.previews.download',
  'clients.invoices.read',
  'clients.invoices.issue',
  'clients.payments.record',
];
/** The Administrator's names-only summary. */
export const ADMIN_PERMISSIONS = ['office.overview.read', 'tasks.read', 'clients.summary.read'];
/** The Owner holds every clients.* permission. */
export const OWNER_CLIENT_PERMISSIONS = [
  ...SALES_PERMISSIONS,
  'clients.quotes.approve',
  'clients.rate_card.manage',
  'clients.invoices.void',
  'clients.payments.verify',
];

export const sales: Me = makeMe({
  user: { id: SALES_REF.id, email: 'sales@kbt.test', display_name: SALES_REF.display_name, status: 'ACTIVE' },
  global_permissions: [],
  roles: [{ grant_id: 'g-sales', role: 'sales_cs', role_name: 'Sales/CS', scope_type: 'BUSINESS_UNIT', business_unit_id: BU.client.id }],
  business_units: [unit(BU.client, SALES_PERMISSIONS)],
});

export const administrator: Me = makeMe({
  user: { id: 'ffffffff-ffff-4fff-8fff-ffffffffffff', email: 'admin@kbt.test', display_name: 'Admin Demo', status: 'ACTIVE' },
  global_permissions: ['users.read', 'users.manage', 'audit.read'],
  roles: [{ grant_id: 'g-admin', role: 'administrator', role_name: 'Administrator', scope_type: 'GLOBAL', business_unit_id: null }],
  business_units: [unit(BU.client, ADMIN_PERMISSIONS), unit(BU.stock, ADMIN_PERMISSIONS)],
});

export const owner: Me = makeMe({
  user: { id: OWNER_REF.id, email: 'owner@kbt.test', display_name: OWNER_REF.display_name, status: 'ACTIVE' },
  roles: [{ grant_id: 'g-owner', role: 'owner', role_name: 'Owner', scope_type: 'GLOBAL', business_unit_id: null }],
  business_units: [unit(BU.client, OWNER_CLIENT_PERMISSIONS)],
});

export function clientFixture(overrides: Partial<Client> = {}): Client {
  return {
    id: CLIENT_ID,
    business_unit_id: BU.client.id,
    display_name: 'PT Contoh Jaya',
    status: 'ACTIVE',
    details: {
      contact_name: 'Budi',
      phone: '+62 812 3456 7890',
      email: 'budi@contoh.co.id',
      billing_address: 'Jl. Merdeka 1\nJakarta',
      npwp: null,
      note: null,
    },
    created_by: SALES_REF,
    created_at: '2026-12-20T08:00:00Z',
    updated_at: '2026-12-20T08:00:00Z',
    archived_at: null,
    version: 1,
    ...overrides,
  };
}

export function rateCardFixture(overrides: Partial<RateCard> = {}): RateCard {
  return {
    id: CARD_ID,
    business_unit_id: BU.client.id,
    version_number: 1,
    status: 'ACTIVE',
    max_discount_percent: 20,
    default_dp_percent: 50,
    items: [
      {
        id: '99999999-9999-4999-8999-999999999991',
        position: 1,
        code: 'VIDEO_30S',
        kind: 'PACKAGE',
        name: 'Video promosi 30 detik',
        description: null,
        unit_price: '1500000',
        currency_code: 'IDR',
        unit: 'PER_PACKAGE',
        base_duration_s: 30,
        revision_allowance: 2,
        creates_video: true,
      },
      {
        id: '99999999-9999-4999-8999-999999999992',
        position: 2,
        code: 'FORMAT_9X16',
        kind: 'ADDON',
        name: 'Versi format 9:16',
        description: null,
        unit_price: '250000',
        currency_code: 'IDR',
        unit: 'PER_ITEM',
        base_duration_s: null,
        revision_allowance: 1,
        creates_video: true,
      },
      {
        id: '99999999-9999-4999-8999-999999999993',
        position: 3,
        code: 'EXPRESS',
        kind: 'ADDON',
        name: 'Pengerjaan kilat',
        description: null,
        unit_price: '500000',
        currency_code: 'IDR',
        unit: 'PER_ITEM',
        base_duration_s: null,
        revision_allowance: null,
        creates_video: false,
      },
    ],
    created_by: OWNER_REF,
    activated_by: OWNER_REF,
    activated_at: '2026-12-19T08:00:00Z',
    retired_at: null,
    created_at: '2026-12-19T07:00:00Z',
    updated_at: '2026-12-19T08:00:00Z',
    version: 2,
    ...overrides,
  };
}

export function profileFixture(overrides: Partial<DocumentProfile> = {}): DocumentProfile {
  return {
    id: PROFILE_ID,
    business_unit_id: BU.client.id,
    version_number: 1,
    status: 'ACTIVE',
    business_name: 'KOPI BUKA TUTUP Studio',
    address: 'Jl. Kopi 2\nBandung',
    phone: null,
    email: null,
    npwp: null,
    bank_name: 'BCA',
    bank_account_number: '1234567890',
    bank_account_holder: 'KBT Studio',
    created_by: OWNER_REF,
    activated_by: OWNER_REF,
    activated_at: '2026-12-19T08:00:00Z',
    retired_at: null,
    created_at: '2026-12-19T07:00:00Z',
    version: 2,
    ...overrides,
  };
}

export function quoteVersionFixture(overrides: Partial<QuoteVersion> = {}): QuoteVersion {
  return {
    id: QUOTE_VERSION_ID,
    version_no: 1,
    state: 'CURRENT',
    rate_card_id: CARD_ID,
    rate_card_version_number: 1,
    title: 'Video promosi produk',
    scope: 'Dua video promosi.',
    exclusions: null,
    client_note: null,
    discount_percent: 10,
    dp_percent: 50,
    delivery_due: '2027-01-31',
    valid_until: '2027-01-04',
    subtotal: '3000000',
    discount_amount: '300000',
    total: '2700000',
    dp_amount: '1350000',
    final_amount: '1350000',
    tax_mode: 'NONE',
    tax_amount: '0',
    currency_code: 'IDR',
    video_count: 2,
    payload_hash: null,
    submitted_by: null,
    submitted_at: null,
    approved_by: null,
    approved_at: null,
    has_pdf: false,
    bank: null,
    lines: [
      {
        position: 1,
        item_code: 'VIDEO_30S',
        item_kind: 'PACKAGE',
        item_name: 'Video promosi 30 detik',
        unit: 'PER_PACKAGE',
        unit_price: '1500000',
        quantity: 2,
        line_total: '3000000',
        creates_video: true,
        revision_allowance: 2,
        target_video: null,
      },
    ],
    created_by: SALES_REF,
    created_at: '2026-12-21T08:00:00Z',
    ...overrides,
  };
}

export function quoteFixture(overrides: Partial<Quote> = {}, version: Partial<QuoteVersion> = {}): Quote {
  const current = quoteVersionFixture(version);
  return {
    id: QUOTE_ID,
    business_unit_id: BU.client.id,
    number: null,
    kind: 'BASE',
    status: 'DRAFT',
    display_status: 'DRAFT',
    client: { id: CLIENT_ID, display_name: 'PT Contoh Jaya' },
    project: null,
    current_version: current,
    versions: [
      {
        version_no: current.version_no,
        state: 'CURRENT',
        total: current.total,
        submitted_at: current.submitted_at,
        approved_at: current.approved_at,
        has_pdf: current.has_pdf,
      },
    ],
    created_by: SALES_REF,
    created_at: '2026-12-21T08:00:00Z',
    updated_at: '2026-12-21T08:00:00Z',
    version: 1,
    ...overrides,
  };
}

/** A quote waiting for the Owner: numbered, hashed and bound to the active profile's bank account. */
export function pendingQuote(overrides: Partial<Quote> = {}, version: Partial<QuoteVersion> = {}): Quote {
  return quoteFixture(
    { number: 'PNW/2026/0001', status: 'PENDING_APPROVAL', display_status: 'PENDING_APPROVAL', version: 2, ...overrides },
    {
      payload_hash: QUOTE_HASH,
      submitted_by: SALES_REF,
      submitted_at: '2026-12-21T09:00:00Z',
      bank: { bank_name: 'BCA', bank_account_number: '1234567890', bank_account_holder: 'KBT Studio' },
      ...version,
    },
  );
}

export function quoteSummary(quote: Quote): QuoteSummary {
  return {
    id: quote.id,
    business_unit_id: quote.business_unit_id,
    number: quote.number,
    kind: quote.kind,
    status: quote.status,
    display_status: quote.display_status,
    client: quote.client,
    project: quote.project,
    version_no: quote.current_version.version_no,
    title: quote.current_version.title,
    total: quote.current_version.total,
    valid_until: quote.current_version.valid_until,
    created_at: quote.created_at,
    updated_at: quote.updated_at,
  };
}
