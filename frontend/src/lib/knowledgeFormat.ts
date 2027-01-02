import { ApiError, describeApiError, fieldErrorFor } from './api';
import { formatDate, jakartaToday } from './clientFormat';
import { fieldErrorText } from './fieldErrors';
import type { Tone } from './format';
import { businessUnitName, busWith, canForUnit, PERMISSIONS } from './permissions';
import { visibleText } from './safeText';
import { own } from './studioFormat';
import type { KnowledgeDocument, KnowledgeKind, KnowledgeRow, KnowledgeStanding, KnowledgeVersion, Me } from './types';

/** Indonesian words of the Knowledge Base (docs/phase-9/DESIGN.md section 6). Unknown keys are shown as they came. */

export const KNOWLEDGE_KIND_LABELS: Record<KnowledgeKind, string> = {
  SOP: 'Cara kerja (SOP)',
  MEREK: 'Merek dan gaya',
  PRODUK: 'Produk',
  EKSPOR_VIDEO: 'Aturan ekspor video',
  MARKETPLACE: 'Aturan marketplace',
  LAYANAN: 'Syarat layanan klien',
};
export const knowledgeKindLabel = (kind: string) => own(KNOWLEDGE_KIND_LABELS, kind) ?? visibleText(kind);

const STANDINGS: Record<KnowledgeStanding, { label: string; tone: Tone }> = {
  IN_FORCE: { label: 'Berlaku', tone: 'success' },
  UPCOMING: { label: 'Akan berlaku', tone: 'info' },
  WAITING: { label: 'Menunggu persetujuan', tone: 'warning' },
  DRAFT: { label: 'Draf', tone: 'neutral' },
  REPLACED: { label: 'Sudah diganti', tone: 'neutral' },
  RETIRED: { label: 'Tidak dipakai lagi', tone: 'neutral' },
  DISCARDED: { label: 'Draf dibuang', tone: 'neutral' },
};
export const standingOf = (standing: KnowledgeStanding) => STANDINGS[standing];

export const EVERY_UNIT = 'Semua unit';
/** "Semua unit" in an address or a select, where a unit has its id. */
export const EVERY_UNIT_KEY = 'company';

export const knowledgeUnitName = (me: Me | null, businessUnitId: string | null) => (businessUnitId === null ? EVERY_UNIT : visibleText(businessUnitName(me, businessUnitId)));

/** Where a person may write: their units, and "Semua unit" for the roles that act for the whole company. */
export function writingPlaces(me: Me | null): { value: string; label: string }[] {
  const units = busWith(me, PERMISSIONS.knowledgeEdit).map((unit) => ({ value: unit.id, label: visibleText(unit.name) }));
  return canForUnit(me, PERMISSIONS.knowledgeEdit, null) ? [...units, { value: EVERY_UNIT_KEY, label: EVERY_UNIT }] : units;
}

/** The day a row or a page speaks of. It counts from its approval on when that came later, so no "sejak" here. */
export function sinceText({ standing, effective_from }: Pick<KnowledgeRow, 'standing' | 'effective_from'>): string {
  const day = formatDate(effective_from);
  switch (standing) {
    case 'UPCOMING':
      return `berlaku mulai ${day}`;
    case 'DRAFT':
    case 'WAITING':
    case 'DISCARDED':
      return `rencana berlaku ${day}`;
    default:
      return `tanggal berlaku ${day}`;
  }
}

/** Approved versions whose day is still to come, the next first. */
export const comingVersions = (versions: readonly KnowledgeVersion[]) =>
  versions.filter((version) => version.standing === 'UPCOMING').sort((one, other) => one.effective_from.localeCompare(other.effective_from));

/** Those that would never count once a newer version is approved that counts from this day. */
export const droppedBy = (versions: readonly KnowledgeVersion[], from: string) =>
  comingVersions(versions).filter((version) => version.effective_from >= from || from <= jakartaToday());

/** "Versi 2 dan 3", in their order. */
export const versionNames = (versions: readonly KnowledgeVersion[]) => `Versi ${versions.map((version) => version.number).join(' dan ')}`;

/** What a new draft is saved against: every text of a document has a revision of its own. */
export const newestRevision = (document: KnowledgeDocument) => Math.max(...document.versions.map((version) => version.revision));

export const knowledgePath = (id: string) => `/knowledge/${id}`;
export const knowledgeApi = (id: string) => `/api/v1/knowledge/documents/${id}`;

// --------------------------------------------------------------------- refusals
const ERRORS: Record<string, string> = {
  VERSION_CONFLICT: 'Draf ini baru saja diubah orang lain. Muat yang terbaru, lalu periksa lagi.',
  INVALID_KNOWLEDGE_TRANSITION: 'Keadaan dokumen ini sudah berubah. Muat ulang halaman ini.',
  SELF_APPROVAL: 'Anda yang menulis atau mengirim draf ini, jadi orang lain yang menyetujuinya.',
  DOCUMENT_HAS_DRAFT: 'Dokumen ini masih punya draf. Buang drafnya dulu.',
  DOCUMENT_RETIRED: 'Dokumen ini sudah tidak dipakai lagi.',
  NOT_FOUND: 'Dokumen ini tidak ditemukan.',
};

const FIELD_ERRORS: Record<string, string> = {
  heading_too_long: 'Ada judul bagian (baris “# …”) yang lebih dari 120 huruf.',
  no_text: 'Belum ada isi: di bawah judul bagian harus ada tulisan.',
  out_of_range: 'Pilih tanggal dari tahun 2020 sampai setahun ke depan.',
};

export function knowledgeFieldError(error: unknown, field: string): string | undefined {
  const code = fieldErrorFor(error, field);
  return code === undefined ? undefined : (own(FIELD_ERRORS, code) ?? fieldErrorText(code));
}

export function describeKnowledgeError(error: unknown): string {
  return (error instanceof ApiError ? own(ERRORS, error.code) : undefined) ?? describeApiError(error);
}
