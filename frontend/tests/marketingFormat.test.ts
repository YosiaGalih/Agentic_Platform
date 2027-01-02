import { describe, expect, it } from 'vitest';

import { ApiError } from '@/lib/api';
import { shiftDate } from '@/lib/format';
import {
  describePostError,
  missingPieces,
  mondayOf,
  plannedAt,
  plannedDay,
  plannedText,
  plannedTime,
  postFieldError,
  postStateLabel,
  priceTag,
  weekOf,
} from '@/lib/marketingFormat';
import { busWith, canApprovePublications, canEditPosts, canWatchPublication, publishingUnitsWith } from '@/lib/permissions';

import { BU, makeMe, unit } from './fixtures';
import { postFixture } from './marketingFixtures';

const refusal = (code: string, fields: { field: string; code: string }[] = [], status = 409) =>
  new ApiError(status, code, 'x', 'r1', fields.map((one) => ({ ...one, message: 'x' })));

describe('days and hours of the calendar', () => {
  it('counts weeks from Monday, over the end of a month and a year', () => {
    expect(mondayOf('2026-12-31')).toBe('2026-12-28'); // a Thursday
    expect(mondayOf('2026-12-28')).toBe('2026-12-28');
    expect(mondayOf('2027-01-03')).toBe('2026-12-28'); // a Sunday
    expect(weekOf('2026-12-31')).toEqual(['2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-01', '2027-01-02', '2027-01-03']);
    expect(shiftDate('2026-12-28', 7)).toBe('2027-01-04');
  });

  it('reads and writes the planned time in WIB, whatever the clock of the browser says', () => {
    expect(plannedAt('2027-01-01', '06:30')).toBe('2026-12-31T23:30:00.000Z');
    expect(plannedDay('2026-12-31T23:30:00Z')).toBe('2027-01-01');
    expect(plannedTime('2026-12-31T23:30:00Z')).toBe('06.30');
    expect(plannedText('2026-12-31T23:30:00Z')).toBe('Jumat, 1 Jan 2027, 06.30 WIB');
    expect(plannedText(null)).toBe('Belum ada tanggal');
    expect(plannedAt('', '06:30')).toBeNull();
    expect(plannedAt('2027-01-01', '')).toBeNull();
    expect(plannedAt('2027-02-31', '06:30')).toBeNull();
  });
});

describe('what a post still needs', () => {
  it('names everything that is missing at once, as the API would', () => {
    const empty = postFixture({ platform: null, account_name: null, planned_at: null, caption: '', files: [] });
    expect(missingPieces(empty)).toEqual(['platform', 'akun', 'tanggal dan jam', 'teks unggahan', 'video atau foto']);
    expect(missingPieces(postFixture())).toEqual([]);
  });

  it('writes the tag of a price the way the API reads it', () => {
    expect(priceTag('KOPI_SUSU')).toBe('{{harga:KOPI_SUSU}}');
  });
});

describe('the words of a refusal', () => {
  it('has its own words for a post, and those of a publication for the rest', () => {
    expect(describePostError(refusal('POST_IS_FROZEN'))).toContain('sudah dikirim');
    expect(describePostError(refusal('VERSION_CONFLICT'))).toContain('diubah orang lain');
    expect(describePostError(refusal('SELF_APPROVAL'))).toContain('orang lain');
    expect(describePostError(refusal('WHO_KNOWS', [], 418))).not.toContain('WHO_KNOWS');
  });

  it('says at its field what is wrong with it', () => {
    const files = (code: string) => postFieldError(refusal('VALIDATION_FAILED', [{ field: 'asset_ids', code }], 400), 'asset_ids');
    expect(files('MIXED')).toContain('satu video');
    expect(files('NOT_USABLE')).toContain('tidak bisa dipakai');
    const caption = (code: string) => postFieldError(refusal('VALIDATION_FAILED', [{ field: 'caption', code }], 400), 'caption');
    expect(caption('PRICE_UNKNOWN')).toContain('daftar harga');
    expect(caption('PLACEHOLDER_INVALID')).toContain('{{harga:KODE_PRODUK}}');
    expect(postFieldError(refusal('VALIDATION_FAILED', [{ field: 'planned_at', code: 'OUT_OF_RANGE' }], 400), 'planned_at')).toContain('dua tahun');
    expect(postFieldError(refusal('VALIDATION_FAILED'), 'caption')).toBeUndefined();
  });

  it('shows a state it does not know as it came', () => {
    expect(postStateLabel('DRAFT')).toBe('Draf');
    expect(postStateLabel('SOMETHING')).toBe('SOMETHING');
  });
});

describe('who sees what', () => {
  const kopi = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['marketing.read', 'marketing.edit'])] });
  const stock = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['stock.read', 'marketing.edit'])] });

  it('counts a permission only in the unit it is for', () => {
    expect(publishingUnitsWith(kopi, 'read').map((one) => one.code)).toEqual(['KOPI_RETAIL']);
    expect(publishingUnitsWith(stock, 'read').map((one) => one.code)).toEqual(['STOCK_VIDEO']);
    expect(busWith(stock, 'marketing.edit')).toHaveLength(1);
    expect(publishingUnitsWith(stock, 'edit')).toEqual([]);
    expect(canEditPosts(kopi, BU.kopi.id)).toBe(true);
    expect(canEditPosts(kopi, BU.stock.id)).toBe(false);
    const client = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['marketing.read', 'stock.read', 'social.publications.approve'])] });
    expect(publishingUnitsWith(client, 'read')).toEqual([]);
    expect(canApprovePublications(client, BU.client.id)).toBe(false);
  });

  it('lets who uploads, approves or may open the originals watch the file', () => {
    const holder = (permissions: string[]) => makeMe({ global_permissions: [], business_units: [unit(BU.kopi, permissions)] });
    for (const permission of ['marketing.edit', 'social.publications.approve', 'assets.download_original']) {
      expect(canWatchPublication(holder([permission]), BU.kopi.id)).toBe(true);
    }
    expect(canWatchPublication(holder(['marketing.read', 'assets.read']), BU.kopi.id)).toBe(false);
  });
});
