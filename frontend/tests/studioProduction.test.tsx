import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ProjectView } from '@/components/studio/ProjectView';
import { setCsrfToken } from '@/lib/api';
import { setOpenerForTesting } from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import type { CreativeProject, Me, StoryboardSpec } from '@/lib/types';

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
  signed,
  stubApi,
  unit,
} from './fixtures';
import { schemaErrors } from './openapiSchema';
import {
  approvedBrief,
  BRIEF_ID,
  CLIENT_LINK_PATH,
  CLIP,
  CLIP_B,
  OTHER_PROJECT_ID,
  PASSING_QA,
  PHOTO,
  PROJECT_PATH,
  RENDER_ID,
  renderFixture,
  selected,
  SONG,
  specFixture,
  STORYBOARD_ID,
  storyboardFixture,
  UNLINKED,
  VERSION_ID,
  versionDetail,
  versionFixture,
  versionInput,
} from './studioFixtures';

const search = vi.hoisted(() => ({ current: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => `/studio/${PROJECT_ID}`,
  useSearchParams: () => new URLSearchParams(search.current),
}));

const RLO = String.fromCharCode(0x202e);
/** Fake timers for polling; Date, setImmediate and microtasks stay real. */
const TIMERS = ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] as const;
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

const producer = makeMe({
  user: CLIENT_CREATIVE,
  global_permissions: [],
  business_units: [unit(BU.client, MEDIA_PRODUCER_PERMISSIONS)],
});
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.client, MEDIA_VIEWER_PERMISSIONS)] });
const creativeReaderOnly = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['creative.read'])] });

type Routes = Parameters<typeof stubApi>[0];
type Calls = ReturnType<typeof stubApi>['calls'];

function page<T>(items: T[]) {
  return jsonResponse({ items, next_cursor: null });
}

function renderProject(me: Me, project: CreativeProject | (() => CreativeProject), routes: Routes = {}) {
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
        <ProjectView projectId={PROJECT_ID} />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function posts(calls: Calls, path: string): Calls {
  return calls.filter((call) => call.method === 'POST' && call.url.pathname === path);
}

function bodyOf(call: Calls[number] | undefined): unknown {
  return call ? JSON.parse(String(call.init?.body)) : undefined;
}

function scenes(): HTMLElement[] {
  return screen.queryAllByTestId('storyboard-scene');
}

function scene(index: number): HTMLElement {
  const found = scenes()[index];
  if (!found) {
    throw new Error(`no scene ${index + 1}`);
  }
  return found;
}

function optionTexts(select: HTMLElement): string[] {
  return [...(select as HTMLSelectElement).options].map((option) => option.textContent ?? '');
}

afterEach(() => {
  vi.useRealTimers();
  setCsrfToken(null);
  setOpenerForTesting(null);
  vi.unstubAllGlobals();
  window.localStorage.clear();
  search.current = '';
  window.history.replaceState(null, '', '/');
});

describe('Storyboard tab', () => {
  const archived = assetFixture({
    id: '64646464-6464-4646-8646-646464646464',
    title: 'Klip lama',
    archived_at: '2026-01-02T00:00:00Z',
    latest_version: assetVersion({ id: '74747474-7474-4747-8747-747474747474' }),
  });
  const processing = assetFixture({
    id: '65656565-6565-4656-8656-656565656565',
    title: 'Masih diproses',
    status: 'PROCESSING',
    latest_version: null,
  });
  const otherProject = assetFixture({
    id: '67676767-6767-4676-8676-676767676767',
    title: 'Materi proyek lain',
    source: 'CLIENT_PROVIDED',
    bound_project_id: OTHER_PROJECT_ID,
    latest_version: assetVersion({ id: '77770000-7777-4777-8777-000000007777' }),
  });
  const selection = [CLIP, PHOTO, CLIP_B, SONG, archived, processing, otherProject].map(selected);
  const approvedProject = projectFixture({ status: 'BRIEF_APPROVED', approved_brief_id: BRIEF_ID, version: 2 });

  function storyboardRoutes(saved: StoryboardSpec[] = []): Routes {
    return {
      [`GET ${PROJECT_PATH}/storyboards`]: () =>
        page(saved.map((spec, index) => storyboardFixture({ id: `5b5b5b5b-5b5b-45b5-85b5-5b5b5b5b5b5${index}`, spec }))),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: selection }),
      [`GET ${PROJECT_PATH}/briefs`]: () => page([approvedBrief()]),
    };
  }

  /** The API's refusal of the second scene's length. */
  function lengthRefused() {
    return jsonResponse(
      {
        code: 'STORYBOARD_INVALID',
        message: 'The storyboard does not fit.',
        request_id: 'req-4',
        field_errors: [{ field: 'scenes.1.duration_s', code: 'less_than_equal' }],
      },
      { status: 409 },
    );
  }

  async function openStoryboard() {
    await userEvent.click(await screen.findByRole('tab', { name: 'Storyboard' }));
    return screen.findByTestId('storyboard-editor');
  }

  async function addScene(user: ReturnType<typeof userEvent.setup>, option: string) {
    await user.selectOptions(screen.getByLabelText('Aset untuk adegan baru'), option);
    await user.click(screen.getByRole('button', { name: 'Tambah adegan' }));
  }

  async function retype(user: ReturnType<typeof userEvent.setup>, field: HTMLElement, text: string) {
    await user.clear(field);
    await user.type(field, text);
  }

  it('builds a storyboard from the usable project assets and sends a spec the API accepts', async () => {
    const user = userEvent.setup();
    const saved = storyboardFixture({ total_duration_seconds: 7.02 });
    const { calls } = renderProject(producer, approvedProject, {
      ...storyboardRoutes(),
      [`POST ${PROJECT_PATH}/storyboards`]: ({ init }) =>
        jsonResponse(
          {
            storyboard: { ...saved, spec: JSON.parse(String(init?.body)) as StoryboardSpec },
            project: projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID, version: 3, updated_at: '2026-01-01T00:40:00Z' }),
          },
          { status: 201 },
        ),
    });
    await openStoryboard();

    // Only selected assets that are ready, clean, current and not another project's material are offered.
    expect(optionTexts(screen.getByLabelText('Aset untuk adegan baru'))).toEqual([
      'Pagi di kebun (Video)',
      'Foto biji kopi (Gambar)',
      'Sore di kedai (Video)',
    ]);
    expect(optionTexts(screen.getByLabelText('Musik'))).toEqual(['Tanpa musik', 'Musik akustik']);
    // The approved brief's format is the default.
    expect(screen.getByLabelText('Format video')).toHaveValue('vertical_1080p');
    expect(screen.getByRole('button', { name: 'Simpan sebagai storyboard v1' })).toBeDisabled();

    await addScene(user, 'Pagi di kebun (Video)');
    await addScene(user, 'Sore di kedai (Video)');
    await addScene(user, 'Foto biji kopi (Gambar)');
    await addScene(user, 'Pagi di kebun (Video)');
    expect(scenes()).toHaveLength(4);

    // Drop the extra clip, then put the photo second: [clip, photo, second clip].
    await user.click(screen.getByRole('button', { name: 'Hapus adegan 4' }));
    await user.click(screen.getByRole('button', { name: 'Naik adegan 3' }));
    expect(scenes().map((item) => within(item).getByRole('heading').textContent)).toEqual([
      'Adegan 1Pagi di kebun',
      'Adegan 2Foto biji kopi',
      'Adegan 3Sore di kedai',
    ]);
    expect(within(scene(0)).getByLabelText(/Transisi/)).toBeDisabled();

    await retype(user, within(scene(1)).getByLabelText('Durasi tampil (detik, 0,5–60)'), '1,5');
    await retype(user, within(scene(2)).getByLabelText('Volume suara klip (0–1)'), '0,5');
    await user.selectOptions(screen.getByLabelText('Musik'), 'Musik akustik');
    await retype(user, screen.getByLabelText('Fade in (detik, 0–5)'), '0,3');
    await retype(user, screen.getByLabelText('Fade out (detik, 0–5)'), '0,5');
    // 2.02 + 1.5 + 4.5 seconds, minus two crossfades of half a second.
    expect(screen.getByTestId('storyboard-total')).toHaveTextContent('Perkiraan durasi: 7,02 detik');

    await user.click(screen.getByRole('button', { name: 'Simpan sebagai storyboard v1' }));

    expect(await screen.findByText(/Storyboard v1 tersimpan \(7,02 detik\)/)).toBeInTheDocument();
    const sent = bodyOf(posts(calls, `${PROJECT_PATH}/storyboards`)[0]);
    expect(schemaErrors('StoryboardSpec', sent)).toEqual([]);
    expect(sent).toEqual({
      profile: 'vertical_1080p',
      scenes: [
        {
          asset_version_id: CLIP.latest_version?.id,
          kind: 'VIDEO',
          fit: 'FILL',
          keep_audio: true,
          audio_volume: 1,
          transition: 'CUT',
          transition_s: 0.5,
        },
        {
          asset_version_id: PHOTO.latest_version?.id,
          kind: 'IMAGE',
          duration_s: 1.5,
          fit: 'FIT',
          keep_audio: false,
          audio_volume: 0,
          transition: 'CROSSFADE',
          transition_s: 0.5,
        },
        {
          asset_version_id: CLIP_B.latest_version?.id,
          kind: 'VIDEO',
          fit: 'FILL',
          keep_audio: true,
          audio_volume: 0.5,
          transition: 'CROSSFADE',
          transition_s: 0.5,
        },
      ],
      music: { asset_version_id: SONG.latest_version?.id, volume: 0.5, fade_in_s: 0.3, fade_out_s: 0.5 },
    });
    expect(screen.getByTestId('project-status')).toHaveTextContent('Terencana');
    expect(screen.getByRole('heading', { name: 'Storyboard v1' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Simpan sebagai storyboard v2' })).toBeInTheDocument();
  });

  it('shows the API’s verdict next to the fields it names and lists the rest', async () => {
    const user = userEvent.setup();
    renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      ...storyboardRoutes([specFixture()]),
      [`POST ${PROJECT_PATH}/storyboards`]: () =>
        jsonResponse(
          {
            code: 'STORYBOARD_INVALID',
            message: 'The storyboard does not fit.',
            request_id: 'req-4',
            field_errors: [
              { field: 'scenes.1.duration_s', code: 'less_than_equal' },
              { field: 'scenes', code: 'total_too_long' },
              { field: 'music', code: 'fades_too_long' },
              { field: 'scenes.0.fit', code: 'literal_error' },
            ],
          },
          { status: 409 },
        ),
    });
    await openStoryboard();
    expect(scenes()).toHaveLength(2);

    await user.click(screen.getByRole('button', { name: 'Simpan sebagai storyboard v2' }));

    const duration = within(scene(1)).getByLabelText('Durasi tampil (detik, 0,5–60)');
    await waitFor(() => expect(duration).toHaveAttribute('aria-invalid', 'true'));
    expect(within(scene(1)).getByText('Nilai terlalu besar.')).toBeInTheDocument();
    expect(screen.getByText('Total durasi melebihi 180 detik.')).toBeInTheDocument();
    expect(screen.getByText('Fade in dan fade out lebih panjang dari video.')).toBeInTheDocument();
    expect(screen.getByTestId('storyboard-other-errors')).toHaveTextContent('scenes.0.fit: Nilai tidak valid.');
    expect(screen.getByText('Storyboard tidak memenuhi aturan. Periksa isian yang ditandai.')).toBeInTheDocument();
    await waitFor(() => expect(duration).toHaveFocus());

    // Removing a scene renumbers the scenes: the API's `scenes.N` verdicts no longer apply.
    await user.click(screen.getByRole('button', { name: 'Hapus adegan 1' }));
    expect(screen.queryByText('Nilai terlalu besar.')).not.toBeInTheDocument();
    expect(screen.queryByTestId('storyboard-other-errors')).not.toBeInTheDocument();
  });

  it('moves the focus to the field the API refuses once it is drawn, on every refusal', async () => {
    const user = userEvent.setup();
    let refuse = () => {};
    const { calls } = renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      ...storyboardRoutes([specFixture()]),
      [`POST ${PROJECT_PATH}/storyboards`]: () =>
        new Promise<Response>((resolve) => {
          refuse = () => resolve(lengthRefused());
        }),
    });
    await openStoryboard();
    const duration = within(scene(1)).getByLabelText('Durasi tampil (detik, 0,5–60)');
    const save = screen.getByRole('button', { name: 'Simpan sebagai storyboard v2' });

    for (const attempt of [1, 2]) {
      await user.click(save);
      expect(posts(calls, `${PROJECT_PATH}/storyboards`)).toHaveLength(attempt);
      expect(duration).not.toHaveFocus();

      // A busy page: every timer fires before React draws the refusal, which it does when `act` ends.
      vi.useFakeTimers({ toFake: [...TIMERS] });
      await act(async () => {
        refuse();
        // The API client reads the answer over a few turns of the event loop.
        for (let turn = 0; turn < 5; turn += 1) {
          await new Promise((resolve) => setImmediate(resolve));
        }
        vi.runOnlyPendingTimers();
        expect(duration).not.toHaveAttribute('aria-invalid');
      });
      vi.useRealTimers();

      expect(duration).toHaveAttribute('aria-invalid', 'true');
      expect(duration).toHaveFocus();
    }
  });

  it('leaves the focus where the user types after a refusal', async () => {
    const user = userEvent.setup();
    renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      ...storyboardRoutes([specFixture()]),
      [`POST ${PROJECT_PATH}/storyboards`]: () => lengthRefused(),
    });
    await openStoryboard();
    const duration = within(scene(1)).getByLabelText('Durasi tampil (detik, 0,5–60)');
    const volume = screen.getByLabelText('Volume (0–1)');
    await user.click(screen.getByRole('button', { name: 'Simpan sebagai storyboard v2' }));
    await waitFor(() => expect(duration).toHaveFocus());

    await retype(user, volume, '0.25');

    // The API's verdict stays until the next save, but it must not pull the user back.
    expect(duration).toHaveAttribute('aria-invalid', 'true');
    expect(volume).toHaveValue('0.25');
    expect(volume).toHaveFocus();
  });

  it('refuses to send a length that is not a number, and says which', async () => {
    const user = userEvent.setup();
    const { calls } = renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      ...storyboardRoutes([specFixture()]),
    });
    await openStoryboard();

    const duration = within(scene(1)).getByLabelText('Durasi tampil (detik, 0,5–60)');
    await retype(user, duration, 'dua');
    await user.clear(screen.getByLabelText('Volume (0–1)'));
    await user.click(screen.getByRole('button', { name: 'Simpan sebagai storyboard v2' }));

    expect(await within(scene(1)).findByText('Isi dengan angka.')).toBeInTheDocument();
    expect(screen.getByText('Wajib diisi.')).toBeInTheDocument();
    await waitFor(() => expect(duration).toHaveFocus());
    // Saved again unchanged: refused for the same reason, and the focus moves again.
    await user.click(screen.getByRole('button', { name: 'Simpan sebagai storyboard v2' }));
    await waitFor(() => expect(duration).toHaveFocus());
    expect(posts(calls, `${PROJECT_PATH}/storyboards`)).toHaveLength(0);
    expect(screen.getByTestId('storyboard-total')).toHaveTextContent('Perkiraan durasi: —');
  });

  it('opens an older storyboard in the editor', async () => {
    const user = userEvent.setup();
    const older = storyboardFixture({
      id: '5c5c5c5c-5c5c-45c5-85c5-5c5c5c5c5c5c',
      version_number: 1,
      spec: { ...specFixture(), scenes: [specFixture().scenes[0]!] },
    });
    renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      ...storyboardRoutes(),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([storyboardFixture({ version_number: 2 }), older]),
    });
    await openStoryboard();
    expect(scenes()).toHaveLength(2);

    await user.click(screen.getByRole('button', { name: 'Buka v1' }));

    expect(await screen.findByRole('heading', { name: 'Storyboard v1' })).toBeInTheDocument();
    expect(scenes()).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'Simpan sebagai storyboard v3' })).toBeInTheDocument();
  });

  it('says a stored version that no longer reads cannot be opened, and starts a new one', async () => {
    const user = userEvent.setup();
    const older = storyboardFixture({ id: '5c5c5c5c-5c5c-45c5-85c5-5c5c5c5c5c5c', version_number: 1 });
    renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      ...storyboardRoutes(),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([storyboardFixture({ version_number: 2, spec: null }), older]),
    });
    await openStoryboard();

    expect(screen.getByTestId('storyboard-unreadable')).toHaveTextContent(
      'Storyboard v2 tidak dapat dibuka: isinya tidak lagi memenuhi aturan storyboard saat ini',
    );
    expect(scenes()).toHaveLength(0);
    expect(screen.getByRole('button', { name: 'Simpan sebagai storyboard v3' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Buka v1' }));

    expect(await screen.findByRole('heading', { name: 'Storyboard v1' })).toBeInTheDocument();
    expect(screen.queryByTestId('storyboard-unreadable')).not.toBeInTheDocument();
    expect(scenes()).toHaveLength(2);
  });

  it('shows a reader that a stored version no longer reads, with no editor', async () => {
    renderProject(viewer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      ...storyboardRoutes(),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([storyboardFixture({ spec: null })]),
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Storyboard' }));

    expect(await screen.findByTestId('storyboard-unreadable')).toHaveTextContent('Storyboard v1 tidak dapat dibuka');
    expect(screen.queryByTestId('storyboard-editor')).not.toBeInTheDocument();
  });

  it('waits for an approved brief before any storyboard', async () => {
    renderProject(producer, projectFixture(), {
      [`GET ${PROJECT_PATH}/briefs`]: () => page([]),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: selection }),
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Storyboard' }));

    expect(await screen.findByText('Storyboard dapat disusun setelah brief disetujui.')).toBeInTheDocument();
    expect(await screen.findByText('Belum ada storyboard.')).toBeInTheDocument();
    expect(screen.queryByTestId('storyboard-editor')).not.toBeInTheDocument();
  });

  it('shows a reader the storyboard without a way to change it', async () => {
    renderProject(viewer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), storyboardRoutes([specFixture()]));
    await openStoryboard();

    expect(scenes()).toHaveLength(2);
    expect(within(scene(1)).getByLabelText('Durasi tampil (detik, 0,5–60)')).toBeDisabled();
    expect(screen.queryByRole('button', { name: /Simpan sebagai storyboard/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tambah adegan' })).not.toBeInTheDocument();
  });
});

describe('Render & QA tab', () => {
  it('requests a render once per intent, follows it through QA and shows the new version', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: [...TIMERS] });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    let project = projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID, version: 3, updated_at: '2026-01-01T00:40:00Z' });
    let listed: ReturnType<typeof renderFixture>[] = [];
    let polls = 0;
    let attempts = 0;
    const succeeded = renderFixture({
      status: 'SUCCEEDED',
      qa_report: PASSING_QA,
      output_version_id: VERSION_ID,
      output_version_number: 1,
      started_at: '2026-01-01T00:50:01Z',
      finished_at: '2026-01-01T00:50:30Z',
      updated_at: '2026-01-01T00:50:30Z',
    });
    const { calls } = renderProject(producer, () => project, {
      [`GET ${PROJECT_PATH}/renders`]: () => page(listed),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([storyboardFixture()]),
      [`POST ${PROJECT_PATH}/renders`]: () => {
        attempts += 1;
        if (attempts === 1) {
          return jsonResponse({ code: 'SERVICE_UNAVAILABLE', message: 'x', request_id: 'req-5' }, { status: 503 });
        }
        return jsonResponse(
          {
            render: renderFixture(),
            project: projectFixture({ status: 'EDITING', approved_brief_id: BRIEF_ID, version: 3, updated_at: '2026-01-01T00:50:00Z' }),
          },
          { status: 202 },
        );
      },
      // The project opens on the storyboard tab (PLANNED).
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [] }),
      [`GET ${PROJECT_PATH}/briefs`]: () => page([approvedBrief()]),
      [`GET ${PROJECT_PATH}/renders/${RENDER_ID}`]: () => {
        polls += 1;
        // Asked at once when the render appears, then every 3 seconds while it runs.
        if (polls === 1) {
          return jsonResponse(renderFixture());
        }
        if (polls === 2) {
          return jsonResponse(renderFixture({ status: 'RENDERING', started_at: '2026-01-01T00:50:01Z' }));
        }
        listed = [succeeded];
        project = projectFixture({ status: 'REVIEW', approved_brief_id: BRIEF_ID, version: 3, updated_at: '2026-01-01T00:50:30Z' });
        return jsonResponse(succeeded);
      },
    });
    await user.click(await screen.findByRole('tab', { name: 'Render & QA' }));
    expect(await screen.findByText('Belum ada render.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Render storyboard v1' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Render storyboard v1' }));

    expect(await screen.findByText(/Render storyboard v1 dimulai/)).toBeInTheDocument();
    const requests = posts(calls, `${PROJECT_PATH}/renders`);
    const keys = requests.map((call) => (call.init?.headers as Record<string, string>)['Idempotency-Key']);
    expect(keys).toHaveLength(2);
    expect(keys[0]).toMatch(UUID_PATTERN);
    // The retry after a lost or refused answer is the same request: the API returns the same render.
    expect(keys[1]).toBe(keys[0]);
    expect(bodyOf(requests[1])).toEqual({ storyboard_id: STORYBOARD_ID });
    expect(screen.getByTestId('render-status')).toHaveTextContent('Antre');
    expect(screen.getByTestId('project-status')).toHaveTextContent('Penyuntingan');
    expect(screen.getByRole('button', { name: 'Render storyboard v1' })).toBeDisabled();

    await act(() => vi.advanceTimersByTimeAsync(3000));
    await waitFor(() => expect(screen.getByTestId('render-status')).toHaveTextContent('Dirender'));

    await act(() => vi.advanceTimersByTimeAsync(3000));
    await waitFor(() => expect(screen.getByTestId('render-output')).toHaveTextContent('Versi v1 dibuat'));
    await waitFor(() => expect(screen.getByTestId('project-status')).toHaveTextContent('Review'));
    expect(screen.getByTestId('render-status')).toHaveTextContent('Berhasil');
    expect(within(screen.getByTestId('render-card')).getByTestId('qa-report')).toHaveTextContent('Lulus semua pemeriksaan QA.');

    // A finished render is not asked about again; a new render gets a new key.
    await act(() => vi.advanceTimersByTimeAsync(9000));
    expect(polls).toBe(3);
    await user.click(screen.getByRole('button', { name: 'Render storyboard v1' }));
    await waitFor(() => expect(posts(calls, `${PROJECT_PATH}/renders`)).toHaveLength(3));
    const third = posts(calls, `${PROJECT_PATH}/renders`)[2];
    expect((third?.init?.headers as Record<string, string>)['Idempotency-Key']).not.toBe(keys[0]);
  });

  it('says why a render failed QA, with unknown codes shown as visible text', async () => {
    renderProject(producer, projectFixture({ status: 'EDITING', approved_brief_id: BRIEF_ID }), {
      [`GET ${PROJECT_PATH}/renders`]: () =>
        page([
          renderFixture({
            status: 'QA_FAILED',
            failure_code: 'QA_FAILED',
            finished_at: '2026-01-01T00:51:00Z',
            qa_report: {
              ...PASSING_QA,
              failures: ['QA_TOO_MUCH_BLACK', `QA_${RLO}BARU`],
              warnings: ['QA_LOUDNESS_OUT_OF_RANGE'],
              analysis: { black_ms: 2500, frozen_ms: 0, loudness_lufs: -30 },
            },
          }),
        ]),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([storyboardFixture()]),
    });

    const failure = await screen.findByTestId('render-failure');
    expect(failure).toHaveTextContent('Hasil render tidak lulus pemeriksaan QA.');
    const failures = screen.getByTestId('qa-failures');
    expect(failures).toHaveTextContent('Lebih dari separuh video berwarna hitam.');
    expect(failures.textContent).toContain('U+202E');
    expect(failures.textContent).not.toContain(RLO);
    expect(screen.getByTestId('qa-warnings')).toHaveTextContent('Kenyaringan audio di luar');
    expect(screen.getByRole('button', { name: 'Render storyboard v1' })).toBeEnabled();
  });

  it('offers no render of a stored storyboard that no longer reads, and says why', async () => {
    renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      [`GET ${PROJECT_PATH}/renders`]: () => page([]),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([storyboardFixture({ spec: null })]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [] }),
      [`GET ${PROJECT_PATH}/briefs`]: () => page([approvedBrief()]),
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Render & QA' }));

    expect(await screen.findByTestId('render-unreadable')).toHaveTextContent(
      'Storyboard v1 tidak dapat dirender: isinya tidak lagi memenuhi aturan storyboard saat ini. Simpan versi baru di tab Storyboard.',
    );
    expect(screen.queryByRole('button', { name: /Render storyboard/ })).not.toBeInTheDocument();
  });

  it('says so when the API finds the storyboard no longer reads', async () => {
    const user = userEvent.setup();
    renderProject(producer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      [`GET ${PROJECT_PATH}/renders`]: () => page([]),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([storyboardFixture()]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [] }),
      [`GET ${PROJECT_PATH}/briefs`]: () => page([approvedBrief()]),
      [`POST ${PROJECT_PATH}/renders`]: () =>
        jsonResponse({ code: 'STORYBOARD_UNREADABLE', message: 'No longer reads.', request_id: 'req-9' }, { status: 409 }),
    });
    await user.click(await screen.findByRole('tab', { name: 'Render & QA' }));

    await user.click(await screen.findByRole('button', { name: 'Render storyboard v1' }));

    expect(
      await screen.findByText(
        'Storyboard ini tidak lagi memenuhi aturan storyboard saat ini, sehingga tidak dapat dirender. Simpan versi baru di tab Storyboard, lalu render versi itu. (ID permintaan: req-9)',
      ),
    ).toBeInTheDocument();
  });

  it('offers a reader the history but no render button', async () => {
    renderProject(viewer, projectFixture({ status: 'PLANNED', approved_brief_id: BRIEF_ID }), {
      [`GET ${PROJECT_PATH}/renders`]: () => page([]),
      [`GET ${PROJECT_PATH}/storyboards`]: () => page([storyboardFixture()]),
      [`GET ${PROJECT_PATH}/assets`]: () => jsonResponse({ items: [] }),
      [`GET ${PROJECT_PATH}/briefs`]: () => page([approvedBrief()]),
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Render & QA' }));

    expect(await screen.findByText('Belum ada render.')).toBeInTheDocument();
    expect(screen.getByText(/Storyboard terbaru: v1/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Render storyboard/ })).not.toBeInTheDocument();
  });
});

describe('Versions tab', () => {
  const V2_ID = 'fdfdfdfd-fdfd-4dfd-8dfd-fdfdfdfdfdfd';
  const v2 = versionFixture({ id: V2_ID, version_number: 2, latest: true, storyboard_version: 2 });
  const v1 = versionFixture({ latest: false });
  const ai = assetFixture({
    id: '68686868-6868-4686-8686-686868686868',
    title: 'Musik buatan AI',
    kind: 'AUDIO',
    source: 'AI_GENERATED',
    license_note: `Lisensi${RLO}gpj.exe`,
    latest_version: assetVersion({ id: '78787878-7878-4787-8787-787878787878' }),
  });
  const reviewProject = projectFixture({ status: 'REVIEW', approved_brief_id: BRIEF_ID, output_asset_id: v2.asset_id });

  function versionRoutes(urls: Record<string, string> = {}): Routes {
    return {
      [`GET ${PROJECT_PATH}/versions`]: () => page([v2, v1]),
      [`GET ${PROJECT_PATH}/versions/${V2_ID}`]: () =>
        jsonResponse(
          versionDetail({
            ...v2,
            inputs: [versionInput(CLIP, { rights_status: 'CONFIRMED' }), versionInput(PHOTO, { rights_status: 'CONFIRMED' }), versionInput(ai)],
          }),
        ),
      [`GET ${PROJECT_PATH}/versions/${VERSION_ID}`]: () => jsonResponse(versionDetail()),
      [`GET ${PROJECT_PATH}/versions/${V2_ID}/comments`]: () => page([]),
      [`GET ${PROJECT_PATH}/versions/${VERSION_ID}/comments`]: () => page([]),
      [`GET ${PROJECT_PATH}/decisions`]: () => page([]),
      [`GET ${PROJECT_PATH}/reopenings`]: () => page([]),
      [`POST ${PROJECT_PATH}/versions/${V2_ID}/media-url`]: ({ init }) => {
        const purpose = (JSON.parse(String(init?.body)) as { purpose: string }).purpose;
        const url = urls[purpose] ?? signed(`v2-${purpose.toLowerCase()}.mp4`).url;
        return jsonResponse({ url, expires_at: '2026-01-01T00:05:00Z', expires_in_seconds: 300 });
      },
    };
  }

  it('lists the versions, plays and downloads the newest, and shows its inputs’ rights and QA', async () => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    const { calls } = renderProject(producer, reviewProject, versionRoutes());

    const list = await screen.findByTestId('version-list');
    expect(within(list).getAllByRole('button').map((item) => item.getAttribute('aria-current'))).toEqual(['true', null]);
    expect(await screen.findByTestId('rights-summary')).toHaveTextContent(
      '2 dari 3 input terkonfirmasi hak pakainya: delivery diblokir sampai semuanya dikonfirmasi.',
    );
    const inputs = screen.getAllByTestId('version-input');
    const aiInput = inputs[2] as HTMLElement;
    expect(within(aiInput).getByText('Periksa syarat lisensi penyedia untuk penggunaan komersial.')).toBeInTheDocument();
    expect(aiInput.textContent).toContain('U+202E');
    expect(aiInput.textContent).not.toContain(RLO);
    expect(within(inputs[0] as HTMLElement).queryByText(/Periksa syarat lisensi/)).not.toBeInTheDocument();
    expect(screen.getByTestId('qa-report')).toHaveTextContent('1080 × 1920');
    expect(screen.getByTestId('qa-report')).toHaveTextContent('30 fps');
    expect(screen.getByText(/ffmpeg 7\.1\.1 · ClamAV 1\.4\.3 \(signature 27500\)/)).toBeInTheDocument();
    // Nothing is signed until the user asks.
    expect(posts(calls, `${PROJECT_PATH}/versions/${V2_ID}/media-url`)).toHaveLength(0);

    await user.click(screen.getByRole('button', { name: 'Putar v2 (resolusi penuh)' }));
    expect(await screen.findByTestId('version-player')).toHaveAttribute('src', signed('v2-play.mp4').url);

    await user.click(screen.getByRole('button', { name: 'Unduh MP4' }));
    await waitFor(() => expect(opened).toEqual([signed('v2-download.mp4').url]));
    expect(posts(calls, `${PROJECT_PATH}/versions/${V2_ID}/media-url`).map(bodyOf)).toEqual([
      { purpose: 'PLAY' },
      { purpose: 'DOWNLOAD' },
    ]);

    await user.click(within(list).getAllByRole('button')[1] as HTMLElement);
    expect(await screen.findByRole('heading', { name: 'Versi v1' })).toBeInTheDocument();
    expect(await screen.findByTestId('rights-summary')).toHaveTextContent('2 dari 3 input');
    expect(screen.queryByTestId('version-player')).not.toBeInTheDocument();
  });

  it('opens no download URL from another origin', async () => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    renderProject(producer, reviewProject, versionRoutes({ DOWNLOAD: 'https://evil.example/v2.mp4' }));

    await user.click(await screen.findByRole('button', { name: 'Unduh MP4' }));

    expect(await screen.findByText('Alamat unduhan tidak valid. Hubungi administrator.')).toBeInTheDocument();
    expect(opened).toEqual([]);
  });

  it('plays a version for a creative reader without assets.read, but asks for no input details', async () => {
    const user = userEvent.setup();
    const { calls } = renderProject(creativeReaderOnly, reviewProject, versionRoutes());

    expect(await screen.findByText('Daftar input dan laporan QA membutuhkan izin membaca aset di unit bisnis ini.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Putar v2 (resolusi penuh)' }));

    expect(await screen.findByTestId('version-player')).toBeInTheDocument();
    // The details (inputs, QA) need assets.read; the comments only creative.read.
    const details = new Set([`${PROJECT_PATH}/versions/${V2_ID}`, `${PROJECT_PATH}/versions/${VERSION_ID}`]);
    expect(calls.some((call) => call.method === 'GET' && details.has(call.url.pathname))).toBe(false);
    expect(calls.some((call) => call.method === 'GET' && call.url.pathname === `${PROJECT_PATH}/versions/${V2_ID}/comments`)).toBe(true);
  });
});
