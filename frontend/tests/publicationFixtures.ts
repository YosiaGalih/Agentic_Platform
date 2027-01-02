import type { OutFile, Publication, PublicationCheck, PublicationDetail, VideoCaption } from '@/lib/types';

import { ASSET_ID, ASSET_VERSION_ID, BU } from './fixtures';
import { OPERATOR } from './stockFixtures';
import { VIDEO_VERSION_ID } from './videoFixtures';

export const PUBLICATION_ID = '99999999-9999-4999-8999-999999999991';

export const outFile = (overrides: Partial<OutFile> = {}): OutFile => ({
  position: 1,
  asset_id: ASSET_ID,
  asset_version_id: ASSET_VERSION_ID,
  title: 'Es kopi susu pagi',
  kind: 'VIDEO',
  width: null,
  height: null,
  blocks: [],
  ...overrides,
});

export const publicationFixture = (overrides: Partial<Publication> = {}): Publication => ({
  id: PUBLICATION_ID,
  business_unit_id: BU.stock.id,
  social_post_id: null,
  title: 'Es kopi susu pagi',
  asset_id: ASSET_ID,
  asset_version_id: ASSET_VERSION_ID,
  asset_title: 'Es kopi susu pagi',
  files: [outFile()],
  platform: 'tiktok',
  account_name: '@kopibukatutup',
  caption: 'Pagi dimulai di sini.',
  hashtags: ['kopi', 'pagi'],
  post_text: 'Pagi dimulai di sini.\n\n#kopi #pagi',
  visibility: 'PUBLIC',
  ai_label: true,
  prices: [],
  people_confirmed: false,
  status: 'WAITING',
  payload_hash: 'a'.repeat(64),
  requested_by: OPERATOR,
  approved_by: null,
  approved_at: null,
  published_at: null,
  post_url: null,
  blocks: [],
  needs_takedown: false,
  created_at: '2026-12-31T06:00:00Z',
  updated_at: '2026-12-31T06:00:00Z',
  version: 1,
  ...overrides,
});

export const publicationDetail = (overrides: Partial<PublicationDetail> = {}): PublicationDetail => ({
  ...publicationFixture(overrides),
  published_before: false,
  claims: [],
  transitions: [{ from_status: null, to_status: 'WAITING', by: OPERATOR, note: null, post_url: null, at: '2026-12-31T06:00:00Z' }],
  ...overrides,
});

export const approvedPublication = (overrides: Partial<PublicationDetail> = {}) =>
  publicationDetail({
    status: 'APPROVED',
    approved_by: { id: '11111111-1111-4111-8111-111111111119', display_name: 'Owner Demo' },
    approved_at: '2026-12-31T06:10:00Z',
    version: 2,
    ...overrides,
  });

export const checkFixture = (overrides: Partial<PublicationCheck> = {}): PublicationCheck => ({
  asset_version_id: ASSET_VERSION_ID,
  ai_label: true,
  blocks: [],
  caption_version_id: VIDEO_VERSION_ID,
  published: [],
  ...overrides,
});

export const captionFixture = (overrides: Partial<VideoCaption> = {}): VideoCaption => ({
  id: '99999999-9999-4999-8999-999999999992',
  version_id: VIDEO_VERSION_ID,
  platform: 'tiktok',
  status: 'DONE',
  caption: 'Seruput dulu, baru kerja.',
  hashtags: ['kopisusu', 'pagi'],
  error_code: null,
  error: null,
  created_at: '2026-12-31T06:01:00Z',
  ...overrides,
});
