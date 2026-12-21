import { readFileSync } from 'node:fs';
import { resolve as resolvePath } from 'node:path';

import { describe, expect, it } from 'vitest';

import { ApiError } from '@/lib/api';
import {
  AGE_BUCKET_LABELS,
  CHANNEL_LABELS,
  clientFieldErrorText,
  describeClientError,
  formatDate,
  formatMonth,
  formatRupiah,
  INVOICE_KIND_LABELS,
  INVOICE_PAYMENT_STATUS_LABELS,
  monthsBefore,
  parseRupiahInput,
  PAYMENT_METHOD_LABELS,
  PAYMENT_STATUS_LABELS,
  REFUND_STATUS_LABELS,
  jakartaToday,
  LINE_UNIT_LABELS,
  QUOTE_STATUS_LABELS,
  quoteNumberText,
} from '@/lib/clientFormat';

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);

describe('parseRupiahInput', () => {
  it('reads whole rupiah written with or without thousands separators', () => {
    expect(parseRupiahInput('1500000')).toBe('1500000');
    expect(parseRupiahInput('1.500.000')).toBe('1500000');
    expect(parseRupiahInput(' 1 500 000 ')).toBe('1500000');
    expect(parseRupiahInput('Rp 1.500.000')).toBe('1500000');
    expect(parseRupiahInput('rp1500000')).toBe('1500000');
    expect(parseRupiahInput('0')).toBe('0');
    expect(parseRupiahInput('007')).toBe('7');
    expect(parseRupiahInput('   ')).toBe('');
  });

  it('refuses decimals and ambiguous separators instead of rescaling them', () => {
    for (const text of ['1500000.00', '1.500.000.00', '1.500.000,00', '1.5', '1,5 jt', '1500.000', '1.50.000', '-500', '1e6', '1,500,000', '15 00', 'Rp']) {
      expect(parseRupiahInput(text), text).toBeNull();
    }
  });
});

describe('formatRupiah', () => {
  it('formats the API string of whole rupiah with Indonesian thousands separators', () => {
    expect(formatRupiah('1350000')).toBe('Rp 1.350.000');
    expect(formatRupiah('0')).toBe('Rp 0');
    expect(formatRupiah('999')).toBe('Rp 999');
    expect(formatRupiah('1000')).toBe('Rp 1.000');
    expect(formatRupiah('99999999999')).toBe('Rp 99.999.999.999');
  });

  it('never goes through a floating-point number', () => {
    // Past 2^53 a Number would round these digits away; the API never sends this many, the page still keeps them.
    expect(formatRupiah('12345678901234567890')).toBe('Rp 12.345.678.901.234.567.890');
    const source = readFileSync(resolvePath(process.cwd(), 'src/lib/clientFormat.ts'), 'utf8');
    expect(source).not.toContain('Number(');
    expect(source).not.toContain('parseFloat(');
    expect(source).not.toContain('parseInt(');
  });

  it('shows a missing amount as a dash and anything that is not whole rupiah as visible text', () => {
    expect(formatRupiah(null)).toBe('—');
    expect(formatRupiah(undefined)).toBe('—');
    expect(formatRupiah('1500.50')).toBe('Rp 1500.50');
    expect(formatRupiah('1e5')).toBe('Rp 1e5');
    expect(formatRupiah(`12${RLO}`)).not.toContain(RLO);
  });
});

describe('dates and numbers', () => {
  it('takes today in Asia/Jakarta (UTC+7), as the API judges expiry', () => {
    expect(jakartaToday(new Date('2026-12-21T16:59:59Z'))).toBe('2026-12-21');
    expect(jakartaToday(new Date('2026-12-21T17:00:00Z'))).toBe('2026-12-22');
  });

  it('names a quote by its number, or as a draft before the first submission', () => {
    expect(quoteNumberText('PNW/2026/0001')).toBe('PNW/2026/0001');
    expect(quoteNumberText(null)).toBe('Draf (belum bernomor)');
  });
});

describe('labels and errors', () => {
  it('labels statuses, channels and line units in Indonesian', () => {
    expect(QUOTE_STATUS_LABELS.PENDING_APPROVAL).toBe('Menunggu persetujuan');
    expect(QUOTE_STATUS_LABELS.EXPIRED).toBe('Kedaluwarsa');
    expect(QUOTE_STATUS_LABELS.ACCEPTED).toBe('Diterima klien');
    expect(CHANNEL_LABELS.WHATSAPP).toBe('WhatsApp');
    expect(LINE_UNIT_LABELS.PER_10_SECONDS).toBe('per 10 detik');
  });

  it('explains every quote error code in fixed Indonesian text', () => {
    for (const code of [
      'QUOTE_CHANGED',
      'QUOTE_EXPIRED',
      'INVALID_QUOTE_TRANSITION',
      'SELF_APPROVAL',
      'DISCOUNT_ABOVE_POLICY',
      'RATE_CARD_INACTIVE',
      'DOCUMENT_PROFILE_MISSING',
      'PROJECT_NOT_OPEN',
      'CLIENT_ARCHIVED',
      'PROOF_NOT_CLEAN',
      'DOCUMENT_TOO_LONG',
      'TOO_MANY_VIDEOS',
      'NOT_A_CLIENT_UNIT',
      'RATE_CARD_LOCKED',
    ]) {
      const text = describeClientError(new ApiError(409, code, 'server text', null, []));
      expect(text, code).not.toContain('server text');
      expect(text, code).not.toBe('Terjadi kesalahan yang tidak terduga.');
    }
    expect(describeClientError(new ApiError(409, 'DISCOUNT_ABOVE_POLICY', 'x', 'req-1', []))).toBe(
      'Diskon melebihi batas rate card aktif. (ID permintaan: req-1)',
    );
    // Codes of earlier phases fall back to the shared messages.
    expect(describeClientError(new ApiError(409, 'VERSION_CONFLICT', 'x', null, []))).toContain('Muat ulang');
  });

  it('explains the field codes of quotes, clients and settings', () => {
    expect(clientFieldErrorText('needs_project')).toBe('Revisi tambahan hanya untuk penawaran tambahan pada proyek.');
    expect(clientFieldErrorText('no_video')).toBe('Penawaran dasar perlu minimal satu baris yang menghasilkan video.');
    expect(clientFieldErrorText('too_many_videos')).toBe('Satu penawaran paling banyak 20 video.');
    expect(clientFieldErrorText('in_the_past')).toBe('Tanggal tidak boleh sebelum hari ini.');
    expect(clientFieldErrorText('invalid_email')).toBe('Format email tidak valid.');
    expect(clientFieldErrorText('invalid_bank_account')).toBe('Nomor rekening harus 6–20 digit angka.');
    // Unknown codes still say something, and codes of the shared table keep their text.
    expect(clientFieldErrorText('something_new')).toBe('Nilai tidak valid.');
    expect(clientFieldErrorText('missing')).toBe('Wajib diisi.');
    expect(clientFieldErrorText(undefined)).toBeUndefined();
  });
});

describe('money labels and errors', () => {
  it('labels invoices, payments, refunds and ageing buckets in Indonesian', () => {
    expect(INVOICE_KIND_LABELS.FINAL).toBe('Pelunasan');
    expect(INVOICE_PAYMENT_STATUS_LABELS.PARTIALLY_PAID).toBe('Dibayar sebagian');
    expect(PAYMENT_STATUS_LABELS.PENDING_VERIFICATION).toBe('Menunggu verifikasi');
    expect(PAYMENT_METHOD_LABELS.BANK_TRANSFER).toBe('Transfer bank');
    expect(REFUND_STATUS_LABELS.COMPLETED).toBe('Selesai ditransfer');
    expect(AGE_BUCKET_LABELS.D90_PLUS).toBe('> 90 hari');
  });

  it('explains every money error code in fixed Indonesian text', () => {
    for (const code of [
      'OVERPAYMENT',
      'INVOICE_NOT_OPEN',
      'INVOICE_NOT_ISSUED',
      'INVOICE_EXISTS',
      'INVOICE_HAS_PAYMENTS',
      'NOTHING_TO_INVOICE',
      'QUOTE_NOT_ACCEPTED',
      'PAYMENT_NOT_PENDING',
      'PAYMENT_NOT_VERIFIED',
      'PAYMENT_NOT_OPEN',
      'PAYMENT_PENDING',
      'DUPLICATE_BANK_REFERENCE',
      'NO_WITHHOLDING',
      'WITHHOLDING_REF_SET',
      'REFUND_EXCEEDS_PAID',
      'REFUND_NOT_REQUESTED',
      'REFUND_NOT_APPROVED',
      'PROJECT_NOT_CANCELLED',
      'IDEMPOTENCY_KEY_REUSED',
    ]) {
      const text = describeClientError(new ApiError(409, code, 'server text', null, []));
      expect(text, code).not.toContain('server text');
      expect(text, code).not.toBe('Terjadi kesalahan yang tidak terduga.');
    }
  });

  it('lets a screen say what SELF_APPROVAL means there', () => {
    const error = new ApiError(409, 'SELF_APPROVAL', 'x', 'req-9', []);
    expect(describeClientError(error, { SELF_APPROVAL: 'Pembayaran yang Anda catat diverifikasi orang lain.' })).toBe(
      'Pembayaran yang Anda catat diverifikasi orang lain. (ID permintaan: req-9)',
    );
  });

  it('names the refundable amount the API sent with REFUND_EXCEEDS_PAID', () => {
    const error = new ApiError(409, 'REFUND_EXCEEDS_PAID', 'x', null, [], { refundable: ['1500000'] });
    expect(describeClientError(error)).toBe('Jumlah refund melebihi uang yang diterima. Paling banyak Rp 1.500.000.');
  });

  it('explains the field codes of payments, refunds and reports', () => {
    expect(clientFieldErrorText('nothing_paid')).toBe('Isi uang diterima atau PPh 23 yang dipotong (lebih dari 0).');
    expect(clientFieldErrorText('no_withholding')).toBe('Hanya untuk pembayaran yang dipotong PPh 23.');
    expect(clientFieldErrorText('in_future')).toBe('Tanggal tidak boleh setelah hari ini.');
    expect(clientFieldErrorText('before_approval')).toBe('Tanggal tidak boleh sebelum refund disetujui.');
    expect(clientFieldErrorText('BEFORE_TODAY')).toBe('Piutang dihitung per hari ini atau sesudahnya.');
    expect(clientFieldErrorText('RANGE_TOO_LONG')).toBe('Rentang paling lama 36 bulan.');
  });
});

describe('months', () => {
  it('names an API month and counts months back for the default range', () => {
    expect(formatMonth('2026-12')).toBe('Des 2026');
    expect(formatMonth('bogus')).toBe('bogus');
    expect(monthsBefore('2026-03', 11)).toBe('2025-04');
    expect(monthsBefore('2026-12', 0)).toBe('2026-12');
  });

  it('shows a negative net amount with its sign', () => {
    expect(formatRupiah('-500000')).toBe('-Rp 500.000');
  });
});

describe('formatDate', () => {
  it('shows an API date in Indonesian and anything else as visible text', () => {
    expect(formatDate('2026-12-21')).toBe('21 Des 2026');
    expect(formatDate('2027-01-04')).toBe('4 Jan 2027');
    expect(formatDate(null)).toBe('—');
    expect(formatDate('2026-13-01')).toBe('2026-13-01');
  });
});
