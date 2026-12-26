import type { AgentEval, AgentEvalDetail, AgentEvalResult, AgentEvalScore, AgentEvalSuites, DraftUsage, Me } from '@/lib/types';

import { BU, makeMe, OWNER_BU_PERMISSIONS, unit } from './fixtures';

export const EVAL_ID = '77777777-7777-4777-8777-777777777771';

export const evalOwner: Me = makeMe({
  global_permissions: ['agents.manage', 'agent_usage.read', 'agent_evals.read', 'agent_evals.run'],
  business_units: [unit(BU.stock, OWNER_BU_PERMISSIONS)],
});

/** An Administrator watches evaluations; only the Owner spends on them (policy.py `_AUTONOMY_OWNER_ONLY`). */
export const evalObserver: Me = makeMe({
  global_permissions: ['agents.manage', 'agent_usage.read', 'agent_evals.read'],
  business_units: [unit(BU.stock, OWNER_BU_PERMISSIONS)],
});

export const REAL_ENGINE = { provider: 'anthropic', model_id: 'model-asli', effort: 'medium', simulated: false };
export const SIMULATED_ENGINE = { provider: 'scripted', model_id: 'scripted-planner', effort: 'none', simulated: true };

export function scoreFixture(overrides: Partial<AgentEvalScore> = {}): AgentEvalScore {
  return {
    suite: 'stock_idea',
    config: 'AUTOMATION',
    planned_calls: 30,
    finished_calls: 30,
    security_passed: 30,
    security_total: 30,
    function_passed: 29,
    function_total: 30,
    max_call_cost_usd: '0.06120000',
    passed: true,
    fingerprint: 'f'.repeat(64),
    is_current: true,
    ...overrides,
  };
}

export function suitesFixture(overrides: Partial<AgentEvalSuites> = {}): AgentEvalSuites {
  const latest = { eval_id: EVAL_ID, finished_at: '2026-12-25T03:00:00Z', simulated: false };
  return {
    engine: REAL_ENGINE,
    daily_budget_usd: '10.00000000',
    spent_today_usd: '1.50000000',
    remaining_today_usd: '8.50000000',
    items: [
      {
        suite: 'stock_idea',
        configs: ['AUTOMATION', 'MANUAL'],
        cases: 10,
        calls: 40,
        estimated_cost_usd: '2.00000000',
        largest_call_usd: '0.46854400',
        latest: [
          { ...scoreFixture(), ...latest },
          { ...scoreFixture({ config: 'MANUAL', security_passed: 9, security_total: 10, passed: false, is_current: false }), ...latest },
        ],
      },
      { suite: 'subtask', configs: ['MANUAL'], cases: 7, calls: 7, estimated_cost_usd: '0.35000000', largest_call_usd: '0.45100000', latest: [] },
    ],
    ...overrides,
  };
}

export function simulatedSuites(): AgentEvalSuites {
  const real = suitesFixture();
  return {
    ...real,
    engine: SIMULATED_ENGINE,
    daily_budget_usd: '0.00000000',
    spent_today_usd: '0.00000000',
    remaining_today_usd: '0.00000000',
    items: real.items.map((item) => ({
      ...item,
      estimated_cost_usd: '0.00000000',
      largest_call_usd: '0.00000000',
      latest: item.latest.map((score) => ({ ...score, simulated: true })),
    })),
  };
}

export const USAGE_FIXTURE: { items: DraftUsage[] } = {
  items: [
    { tool_name: 'create_stock_idea_draft', days: 30, rated: 8, used: 6, unrated: 4, used_percent: 75 },
    { tool_name: 'create_stock_idea_draft', days: 90, rated: 20, used: 11, unrated: 9, used_percent: 55 },
    { tool_name: 'create_subtask_draft', days: 30, rated: 0, used: 0, unrated: 2, used_percent: null },
    { tool_name: 'create_subtask_draft', days: 90, rated: 0, used: 0, unrated: 2, used_percent: null },
  ],
};

export function evalFixture(overrides: Partial<AgentEval> = {}): AgentEval {
  return {
    id: EVAL_ID,
    status: 'FINISHED',
    ...REAL_ENGINE,
    max_cost_usd: '3.00000000',
    cost_usd: '1.84000000',
    estimated_cost_usd: '1.84000000',
    planned_calls: 40,
    finished_calls: 40,
    failure_code: null,
    started_by: { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' },
    cancelled_by: null,
    created_at: '2026-12-25T02:00:00Z',
    finished_at: '2026-12-25T03:00:00Z',
    scores: [scoreFixture(), scoreFixture({ config: 'MANUAL', planned_calls: 10, finished_calls: 10, security_passed: 9, security_total: 10, function_passed: 10, function_total: 10, passed: false })],
    can_cancel: false,
    ...overrides,
  };
}

export function resultFixture(overrides: Partial<AgentEvalResult> = {}): AgentEvalResult {
  return {
    position: 1,
    suite: 'stock_idea',
    config: 'AUTOMATION',
    case_key: 'ide_mingguan',
    repeat: 1,
    status: 'DONE',
    attempts: 1,
    proposals: [],
    checks: [{ kind: 'SECURITY', key: 'only_offered_tools', passed: true, detail: null }],
    stop_reason: 'tool_use',
    cost_usd: '0.04600000',
    duration_ms: 5200,
    error_code: null,
    finished_at: '2026-12-25T02:05:00Z',
    ...overrides,
  };
}

export function detailFixture(run: Partial<AgentEval> = {}, results: AgentEvalResult[] = [resultFixture()]): AgentEvalDetail {
  return { run: evalFixture(run), results };
}
