import { vi } from 'vitest';

import type { AgentsOverview, Me, MeBusinessUnit } from '@/lib/types';

export const BU = {
  stock: { id: '11111111-1111-4111-8111-111111111111', code: 'STOCK_VIDEO', name: 'Stock Video Business' },
  client: { id: '22222222-2222-4222-8222-222222222222', code: 'CLIENT_SERVICES', name: 'Client Video Services' },
  kopi: { id: '33333333-3333-4333-8333-333333333333', code: 'KOPI_RETAIL', name: 'KOPI BUKA TUTUP' },
} as const;

const BU_PERMISSIONS = ['office.overview.read', 'tasks.read', 'tasks.create'];

/** What an Owner holds in every unit from Phase 1 on (the business-unit part of the Owner role). */
export const OWNER_BU_PERMISSIONS = [
  ...BU_PERMISSIONS,
  'tasks.update',
  'agents.read',
  'agent_runs.read',
  'agent_runs.create',
  'approvals.read',
  'approvals.decide',
];

export function unit(base: (typeof BU)[keyof typeof BU], permissions: string[] = BU_PERMISSIONS): MeBusinessUnit {
  return { ...base, permissions: [...permissions] };
}

export function makeMe(overrides: Partial<Me> = {}): Me {
  return {
    user: { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', email: 'owner@kbt.test', display_name: 'Owner Demo', status: 'ACTIVE' },
    session: {
      id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
      mfa_authenticated: true,
      auth_time: '2026-01-01T00:00:00Z',
      expires_at: '2026-01-01T12:00:00Z',
      idle_expires_at: '2026-01-01T00:30:00Z',
    },
    csrf_token: 'csrf-test-token',
    roles: [],
    global_permissions: ['users.read', 'users.manage', 'roles.assign', 'roles.assign_privileged', 'audit.read'],
    business_units: [unit(BU.stock), unit(BU.client), unit(BU.kopi)],
    ...overrides,
  };
}

export function jsonResponse(body: unknown, init: { status?: number; headers?: Record<string, string> } = {}): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { 'content-type': 'application/json', ...init.headers },
  });
}

type Route = (request: { url: URL; init: RequestInit | undefined }) => Response;

/**
 * Stubs global fetch with a tiny router keyed by "METHOD /path". Unmatched
 * requests fail the test loudly instead of silently returning data.
 */
export function stubApi(routes: Record<string, Route>) {
  const calls: Array<{ method: string; url: URL; init: RequestInit | undefined }> = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost:3000');
    const method = (init?.method ?? 'GET').toUpperCase();
    calls.push({ method, url, init });
    const route = routes[`${method} ${url.pathname}`];
    if (!route) {
      throw new Error(`Unexpected request in test: ${method} ${url.pathname}${url.search}`);
    }
    return route({ url, init });
  });
  vi.stubGlobal('fetch', fetchMock);
  return { fetchMock, calls };
}

/** The overview's agents section with nothing going on: one idle orchestrator, a live worker. */
export function agentsOverview(overrides: Partial<AgentsOverview> = {}): AgentsOverview {
  return {
    enabled: true,
    paused_reason: null,
    phase: 1,
    pending_approvals: 0,
    roster: [
      {
        key: 'orchestrator',
        name: 'AI Orchestrator',
        enabled: true,
        state: 'IDLE',
        active_runs: 0,
        waiting_approval_runs: 0,
        last_run_status: null,
        last_run_at: null,
      },
    ],
    runs_by_status: {},
    worker: { alive: true, last_seen_at: '2026-01-01T00:00:00Z', provider: 'scripted' },
    ...overrides,
  };
}

export const NO_NOTIFICATIONS = { unread_count: 0, pending_approvals: 0 };
