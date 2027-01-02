import { ApiError, describeApiError, fieldErrorFor } from './api';
import { fieldErrorText } from './fieldErrors';
import { formatDateTime, type Tone } from './format';
import { visibleText } from './safeText';
import { own } from './studioFormat';
import type { PrivacyCount, PrivacyKind, PrivacyPerson, PrivacyRefusal, PrivacyRequest, PrivacyVia } from './types';

/** Indonesian words of "Data Pribadi" (docs/phase-10/DESIGN.md section 4). Unknown keys are shown as they came. */

export const PRIVACY_KIND_LABELS: Record<PrivacyKind, string> = {
  SALINAN: 'Minta salinan datanya',
  PERBAIKAN: 'Minta datanya diperbaiki',
  HAPUS: 'Minta datanya dihapus',
};

/** How a person asked. `RETENSI` is never a choice: it comes from the list of customers who stopped coming. */
export const PRIVACY_VIA_CHOICES: readonly { value: Exclude<PrivacyVia, 'RETENSI'>; label: string }[] = [
  { value: 'WHATSAPP', label: 'WhatsApp' },
  { value: 'TELEPON', label: 'Telepon' },
  { value: 'EMAIL', label: 'Email' },
  { value: 'DATANG', label: 'Datang langsung' },
  { value: 'LAINNYA', label: 'Cara lain' },
];
export function viaText(via: PrivacyVia): string {
  return via === 'RETENSI' ? 'Tidak ada yang meminta; dua tahun tanpa pesanan' : (PRIVACY_VIA_CHOICES.find((choice) => choice.value === via)?.label ?? visibleText(via));
}

export const PRIVACY_REFUSAL_LABELS: Record<PrivacyRefusal, string> = {
  NOT_IDENTIFIED: 'Tidak bisa dipastikan siapa yang meminta',
  WITHDRAWN: 'Orangnya membatalkan permintaannya',
  STILL_OPEN: 'Masih ada pesanan, tagihan, atau proyek yang berjalan',
  KEPT_BY_LAW: 'Yang diminta wajib disimpan untuk pembukuan',
};

export function requestTitle(request: Pick<PrivacyRequest, 'kind' | 'received_via'>): string {
  return request.received_via === 'RETENSI' ? 'Hapus pelanggan yang lama tidak memesan' : PRIVACY_KIND_LABELS[request.kind];
}

export const personPath = (person: Pick<PrivacyPerson, 'kind' | 'id'>) => (person.kind === 'CLIENT' ? `/clients/${person.id}` : `/kopi/customers/${person.id}`);
export const personKindText = (kind: PrivacyPerson['kind']) => (kind === 'CLIENT' ? 'Klien' : 'Pelanggan kopi');
/** What is known about a person beside the name, to tell two people of one name apart. */
export function personFacts(person: PrivacyPerson): string {
  return [personKindText(person.kind), person.contact_name, person.phone, person.email, person.archived && !person.erased ? 'diarsipkan' : null]
    .filter((part): part is string => part !== null && part !== '')
    .map(visibleText)
    .join(' · ');
}

/** Where a request stands: its end, or how much is left of the three days. */
export function standingText(request: PrivacyRequest): { label: string; tone: Tone } {
  switch (request.status) {
    case 'DONE':
      return { label: 'Selesai', tone: 'success' };
    case 'REFUSED':
      return { label: 'Ditolak', tone: 'neutral' };
    default:
      return request.overdue ? { label: 'Lewat tenggat', tone: 'danger' } : { label: 'Belum dijawab', tone: 'warning' };
  }
}
export const dueText = (request: PrivacyRequest) => `${request.overdue ? 'Tenggatnya sudah lewat' : 'Jawab sebelum'} ${formatDateTime(request.due_at)}`;

const OPEN_WORK: Record<string, string> = {
  ORDERS: 'pesanan belum selesai',
  DEBT: 'pesanan belum lunas',
  REFUNDS: 'refund belum beres',
  QUOTES: 'penawaran masih terbuka',
  PROJECTS: 'proyek masih berjalan',
  INVOICES: 'invoice belum lunas',
  PAYMENTS: 'pembayaran belum diperiksa Finance',
  AGENT_RUNS: 'pekerjaan AI untuk klien ini masih berjalan',
};
const REMAINS: Record<string, string> = {
  ORDERS: 'pesanan tetap ada di laporan, tanpa namanya',
  DOCUMENTS: 'PDF penawaran, invoice, atau kwitansi yang memuat namanya: pembukuan, wajib disimpan',
  PROOFS: 'bukti bayar atau bukti setuju yang dikirimnya: pembukuan, wajib disimpan',
  QUOTES: 'versi penawaran tanpa PDF (draf, ditolak, atau ditarik): judul dan catatannya tetap tersimpan',
  NOTES: 'catatan, alasan, atau referensi bayar yang kami ketik: tetap tersimpan, mungkin menyebut namanya',
  PROJECTS: 'proyek tetap ada di laporan, dengan kodenya sebagai judul',
  STUDIO: 'proyek studio: isi brief, storyboard, komentar, dan videonya tetap tersimpan',
  TASKS: 'tugas kantor: judul dan isinya mungkin menyebut namanya',
};
const counted = (words: Record<string, string>) => ({ code, count }: PrivacyCount) => `${count} ${own(words, code) ?? visibleText(code)}`;
export const openWorkText = counted(OPEN_WORK);
export const remainsText = counted(REMAINS);

const ERRORS: Record<string, string> = {
  ALREADY_ERASED: 'Data orang ini sudah dihapus. Yang masih tertinggal disebut di permintaan hapusnya.',
  REQUEST_OPEN: 'Permintaan yang sama dari orang ini masih terbuka. Bukalah dari daftar di bawah.',
  REQUEST_CLOSED: 'Permintaan ini sudah ditutup. Muat ulang halaman.',
  VERSION_CONFLICT: 'Permintaan ini baru saja diubah. Muat ulang halaman, lalu coba lagi.',
  IDENTITY_NOT_CHECKED: 'Pastikan dulu siapa yang meminta.',
  COPY_NOT_MADE: 'Unduh dulu salinannya, kirim ke orangnya, baru tandai selesai.',
  WORK_STILL_OPEN: 'Masih ada yang berjalan untuk orang ini. Selesaikan dulu, lalu hapus.',
  NOT_IDLE: 'Pelanggan ini sudah memesan lagi, atau belum dua tahun tanpa pesanan. Muat ulang halaman.',
  OTHER_KIND: 'Permintaan ini meminta hal lain. Muat ulang halaman.',
  ERASE_INSTEAD: 'Permintaan hapus selesai saat datanya dihapus.',
};
export function describePrivacyError(error: unknown): string {
  return (error instanceof ApiError ? own(ERRORS, error.code) : undefined) ?? describeApiError(error);
}

const FIELD_ERRORS: Record<string, string> = {
  future: 'Waktu ini belum terjadi.',
  too_early: 'Paling lama satu tahun yang lalu.',
  too_short: 'Minimal dua huruf atau angka.',
};
export function privacyFieldError(error: unknown, field: string): string | undefined {
  const code = fieldErrorFor(error, field);
  return code === undefined ? undefined : (own(FIELD_ERRORS, code) ?? fieldErrorText(code));
}
