import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { SystemAlarm } from '@/components/system/SystemAlarm';
import { SystemHealthView } from '@/components/system/SystemHealthView';
import { setCsrfToken } from '@/lib/api';
import { navigationFor } from '@/lib/nav';
import { SessionProvider } from '@/lib/session';
import type { SystemCheck, SystemHealth } from '@/lib/types';

import { jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/system',
  useSearchParams: () => new URLSearchParams(''),
}));

const HEALTH = 'GET /api/v1/system/health';
const reader = makeMe({ global_permissions: ['system.health.read'] });

const check = (overrides: Partial<SystemCheck>): SystemCheck => ({
  key: 'MEDIA_WORKER',
  group: 'LAYANAN',
  title: 'Pekerja media',
  level: 'BAIK',
  summary: 'Terakhir terlihat 20 detik lalu.',
  action: null,
  follows: false,
  ...overrides,
});
const DEAD = check({ level: 'GAWAT', summary: 'Tidak ada tanda sejak 09.10.', action: 'Nyalakan lagi pekerja media (runbook SYSTEM_HEALTH).' });
/** In trouble only because the worker above is dead. */
const FOLLOWS = check({ key: 'SCANNER', title: 'Pemindai virus', level: 'GAWAT', summary: 'Tidak diketahui.', action: 'Nyalakan pekerja media dulu.', follows: true });
const health = (level: SystemHealth['level'], ...checks: SystemCheck[]): SystemHealth => ({ checked_at: '2027-01-01T02:10:00Z', level, checks });
const WELL = health(
  'BAIK',
  check({}),
  check({ key: 'AI_WORKER', title: 'Pekerja AI', level: 'TIDAK_DIPASANG', summary: 'Belum pernah menyala.' }),
  check({ key: 'BACKUP_DATABASE', group: 'DATA', title: 'Cadangan database', summary: 'Terakhir 1 Jan 02.00.' }),
);

function show(what: React.ReactNode, answer: () => Response, me = reader) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [HEALTH]: answer,
  });
  render(
    <SessionProvider>
      <AppShell>{what}</AppShell>
    </SessionProvider>,
  );
  return api;
}
const asked = (api: ReturnType<typeof stubApi>) => api.calls.filter((call) => call.url.pathname === '/api/v1/system/health').length;

afterEach(() => setCsrfToken(null));

describe('Kesehatan Sistem', () => {
  it('reads what the API sends', () => {
    expect(schemaErrors('SystemHealthOut', health('GAWAT', DEAD, ...WELL.checks))).toEqual([]);
  });

  it('is in the menu of who may read it, and of nobody else', () => {
    const links = (me: typeof reader) => navigationFor(me).flatMap((module) => module.children ?? []).map((child) => child.href);
    expect(links(reader)).toContain('/system');
    expect(links(makeMe({ global_permissions: ['audit.read', 'privacy.manage'] }))).not.toContain('/system');
  });

  it('says which part is in trouble and what to do, and what is well in the same words', async () => {
    show(<SystemHealthView />, () => jsonResponse(health('GAWAT', DEAD, FOLLOWS, ...WELL.checks.slice(1))));

    expect(await screen.findByText('1 hal gawat. Kerjakan yang berlabel Gawat lebih dulu.')).toBeInTheDocument();
    const services = screen.getByRole('region', { name: 'Layanan' });
    const [media, scanner, ai] = within(services).getAllByRole('listitem');
    expect(media).toHaveTextContent('Pekerja media');
    expect(media).toHaveTextContent('Gawat');
    expect(media).toHaveTextContent('Yang perlu dilakukan: Nyalakan lagi pekerja media');
    expect(scanner).toHaveTextContent('Yang perlu dilakukan: Nyalakan pekerja media dulu.');
    expect(ai).toHaveTextContent('Tidak dipasang');
    expect(ai).not.toHaveTextContent('Yang perlu dilakukan');
    expect(within(screen.getByRole('region', { name: 'Data' })).getByRole('listitem')).toHaveTextContent('Baik');
    // A group without checks is no heading.
    expect(screen.queryByRole('region', { name: 'Keamanan' })).toBeNull();
  });

  it.each([
    ['BAIK', 'Semua baik.'],
    ['PERHATIAN', '1 hal perlu perhatian. Tidak ada yang gawat.'],
  ] as const)('sums up %s', async (level, words) => {
    show(<SystemHealthView />, () => jsonResponse(health(level, check({ level }))));
    expect(await screen.findByText(words)).toBeInTheDocument();
  });

  it('looks again when asked, and keeps what it knew when the office does not answer', async () => {
    const user = userEvent.setup();
    let down = false;
    const api = show(<SystemHealthView />, () =>
      down ? jsonResponse({ code: 'INTERNAL_ERROR', message: 'x', request_id: 'r' }, { status: 500 }) : jsonResponse(WELL),
    );
    expect(await screen.findByText('Semua baik.')).toBeInTheDocument();
    down = true;
    await user.click(screen.getByRole('button', { name: 'Periksa lagi' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(asked(api)).toBe(2);
    // An old "all well" is not shown as if it were now.
    expect(screen.queryByText('Semua baik.')).toBeNull();
    expect(screen.getByText('Pekerja media')).toBeInTheDocument();
    expect(screen.getByText(/Yang tampil di bawah adalah keadaan pada/)).toBeInTheDocument();
  });

  it('asks nothing for who may not read it', async () => {
    const api = show(<SystemHealthView />, () => jsonResponse(WELL), makeMe({ global_permissions: ['users.read'] }));
    expect(await screen.findByText('Akses ditolak')).toBeInTheDocument();
    expect(asked(api)).toBe(0);
  });
});

describe('The line on the home page', () => {
  it('appears when something is serious, and names it', async () => {
    show(<SystemAlarm />, () => jsonResponse(health('GAWAT', DEAD, FOLLOWS, check({ key: 'LOGIN', level: 'PERHATIAN', title: 'Login' }))));
    const alarm = await screen.findByRole('alert');
    expect(alarm).toHaveTextContent('Sistem bermasalah: Pekerja media.');
    expect(alarm).not.toHaveTextContent('Login');
    expect(within(alarm).getByRole('link', { name: 'Lihat Kesehatan Sistem' })).toHaveAttribute('href', '/system');
  });

  it.each(['BAIK', 'PERHATIAN'] as const)('stays away when it is %s', async (level) => {
    const api = show(<SystemAlarm />, () => jsonResponse(health(level, check({ level }))));
    await waitFor(() => expect(asked(api)).toBe(1));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByRole('link', { name: 'Lihat Kesehatan Sistem' })).toBeNull();
  });
});
