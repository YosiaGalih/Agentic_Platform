import { ApiError, fieldErrorFor } from './api';
import { fieldErrorText } from './fieldErrors';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { stockFieldErrorText } from './stockFormat';
import { own } from './studioFormat';
import type { Publication, PublicationStatus, SocialPlatform, Visibility } from './types';
import { describeVideoError } from './videoFormat';

/**
 * Indonesian labels and messages of publishing by hand (docs/phase-7/DESIGN.md section 5.8, docs/phase-8/DESIGN.md
 * section 5). Lookups fall back to the raw value, shown as text, so a new state or code of the API never breaks a page.
 */

export const SOCIAL_PLATFORM_LABELS: Record<SocialPlatform, string> = { instagram: 'Instagram', tiktok: 'TikTok', facebook: 'Facebook' };

export const socialPlatformLabel = (key: string) => own(SOCIAL_PLATFORM_LABELS as Record<string, string>, key) ?? visibleText(key);

/** Where a person uploads. Only a convenience: the platforms may move these pages. */
const UPLOAD_PAGES: Record<SocialPlatform, { video: string; photo: string }> = {
  // Instagram has no page of its own for it: the plus sign on its first page.
  instagram: { video: 'https://www.instagram.com/', photo: 'https://www.instagram.com/' },
  tiktok: { video: 'https://www.tiktok.com/tiktokstudio/upload', photo: 'https://www.tiktok.com/tiktokstudio/upload' },
  facebook: { video: 'https://www.facebook.com/reels/create', photo: 'https://www.facebook.com/' },
};

export function uploadPage(platform: string, photos: boolean): string | undefined {
  const pages = Object.hasOwn(UPLOAD_PAGES, platform) ? UPLOAD_PAGES[platform as SocialPlatform] : undefined;
  return photos ? pages?.photo : pages?.video;
}

/** What goes out, in a sentence: `videonya`, `fotonya`, `3 fotonya`. */
export function filesWord(files: readonly { kind: string }[]): string {
  if (files.every((file) => file.kind !== 'PHOTO')) {
    return 'videonya';
  }
  return files.length === 1 ? 'fotonya' : `${files.length} fotonya`;
}

export const PUBLICATION_STATUS_LABELS: Record<PublicationStatus, string> = {
  WAITING: 'Menunggu persetujuan',
  APPROVED: 'Siap diunggah',
  PUBLISHED: 'Sudah tayang',
  DECLINED: 'Ditolak',
  WITHDRAWN: 'Dibatalkan',
  REMOVED: 'Sudah diturunkan',
};

export const PUBLICATION_STATUS_TONES: Record<string, Tone> = {
  WAITING: 'warning',
  APPROVED: 'info',
  PUBLISHED: 'success',
  DECLINED: 'danger',
  WITHDRAWN: 'neutral',
  REMOVED: 'neutral',
};

/** It has yet to go online. */
export const isOpen = ({ status }: Publication) => status === 'WAITING' || status === 'APPROVED';

export const VISIBILITY_LABELS: Record<Visibility, string> = { PUBLIC: 'Publik', PRIVATE: 'Pribadi (tidak tampil untuk umum)' };

const BLOCKS: Record<string, string> = {
  NOT_A_VIDEO: 'Aset ini bukan video atau foto yang bisa diunggah.',
  FILE_NOT_READY: 'Filenya tidak tersedia: masih dipindai, ditolak, atau sudah dihapus.',
  COPY_NOT_READY:
    'Salinan untuk diunggah belum jadi. Tunggu sebentar, atau minta dibuat lagi di kirimannya kalau gagal. Kalau kirimannya sudah dikirim, batalkan dulu permintaannya, buat salinannya, lalu kirim ulang.',
  ASSET_ARCHIVED: 'Asetnya sudah diarsipkan.',
  BOUND_TO_PROJECT: 'File ini milik proyek seorang klien.',
  RIGHTS_NOT_CONFIRMED: 'Hak pakainya belum dikonfirmasi.',
  VERSION_NOT_APPROVED: 'Versi ini belum disetujui di Creative Studio.',
  INPUT_RIGHTS_NOT_CONFIRMED: 'Hak pakai bahannya (musik, gambar, atau klip) belum dikonfirmasi.',
  SIMULATED_ONLY: 'Video simulasi tidak boleh dipublikasikan.',
  PRICE_CHANGED: 'Harga di teksnya sudah berubah di daftar harga. Batalkan, lalu kirim lagi supaya harganya benar.',
};

export const blockText = (code: string) => own(BLOCKS, code) ?? visibleText(code);

/** The reasons in a refusal of the API (`PUBLISHING_BLOCKED`). */
export function blocksOf(error: unknown): string[] {
  return error instanceof ApiError && error.code === 'PUBLISHING_BLOCKED' ? error.fieldErrors.map((item) => item.code) : [];
}

// The API's limits; it counts as the platforms do, so an emoji is two.
export const POST_TEXT_MAX = 2200;
export const HASHTAGS_MAX = 10;
export const ACCOUNT_MAX = 100;
export const REASON_MAX = 500;
export const POST_URL_MAX = 500;

/** "#kopi susu, #pagi" is three words; the API takes them with or without the sign. */
export function splitHashtags(value: string): string[] {
  return value.split(/[\s,]+/).filter((word) => word.replace(/^#/, '') !== '');
}

/** The length of what is pasted: the caption, an empty line, and the hashtags. */
export function postLength(caption: string, hashtags: readonly string[]): number {
  const tags = hashtags.map((tag) => `#${tag.replace(/^#/, '')}`).join(' ');
  return caption.trim().length + (tags === '' ? 0 : tags.length + 2);
}

const ERRORS: Record<string, string> = {
  PUBLISHING_BLOCKED: 'Video ini belum boleh dipublikasikan.',
  FILE_CHANGED: 'File video ini sudah diganti. Muat ulang halaman, tonton yang terbaru, lalu minta persetujuan lagi.',
  PUBLICATION_OPEN_EXISTS: 'Permintaan untuk video dan akun ini masih berjalan. Selesaikan atau batalkan yang itu dulu.',
  PAYLOAD_CHANGED: 'Yang tersimpan berbeda dari yang Anda baca. Muat ulang halaman ini.',
  FACTS_CHANGED: 'Keadaan videonya berubah sejak permintaan ini dibuat, jadi harus diminta ulang.',
  SELF_APPROVAL: 'Permintaan Anda sendiri disetujui oleh orang lain.',
  INVALID_PUBLICATION_TRANSITION: 'Keadaannya sudah berubah. Muat ulang halaman untuk melihatnya.',
  NOT_APPROVED: 'File untuk diunggah baru tersedia setelah disetujui.',
  POST_URL_TAKEN: 'Alamat itu sudah dicatat untuk publikasi lain. Kalau di sana yang salah tempel, perbaiki dulu di sana.',
  CAPTION_IN_PROGRESS: 'Draf teks yang lain masih ditulis. Tunggu sebentar.',
  RATE_LIMITED: 'Terlalu banyak permintaan. Coba lagi sebentar.',
  NOT_FOUND: 'Data ini tidak ditemukan, atau bukan milik unit Anda.',
};

export function describePublicationError(error: unknown): string {
  if (error instanceof ApiError && Object.hasOwn(ERRORS, error.code)) {
    const base = ERRORS[error.code] as string;
    return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
  }
  return describeVideoError(error);
}

const FIELD_ERRORS: Record<string, string> = {
  TOO_MANY: `Paling banyak ${HASHTAGS_MAX} tagar.`,
  HASHTAG_INVALID: 'Tagar hanya boleh huruf, angka, dan garis bawah, dan tidak boleh angka saja.',
  POST_URL_INVALID: 'Tempel alamat lengkap unggahannya, diawali https:// dan dari platform yang sama. Alamat halaman unggah atau halaman akun tidak bisa dipakai: buka dulu unggahannya.',
};

export function publicationFieldError(error: unknown, name: string): string | undefined {
  const code = fieldErrorFor(error, name);
  return (code === undefined ? undefined : own(FIELD_ERRORS, code)) ?? stockFieldErrorText(code, fieldErrorText);
}
