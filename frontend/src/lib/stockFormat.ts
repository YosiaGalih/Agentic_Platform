import { ApiError, describeApiError } from './api';
import type { Tone } from './format';
import { visibleText } from './safeText';
import { own } from './studioFormat';
import type { IdeaPriority, IdeaStatus, StockChecklistItem, StockItemStatus, StockPlatformKey, StockRightsBlock } from './types';

/**
 * Indonesian labels and messages of the Stock Video Business (docs/phase-3/DESIGN.md sections 5, 6 and 12).
 * Lookups fall back to the raw value, shown as text, so a new backend state or code never breaks a page.
 */

/** The fixed label of an idea an agent proposed (DESIGN section 10): it is not market data. */
export const AGENT_IDEA_LABEL = 'Usulan agent dari pengetahuan umum model — bukan data pasar.';
/** The fixed label of a metadata version an agent wrote; it is never current until a person saves it. */
export const AGENT_DRAFT_LABEL = 'Draf agent — belum ditinjau';
export const ADOPT_LABEL = 'Simpan sebagai versi saya';
/** Shown with every checklist (the API sends the same sentence). */
export const CHECKLIST_DISCLAIMER = 'Checklist lulus tidak menjamin diterima marketplace.';

export const PLATFORM_LABELS: Record<StockPlatformKey, string> = {
  adobe_stock: 'Adobe Stock',
  shutterstock: 'Shutterstock',
};

export const IDEA_STATUS_LABELS: Record<IdeaStatus, string> = {
  PROPOSED: 'Diusulkan',
  ACCEPTED: 'Diterima',
  IN_PRODUCTION: 'Produksi',
  DONE: 'Selesai',
  DISCARDED: 'Dibuang',
};

export const IDEA_STATUS_TONES: Record<IdeaStatus, Tone> = {
  PROPOSED: 'violet',
  ACCEPTED: 'info',
  IN_PRODUCTION: 'warning',
  DONE: 'success',
  DISCARDED: 'neutral',
};

export const PRIORITY_LABELS: Record<IdeaPriority, string> = {
  LOW: 'Rendah',
  MEDIUM: 'Sedang',
  HIGH: 'Tinggi',
};

export const ITEM_STATUS_LABELS: Record<StockItemStatus, string> = {
  ACTIVE: 'Aktif',
  ARCHIVED: 'Diarsipkan',
};

export const ORIGIN_LABELS: Record<string, string> = {
  UPLOAD: 'Upload',
  RENDER: 'Render Creative Studio',
  GENERATED: 'Video Otomatis',
};

/** Why the rights gate refuses the clip (read live from the Asset Library). */
export const RIGHTS_BLOCK_LABELS: Record<StockRightsBlock, string> = {
  SOURCE_NOT_ALLOWED: 'Sumber aset tidak boleh dijual: hanya milik sendiri (OWN) atau buatan AI.',
  RIGHTS_NOT_CONFIRMED: 'Hak pakai aset belum dikonfirmasi, atau sudah dicabut.',
  ASSET_ARCHIVED: 'Aset sudah diarsipkan.',
  VERSION_NOT_APPROVED: 'Versi render ini tidak lagi disetujui.',
  INPUT_SOURCE_NOT_ALLOWED: 'Salah satu bahan render bersumber yang tidak boleh dijual, atau tidak terbaca.',
  INPUT_RIGHTS_NOT_CONFIRMED: 'Hak pakai salah satu bahan render belum dikonfirmasi, atau sudah dicabut.',
};

/** Shown on an accepted submission whose clip the rights gate refuses now (DESIGN section 5.5). */
export const TAKEDOWN_TEXT = 'Hak pakai dicabut — turunkan klip ini di marketplace, lalu tandai Diturunkan.';
/** Rights revoked while the marketplace still has the upload (sent or under review): no transition cancels it. */
export const CANCEL_UPLOAD_TEXT =
  'Hak pakai dicabut — batalkan unggahan di marketplace bila masih bisa, lalu catat hasilnya: Ditolak bila batal atau ditolak, atau Diterima lalu Diturunkan.';

/** What a flagged submission asks of the operator, by where the clip is at the marketplace. */
export function takedownText(status: string): string {
  return status === 'ACCEPTED' ? TAKEDOWN_TEXT : CANCEL_UPLOAD_TEXT;
}

/** Statuses of a marketplace submission (DESIGN section 5.6). */
export const SUBMISSION_STATUS_LABELS: Record<string, string> = {
  READY_FOR_APPROVAL: 'Menunggu persetujuan',
  APPROVED_TO_SUBMIT: 'Disetujui untuk diunggah',
  DECLINED: 'Ditolak penyetuju',
  WITHDRAWN: 'Ditarik',
  SUBMITTED: 'Diunggah ke marketplace',
  UNDER_REVIEW: 'Ditinjau marketplace',
  ACCEPTED: 'Diterima marketplace',
  REJECTED: 'Ditolak marketplace',
  REMOVED: 'Diturunkan',
};

export const SUBMISSION_STATUS_TONES: Record<string, Tone> = {
  READY_FOR_APPROVAL: 'warning',
  APPROVED_TO_SUBMIT: 'violet',
  DECLINED: 'danger',
  WITHDRAWN: 'neutral',
  SUBMITTED: 'info',
  UNDER_REVIEW: 'info',
  ACCEPTED: 'success',
  REJECTED: 'danger',
  REMOVED: 'neutral',
};

/** Statuses after which a new submission for the same item and marketplace may start. */
export const CLOSED_SUBMISSION_STATUSES: ReadonlySet<string> = new Set(['DECLINED', 'WITHDRAWN', 'REJECTED', 'REMOVED']);

export const REJECTION_CODE_LABELS: Record<string, string> = {
  TECHNICAL_QUALITY: 'Kualitas teknis',
  METADATA: 'Metadata tidak sesuai',
  SIMILAR_CONTENT: 'Konten serupa sudah ada',
  RELEASE_MISSING: 'Release tidak ada',
  IP_TRADEMARK: 'Hak cipta atau merek dagang',
  AI_POLICY: 'Kebijakan konten AI',
  OTHER: 'Lainnya',
};

export const TIMELINE_LABELS: Record<string, string> = {
  IDEA_CREATED: 'Ide dibuat',
  ITEM_CREATED: 'Item dibuat',
  METADATA_VERSION_CREATED: 'Versi metadata',
  FACTS_UPDATED: 'Fakta konten diisi',
  SUBMISSION_STATUS: 'Pengajuan',
  ROYALTY_POSTED: 'Royalti diposting',
  ROYALTY_VOIDED: 'Royalti di-void',
  ARCHIVED: 'Diarsipkan',
};

export const CHECK_RESULT_LABELS: Record<string, string> = {
  PASS: 'Lulus',
  FAIL: 'Gagal',
  ATTEST_REQUIRED: 'Perlu dicentang',
  INFO: 'Info',
};

export const CHECK_RESULT_TONES: Record<string, Tone> = {
  PASS: 'success',
  FAIL: 'danger',
  ATTEST_REQUIRED: 'warning',
  INFO: 'info',
};

/**
 * One text per checklist `message_id` (backend `app/domains/stock/checklist.py` MESSAGES); `{name}` takes
 * the item's `params`. The page never shows the server's `message` for a known id.
 */
export const CHECK_LABELS: Record<string, string> = {
  METADATA_MISSING: 'Belum ada versi metadata.',
  'CONTENT_FACTS.ok': 'Fakta konten sudah diisi.',
  'CONTENT_FACTS.missing':
    'Fakta konten belum lengkap: isi orang/properti teridentifikasi, dan nama alat AI bila klip dibuat AI.',
  'DURATION.ok': 'Durasi {min}-{max} detik.',
  'DURATION.out_of_range': 'Durasi harus {min}-{max} detik.',
  'DURATION.unknown': 'Durasi klip tidak diketahui.',
  'CODEC.ok': 'Kodek video diterima.',
  'CODEC.unsupported': 'Kodek video {codec} tidak diterima; gunakan H.264 atau ProRes.',
  'CODEC.unknown': 'Kodek video tidak diketahui.',
  'RESOLUTION.ok': 'Resolusi {width}x{height} diterima.',
  'RESOLUTION.out_of_range':
    'Resolusi {width}x{height} tidak diterima: lanskap 1920x1080 sampai 4096x2304, vertikal minimal 1080x1920.',
  'RESOLUTION.unknown': 'Resolusi klip tidak diketahui.',
  'TITLE.ok': 'Judul {length}/{max} karakter.',
  'TITLE.too_long': 'Judul {length} karakter; maksimal {max}.',
  'TITLE.comma': 'Judul tidak boleh memuat koma.',
  'TITLE.ai_term': 'Judul tidak boleh memuat "generative AI" atau "AI generated".',
  'TITLE.prompt_parameter': 'Judul tidak boleh memuat parameter prompt (kata berawalan --).',
  'TITLE.ai_tool': 'Judul tidak boleh menyebut nama alat AI.',
  'KEYWORDS.ok': '{count} kata kunci.',
  'KEYWORDS.count': '{count} kata kunci; harus {min}-{max}.',
  'KEYWORDS.comma': 'Kata kunci ke-{position} memuat koma.',
  'KEYWORDS.ai_term': 'Kata kunci ke-{position} memuat "generative AI" atau "AI generated".',
  'KEYWORDS.prompt_parameter': 'Kata kunci ke-{position} memuat parameter prompt (kata berawalan --).',
  'KEYWORDS.ai_tool': 'Kata kunci ke-{position} menyebut nama alat AI.',
  'FILENAME.ok': 'Nama file paket {length} karakter.',
  'FILENAME.too_long': 'Nama file paket {length} karakter; maksimal {max}.',
  'RELEASES.ok': '{count} release tercatat.',
  'RELEASES.not_needed': 'Release tidak diperlukan.',
  'RELEASES.missing': 'Klip memuat orang atau properti teridentifikasi: catat minimal satu nama release.',
  'RELEASES.facts_missing': 'Isi dulu apakah klip memuat orang atau properti teridentifikasi.',
  'RELEASES.required': 'Release untuk orang/properti di klip sudah tersedia di akun marketplace.',
  'CATEGORY.required': 'Pilih kategori di portal marketplace saat upload.',
  'CATEGORY.ok': 'Kategori sesuai daftar.',
  'CATEGORY.unknown': 'Kategori tidak ada di daftar marketplace.',
  'CATEGORY.too_many': 'Pilih satu kategori saja.',
  'NOT_UPSCALED.required': 'Klip tidak di-upscale dari resolusi lebih rendah.',
  'NO_UNRELEASED_MARKS.required': 'Tidak ada logo atau merek tanpa release di klip.',
  'AI_DISCLOSURE.required':
    'Centang "Created using generative AI tools" di portal; bila ada orang atau properti, centang juga "People and Property are fictional".',
  'AI_NO_THIRD_PARTY_NAMES.required':
    'Judul, kata kunci, dan prompt tidak menyebut seniman, orang nyata, tokoh fiksi, karya berhak cipta, lembaga pemerintah, atau IP pihak ketiga.',
  'AI_QUALITY.required': 'Tanpa kesalahan anatomi manusia atau hewan; resolusi tidak dinaikkan sampai buram.',
  'AI_TOOL_TERMS.required': 'Syarat layanan alat AI mengizinkan konten dilisensikan secara komersial.',
  'TOP10_TITLE_TERMS.covered': 'Semua kata judul ada di 10 kata kunci pertama.',
  'TOP10_TITLE_TERMS.not_covered': '{covered} dari {total} kata judul ada di 10 kata kunci pertama; sebaiknya semuanya ada.',
  'HANDLES.note': 'Sisakan 1-5 detik di awal dan akhir klip.',
  'AI_NOT_ACCEPTED.ok': 'Klip bukan buatan AI.',
  'AI_NOT_ACCEPTED.ai': 'Shutterstock tidak menerima konten buatan AI.',
  'FILE_SIZE.ok': 'Ukuran file di bawah {max_gb} GB.',
  'FILE_SIZE.too_large': 'Ukuran file melebihi {max_gb} GB.',
  'DESCRIPTION.ok': 'Deskripsi {length}/{max} karakter.',
  'DESCRIPTION.too_long': 'Deskripsi {length} karakter; maksimal {max}.',
  'CATEGORIES.ok': '{count} kategori sesuai daftar.',
  'CATEGORIES.count': '{count} kategori; pilih {min}-{max}.',
  'CATEGORIES.duplicate': 'Kategori yang sama dipilih dua kali.',
  'CATEGORIES.unknown': 'Ada kategori yang tidak ada di daftar marketplace.',
  'CATEGORIES.list_unverified': 'Daftar kategori marketplace ini belum terverifikasi; belum bisa diajukan.',
  'SUBMIT_WINDOW.note': 'File yang di-upload harus diajukan dalam 21 hari.',
};

/**
 * The text of a checklist item: its `message_id`'s label with `params` filled in. A parameter can come from
 * the uploaded file (a codec name), so each one is shown with hidden characters revealed; an unknown id falls
 * back to the server's message, also as revealed text.
 */
export function checkMessage(item: Pick<StockChecklistItem, 'message_id' | 'message' | 'params'>): string {
  const template = own(CHECK_LABELS, item.message_id);
  if (template === undefined) {
    return visibleText(item.message);
  }
  return template.replace(/\{([a-z_]+)\}/g, (match, name: string) =>
    Object.hasOwn(item.params, name) ? visibleText(String(item.params[name])) : match,
  );
}

const STOCK_ERRORS: Record<string, string> = {
  NOT_A_STOCK_UNIT: 'Unit bisnis ini bukan unit Stock Video.',
  ITEM_EXISTS: 'Versi file ini sudah menjadi item stock.',
  NOT_A_VIDEO: 'Hanya video yang dapat dijadikan item stock.',
  ASSET_NOT_READY: 'File belum siap: masih diproses, atau ditolak/dikarantina.',
  VERSION_NOT_CURRENT: 'Hanya versi terbaru dari upload yang dapat dijadikan item stock.',
  ASSET_ARCHIVED: 'Aset sudah diarsipkan.',
  NOT_FOR_STOCK: 'Video ini dibuat untuk media sosial. Buat video baru dengan kegunaan "Stock".',
  SIMULATED_ONLY: 'Ini video simulasi, jadi tidak bisa dijual atau dipublikasikan.',
  RENDER_NOT_APPROVED: 'Hanya versi render yang disetujui yang dapat dijadikan item stock.',
  IDEA_NOT_OPEN: 'Ide ini sudah selesai atau dibuang; pilih ide yang diterima atau sedang diproduksi.',
  IDEA_NOT_EDITABLE: 'Ide ini tidak dapat diubah lagi.',
  INVALID_IDEA_TRANSITION: 'Perubahan status ide tersebut tidak diizinkan.',
  ITEM_ARCHIVED: 'Item ini sudah diarsipkan.',
  AI_FLAG_DERIVED: 'Klip ini dibuat dari bahan AI, jadi tanda AI tidak dapat dimatikan.',
  ALREADY_HUMAN: 'Versi ini sudah versi milik orang, bukan draf agent.',
  PLATFORM_RULES_UNVERIFIED: 'Daftar kategori resmi marketplace ini belum diverifikasi, jadi belum dapat diaktifkan.',
  VERSION_CONFLICT: 'Data telah diubah oleh orang lain. Muat ulang untuk melihat versi terbaru.',
  // Submissions and packages (DESIGN sections 5.6 and 5.7).
  SUBMISSION_OPEN: 'Item ini masih punya pengajuan terbuka di marketplace; tarik atau selesaikan dulu pengajuannya.',
  SUBMISSION_APPROVED: 'Pengajuan item ini sudah disetujui; fakta yang disetujui tidak bisa diubah. Tarik pengajuannya dulu.',
  FACTS_CHANGED: 'Rilis item berubah setelah pengajuan diminta. Tarik pengajuan ini lalu ajukan lagi.',
  PLATFORM_DISABLED: 'Marketplace ini belum diaktifkan untuk unit bisnis ini.',
  RIGHTS_BLOCKED: 'Gerbang hak pakai menolak klip ini; lihat alasannya di halaman item.',
  NO_METADATA: 'Item ini belum punya versi metadata.',
  METADATA_NOT_HUMAN: 'Hanya versi metadata yang ditulis orang yang dapat diajukan.',
  METADATA_CHANGED: 'Metadata item berubah sejak checklist ini dibuka. Muat ulang lalu periksa lagi.',
  RULES_CHANGED:
    'Aturan marketplace berubah sejak checklist ini dibuka. Pengaju: muat ulang lalu periksa lagi. Penyetuju: tolak pengajuan ini agar diajukan ulang dengan aturan baru.',
  CHECKLIST_FAILED: 'Checklist otomatis belum lulus.',
  UNKNOWN_ATTESTATION: 'Ada atestasi yang tidak dikenal aturan marketplace ini. Muat ulang halaman.',
  ATTESTATION_MISSING: 'Centang semua atestasi yang diminta.',
  SUBMISSION_OPEN_EXISTS: 'Sudah ada pengajuan terbuka untuk item dan marketplace ini.',
  SELF_APPROVAL: 'Anda tidak dapat menyetujui pengajuan yang Anda minta sendiri.',
  PAYLOAD_CHANGED: 'Isi pengajuan berbeda dari yang Anda tinjau. Muat ulang lalu tinjau lagi.',
  INVALID_SUBMISSION_TRANSITION: 'Status pengajuan sudah berubah. Muat ulang untuk melihat status terbaru.',
  INVALID_SUBMITTED_AT: 'Waktu pengiriman harus setelah persetujuan dan tidak di masa depan.',
  EXTERNAL_ID_TAKEN: 'ID aset ini sudah dipakai pengajuan lain di marketplace yang sama.',
  NOT_APPROVED: 'Paket hanya tersedia untuk pengajuan yang sudah disetujui.',
  MIXED_UNITS: 'Satu CSV hanya untuk pengajuan dari satu unit bisnis.',
  MIXED_PLATFORMS: 'Satu CSV hanya untuk satu marketplace.',
  PACKAGE_CSV_TOO_LARGE: 'CSV terlalu besar; pilih lebih sedikit pengajuan.',
};

/** Fixed Indonesian message for a stock error; other codes go to the shared messages. */
export function describeStockError(error: unknown): string {
  if (error instanceof ApiError && Object.hasOwn(STOCK_ERRORS, error.code)) {
    const base = STOCK_ERRORS[error.code] as string;
    return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
  }
  return describeApiError(error);
}

const STOCK_FIELD_ERRORS: Record<string, string> = {
  EMPTY: 'Wajib diisi.',
  TOO_LONG: 'Terlalu panjang.',
  TOO_MANY: 'Terlalu banyak.',
  COMMA_NOT_ALLOWED: 'Tidak boleh memuat koma.',
  FORMULA_PREFIX: 'Tidak boleh diawali = + - @ atau tab.',
  INVISIBLE_CHARACTER: 'Mengandung karakter tak terlihat atau pengubah arah teks.',
  UNKNOWN_PLATFORM: 'Marketplace tidak dikenal.',
  NOT_APPLICABLE: 'Hanya untuk klip buatan AI.',
  required: 'Wajib diisi.',
};

/** Indonesian text for a stock form's field error code; unknown codes read as invalid. */
export function stockFieldErrorText(code: string | undefined, fallback: (code: string) => string | undefined): string | undefined {
  if (!code) {
    return undefined;
  }
  return own(STOCK_FIELD_ERRORS, code) ?? fallback(code);
}

/** Splits a comma or newline separated list into trimmed, non-empty entries. */
export function splitList(value: string): string[] {
  return value
    .split(/[,\n]/)
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0);
}

/** The label of a marketplace key; an unknown key reads as itself, shown as text. */
export function platformLabel(key: string): string {
  return own(PLATFORM_LABELS as Record<string, string>, key) ?? visibleText(key);
}

/** The text of an attestation code: its checklist item's text when the checklist has one, else the code. */
export function attestationText(code: string, items: ReadonlyArray<Pick<StockChecklistItem, 'code' | 'message_id' | 'message' | 'params'>>): string {
  const item = items.find((entry) => entry.code === code);
  if (item) {
    return checkMessage(item);
  }
  return own(CHECK_LABELS, `${code}.required`) ?? visibleText(code);
}
