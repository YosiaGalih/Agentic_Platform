import { ApiError, fieldErrorFor } from './api';
import { formatDate, formatRupiah, jakartaToday } from './clientFormat';
import { isCalendarDate, shiftDate, type Tone } from './format';
import { describePublicationError, publicationFieldError } from './publicationFormat';
import { visibleText } from './safeText';
import { own } from './studioFormat';
import type { CampaignCostKind, CampaignRow, Post, PostFile, PostListName, PostNumbers, PostState } from './types';

/**
 * Indonesian labels, days and messages of the content calendar (docs/phase-8/DESIGN.md section 4). Its days and hours are
 * WIB, also in a browser that stands on another clock. Lookups fall back to the raw value, shown as text.
 */

const POST_STATE_LABELS: Record<PostState, string> = {
  IDEA: 'Ide',
  DRAFT: 'Draf',
  WAITING: 'Menunggu persetujuan',
  APPROVED: 'Siap diunggah',
  PUBLISHED: 'Tayang',
  REMOVED: 'Sudah diturunkan',
  DISCARDED: 'Disisihkan',
};

export const postStateLabel = (state: string) => own(POST_STATE_LABELS, state) ?? visibleText(state);

export const POST_STATE_TONES: Record<string, Tone> = {
  IDEA: 'violet',
  DRAFT: 'neutral',
  WAITING: 'warning',
  APPROVED: 'info',
  PUBLISHED: 'success',
  REMOVED: 'neutral',
  DISCARDED: 'neutral',
};

export const POST_LIST_LABELS: Record<PostListName, string> = {
  OPEN: 'Semua kiriman',
  IDEAS: 'Ide',
  UNDATED: 'Belum ada tanggal',
  MISSED: 'Terlewat',
  WAITING: 'Menunggu persetujuan',
  APPROVED: 'Siap diunggah',
  ONLINE: 'Sudah tayang',
  ONLINE_THIS_WEEK: 'Tayang minggu ini',
  DISCARDED: 'Disisihkan',
};

/** What is said when a list has nothing in it. */
export const POST_LIST_EMPTY: Record<PostListName, string> = {
  OPEN: 'Belum ada kiriman. Mulai dengan “Kiriman baru”.',
  IDEAS: 'Belum ada ide.',
  UNDATED: 'Semua kiriman sudah punya tanggal.',
  MISSED: 'Tidak ada yang terlewat.',
  WAITING: 'Tidak ada yang menunggu persetujuan.',
  APPROVED: 'Tidak ada yang menunggu diunggah.',
  ONLINE: 'Belum ada yang tayang.',
  ONLINE_THIS_WEEK: 'Belum ada yang tayang minggu ini.',
  DISCARDED: 'Tidak ada yang disisihkan.',
};

// ---------------------------------------------------------------- days, in WIB
const DAY_NAMES = ['Minggu', 'Senin', 'Selasa', 'Rabu', 'Kamis', 'Jumat', 'Sabtu'];

const weekday = (day: string) => new Date(`${day}T00:00:00Z`).getUTCDay();

export const dayName = (day: string) => DAY_NAMES[weekday(day)] ?? '';

/** The Monday of the week `day` is in. */
export const mondayOf = (day: string) => shiftDate(day, -((weekday(day) + 6) % 7));

/** The seven days of the week `day` is in, Monday first. */
export function weekOf(day: string): string[] {
  const monday = mondayOf(day);
  return DAY_NAMES.map((_, index) => shiftDate(monday, index));
}

/** The day in WIB of a moment of the API. */
export const plannedDay = (moment: string) => jakartaToday(new Date(moment));

const hour = new Intl.DateTimeFormat('id-ID', { timeZone: 'Asia/Jakarta', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

/** `19.00`, in WIB. */
export const plannedTime = (moment: string) => hour.format(new Date(moment)).replace(':', '.');

export function plannedText(moment: string | null): string {
  if (moment === null) {
    return 'Belum ada tanggal';
  }
  const day = plannedDay(moment);
  return `${dayName(day)}, ${formatDate(day)}, ${plannedTime(moment)} WIB`;
}

/** A day and an hour somebody typed, as the moment the API takes; null while one of them is missing. */
export function plannedAt(day: string, time: string): string | null {
  return isCalendarDate(day) && /^\d{2}:\d{2}$/.test(time) ? new Date(`${day}T${time}:00+07:00`).toISOString() : null;
}

// ---------------------------------------------------------------------- content
/** The API fills it in with the price of the day the post is sent. */
export const priceTag = (code: string) => `{{harga:${code}}}`;

/** What has to be filled in before it can be sent; the API asks for the same. */
export function missingPieces(post: Post): string[] {
  const missing: string[] = [];
  if (!post.platform) missing.push('platform');
  if (!post.account_name) missing.push('akun');
  if (!post.planned_at) missing.push('tanggal dan jam');
  if (post.caption.trim() === '') missing.push('teks unggahan');
  if (post.files.length === 0) missing.push('video atau foto');
  return missing;
}

// ------------------------------------------------------------- the copies that go out
const NEW_FILE = 'lalu unggah hasilnya dan pilih di kiriman ini';
const SERVER = 'Beri tahu yang mengurus server.';
/** Without PHOTO_ or VIDEO_ before it (docs/runbooks/MEDIA_OPERATIONS.md sections 12 and 13). */
const COPY_PROBLEMS: Record<string, string> = {
  PLACE_LEFT: `Videonya menyimpan sebuah lokasi di tempat yang tidak bisa dibersihkan di sini. Ekspor ulang dari aplikasi edit video, ${NEW_FILE}. Jangan unggah video aslinya.`,
  HIDES_PICTURES: `Videonya sudah dipotong, tetapi bagian yang dibuang masih ada di dalam filenya dan bisa dilihat orang. Ekspor ulang dari aplikasi edit video, ${NEW_FILE}. Jangan unggah video aslinya.`,
  SOURCE_MISSING: 'File aslinya tidak ada lagi di penyimpanan. Unggah lagi, lalu pilih di kiriman ini.',
  SOURCE_INTEGRITY_FAILED: `Isi filenya tidak sama lagi dengan saat diunggah. Jangan dipakai. ${SERVER}`,
  OUTPUT_INFECTED: `Hasilnya ditolak pemindai virus. ${SERVER}`,
  OUTPUT_UNSCANNABLE: `Hasilnya ditolak pemindai virus. ${SERVER}`,
};
/** What another try may get past: a service that was away, or an accident. */
const PASSING = new Set(['UNAVAILABLE', 'ERROR']);

const copyCause = (code: string | null) => (code ?? '').replace(/^(PHOTO|VIDEO)_/, '');
const isPassing = (code: string | null) => code === null || PASSING.has(copyCause(code));

/** Why the copy of a file failed, and what to do about it. */
export function copyProblem({ kind, copy_error: code }: PostFile): string {
  if (isPassing(code)) {
    return 'Layanannya sedang terganggu. Coba buat lagi salinannya.';
  }
  const known = own(COPY_PROBLEMS, copyCause(code));
  if (known !== undefined) {
    return known;
  }
  const again = kind === 'PHOTO' ? 'Simpan ulang fotonya sebagai JPEG atau PNG biasa' : 'Ekspor ulang videonya dari aplikasi edit video sebagai MP4';
  return `Filenya tidak bisa disalin. ${again}, ${NEW_FILE}. (Kode: ${visibleText(code ?? '')})`;
}

/** Whether asking once more can help: a file that cannot be copied fails in the same way again. */
export const mayCopyAgain = (file: PostFile) => file.copy_status === null || (file.copy_status === 'FAILED' && isPassing(file.copy_error));

/** Its copies matter for as long as it can still go online. */
const GOES_OUT = new Set(['IDEA', 'DRAFT', 'WAITING', 'APPROVED']);
export const stillGoesOut = ({ state }: Post) => GOES_OUT.has(state);

// ------------------------------------------------------------- campaigns and numbers
const PHASE_LABELS: Record<string, string> = { UPCOMING: 'Akan datang', RUNNING: 'Berjalan', ENDED: 'Selesai' };
export const phaseLabel = (phase: string) => own(PHASE_LABELS, phase) ?? visibleText(phase);
export const PHASE_TONES: Record<string, Tone> = { UPCOMING: 'info', RUNNING: 'success', ENDED: 'neutral' };

export const COST_KIND_LABELS: Record<CampaignCostKind, string> = { IKLAN: 'Iklan berbayar', JASA: 'Jasa', BAHAN: 'Bahan', LAIN_LAIN: 'Lain-lain' };
export const costKindLabel = (kind: string) => own(COST_KIND_LABELS, kind) ?? visibleText(kind);

export const periodText = (from: string, to: string) => (from === to ? formatDate(from) : `${formatDate(from)} – ${formatDate(to)}`);

/** "Rp 150.000 dari rencana Rp 500.000", and what waits for the Owner; null for who may not know what it cost. */
export function spentText({ spent, waiting, planned_cost: planned }: Pick<CampaignRow, 'spent' | 'waiting' | 'planned_cost'>): string | null {
  if (spent === null) {
    return null;
  }
  const counted = planned === null ? `${formatRupiah(spent)}, tanpa rencana biaya` : `${formatRupiah(spent)} dari rencana ${formatRupiah(planned)}`;
  return waiting === null || waiting === '0' ? counted : `${counted}, dan ${formatRupiah(waiting)} menunggu persetujuan`;
}

/** The numbers of a post, in the order they are asked for. */
export const NUMBERS: readonly { name: keyof PostNumbers; label: string }[] = [
  { name: 'views', label: 'Dilihat' },
  { name: 'likes', label: 'Suka' },
  { name: 'comments', label: 'Komentar' },
  { name: 'shares', label: 'Dibagikan' },
  { name: 'clicks', label: 'Klik' },
];
const NOT_KNOWN = 'belum dicatat';

/** Nobody writing a number down does not make it zero. */
export const numberText = (value: number | null) => (value === null ? NOT_KNOWN : value.toLocaleString('id-ID'));

/** "1.200 dilihat, 90 suka; belum dicatat: komentar, dibagikan, klik" */
export function numbersText(numbers: PostNumbers | null): string {
  const known = NUMBERS.filter(({ name }) => numbers !== null && numbers[name] !== null);
  if (numbers === null || known.length === 0) {
    return `Angkanya ${NOT_KNOWN}.`;
  }
  const missing = NUMBERS.filter(({ name }) => numbers[name] === null).map(({ label }) => label.toLowerCase());
  const said = known.map(({ name, label }) => `${numberText(numbers[name])} ${label.toLowerCase()}`).join(', ');
  return missing.length === 0 ? said : `${said}; ${NOT_KNOWN}: ${missing.join(', ')}`;
}

// --------------------------------------------------------------------- refusals
const ERRORS: Record<string, string> = {
  POST_IS_FROZEN: 'Kiriman ini sudah dikirim untuk disetujui, jadi isinya tidak bisa diubah. Batalkan dulu permintaannya di halaman publikasi.',
  POST_ALREADY_REQUESTED: 'Kiriman ini sudah dikirim untuk disetujui. Muat ulang halaman ini.',
  POST_IS_AN_IDEA: 'Ini masih ide. Jadikan draf dulu.',
  POST_IS_A_DRAFT: 'Draf tidak bisa dijadikan ide lagi.',
  POST_DISCARDED: 'Kiriman ini sudah disisihkan. Pakai lagi dulu.',
  POST_NOT_DISCARDED: 'Kiriman ini tidak sedang disisihkan. Muat ulang halaman ini.',
  VERSION_CONFLICT: 'Kiriman ini baru saja diubah orang lain. Muat ulang untuk melihat yang terbaru.',
  FILE_CHANGED: 'Salah satu filenya sudah diganti di Aset. Buka “Ubah”, pilih lagi file yang terbaru, lalu kirim.',
  PUBLISHING_BLOCKED: 'Kiriman ini belum boleh dipublikasikan.',
  NOT_FOUND: 'Kiriman ini tidak ditemukan, atau bukan milik unit Anda.',
  POST_NOT_ONLINE: 'Angkanya baru bisa dicatat setelah kiriman ini tayang.',
};

const CAMPAIGN_ERRORS: Record<string, string> = {
  CAMPAIGN_ARCHIVED: 'Kampanye ini sudah diarsipkan. Pakai lagi dulu sebelum mengubahnya.',
  CAMPAIGN_NOT_ARCHIVED: 'Kampanye ini tidak sedang diarsipkan. Muat ulang halaman ini.',
  COST_ALREADY_REVERSED: 'Biaya ini sudah dibalik. Muat ulang halaman ini.',
  INVALID_EXPENSE_TRANSITION: 'Keadaan biaya ini sudah berubah. Muat ulang halaman ini.',
  MONTH_LOCKED: 'Bulan itu sudah dikunci di Keuangan, jadi tidak menerima biaya baru. Pakai tanggal di bulan yang masih terbuka.',
  VERSION_CONFLICT: 'Kampanye ini baru saja diubah orang lain. Muat ulang untuk melihat yang terbaru.',
  NOT_FOUND: 'Kampanye ini tidak ditemukan, atau bukan milik unit Anda.',
};

const VOICE_ERRORS: Record<string, string> = {
  VERSION_CONFLICT: 'Gaya bahasa ini baru saja diubah orang lain. Muat yang terbaru dulu.',
};

function describe(words: Record<string, string>, error: unknown): string {
  if (error instanceof ApiError && Object.hasOwn(words, error.code)) {
    const base = words[error.code] as string;
    return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
  }
  return describePublicationError(error);
}

export const describePostError = (error: unknown) => describe(ERRORS, error);
export const describeCampaignError = (error: unknown) => describe(CAMPAIGN_ERRORS, error);
export const describeVoiceError = (error: unknown) => describe(VOICE_ERRORS, error);

const PRICE_PROBLEMS: Record<string, string> = {
  PRICE_UNKNOWN: 'Ada kode produk yang tidak ada di daftar harga, atau belum punya harga.',
  PLACEHOLDER_INVALID: 'Harga otomatis harus ditulis persis {{harga:KODE_PRODUK}}, tanpa “Rp” di depannya dan tanpa huruf atau angka yang menempel di belakangnya.',
  TOO_LONG: 'Teksnya terlalu panjang.',
};

/** Why the text of a draft cannot go online as it is (`text_problem`). */
export const textProblem = (code: string) => own(PRICE_PROBLEMS, code) ?? visibleText(code);

const FIELD_ERRORS: Record<string, Record<string, string>> = {
  caption: PRICE_PROBLEMS,
  asset_ids: {
    TOO_MANY: 'Paling banyak 10 foto.',
    DUPLICATE: 'Ada foto yang terpilih dua kali.',
    NOT_FOUND: 'Ada file yang tidak ditemukan di unit ini.',
    NOT_USABLE: 'Ada file yang tidak bisa dipakai: masih dipindai, sudah diarsipkan, atau bukan foto dan video.',
    MIXED: 'Pilih satu video, atau 1 sampai 10 foto; tidak bisa dicampur.',
    EMPTY: 'Pilih video atau fotonya.',
  },
  planned_at: { OUT_OF_RANGE: 'Pilih tanggal paling jauh dua tahun ke depan.' },
  product_id: { NOT_FOUND: 'Produk ini tidak ditemukan, atau sudah diarsipkan.' },
  people_confirmed: { MUST_BE_CONFIRMED: 'Centang dulu pernyataannya.' },
  campaign_id: { NOT_FOUND: 'Kampanye ini tidak ditemukan, atau sudah diarsipkan.' },
  read_on: { OUT_OF_RANGE: 'Pilih tanggal sejak kiriman ini tayang sampai hari ini.' },
  starts_on: { OUT_OF_RANGE: 'Pilih tanggal mulai yang wajar, paling jauh dua tahun ke depan.' },
  ends_on: { OUT_OF_RANGE: 'Selesai tidak boleh sebelum mulai, dan paling lama satu tahun.' },
  promo_id: { NOT_FOUND: 'Promo ini tidak ditemukan.' },
  planned_cost: { OUT_OF_RANGE: 'Paling besar Rp 1.000.000.000.' },
  amount: { OUT_OF_RANGE: 'Isi antara Rp 1 dan Rp 1.000.000.000.' },
  spent_on: { OUT_OF_RANGE: 'Pilih tanggal yang sudah lewat, atau hari ini.' },
};

export function postFieldError(error: unknown, name: string): string | undefined {
  const code = fieldErrorFor(error, name);
  const words = Object.hasOwn(FIELD_ERRORS, name) ? FIELD_ERRORS[name] : undefined;
  return (code === undefined || words === undefined ? undefined : own(words, code)) ?? publicationFieldError(error, name);
}
