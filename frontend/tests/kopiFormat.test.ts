import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import { ApiError } from '@/lib/api';
import {
  CASH_KIND_LABELS,
  describeKopiError,
  differenceText,
  GROSS_PROFIT_NOTE,
  kopiFieldErrorText,
  REPORT_STATUS_LABELS,
  formatPercent,
  formatQuantity,
  formatUnitCost,
  formatValue,
  isKopiQuantity,
  kopiUnitLabel,
  orderLineLabel,
  recipeProblemText,
  stockWarningText,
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
      'Barang ini belum pernah diterima. Catat stok awalnya lewat Pembelian (sumber uang Tanpa bayar), lalu hitung lagi.',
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

describe('kopi order texts', () => {
  it('warns of a stock that an order would take below zero, in the base unit', () => {
    expect(
      stockWarningText({ item_id: 'x', item_code: 'SUSU_OAT', item_name: 'Susu Oat', base_unit: 'ML', after: '-120.000' }),
    ).toBe('Stok Susu Oat akan negatif (\u2212120 ml)');
  });

  it('names an order line with its quantity and its options, as text', () => {
    const line = {
      quantity: 2,
      product_name: 'Kopi Susu',
      product_code: 'KOPI_SUSU',
      options: [
        { option_id: 'a', option_code: 'BESAR', option_name: 'Besar', group_name: 'Ukuran', add_on: '5000' },
        { option_id: 'b', option_code: 'OAT', option_name: 'Susu oat', group_name: 'Susu', add_on: '6000' },
      ],
    };
    expect(orderLineLabel(line)).toBe('2 \u00d7 Kopi Susu (Besar, Susu oat)');
    expect(orderLineLabel({ ...line, options: [], product_name: null })).toBe('2 \u00d7 KOPI_SUSU');
  });

  it('explains the order, payment and refund refusals in Indonesian', () => {
    const text = (code: string) => describeKopiError(new ApiError(409, code, 'server text', null, []));
    expect(text('ORDER_TOTAL_CHANGED')).toBe('Harga berubah, periksa total baru bersama pelanggan lalu konfirmasi lagi.');
    expect(text('DISCOUNT_ABOVE_POLICY')).toBe('Diskon di atas batas kebijakan menunggu persetujuan Owner.');
    expect(text('OVERPAYMENT')).toBe('Jumlah bayar melebihi sisa tagihan pesanan.');
    expect(text('REFUND_EXCEEDS_RECEIVED')).toBe('Refund melebihi uang yang diterima dikurangi refund lain pesanan ini.');
    for (const code of [
      'ORDER_DAY_PASSED',
      'ORDER_CHANGED',
      'ORDER_HAS_PAYMENTS',
      'ORDER_NOT_PAYABLE',
      'UNPAID_ORDER',
      'PAY_LATER_NEEDS_CUSTOMER',
      'PRODUCT_NOT_SELLABLE',
      'OPTION_PRICE_MISSING',
      'OPTION_SELECTION_INVALID',
      'METHOD_NOT_FOR_CHANNEL',
      'PAYMENT_NOT_REVERSIBLE',
      'DISCOUNT_ALREADY_DECIDED',
      'INVALID_ORDER_TRANSITION',
      'INVALID_REFUND_TRANSITION',
      'STALE_ORDER',
    ]) {
      expect(text(code), code).not.toContain('server text');
      expect(text(code), code).not.toBe(describeKopiError(new ApiError(409, 'NOT_A_REAL_CODE', 'x', null, [])));
    }
  });
});

describe('kopi cash, day close and reports (milestone 3)', () => {
  it('shows a difference the API computed with its sign, never computing it', () => {
    expect(differenceText('0')).toBe('Rp 0 (cocok)');
    expect(differenceText('-1000')).toBe('\u2212Rp 1.000 (kurang)');
    expect(differenceText('2500')).toBe('+Rp 2.500 (lebih)');
    expect(differenceText(null)).toBe('—');
  });

  it('labels drawer entries and report states in Indonesian', () => {
    expect(CASH_KIND_LABELS).toEqual({
      MODAL_AWAL: 'Modal awal',
      KAS_KELUAR: 'Kas keluar',
      SETORAN_OWNER: 'Setoran Owner',
      PENGAMBILAN_OWNER: 'Pengambilan Owner',
    });
    expect(REPORT_STATUS_LABELS).toEqual({ provisional: 'Sementara', final: 'Final' });
    expect(GROSS_PROFIT_NOTE).toBe(
      'Laba kotor = penjualan bersih \u2212 potongan platform \u2212 HPP; belum dikurangi biaya operasional dan overhead.',
    );
  });

  it('explains the refusals of the drawer, the day close and payouts in fixed words', () => {
    const text = (code: string) => describeKopiError(new ApiError(409, code, 'server text', null, []));
    expect(text('NOTE_REQUIRED')).toBe('Ada selisih: tulis catatan penjelasannya sebelum menutup hari.');
    expect(text('OPEN_ORDERS')).toBe('Masih ada pesanan dikonfirmasi yang belum selesai atau dibatalkan di hari ini.');
    expect(text('DAY_CLOSED')).toBe('Hari usaha ini sudah ditutup. Koreksi untuk tanggal yang sudah lewat dicatat di hari usaha berjalan; bila yang ditutup hari usaha berjalan, pesanan, pembayaran dan kas baru bisa dicatat lagi saat hari usaha berikutnya dimulai.');
    const dated = new ApiError(409, 'DAY_CLOSED', 'server text', 'req-9', [], { business_date: ['2026-12-19'] });
    expect(describeKopiError(dated)).toBe('Hari usaha 2026-12-19 sudah ditutup. Koreksi untuk tanggal yang sudah lewat dicatat di hari usaha berjalan; bila yang ditutup hari usaha berjalan, pesanan, pembayaran dan kas baru bisa dicatat lagi saat hari usaha berikutnya dimulai. (ID permintaan: req-9)');
    const odd = new ApiError(409, 'DAY_CLOSED', 'server text', null, [], { business_date: ['<b>kemarin</b>'] });
    expect(describeKopiError(odd)).toBe('Hari usaha ini sudah ditutup. Koreksi untuk tanggal yang sudah lewat dicatat di hari usaha berjalan; bila yang ditutup hari usaha berjalan, pesanan, pembayaran dan kas baru bisa dicatat lagi saat hari usaha berikutnya dimulai.');
    for (const code of [
      'CASH_NOT_REVERSIBLE',
      'DAY_ALREADY_CLOSED',
      'DAY_NOT_STARTED',
      'UNPAID_DIRECT_ORDERS',
      'NOT_A_MARKETPLACE_CHANNEL',
      'PAYOUT_PERIOD_OVERLAP',
      'PAYOUT_PERIOD_INVALID',
    ]) {
      expect(text(code), code).not.toContain('server text');
      expect(text(code), code).not.toBe(describeKopiError(new ApiError(409, 'NOT_A_REAL_CODE', 'x', null, [])));
    }
    expect(kopiFieldErrorText('in_future', () => undefined)).toBe('Tanggal tidak boleh setelah hari usaha berjalan.');
  });
});
