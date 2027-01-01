import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { TaskDetailView } from '@/components/tasks/TaskDetailView';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me, Task } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, OWNER_BU_PERMISSIONS, stubApi, unit } from './fixtures';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/tasks',
}));

const TASK_ID = '55555555-5555-4555-8555-555555555555';
const TASK_PATH = `/api/v1/tasks/${TASK_ID}`;

function task(overrides: Partial<Task> = {}): Task {
  return {
    id: TASK_ID,
    business_unit_id: BU.kopi.id,
    title: 'Kampanye kopi susu',
    description: 'Brief awal',
    task_type: 'GENERAL',
    status: 'DRAFT',
    priority: 3,
    requested_by: { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' },
    due_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    version: 4,
    assigned_agent_key: null,
    parent_task_id: null,
    ...overrides,
  };
}

function renderTask(permissions: string[], routes: Parameters<typeof stubApi>[0], overrides: Partial<Me> = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(makeMe({ business_units: [unit(BU.kopi, permissions)], ...overrides })),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/agent-runs': () => jsonResponse({ items: [], next_cursor: null }),
    'GET /api/v1/agent-draft-ratings': () => jsonResponse({ items: [] }),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <TaskDetailView taskId={TASK_ID} />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function patchBodies(calls: ReturnType<typeof stubApi>['calls']): unknown[] {
  return calls.filter((call) => call.method === 'PATCH').map((call) => JSON.parse(String(call.init?.body)));
}

afterEach(() => {
  setCsrfToken(null);
});

describe('Task detail', () => {
  it('saves only the changed fields together with the version the user saw', async () => {
    const { calls } = renderTask(OWNER_BU_PERMISSIONS, {
      [`GET ${TASK_PATH}`]: () => jsonResponse(task()),
      [`PATCH ${TASK_PATH}`]: () => jsonResponse(task({ title: 'Kampanye kopi susu gula aren', version: 5 })),
    });

    const form = await screen.findByTestId('edit-task');
    const title = within(form).getByLabelText('Judul');
    await userEvent.clear(title);
    await userEvent.type(title, 'Kampanye kopi susu gula aren');
    await userEvent.click(within(form).getByRole('button', { name: 'Simpan perubahan' }));

    expect(await screen.findByText(/versi 5/)).toBeInTheDocument();
    expect(patchBodies(calls)).toEqual([{ expected_version: 4, title: 'Kampanye kopi susu gula aren' }]);
    const patch = calls.find((call) => call.method === 'PATCH');
    expect((patch?.init?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-test-token');
    // The form re-mounts on the new version, so the success notice of the old form is gone with it.
    expect(screen.getByRole('heading', { name: 'Kampanye kopi susu gula aren' })).toBeInTheDocument();
  });

  it('sends nothing when no field changed', async () => {
    const { calls } = renderTask(OWNER_BU_PERMISSIONS, { [`GET ${TASK_PATH}`]: () => jsonResponse(task()) });

    const form = await screen.findByTestId('edit-task');
    await userEvent.click(within(form).getByRole('button', { name: 'Simpan perubahan' }));

    expect(patchBodies(calls)).toEqual([]);
  });

  it('explains a version conflict instead of overwriting the newer task', async () => {
    renderTask(OWNER_BU_PERMISSIONS, {
      [`GET ${TASK_PATH}`]: () => jsonResponse(task()),
      [`PATCH ${TASK_PATH}`]: () =>
        jsonResponse({ code: 'VERSION_CONFLICT', message: 'x', request_id: 'req-v' }, { status: 409 }),
    });

    const form = await screen.findByTestId('edit-task');
    await userEvent.selectOptions(within(form).getByLabelText('Prioritas (1 = tertinggi)'), '1');
    await userEvent.click(within(form).getByRole('button', { name: 'Simpan perubahan' }));

    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'Task telah diubah oleh orang lain. Muat ulang untuk melihat versi terbaru. (ID permintaan: req-v)',
    );
  });

  it('offers only the status changes the backend allows, and sends the version with them', async () => {
    const { calls } = renderTask(OWNER_BU_PERMISSIONS, {
      [`GET ${TASK_PATH}`]: () => jsonResponse(task({ status: 'DRAFT' })),
      [`PATCH ${TASK_PATH}`]: () => jsonResponse(task({ status: 'QUEUED', version: 5 })),
    });

    const actions = await screen.findByTestId('status-actions');
    expect(within(actions).getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Ubah ke Antre',
      'Ubah ke Dibatalkan',
    ]);

    await userEvent.click(within(actions).getByRole('button', { name: 'Ubah ke Antre' }));

    await waitFor(() => expect(screen.getByTestId('task-status')).toHaveTextContent('Antre'));
    expect(patchBodies(calls)).toEqual([{ expected_version: 4, status: 'QUEUED' }]);
    expect(
      within(await screen.findByTestId('status-actions'))
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(['Ubah ke Draft', 'Ubah ke Berjalan', 'Ubah ke Dibatalkan']);
  });

  it('says so where no AI is installed', async () => {
    renderTask(OWNER_BU_PERMISSIONS, { [`GET ${TASK_PATH}`]: () => jsonResponse(task()) }, { ai_installed: false });

    expect(await screen.findByText(/AI belum dipasang di server ini/)).toBeVisible();
    expect(screen.queryByTestId('start-run')).not.toBeInTheDocument();
  });

  it('does not offer to start a run or change the status of a closed task', async () => {
    renderTask(OWNER_BU_PERMISSIONS, { [`GET ${TASK_PATH}`]: () => jsonResponse(task({ status: 'COMPLETED' })) });

    expect(await screen.findByText('Task sudah ditutup; agent tidak dapat dijalankan.')).toBeInTheDocument();
    expect(screen.queryByTestId('start-run')).not.toBeInTheDocument();
    expect(screen.queryByTestId('status-actions')).not.toBeInTheDocument();
    expect(screen.getByText('Task ini sudah final; statusnya tidak dapat diubah lagi.')).toBeInTheDocument();
  });

  it('shows a read-only task to a user without tasks.update or agent permissions', async () => {
    const { calls } = renderTask(['office.overview.read', 'tasks.read'], {
      [`GET ${TASK_PATH}`]: () => jsonResponse(task()),
    });

    expect(await screen.findByRole('heading', { name: 'Kampanye kopi susu' })).toBeInTheDocument();
    expect(screen.queryByTestId('edit-task')).not.toBeInTheDocument();
    expect(screen.queryByTestId('status-actions')).not.toBeInTheDocument();
    expect(screen.queryByTestId('start-run')).not.toBeInTheDocument();
    expect(screen.getByText('Anda tidak memiliki izin untuk menjalankan agent di unit ini.')).toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname === '/api/v1/agent-runs')).toBe(false);
  });

  it('does not call the API for an id that is not a UUID', async () => {
    const { calls } = stubApi({
      'GET /api/v1/me': () => jsonResponse(makeMe({ business_units: [unit(BU.kopi, OWNER_BU_PERMISSIONS)] })),
      'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    });
    render(
      <SessionProvider>
        <AppShell>
          <TaskDetailView taskId="../users" />
        </AppShell>
      </SessionProvider>,
    );

    expect(await screen.findByText('Data tidak ditemukan.')).toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname.startsWith('/api/v1/tasks'))).toBe(false);
  });
});
