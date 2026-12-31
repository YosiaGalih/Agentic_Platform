import { formatDate } from './clientFormat';
import { knowledgeUnitName } from './knowledgeFormat';
import { visibleText } from './safeText';
import type { FoundKind, FoundRow, Me } from './types';

/** The search box of the office (docs/phase-9/DESIGN.md section 7): one question, answered per kind. */

export const SEARCH_PATH = '/search';
export const SEARCH_MIN = 2;
export const SEARCH_MAX = 100;

const KINDS: Record<FoundKind, { label: string; path: string; away?: string }> = {
  TASK: { label: 'Task', path: '/tasks' },
  ASSET: { label: 'Aset', path: '/assets' },
  KOPI_ORDER: { label: 'Pesanan', path: '/kopi/orders', away: 'Dibatalkan' },
  KOPI_CUSTOMER: { label: 'Pelanggan', path: '/kopi/customers' },
  CLIENT: { label: 'Klien', path: '/clients' },
  CLIENT_PROJECT: { label: 'Proyek klien', path: '/clients/projects', away: 'Dibatalkan' },
  CLIENT_INVOICE: { label: 'Invoice', path: '/clients/projects', away: 'Dibatalkan' },
  CREATIVE_PROJECT: { label: 'Proyek studio', path: '/studio' },
  STOCK_ITEM: { label: 'Item stock', path: '/stock/items' },
  DOCUMENT: { label: 'Dokumen', path: '/knowledge' },
};

export const FOUND_KINDS = Object.keys(KINDS) as FoundKind[];

/** What is asked, or nothing when it is too short to say anything. */
export function askedFor(typed: string | null): string {
  const asked = (typed ?? '').trim().replace(/\s+/g, ' ');
  return asked.length >= SEARCH_MIN && asked.length <= SEARCH_MAX ? asked : '';
}
export const searchPath = (asked: string) => `${SEARCH_PATH}?${new URLSearchParams({ q: asked }).toString()}`;

export const foundLabel = (kind: FoundKind) => KINDS[kind].label;
export const foundPath = (kind: FoundKind, row: FoundRow) => `${KINDS[kind].path}/${row.opens}`;

/** The first line of a result: its number, when its kind has one, and its name. */
export function foundTitle(kind: FoundKind, row: FoundRow): string {
  const number = row.number ?? (kind === 'KOPI_ORDER' ? 'Belum bernomor' : null);
  const name = row.title === '' && kind === 'KOPI_ORDER' ? 'tanpa nama pelanggan' : row.title;
  return [number, name].filter(Boolean).map((part) => visibleText(part as string)).join(' · ');
}

export function foundDetail(me: Me, kind: FoundKind, row: FoundRow): string {
  const away = row.archived ? (KINDS[kind].away ?? 'Diarsipkan') : null;
  return [row.also === null ? null : visibleText(row.also), row.day === null ? null : formatDate(row.day), knowledgeUnitName(me, row.business_unit_id), away].filter(Boolean).join(' · ');
}

export const whereLooked = (kinds: readonly FoundKind[]) => kinds.map((kind) => foundLabel(kind).toLowerCase()).join(', ');
