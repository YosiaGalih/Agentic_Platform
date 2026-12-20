import { ApiError, describeApiError, fieldErrorFor } from './api';
import { fieldErrorText } from './fieldErrors';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { describeStockError } from './stockFormat';
import { own } from './studioFormat';
import type { ImportStatus, ParseStatus, ReportGroup, RoyaltyDateFormat, RoyaltyField } from './types';

/**
 * Indonesian labels, money formatting and messages of royalties and reports (docs/phase-3/DESIGN.md sections
 * 5.8 and 5.9). Amounts arrive as decimal strings and are formatted as strings: the page never turns money
 * into a floating-point number, so what it shows is exactly what the backend summed.
 */

const DECIMAL = /^(-?)(\d+)(?:\.(\d+))?$/;

/** Groups the digits of a whole number by thousands with `.` (Indonesian style). */
function groupThousands(digits: string): string {
  const head = digits.length % 3;
  const groups = head > 0 ? [digits.slice(0, head)] : [];
  for (let index = head; index < digits.length; index += 3) {
    groups.push(digits.slice(index, index + 3));
  }
  return groups.join('.');
}

/**
 * `"1234.5000"` and `"USD"` → `"USD 1.234,50"`: thousands with `.`, decimals with `,`, at least two decimals
 * and any further non-zero ones kept. A missing amount is a dash; a string that is not a plain decimal is
 * shown as visible text, never guessed at.
 */
export function formatMoney(amount: string | null | undefined, currency: string | null | undefined): string {
  if (amount === null || amount === undefined) {
    return '—';
  }
  const prefix = currency ? `${visibleText(currency)} ` : '';
  const match = DECIMAL.exec(amount);
  if (!match) {
    return `${prefix}${visibleText(amount)}`;
  }
  const whole = (match[2] ?? '0').replace(/^0+(?=\d)/, '');
  const fraction = (match[3] ?? '').replace(/0+$/, '').padEnd(2, '0');
  const zero = /^0+$/.test(whole) && /^0+$/.test(fraction);
  const sign = match[1] === '-' && !zero ? '-' : '';
  return `${prefix}${sign}${groupThousands(whole)},${fraction}`;
}

export const IMPORT_STATUS_LABELS: Record<ImportStatus, string> = {
  PREVIEW: 'Pratinjau',
  PENDING_APPROVAL: 'Menunggu persetujuan',
  POSTED: 'Diposting',
  VOIDED: 'Di-void',
  DISCARDED: 'Dibuang',
};

export const IMPORT_STATUS_TONES: Record<ImportStatus, Tone> = {
  PREVIEW: 'info',
  PENDING_APPROVAL: 'warning',
  POSTED: 'success',
  VOIDED: 'danger',
  DISCARDED: 'neutral',
};

export const IMPORT_KIND_LABELS: Record<string, string> = {
  CSV: 'File CSV',
  MANUAL: 'Input manual',
};

export const PARSE_STATUS_LABELS: Record<ParseStatus, string> = {
  OK: 'OK',
  ERROR: 'Error',
  DUPLICATE: 'Duplikat',
  SKIPPED: 'Dilewati',
};

export const PARSE_STATUS_TONES: Record<ParseStatus, Tone> = {
  OK: 'success',
  ERROR: 'danger',
  DUPLICATE: 'warning',
  SKIPPED: 'neutral',
};

export const MATCH_STATUS_LABELS: Record<string, string> = {
  MATCHED: 'Cocok otomatis',
  MANUAL: 'Dicocokkan manual',
  UNMATCHED: 'Belum dicocokkan',
};

export const MATCH_STATUS_TONES: Record<string, Tone> = {
  MATCHED: 'success',
  MANUAL: 'violet',
  UNMATCHED: 'warning',
};

/** What each royalty field of a mapping means; the mapping editor asks for one report column per field. */
export const ROYALTY_FIELD_LABELS: Record<RoyaltyField, string> = {
  period_date: 'Tanggal penjualan',
  external_asset_id: 'ID aset di marketplace',
  filename: 'Nama file',
  gross_amount: 'Bruto',
  withholding_amount: 'Potongan (pajak)',
  net_amount: 'Neto',
  currency: 'Mata uang',
  units: 'Jumlah unit',
  transaction_ref: 'Referensi transaksi',
  license_type: 'Jenis lisensi',
  title: 'Judul',
};

export const DATE_FORMAT_LABELS: Record<RoyaltyDateFormat, string> = {
  'YYYY-MM-DD': 'YYYY-MM-DD (2026-12-31)',
  'MM/DD/YYYY': 'MM/DD/YYYY (12/31/2026)',
  'DD/MM/YYYY': 'DD/MM/YYYY (31/12/2026)',
  'YYYY-MM': 'YYYY-MM (2026-12, per bulan)',
};

export const DELIMITER_LABELS: Record<string, string> = {
  ',': 'Koma (,)',
  ';': 'Titik koma (;)',
  '\t': 'Tab',
};

export const REPORT_GROUP_LABELS: Record<ReportGroup, string> = {
  month: 'Per bulan',
  platform: 'Per marketplace',
  item: 'Per item',
  category: 'Per kategori',
};

/**
 * The warning for an import's OK lines whose clip, day and currency already have posted royalty with other
 * amounts (`overlapping_lines`): maybe two reports cover the same sales. Nothing is refused.
 */
export function overlapText(lines: number): string {
  return `${lines} baris OK punya klip, tanggal dan mata uang yang sama dengan royalti yang sudah diposting dari impor lain, tetapi angkanya berbeda.`;
}

/** Why the parser refused a line (`error_code`), also the field codes of a typed line. */
const LINE_ERRORS: Record<string, string> = {
  BAD_DATE: 'Tanggal tidak sesuai format pemetaan.',
  BAD_AMOUNT: 'Jumlah uang tidak terbaca.',
  SCALE_TOO_LARGE: 'Jumlah uang memuat lebih dari 4 angka desimal.',
  AMOUNT_OUT_OF_RANGE: 'Jumlah uang di luar batas ±1.000.000.',
  CURRENCY_NOT_ALLOWED: 'Mata uang tidak didukung (USD, EUR, GBP, IDR, AUD, CAD, JPY, SGD).',
  MISSING_ASSET_REF: 'ID aset dan nama file kosong.',
  MISSING_AMOUNT: 'Bruto dan neto kosong.',
  BAD_UNITS: 'Jumlah unit bukan bilangan bulat.',
  CELL_TOO_LONG: 'Ada sel yang terlalu panjang.',
  TEXT_REJECTED: 'Teks memuat karakter yang ditolak (tak terlihat, pengubah arah, atau awalan rumus).',
  EXTRA_CELLS:
    'Baris ini punya sel terisi di luar kolom header, sehingga kolomnya bergeser (mis. angka 1,234.50 tanpa tanda kutip).',
};

/** The text of a line's parser code; an unknown code is shown as visible text, none as nothing. */
export function lineErrorText(code: string | null | undefined): string {
  if (!code) {
    return '';
  }
  return own(LINE_ERRORS, code) ?? visibleText(code);
}

/** Why a report file was refused (400 field `file`). */
const FILE_ERRORS: Record<string, string> = {
  ENCODING: 'File bukan teks UTF-8. Di Excel, simpan ulang lewat Save As → "CSV UTF-8 (Comma delimited)".',
  TOO_LARGE: 'File lebih dari 1.000.000 byte.',
  TOO_MANY_ROWS: 'File lebih dari 20.000 baris.',
  TOO_MANY_COLUMNS: 'File lebih dari 60 kolom.',
  NO_HEADER: 'File tidak punya baris header.',
  MALFORMED_CSV: 'Format CSV rusak: tanda kutip tidak tertutup, atau pemisah kolomnya lain.',
  CELL_TOO_LONG: 'Ada sel lebih dari 2.000 karakter.',
};

const FIELD_ERRORS: Record<string, string> = {
  ...LINE_ERRORS,
  MISSING_ASSET_REF: 'Isi ID aset atau nama file.',
  MISSING_AMOUNT: 'Isi bruto atau neto.',
  MAPPING_REQUIRED_FIELD:
    'Petakan tanggal, ID aset atau nama file, bruto atau neto, dan mata uang (atau pilih mata uang tetap).',
  MAPPING_COLUMN_MISSING: 'Kolom ini tidak ada di header file.',
  MAPPING_COLUMN_AMBIGUOUS: 'Nama kolom ini muncul lebih dari sekali di header file.',
  EMPTY: 'Wajib diisi.',
  BEFORE_FROM: 'Bulan akhir tidak boleh sebelum bulan awal.',
  RANGE_TOO_LONG: 'Rentang laporan paling lama 36 bulan.',
  TOO_LONG: 'Terlalu panjang.',
  FORMULA_PREFIX: 'Tidak boleh diawali = + - @ atau tab.',
  INVISIBLE_CHARACTER: 'Mengandung karakter tak terlihat atau pengubah arah teks.',
};

/** Indonesian text of a mapping or typed-line field code; other codes go to the shared field messages. */
export function royaltyFieldErrorText(code: string | undefined): string | undefined {
  if (!code) {
    return undefined;
  }
  return own(FIELD_ERRORS, code) ?? fieldErrorText(code);
}

const ROYALTY_ERRORS: Record<string, string> = {
  PLATFORM_MISMATCH: 'Pemetaan atau pengajuan itu milik marketplace lain.',
  DUPLICATE_FILE: 'File yang sama sudah diimpor untuk marketplace ini (masih pratinjau atau sudah diposting).',
  MAPPING_MISMATCH: 'Kolom yang dipetakan tidak cocok dengan header file ini.',
  IMPORT_HAS_ERRORS: 'Masih ada baris error. Perbaiki file lalu impor ulang.',
  NOTHING_TO_POST: 'Tidak ada baris OK untuk diposting.',
  DUPLICATES_CHANGED:
    'Sejak posting diajukan, impor lain untuk marketplace ini diposting atau di-void, sehingga daftar duplikatnya berubah. Impor ini masih menunggu persetujuan: tolak posting ini ke pratinjau; duplikat dihitung ulang saat importir mengajukan posting lagi.',
  SELF_APPROVAL: 'Anda tidak dapat menyetujui posting impor yang Anda unggah atau ajukan sendiri.',
  PAYLOAD_CHANGED: 'Isi impor berbeda dari yang Anda tinjau. Muat ulang lalu tinjau lagi.',
  INVALID_IMPORT_TRANSITION: 'Status impor sudah berubah. Muat ulang untuk melihat status terbaru.',
  LINE_NOT_MATCHABLE: 'Hanya baris OK dari impor yang sudah diposting yang dapat dicocokkan.',
  SUBMISSION_NOT_ACCEPTED: 'Hanya pengajuan yang diterima marketplace (atau sudah diturunkan) yang dapat dicocokkan.',
  TOO_MANY_VERSIONS: 'Pemetaan dengan nama ini sudah mencapai batas versi; simpan dengan nama baru.',
  UNSUPPORTED_MEDIA_TYPE: 'Laporan harus dikirim sebagai file CSV.',
};

/**
 * Fixed Indonesian message for a royalty or report error: royalty codes first (a self-approval here is an
 * import, not a submission), then the file problem of a refused upload, then the stock and shared messages.
 */
export function describeRoyaltyError(error: unknown): string {
  if (error instanceof ApiError) {
    const fileCode = fieldErrorFor(error, 'file');
    const base = own(ROYALTY_ERRORS, error.code) ?? (fileCode ? own(FILE_ERRORS, fileCode) : undefined);
    if (base !== undefined) {
      return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
    }
    return describeStockError(error);
  }
  return describeApiError(error);
}

function monthText(year: number, monthIndex: number): string {
  return `${String(year).padStart(4, '0')}-${String(monthIndex + 1).padStart(2, '0')}`;
}

/** The report's first range: the twelve months ending with the current one (UTC). */
export function defaultReportRange(now: Date): { from: string; to: string } {
  const year = now.getUTCFullYear();
  const month = now.getUTCMonth();
  const start = new Date(Date.UTC(year, month - 11, 1));
  return { from: monthText(start.getUTCFullYear(), start.getUTCMonth()), to: monthText(year, month) };
}
