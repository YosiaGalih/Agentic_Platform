import type { Tone } from './format';
import type { AssetKind, AssetSource, AssetStatus, AssetWarning, RightsStatus } from './types';

/**
 * Indonesian labels for the Asset Library. Every lookup falls back to the raw value, so a new backend
 * state never breaks a page; codes are shown as text, never as markup.
 */

export const ASSET_STATUS_LABELS: Record<AssetStatus, string> = {
  PROCESSING: 'Diproses',
  READY: 'Siap',
  QUARANTINED: 'Dikarantina',
  REJECTED: 'Ditolak',
};

export const ASSET_STATUS_TONES: Record<AssetStatus, Tone> = {
  PROCESSING: 'info',
  READY: 'success',
  QUARANTINED: 'danger',
  REJECTED: 'danger',
};

export const ASSET_KIND_LABELS: Record<AssetKind, string> = {
  VIDEO: 'Video',
  IMAGE: 'Gambar',
  AUDIO: 'Audio',
  RENDER_OUTPUT: 'Hasil render',
};

export const ASSET_SOURCE_LABELS: Record<AssetSource, string> = {
  OWN: 'Milik sendiri',
  CLIENT_PROVIDED: 'Materi klien',
  LICENSED: 'Berlisensi',
  AI_GENERATED: 'Dibuat dengan AI',
  RENDERED: 'Hasil render',
};

/** Where an upload's rights come from; client material is uploaded from its creative project instead. */
export const UPLOAD_SOURCES = ['OWN', 'LICENSED', 'AI_GENERATED'] as const satisfies readonly AssetSource[];

export const SOURCE_HINTS: Partial<Record<AssetSource, string>> = {
  OWN: 'Direkam atau dibuat sendiri oleh tim.',
  LICENSED: 'Dibeli atau dilisensikan dari pihak lain: tulis pemberi lisensi dan nomor lisensinya.',
  AI_GENERATED: 'Dibuat dengan alat AI: tulis alatnya dan ketentuan penggunaannya.',
};

export const RIGHTS_STATUS_LABELS: Record<RightsStatus, string> = {
  UNCONFIRMED: 'Belum dikonfirmasi',
  CONFIRMED: 'Dikonfirmasi',
  REVOKED: 'Dicabut',
};

export const RIGHTS_STATUS_TONES: Record<RightsStatus, Tone> = {
  UNCONFIRMED: 'warning',
  CONFIRMED: 'success',
  REVOKED: 'danger',
};

export const WARNING_MESSAGES: Record<AssetWarning, string> = {
  HDR_SOURCE:
    'Sumber HDR: warna pratinjau dikonversi ke SDR sebaik mungkin dan bisa tampak berbeda. Periksa file asli sebelum dipakai.',
  DATA_STREAMS_IGNORED: 'Track data di dalam file (mis. timecode atau GPS) diabaikan pada pratinjau.',
};

/** Why the media worker quarantined or rejected a version (backend reason codes). */
const REASON_MESSAGES: Record<string, string> = {
  MALWARE_DETECTED: 'Pemindai antivirus menemukan malware di file ini.',
  SCAN_LIMIT_EXCEEDED: 'File melampaui batas pemindaian antivirus, sehingga tidak dapat dipastikan aman.',
  UPLOAD_NOT_FOUND: 'File tidak ditemukan di penyimpanan: upload tidak selesai.',
  UPLOAD_SIZE_MISMATCH: 'Ukuran file yang diterima berbeda dari yang dideklarasikan.',
  LARGER_THAN_DECLARED: 'File yang diterima lebih besar dari yang dideklarasikan.',
  SHA256_MISMATCH: 'Isi file yang diterima berbeda dari yang dideklarasikan (SHA-256 tidak cocok).',
  TYPE_MISMATCH: 'Isi file tidak sesuai dengan jenis dan ekstensinya.',
  EMBEDDED_MARKUP: 'File memuat markup atau skrip tersembunyi.',
  UNSUPPORTED_FORMAT: 'Format file tidak didukung.',
  PROBE_FAILED: 'File tidak dapat dibaca sebagai media dengan jenis ini.',
  PROBE_TIMEOUT: 'Pemeriksaan file melewati batas waktu.',
  PROBE_OUTPUT_TOO_LARGE: 'Metadata file terlalu besar untuk diperiksa.',
  DECODE_FAILED: 'File rusak atau tidak dapat dibaca.',
  DECODE_TIMEOUT: 'Pembacaan isi file melewati batas waktu.',
  DECODE_OUTPUT_TOO_LARGE: 'Pembacaan isi file menghasilkan keluaran yang terlalu besar.',
  MULTIPLE_IMAGES: 'File PNG memuat lebih dari satu gambar.',
  DERIVATIVE_FAILED: 'Thumbnail atau pratinjau tidak dapat dibuat dari file ini.',
  DERIVATIVE_TIMEOUT: 'Pembuatan thumbnail atau pratinjau melewati batas waktu.',
  DERIVATIVE_OUTPUT_TOO_LARGE: 'Pembuatan thumbnail atau pratinjau menghasilkan keluaran yang terlalu besar.',
  DERIVATIVE_TOO_LARGE: 'Thumbnail atau pratinjau dari file ini melampaui batas ukuran.',
  OUTPUT_INVALID: 'Hasil pemrosesan media tidak valid.',
  CODEC_NOT_ALLOWED: 'Codec di dalam file tidak diizinkan.',
  STREAM_NOT_ALLOWED: 'File memuat track yang tidak diizinkan untuk jenis ini.',
  TOO_MANY_STREAMS: 'File memuat terlalu banyak track.',
  TOO_MANY_VIDEO_STREAMS: 'File memuat terlalu banyak track video.',
  TOO_MANY_AUDIO_STREAMS: 'File memuat terlalu banyak track audio.',
  NO_VIDEO_STREAM: 'File tidak memiliki track video.',
  NO_AUDIO_STREAM: 'File tidak memiliki track audio.',
  DIMENSIONS_UNKNOWN: 'Resolusi file tidak dapat ditentukan.',
  DURATION_UNKNOWN: 'Durasi file tidak dapat ditentukan.',
  FPS_UNKNOWN: 'Frame rate file tidak dapat ditentukan.',
  FPS_TOO_HIGH: 'Frame rate melebihi batas.',
  RESOLUTION_TOO_HIGH: 'Resolusi melebihi batas.',
  IMAGE_TOO_LARGE: 'Jumlah piksel gambar melebihi batas.',
  ROTATION_NOT_ALLOWED: 'Rotasi video tidak didukung (hanya kelipatan 90 derajat).',
  TOO_LONG: 'Durasi melebihi batas.',
  SANDBOX_RESULT_INVALID: 'Hasil pemrosesan media tidak valid.',
  INGEST_UNAVAILABLE: 'Layanan pemrosesan media sedang tidak tersedia.',
  INGEST_FAILED: 'Pemrosesan media gagal.',
};

export function reasonMessage(code: string | null | undefined): string {
  if (!code) {
    return 'Alasannya tidak tercatat.';
  }
  return REASON_MESSAGES[code] ?? `Kode alasan: ${code}.`;
}

export function label<K extends string>(labels: Record<K, string>, value: string): string {
  return Object.hasOwn(labels, value) ? labels[value as K] : value;
}

export function tone<K extends string>(tones: Record<K, Tone>, value: string): Tone {
  return Object.hasOwn(tones, value) ? tones[value as K] : 'neutral';
}

const sizeFormatter = new Intl.NumberFormat('id-ID', { maximumFractionDigits: 1 });
const SIZE_UNITS = ['B', 'KB', 'MB', 'GB'] as const;

/** 55206 → "53,9 KB" (binary units, Indonesian decimal comma). */
export function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value) || value < 0) {
    return '—';
  }
  let amount = value;
  let unit = 0;
  while (amount >= 1024 && unit < SIZE_UNITS.length - 1) {
    amount /= 1024;
    unit += 1;
  }
  return `${unit === 0 ? amount : sizeFormatter.format(amount)} ${SIZE_UNITS[unit]}`;
}

/** 2.021 → "0:02"; 3725 → "1:02:05". Seconds are rounded down, as players show them. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '—';
  }
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = String(total % 60).padStart(2, '0');
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, '0')}:${rest}` : `${minutes}:${rest}`;
}
