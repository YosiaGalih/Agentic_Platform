import { ApiError, describeApiError } from './api';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { own } from './studioFormat';
import type {
  KopiBaseUnit,
  KopiCancelStock,
  KopiCashKind,
  KopiCashStatus,
  KopiChannelKind,
  KopiCountStatus,
  KopiDiscountKind,
  KopiGroupRule,
  KopiItemKind,
  KopiOrderLine,
  KopiOrderStatus,
  KopiPaymentMethod,
  KopiPaymentRecordStatus,
  KopiPaymentSource,
  KopiPaymentStatus,
  KopiProductKind,
  KopiRecipePurpose,
  KopiRecipeStatus,
  KopiRecordStatus,
  KopiRefundStatus,
  KopiReportStatus,
  KopiStockWarning,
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
  TRANSFER: 'Transfer atau QRIS',
  LAINNYA: 'Tanpa bayar (stok awal, pemberian)',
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
  PENERIMAAN_BATAL: 'Penerimaan dibatalkan',
};

// ------------------------------------------------------------------------------------------------ orders
export const ORDER_STATUS_LABELS: Record<KopiOrderStatus, string> = {
  DRAFT: 'Draf',
  MENUNGGU_DISKON: 'Menunggu diskon',
  DIKONFIRMASI: 'Dikonfirmasi',
  SELESAI: 'Selesai',
  DIBATALKAN: 'Dibatalkan',
};

export const ORDER_STATUS_TONES: Record<KopiOrderStatus, Tone> = {
  DRAFT: 'neutral',
  MENUNGGU_DISKON: 'warning',
  DIKONFIRMASI: 'info',
  SELESAI: 'success',
  DIBATALKAN: 'danger',
};

export const PAYMENT_STATUS_LABELS: Record<KopiPaymentStatus, string> = {
  BELUM_BAYAR: 'Belum lunas',
  LUNAS: 'Lunas',
  REFUND_SEBAGIAN: 'Refund sebagian',
  REFUND_PENUH: 'Refund penuh',
};

export const PAYMENT_STATUS_TONES: Record<KopiPaymentStatus, Tone> = {
  BELUM_BAYAR: 'warning',
  LUNAS: 'success',
  REFUND_SEBAGIAN: 'info',
  REFUND_PENUH: 'neutral',
};

export const PAYMENT_METHOD_LABELS: Record<KopiPaymentMethod, string> = {
  TUNAI: 'Tunai',
  QRIS: 'QRIS',
  TRANSFER: 'Transfer',
  MARKETPLACE: 'Marketplace',
};

/** Methods whose payment needs a reference (docs/phase-5/DESIGN.md section 5.4). */
export const REFERENCE_METHODS: ReadonlySet<KopiPaymentMethod> = new Set(['QRIS', 'TRANSFER']);

export const PAYMENT_RECORD_LABELS: Record<KopiPaymentRecordStatus, string> = { TERCATAT: 'Tercatat', DIBALIK: 'Dibalik' };

export const REFUND_STATUS_LABELS: Record<KopiRefundStatus, string> = {
  REQUESTED: 'Menunggu persetujuan',
  APPROVED: 'Disetujui, belum dibayar',
  REJECTED: 'Ditolak',
  COMPLETED: 'Selesai dibayar',
  CANCELLED: 'Dibatalkan',
};

export const REFUND_STATUS_TONES: Record<KopiRefundStatus, Tone> = {
  REQUESTED: 'warning',
  APPROVED: 'info',
  REJECTED: 'danger',
  COMPLETED: 'success',
  CANCELLED: 'neutral',
};

export const DISCOUNT_KIND_LABELS: Record<KopiDiscountKind, string> = { NONE: 'Tanpa diskon', PERSEN: 'Persen (%)', RUPIAH: 'Rupiah' };

export const CANCEL_STOCK_LABELS: Record<KopiCancelStock, string> = {
  BELUM_DIBUAT: 'Belum dibuat (stok kembali)',
  SUDAH_DIBUAT: 'Sudah dibuat (dicatat sebagai waste pesanan batal)',
};

// ------------------------------------------------------------------------------------------------ cash, close, reports
export const CASH_KIND_LABELS: Record<KopiCashKind, string> = {
  MODAL_AWAL: 'Modal awal',
  KAS_KELUAR: 'Kas keluar',
  SETORAN_OWNER: 'Setoran Owner',
  PENGAMBILAN_OWNER: 'Pengambilan Owner',
};

/** Entries only Finance and the Owner record or reverse (kopi.dayclose.manage). */
export const OWNER_CASH_KINDS: ReadonlySet<KopiCashKind> = new Set(['SETORAN_OWNER', 'PENGAMBILAN_OWNER']);

export const CASH_STATUS_LABELS: Record<KopiCashStatus, string> = { TERCATAT: 'Tercatat', DIBALIK: 'Dibalik' };

export const REPORT_STATUS_LABELS: Record<KopiReportStatus, string> = { provisional: 'Sementara', final: 'Final' };
export const REPORT_STATUS_TONES: Record<KopiReportStatus, Tone> = { provisional: 'warning', final: 'success' };

/** Shown next to every gross profit figure (DESIGN section 5.8). */
export const GROSS_PROFIT_NOTE = `Laba kotor = penjualan bersih ${MINUS} potongan platform ${MINUS} HPP; belum dikurangi biaya operasional dan overhead.`;

/**
 * A difference the API computed (counted − expected) with its sign and what it means; the page never subtracts.
 * `"-1000"` -> `"−Rp 1.000 (kurang)"`.
 */
export function differenceText(difference: string | null | undefined): string {
  if (difference === null || difference === undefined) {
    return '—';
  }
  const rounded = roundHalfUp(difference, 0);
  if (!rounded) {
    return formatValue(difference);
  }
  const amount = `Rp ${groupThousands(rounded.whole)}`;
  if (/^0*$/.test(rounded.whole)) {
    return `${amount} (cocok)`;
  }
  return rounded.negative ? `${MINUS}${amount} (kurang)` : `+${amount} (lebih)`;
}

/** "Stok Susu Oat akan negatif (−120 ml)": an item the order would take below zero. */
export function stockWarningText(warning: KopiStockWarning): string {
  return `Stok ${visibleText(warning.item_name)} akan negatif (${formatQuantity(warning.after, warning.base_unit)})`;
}

/** "2 × Kopi Susu (Besar, Susu oat)": names and codes are shown as text, the product code when it has no name. */
export function orderLineLabel(
  line: Pick<KopiOrderLine, 'quantity' | 'product_name' | 'product_code'> & {
    options: readonly Pick<KopiOrderLine['options'][number], 'option_name' | 'option_code'>[];
  },
): string {
  const name = visibleText(line.product_name ?? line.product_code ?? 'Produk');
  const options = line.options.map((option) => visibleText(option.option_name ?? option.option_code ?? '')).filter(Boolean);
  return `${line.quantity} \u00d7 ${name}${options.length > 0 ? ` (${options.join(', ')})` : ''}`;
}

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

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
/** Closing the current business day early stops sales until the cut-off (M3 review I-3), so DAY_CLOSED says both. */
const DAY_CLOSED_REST =
  'sudah ditutup. Koreksi untuk tanggal yang sudah lewat dicatat di hari usaha berjalan; bila yang ditutup hari usaha berjalan, pesanan, pembayaran dan kas baru bisa dicatat lagi saat hari usaha berikutnya dimulai.';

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
  DAY_IS_TURNING: 'Hari usaha sedang berganti. Ubah jam ini nanti setelah pukul 06.00 WIB.',
  PERSON_ERASED: 'Data pelanggan ini sudah dihapus dan tidak bisa diubah lagi.',
  VERSION_CONFLICT: 'Data ini telah diubah orang lain. Muat ulang untuk melihat versi terbaru.',
  IDEMPOTENCY_KEY_REUSED:
    'Isian berubah setelah dikirim, dan kiriman sebelumnya mungkin sudah tersimpan. Periksa daftar di halaman ini sebelum mencatat lagi.',
  STEP_UP_REQUIRED: 'Masuk ulang dengan MFA terlebih dahulu (verifikasi terakhir lebih dari 15 menit lalu).',
  PERIOD_TOO_LONG: 'Rentang tanggal terlalu panjang.',
  FEE_NOT_ALLOWED: 'Kanal langsung tidak memakai potongan platform; isi 0.',
  UNKNOWN_OPTION_CODE: 'Tambahan harga menyebut pilihan yang tidak ada di resep aktif atau draf produk ini.',
  CODE_RESERVED: 'Awalan PJ_ dipakai untuk barang produk jadi.',
  OPTIONS_NOT_ALLOWED: 'Resep produksi tidak punya grup pilihan.',
  // Milestone 2: orders, payments and refunds.
  ORDER_TOTAL_CHANGED: 'Harga berubah, periksa total baru bersama pelanggan lalu konfirmasi lagi.',
  DISCOUNT_ABOVE_POLICY: 'Diskon di atas batas kebijakan menunggu persetujuan Owner.',
  ORDER_DAY_PASSED: 'Hari usaha pesanan ini sudah lewat. Batalkan lalu buat pesanan baru.',
  ORDER_CHANGED: 'Pesanan berubah setelah Anda membukanya. Muat ulang lalu periksa diskon dan totalnya lagi.',
  STALE_ORDER: 'Pesanan ini diubah di layar lain. Muat ulang untuk melihat isinya sekarang.',
  ORDER_HAS_PAYMENTS: 'Pesanan ini sudah punya pembayaran. Balik pembayarannya dulu, atau ajukan refund.',
  ORDER_NOT_PAYABLE: 'Pembayaran hanya dicatat untuk pesanan yang sudah dikonfirmasi atau selesai.',
  UNPAID_ORDER: 'Pesanan belum lunas. Catat pembayarannya, atau tandai bayar nanti dengan pelanggan tercatat.',
  PAY_LATER_NEEDS_CUSTOMER: 'Bayar nanti memerlukan pelanggan tercatat.',
  PRODUCT_NOT_SELLABLE: 'Produk ini belum bisa dijual di kanal ini (belum ada resep aktif atau harga).',
  OPTION_PRICE_MISSING: 'Harga tambahan untuk pilihan ini belum diterbitkan. Minta Owner menerbitkannya.',
  OPTION_SELECTION_INVALID: 'Pilihan produk tidak lengkap atau sudah tidak berlaku. Pilih ulang produknya.',
  METHOD_NOT_FOR_CHANNEL: 'Metode Marketplace hanya untuk kanal marketplace, dan kanal marketplace dibayar lewat Marketplace.',
  OVERPAYMENT: 'Jumlah bayar melebihi sisa tagihan pesanan.',
  PAYMENT_NOT_REVERSIBLE: 'Pembayaran ini tidak bisa dibalik (sudah dibalik, atau uangnya masih menanggung refund).',
  REFUND_EXCEEDS_RECEIVED: 'Refund melebihi uang yang diterima dikurangi refund lain pesanan ini.',
  DISCOUNT_ALREADY_DECIDED: 'Diskon pesanan ini sudah diputuskan.',
  INVALID_ORDER_TRANSITION: 'Pesanan dalam status ini tidak bisa diproses begitu. Muat ulang untuk melihat statusnya.',
  INVALID_REFUND_TRANSITION: 'Refund dalam status ini tidak bisa diproses begitu. Muat ulang untuk melihat statusnya.',
  // Milestone 3: the cash drawer, the day close and marketplace payouts.
  CASH_NOT_REVERSIBLE: 'Entri ini tidak bisa dibalik di sini: sudah dibalik, atau dibuat oleh penerimaan barang. Batalkan penerimaannya di Pembelian.',
  RECEIPT_ALREADY_VOIDED: 'Penerimaan ini sudah dibatalkan. Muat ulang untuk melihatnya.',
  DAY_CLOSED: `Hari usaha ini ${DAY_CLOSED_REST}`,
  DAY_ALREADY_CLOSED: 'Hari usaha ini sudah ditutup orang lain. Muat ulang untuk melihat hasilnya.',
  DAY_NOT_STARTED: 'Hari usaha ini belum dimulai.',
  NOTE_REQUIRED: 'Ada selisih: tulis catatan penjelasannya sebelum menutup hari.',
  OPEN_ORDERS: 'Masih ada pesanan dikonfirmasi yang belum selesai atau dibatalkan di hari ini.',
  UNPAID_DIRECT_ORDERS: 'Ada pesanan kasir selesai yang belum lunas: catat pembayarannya atau tandai bayar nanti.',
  NOT_A_MARKETPLACE_CHANNEL: 'Pencairan hanya dicatat untuk kanal marketplace.',
  PAYOUT_PERIOD_OVERLAP: 'Kanal ini sudah punya pencairan untuk sebagian tanggal tersebut.',
  PAYOUT_PERIOD_INVALID: 'Periode pencairan 1 sampai 62 hari dan tidak boleh melewati hari usaha berjalan.',
  // Milestone 4: agent drafts.
  DRAFT_STALE:
    'Menu sudah berubah sejak draf ini ditulis (produk, pilihan, atau barangnya tidak aktif lagi). Jalankan agent lagi untuk task ini.',
};

/** Fixed Indonesian message for a Kopi refusal; never echoes server-provided text (a date only when it is one). */
export function describeKopiError(error: unknown): string {
  if (error instanceof ApiError) {
    const day = error.code === 'DAY_CLOSED' ? error.details.business_date?.[0] : undefined;
    const known = day !== undefined && ISO_DATE.test(day) ? `Hari usaha ${day} ${DAY_CLOSED_REST}` : own(KOPI_ERRORS, error.code);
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
  invalid_phone: 'Nomor telepon 6–30 karakter: angka, spasi, + ( ) -.',
  not_allowed: 'Tidak berlaku untuk resep atau barang ini.',
  invalid_choice: 'Pilihan tidak valid.',
  out_of_range: 'Nilai di luar rentang yang diizinkan.',
  produced_item: 'Barang produk jadi masuk lewat Produksi, bukan Pembelian.',
  no_opening_cost: 'Barang ini belum pernah diterima. Catat stok awalnya lewat Pembelian (sumber uang Tanpa bayar), lalu hitung lagi.',
  in_future: 'Tanggal tidak boleh setelah hari usaha berjalan.',
};

/** Kopi wording for a field error code, falling back to the shared texts. */
export function kopiFieldErrorText(code: string | undefined, fallback: (code: string | undefined) => string | undefined): string | undefined {
  if (code && own(KOPI_FIELD_ERRORS, code) !== undefined) {
    return KOPI_FIELD_ERRORS[code];
  }
  return fallback(code);
}
