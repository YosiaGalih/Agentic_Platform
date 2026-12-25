import { describe, expect, it } from 'vitest';

import { ApiError } from '@/lib/api';
import {
  defaultReportRange,
  describeRoyaltyError,
  formatMoney,
  IMPORT_STATUS_LABELS,
  lineErrorText,
  REPORT_GROUP_LABELS,
  royaltyFieldErrorText,
} from '@/lib/royaltyFormat';

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);

describe('formatMoney', () => {
  it('formats the API decimal string with Indonesian separators and the currency code', () => {
    expect(formatMoney('1234.5000', 'USD')).toBe('USD 1.234,50');
    expect(formatMoney('1234567.1250', 'EUR')).toBe('EUR 1.234.567,125');
    expect(formatMoney('0.0001', 'USD')).toBe('USD 0,0001');
    expect(formatMoney('150000.0000', 'IDR')).toBe('IDR 150.000,00');
    expect(formatMoney('12', 'JPY')).toBe('JPY 12,00');
  });

  it('keeps the sign of refunds and drops it from zero', () => {
    expect(formatMoney('-1234.5000', 'USD')).toBe('USD -1.234,50');
    expect(formatMoney('-0.5000', 'USD')).toBe('USD -0,50');
    expect(formatMoney('-0.0000', 'USD')).toBe('USD 0,00');
    expect(formatMoney('0000123.4000', 'USD')).toBe('USD 123,40');
  });

  it('never goes through a floating-point number', () => {
    // Past 2^53 a Number would round these digits away.
    expect(formatMoney('12345678901234567890.1234', 'USD')).toBe('USD 12.345.678.901.234.567.890,1234');
    expect(formatMoney('0.1000', 'USD')).toBe('USD 0,10');
  });

  it('shows a missing amount as a dash and anything else as visible text', () => {
    expect(formatMoney(null, 'USD')).toBe('—');
    expect(formatMoney(undefined, 'USD')).toBe('—');
    expect(formatMoney('1.5', null)).toBe('1,50');
    expect(formatMoney('1e5', 'USD')).toBe('USD 1e5');
    expect(formatMoney(`12${RLO}`, `US${RLO}`)).not.toContain(RLO);
  });
});

describe('royalty labels and errors', () => {
  it('labels import statuses and report groups in Indonesian', () => {
    expect(IMPORT_STATUS_LABELS.PENDING_APPROVAL).toBe('Menunggu persetujuan');
    expect(IMPORT_STATUS_LABELS.POSTED).toBe('Diposting');
    expect(REPORT_GROUP_LABELS.month).toBe('Per bulan');
    expect(REPORT_GROUP_LABELS.category).toBe('Per kategori');
  });

  it('explains every parser code of a line and shows an unknown one as text', () => {
    for (const code of [
      'BAD_DATE',
      'BAD_AMOUNT',
      'SCALE_TOO_LARGE',
      'AMOUNT_OUT_OF_RANGE',
      'CURRENCY_NOT_ALLOWED',
      'MISSING_ASSET_REF',
      'MISSING_AMOUNT',
      'BAD_UNITS',
      'CELL_TOO_LONG',
      'TEXT_REJECTED',
      'EXTRA_CELLS',
    ]) {
      expect(lineErrorText(code)).not.toBe(code);
    }
    expect(lineErrorText('BAD_DATE')).toBe('Tanggal tidak sesuai format pemetaan.');
    expect(lineErrorText('EXTRA_CELLS')).toBe(
      'Baris ini punya sel terisi di luar kolom header, sehingga kolomnya bergeser (mis. angka 1,234.50 tanpa tanda kutip).',
    );
    expect(lineErrorText(`NEW${RLO}`)).toBe('NEW\u27e6U+202E\u27e7');
    expect(lineErrorText(null)).toBe('');
  });

  it('gives the royalty meaning of a self-approval and the file problem of a refused upload', () => {
    expect(describeRoyaltyError(new ApiError(409, 'SELF_APPROVAL', 'x', null, []))).toBe(
      'Anda tidak dapat menyetujui posting impor yang Anda unggah atau ajukan sendiri.',
    );
    expect(describeRoyaltyError(new ApiError(409, 'DUPLICATES_CHANGED', 'x', 'req-1', []))).toContain('(ID permintaan: req-1)');
    expect(describeRoyaltyError(new ApiError(400, 'VALIDATION_FAILED', 'x', null, [{ field: 'file', code: 'TOO_LARGE' }]))).toBe(
      'File lebih dari 1.000.000 byte.',
    );
    expect(describeRoyaltyError(new ApiError(400, 'VALIDATION_FAILED', 'x', null, [{ field: 'file', code: 'ENCODING' }]))).toBe(
      'File bukan teks UTF-8. Di Excel, simpan ulang lewat Save As → "CSV UTF-8 (Comma delimited)".',
    );
    expect(describeRoyaltyError(new ApiError(409, 'NOT_A_STOCK_UNIT', 'x', null, []))).toBe('Unit bisnis ini bukan unit Stock Video.');
    expect(describeRoyaltyError(new ApiError(403, 'PERMISSION_DENIED', 'x', null, []))).toBe(
      'Akses ditolak. Anda tidak memiliki izin untuk tindakan ini.',
    );
  });

  it('explains mapping and manual-entry field codes', () => {
    expect(royaltyFieldErrorText('MAPPING_COLUMN_MISSING')).toBe('Kolom ini tidak ada di header file.');
    expect(royaltyFieldErrorText('MISSING_AMOUNT')).toBe('Isi bruto atau neto.');
    expect(royaltyFieldErrorText('EMPTY')).toBe('Wajib diisi.');
    expect(royaltyFieldErrorText(undefined)).toBeUndefined();
    expect(royaltyFieldErrorText('string_too_long')).toBe('Terlalu panjang.');
    expect(royaltyFieldErrorText('SOMETHING_NEW')).toBe('Nilai tidak valid.');
  });
});

describe('defaultReportRange', () => {
  it('covers the twelve months that end with the current one', () => {
    expect(defaultReportRange(new Date('2026-12-20T10:00:00Z'))).toEqual({ from: '2026-01', to: '2026-12' });
    expect(defaultReportRange(new Date('2026-03-05T10:00:00Z'))).toEqual({ from: '2025-04', to: '2026-03' });
  });
});
