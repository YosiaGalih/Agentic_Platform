import { ApiError, describeApiError } from './api';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { own } from './studioFormat';
import type {
  KopiBaseUnit,
  KopiChannelKind,
  KopiCountStatus,
  KopiGroupRule,
  KopiItemKind,
  KopiPaymentSource,
  KopiProductKind,
  KopiRecipePurpose,
  KopiRecipeStatus,
  KopiRecordStatus,
} from './types';

/**
 * Indonesian labels and formatting of KOPI BUKA TUTUP (docs/phase-5/DESIGN.md). Quantities, unit costs and
 * values arrive as decimal strings and are rounded here as strings, digit by digit: the page never turns them
 * into numbers and never adds them up, so what it shows is what the backend computed.
 */

const DECIMAL = /^(-?)(\d+)(?:\.(\d+))?$/;
const MINUS = '\u2212';

/** Adds one to a string of digits ("199" -> "200"). */
function incrementDigits(digits: string): string {
  const chars = digits.split('');
  for (let index = chars.length - 1; index >= 0; index -= 1) {
    if (chars[index] === '9') {
      chars[index] = '0';
    } else {
      chars[index] = String.fromCharCode((chars[index] as string).charCodeAt(0) + 1);
      return chars.join('');
    }
  }
  return `1${chars.join('')}`;
}

interface Rounded {
  negative: boolean;
  whole: string;
  fraction: string;
}

/** Rounds a decimal string half up (away from zero) to `places`; null when the text is not a decimal. */
function roundHalfUp(text: string, places: number): Rounded | null {
  const match = DECIMAL.exec(text);
  if (!match) {
    return null;
  }
  const [, sign = '', whole = '0', fraction = ''] = match;
  const padded = fraction.padEnd(places + 1, '0');
  let digits = `${whole}${padded.slice(0, places)}`;
  if ((padded[places] ?? '0') >= '5') {
    digits = incrementDigits(digits);
  }
  digits = digits.padStart(places + 1, '0');
  const roundedWhole = digits.slice(0, digits.length - places).replace(/^0+(?=\d)/, '');
  const roundedFraction = digits.slice(digits.length - places);
  const zero = /^0*$/.test(roundedWhole) && /^0*$/.test(roundedFraction);
  return { negative: sign === '-' && !zero, whole: roundedWhole, fraction: roundedFraction };
}

function groupThousands(digits: string): string {
  const head = digits.length % 3;
  const groups = head > 0 ? [digits.slice(0, head)] : [];
  for (let index = head; index < digits.length; index += 3) {
    groups.push(digits.slice(index, index + 3));
  }
  return groups.join('.');
}

/** "12.000" or "1,25": thousands with dots, a decimal comma, trailing zeros of the fraction dropped. */
function decimalText(rounded: Rounded): string {
  const fraction = rounded.fraction.replace(/0+$/, '');
  const body = fraction ? `${groupThousands(rounded.whole)},${fraction}` : groupThousands(rounded.whole);
  return rounded.negative ? `${MINUS}${body}` : body;
}

const UNIT_LABELS: Record<KopiBaseUnit, string> = { GRAM: 'g', ML: 'ml', PCS: 'pcs' };

export function kopiUnitLabel(unit: string): string {
  return own(UNIT_LABELS, unit) ?? visibleText(unit);
}

/** `("12000.000", "ML")` -> `"12.000 ml"`; `("-120.000", "ML")` -> `"−120 ml"`. */
export function formatQuantity(quantity: string | null | undefined, unit: string): string {
  if (quantity === null || quantity === undefined) {
    return '—';
  }
  const rounded = roundHalfUp(quantity, 3);
  const text = rounded ? decimalText(rounded) : visibleText(quantity);
  return `${text} ${kopiUnitLabel(unit)}`;
}

/** A moving-average cost per base unit (6 places) at 2 places: `"26.086957"` -> `"Rp 26,09"`. */
export function formatUnitCost(cost: string | null | undefined): string {
  if (cost === null || cost === undefined) {
    return '—';
  }
  const rounded = roundHalfUp(cost, 2);
  if (!rounded) {
    return `Rp ${visibleText(cost)}`;
  }
  const text = decimalText({ ...rounded, negative: false });
  return rounded.negative ? `${MINUS}Rp ${text}` : `Rp ${text}`;
}

/** A stock value or HPP (4 places) in whole rupiah: `"521.7391"` -> `"Rp 522"`. */
export function formatValue(value: string | null | undefined): string {
  if (value === null || value === undefined) {
    return '—';
  }
  const rounded = roundHalfUp(value, 0);
  if (!rounded) {
    return `Rp ${visibleText(value)}`;
  }
  const text = groupThousands(rounded.whole);
  return rounded.negative ? `${MINUS}Rp ${text}` : `Rp ${text}`;
}

/** `"12.50"` -> `"12,5%"`. */
export function formatPercent(percent: string | number | null | undefined): string {
  if (percent === null || percent === undefined) {
    return '—';
  }
  const text = String(percent);
  const rounded = roundHalfUp(text, 2);
  return `${rounded ? decimalText(rounded) : visibleText(text)}%`;
}

const QUANTITY_INPUT = /^(0|[1-9][0-9]{0,10})(\.[0-9]{1,3})?$/;

/** What the API takes as a quantity: digits, an optional dot and at most three decimals, nothing negative. */
export function isKopiQuantity(text: string): boolean {
  return QUANTITY_INPUT.test(text);
}

// ------------------------------------------------------------------------------------------------ labels
export const ITEM_KIND_LABELS: Record<KopiItemKind, string> = {
  BAHAN: 'Bahan',
  BAHAN_OLAHAN: 'Bahan olahan',
  KEMASAN: 'Kemasan',
  PRODUK_JADI: 'Produk jadi',
};

export const BASE_UNIT_LABELS: Record<KopiBaseUnit, string> = {
  GRAM: 'Gram (g)',
  ML: 'Mililiter (ml)',
  PCS: 'Pcs',
};

export const PRODUCT_KIND_LABELS: Record<KopiProductKind, string> = {
  RACIK: 'Racik (dibuat per pesanan)',
  STOK: 'Stok (produksi batch)',
};

export const RECIPE_STATUS_LABELS: Record<KopiRecipeStatus, string> = {
  DRAFT: 'Draf',
  ACTIVE: 'Aktif',
  RETIRED: 'Pensiun',
};

export const RECIPE_STATUS_TONES: Record<KopiRecipeStatus, Tone> = {
  DRAFT: 'warning',
  ACTIVE: 'success',
  RETIRED: 'neutral',
};

export const RECIPE_PURPOSE_LABELS: Record<KopiRecipePurpose, string> = {
  PENJUALAN: 'Penjualan',
  PRODUKSI: 'Produksi',
};

export const GROUP_RULE_LABELS: Record<KopiGroupRule, string> = {
  PILIH_SATU: 'Pilih satu (wajib)',
  TAMBAHAN: 'Tambahan (opsional)',
};

export const RECORD_STATUS_LABELS: Record<KopiRecordStatus, string> = {
  ACTIVE: 'Aktif',
  ARCHIVED: 'Diarsipkan',
};

export const CHANNEL_KIND_LABELS: Record<KopiChannelKind, string> = {
  LANGSUNG: 'Langsung (kasir, WhatsApp)',
  MARKETPLACE: 'Marketplace',
};

export const PAYMENT_SOURCE_LABELS: Record<KopiPaymentSource, string> = {
  KAS_LACI: 'Kas laci',
  TRANSFER: 'Transfer',
  LAINNYA: 'Lainnya',
};

export const COUNT_STATUS_LABELS: Record<KopiCountStatus, string> = {
  PENDING: 'Menunggu persetujuan',
  APPROVED: 'Disetujui',
  REJECTED: 'Ditolak',
};

export const COUNT_STATUS_TONES: Record<KopiCountStatus, Tone> = {
  PENDING: 'warning',
  APPROVED: 'success',
  REJECTED: 'danger',
};

const MOVEMENT_LABELS: Record<string, string> = {
  PENERIMAAN: 'Penerimaan',
  PEMAKAIAN_PESANAN: 'Pemakaian pesanan',
  PENJUALAN_STOK: 'Penjualan stok',
  PRODUKSI_PAKAI: 'Produksi (dipakai)',
  PRODUKSI_HASIL: 'Produksi (hasil)',
  WASTE: 'Waste',
  PENYESUAIAN: 'Penyesuaian opname',
  PEMBALIKAN: 'Pembalikan',
};

/** A stock movement kind in Indonesian; an unknown kind is shown as text. */
export function movementLabel(kind: string): string {
  return own(MOVEMENT_LABELS, kind) ?? visibleText(kind);
}

/** Lookup with the raw value (as text) as fallback, so a new backend value never breaks a page. */
export function labelOf<K extends string>(labels: Readonly<Record<K, string>>, value: string): string {
  return own(labels as Record<string, string>, value) ?? visibleText(value);
}

// ------------------------------------------------------------------------------------------------ errors
const PROBLEM_PART = /^(group|option|item)=(.*)$/;

/**
 * One problem of a 409 `RECIPE_INVALID` (`details.problems`): a code, then `group=`, `option=` and `item=`
 * where they apply. Codes become Indonesian; the codes of groups, options and items are shown as text.
 */
export function recipeProblemText(problem: string): string {
  const [code = '', ...rest] = problem.split(' ');
  const where: Record<string, string> = {};
  for (const part of rest) {
    const match = PROBLEM_PART.exec(part);
    if (match?.[1] && match[2] !== undefined) {
      where[match[1]] = visibleText(match[2]);
    }
  }
  const { group, option, item } = where;
  const inOption = option && group ? ` (pilihan ${option}, grup ${group})` : '';
  switch (code) {
    case 'NO_LINES':
      return 'Resep belum punya baris bahan.';
    case 'ITEM_KIND_NOT_ALLOWED':
      return `Barang ${item ?? '?'} tidak boleh dipakai di resep${inOption}.`;
    case 'ITEM_INACTIVE':
      return `Barang ${item ?? '?'} sudah diarsipkan${inOption}.`;
    case 'OUTPUT_IN_LINES':
      return `Barang hasil ${item ?? '?'} tidak boleh menjadi bahannya sendiri.`;
    case 'DEFAULT_COUNT':
      return `Grup ${group ?? '?'} harus punya tepat satu pilihan bawaan.`;
    case 'DEFAULT_IN_TAMBAHAN':
      return `Grup tambahan ${group ?? '?'} tidak boleh punya pilihan bawaan.`;
    case 'MAX_SELECT_TOO_HIGH':
      return `Batas pilihan grup ${group ?? '?'} melebihi jumlah pilihannya.`;
    case 'NEGATIVE_DELTA_EXCEEDS_BASE':
      return `Pilihan ${option ?? '?'} (grup ${group ?? '?'}) mengurangi ${item ?? '?'} lebih dari jumlahnya di resep dasar.`;
    default:
      return visibleText(problem);
  }
}

/** The problems of a 409 `RECIPE_INVALID`, in Indonesian; empty for any other error. */
export function recipeProblems(error: unknown): string[] {
  if (error instanceof ApiError && error.code === 'RECIPE_INVALID') {
    return (error.details.problems ?? []).map(recipeProblemText);
  }
  return [];
}

const KOPI_ERRORS: Record<string, string> = {
  NOT_A_KOPI_UNIT: 'Data Kopi hanya ada di unit KOPI BUKA TUTUP.',
  CODE_TAKEN: 'Kode ini sudah dipakai di unit ini.',
  ITEM_IN_USE: 'Barang ini masih dipakai oleh resep aktif atau draf.',
  RECIPE_LOCKED: 'Versi resep yang sudah aktif atau pensiun tidak dapat diubah; buat versi baru.',
  RECIPE_NOT_ACTIVE: 'Resep ini tidak aktif lagi (ada versi baru atau masih draf). Muat ulang dan pilih resep aktif.',
  RECIPE_INVALID: 'Resep belum dapat diaktifkan. Perbaiki masalah di bawah ini.',
  OPTION_USAGE_NEGATIVE: 'Gabungan pilihan ini membuat pemakaian suatu bahan kurang dari nol.',
  PROMO_OVERLAP: 'Kanal ini sudah punya promo aktif pada sebagian tanggal tersebut.',
  ITEM_IN_PENDING_COUNT: 'Sebagian barang masih ada di stock opname yang menunggu persetujuan.',
  STOCK_COUNT_NOT_PENDING: 'Stock opname ini sudah diputuskan.',
  SELF_APPROVAL: 'Pengajuan Anda sendiri harus disetujui orang lain.',
  VERSION_CONFLICT: 'Data ini telah diubah orang lain. Muat ulang untuk melihat versi terbaru.',
  IDEMPOTENCY_KEY_REUSED:
    'Isian berubah setelah dikirim, dan kiriman sebelumnya mungkin sudah tersimpan. Periksa daftar di halaman ini sebelum mencatat lagi.',
  STEP_UP_REQUIRED: 'Masuk ulang dengan MFA terlebih dahulu (verifikasi terakhir lebih dari 15 menit lalu).',
  PERIOD_TOO_LONG: 'Rentang tanggal terlalu panjang.',
  FEE_NOT_ALLOWED: 'Kanal langsung tidak memakai potongan platform; isi 0.',
  UNKNOWN_OPTION_CODE: 'Tambahan harga menyebut pilihan yang tidak ada di resep aktif atau draf produk ini.',
  CODE_RESERVED: 'Awalan PJ_ dipakai untuk barang produk jadi.',
  OPTIONS_NOT_ALLOWED: 'Resep produksi tidak punya grup pilihan.',
};

/** Fixed Indonesian message for a Kopi refusal; never echoes server-provided text. */
export function describeKopiError(error: unknown): string {
  if (error instanceof ApiError) {
    const known = own(KOPI_ERRORS, error.code);
    if (known !== undefined) {
      return error.requestId ? `${known} (ID permintaan: ${error.requestId})` : known;
    }
  }
  return describeApiError(error);
}

const KOPI_FIELD_ERRORS: Record<string, string> = {
  duplicate: 'Barang ini sudah ada di daftar.',
  inactive: 'Barang ini sudah diarsipkan.',
  unknown: 'Barang tidak dikenal di unit ini.',
  invalid_code: 'Kode: huruf besar, angka dan garis bawah, diawali huruf.',
  reserved: 'Awalan PJ_ dipakai untuk barang produk jadi.',
  no_purchase_unit: 'Barang ini tidak punya satuan beli.',
  not_allowed: 'Tidak berlaku untuk resep atau barang ini.',
  invalid_choice: 'Pilihan tidak valid.',
  out_of_range: 'Nilai di luar rentang yang diizinkan.',
  produced_item: 'Barang produk jadi masuk lewat Produksi, bukan Pembelian.',
  no_opening_cost: 'Barang ini belum pernah diterima. Catat stok awalnya lewat Pembelian (sumber uang Lainnya), lalu hitung lagi.',
};

/** Kopi wording for a field error code, falling back to the shared texts. */
export function kopiFieldErrorText(code: string | undefined, fallback: (code: string | undefined) => string | undefined): string | undefined {
  if (code && own(KOPI_FIELD_ERRORS, code) !== undefined) {
    return KOPI_FIELD_ERRORS[code];
  }
  return fallback(code);
}
