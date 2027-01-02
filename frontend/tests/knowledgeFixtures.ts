import type { KnowledgeDocument, KnowledgeRow, KnowledgeText, KnowledgeVersion, Me } from '@/lib/types';

import { BU, makeMe, unit } from './fixtures';

export const DOCUMENT_ID = '88888888-8888-4888-8888-888888888881';
export const VERSION_ID = '88888888-8888-4888-8888-888888888882';
export const DRAFT_ID = '88888888-8888-4888-8888-888888888883';
export const COMING_ID = '88888888-8888-4888-8888-888888888884';
export const WRITER = { id: '11111111-1111-4111-8111-111111111130', display_name: 'Kopi Marketing Demo' };
export const OWNER = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' };
export const ADMIN = { id: '11111111-1111-4111-8111-111111111131', display_name: 'Admin Demo' };
export const BODY = '# Takaran\nTiga takar kopi untuk satu gelas.\n\n- Giling halus\n- Air 92 derajat\n\n# Penutup\nBersihkan mesin.';

const everyUnit = (permissions: string[]) => [unit(BU.stock, permissions), unit(BU.client, permissions), unit(BU.kopi, permissions)];
const grant = (role: string, unitId: string | null) => ({ grant_id: VERSION_ID, role, role_name: role, scope_type: unitId === null ? ('GLOBAL' as const) : ('BUSINESS_UNIT' as const), business_unit_id: unitId });
const member = (user: { id: string; display_name: string }, role: string, unitId: string | null, permissions: string[]): Me =>
  makeMe({ user: { ...makeMe().user, ...user }, roles: [grant(role, unitId)], global_permissions: [], business_units: unitId === null ? everyUnit(permissions) : [unit(BU.kopi, permissions)] });

/** Who reads, writes and decides (policy.py), as far as these pages ask. */
export const readerMe = member(ADMIN, 'finance', null, ['knowledge.read']);
export const writerMe = member(WRITER, 'marketing_operator', BU.kopi.id, ['knowledge.read', 'knowledge.edit']);
export const adminMe = member(ADMIN, 'administrator', null, ['knowledge.read', 'knowledge.edit', 'knowledge.approve']);
export const ownerMe = member(OWNER, 'owner', null, ['knowledge.read', 'knowledge.edit', 'knowledge.approve']);

export const versionFixture = (overrides: Partial<KnowledgeVersion> = {}): KnowledgeVersion => ({
  id: VERSION_ID,
  number: 1,
  standing: 'IN_FORCE',
  title: 'Cara membuat espresso',
  source: null,
  effective_from: '2026-12-01',
  revision: 3,
  written: { by: WRITER, at: '2026-11-30T03:00:00Z' },
  writers: [WRITER],
  submitted: { by: WRITER, at: '2026-11-30T04:00:00Z' },
  returned: null,
  decided: { by: OWNER, at: '2026-11-30T05:00:00Z', own_request: false },
  ...overrides,
});
export const textFixture = (overrides: Partial<KnowledgeText> = {}): KnowledgeText => ({ ...versionFixture(), body: BODY, ...overrides });
export const draftFixture = (overrides: Partial<KnowledgeText> = {}): KnowledgeText =>
  textFixture({ id: DRAFT_ID, number: 2, standing: 'DRAFT', revision: 4, effective_from: '2027-01-05', written: { by: WRITER, at: '2026-12-30T03:00:00Z' }, submitted: null, decided: null, body: '# Takaran\nEmpat takar kopi.', ...overrides });
export const waitingFixture = (overrides: Partial<KnowledgeText> = {}): KnowledgeText =>
  draftFixture({ standing: 'WAITING', revision: 5, submitted: { by: WRITER, at: '2026-12-30T04:00:00Z' }, ...overrides });

function bare(text: KnowledgeText): KnowledgeVersion {
  const version: KnowledgeVersion & { body?: string } = { ...text };
  delete version.body;
  return version;
}
/** The document with this text in force and this draft, as the API lists both. A document counts its revisions over
 *  all of its versions: 3 is in force, a draft goes on from there. */
export const documentFixture = ({ current = textFixture(), open = null, ...overrides }: Partial<KnowledgeDocument> = {}): KnowledgeDocument => ({
  id: DOCUMENT_ID,
  business_unit_id: BU.kopi.id,
  kind: 'SOP',
  created: { by: WRITER, at: '2026-11-30T03:00:00Z' },
  retired: null,
  current,
  open,
  versions: [open, current].filter((version) => version !== null).map(bare),
  ...overrides,
});

export const rowFixture = (overrides: Partial<KnowledgeRow> = {}): KnowledgeRow => ({
  id: DOCUMENT_ID,
  business_unit_id: BU.kopi.id,
  kind: 'SOP',
  title: 'Cara membuat espresso',
  standing: 'IN_FORCE',
  effective_from: '2026-12-01',
  open: null,
  ...overrides,
});

/** Version 1 counts now; version 2 is approved and counts from the fifth of January. */
export const comingFixture = (overrides: Partial<KnowledgeText> = {}): KnowledgeText =>
  textFixture({ id: COMING_ID, number: 2, standing: 'UPCOMING', revision: 6, effective_from: '2027-01-05', body: '# Takaran\nLima takar kopi.', ...overrides });
export function withComing(open: KnowledgeText | null = null, coming: KnowledgeText = comingFixture()): KnowledgeDocument {
  return documentFixture({ open, versions: [open, coming, textFixture()].filter((version) => version !== null).map(bare) });
}
