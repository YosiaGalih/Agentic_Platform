import type { Post, PostFile, PostRow } from '@/lib/types';

import { ASSET_ID, ASSET_VERSION_ID, BU } from './fixtures';

export const POST_ID = '88888888-8888-4888-8888-888888888881';
export const MARKETER = { id: '11111111-1111-4111-8111-111111111118', display_name: 'Kopi Marketing Demo' };
/** What the marketing operator of the coffee shop holds (policy.py). */
export const MARKETER_PERMISSIONS = ['assets.read', 'creative.read', 'marketing.read', 'marketing.edit', 'kopi.catalog.read'];

export const photoFile = (overrides: Partial<PostFile> = {}): PostFile => ({
  position: 1,
  asset_id: ASSET_ID,
  asset_version_id: ASSET_VERSION_ID,
  title: 'Gelas kopi susu',
  kind: 'PHOTO',
  width: 1080,
  height: 1350,
  blocks: [],
  copy_status: 'READY',
  outdated: false,
  ...overrides,
});

export const postRow = (overrides: Partial<PostRow> = {}): PostRow => ({
  id: POST_ID,
  business_unit_id: BU.kopi.id,
  state: 'DRAFT',
  missed: false,
  title: 'Kopi susu sore',
  platform: 'instagram',
  account_name: '@kopibukatutup',
  planned_at: '2026-12-31T10:00:00Z',
  file_count: 1,
  kind: 'PHOTO',
  publication_id: null,
  post_url: null,
  blocked: false,
  needs_takedown: false,
  updated_at: '2026-12-30T03:00:00Z',
  version: 1,
  ...overrides,
});

export const postFixture = (overrides: Partial<Post> = {}): Post => ({
  id: POST_ID,
  business_unit_id: BU.kopi.id,
  state: 'DRAFT',
  missed: false,
  title: 'Kopi susu sore',
  note: null,
  platform: 'instagram',
  account_name: '@kopibukatutup',
  planned_at: '2026-12-31T10:00:00Z',
  product: null,
  caption: 'Sore-sore enaknya kopi susu, {{harga:KOPI_SUSU}} saja.',
  hashtags: ['kopisusu'],
  visibility: 'PUBLIC',
  text: 'Sore-sore enaknya kopi susu, Rp 18.000 saja.\n\n#kopisusu',
  text_problem: null,
  prices: [{ code: 'KOPI_SUSU', amount: '18000' }],
  files: [photoFile()],
  copied_from_id: null,
  publications: [],
  created_by: MARKETER,
  updated_by: MARKETER,
  created_at: '2026-12-30T02:00:00Z',
  updated_at: '2026-12-30T03:00:00Z',
  version: 1,
  ...overrides,
});
