import type { RoyaltyImport, RoyaltyLine, RoyaltyMapping } from '@/lib/types';

import { BU } from './fixtures';
import { OPERATOR } from './stockFixtures';

export const IMPORT_ID = '55555555-5555-4555-8555-555555555551';
export const MAPPING_ID = '55555555-5555-4555-8555-555555555552';
export const LINE_ID = '55555555-5555-4555-8555-555555555553';
export const APPROVAL_HASH = 'e'.repeat(64);
export const FINANCE_REF = { id: 'ffffffff-ffff-4fff-8fff-ffffffffffff', display_name: 'Finance Demo' };

/** What the Finance role holds in every unit (policy.py: royalties read and approve, nothing else of stock). */
export const FINANCE_PERMISSIONS = ['office.overview.read', 'stock.royalties.read', 'stock.royalties.approve'];

export function mappingFixture(overrides: Partial<RoyaltyMapping> = {}): RoyaltyMapping {
  return {
    id: MAPPING_ID,
    business_unit_id: BU.stock.id,
    platform_key: 'adobe_stock',
    name: 'Adobe bulanan',
    version_number: 1,
    columns: { period_date: 'Date', external_asset_id: 'Asset ID', net_amount: 'Net', currency: 'Currency' },
    fixed_currency: null,
    date_format: 'YYYY-MM-DD',
    decimal_separator: '.',
    delimiter: ',',
    created_by: OPERATOR,
    created_at: '2026-12-20T08:00:00Z',
    ...overrides,
  };
}

/** A CSV import in preview, as `GET /stock/royalties/imports/{id}` answers it. */
export function importFixture(overrides: Partial<RoyaltyImport> = {}): RoyaltyImport {
  return {
    id: IMPORT_ID,
    business_unit_id: BU.stock.id,
    platform_key: 'adobe_stock',
    kind: 'CSV',
    mapping: { id: MAPPING_ID, name: 'Adobe bulanan', version_number: 1 },
    file_sha256: 'd'.repeat(64),
    original_filename: 'adobe-2026-11.csv',
    status: 'PREVIEW',
    line_counts: { OK: 3, ERROR: 0, DUPLICATE: 1, SKIPPED: 1 },
    totals: null,
    approval_hash: null,
    created_by: OPERATOR,
    created_at: '2026-12-20T08:00:00Z',
    requested_by: null,
    requested_at: null,
    approved_by: null,
    approved_at: null,
    rejected_by: null,
    rejected_at: null,
    rejection_note: null,
    voided_by: null,
    voided_at: null,
    void_reason: null,
    discarded_by: null,
    discarded_at: null,
    updated_at: '2026-12-20T08:00:00Z',
    version: 1,
    dependent_duplicates: null,
    overlapping_lines: 0,
    ...overrides,
  };
}

/** The import once its importer asked for posting: totals per currency, sealed by the approval hash. */
export function pendingImportFixture(overrides: Partial<RoyaltyImport> = {}): RoyaltyImport {
  return importFixture({
    status: 'PENDING_APPROVAL',
    totals: [
      { currency: 'EUR', gross: null, withholding: null, net: '5.5000' },
      { currency: 'USD', gross: '1234.5000', withholding: '30.0000', net: '1204.5000' },
    ],
    approval_hash: APPROVAL_HASH,
    requested_by: OPERATOR,
    requested_at: '2026-12-20T09:00:00Z',
    version: 2,
    ...overrides,
  });
}

export function lineFixture(overrides: Partial<RoyaltyLine> = {}): RoyaltyLine {
  return {
    id: LINE_ID,
    import_id: IMPORT_ID,
    row_number: 2,
    period_date: '2026-11-03',
    external_asset_id: 'E-100',
    filename: null,
    gross_amount: '1234.5000',
    withholding_amount: null,
    net_amount: '1204.5000',
    currency: 'USD',
    units: 1,
    transaction_ref: null,
    license_type: null,
    title: null,
    parse_status: 'OK',
    error_code: null,
    match_status: null,
    submission_id: null,
    ...overrides,
  };
}
