import type { StockChecklist, StockIdea, StockItemDetail, StockMetadataVersion, StockPlatform, Task } from '@/lib/types';

import { BU } from './fixtures';

export const IDEA_ID = '77777777-7777-4777-8777-777777777771';
export const ITEM_ID = '77777777-7777-4777-8777-777777777772';
export const ASSET_VERSION_ID = '77777777-7777-4777-8777-777777777773';
export const STOCK_ASSET_ID = '77777777-7777-4777-8777-777777777774';
export const HUMAN_VERSION_ID = '77777777-7777-4777-8777-777777777775';
export const AGENT_VERSION_ID = '77777777-7777-4777-8777-777777777776';
export const RUN_ID = '77777777-7777-4777-8777-777777777777';

/** What a Stock Operator holds in the STOCK_VIDEO unit (backend policy.py: operator, media producer, stock worker). */
export const STOCK_OPERATOR_PERMISSIONS = [
  'office.overview.read',
  'tasks.read',
  'tasks.create',
  'assets.read',
  'assets.upload',
  'assets.archive',
  'assets.download_original',
  'creative.read',
  'creative.edit',
  'stock.read',
  'stock.edit',
  'stock.royalties.read',
  'stock.royalties.import',
];
export const STOCK_VIEWER_PERMISSIONS = ['office.overview.read', 'tasks.read', 'assets.read', 'stock.read', 'stock.royalties.read'];

const OPERATOR = { id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', display_name: 'Operator Stock' };

export function ideaFixture(overrides: Partial<StockIdea> = {}): StockIdea {
  return {
    id: IDEA_ID,
    business_unit_id: BU.stock.id,
    title: 'Uap kopi pagi',
    concept: 'Close-up uap kopi di cangkir putih saat matahari pagi.',
    shot_notes: null,
    keywords_seed: ['kopi', 'uap'],
    target_platforms: ['adobe_stock'],
    priority: 'MEDIUM',
    status: 'ACCEPTED',
    source: 'HUMAN',
    rationale: null,
    task_id: null,
    created_by: OPERATOR,
    created_by_run_id: null,
    created_at: '2026-12-01T08:00:00Z',
    updated_at: '2026-12-01T08:00:00Z',
    version: 1,
    ...overrides,
  };
}

export function itemFixture(overrides: Partial<StockItemDetail> = {}): StockItemDetail {
  return {
    id: ITEM_ID,
    business_unit_id: BU.stock.id,
    asset_id: STOCK_ASSET_ID,
    asset_title: 'Uap kopi',
    asset_version_id: ASSET_VERSION_ID,
    asset_version_number: 1,
    origin: 'UPLOAD',
    project_id: null,
    idea_id: IDEA_ID,
    task_id: null,
    status: 'ACTIVE',
    technical: {
      duration_seconds: 12.5,
      width: 1920,
      height: 1080,
      fps: 29.97,
      video_codec: 'h264',
      has_audio: false,
      hdr: false,
      size_bytes: 12_000_000,
      extension: 'mp4',
    },
    content: {
      has_identifiable_people: null,
      has_identifiable_property: null,
      release_names: [],
      content_note: null,
      ai_generated: false,
      ai_generated_derived: false,
      ai_tool: null,
      updated_by: null,
      updated_at: null,
    },
    current_metadata_version_id: null,
    created_by: OPERATOR,
    created_at: '2026-12-02T08:00:00Z',
    updated_at: '2026-12-02T08:00:00Z',
    archived_at: null,
    archived_by: null,
    version: 1,
    rights_blocks: [],
    timeline: [
      { at: '2026-12-01T08:00:00Z', event: 'IDEA_CREATED', by: OPERATOR, ref_id: IDEA_ID, params: {} },
      { at: '2026-12-02T08:00:00Z', event: 'ITEM_CREATED', by: OPERATOR, ref_id: ITEM_ID, params: {} },
    ],
    ...overrides,
  };
}

export function metadataFixture(overrides: Partial<StockMetadataVersion> = {}): StockMetadataVersion {
  return {
    id: HUMAN_VERSION_ID,
    business_unit_id: BU.stock.id,
    item_id: ITEM_ID,
    version_number: 1,
    title: 'Uap kopi di cangkir putih',
    description: 'Uap naik dari cangkir kopi panas di pagi hari.',
    keywords: ['kopi', 'uap', 'pagi'],
    categories: { adobe_stock: ['Food'] },
    content_hash: 'a'.repeat(64),
    author: 'PERSON',
    created_by: OPERATOR,
    created_by_run_id: null,
    adopted_from_id: null,
    created_at: '2026-12-02T09:00:00Z',
    current: true,
    ...overrides,
  };
}

export function checklistFixture(overrides: Partial<StockChecklist> = {}): StockChecklist {
  return {
    platform_key: 'adobe_stock',
    rule_set_version: 'adobe_stock.video.2026-12-20',
    verified_at: '2026-12-20',
    metadata_version_id: HUMAN_VERSION_ID,
    passed: true,
    attestations_required: ['NOT_UPSCALED'],
    disclaimer: 'Checklist lulus tidak menjamin diterima marketplace.',
    rules_stale: false,
    items: [
      { code: 'RESOLUTION', kind: 'AUTO', result: 'PASS', message_id: 'RESOLUTION.ok', message: 'Resolusi 1920x1080 diterima.', params: { width: 1920, height: 1080 } },
      { code: 'NOT_UPSCALED', kind: 'ATTEST', result: 'ATTEST_REQUIRED', message_id: 'NOT_UPSCALED.required', message: 'x', params: {} },
    ],
    ...overrides,
  };
}

export function platformFixture(overrides: Partial<StockPlatform> = {}): StockPlatform {
  return {
    platform_key: 'adobe_stock',
    enabled: false,
    enableable: true,
    rule_set_version: 'adobe_stock.video.2026-12-20',
    verified_at: '2026-12-20',
    stale: false,
    updated_by: null,
    updated_at: null,
    ...overrides,
  };
}

export const TASK_ID = '99999999-9999-4999-8999-999999999991';

export function taskFixture(overrides: Partial<Task> = {}): Task {
  return {
    id: TASK_ID,
    business_unit_id: BU.stock.id,
    title: 'Siapkan klip kopi pagi',
    description: null,
    task_type: 'GENERAL',
    status: 'IN_PROGRESS',
    priority: 3,
    requested_by: OPERATOR,
    due_at: null,
    created_at: '2026-12-19T08:00:00Z',
    updated_at: '2026-12-19T08:00:00Z',
    version: 1,
    assigned_agent_key: null,
    parent_task_id: null,
    ...overrides,
  };
}
