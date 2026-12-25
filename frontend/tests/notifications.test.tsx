import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { NotificationsView } from '@/components/notifications/NotificationsView';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { AppNotification } from '@/lib/types';

import { BU, jsonResponse, makeMe, stubApi } from './fixtures';

function notification(overrides: Partial<AppNotification>): AppNotification {
  return {
    id: '12121212-1212-4212-8212-121212121212',
    business_unit_id: BU.kopi.id,
    kind: 'APPROVAL_REQUESTED',
    title: 'Approval diminta: Kirim pesan ke klien',
    body: 'Task: Update klien',
    link_path: '/approvals/66666666-6666-4666-8666-666666666666',
    run_id: null,
    approval_id: '66666666-6666-4666-8666-666666666666',
    read_at: null,
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function renderNotifications(items: AppNotification[], summary = { unread_count: 2, pending_approvals: 1 }) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(makeMe()),
    'GET /api/v1/notifications/summary': () => jsonResponse(summary),
    'GET /api/v1/notifications': () => jsonResponse({ items, next_cursor: null, unread_count: 2 }),
    'POST /api/v1/notifications/12121212-1212-4212-8212-121212121212/read': () =>
      jsonResponse({ ...items[0], read_at: '2026-01-01T01:00:00Z' }),
    'POST /api/v1/notifications/read-all': () => jsonResponse({ marked: 2 }),
  });
  render(
    <SessionProvider>
      <AppShell>
        <NotificationsView />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

afterEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

describe('Notifications', () => {
  it('shows the unread and pending-approval counts from the API in the top bar', async () => {
    renderNotifications([]);

    const bell = await screen.findByTestId('notification-bell');
    expect(await within(bell).findByTestId('unread-count')).toHaveTextContent('2');
    expect(bell).toHaveAttribute('aria-label', 'Notifikasi: 2 belum dibaca, 1 approval menunggu keputusan Anda');
    expect(screen.getByTestId('pending-approvals')).toHaveAttribute('href', '/approvals');
  });

  it('shows no counters when there is nothing new', async () => {
    renderNotifications([], { unread_count: 0, pending_approvals: 0 });

    const bell = await screen.findByTestId('notification-bell');
    expect(await screen.findByText('Tidak ada notifikasi.')).toBeInTheDocument();
    expect(within(bell).queryByTestId('unread-count')).toBeNull();
    expect(screen.queryByTestId('pending-approvals')).toBeNull();
  });

  it('links only to same-origin paths', async () => {
    renderNotifications([
      notification({}),
      notification({ id: '13131313-1313-4313-8313-131313131313', title: 'Tautan luar', link_path: '//evil.example/x' }),
      notification({ id: '14141414-1414-4414-8414-141414141414', title: 'Tautan skrip', link_path: 'javascript:alert(1)' }),
    ]);

    const rows = await screen.findAllByTestId('notification-row');
    expect(within(rows[0]!).getByRole('link')).toHaveAttribute('href', '/approvals/66666666-6666-4666-8666-666666666666');
    expect(within(rows[1]!).queryByRole('link')).toBeNull();
    expect(within(rows[2]!).queryByRole('link')).toBeNull();
    expect(rows[1]).toHaveTextContent('Tautan luar');
  });

  it('names what an automation did in words, not by its code', async () => {
    renderNotifications(
      (['AUTOMATION_RESULT', 'AUTOMATION_SUSPENDED', 'INSIGHTS_DAILY', 'BUDGET_WARNING'] as const).map((kind, index) =>
        notification({ id: `1212121${index}-1212-4212-8212-121212121212`, kind, title: 'Judul', body: 'Isi', link_path: '/agents/automations' }),
      ),
    );

    const rows = await screen.findAllByTestId('notification-row');
    expect(rows[0]).toHaveTextContent('Hasil otomatisasi');
    // The reminder that a consent runs out comes under the same kind as a suspension.
    expect(rows[1]).toHaveTextContent('Otomatisasi perlu dilihat');
    expect(rows[2]).toHaveTextContent('Rekomendasi pagi');
    expect(rows[3]).toHaveTextContent('Budget AI');
    expect(rows.map((row) => row.textContent).join()).not.toMatch(/AUTOMATION_|INSIGHTS_|BUDGET_/);
  });

  it('marks one notification and then all of them as read', async () => {
    const { calls } = renderNotifications([notification({})]);

    const row = await screen.findByTestId('notification-row');
    expect(row).toHaveAttribute('data-read', 'false');
    await userEvent.click(within(row).getByRole('button', { name: 'Tandai dibaca' }));
    await waitFor(() => expect(screen.getByTestId('notification-row')).toHaveAttribute('data-read', 'true'));

    await userEvent.click(screen.getByRole('button', { name: 'Tandai semua sudah dibaca' }));
    expect(await screen.findByText('2 notifikasi ditandai sudah dibaca.')).toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'POST').map((call) => call.url.pathname)).toEqual([
      '/api/v1/notifications/12121212-1212-4212-8212-121212121212/read',
      '/api/v1/notifications/read-all',
    ]);
  });
});
