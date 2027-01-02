import { ApiError, describeApiError } from './api';
import { fieldErrorText } from './fieldErrors';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { describeStudioError, own } from './studioFormat';
import type {
  AgeBucket,
  ClientMessageKind,
  ClientPaymentStatus,
  ClientStatus,
  DocumentScanStatus,
  InvoiceKind,
  InvoicePaymentStatus,
  InvoiceState,
  ItemKind,
  LineUnit,
  OverrideKind,
  PaymentMethod,
  PreviewStatus,
  ProjectLifecycle,
  ProjectStage,
  QuoteChannel,
  QuoteDisplayStatus,
  QuoteKind,
  ReceiptStatus,
  RefundStatus,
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
 * Whole rupiah as a person types it: plain digits, or groups of three after dots or spaces ("1.500.000",
 * "1 500 000"), with an optional "Rp" in front. Returns the digits, '' for an empty field, or null for anything
 * else ("1500000.00", "1,5", "1.50.000"): a dot is never read as a decimal point, so an amount is refused rather
 * than silently multiplied by a hundred.
 */
export function parseRupiahInput(value: string): string | null {
  const text = value.trim().replace(/^rp\.?\s*/i, '');
  if (text === '') {
    return /^rp/i.test(value.trim()) ? null : '';
  }
  if (!/^\d+$/.test(text) && !/^\d{1,3}(\.\d{3})+$/.test(text) && !/^\d{1,3}( \d{3})+$/.test(text)) {
    return null;
  }
  return text.replace(/[. ]/g, '').replace(/^0+(?=\d)/, '');
}

/** "= Rp 1.500.000" under an amount field, so a person sees how the amount was read before sending it. */
export function rupiahPreview(value: string): string | undefined {
  const digits = parseRupiahInput(value);
  return digits ? `= ${formatRupiah(digits)}` : undefined;
}

/**
 * `"1350000"` → `"Rp 1.350.000"`. A missing amount is a dash; a string that is not whole rupiah is shown as
 * visible text, never guessed at.
 */
export function formatRupiah(amount: string | null | undefined): string {
  if (amount === null || amount === undefined) {
    return '—';
  }
  // A report's net amount can be negative (refunds above the month's cash in).
  if (amount.startsWith('-') && WHOLE_RUPIAH.test(amount.slice(1))) {
    return `-${formatRupiah(amount.slice(1))}`;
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

/** A report month of the API (YYYY-MM) as `Des 2026`; anything else as visible text. */
export function formatMonth(value: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(value);
  const month = match ? own(MONTHS, match[2] ?? '') : undefined;
  return match && month !== undefined ? `${month} ${match[1]}` : visibleText(value);
}

/** The month `count` months before `month` (both YYYY-MM): a report's default range ends in this month. */
export function monthsBefore(month: string, count: number): string {
  const [year, number] = month.split('-').map(Number);
  const index = (year ?? 0) * 12 + ((number ?? 1) - 1) - count;
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, '0')}`;
}

/** How many months `to` is after `from`; below zero when it is before. */
export function monthsBetween(from: string, to: string): number {
  const index = (month: string) => {
    const [year, number] = month.split('-').map(Number);
    return (year ?? 0) * 12 + (number ?? 1);
  };
  return index(to) - index(from);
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

/** What a drafted message is for (`draft_client_message`). */
export const CLIENT_MESSAGE_KIND_LABELS: Record<ClientMessageKind, string> = {
  QUOTE_COVER: 'Pengantar penawaran',
  INVOICE_REMINDER: 'Pengingat invoice',
  PROJECT_UPDATE: 'Kabar proyek',
  PREVIEW_COVER: 'Pengantar preview',
  CLARIFICATION: 'Pertanyaan klarifikasi',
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
  QUOTE_NOT_APPROVED: 'Penawaran ini belum disetujui Owner (atau versi barunya belum disetujui); angkanya belum boleh dikirim ke klien.',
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
  PERSON_ERASED: 'Data klien ini sudah dihapus dan tidak bisa diubah lagi.',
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
  NO_CLIENT_LINK: 'Task ini belum ditautkan ke klien.',
  CLIENT_LINK_CHANGED: 'Tautan klien task ini berubah sejak agent membaca task. Jalankan agent lagi.',
  NOT_A_MESSAGE: 'Draf intake tidak memiliki placeholder untuk diisi.',
  INVOICE_VOIDED: 'Invoice ini sudah dibatalkan; pilih invoice lain.',
  // Invoices, payments, cancellation, refunds and reports (Tasks 11 to 14).
  QUOTE_NOT_ACCEPTED: 'Invoice hanya diterbitkan dari penawaran yang sudah diterima klien.',
  INVOICE_EXISTS: 'Penawaran ini sudah punya invoice jenis itu. Muat ulang halaman.',
  NOTHING_TO_INVOICE: 'Penawaran yang diterima tidak menagih apa pun untuk invoice ini (misalnya DP 100 % atau tanpa DP).',
  INVOICE_HAS_PAYMENTS: 'Invoice yang sudah punya pembayaran terverifikasi tidak bisa di-void.',
  INVOICE_NOT_ISSUED: 'Invoice ini sudah di-void atau ditutup.',
  INVOICE_NOT_OPEN: 'Invoice ini sudah di-void atau ditutup, jadi tidak menerima pembayaran.',
  OVERPAYMENT: 'Jumlah yang dilunasi (uang + PPh 23) melebihi sisa tagihan invoice.',
  PAYMENT_NOT_PENDING: 'Pembayaran ini sudah diverifikasi atau ditolak. Muat ulang halaman.',
  PAYMENT_NOT_VERIFIED: 'Hanya pembayaran terverifikasi yang bisa dibatalkan.',
  PAYMENT_NOT_OPEN: 'Pembayaran ini sudah ditolak atau dibatalkan.',
  PAYMENT_PENDING: 'Masih ada pembayaran yang menunggu verifikasi. Finance memverifikasi atau menolaknya dulu.',
  DUPLICATE_BANK_REFERENCE: 'Referensi mutasi ini sudah dipakai untuk pembayaran lain.',
  NO_WITHHOLDING: 'Pembayaran ini tidak dipotong PPh 23.',
  WITHHOLDING_REF_SET: 'Nomor bukti potong pembayaran ini sudah tercatat.',
  WITHHOLDING_PROOF_SET: 'File bukti potong pembayaran ini sudah tercatat; isi nomornya saja.',
  REFUND_EXCEEDS_PAID: 'Jumlah refund melebihi uang yang diterima.',
  REFUND_NOT_REQUESTED: 'Refund ini sudah diputuskan. Muat ulang halaman.',
  REFUND_NOT_APPROVED: 'Refund ini belum disetujui atau sudah selesai.',
  PROJECT_NOT_CANCELLED: 'Refund hanya untuk proyek yang dibatalkan.',
  IDEMPOTENCY_KEY_REUSED: 'Permintaan ini bentrok dengan permintaan sebelumnya. Muat ulang halaman lalu ulangi.',
  PAYLOAD_TOO_LARGE: 'File bukti paling besar 5 MB.',
  UNSUPPORTED_MEDIA_TYPE: 'File bukti harus JPEG, PNG, atau PDF.',
};

/** Facts the API sends with some refusals, added to the fixed message (never the server's own text). */
function clientErrorFacts(error: ApiError): string {
  if (error.code === 'REFUND_EXCEEDS_PAID') {
    const refundable = error.details.refundable?.[0];
    return refundable ? ` Paling banyak ${formatRupiah(refundable)}.` : '';
  }
  return '';
}

/**
 * Fixed Indonesian message for an error of the client module; never echoes server-provided text. `overrides`
 * lets a screen say what a shared code means there (SELF_APPROVAL of a payment is not that of a quote).
 */
export function describeClientError(error: unknown, overrides: Readonly<Record<string, string>> = {}): string {
  if (error instanceof ApiError) {
    const known = own(overrides, error.code) ?? own(CLIENT_ERRORS, error.code);
    if (known !== undefined) {
      const base = `${known}${clientErrorFacts(error)}`;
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
  rupiah_format: 'Tulis rupiah utuh tanpa desimal, misalnya 1500000 atau 1.500.000.',
  not_whole_number: 'Isi dengan bilangan bulat tanpa simbol (mis. 10, bukan 10% atau 12,5).',
  invalid_email: 'Format email tidak valid.',
  invalid_phone: 'Nomor telepon 6–30 karakter: angka, spasi, + ( ) -.',
  invalid_npwp: 'NPWP harus 15 atau 16 digit.',
  invalid_bank_account: 'Nomor rekening harus 6–20 digit angka.',
  invalid_for_kind: 'Tidak sesuai dengan jenis item (paket atau item tambahan).',
  no_package: 'Rate card perlu minimal satu paket.',
  duplicate: 'Kode item sudah dipakai di rate card ini.',
  empty: 'Wajib diisi.',
  nothing_paid: 'Isi uang diterima atau PPh 23 yang dipotong (lebih dari 0).',
  no_withholding: 'Hanya untuk pembayaran yang dipotong PPh 23.',
  in_future: 'Tanggal tidak boleh setelah hari ini.',
  before_approval: 'Tanggal tidak boleh sebelum refund disetujui.',
  not_positive: 'Jumlah harus lebih dari 0.',
  not_found: 'File bukti tidak ditemukan. Unggah ulang.',
  wrong_purpose: 'File ini diunggah untuk keperluan lain. Unggah ulang di kolom ini.',
  out_of_range: 'Di luar rentang yang diizinkan.',
  BEFORE_TODAY: 'Piutang dihitung per hari ini atau sesudahnya.',
  BEFORE_FROM: 'Bulan akhir tidak boleh sebelum bulan awal.',
  RANGE_TOO_LONG: 'Rentang paling lama 36 bulan.',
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

// ---------------------------------------------------------------------------------------------------------------
// Money (Task 15): statuses come from the API; these are only their names.

export const INVOICE_KIND_LABELS: Record<InvoiceKind, string> = {
  DP: 'DP',
  FINAL: 'Pelunasan',
  ADDITIONAL: 'Tambahan',
};

export const INVOICE_STATE_LABELS: Record<InvoiceState, string> = {
  ISSUED: 'Terbit',
  VOID: 'Void',
  CLOSED: 'Ditutup (proyek dibatalkan)',
};

export const INVOICE_PAYMENT_STATUS_LABELS: Record<InvoicePaymentStatus, string> = {
  UNPAID: 'Belum dibayar',
  PARTIALLY_PAID: 'Dibayar sebagian',
  PAID: 'Lunas',
};

export const INVOICE_PAYMENT_STATUS_TONES: Record<InvoicePaymentStatus, Tone> = {
  UNPAID: 'warning',
  PARTIALLY_PAID: 'info',
  PAID: 'success',
};

export const PAYMENT_STATUS_LABELS: Record<ClientPaymentStatus, string> = {
  PENDING_VERIFICATION: 'Menunggu verifikasi',
  VERIFIED: 'Terverifikasi',
  REJECTED: 'Ditolak',
  REVERSED: 'Dibatalkan',
};

export const PAYMENT_STATUS_TONES: Record<ClientPaymentStatus, Tone> = {
  PENDING_VERIFICATION: 'warning',
  VERIFIED: 'success',
  REJECTED: 'danger',
  REVERSED: 'neutral',
};

export const PAYMENT_METHOD_LABELS: Record<PaymentMethod, string> = {
  BANK_TRANSFER: 'Transfer bank',
  CASH: 'Tunai',
  LAINNYA: 'Lainnya',
};

export const RECEIPT_STATUS_LABELS: Record<ReceiptStatus, string> = {
  ISSUED: 'Terbit',
  VOID: 'Void',
};

export const SCAN_STATUS_LABELS: Record<DocumentScanStatus, string> = {
  SCANNING: 'Sedang dipindai',
  CLEAN: 'Bersih',
  INFECTED: 'Terinfeksi',
  REJECTED: 'Ditolak',
  PURGED: 'Filenya sudah dihapus',
};

export const SCAN_STATUS_TONES: Record<DocumentScanStatus, Tone> = {
  SCANNING: 'info',
  CLEAN: 'success',
  INFECTED: 'danger',
  REJECTED: 'danger',
  PURGED: 'neutral',
};

export const REFUND_STATUS_LABELS: Record<RefundStatus, string> = {
  REQUESTED: 'Menunggu persetujuan',
  APPROVED: 'Disetujui, belum ditransfer',
  COMPLETED: 'Selesai ditransfer',
  REJECTED: 'Ditolak',
  CANCELLED: 'Tidak jadi',
};

export const REFUND_STATUS_TONES: Record<RefundStatus, Tone> = {
  REQUESTED: 'warning',
  APPROVED: 'info',
  COMPLETED: 'success',
  REJECTED: 'danger',
  CANCELLED: 'neutral',
};

export const AGE_BUCKET_LABELS: Record<AgeBucket, string> = {
  NOT_DUE: 'Belum jatuh tempo',
  D1_30: '1–30 hari',
  D31_60: '31–60 hari',
  D61_90: '61–90 hari',
  D90_PLUS: '> 90 hari',
};

export const AGE_BUCKETS: readonly AgeBucket[] = ['NOT_DUE', 'D1_30', 'D31_60', 'D61_90', 'D90_PLUS'];
