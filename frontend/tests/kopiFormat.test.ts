import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import { ApiError } from '@/lib/api';
import {
  describeKopiError,
  kopiFieldErrorText,
  formatPercent,
  formatQuantity,
  formatUnitCost,
  formatValue,
  isKopiQuantity,
  kopiUnitLabel,
  recipeProblemText,
} from '@/lib/kopiFormat';

describe('kopi quantities and money', () => {
  it('shows quantities in the base unit with Indonesian separators and a real minus sign', () => {
    expect(formatQuantity('12000.000', 'ML')).toBe('12.000 ml');
    expect(formatQuantity('1.250', 'GRAM')).toBe('1,25 g');
    expect(formatQuantity('-120.000', 'ML')).toBe('\u2212120 ml');
    expect(formatQuantity('0.000', 'PCS')).toBe('0 pcs');
    expect(formatQuantity('-0.000', 'PCS')).toBe('0 pcs');
    expect(formatQuantity(null, 'ML')).toBe('—');
  });

  it('rounds a unit cost half up to two places and drops trailing zeros', () => {
    expect(formatUnitCost('20.000000')).toBe('Rp 20');
    expect(formatUnitCost('0.250000')).toBe('Rp 0,25');
    expect(formatUnitCost('26.086957')).toBe('Rp 26,09');
    expect(formatUnitCost('0.005000')).toBe('Rp 0,01');
    expect(formatUnitCost('0.004999')).toBe('Rp 0');
    expect(formatUnitCost('1999.995000')).toBe('Rp 2.000');
    expect(formatUnitCost(null)).toBe('—');
  });

  it('rounds a value half up to whole rupiah', () => {
    expect(formatValue('13800.0000')).toBe('Rp 13.800');
    expect(formatValue('521.7391')).toBe('Rp 522');
    expect(formatValue('521.4999')).toBe('Rp 521');
    expect(formatValue('-2000.0000')).toBe('\u2212Rp 2.000');
    expect(formatValue('-0.4000')).toBe('Rp 0');
    expect(formatValue(null)).toBe('—');
  });

  it('shows a percent with a decimal comma', () => {
    expect(formatPercent('12.50')).toBe('12,5%');
    expect(formatPercent('20.00')).toBe('20%');
    expect(formatPercent('0')).toBe('0%');
  });

  it('shows text that is not a decimal as visible text instead of guessing', () => {
    expect(formatQuantity('1e3', 'ML')).toBe('1e3 ml');
    expect(formatValue('abc')).toBe('Rp abc');
  });

  it('reads a typed quantity as the API pattern allows', () => {
    expect(isKopiQuantity('1000')).toBe(true);
    expect(isKopiQuantity('0.5')).toBe(true);
    expect(isKopiQuantity('1,5')).toBe(false);
    expect(isKopiQuantity('1.2345')).toBe(false);
    expect(isKopiQuantity('-1')).toBe(false);
    expect(isKopiQuantity('')).toBe(false);
    expect(kopiUnitLabel('GRAM')).toBe('g');
  });

  it('never turns money or quantities into numbers', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/lib/kopiFormat.ts'), 'utf8');
    expect(source).not.toMatch(/Number\(|parseFloat\(|parseInt\(/);
  });
});

describe('kopi errors', () => {
  it('names each recipe problem in Indonesian, with its group, option and item', () => {
    expect(recipeProblemText('NO_LINES')).toBe('Resep belum punya baris bahan.');
    expect(recipeProblemText('DEFAULT_COUNT group=UKURAN')).toBe('Grup UKURAN harus punya tepat satu pilihan bawaan.');
    expect(recipeProblemText('NEGATIVE_DELTA_EXCEEDS_BASE group=UKURAN option=BESAR item=GELAS_12OZ')).toBe(
      'Pilihan BESAR (grup UKURAN) mengurangi GELAS_12OZ lebih dari jumlahnya di resep dasar.',
    );
    expect(recipeProblemText('ITEM_INACTIVE item=SUSU_OAT group=SUSU option=OAT')).toBe(
      'Barang SUSU_OAT sudah diarsipkan (pilihan OAT, grup SUSU).',
    );
    expect(recipeProblemText('ITEM_INACTIVE item=SUSU_OAT')).toBe('Barang SUSU_OAT sudah diarsipkan.');
    expect(recipeProblemText('SOMETHING_NEW item=X')).toBe('SOMETHING_NEW item=X');
  });

  it('warns that a reused key may mean the earlier attempt was saved, instead of inviting a resend (M1 review #3)', () => {
    const text = describeKopiError(new ApiError(409, 'IDEMPOTENCY_KEY_REUSED', 'x', null, []));
    expect(text).toContain('mungkin sudah tersimpan');
    expect(text).not.toContain('coba lagi');
  });

  it('explains why finished goods and never-received items are refused (M1 review #2, #4)', () => {
    const none = () => undefined;
    expect(kopiFieldErrorText('produced_item', none)).toBe('Barang produk jadi masuk lewat Produksi, bukan Pembelian.');
    expect(kopiFieldErrorText('no_opening_cost', none)).toBe(
      'Barang ini belum pernah diterima. Catat stok awalnya lewat Pembelian (sumber uang Lainnya), lalu hitung lagi.',
    );
  });

  it('explains the Kopi refusals people meet in Indonesian', () => {
    const conflict = (code: string) => new ApiError(409, code, 'english text', null, []);
    expect(describeKopiError(conflict('RECIPE_NOT_ACTIVE'))).toBe(
      'Resep ini tidak aktif lagi (ada versi baru atau masih draf). Muat ulang dan pilih resep aktif.',
    );
    expect(describeKopiError(conflict('ITEM_IN_PENDING_COUNT'))).toBe(
      'Sebagian barang masih ada di stock opname yang menunggu persetujuan.',
    );
    expect(describeKopiError(conflict('SELF_APPROVAL'))).toBe('Pengajuan Anda sendiri harus disetujui orang lain.');
    expect(describeKopiError(new ApiError(400, 'FEE_NOT_ALLOWED', 'x', null, []))).toBe('Kanal langsung tidak memakai potongan platform; isi 0.');
    expect(describeKopiError(new ApiError(400, 'UNKNOWN_OPTION_CODE', 'x', null, []))).toBe(
      'Tambahan harga menyebut pilihan yang tidak ada di resep aktif atau draf produk ini.',
    );
    expect(describeKopiError(new ApiError(400, 'CODE_RESERVED', 'x', null, []))).toBe('Awalan PJ_ dipakai untuk barang produk jadi.');
    expect(describeKopiError(new ApiError(400, 'OPTIONS_NOT_ALLOWED', 'x', null, []))).toBe('Resep produksi tidak punya grup pilihan.');
    expect(describeKopiError(new ApiError(409, 'RECIPE_LOCKED', 'x', 'req-9', []))).toBe(
      'Versi resep yang sudah aktif atau pensiun tidak dapat diubah; buat versi baru. (ID permintaan: req-9)',
    );
    expect(describeKopiError(new ApiError(404, 'NOT_FOUND', 'x', null, []))).toBe('Data tidak ditemukan.');
    expect(describeKopiError(new ApiError(401, 'STEP_UP_REQUIRED', 'x', null, []))).toBe(
      'Masuk ulang dengan MFA terlebih dahulu (verifikasi terakhir lebih dari 15 menit lalu).',
    );
  });
});
