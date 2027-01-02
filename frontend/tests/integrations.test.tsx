import { render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { IntegrationsView } from '@/components/settings/IntegrationsView';
import { INTEGRATION_KEYS, STATE_CHIPS } from '@/lib/integrationFormat';
import { openPaths } from '@/lib/nav';
import type { Integration } from '@/lib/types';

import { BU, jsonResponse, makeMe, stubApi, unit } from './fixtures';
import { schemaEnum, schemaErrors } from './openapiSchema';

const session = vi.hoisted(() => ({ me: null as unknown }));
vi.mock('@/lib/session', () => ({ useMe: () => session.me }));

const manual = (key: Integration['key'], more: Partial<Integration> = {}): Integration => ({ key, state: 'MANUAL', model_id: null, last_answer_at: null, ...more });
const all = (more: Partial<Integration>[]) => ({ items: INTEGRATION_KEYS.map((key) => manual(key, more.find((one) => one.key === key))) });

function show(body: unknown, permissions = ['agent_usage.read']) {
  session.me = makeMe({ global_permissions: permissions, business_units: [unit(BU.kopi, ['tasks.read'])] });
  const api = stubApi({ 'GET /api/v1/integrations': () => jsonResponse(body) });
  render(<IntegrationsView />);
  return api;
}
const card = async (name: string) => within(await screen.findByRole('article', { name }));

afterEach(() => vi.unstubAllGlobals());

it('has words for every service the API can name', () => {
  expect(schemaEnum('IntegrationKey')).toEqual(INTEGRATION_KEYS);
  expect([...schemaEnum('State')].sort()).toEqual(Object.keys(STATE_CHIPS).sort());
  expect(schemaErrors('IntegrationList', all([]))).toEqual([]);
});

it('says what is simulated, what people do, and what a real connection needs', async () => {
  show(all([{ key: 'CLAUDE', state: 'SIMULATED' }, { key: 'LOGIN', state: 'SIMULATED' }]));
  const claude = await card('AI (Claude)');
  expect(claude.getByText('Simulasi')).toBeInTheDocument();
  expect(claude.getByText(/Kunci API Anthropic/)).toBeInTheDocument();
  expect((await card('Login')).getByText(/siapa pun yang bisa membuka aplikasi ini bisa masuk sebagai siapa pun/)).toBeInTheDocument();
  const tiktok = await card('TikTok');
  expect(tiktok.getByText('Dengan tangan')).toBeInTheDocument();
  expect(tiktok.getByText(/diunggah sendiri/)).toBeInTheDocument();
  expect(tiktok.getByText(/lolos audit/)).toBeInTheDocument();
  expect(screen.queryByRole('textbox')).toBeNull(); // nowhere to type a key
});

it('shows a connected AI with its model and its last answer, and what is not known as not known', async () => {
  show(all([{ key: 'CLAUDE', state: 'CONNECTED', model_id: 'claude-example-1', last_answer_at: '2026-12-31T05:00:00Z' }, { key: 'LOGIN', state: 'CONNECTED' }]));
  const claude = await card('AI (Claude)');
  expect(claude.getByText('Tersambung')).toBeInTheDocument();
  expect(claude.getByText(/Model claude-example-1\. Terakhir menjawab/)).toBeInTheDocument();
  expect(claude.queryByText(/Kunci API Anthropic/)).toBeNull(); // nothing left to do
});

it.each([
  ['never answered', null, /Model claude-example-1 terpasang, tetapi belum pernah menjawab/],
  ['stopped answering', '2026-12-31T05:00:00Z', /Panggilan terakhir ke model claude-example-1 tidak dijawab\. Terakhir menjawab .*periksa kunci dan saldonya/],
])('does not call an AI connected that %s', async (_, last_answer_at, said) => {
  show(all([{ key: 'CLAUDE', state: 'UNPROVEN', model_id: 'claude-example-1', last_answer_at }]));
  const claude = await card('AI (Claude)');
  expect(claude.getByText('Belum terbukti')).toBeInTheDocument();
  expect(claude.getByText(said)).toBeInTheDocument();
  expect(claude.queryByText('Untuk menyambungkannya:')).toBeNull(); // the key is there; it has to be checked
});

it('says it does not know when no worker reports', async () => {
  show(all([{ key: 'CLAUDE', state: 'UNKNOWN' }]));
  const claude = await card('AI (Claude)');
  expect(claude.getByText('Tidak diketahui')).toBeInTheDocument();
  expect(claude.getByText(/Pekerja AI tidak melapor/)).toBeInTheDocument();
  expect(claude.queryByText('Untuk menyambungkannya:')).toBeNull(); // a worker has to run, not a new connection
});

it('is in the settings of those who may read it, and nobody else asks the API', () => {
  const api = show(all([]), []);
  expect(screen.getByText('Akses ditolak')).toBeInTheDocument();
  expect(api.calls).toEqual([]);
  const opens = (permissions: string[]) => openPaths(makeMe({ global_permissions: permissions })).has('/settings/integrations');
  expect(opens(['agent_usage.read'])).toBe(true);
  expect(opens([])).toBe(false);
});
