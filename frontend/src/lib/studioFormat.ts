import { ApiError, describeApiError } from './api';
import type { Tone } from './format';
import { visibleText } from './safeText';
import type { DeliveryLinkState, ProjectStatus, RenderProfile, RenderStatus, ReviewDecisionKind } from './types';

/** `map[key]` for the map's own keys only: a code such as "constructor" is not a message. */
export function own(map: Record<string, string>, key: string): string | undefined {
  return Object.hasOwn(map, key) ? map[key] : undefined;
}

/**
 * Indonesian labels and messages for the Creative Studio. Lookups fall back to the raw value (shown as
 * text), so a new backend state or code never breaks a page.
 */

export const PROJECT_STATUS_LABELS: Record<ProjectStatus, string> = {
  DRAFT: 'Draf',
  BRIEF_APPROVED: 'Brief disetujui',
  PLANNED: 'Terencana',
  GENERATING: 'Dibuat AI',
  EDITING: 'Penyuntingan',
  QA: 'Pemeriksaan QA',
  REVIEW: 'Review',
  APPROVED: 'Disetujui',
  DELIVERED: 'Terkirim',
};

export const PROJECT_STATUS_TONES: Record<ProjectStatus, Tone> = {
  DRAFT: 'neutral',
  BRIEF_APPROVED: 'info',
  PLANNED: 'info',
  GENERATING: 'violet',
  EDITING: 'violet',
  QA: 'warning',
  REVIEW: 'warning',
  APPROVED: 'success',
  DELIVERED: 'success',
};

/** Statuses whose content (selection, briefs, storyboards, renders) is frozen until the project is reopened. */
export const FINALIZED_STATUSES: ReadonlySet<string> = new Set(['APPROVED', 'DELIVERED']);

/** Where a storyboard may be written (an approved brief, not finalized; the API checks again). */
export const PLANNABLE_STATUSES: ReadonlySet<string> = new Set(['BRIEF_APPROVED', 'PLANNED', 'EDITING', 'QA', 'REVIEW']);

/** Where a render may be requested from (the API checks again). */
export const RENDERABLE_STATUSES: ReadonlySet<string> = new Set(['PLANNED', 'EDITING', 'REVIEW']);

export const PROFILE_LABELS: Record<RenderProfile, string> = {
  landscape_1080p: 'Landscape 1920 × 1080',
  vertical_1080p: 'Vertikal 1080 × 1920',
  square_1080: 'Persegi 1080 × 1080',
};

/** The label of a render profile; an unknown value is shown as visible text. */
export function profileLabel(value: string): string {
  return own(PROFILE_LABELS, value) ?? visibleText(value);
}

export const BRIEF_STATUS_LABELS: Record<string, string> = {
  DRAFT: 'Draf',
  APPROVED: 'Disetujui',
};

export const RENDER_STATUS_LABELS: Record<RenderStatus, string> = {
  QUEUED: 'Antre',
  RENDERING: 'Dirender',
  QA: 'Diperiksa (QA)',
  SUCCEEDED: 'Berhasil',
  QA_FAILED: 'Gagal QA',
  FAILED: 'Gagal',
};

export const RENDER_STATUS_TONES: Record<RenderStatus, Tone> = {
  QUEUED: 'info',
  RENDERING: 'violet',
  QA: 'warning',
  SUCCEEDED: 'success',
  QA_FAILED: 'danger',
  FAILED: 'danger',
};

/** A moment of a video as m:ss,cc (Indonesian decimal comma), rounded down: 3.2 → "0:03,20". */
export function formatMoment(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '—';
  }
  // Binary fractions: 0.29 * 100 is 28.999…, which must still read as 0:00,29.
  const hundredths = Math.floor(seconds * 100 + 1e-6);
  const minutes = Math.floor(hundredths / 6000);
  const rest = hundredths % 6000;
  return `${minutes}:${String(Math.floor(rest / 100)).padStart(2, '0')},${String(rest % 100).padStart(2, '0')}`;
}

/** A player position as the API keeps a comment's moment: seconds, rounded down to the hundredth. */
export function momentOf(currentTime: number): number {
  return Math.floor(currentTime * 100 + 1e-6) / 100;
}

export const DECISION_LABELS: Record<ReviewDecisionKind, string> = {
  APPROVE: 'Disetujui',
  REQUEST_CHANGES: 'Minta perubahan',
};

export const DECISION_TONES: Record<ReviewDecisionKind, Tone> = {
  APPROVE: 'success',
  REQUEST_CHANGES: 'warning',
};

export const DELIVERY_STATE_LABELS: Record<DeliveryLinkState, string> = {
  ACTIVE: 'Aktif',
  EXPIRED: 'Kedaluwarsa',
  USED_UP: 'Kuota unduhan habis',
  LOCKED: 'Terkunci',
  REVOKED: 'Dicabut',
};

export const DELIVERY_STATE_TONES: Record<DeliveryLinkState, Tone> = {
  ACTIVE: 'success',
  EXPIRED: 'neutral',
  USED_UP: 'neutral',
  LOCKED: 'danger',
  REVOKED: 'warning',
};

/** Why an active link cannot be used yet: the checks the download page makes beyond the link itself. */
export const DELIVERY_BLOCK_LABELS: Record<string, string> = {
  VERSION_NOT_APPROVED: 'proyek tidak lagi menyetujui versi ini',
  FILE_NOT_READY: 'file versi ini tidak tersedia',
  RIGHTS_NOT_CONFIRMED: 'hak pakai salah satu input belum dikonfirmasi',
  PAYMENT_REQUIRED: 'proyek klien belum lunas',
  PROJECT_CANCELLED: 'proyek klien dibatalkan',
};

/** Why a link was revoked: by hand, because another version was approved, or its client project was cancelled. */
export const REVOKE_REASON_LABELS: Record<string, string> = {
  MANUAL: 'dicabut manual',
  SUPERSEDED: 'digantikan oleh versi yang baru disetujui',
  PROJECT_CANCELLED: 'proyek klien dibatalkan',
};

/** Where a delivery link may be made (the approved version; the API checks again). */
export const DELIVERABLE_STATUSES: ReadonlySet<string> = new Set(['APPROVED', 'DELIVERED']);

/** A render the media worker has not finished yet. */
export const ACTIVE_RENDER_STATUSES: ReadonlySet<string> = new Set(['QUEUED', 'RENDERING', 'QA']);

/** Why a render failed (`failure_code`, docs/runbooks/MEDIA_OPERATIONS.md §10). */
const RENDER_FAILURE_MESSAGES: Record<string, string> = {
  ASSET_UNAVAILABLE: 'Salah satu aset diarsip, ditolak, atau dikeluarkan dari proyek setelah render diminta.',
  STORYBOARD_INVALID: 'Storyboard tidak lagi memenuhi aturan. Perbarui storyboard lalu render ulang.',
  PROJECT_STATUS_CHANGED: 'Status proyek berubah selama render.',
  INPUT_NOT_FOUND: 'File asli salah satu aset tidak ditemukan di penyimpanan.',
  INPUT_INTEGRITY_FAILED: 'File asli salah satu aset berbeda dari yang diterima saat upload.',
  RENDER_OUTPUT_INFECTED: 'Pemindai antivirus menandai hasil render. Tim operasional sudah diberi tahu.',
  RENDER_OUTPUT_UNSCANNABLE: 'Hasil render tidak dapat dipindai antivirus.',
  RENDER_PLAN_INVALID: 'Rencana render ditolak oleh sandbox.',
  SANDBOX_RESULT_INVALID: 'Hasil dari sandbox tidak valid.',
  RENDER_UNAVAILABLE: 'Layanan render sedang tidak tersedia. Coba render lagi beberapa saat lagi.',
  RENDER_ERROR: 'Render gagal karena kesalahan sistem.',
  RENDER_FAILED: 'Proses render gagal.',
  RENDER_TIMEOUT: 'Render melewati batas waktu.',
  RENDER_OUTPUT_TOO_LARGE: 'Hasil render melebihi batas ukuran.',
  OUTPUT_INVALID: 'Hasil render tidak valid.',
  QA_FAILED: 'Hasil render tidak lulus pemeriksaan QA.',
};

export function renderFailureMessage(code: string | null | undefined): string {
  if (!code) {
    return 'Alasannya tidak tercatat.';
  }
  return own(RENDER_FAILURE_MESSAGES, code) ?? own(QA_MESSAGES, code) ?? `Kode: ${visibleText(code)}.`;
}

/** QA failures and warnings (DESIGN §8). */
const QA_MESSAGES: Record<string, string> = {
  QA_CONTAINER_INVALID: 'Struktur file MP4 tidak sesuai.',
  QA_NOT_FASTSTART: 'Indeks video tidak berada di awal file.',
  QA_VIDEO_INVALID: 'Track video bukan H.264 High yuv420p.',
  QA_RESOLUTION_MISMATCH: 'Resolusi tidak sama dengan profil.',
  QA_FRAME_RATE_MISMATCH: 'Frame rate bukan 30 fps.',
  QA_AUDIO_INVALID: 'Track audio bukan AAC 48 kHz stereo.',
  QA_DURATION_MISMATCH: 'Durasi berbeda lebih dari 0,1 detik dari rencana.',
  QA_TOO_MUCH_BLACK: 'Lebih dari separuh video berwarna hitam.',
  QA_TOO_MUCH_FROZEN:
    'Lebih dari separuh bagian yang seharusnya bergerak tampak diam. Shot yang memang diam juga terbaca begini; periksa videonya.',
  QA_LOUDNESS_OUT_OF_RANGE: 'Kenyaringan audio di luar −23…−9 LUFS (peringatan, bukan kegagalan).',
  QA_ANALYSIS_FAILED: 'Analisis QA gagal dijalankan.',
  QA_PROBE_FAILED: 'File hasil render tidak dapat dibaca oleh pemeriksa QA.',
  QA_TIMEOUT: 'Pemeriksaan QA melewati batas waktu.',
};

export function qaMessage(code: string): string {
  return own(QA_MESSAGES, code) ?? `Kode: ${visibleText(code)}.`;
}

/** Field error codes of a storyboard (`scenes.N.field`, `music`, ...), in the editor's words. */
const STORYBOARD_ERROR_TEXT: Record<string, string> = {
  asset_not_in_project: 'Aset ini tidak dipilih di proyek.',
  asset_archived: 'Aset ini sudah diarsip.',
  asset_not_ready: 'Aset ini belum siap atau versinya sudah diganti.',
  asset_bound_to_other_project: 'Materi klien ini milik proyek lain.',
  kind_mismatch: 'Jenis aset tidak cocok dengan adegan ini.',
  duration_required: 'Isi durasi tampil gambar.',
  duration_not_allowed: 'Durasi hanya untuk gambar; potong klip dengan awal dan akhir.',
  trim_not_allowed: 'Gambar tidak dapat dipotong; isi durasinya.',
  out_not_after_in: 'Akhir harus setelah awal.',
  beyond_asset_duration: 'Melebihi durasi klip.',
  scene_too_short: 'Adegan terlalu pendek.',
  crossfade_too_long: 'Crossfade harus lebih pendek dari kedua adegan yang disambungnya.',
  first_scene_crossfade: 'Adegan pertama harus dimulai dengan potongan (CUT).',
  total_too_long: 'Total durasi melebihi 180 detik.',
  inputs_too_large: 'Total ukuran file aset melebihi batas satu render.',
  fades_too_long: 'Fade in dan fade out lebih panjang dari video.',
  greater_than_equal: 'Nilai terlalu kecil.',
  less_than_equal: 'Nilai terlalu besar.',
  missing: 'Wajib diisi.',
  decimal_type: 'Isi dengan angka.',
  finite_number: 'Isi dengan angka.',
  too_many_lines: 'Teks maksimal 2 baris.',
  bidi_control_characters: 'Teks mengandung karakter pengubah arah yang tidak diizinkan.',
  control_characters: 'Teks mengandung karakter kontrol yang tidak diizinkan.',
  invisible_characters: 'Teks mengandung karakter tak terlihat yang tidak diizinkan.',
};

/** Length codes mean different things on the scene list and on overlay text. */
const LENGTH_TEXT: Record<string, { list: string; text: string }> = {
  too_long: { list: 'Terlalu banyak adegan (maksimal 30).', text: 'Teks maksimal 120 karakter.' },
  string_too_long: { list: 'Terlalu panjang.', text: 'Teks maksimal 120 karakter.' },
  too_short: { list: 'Tambahkan minimal satu adegan.', text: 'Teks tidak boleh kosong.' },
};

export function storyboardErrorText(code: string, field = ''): string {
  const length = Object.hasOwn(LENGTH_TEXT, code) ? LENGTH_TEXT[code] : undefined;
  if (length) {
    return field.endsWith('content') ? length.text : length.list;
  }
  return own(STORYBOARD_ERROR_TEXT, code) ?? 'Nilai tidak valid.';
}

/** Like `describeApiError`, in the studio's words for the codes its actions return. */
const STUDIO_ERRORS: Record<string, string> = {
  VERSION_CONFLICT: 'Proyek ini telah diubah oleh orang lain. Muat ulang halaman untuk melihat versi terbaru.',
  PROJECT_FINALIZED: 'Proyek sudah disetujui atau dikirim; isinya tidak dapat diubah sampai dibuka kembali.',
  BRIEF_NOT_LATEST: 'Hanya versi brief terbaru yang dapat disetujui. Muat ulang halaman.',
  BRIEF_NOT_APPROVED: 'Setujui brief lebih dulu sebelum menyusun storyboard.',
  STORYBOARD_INVALID: 'Storyboard tidak memenuhi aturan. Periksa isian yang ditandai.',
  STORYBOARD_UNREADABLE:
    'Storyboard ini tidak lagi memenuhi aturan storyboard saat ini, sehingga tidak dapat dirender. Simpan versi baru di tab Storyboard, lalu render versi itu.',
  RENDER_ALREADY_ACTIVE: 'Render proyek ini masih berjalan. Tunggu sampai selesai.',
  INVALID_PROJECT_TRANSITION: 'Tindakan ini tidak diizinkan pada status proyek saat ini.',
  PROJECT_ASSET_LIMIT: 'Proyek sudah memakai 50 aset, batas maksimalnya. Keluarkan aset yang tidak dipakai lebih dulu.',
  ASSET_ARCHIVED: 'Aset ini sudah diarsip.',
  ASSET_NOT_READY: 'Aset ini belum siap dipakai.',
  ASSET_BOUND_TO_OTHER_PROJECT: 'Materi klien ini milik proyek lain.',
  RENDER_OUTPUT_NOT_SELECTABLE: 'Hasil render tidak dapat dipilih sebagai aset proyek.',
  TASK_ALREADY_HAS_PROJECT: 'Task ini sudah memiliki proyek kreatif.',
  // Review (Task 14) and delivery (Task 15).
  PROJECT_NOT_IN_REVIEW: 'Proyek tidak lagi menunggu review. Muat ulang halaman untuk melihat statusnya.',
  VERSION_NOT_LATEST: 'Sudah ada versi yang lebih baru. Review versi terbaru.',
  VERSION_ALREADY_DECIDED: 'Versi ini sudah diputuskan. Muat ulang halaman.',
  PROJECT_NOT_FINALIZED: 'Hanya proyek yang sudah disetujui atau dikirim yang dapat dibuka kembali.',
  REVISION_LIMIT: 'Proyek ini sudah mencapai batas ronde revisi.',
  PROJECT_NOT_APPROVED: 'Link delivery hanya dapat dibuat saat proyek berstatus disetujui atau terkirim.',
  RIGHTS_NOT_CONFIRMED:
    'Hak pakai setiap input versi yang disetujui harus dikonfirmasi lebih dulu. Konfirmasi di Asset Library, lalu buat link lagi.',
  DELIVERY_LINK_LIMIT: 'Proyek ini sudah punya 10 link aktif. Cabut salah satu sebelum membuat yang baru.',
  // Client gates (Phase 4); the same words as `clientFormat.ts`.
  DP_NOT_PAID: 'DP belum terverifikasi, jadi produksi belum bisa dimulai. Tunggu verifikasi pembayaran DP, atau minta override Owner.',
  REVISION_ALLOWANCE_EXCEEDED:
    'Jatah revisi klien untuk video ini sudah habis. Tambah putaran lewat penawaran tambahan, atau minta override Owner.',
  PAYMENT_REQUIRED: 'Proyek klien belum lunas: file final menunggu semua invoice dibayar, atau override Owner.',
  CLIENT_PROJECT_REQUIRED:
    'File final proyek studio di unit Client Services hanya keluar lewat video klien: diunduh atau dikirim. Tautkan ke video proyek klien dulu.',
  PROJECT_NOT_OPEN: 'Proyek klien sudah ditutup atau dibatalkan.',
};

export function describeStudioError(error: unknown): string {
  if (error instanceof ApiError && Object.hasOwn(STUDIO_ERRORS, error.code)) {
    const base = STUDIO_ERRORS[error.code] as string;
    return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
  }
  return describeApiError(error);
}
