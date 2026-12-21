import { ApiError, describeApiError } from './api';
import { fieldErrorText } from './fieldErrors';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { own } from './studioFormat';
import type {
  ClientStatus,
  ItemKind,
  LineUnit,
  QuoteChannel,
  QuoteDisplayStatus,
  QuoteKind,
  SettingsStatus,
} from './types';

/**
 * Indonesian labels, rupiah formatting and messages of Client Video Services (docs/phase-4/DESIGN.md). Amounts
 * arrive as strings of whole rupiah and are formatted as strings: the page never turns money into a number and
 * never computes a total, so what it shows is exactly what the backend priced.
 */

const WHOLE_RUPIAH = /^\d+$/;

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
 * `"1350000"` → `"Rp 1.350.000"`. A missing amount is a dash; a string that is not whole rupiah is shown as
 * visible text, never guessed at.
 */
export function formatRupiah(amount: string | null | undefined): string {
  if (amount === null || amount === undefined) {
    return '—';
  }
  if (!WHOLE_RUPIAH.test(amount)) {
    return `Rp ${visibleText(amount)}`;
  }
  const digits = amount.replace(/^0+(?=\d)/, '');
  return `Rp ${groupThousands(digits)}`;
}

/** Today's date (YYYY-MM-DD) in Asia/Jakarta, the calendar the API uses for validity and answer dates. */
export function jakartaToday(now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Jakarta',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now);
  const part = (type: string) => parts.find((entry) => entry.type === type)?.value ?? '';
  return `${part('year')}-${part('month')}-${part('day')}`;
}

const MONTHS: Record<string, string> = {
  '01': 'Jan',
  '02': 'Feb',
  '03': 'Mar',
  '04': 'Apr',
  '05': 'Mei',
  '06': 'Jun',
  '07': 'Jul',
  '08': 'Agu',
  '09': 'Sep',
  '10': 'Okt',
  '11': 'Nov',
  '12': 'Des',
};

/** A calendar date of the API (YYYY-MM-DD) as `21 Des 2026`; anything else as visible text. */
export function formatDate(value: string | null | undefined): string {
  if (!value) {
    return '—';
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  const month = match ? own(MONTHS, match[2] ?? '') : undefined;
  if (!match || month === undefined) {
    return visibleText(value);
  }
  return `${(match[3] ?? '').replace(/^0/, '')} ${month} ${match[1]}`;
}

export function quoteNumberText(number: string | null): string {
  return number === null ? 'Draf (belum bernomor)' : visibleText(number);
}

export const QUOTE_STATUS_LABELS: Record<QuoteDisplayStatus, string> = {
  DRAFT: 'Draf',
  PENDING_APPROVAL: 'Menunggu persetujuan',
  APPROVED: 'Disetujui',
  SENT: 'Terkirim',
  ACCEPTED: 'Diterima klien',
  DECLINED: 'Ditolak klien',
  REJECTED: 'Ditolak Owner',
  WITHDRAWN: 'Ditarik',
  EXPIRED: 'Kedaluwarsa',
};

export const QUOTE_STATUS_TONES: Record<QuoteDisplayStatus, Tone> = {
  DRAFT: 'neutral',
  PENDING_APPROVAL: 'warning',
  APPROVED: 'info',
  SENT: 'violet',
  ACCEPTED: 'success',
  DECLINED: 'danger',
  REJECTED: 'danger',
  WITHDRAWN: 'neutral',
  EXPIRED: 'danger',
};

export const QUOTE_KIND_LABELS: Record<QuoteKind, string> = {
  BASE: 'Penawaran dasar',
  ADDITIONAL: 'Penawaran tambahan',
};

export const CHANNEL_LABELS: Record<QuoteChannel, string> = {
  WHATSAPP: 'WhatsApp',
  EMAIL: 'Email',
  LAINNYA: 'Lainnya',
};

export const LINE_UNIT_LABELS: Record<LineUnit, string> = {
  PER_PACKAGE: 'per paket',
  PER_ITEM: 'per item',
  PER_REVISION: 'per revisi',
  PER_10_SECONDS: 'per 10 detik',
};

export const ITEM_KIND_LABELS: Record<ItemKind, string> = {
  PACKAGE: 'Paket',
  ADDON: 'Item tambahan',
};

export const SETTINGS_STATUS_LABELS: Record<SettingsStatus, string> = {
  DRAFT: 'Draf',
  ACTIVE: 'Aktif',
  RETIRED: 'Tidak berlaku',
};

export const SETTINGS_STATUS_TONES: Record<SettingsStatus, Tone> = {
  DRAFT: 'warning',
  ACTIVE: 'success',
  RETIRED: 'neutral',
};

export const CLIENT_STATUS_LABELS: Record<ClientStatus, string> = {
  ACTIVE: 'Aktif',
  ARCHIVED: 'Diarsipkan',
};

export const CLIENT_STATUS_TONES: Record<ClientStatus, Tone> = {
  ACTIVE: 'success',
  ARCHIVED: 'neutral',
};

const CLIENT_ERRORS: Record<string, string> = {
  QUOTE_CHANGED: 'Isi penawaran atau rekening yang akan tercetak berubah sejak Anda membukanya. Muat ulang lalu periksa kembali.',
  QUOTE_EXPIRED: 'Penawaran sudah melewati tanggal berlaku. Buat versi baru dengan tanggal berlaku yang baru.',
  DOCUMENT_PROFILE_CHANGED: 'Rekening atau profil dokumen sudah diganti setelah penawaran ini diajukan, jadi memuat ulang tidak membantu. Tolak penawaran ini, atau minta Sales membuat versi baru agar tercetak dengan rekening yang aktif.',
  INVALID_QUOTE_TRANSITION: 'Langkah ini tidak berlaku untuk status penawaran sekarang. Muat ulang halaman.',
  SELF_APPROVAL: 'Penawaran yang Anda ajukan sendiri disetujui oleh Owner.',
  DISCOUNT_ABOVE_POLICY: 'Diskon melebihi batas rate card aktif.',
  RATE_CARD_INACTIVE: 'Rate card versi ini sudah tidak aktif. Simpan draf lagi agar harga diambil dari rate card aktif.',
  DOCUMENT_PROFILE_MISSING: 'Belum ada profil dokumen aktif (nama usaha dan rekening). Owner mengaturnya di pengaturan klien.',
  PROJECT_NOT_OPEN: 'Proyek klien ini tidak lagi berjalan.',
  CLIENT_ARCHIVED: 'Klien ini sudah diarsipkan.',
  PROOF_NOT_CLEAN: 'File bukti tidak lolos pemindaian virus.',
  DOCUMENT_TOO_LONG: 'Isi penawaran terlalu panjang untuk PDF. Persingkat lingkup atau catatan, lalu ajukan versi baru.',
  TOO_MANY_VIDEOS: 'Proyek klien paling banyak 99 video.',
  NOT_A_CLIENT_UNIT: 'Unit bisnis ini bukan unit layanan video klien.',
  RATE_CARD_LOCKED: 'Versi ini sudah diaktifkan dan tidak bisa diubah. Buat versi baru.',
  VERSION_CONFLICT: 'Data telah diubah oleh orang lain. Muat ulang untuk melihat versi terbaru.',
};

/** Fixed Indonesian message for an error of the client module; never echoes server-provided text. */
export function describeClientError(error: unknown): string {
  if (error instanceof ApiError) {
    const base = own(CLIENT_ERRORS, error.code);
    if (base !== undefined) {
      return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
    }
  }
  return describeApiError(error);
}

const CLIENT_FIELD_ERRORS: Record<string, string> = {
  needs_project: 'Revisi tambahan hanya untuk penawaran tambahan pada proyek.',
  no_video: 'Penawaran dasar perlu minimal satu baris yang menghasilkan video.',
  too_many_videos: 'Satu penawaran paling banyak 20 video.',
  too_many_lines: 'Terlalu banyak baris.',
  in_the_past: 'Tanggal tidak boleh sebelum hari ini.',
  in_the_future: 'Tanggal tidak boleh setelah hari ini.',
  too_far: 'Tanggal terlalu jauh (paling lama satu tahun).',
  unknown: 'Kode item tidak ada di rate card aktif.',
  not_allowed: 'Tidak berlaku untuk baris atau penawaran ini.',
  bad_percent: 'Persentase tidak valid (DP kelipatan 5).',
  price_out_of_range: 'Harga di luar rentang yang diizinkan.',
  total_out_of_range: 'Total di luar rentang yang diizinkan.',
  zero_total: 'Total penawaran tidak boleh nol.',
  quantity_out_of_range: 'Kuantitas harus 1–100.',
  not_whole_number: 'Isi dengan bilangan bulat tanpa simbol (mis. 10, bukan 10% atau 12,5).',
  invalid_email: 'Format email tidak valid.',
  invalid_phone: 'Nomor telepon 6–30 karakter: angka, spasi, + ( ) -.',
  invalid_npwp: 'NPWP harus 15 atau 16 digit.',
  invalid_bank_account: 'Nomor rekening harus 6–20 digit angka.',
  invalid_for_kind: 'Tidak sesuai dengan jenis item (paket atau item tambahan).',
  no_package: 'Rate card perlu minimal satu paket.',
  duplicate: 'Kode item sudah dipakai di rate card ini.',
  empty: 'Wajib diisi.',
};

/** Indonesian text of a field error code; codes of the shared table keep their text. */
export function clientFieldErrorText(code: string | undefined): string | undefined {
  if (!code) {
    return undefined;
  }
  return own(CLIENT_FIELD_ERRORS, code) ?? fieldErrorText(code);
}
