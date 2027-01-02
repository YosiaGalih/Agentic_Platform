import { ApiError } from './api';
import { label, tone } from './assetFormat';
import { fieldErrorText } from './fieldErrors';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { describeStockError, stockFieldErrorText } from './stockFormat';
import { own } from './studioFormat';
import type { StockVideoEstimate, StockVideoNote, StockVideoVersion, VideoFormat, VideoPurpose } from './types';

/**
 * Indonesian labels and messages of automatic video (docs/phase-7/DESIGN.md section 12). Lookups fall back to
 * the raw value, shown as text, so a new backend state or code never breaks a page.
 */

export const PURPOSE_LABELS: Record<VideoPurpose, string> = {
  SOCIAL: 'Media sosial',
  STOCK: 'Stock (dijual di marketplace)',
};

export const FORMAT_LABELS: Record<VideoFormat, string> = {
  vertical: 'Tegak 9:16',
  landscape: 'Mendatar 16:9',
  square: 'Kotak 1:1',
};

/** Marketplaces sell no square clips; the first one is what the form starts with. */
export const FORMATS_BY_PURPOSE: Record<VideoPurpose, readonly VideoFormat[]> = {
  SOCIAL: ['vertical', 'landscape', 'square'],
  STOCK: ['landscape', 'vertical'],
};

export const DURATIONS = [5, 10, 15, 20, 30, 45, 60] as const;

export const VERSION_STATUS_LABELS: Record<string, string> = {
  QUEUED: 'Menunggu giliran',
  PLANNING: 'Menyusun rencana',
  DESIGNING: 'Menggambar tokoh & benda',
  WRITING: 'Menggambar adegan',
  STILLS: 'Mengambil cuplikan',
  REVIEWING: 'Diperiksa AI',
  DRAWING: 'Membuat video',
  READY: 'Siap ditonton',
  FAILED: 'Berhenti',
  CANCELLED: 'Dibatalkan',
};

/** The state of one version; the file of a finished one may be gone. */
export function versionState(version: { status: string; file_removed: boolean }): { text: string; tone: Tone } {
  return version.status === 'READY' && version.file_removed
    ? { text: 'File sudah dihapus', tone: 'neutral' }
    : { text: label(VERSION_STATUS_LABELS, version.status), tone: tone(VERSION_STATUS_TONES, version.status) };
}

/** What a list says of a video: of a final one that it is final, else where its newest version is. */
export function videoState(video: { status: string; latest: { status: string } }): { text: string; tone: Tone } {
  if (video.status === 'FINAL') {
    return { text: 'Final', tone: 'success' };
  }
  if (video.status === 'FINALIZING') {
    return { text: 'Menyiapkan file final', tone: 'info' };
  }
  const { status } = video.latest;
  return { text: label(VERSION_STATUS_LABELS, status), tone: tone(VERSION_STATUS_TONES, status) };
}

export const VERSION_STATUS_TONES: Record<string, Tone> = {
  QUEUED: 'info',
  PLANNING: 'info',
  DESIGNING: 'info',
  WRITING: 'info',
  STILLS: 'info',
  REVIEWING: 'info',
  DRAWING: 'info',
  READY: 'success',
  FAILED: 'danger',
  CANCELLED: 'neutral',
};

export const SCENE_STATE_LABELS: Record<string, string> = {
  WAITING: 'menunggu',
  WRITING: 'sedang digambar',
  WRITTEN: 'selesai',
};

export const SCENE_ACTION_LABELS: Record<string, string> = {
  TETAP: 'tetap',
  UBAH: 'diubah',
  TAMBAH: 'baru',
};

/** What is happening now, in one line. */
export function progressText(version: StockVideoVersion): string {
  const done = version.scenes.filter((scene) => scene.state === 'WRITTEN').length;
  switch (version.status) {
    case 'QUEUED':
      return 'Menunggu giliran di worker AI…';
    case 'PLANNING':
      return version.base_number === null ? 'AI membagi naskah menjadi adegan…' : 'AI membaca perbaikan yang Anda minta…';
    case 'DESIGNING':
      return 'AI menggambar tokoh dan benda yang dipakai bersama…';
    case 'WRITING':
      return `Menggambar adegan: ${done} dari ${version.scenes.length} selesai`;
    case 'STILLS':
      return 'Mengambil cuplikan tiap adegan dan memeriksa tulisannya…';
    case 'REVIEWING':
      return 'AI melihat cuplikannya sekali lagi…';
    case 'DRAWING':
      return 'Membuat videonya, gambar demi gambar. Langkah ini gratis…';
    default:
      return `${own(VERSION_STATUS_LABELS, version.status) ?? visibleText(version.status)}…`;
  }
}

/** The AI names a video in its plan, so a video that is still being planned has no title yet. */
export function titleText(video: { title: string | null; status: string }): string {
  if (video.title !== null) {
    return visibleText(video.title);
  }
  return video.status === 'WORKING' ? 'Judul menyusul' : 'Tanpa judul';
}

/** Whole minutes between two moments, as text. */
export function elapsedText(from: string, to: number): string {
  const minutes = Math.floor((to - new Date(from).getTime()) / 60_000);
  return minutes < 1 ? 'kurang dari satu menit' : `${minutes} menit`;
}

/** What a check found, as a sentence that can be sent as the next request. */
const NOTE_REQUESTS: Record<string, string> = {
  TEXT_LOW_CONTRAST: 'Tulisan kurang kontras dengan gambar di belakangnya; buat lebih mudah dibaca.',
  TEXT_OUTSIDE_SAFE_AREA: 'Tulisan terlalu dekat ke tepi atau terpotong; geser ke tengah.',
  SCENE_EMPTY: 'Adegan ini hanya berisi latar; tambahkan isinya sesuai uraian.',
  SCENE_STATIC: 'Adegan ini diam saja; beri gerakan.',
  SCENE_TOO_HEAVY: 'Gambar adegan ini terlalu rumit; buat lebih sederhana.',
};

export function noteText(note: Pick<StockVideoNote, 'note' | 'code'>): string {
  return (note.code === null ? undefined : own(NOTE_REQUESTS, note.code)) ?? note.note;
}

const VIDEO_ERRORS: Record<string, string> = {
  AGENTS_PAUSED: 'AI sedang dijeda oleh Owner atau Administrator. Video baru bisa dimulai setelah AI dinyalakan lagi.',
  VERSION_IN_PROGRESS: 'Masih ada versi yang sedang dibuat. Tunggu selesai, atau batalkan dulu.',
  VERSION_NOT_READY: 'Versi ini belum punya video.',
  VERSION_NOT_FAILED: 'Versi ini tidak sedang berhenti; muat ulang untuk melihat keadaannya.',
  VERSION_FINISHED: 'Versi ini sudah tidak dibuat lagi; muat ulang untuk melihat keadaannya.',
  ENGINE_CHANGED: 'Mesin AI sudah diganti sejak video ini dibuat. Buat video baru dengan naskah yang sama.',
  IDEMPOTENCY_KEY_REUSED: 'Permintaan ini sudah pernah dikirim dengan isi lain. Muat ulang halaman lalu coba lagi.',
  FINAL_IN_PROGRESS: 'File finalnya sedang disiapkan. Tunggu selesai dulu.',
  VIDEO_IS_FINAL: 'Video ini sudah final. Buka lagi dulu kalau masih mau diubah.',
  VIDEO_NOT_FINAL: 'Video ini tidak sedang final; muat ulang untuk melihat keadaannya.',
  VERSION_FILE_REMOVED: 'File versi ini sudah dihapus untuk menghemat tempat. Gambar ulang dulu; gratis.',
  VERSION_HAS_FILE: 'Versi ini masih punya videonya, jadi tidak perlu digambar ulang.',
  MUSIC_UNAVAILABLE: 'Musik itu tidak bisa dipakai lagi. Pilih yang lain.',
  MUSIC_RIGHTS_MISSING: 'Hak pakai musik itu belum dikonfirmasi. Konfirmasi dulu di Aset, atau pilih yang lain.',
  RATE_LIMITED: 'Terlalu banyak video dimulai dalam satu jam. Coba lagi nanti.',
  NOT_FOUND: 'Video ini tidak ditemukan, atau bukan milik unit Anda.',
};

export function describeVideoError(error: unknown): string {
  if (error instanceof ApiError && Object.hasOwn(VIDEO_ERRORS, error.code)) {
    const base = VIDEO_ERRORS[error.code] as string;
    return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
  }
  return describeStockError(error);
}

/** Watching counts in its own quota, not in that of the videos somebody starts. */
export function describeWatchError(error: unknown): string {
  return error instanceof ApiError && error.code === 'RATE_LIMITED' ? describeStockError(error) : describeVideoError(error);
}

/** The server knows something the page does not: whoever shows the refusal reads the video again. */
export function pageIsBehind(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409;
}

const VIDEO_FIELD_ERRORS: Record<string, string> = {
  TOO_SHORT: 'Terlalu pendek.',
  OUT_OF_RANGE: 'Pilih antara 5 dan 60 detik.',
  FORMAT_NOT_FOR_PURPOSE: 'Bentuk ini tidak dipakai marketplace.',
  NOT_A_SCENE: 'Versi ini tidak punya adegan itu.',
  MUST_BE_CONFIRMED: 'Centang dulu pernyataan ini.',
  NOT_AUDIO: 'Itu bukan musik.',
  BOUND_TO_PROJECT: 'Musik itu milik proyek seorang klien, jadi tidak bisa dipakai di sini.',
  MUSIC_TOO_SHORT: 'Musik itu terlalu pendek.',
};

export function videoFieldErrorText(code: string | undefined): string | undefined {
  return (code === undefined ? undefined : own(VIDEO_FIELD_ERRORS, code)) ?? stockFieldErrorText(code, fieldErrorText);
}

/** Cents of a USD decimal as text, rounded up; null when it is not one. */
function cents(value: string): bigint | null {
  if (!/^\d+(\.\d+)?$/.test(value)) {
    return null;
  }
  const [whole = '0', fraction = ''] = value.split('.');
  const rest = /[1-9]/.test(fraction.slice(2)) ? 1n : 0n;
  return BigInt(whole) * 100n + BigInt(fraction.slice(0, 2).padEnd(2, '0')) + rest;
}

const dollars = (amount: bigint) => `${amount / 100n}.${String(amount % 100n).padStart(2, '0')}`;

/** What a person typed as dollars ("7", "7,5", "7.50") as the API wants it; null when it is not an amount. */
export function typedUsd(value: string): string | null {
  const amount = value.trim().replace(',', '.');
  return /^\d{1,3}(\.\d{1,2})?$/.test(amount) ? amount : null;
}

/** An amount rounded up to a cent: the exact one is on the cost page. */
export function roundedUsd(value: string): string {
  const amount = cents(value);
  return amount === null ? '—' : `US$${dollars(amount)}`;
}

export function estimateText(estimate: StockVideoEstimate): string {
  if (estimate.basis === 'SIMULATED') {
    return 'Mesin simulasi: gratis, tanpa AI.';
  }
  const [low, high] = [cents(estimate.low_usd), cents(estimate.high_usd)];
  const [limit, spent] = [cents(estimate.daily_limit_usd), cents(estimate.spent_today_usd)];
  if (low === null || high === null || limit === null || spent === null) {
    return 'Perkiraan biaya tidak tersedia.';
  }
  const range = low === high ? dollars(low) : `${dollars(low)}–${dollars(high)}`;
  const start = estimate.basis === 'AVERAGE' ? 'Rata-rata' : 'Perkiraan';
  const left = limit > spent ? limit - spent : 0n;
  const text = `${start} biaya AI US$${range}, paling banyak ${roundedUsd(estimate.version_limit_usd)}. Sisa hari ini US$${dollars(left)}.`;
  const most = cents(estimate.version_limit_usd);
  return most !== null && high > most
    ? `${text} Kalau berhenti di batas itu, yang sudah jadi tersimpan dan Owner bisa menaikkan batasnya.`
    : text;
}
