import type { StockVideo, StockVideoEstimate, StockVideoFinal, StockVideoItem, StockVideoScene, StockVideoVersion } from '@/lib/types';

import { ASSET_ID, ASSET_VERSION_ID, BU } from './fixtures';
import { OPERATOR, STOCK_OPERATOR_PERMISSIONS } from './stockFixtures';

export const VIDEO_ID = '88888888-8888-4888-8888-888888888881';
export const VIDEO_VERSION_ID = '88888888-8888-4888-8888-888888888882';
export const FINAL_ID = '88888888-8888-4888-8888-888888888884';
export const NEXT_VERSION_ID = '88888888-8888-4888-8888-888888888883';

export const VIDEO_OPERATOR_PERMISSIONS = [...STOCK_OPERATOR_PERMISSIONS, 'stock.videos.generate'];

export const sceneFixture = (position: number, overrides: Partial<StockVideoScene> = {}): StockVideoScene => ({
  position,
  state: 'WRITTEN',
  description: `Uraian adegan ${position}`,
  seconds: 4,
  action: 'TAMBAH',
  source_position: null,
  ...overrides,
});

export function videoVersionFixture(overrides: Partial<StockVideoVersion> = {}): StockVideoVersion {
  return {
    id: VIDEO_VERSION_ID,
    number: 1,
    base_number: null,
    instruction: null,
    instruction_scene: null,
    status: 'READY',
    failure_code: null,
    failure_message: null,
    can_cancel: false,
    can_retry: false,
    can_revise: true,
    can_finalize: true,
    can_redraw: false,
    file_removed: false,
    renderer: 'skia-1',
    simulated: false,
    scenes: [sceneFixture(1), sceneFixture(2), sceneFixture(3)],
    notes: [],
    review: 'DONE',
    omitted: null,
    cost_usd: '1.23450000',
    limit_usd: '5.00000000',
    may_reach_usd: null,
    duration_seconds: 12,
    size_bytes: 1_500_000,
    requested_by: OPERATOR,
    created_at: '2026-12-31T05:00:00Z',
    finished_at: '2026-12-31T05:12:00Z',
    ...overrides,
  };
}

export const runningVersion = (overrides: Partial<StockVideoVersion> = {}) =>
  videoVersionFixture({
    status: 'WRITING',
    can_cancel: true,
    can_revise: false,
    can_finalize: false,
    renderer: null,
    scenes: [sceneFixture(1), sceneFixture(2, { state: 'WRITING' }), sceneFixture(3, { state: 'WAITING' })],
    review: 'PENDING',
    duration_seconds: null,
    size_bytes: null,
    finished_at: null,
    ...overrides,
  });

export function videoFixture(overrides: Partial<StockVideo> = {}): StockVideo {
  return {
    id: VIDEO_ID,
    business_unit_id: BU.stock.id,
    title: 'Es kopi susu pagi',
    script: 'Matahari terbit di kebun. Biji kopi jatuh ke cangkir!',
    purpose: 'SOCIAL',
    format: 'vertical',
    seconds: null,
    status: 'REVIEW',
    ai_paused: false,
    can_reopen: false,
    created_by: OPERATOR,
    created_at: '2026-12-31T05:00:00Z',
    updated_at: '2026-12-31T05:12:00Z',
    finals: [],
    versions: [videoVersionFixture()],
    ...overrides,
  };
}

export const finalFixture = (overrides: Partial<StockVideoFinal> = {}): StockVideoFinal => ({
  id: FINAL_ID,
  version_id: VIDEO_VERSION_ID,
  version_number: 1,
  simulated: false,
  status: 'DONE',
  failure_code: null,
  failure_message: null,
  asset_id: ASSET_ID,
  asset_version_id: ASSET_VERSION_ID,
  asset_row_version: 1,
  rights_status: 'UNCONFIRMED',
  archived: false,
  stock_item_id: null,
  music_asset_id: null,
  music_title: null,
  requested_by: OPERATOR,
  created_at: '2026-12-31T05:20:00Z',
  finished_at: '2026-12-31T05:21:00Z',
  ...overrides,
});

/** A video that is final: nothing is started from its versions until it is opened again. */
export const finalVideo = (overrides: Partial<StockVideo> = {}): StockVideo =>
  videoFixture({
    status: 'FINAL',
    can_reopen: true,
    finals: [finalFixture()],
    versions: [videoVersionFixture({ can_revise: false, can_finalize: false })],
    ...overrides,
  });

export const videoItemFixture = (overrides: Partial<StockVideoItem> = {}): StockVideoItem => ({
  id: VIDEO_ID,
  business_unit_id: BU.stock.id,
  title: 'Es kopi susu pagi',
  purpose: 'SOCIAL',
  format: 'vertical',
  status: 'REVIEW',
  created_by: OPERATOR,
  created_at: '2026-12-31T05:00:00Z',
  updated_at: '2026-12-31T05:12:00Z',
  latest: { id: VIDEO_VERSION_ID, number: 1, status: 'READY', failure_code: null },
  ...overrides,
});

export const estimateFixture = (overrides: Partial<StockVideoEstimate> = {}): StockVideoEstimate => ({
  low_usd: '1.00000000',
  high_usd: '2.50000000',
  basis: 'TABLE',
  version_limit_usd: '5.00000000',
  daily_limit_usd: '8.00000000',
  spent_today_usd: '1.23456000',
  ...overrides,
});
