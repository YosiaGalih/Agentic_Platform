import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { UsersView } from '@/components/settings/UsersView';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { RoleDefinition, User } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi } from './fixtures';

const ROLES: RoleDefinition[] = [
  { code: 'owner', name: 'Owner', description: '', requires_mfa: true, global_only: true, permissions: [] },
  { code: 'administrator', name: 'Administrator', description: '', requires_mfa: true, global_only: false, permissions: [] },
  { code: 'stock_operator', name: 'Stock Operator', description: '', requires_mfa: false, global_only: false, permissions: [] },
];

const admin = makeMe({
  user: { id: 'admin-id', email: 'admin@kbt.test', display_name: 'Admin Demo', status: 'ACTIVE' },
  global_permissions: ['users.read', 'users.manage', 'roles.assign', 'audit.read'],
});

function userFixture(overrides: Partial<User>): User {
  return {
    id: 'user-id',
    email: 'user@kbt.test',
    display_name: 'User',
    status: 'ACTIVE',
    last_login_at: null,
    created_at: '2026-01-01T00:00:00Z',
    roles: [],
    ...overrides,
  };
}

const USERS: User[] = [
  userFixture({
    id: 'admin-id',
    email: 'admin@kbt.test',
    display_name: 'Admin Demo',
    roles: [{ grant_id: 'g-admin', role: 'administrator', role_name: 'Administrator', scope_type: 'GLOBAL', business_unit_id: null }],
  }),
  userFixture({
    id: 'stock-id',
    email: 'stock@kbt.test',
    display_name: 'Stock Operator Demo',
    roles: [
      { grant_id: 'g-priv', role: 'administrator', role_name: 'Administrator', scope_type: 'GLOBAL', business_unit_id: null },
      { grant_id: 'g-stock', role: 'stock_operator', role_name: 'Stock Operator', scope_type: 'BUSINESS_UNIT', business_unit_id: BU.stock.id },
    ],
  }),
];

function renderUsers(me = admin) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/users': () => jsonResponse({ items: USERS }),
    'GET /api/v1/roles': () => jsonResponse({ items: ROLES }),
    'POST /api/v1/users/stock-id/suspend': () => jsonResponse({ ...USERS[1], status: 'SUSPENDED' }),
  });
  render(
    <SessionProvider>
      <AppShell>
        <UsersView />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

afterEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

describe('Users & Roles', () => {
  it('shows "Akses ditolak" and makes no user requests without users.read', async () => {
    const { calls } = renderUsers(makeMe({ global_permissions: [] }));

    expect(await screen.findByText('Akses ditolak')).toBeInTheDocument();
    // Only the session and the user's own notification counts (the bell in the top bar). The bell's
    // request can start a tick after the page renders, so wait for it rather than read the list once.
    await waitFor(() =>
      expect(calls.map((call) => call.url.pathname)).toEqual(['/api/v1/me', '/api/v1/notifications/summary']),
    );
  });

  it('offers no actions on the signed-in user and hides privileged grants from a non-privileged admin', async () => {
    renderUsers();

    const rows = await screen.findAllByTestId('user-row');
    const [selfRow, otherRow] = rows;
    expect(within(selfRow!).queryAllByRole('button')).toHaveLength(0);
    expect(within(otherRow!).queryByRole('button', { name: /Cabut role Administrator/ })).not.toBeInTheDocument();
    expect(within(otherRow!).getByRole('button', { name: 'Cabut role Stock Operator dari Stock Operator Demo' })).toBeEnabled();

    await userEvent.click(within(otherRow!).getByRole('button', { name: 'Beri role' }));
    const roleSelect = within(otherRow!).getByLabelText('Role');
    const options = within(roleSelect).getAllByRole('option').map((option) => option.textContent);
    expect(options).toEqual(['Stock Operator']);
  });

  it('keeps the success message visible after the list reloads', async () => {
    const { calls } = renderUsers();

    const rows = await screen.findAllByTestId('user-row');
    await userEvent.click(within(rows[1]!).getByRole('button', { name: 'Tangguhkan' }));

    expect(await screen.findByText('Pengguna ditangguhkan.')).toBeInTheDocument();
    const suspend = calls.find((call) => call.url.pathname === '/api/v1/users/stock-id/suspend');
    expect(suspend?.method).toBe('POST');
    expect((suspend?.init?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-test-token');
    // The list was reloaded after the change.
    await waitFor(() => expect(calls.filter((call) => call.url.pathname === '/api/v1/users')).toHaveLength(2));
  });
});
