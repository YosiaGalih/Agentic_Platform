import { vi } from 'vitest';

import type { AgentsOverview, Asset, AssetVersion, CreativeProject, Me, MeBusinessUnit, SignedUrl } from '@/lib/types';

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
    ai_installed: true,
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

type Route = (request: { url: URL; init: RequestInit | undefined }) => Response | Promise<Response>;

/**
 * Requests no route matched during the current test. The fetch stub throws for them, but a component may
 * swallow that error (a background refresh does), so tests/setup.ts fails the test after the fact.
 */
export const unmatchedRequests: string[] = [];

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
      const request = `${method} ${url.pathname}${url.search}`;
      unmatchedRequests.push(request);
      throw new Error(`Unexpected request in test: ${request}`);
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

/** What a creative or stock operator holds in their unit (policy.py `_MEDIA_PRODUCER`). */
export const MEDIA_PRODUCER_PERMISSIONS = [
  'assets.read',
  'assets.upload',
  'assets.archive',
  'assets.download_original',
  'creative.read',
  'creative.edit',
];

/** What a marketing operator or auditor holds (policy.py `_MEDIA_VIEWER`). */
export const MEDIA_VIEWER_PERMISSIONS = ['assets.read', 'creative.read'];

export const ASSET_ID = '66666666-6666-4666-8666-666666666666';
export const ASSET_VERSION_ID = '77777777-7777-4777-8777-777777777777';

/** A signed same-origin storage URL as the API returns it. */
export function signed(path: string): SignedUrl {
  return {
    url: `http://localhost:3000/kbt-media/${path}?X-Amz-Expires=300&X-Amz-Signature=abc`,
    expires_at: '2026-01-01T00:05:00Z',
    expires_in_seconds: 300,
  };
}

export function assetVersion(overrides: Partial<AssetVersion> = {}): AssetVersion {
  return {
    id: ASSET_VERSION_ID,
    version_number: 1,
    scan_status: 'CLEAN',
    reason_code: null,
    mime_type: 'video/mp4',
    size_bytes: 55_206,
    created_at: '2026-01-01T00:00:00Z',
    processed_at: '2026-01-01T00:00:05Z',
    duration_seconds: 2.021,
    display_width: 320,
    display_height: 240,
    has_audio: true,
    warnings: [],
    ...overrides,
  };
}

/** A ready video in Client Video Services, uploaded by the creative operator. */
export function assetFixture(overrides: Partial<Asset> = {}): Asset {
  return {
    id: ASSET_ID,
    business_unit_id: BU.client.id,
    kind: 'VIDEO',
    title: 'Pagi di kebun',
    description: null,
    tags: [],
    status: 'READY',
    source: 'OWN',
    license_note: null,
    rights_status: 'UNCONFIRMED',
    rights_decided_by: null,
    rights_decided_at: null,
    rights_note: null,
    bound_project_id: null,
    original_filename: 'Pagi di kebun.mp4',
    created_by: { id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', display_name: 'Client Creative Demo' },
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:05Z',
    archived_at: null,
    version: 2,
    latest_version: assetVersion(),
    thumbnail: signed('thumb.jpg'),
    ...overrides,
  };
}

export const PROJECT_ID = '44444444-4444-4444-8444-444444444444';

/** The client creative operator, who edits creative projects in Client Video Services. */
export const CLIENT_CREATIVE: Me['user'] = {
  id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
  email: 'client@kbt.test',
  display_name: 'Client Creative Demo',
  status: 'ACTIVE',
};

/** A creative project in Client Video Services, still a draft. */
export function projectFixture(overrides: Partial<CreativeProject> = {}): CreativeProject {
  return {
    id: PROJECT_ID,
    business_unit_id: BU.client.id,
    title: 'Video profil kebun kopi',
    description: null,
    status: 'DRAFT',
    task_id: null,
    revision_round: 0,
    approved_brief_id: null,
    approved_version_id: null,
    output_asset_id: null,
    created_by: { id: CLIENT_CREATIVE.id, display_name: CLIENT_CREATIVE.display_name },
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    version: 1,
    ...overrides,
  };
}
