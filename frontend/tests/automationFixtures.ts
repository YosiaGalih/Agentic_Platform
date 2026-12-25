import type { Automation, AutomationFiring, AutomationList, Me } from '@/lib/types';

import { BU, makeMe, OWNER_BU_PERMISSIONS, unit } from './fixtures';

export const automationOwner: Me = makeMe({
  global_permissions: ['agents.manage', 'agent_evals.read', 'automations.read', 'automations.activate', 'automations.stop'],
  business_units: [unit(BU.stock, OWNER_BU_PERMISSIONS), unit(BU.kopi, OWNER_BU_PERMISSIONS)],
});

/** An Administrator sees every automation and stops one; switching on is the Owner's alone. */
export const automationAdmin: Me = makeMe({
  global_permissions: ['agents.manage', 'agent_evals.read', 'automations.read', 'automations.stop'],
  business_units: [unit(BU.stock, OWNER_BU_PERMISSIONS)],
});

export const automationAuditor: Me = makeMe({
  global_permissions: ['automations.read'],
  business_units: [unit(BU.stock, ['agents.read'])],
});

export function firingFixture(overrides: Partial<AutomationFiring> = {}): AutomationFiring {
  return {
    id: '88888888-8888-4888-8888-888888888801',
    period_key: '2026-12-24',
    stage: 'TRIAL',
    status: 'SUCCEEDED',
    reason_code: null,
    task_id: null,
    run_id: null,
    recommendation_count: null,
    cost_usd: null,
    created_at: '2026-12-24T14:05:00Z',
    finished_at: '2026-12-24T14:05:00Z',
    ...overrides,
  };
}

const OFF: Automation = {
  key: 'kopi_daily_summary',
  name: 'Ringkasan harian Kopi',
  unit_code: 'KOPI_RETAIL',
  uses_ai: false,
  daily_cost_usd: null,
  stage: 'OFF',
  stage_before_suspension: null,
  suspension_reason: null,
  version: 0,
  activated_by: null,
  enabled_since: null,
  valid_until: null,
  next_at: null,
  evidence: null,
  evaluation_passed: null,
  spent_today_usd: null,
  latest: [],
};

export const kopiSummary = (overrides: Partial<Automation> = {}): Automation => ({ ...OFF, ...overrides });

export const weeklyIdeas = (overrides: Partial<Automation> = {}): Automation => ({
  ...OFF,
  key: 'stock_weekly_ideas',
  name: 'Ide stock mingguan',
  unit_code: 'STOCK_VIDEO',
  uses_ai: true,
  daily_cost_usd: '1.00000000',
  evaluation_passed: true,
  spent_today_usd: '0.00000000',
  ...overrides,
});

export const morning = (overrides: Partial<Automation> = {}): Automation => ({
  ...OFF,
  key: 'morning_recommendations',
  name: 'Rekomendasi pagi',
  ...overrides,
});

/** What a live automation carries: who answers for it, since when and until when. */
export const LIVE: Partial<Automation> = {
  stage: 'TRIAL',
  version: 3,
  activated_by: { id: '99999999-9999-4999-8999-999999999991', display_name: 'Owner Demo' },
  enabled_since: '2026-12-20T03:00:00Z',
  valid_until: '2027-03-20T03:00:00Z',
};

export function automationsFixture(items: Automation[], overrides: Partial<AutomationList> = {}): AutomationList {
  return {
    items,
    engine: { provider: 'anthropic', model_id: 'model-asli', effort: 'medium', simulated: false },
    scheduler: { alive: true, last_seen_at: '2026-12-25T03:00:00Z' },
    ...overrides,
  };
}
