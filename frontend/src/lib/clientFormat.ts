import { ApiError, describeApiError } from './api';
import { fieldErrorText } from './fieldErrors';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { describeStudioError, own } from './studioFormat';
import type {
  ClientStatus,
  ItemKind,
  LineUnit,
  OverrideKind,
  PreviewStatus,
  ProjectLifecycle,
  ProjectStage,
  QuoteChannel,
  QuoteDisplayStatus,
  QuoteKind,
  RevisionUsage,
  SettingsStatus,
  VideoStage,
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

/** The client gates, shared with the studio (`studioFormat.ts` keeps its own copy of the same words). */
const GATE_MESSAGES = {
  DP_NOT_PAID: 'DP belum terverifikasi, jadi produksi belum bisa dimulai. Tunggu verifikasi pembayaran DP, atau minta override Owner.',
  PAYMENT_REQUIRED: 'Proyek klien belum lunas: file final menunggu semua invoice dibayar, atau override Owner.',
  REVISION_ALLOWANCE_EXCEEDED:
    'Jatah revisi klien untuk video ini sudah habis. Tambah putaran lewat penawaran tambahan, atau minta override Owner.',
} as const;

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
  // Projects, gates and previews (Tasks 7 to 9).
  DP_NOT_PAID: GATE_MESSAGES.DP_NOT_PAID,
  PAYMENT_REQUIRED: GATE_MESSAGES.PAYMENT_REQUIRED,
  REVISION_ALLOWANCE_EXCEEDED: GATE_MESSAGES.REVISION_ALLOWANCE_EXCEEDED,
  ALREADY_LINKED: 'Video ini atau proyek studio itu sudah tertaut. Muat ulang halaman.',
  CLIENT_PROJECT_REQUIRED: 'File final proyek studio di unit Client Services hanya keluar lewat video klien: diunduh atau dikirim. Tautkan ke video proyek klien dulu.',
  PREVIEW_EXISTS: 'Preview versi ini sudah ada atau sedang dibuat.',
  PREVIEW_NOT_READY: 'Preview ini belum siap atau gagal dibuat, jadi belum bisa diunduh.',
  PROJECT_NOT_FINISHED: 'Proyek baru bisa ditutup setelah semua video disetujui dan semua invoice lunas.',
  TOO_MANY_MILESTONES: 'Satu proyek klien paling banyak 50 milestone.',
  TASK_ALREADY_LINKED: 'Task ini sudah tertaut ke proyek klien lain.',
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

// ---------------------------------------------------------------------------------------------------------------
// Client projects (Task 10): stages come from the API; these are only their names.

export const PROJECT_STAGE_LABELS: Record<ProjectStage, string> = {
  MENUNGGU_DP: 'Menunggu DP',
  SIAP_PRODUKSI: 'Siap produksi',
  PRODUKSI: 'Produksi',
  REVIEW: 'Review',
  DISETUJUI: 'Disetujui',
  MENUNGGU_PELUNASAN: 'Menunggu pelunasan',
  SIAP_KIRIM: 'Siap kirim',
  TERKIRIM: 'Terkirim',
  SELESAI: 'Selesai',
  DIBATALKAN: 'Dibatalkan',
};

/** The board's columns, in the order a project moves through them; cancelled projects last. */
export const PROJECT_STAGE_ORDER: readonly ProjectStage[] = [
  'MENUNGGU_DP',
  'SIAP_PRODUKSI',
  'PRODUKSI',
  'REVIEW',
  'DISETUJUI',
  'MENUNGGU_PELUNASAN',
  'SIAP_KIRIM',
  'TERKIRIM',
  'SELESAI',
  'DIBATALKAN',
];

export const PROJECT_STAGE_TONES: Record<ProjectStage, Tone> = {
  MENUNGGU_DP: 'warning',
  SIAP_PRODUKSI: 'info',
  PRODUKSI: 'info',
  REVIEW: 'violet',
  DISETUJUI: 'success',
  MENUNGGU_PELUNASAN: 'warning',
  SIAP_KIRIM: 'success',
  TERKIRIM: 'success',
  SELESAI: 'neutral',
  DIBATALKAN: 'danger',
};

export const VIDEO_STAGE_LABELS: Record<VideoStage, string> = {
  MENUNGGU_DP: 'Menunggu DP',
  SIAP_PRODUKSI: 'Siap produksi',
  PRODUKSI: 'Produksi',
  REVIEW: 'Review',
  DISETUJUI: 'Disetujui',
  TERKIRIM: 'Terkirim',
};

export const VIDEO_STAGE_TONES: Record<VideoStage, Tone> = {
  MENUNGGU_DP: 'warning',
  SIAP_PRODUKSI: 'info',
  PRODUKSI: 'info',
  REVIEW: 'violet',
  DISETUJUI: 'success',
  TERKIRIM: 'success',
};

export const PROJECT_LIFECYCLE_LABELS: Record<ProjectLifecycle, string> = {
  OPEN: 'Berjalan',
  COMPLETED: 'Selesai',
  CANCELLED: 'Dibatalkan',
};

export const OVERRIDE_KIND_LABELS: Record<OverrideKind, string> = {
  START_PRODUCTION_BEFORE_DP: 'Mulai produksi sebelum DP',
  REVISION_BEYOND_ALLOWANCE: 'Revisi di luar jatah',
  DELIVER_BEFORE_PAYMENT: 'Kirim file final sebelum lunas',
};

export const PREVIEW_STATUS_LABELS: Record<PreviewStatus, string> = {
  QUEUED: 'Sedang dibuat',
  READY: 'Siap',
  FAILED: 'Gagal',
};

export const PREVIEW_STATUS_TONES: Record<PreviewStatus, Tone> = {
  QUEUED: 'info',
  READY: 'success',
  FAILED: 'danger',
};

/** `"1 dari 2 revisi klien terpakai · 3 revisi internal"`, from the API's counts only. */
export function revisionsText(usage: RevisionUsage): string {
  // Rounds beyond the allowance were let through by an Owner override; they are named, never "3 dari 2".
  const client =
    usage.used > usage.allowance
      ? `${usage.used} revisi klien terpakai: ${usage.allowance} dari jatah, ${usage.used - usage.allowance} di luar jatah`
      : `${usage.used} dari ${usage.allowance} revisi klien terpakai`;
  return usage.internal > 0 ? `${client} · ${usage.internal} revisi internal` : client;
}

/**
 * The studio's message for a refused change request or reopening: for `REVISION_ALLOWANCE_EXCEEDED`, the numbers
 * the studio read from `GET /creative-projects/{id}/client-link` (never those of the server message); without them
 * (the reader cannot see the client video), the same words without numbers. Any other error as the studio says it.
 */
export function describeRevisionError(error: unknown, usage: RevisionUsage | null): string {
  if (error instanceof ApiError && error.code === 'REVISION_ALLOWANCE_EXCEEDED' && usage !== null) {
    const base =
      `Klien sudah memakai ${usage.used} dari ${usage.allowance} putaran revisi video ini. ` +
      'Tambah putaran lewat penawaran tambahan, atau minta override Owner untuk satu putaran.';
    return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
  }
  return describeStudioError(error);
}

const PREVIEW_FAILURES: Record<string, string> = {
  PREVIEW_SOURCE_MISSING: 'File versi tidak ditemukan di penyimpanan.',
  PREVIEW_SOURCE_INVALID: 'File versi tidak bisa dibaca sebagai video.',
  PREVIEW_SOURCE_INTEGRITY_FAILED: 'File versi tidak cocok dengan checksum yang tercatat.',
  PREVIEW_SOURCE_MISMATCH: 'Ukuran atau rasio file versi tidak sesuai profil render.',
  PREVIEW_SIZE_MISMATCH: 'Ukuran gambar preview tidak sesuai.',
  PREVIEW_DURATION_MISMATCH: 'Durasi preview tidak sama dengan versinya.',
  PREVIEW_OUTPUT_TOO_LARGE: 'File preview melebihi batas ukuran.',
  PREVIEW_OUTPUT_INFECTED: 'File preview tidak lolos pemindaian virus.',
  PREVIEW_OUTPUT_UNSCANNABLE: 'File preview tidak dapat dipindai.',
  PREVIEW_UNAVAILABLE: 'Layanan pembuat preview sedang tidak tersedia.',
};

/** Why a preview FAILED, in Indonesian; an unknown code gets the general words (never the code itself). */
export function previewFailureText(code: string | null | undefined): string {
  const reason = code ? own(PREVIEW_FAILURES, code) : undefined;
  return reason ? `${reason} Coba buat ulang.` : 'Preview gagal dibuat. Coba buat ulang.';
}
