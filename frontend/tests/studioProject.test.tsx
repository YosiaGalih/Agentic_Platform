import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ProjectView } from '@/components/studio/ProjectView';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { CreativeProject, Me } from '@/lib/types';

import { installFakeXhr } from './fakeXhr';
import {
  assetFixture,
  assetVersion,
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
import {
  approvedBrief,
  BRIEF_ID,
  briefFixture,
  CLIENT_LINK_PATH,
  CLIP,
  CLIP_B,
  OTHER_PROJECT_ID,
  PHOTO,
  PROJECT_PATH,
  selected,
  SONG,
  UNLINKED,
} from './studioFixtures';

const search = vi.hoisted(() => ({ current: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => `/studio/${PROJECT_ID}`,
  useSearchParams: () => new URLSearchParams(search.current),
}));

const RLO = String.fromCharCode(0x202e);
const producer = makeMe({
  user: CLIENT_CREATIVE,
  global_permissions: [],
  business_units: [unit(BU.client, MEDIA_PRODUCER_PERMISSIONS)],
});
const approver = makeMe({
  global_permissions: [],
  business_units: [unit(BU.client, [...MEDIA_PRODUCER_PERMISSIONS, 'creative.approve'])],
});
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.client, MEDIA_VIEWER_PERMISSIONS)] });
const creativeReaderOnly = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['creative.read'])] });

type Routes = Parameters<typeof stubApi>[0];
type Calls = ReturnType<typeof stubApi>['calls'];

function page<T>(items: T[]) {
  return jsonResponse({ items, next_cursor: null });
}

function renderProject(me: Me, project: CreativeProject | (() => CreativeProject), routes: Routes = {}, projectId = PROJECT_ID) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${PROJECT_PATH}`]: () => jsonResponse(typeof project === 'function' ? project() : project),
    [`GET ${CLIENT_LINK_PATH}`]: () => jsonResponse(UNLINKED),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <ProjectView projectId={projectId} />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function bodyOf(calls: Calls, method: string, path: string): unknown {
  const call = calls.filter((entry) => entry.method === method && entry.url.pathname === path).at(-1);
  return call ? JSON.parse(String(call.init?.body)) : undefined;
}

afterEach(() => {
  setCsrfToken(null);
  vi.unstubAllGlobals();
  window.localStorage.clear();
  search.current = '';
  window.history.replaceState(null, '', '/');
});

describe('Creative project page', () => {
  it('shows the title as visible text and opens on the tab where the work stands', async () => {
    renderProject(producer, projectFixture({ status: 'REVIEW', title: `Video${RLO}kopi`, description: `Untuk ${RLO}klien` }), {
      [`GET ${PROJECT_PATH}/versions`]: () => page([]),
    });

    const heading = await screen.findByRole('heading', { level: 1 });
    expect(heading.textContent).toContain('U+202E');
    expect(heading.textContent).not.toContain(RLO);
    expect(screen.getByTestId('project-description').textContent).not.toContain(RLO);
    expect(screen.getByTestId('project-status')).toHaveTextContent('Review');
    expect(screen.getByRole('tab', { name: 'Versi & Review' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByText(/Belum ada versi/)).toBeInTheDocument();
  });

  it('moves between tabs with the arrow keys', async () => {
    const user = userEvent.setup();
    renderProject(producer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [] }),
      'GET /api/v1/assets': () => page([]),
    });

    const brief = await screen.findByRole('tab', { name: 'Brief' });
    expect(brief).toHaveAttribute('aria-selected', 'true');
    await user.click(brief);
    await user.keyboard('{ArrowRight}');

    expect(screen.getByRole('tab', { name: 'Aset' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: 'Aset' })).toHaveFocus();
    expect(await screen.findByText('Belum ada aset yang dipilih.')).toBeInTheDocument();
  });

  it('requests nothing for an address that is not a project id', async () => {
    const { calls } = renderProject(producer, projectFixture(), {}, 'bukan-id');

    expect(await screen.findByText('Data tidak ditemukan.')).toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname.startsWith('/api/v1/creative-projects'))).toBe(false);
  });
});

describe('Brief tab', () => {
  it('saves a brief as a draft for someone else to approve', async () => {
    const user = userEvent.setup();
    const created = briefFixture({ key_messages: ['Kopi dipetik sendiri'] });
    const { calls } = renderProject(producer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
      [`POST ${PROJECT_PATH}/briefs`]: () => jsonResponse(created, { status: 201 }),
    });

    await user.click(await screen.findByRole('button', { name: 'Tulis brief' }));
    await user.type(screen.getByLabelText('Tujuan video'), 'Memperkenalkan kebun kopi kepada pelanggan baru.');
    await user.type(screen.getByLabelText('Audiens'), 'Pecinta kopi di Jakarta');
    await user.type(screen.getByLabelText('Pesan kunci 1'), 'Kopi dipetik sendiri');
    await user.click(screen.getByRole('button', { name: 'Tambah pesan kunci' }));
    await user.clear(screen.getByLabelText('Durasi target (detik, 5–180)'));
    await user.type(screen.getByLabelText('Durasi target (detik, 5–180)'), '30');
    await user.selectOptions(screen.getByLabelText('Format'), 'vertical_1080p');
    await user.click(screen.getByRole('button', { name: 'Simpan sebagai draf' }));

    expect(await screen.findByText(/Brief v1 tersimpan sebagai draf\. Minta pemegang izin approval kreatif/)).toBeInTheDocument();
    expect(bodyOf(calls, 'POST', `${PROJECT_PATH}/briefs`)).toEqual({
      objective: 'Memperkenalkan kebun kopi kepada pelanggan baru.',
      audience: 'Pecinta kopi di Jakarta',
      key_messages: ['Kopi dipetik sendiri'],
      target_duration_seconds: 30,
      profile: 'vertical_1080p',
      style_notes: null,
    });
    expect(screen.getByTestId('brief-status')).toHaveTextContent('Draf');
    expect(screen.queryByRole('button', { name: /Setujui brief/ })).not.toBeInTheDocument();
    expect(screen.getByText('Menunggu persetujuan pemegang izin approval kreatif.')).toBeInTheDocument();
  });

  it('lets a creative.approve holder approve the newest draft, which moves the project on', async () => {
    const user = userEvent.setup();
    const { calls } = renderProject(approver, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([briefFixture()]),
      [`POST ${PROJECT_PATH}/briefs/${BRIEF_ID}/approve`]: () =>
        jsonResponse({
          brief: approvedBrief(),
          project: projectFixture({
            status: 'BRIEF_APPROVED',
            approved_brief_id: BRIEF_ID,
            version: 2,
            updated_at: '2026-01-01T00:30:00Z',
          }),
        }),
    });

    await user.click(await screen.findByRole('button', { name: 'Setujui brief v1' }));

    expect(await screen.findByText('Brief v1 disetujui.')).toBeInTheDocument();
    expect(screen.getByTestId('project-status')).toHaveTextContent('Brief disetujui');
    expect(screen.getByTestId('brief-status')).toHaveTextContent('Disetujui');
    expect(screen.queryByRole('button', { name: /Setujui brief/ })).not.toBeInTheDocument();
    const approve = calls.find((call) => call.method === 'POST');
    expect((approve?.init?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-test-token');
  });

  it('marks an older approved brief as no longer the one in force', async () => {
    renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      [`GET ${PROJECT_PATH}/briefs`]: () =>
        page([
          approvedBrief({ id: 'b2b2b2b2-b2b2-4b2b-8b2b-b2b2b2b2b2b2', version_number: 2 }),
          approvedBrief(),
        ]),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [] }),
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Brief' }));

    const cards = await screen.findAllByTestId('brief-card');
    expect(cards.map((card) => within(card).getByTestId('brief-status').textContent)).toEqual(['Pernah disetujui', 'Disetujui']);
  });

  it('shows the field the API refused next to it, with empty message boxes dropped', async () => {
    const user = userEvent.setup();
    renderProject(producer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
      [`POST ${PROJECT_PATH}/briefs`]: () =>
        jsonResponse(
          {
            code: 'VALIDATION_FAILED',
            message: 'The request is invalid.',
            request_id: 'req-2',
            field_errors: [
              { field: 'key_messages.1', code: 'bidi_control_characters' },
              { field: 'target_duration_seconds', code: 'out_of_range' },
            ],
          },
          { status: 400 },
        ),
    });

    await user.click(await screen.findByRole('button', { name: 'Tulis brief' }));
    await user.type(screen.getByLabelText('Tujuan video'), 'Tujuan');
    await user.click(screen.getByRole('button', { name: 'Tambah pesan kunci' }));
    await user.click(screen.getByRole('button', { name: 'Tambah pesan kunci' }));
    await user.type(screen.getByLabelText('Pesan kunci 1'), 'Pesan pertama');
    await user.type(screen.getByLabelText('Pesan kunci 3'), 'Pesan ketiga');
    await user.click(screen.getByRole('button', { name: 'Simpan sebagai draf' }));

    // The empty second box is gone, so the API's key_messages.1 is the box that now shows "Pesan ketiga".
    const second = await screen.findByLabelText('Pesan kunci 2');
    await waitFor(() => expect(second).toHaveAttribute('aria-invalid', 'true'));
    expect(second).toHaveValue('Pesan ketiga');
    expect(screen.queryByLabelText('Pesan kunci 3')).not.toBeInTheDocument();
    expect(screen.getByText('Durasi 5–180 detik.')).toBeInTheDocument();
    expect(screen.getByLabelText('Pesan kunci 1')).not.toHaveAttribute('aria-invalid');
  });

  it('shows brief text an agent or a person wrote as visible text', async () => {
    renderProject(producer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () =>
        page([briefFixture({ objective: `Tujuan${RLO}gpj.exe`, key_messages: [`Pesan${RLO}1`], created_by_run_id: BRIEF_ID })]),
    });

    const card = await screen.findByTestId('brief-card');
    expect(within(card).getByTestId('brief-objective').textContent).toContain('U+202E');
    expect(within(card).getByTestId('brief-key-messages').textContent).not.toContain(RLO);
    expect(within(card).getByText('Draf agent')).toBeInTheDocument();
  });

  it('offers neither writing nor approving to a reader', async () => {
    renderProject(viewer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([briefFixture()]),
    });

    expect(await screen.findByTestId('brief-card')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Tulis/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Setujui/ })).not.toBeInTheDocument();
  });

  it('freezes the briefs of an approved project', async () => {
    renderProject(approver, projectFixture({ status: 'APPROVED', approved_brief_id: BRIEF_ID }), {
      [`GET ${PROJECT_PATH}/versions`]: () => page([]),
      [`GET ${PROJECT_PATH}/deliveries`]: () => page([]),
      [`GET ${PROJECT_PATH}/briefs`]: () => page([briefFixture({ id: 'b3b3b3b3-b3b3-4b3b-8b3b-b3b3b3b3b3b3', version_number: 2 }), approvedBrief()]),
    });

    expect(await screen.findByText(/Proyek sudah disetujui/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Brief' }));
    expect(await screen.findAllByTestId('brief-card')).toHaveLength(2);
    expect(screen.queryByRole('button', { name: /Tulis/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Setujui/ })).not.toBeInTheDocument();
  });
});

describe('Assets tab', () => {
  const archivedClip = assetFixture({
    id: '64646464-6464-4646-8646-646464646464',
    title: 'Klip lama',
    archived_at: '2026-01-02T00:00:00Z',
    latest_version: assetVersion({ id: '74747474-7474-4747-8747-747474747474' }),
  });
  const library = [
    CLIP,
    PHOTO,
    SONG,
    assetFixture({ id: '65656565-6565-4656-8656-656565656565', title: 'Materi proyek lain', bound_project_id: OTHER_PROJECT_ID }),
    assetFixture({ id: '66666666-0000-4666-8666-000000000066', title: 'Hasil render lama', kind: 'RENDER_OUTPUT', source: 'RENDERED' }),
    archivedClip,
  ];

  async function openAssets() {
    await userEvent.click(await screen.findByRole('tab', { name: 'Aset' }));
  }

  it('picks from the unit library only what the project may use, and removes a pick', async () => {
    const user = userEvent.setup();
    let selection = [selected(CLIP), selected(archivedClip)];
    const { calls } = renderProject(producer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: selection }),
      'GET /api/v1/assets': () => page(library),
      [`POST ${PROJECT_PATH}/assets`]: () => {
        selection = [...selection, selected(PHOTO)];
        return jsonResponse(selected(PHOTO), { status: 201 });
      },
      [`DELETE ${PROJECT_PATH}/assets/${CLIP.id}`]: () => {
        selection = selection.filter((item) => item.asset.id !== CLIP.id);
        return jsonResponse(undefined, { status: 204 });
      },
    });
    await openAssets();

    const picked = await screen.findAllByTestId('selected-asset');
    expect(picked.map((item) => item.dataset.assetId)).toEqual([CLIP.id, archivedClip.id]);
    expect(within(picked[1] as HTMLElement).getByText('Diarsip: tidak dapat dipakai di storyboard.')).toBeInTheDocument();
    const picker = screen.getByTestId('asset-picker');
    const offered = await within(picker).findAllByTestId('picker-asset');
    expect(offered.map((item) => item.querySelector('p')?.textContent)).toEqual(['Foto biji kopi', 'Musik akustik']);
    const libraryCall = calls.find((call) => call.url.pathname === '/api/v1/assets');
    expect(Object.fromEntries(libraryCall?.url.searchParams ?? [])).toEqual({
      business_unit_id: BU.client.id,
      status: 'READY',
      limit: '24',
    });

    await user.click(within(picker).getByRole('button', { name: 'Pilih Foto biji kopi' }));
    await waitFor(() => expect(screen.getAllByTestId('selected-asset')).toHaveLength(3));
    expect(bodyOf(calls, 'POST', `${PROJECT_PATH}/assets`)).toEqual({ asset_id: PHOTO.id });

    await user.click(screen.getByRole('button', { name: 'Keluarkan Pagi di kebun' }));
    await waitFor(() =>
      expect(screen.getAllByTestId('selected-asset').map((item) => item.dataset.assetId)).toEqual([archivedClip.id, PHOTO.id]),
    );
  });

  it('says why the API refused a pick', async () => {
    const user = userEvent.setup();
    renderProject(producer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [] }),
      'GET /api/v1/assets': () => page([CLIP_B]),
      [`POST ${PROJECT_PATH}/assets`]: () =>
        jsonResponse({ code: 'PROJECT_ASSET_LIMIT', message: 'x', request_id: 'req-3' }, { status: 409 }),
    });
    await openAssets();

    await user.click(await screen.findByRole('button', { name: 'Pilih Sore di kedai' }));

    expect(await screen.findByText(/50 aset/)).toBeInTheDocument();
  });

  it('shows a reader the picks but no way to change them or upload', async () => {
    renderProject(viewer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [selected(CLIP)] }),
    });
    await openAssets();

    expect(await screen.findByTestId('selected-asset')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Keluarkan/ })).not.toBeInTheDocument();
    expect(screen.queryByTestId('asset-picker')).not.toBeInTheDocument();
    expect(screen.queryByTestId('client-upload-panel')).not.toBeInTheDocument();
  });

  it('says assets need assets.read and asks for none without it', async () => {
    const { calls } = renderProject(creativeReaderOnly, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
    });
    await openAssets();

    expect(await screen.findByText('Melihat aset proyek membutuhkan izin membaca aset di unit bisnis ini.')).toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname.endsWith('/assets'))).toBe(false);
  });

  it('uploads client material bound to the project', async () => {
    const user = userEvent.setup();
    installFakeXhr(200);
    const intentId = '88888888-8888-4888-8888-888888888888';
    const { calls } = renderProject(producer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [] }),
      'GET /api/v1/assets': () => page([]),
      'POST /api/v1/assets/upload-intents': () =>
        jsonResponse(
          {
            id: intentId,
            business_unit_id: BU.client.id,
            kind: 'VIDEO',
            status: 'PENDING',
            filename: 'Kebun klien.mp4',
            mime_type: 'video/mp4',
            size_bytes: 5,
            upload_url: `http://localhost:3000/kbt-incoming/intents/${intentId}?X-Amz-Signature=abc`,
            method: 'PUT',
            headers: { 'Content-Type': 'video/mp4' },
            upload_url_expires_at: '2026-01-01T00:05:00Z',
            expires_at: '2026-01-01T01:00:00Z',
            created_at: '2026-01-01T00:00:00Z',
          },
          { status: 201 },
        ),
      [`POST /api/v1/assets/upload-intents/${intentId}/complete`]: () =>
        jsonResponse(
          assetFixture({
            id: '99999999-9999-4999-8999-999999999999',
            status: 'PROCESSING',
            source: 'CLIENT_PROVIDED',
            bound_project_id: PROJECT_ID,
            latest_version: null,
            thumbnail: null,
          }),
        ),
    });
    await openAssets();

    const panel = await screen.findByTestId('client-upload-panel');
    expect(within(panel).getByLabelText('Asal & hak pakai')).toHaveDisplayValue('Materi klien');
    expect(within(panel).getByLabelText('Asal & hak pakai')).toBeDisabled();
    expect(within(panel).getByLabelText('Unit bisnis')).toBeDisabled();
    await user.upload(within(panel).getByLabelText('File'), new File(['hello'], 'Kebun klien.mp4', { type: 'video/mp4' }));
    await user.click(within(panel).getByRole('button', { name: 'Upload' }));

    expect(await within(panel).findByText(/File terkirim\. Materi sedang dipindai/)).toBeInTheDocument();
    expect(bodyOf(calls, 'POST', '/api/v1/assets/upload-intents')).toMatchObject({
      business_unit_id: BU.client.id,
      source: 'CLIENT_PROVIDED',
      project_id: PROJECT_ID,
      title: 'Kebun klien',
    });
  });
});
