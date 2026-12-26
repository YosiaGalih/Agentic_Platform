import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ProjectList } from '@/components/studio/ProjectList';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { CreativeProject, Me } from '@/lib/types';

import {
  BU,
  CLIENT_CREATIVE,
  jsonResponse,
  makeMe,
  MEDIA_PRODUCER_PERMISSIONS,
  MEDIA_VIEWER_PERMISSIONS,
  NO_NOTIFICATIONS,
  PROJECT_ID,
  projectFixture,
  stubApi,
  unit,
} from './fixtures';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/studio',
}));

const RLO = String.fromCharCode(0x202e);
const producer = makeMe({
  user: CLIENT_CREATIVE,
  global_permissions: [],
  business_units: [unit(BU.client, MEDIA_PRODUCER_PERMISSIONS)],
});
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, MEDIA_VIEWER_PERMISSIONS)] });

type Routes = Parameters<typeof stubApi>[0];

function renderStudio(me: Me, items: CreativeProject[], extra: Routes = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/creative-projects': () => jsonResponse({ items, next_cursor: null }),
    ...extra,
  });
  render(
    <SessionProvider>
      <AppShell>
        <ProjectList />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

afterEach(() => {
  setCsrfToken(null);
  push.mockReset();
});

describe('Creative Studio project list', () => {
  it('lists projects with their status and links each to its page', async () => {
    renderStudio(producer, [projectFixture({ status: 'REVIEW', revision_round: 1 })]);

    const row = await screen.findByTestId('project-row');
    expect(within(row).getByTestId('project-title')).toHaveTextContent('Video profil kebun kopi');
    expect(within(row).getByTestId('project-status')).toHaveTextContent('Review');
    expect(within(row).getByText('Revisi ke-1')).toBeInTheDocument();
    expect(within(row).getByRole('link')).toHaveAttribute('href', `/studio/${PROJECT_ID}`);
    expect(within(row).getByRole('link')).toHaveTextContent('Client Video Services');
  });

  it('reveals hidden characters in a project title instead of letting them reorder it', async () => {
    renderStudio(producer, [projectFixture({ title: `brief${RLO}4pm.exe` })]);

    const title = await screen.findByTestId('project-title');
    expect(title.textContent).toContain('U+202E');
    expect(title.textContent).not.toContain(RLO);
  });

  it('filters by status through the API', async () => {
    const { calls } = renderStudio(producer, []);

    expect(await screen.findByText('Belum ada proyek kreatif.')).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('Filter status'), 'APPROVED');

    expect(await screen.findByText('Tidak ada proyek dengan status ini.')).toBeInTheDocument();
    const lists = calls.filter((call) => call.url.pathname === '/api/v1/creative-projects');
    expect(lists.at(-1)?.url.searchParams.get('status')).toBe('APPROVED');
  });

  it('creates a project in a unit the user may edit and opens it', async () => {
    const { calls } = renderStudio(producer, [], {
      'POST /api/v1/creative-projects': () => jsonResponse(projectFixture(), { status: 201 }),
    });

    const form = (await screen.findByRole('heading', { name: 'Proyek baru' })).closest('section');
    if (!(form instanceof HTMLElement)) {
      throw new Error('the create panel is missing');
    }
    expect(within(form).getByLabelText('Unit bisnis')).toHaveDisplayValue('Client Video Services');
    await userEvent.type(within(form).getByLabelText('Judul'), 'Video profil kebun kopi');
    await userEvent.click(within(form).getByRole('button', { name: 'Buat proyek' }));

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith(`/studio/${PROJECT_ID}`));
    const post = calls.find((call) => call.method === 'POST');
    expect(JSON.parse(String(post?.init?.body))).toEqual({
      business_unit_id: BU.client.id,
      title: 'Video profil kebun kopi',
    });
    expect((post?.init?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-test-token');
  });

  it('shows the field the API refused and does not navigate', async () => {
    renderStudio(producer, [], {
      'POST /api/v1/creative-projects': () =>
        jsonResponse(
          {
            code: 'VALIDATION_FAILED',
            message: 'The request is invalid.',
            request_id: 'req-1',
            field_errors: [{ field: 'title', code: 'bidi_control_characters' }],
          },
          { status: 400 },
        ),
    });

    await userEvent.type(await screen.findByLabelText('Judul'), 'Judul');
    await userEvent.click(screen.getByRole('button', { name: 'Buat proyek' }));

    expect(await screen.findByText('Mengandung karakter pengubah arah teks yang tidak diizinkan.')).toBeInTheDocument();
    expect(screen.getByLabelText('Judul')).toHaveAttribute('aria-invalid', 'true');
    await waitFor(() => expect(screen.getByLabelText('Judul')).toHaveFocus());
    expect(push).not.toHaveBeenCalled();
  });

  it('offers no create form to a reader without creative.edit', async () => {
    renderStudio(viewer, [projectFixture({ business_unit_id: BU.kopi.id })]);

    expect(await screen.findByTestId('project-row')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Proyek baru' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Buat proyek' })).not.toBeInTheDocument();
  });

  it('refuses the page to a user without creative.read and asks the API nothing', async () => {
    const { calls } = renderStudio(makeMe({ global_permissions: [], business_units: [unit(BU.kopi)] }), []);

    expect(await screen.findByText('Anda belum memiliki akses Creative Studio di unit bisnis mana pun.')).toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname === '/api/v1/creative-projects')).toBe(false);
  });
});
