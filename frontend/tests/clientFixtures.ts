import type {
  ClientInvoice,
  ClientPayment,
  ClientReceipt,
  ClientRefund,
  Client,
  ClientOverride,
  ClientPreview,
  ClientProject,
  DocumentProfile,
  Me,
  ProjectCard,
  ProjectVideo,
  Quote,
  QuoteSummary,
  QuoteVersion,
  RateCard,
} from '@/lib/types';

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
  'clients.refunds.request',
  'clients.refunds.approve',
  'clients.projects.cancel',
  'clients.reports.read',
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
    erased: false,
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

// ---------------------------------------------------------------------------------------------------------------
// Client projects (Task 10).

export const CLIENT_PROJECT_ID = PROJECT_REF.id;
export const VIDEO_ID = '88888888-8888-4888-8888-888888888887';
export const VIDEO_2_ID = '88888888-8888-4888-8888-888888888888';
export const STUDIO_ID = '44444444-4444-4444-8444-444444444445';
export const PREVIEW_ID = '88888888-8888-4888-8888-88888888888a';
export const ASSET_VERSION_ID = '88888888-8888-4888-8888-88888888888b';
export const OVERRIDE_ID = '88888888-8888-4888-8888-88888888888c';
export const CREATIVE_REF = { id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', display_name: 'Client Creative Demo' };

/** A Creative Operator of Client Services: creative work, project summaries and previews, no money. */
export const CREATIVE_CLIENT_PERMISSIONS = [
  'office.overview.read',
  'tasks.read',
  'assets.read',
  'creative.read',
  'creative.edit',
  'clients.summary.read',
  'clients.previews.download',
];
/** Finance reads summaries and money, never previews. */
export const FINANCE_PERMISSIONS = [
  'office.overview.read',
  'tasks.read',
  'clients.summary.read',
  'clients.read',
  'clients.invoices.read',
  'clients.invoices.issue',
  'clients.invoices.void',
  'clients.payments.record',
  'clients.payments.verify',
  'clients.refunds.request',
  'clients.reports.read',
];

export const creativeOperator: Me = makeMe({
  user: { id: CREATIVE_REF.id, email: 'client@kbt.test', display_name: CREATIVE_REF.display_name, status: 'ACTIVE' },
  global_permissions: [],
  roles: [{ grant_id: 'g-creative', role: 'creative_operator', role_name: 'Creative Operator', scope_type: 'BUSINESS_UNIT', business_unit_id: BU.client.id }],
  business_units: [unit(BU.client, CREATIVE_CLIENT_PERMISSIONS)],
});

export const finance: Me = makeMe({
  user: { id: '99999999-9999-4999-8999-999999999999', email: 'finance@kbt.test', display_name: 'Finance Demo', status: 'ACTIVE' },
  global_permissions: [],
  roles: [{ grant_id: 'g-finance', role: 'finance', role_name: 'Finance', scope_type: 'BUSINESS_UNIT', business_unit_id: BU.client.id }],
  business_units: [unit(BU.client, FINANCE_PERMISSIONS)],
});

/** The Owner with the override grant and creative work (the real Owner holds every permission). */
export const projectOwner: Me = makeMe({
  user: { id: OWNER_REF.id, email: 'owner@kbt.test', display_name: OWNER_REF.display_name, status: 'ACTIVE' },
  roles: [{ grant_id: 'g-owner', role: 'owner', role_name: 'Owner', scope_type: 'GLOBAL', business_unit_id: null }],
  business_units: [
    unit(BU.client, [...OWNER_CLIENT_PERMISSIONS, 'clients.overrides.grant', 'creative.read', 'creative.edit', 'creative.approve', 'assets.read']),
  ],
});

export function videoFixture(overrides: Partial<ProjectVideo> = {}): ProjectVideo {
  return {
    id: VIDEO_ID,
    sequence: 1,
    code: 'PNW-2026-0001-V01',
    title: 'Video profil 30 detik',
    stage: 'SIAP_PRODUKSI',
    studio_project: null,
    revisions: { allowance: 2, used: 0, internal: 0 },
    version: 1,
    ...overrides,
  };
}

export function projectCardFixture(overrides: Partial<ProjectCard> = {}): ProjectCard {
  return {
    id: CLIENT_PROJECT_ID,
    business_unit_id: BU.client.id,
    code: PROJECT_REF.code,
    title: 'Video profil PT Nusantara',
    client: { id: CLIENT_ID, display_name: 'PT Nusantara Wisata' },
    lifecycle: 'OPEN',
    stage: 'SIAP_PRODUKSI',
    delivery_due: '2026-02-15',
    overdue: false,
    milestones_overdue: 0,
    dp_paid: true,
    outstanding: '1500000',
    video_stages: { SIAP_PRODUKSI: 1 },
    videos: [videoFixture()],
    created_at: '2026-01-02T03:00:00Z',
    updated_at: '2026-01-02T03:00:00Z',
    version: 1,
    ...overrides,
  };
}

export function clientProjectFixture(overrides: Partial<ClientProject> = {}): ClientProject {
  return {
    id: CLIENT_PROJECT_ID,
    business_unit_id: BU.client.id,
    code: PROJECT_REF.code,
    title: 'Video profil PT Nusantara',
    client: { id: CLIENT_ID, display_name: 'PT Nusantara Wisata', contact_name: 'Bu Sari', phone: '+62 812 0000 0000', email: 'sari@nusantara.test' },
    lifecycle: 'OPEN',
    stage: 'SIAP_PRODUKSI',
    delivery_due: '2026-02-15',
    overdue: false,
    milestones_overdue: 0,
    contract_total: '3000000',
    money: { contract_total: '3000000', outstanding: '1500000', dp_paid: true, all_paid: false },
    video_stages: { SIAP_PRODUKSI: 1 },
    videos: [videoFixture()],
    milestones: [],
    tasks: [],
    completed_at: null,
    completed_by: null,
    cancelled_at: null,
    created_at: '2026-01-02T03:00:00Z',
    updated_at: '2026-01-02T03:00:00Z',
    version: 1,
    ...overrides,
  };
}

export function previewFixture(overrides: Partial<ClientPreview> = {}): ClientPreview {
  return {
    id: PREVIEW_ID,
    video_id: VIDEO_ID,
    asset_version_id: ASSET_VERSION_ID,
    version_number: 1,
    status: 'READY',
    error_code: null,
    size_bytes: 734003,
    requested_by: CREATIVE_REF,
    created_at: '2026-01-03T03:00:00Z',
    updated_at: '2026-01-03T03:05:00Z',
    ...overrides,
  };
}

export function overrideFixture(overrides: Partial<ClientOverride> = {}): ClientOverride {
  return {
    id: OVERRIDE_ID,
    client_project_id: CLIENT_PROJECT_ID,
    video_id: VIDEO_ID,
    kind: 'START_PRODUCTION_BEFORE_DP',
    reason: 'Klien sudah transfer, bukti menyusul.',
    granted_by: OWNER_REF,
    granted_at: '2026-01-02T05:00:00Z',
    consumed_at: null,
    ...overrides,
  };
}

// ---------------------------------------------------------------------------------------------------------------
// Money (Task 15)

export const INVOICE_ID = '88888888-8888-4888-8888-88888888888d';
export const PAYMENT_ID = '88888888-8888-4888-8888-88888888888e';
export const RECEIPT_ID = '88888888-8888-4888-8888-88888888888f';
export const REFUND_ID = '88888888-8888-4888-8888-888888888890';
export const FILE_ID = '88888888-8888-4888-8888-888888888891';
export const FINANCE_REF = { id: '99999999-9999-4999-8999-999999999999', display_name: 'Finance Demo' };

export function invoiceFixture(overrides: Partial<ClientInvoice> = {}): ClientInvoice {
  return {
    id: INVOICE_ID,
    business_unit_id: BU.client.id,
    number: 'INV/2026/0001',
    kind: 'DP',
    state: 'ISSUED',
    payment_status: 'UNPAID',
    amount: '1500000',
    paid_amount: '0',
    outstanding: '1500000',
    currency_code: 'IDR',
    issued_on: '2026-01-02',
    due_on: '2026-01-02',
    quote: { id: QUOTE_ID, number: 'PNW/2026/0001', version_no: 1 },
    project: PROJECT_REF,
    client: { id: CLIENT_ID, display_name: 'PT Nusantara Wisata' },
    issued_by: SALES_REF,
    issued_at: '2026-01-02T03:00:00Z',
    voided_by: null,
    voided_at: null,
    void_reason: null,
    updated_at: '2026-01-02T03:00:00Z',
    version: 1,
    ...overrides,
  };
}

export function paymentFixture(overrides: Partial<ClientPayment> = {}): ClientPayment {
  return {
    id: PAYMENT_ID,
    business_unit_id: BU.client.id,
    invoice: { id: INVOICE_ID, number: 'INV/2026/0001', kind: 'DP' },
    project: PROJECT_REF,
    client: { id: CLIENT_ID, display_name: 'PT Nusantara Wisata' },
    cash_amount: '1500000',
    withholding_amount: '0',
    applied_amount: '1500000',
    currency_code: 'IDR',
    received_on: '2026-01-03',
    method: 'BANK_TRANSFER',
    note: null,
    withholding_ref: null,
    withholding_ref_added_by: null,
    withholding_ref_added_at: null,
    withholding_reference: { two_percent: '30000', four_percent: '60000', matches: null },
    payment_proof: null,
    withholding_proof: null,
    status: 'PENDING_VERIFICATION',
    recorded_by: SALES_REF,
    recorded_at: '2026-01-03T03:00:00Z',
    verified_by: null,
    verified_at: null,
    bank_reference: null,
    duplicate_reference_acknowledged: false,
    rejected_by: null,
    rejected_at: null,
    reject_reason: null,
    reversed_by: null,
    reversed_at: null,
    reverse_reason: null,
    receipt: null,
    updated_at: '2026-01-03T03:00:00Z',
    version: 1,
    ...overrides,
  };
}

export function receiptFixture(overrides: Partial<ClientReceipt> = {}): ClientReceipt {
  return {
    id: RECEIPT_ID,
    business_unit_id: BU.client.id,
    number: 'KWT/2026/0001',
    payment_id: PAYMENT_ID,
    invoice: { id: INVOICE_ID, number: 'INV/2026/0001', kind: 'DP' },
    client: { id: CLIENT_ID, display_name: 'PT Nusantara Wisata' },
    amount: '1500000',
    currency_code: 'IDR',
    issued_on: '2026-01-04',
    status: 'ISSUED',
    issued_by: FINANCE_REF,
    issued_at: '2026-01-04T03:00:00Z',
    voided_by: null,
    voided_at: null,
    ...overrides,
  };
}

export function refundFixture(overrides: Partial<ClientRefund> = {}): ClientRefund {
  return {
    id: REFUND_ID,
    business_unit_id: BU.client.id,
    project: PROJECT_REF,
    client: { id: CLIENT_ID, display_name: 'PT Nusantara Wisata' },
    amount: '500000',
    currency_code: 'IDR',
    reason: 'Proyek batal; sebagian DP dikembalikan.',
    status: 'REQUESTED',
    requested_by: FINANCE_REF,
    requested_at: '2026-01-05T03:00:00Z',
    decided_by: null,
    decided_at: null,
    reject_reason: null,
    completed_by: null,
    completed_at: null,
    paid_on: null,
    bank_reference: null,
    cancelled_by: null,
    cancelled_at: null,
    cancel_reason: null,
    updated_at: '2026-01-05T03:00:00Z',
    version: 1,
    ...overrides,
  };
}
