import type { StockVideo, StockVideoEstimate, StockVideoItem, StockVideoScene, StockVideoVersion } from '@/lib/types';

import { BU } from './fixtures';
import { OPERATOR, STOCK_OPERATOR_PERMISSIONS } from './stockFixtures';

export const VIDEO_ID = '88888888-8888-4888-8888-888888888881';
export const VIDEO_VERSION_ID = '88888888-8888-4888-8888-888888888882';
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
    simulated: false,
    scenes: [sceneFixture(1), sceneFixture(2), sceneFixture(3)],
    notes: [],
    review: 'DONE',
    omitted: null,
    cost_usd: '1.23450000',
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
    created_by: OPERATOR,
    created_at: '2026-12-31T05:00:00Z',
    updated_at: '2026-12-31T05:12:00Z',
    versions: [videoVersionFixture()],
    ...overrides,
  };
}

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
