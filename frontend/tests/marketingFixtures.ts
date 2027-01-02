import type { Campaign, CampaignCost, CampaignRow, Post, PostFile, PostRow, Reading } from '@/lib/types';

import { ASSET_ID, ASSET_VERSION_ID, BU } from './fixtures';

export const POST_ID = '88888888-8888-4888-8888-888888888881';
export const MARKETER = { id: '11111111-1111-4111-8111-111111111118', display_name: 'Kopi Marketing Demo' };
/** What the marketing operator of the coffee shop holds (policy.py). */
export const MARKETER_PERMISSIONS = ['assets.read', 'creative.read', 'marketing.read', 'marketing.edit', 'marketing.costs.read', 'marketing.costs.record', 'kopi.catalog.read'];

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
  copy_error: null,
  outdated: false,
  ...overrides,
});

export const postRow = (overrides: Partial<PostRow> = {}): PostRow => ({
  id: POST_ID,
  business_unit_id: BU.kopi.id,
  state: 'DRAFT',
  missed: false,
  title: 'Kopi susu sore',
  idea: null,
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
  campaign: null,
  metrics: [],
  publications: [],
  written_by_ai: false,
  agent_run_id: null,
  claims: [],
  created_by: MARKETER,
  updated_by: MARKETER,
  created_at: '2026-12-30T02:00:00Z',
  updated_at: '2026-12-30T03:00:00Z',
  version: 1,
  ...overrides,
});

export const CAMPAIGN_ID = '77777777-7777-4777-8777-777777777771';
export const COST_ID = '77777777-7777-4777-8777-777777777772';

export const reading = (overrides: Partial<Reading> = {}): Reading => ({
  read_on: '2026-12-31',
  views: 1200,
  likes: 90,
  comments: null,
  shares: null,
  clicks: 0,
  recorded_by: MARKETER,
  recorded_at: '2026-12-31T04:00:00Z',
  ...overrides,
});

export const campaignRow = (overrides: Partial<CampaignRow> = {}): CampaignRow => ({
  id: CAMPAIGN_ID,
  business_unit_id: BU.kopi.id,
  name: 'Tahun baru di kedai',
  goal: 'Lebih banyak orang datang sore hari',
  starts_on: '2026-12-28',
  ends_on: '2027-01-10',
  phase: 'RUNNING',
  archived: false,
  post_count: 2,
  planned_cost: '500000',
  spent: '150000',
  waiting: '0',
  version: 1,
  ...overrides,
});

export const campaignFixture = (overrides: Partial<Campaign> = {}): Campaign => ({
  ...campaignRow(),
  promo: null,
  posts: [],
  numbers: { views: null, likes: null, comments: null, shares: null, clicks: null, posts_online: 0, posts_with_numbers: 0, posts_counted: { views: 0, likes: 0, comments: 0, shares: 0, clicks: 0 } },
  posts_truncated: false,
  sales: null,
  created_by: MARKETER,
  updated_by: MARKETER,
  created_at: '2026-12-28T02:00:00Z',
  updated_at: '2026-12-28T02:00:00Z',
  ...overrides,
});

export const costFixture = (overrides: Partial<CampaignCost> = {}): CampaignCost => ({
  id: COST_ID,
  campaign_id: CAMPAIGN_ID,
  kind: 'IKLAN',
  spent_on: '2026-12-29',
  amount: '150000',
  status: 'BOOKED',
  approval_required: false,
  note: null,
  recorded_by: MARKETER,
  recorded_at: '2026-12-29T04:00:00Z',
  reversal: null,
  ...overrides,
});
