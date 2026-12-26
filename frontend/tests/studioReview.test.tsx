import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ProjectView } from '@/components/studio/ProjectView';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type {
  CreativeProject,
  DeliveryCreated,
  DeliveryLink,
  Me,
  Reopening,
  ReviewDecision,
  StudioClientLink,
  VersionComment,
  VersionDetail,
} from '@/lib/types';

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
  signed,
  stubApi,
  unit,
} from './fixtures';
import { schemaErrors } from './openapiSchema';
import {
  BRIEF_ID,
  CLIENT_LINK_PATH,
  CLIP,
  PHOTO,
  PROJECT_PATH,
  SONG,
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
const V2_ID = 'fdfdfdfd-fdfd-4dfd-8dfd-fdfdfdfdfdfd';
const LINK_ID = 'd1d1d1d1-d1d1-4d1d-8d1d-d1d1d1d1d1d1';
const SECRET = 'A'.repeat(21) + '-_' + 'b'.repeat(20);
const OWNER_REF = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' };
const CREATIVE_REF = { id: CLIENT_CREATIVE.id, display_name: CLIENT_CREATIVE.display_name };
const LATER = '2026-01-03T00:00:00Z';

const producer = makeMe({
  user: CLIENT_CREATIVE,
  global_permissions: [],
  business_units: [unit(BU.client, MEDIA_PRODUCER_PERMISSIONS)],
});
const owner = makeMe({
  global_permissions: [],
  business_units: [unit(BU.client, [...MEDIA_PRODUCER_PERMISSIONS, 'creative.approve', 'deliveries.manage'])],
});
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.client, MEDIA_VIEWER_PERMISSIONS)] });

const v2 = versionFixture({ id: V2_ID, version_number: 2, latest: true, storyboard_version: 2 });
const v1 = versionFixture({ latest: false });
const reviewProject = projectFixture({ status: 'REVIEW', approved_brief_id: BRIEF_ID, output_asset_id: v2.asset_id });
const approvedProject = projectFixture({
  status: 'APPROVED',
  approved_brief_id: BRIEF_ID,
  approved_version_id: V2_ID,
  output_asset_id: v2.asset_id,
  updated_at: '2026-01-02T00:00:00Z',
  version: 2,
});
const confirmedInputs = [
  versionInput(CLIP, { rights_status: 'CONFIRMED' }),
  versionInput(PHOTO, { rights_status: 'CONFIRMED' }),
  versionInput(SONG, { rights_status: 'CONFIRMED' }),
];

type Routes = Parameters<typeof stubApi>[0];
type Calls = ReturnType<typeof stubApi>['calls'];

function page<T>(items: T[]) {
  return jsonResponse({ items, next_cursor: null });
}

function sent(calls: Calls, method: string, path: string): unknown[] {
  return calls
    .filter((call) => call.method === method && call.url.pathname === path)
    .map((call) => (call.init?.body === undefined ? undefined : JSON.parse(String(call.init.body))));
}

function comment(overrides: Partial<VersionComment> = {}): VersionComment {
  return {
    id: 'c1c1c1c1-c1c1-4c1c-8c1c-c1c1c1c1c1c1',
    project_id: PROJECT_ID,
    version_id: V2_ID,
    at_seconds: 1.5,
    body: 'Logo terlalu kecil di sini',
    author: OWNER_REF,
    created_at: '2026-01-02T00:00:00Z',
    ...overrides,
  };
}

function decision(overrides: Partial<ReviewDecision> = {}): ReviewDecision {
  return {
    id: 'dededede-dede-4ede-8ede-dededededede',
    project_id: PROJECT_ID,
    version_id: V2_ID,
    version_number: 2,
    decision: 'APPROVE',
    note: null,
    revision_round: 0,
    decided_by: OWNER_REF,
    created_at: LATER,
    ...overrides,
  };
}

function reopening(overrides: Partial<Reopening> = {}): Reopening {
  return {
    id: 'aeaeaeae-aeae-4eae-8eae-aeaeaeaeaeae',
    project_id: PROJECT_ID,
    from_status: 'APPROVED',
    approved_version_id: V2_ID,
    approved_version_number: 2,
    reason: 'Klien minta logo baru',
    revision_round: 1,
    reopened_by: OWNER_REF,
    created_at: LATER,
    ...overrides,
  };
}

function deliveryLink(overrides: Partial<DeliveryLink> = {}): DeliveryLink {
  return {
    id: LINK_ID,
    project_id: PROJECT_ID,
    version_id: V2_ID,
    version_number: 2,
    label: 'Tim pemasaran klien',
    state: 'ACTIVE',
    blocked_reason: null,
    expires_at: '2026-01-05T00:00:00Z',
    max_downloads: 5,
    download_count: 0,
    failed_attempts: 0,
    locked_at: null,
    revoked_at: null,
    revoke_reason: null,
    revoked_by: null,
    last_redeemed_at: null,
    created_by: OWNER_REF,
    created_at: '2026-01-02T00:00:00Z',
    ...overrides,
  };
}

function detailOf(overrides: Partial<VersionDetail> = {}): VersionDetail {
  return versionDetail({ ...v2, inputs: confirmedInputs, active_links_to_supersede: 0, ...overrides });
}

/** The routes of the "Versi & Review" tab: two versions, the newest with comments. */
function reviewRoutes(overrides: Routes = {}): Routes {
  return {
    [`GET ${PROJECT_PATH}/versions`]: () => page([v2, v1]),
    [`GET ${PROJECT_PATH}/versions/${V2_ID}`]: () => jsonResponse(detailOf()),
    [`GET ${PROJECT_PATH}/versions/${VERSION_ID}`]: () => jsonResponse(versionDetail()),
    [`GET ${PROJECT_PATH}/versions/${V2_ID}/comments`]: () =>
      page([comment(), comment({ id: 'c2c2c2c2-c2c2-4c2c-8c2c-c2c2c2c2c2c2', at_seconds: null, body: `Warna${RLO}gelap` })]),
    [`GET ${PROJECT_PATH}/versions/${VERSION_ID}/comments`]: () => page([]),
    [`POST ${PROJECT_PATH}/versions/${V2_ID}/media-url`]: () => jsonResponse(signed('v2-play.mp4')),
    [`GET ${PROJECT_PATH}/decisions`]: () => page([]),
    [`GET ${PROJECT_PATH}/reopenings`]: () => page([]),
    ...overrides,
  };
}

/** The routes of the Delivery tab of a project whose approved version is v2. */
function deliveryRoutes(links: DeliveryLink[], overrides: Routes = {}): Routes {
  return {
    [`GET ${PROJECT_PATH}/deliveries`]: () => page(links),
    [`GET ${PROJECT_PATH}/versions/${V2_ID}`]: () => jsonResponse(detailOf()),
    ...overrides,
  };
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

let pause: ReturnType<typeof vi.fn>;

beforeEach(() => {
  pause = vi.fn();
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(() => Promise.resolve());
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(pause as unknown as () => void);
  window.history.replaceState(null, '', `/studio/${PROJECT_ID}`);
});

afterEach(() => {
  setCsrfToken(null);
  setNavigateForTesting(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  search.current = '';
  window.history.replaceState(null, '', '/');
});

describe('Review comments', () => {
  it('lists comments with their moments, shows the moment in the player, and keeps text inert', async () => {
    const user = userEvent.setup();
    const { calls } = renderProject(producer, reviewProject, reviewRoutes());

    const comments = await screen.findAllByTestId('review-comment');
    expect(comments).toHaveLength(2);
    expect(within(comments[0] as HTMLElement).getByTestId('comment-moment')).toHaveTextContent('0:01,50');
    expect(within(comments[1] as HTMLElement).getByText('Seluruh video')).toBeInTheDocument();
    const body = within(comments[1] as HTMLElement).getByTestId('comment-body');
    expect(body.textContent).toContain('U+202E');
    expect(body.textContent).not.toContain(RLO);
    // Nothing is signed until a moment or play is pressed.
    expect(sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/media-url`)).toHaveLength(0);

    // A moment of a video not loaded yet loads it (one signed URL) and shows that moment, paused.
    await user.click(screen.getByRole('button', { name: 'Lihat momen 0:01,50' }));
    const video = (await screen.findByTestId('version-player')) as HTMLVideoElement;
    expect(video.autoplay).toBe(false);
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(1.5);
    expect(sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/media-url`)).toEqual([{ purpose: 'PLAY' }]);

    // With the video loaded, a moment is a seek: paused, at the comment's position, nothing signed again.
    video.currentTime = 2.75;
    await user.click(screen.getByRole('button', { name: 'Lihat momen 0:01,50' }));
    expect(video.currentTime).toBe(1.5);
    expect(pause).toHaveBeenCalled();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/media-url`)).toHaveLength(1);
  });

  it('marks the player’s moment, rounded down to the hundredth, and sends a comment the API accepts', async () => {
    const user = userEvent.setup();
    const created = comment({ id: 'c3c3c3c3-c3c3-4c3c-8c3c-c3c3c3c3c3c3', at_seconds: 12.34, body: 'Potong lebih awal', author: CREATIVE_REF });
    expect(schemaErrors('CommentOut', created)).toEqual([]);
    const { calls } = renderProject(
      producer,
      reviewProject,
      reviewRoutes({ [`POST ${PROJECT_PATH}/versions/${V2_ID}/comments`]: () => jsonResponse(created, { status: 201 }) }),
    );

    expect(await screen.findAllByTestId('review-comment')).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: 'Tandai momen pemutar' }));
    expect(screen.getByText('Putar video lebih dulu untuk menandai momennya.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Putar v2 (resolusi penuh)' }));
    const video = (await screen.findByTestId('version-player')) as HTMLVideoElement;
    video.currentTime = 12.3456;
    await user.click(screen.getByRole('button', { name: 'Tandai momen pemutar' }));
    expect(screen.getByTestId('comment-form-moment')).toHaveTextContent('0:12,34');
    expect(video.currentTime).toBe(12.34);

    // An empty comment is not sent.
    await user.click(screen.getByRole('button', { name: 'Kirim komentar' }));
    expect(screen.getByText('Komentar wajib diisi.')).toBeInTheDocument();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/comments`)).toHaveLength(0);

    await user.type(screen.getByLabelText('Komentar'), 'Potong lebih awal');
    await user.click(screen.getByRole('button', { name: 'Kirim komentar' }));

    await waitFor(() => expect(screen.getAllByTestId('review-comment')).toHaveLength(3));
    const bodies = sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/comments`);
    expect(bodies).toEqual([{ body: 'Potong lebih awal', at_seconds: 12.34 }]);
    expect(schemaErrors('CommentIn', bodies[0])).toEqual([]);
    expect(screen.getByLabelText('Komentar')).toHaveValue('');
    expect(screen.queryByTestId('comment-form-moment')).not.toBeInTheDocument();
    expect(screen.getByTestId('comment-sent')).toHaveTextContent('Komentar terkirim.');
    // Writing the next comment clears the confirmation.
    await user.type(screen.getByLabelText('Komentar'), 'L');
    expect(screen.queryByTestId('comment-sent')).not.toBeInTheDocument();
  });

  it('confirms a comment that the list does not show until its next page is loaded', async () => {
    const user = userEvent.setup();
    const created = comment({ id: 'c3c3c3c3-c3c3-4c3c-8c3c-c3c3c3c3c3c3', at_seconds: null, body: 'Musik terlalu keras', author: CREATIVE_REF });
    renderProject(
      producer,
      reviewProject,
      reviewRoutes({
        [`GET ${PROJECT_PATH}/versions/${V2_ID}/comments`]: () => jsonResponse({ items: [comment()], next_cursor: 'next' }),
        [`POST ${PROJECT_PATH}/versions/${V2_ID}/comments`]: () => jsonResponse(created, { status: 201 }),
      }),
    );

    await user.type(await screen.findByLabelText('Komentar'), 'Musik terlalu keras');
    await user.click(screen.getByRole('button', { name: 'Kirim komentar' }));

    expect(await screen.findByTestId('comment-sent')).toHaveTextContent(
      'Komentar terkirim. Komentar ini tampil di akhir daftar setelah komentar berikutnya dimuat.',
    );
    expect(screen.getAllByTestId('review-comment')).toHaveLength(1);
  });

  it('sends a comment on the whole version without a moment, and shows the API’s verdict on a field', async () => {
    const user = userEvent.setup();
    const { calls } = renderProject(
      producer,
      reviewProject,
      reviewRoutes({
        [`POST ${PROJECT_PATH}/versions/${V2_ID}/comments`]: () =>
          jsonResponse(
            { code: 'VALIDATION_FAILED', message: 'x', request_id: 'r', field_errors: [{ field: 'body', code: 'bidi_control_characters' }] },
            { status: 422 },
          ),
      }),
    );

    await user.type(await screen.findByLabelText('Komentar'), 'Bagus');
    await user.click(screen.getByRole('button', { name: 'Kirim komentar' }));

    expect(await screen.findByText('Mengandung karakter pengubah arah teks yang tidak diizinkan.')).toBeInTheDocument();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/comments`)).toEqual([{ body: 'Bagus' }]);
  });

  it('shows a reader the comments but no way to comment or decide', async () => {
    renderProject(viewer, reviewProject, reviewRoutes());

    expect(await screen.findAllByTestId('review-comment')).toHaveLength(2);
    expect(screen.queryByTestId('comment-form')).not.toBeInTheDocument();
    expect(screen.getByText('Keputusan diambil oleh pemegang izin approval kreatif.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Setujui v2/ })).not.toBeInTheDocument();
  });
});

describe('Review decisions', () => {
  it('approves the newest version after saying how many links it revokes, and freezes the project', async () => {
    const user = userEvent.setup();
    let decided = false;
    const approved = { ...reviewProject, status: 'APPROVED', approved_version_id: V2_ID, updated_at: LATER, version: 2 };
    const result = { decision: decision({ note: 'Siap kirim' }), project: approved, superseded_links: 2 };
    expect(schemaErrors('DecisionResultOut', result)).toEqual([]);
    const { calls } = renderProject(
      owner,
      () => (decided ? approved : reviewProject),
      reviewRoutes({
        [`GET ${PROJECT_PATH}/versions/${V2_ID}`]: () => jsonResponse(detailOf({ active_links_to_supersede: 2 })),
        [`GET ${PROJECT_PATH}/versions`]: () => page(decided ? [{ ...v2, approved: true }, v1] : [v2, v1]),
        [`GET ${PROJECT_PATH}/decisions`]: () => page(decided ? [result.decision] : []),
        [`GET ${PROJECT_PATH}/deliveries`]: () => page([]),
        [`POST ${PROJECT_PATH}/versions/${V2_ID}/decisions`]: () => {
          decided = true;
          return jsonResponse(result, { status: 201 });
        },
      }),
    );

    expect(await screen.findByText('Versi v2 menunggu keputusan review.')).toBeInTheDocument();
    await screen.findByTestId('rights-checklist');
    await user.click(screen.getByRole('button', { name: 'Setujui v2…' }));
    const dialog = screen.getByTestId('decision-dialog');
    expect(within(dialog).getByRole('heading', { name: 'Setujui versi v2?' })).toBeInTheDocument();
    expect(within(dialog).getByTestId('supersede-notice')).toHaveTextContent(
      '2 link delivery aktif ke versi lain akan dicabut dan tidak dapat dipakai lagi.',
    );
    await user.type(within(dialog).getByLabelText('Catatan (opsional)'), '  Siap kirim ');
    await user.click(within(dialog).getByRole('button', { name: 'Setujui v2' }));

    expect(await screen.findByText(/Versi v2 disetujui\. 2 link delivery ke versi lain dicabut\./)).toBeInTheDocument();
    // Focus does not fall to the page: it moves to the outcome, which stays put while the versions reload.
    await waitFor(() => expect(document.activeElement).toHaveTextContent(/^Versi v2 disetujui\./));
    const bodies = sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/decisions`);
    expect(bodies).toEqual([{ decision: 'APPROVE', note: 'Siap kirim' }]);
    expect(schemaErrors('DecisionIn', bodies[0])).toEqual([]);
    expect(screen.queryByTestId('decision-dialog')).not.toBeInTheDocument();
    expect(screen.getByTestId('project-status')).toHaveTextContent('Disetujui');
    expect(screen.getByTestId('finalized-banner')).toBeInTheDocument();
    expect(screen.queryByTestId('review-decision')).not.toBeInTheDocument();
    // The history and the version list are read again.
    expect(await screen.findByTestId('decision-entry')).toHaveTextContent('Siap kirim');
    await waitFor(() => expect(within(screen.getByTestId('version-list')).getAllByText('Disetujui')).toHaveLength(1));
    expect(document.activeElement).toHaveTextContent(/^Versi v2 disetujui\./);
  });

  it('asks for changes, which sends the project back to editing for the next round', async () => {
    const user = userEvent.setup();
    const editing = { ...reviewProject, status: 'EDITING', revision_round: 1, updated_at: LATER, version: 2 };
    const result = { decision: decision({ decision: 'REQUEST_CHANGES' }), project: editing, superseded_links: 0 };
    expect(schemaErrors('DecisionResultOut', result)).toEqual([]);
    const { calls } = renderProject(
      owner,
      reviewProject,
      reviewRoutes({ [`POST ${PROJECT_PATH}/versions/${V2_ID}/decisions`]: () => jsonResponse(result, { status: 201 }) }),
    );

    await user.click(await screen.findByRole('button', { name: 'Minta perubahan…' }));
    const dialog = screen.getByTestId('decision-dialog');
    expect(dialog).toHaveTextContent('ronde revisi ke-1');
    expect(within(dialog).queryByTestId('supersede-notice')).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Kirim permintaan perubahan' }));

    expect(await screen.findByText('Perubahan diminta untuk v2. Proyek kembali ke penyuntingan (revisi ke-1).')).toBeInTheDocument();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/decisions`)).toEqual([{ decision: 'REQUEST_CHANGES', note: null }]);
    expect(screen.getByTestId('project-status')).toHaveTextContent('Penyuntingan');
  });

  it('keeps focus inside the decision dialog and gives it back to the button that opened it', async () => {
    const user = userEvent.setup();
    renderProject(owner, reviewProject, reviewRoutes());

    const opener = await screen.findByRole('button', { name: 'Setujui v2…' });
    await user.click(opener);
    const dialog = screen.getByTestId('decision-dialog');
    const note = within(dialog).getByLabelText('Catatan (opsional)');
    const cancel = within(dialog).getByRole('button', { name: 'Batal' });
    const submit = within(dialog).getByRole('button', { name: 'Setujui v2' });
    expect(note).toHaveFocus();
    await user.tab();
    expect(cancel).toHaveFocus();
    await user.tab();
    expect(submit).toHaveFocus();
    await user.tab(); // wraps around instead of leaving for the page behind
    expect(note).toHaveFocus();
    await user.tab({ shift: true });
    expect(submit).toHaveFocus();
    // Focus that ends up outside (e.g. on the page body) comes back on the next Tab.
    (document.activeElement as HTMLElement).blur();
    await user.tab();
    expect(note).toHaveFocus();

    await user.click(cancel);
    expect(screen.queryByTestId('decision-dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
    await user.click(opener);
    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Setujui v2…' })).toHaveFocus();
  });

  it('cancels a decision with Escape, sending nothing', async () => {
    const user = userEvent.setup();
    const { calls } = renderProject(owner, reviewProject, reviewRoutes());

    await user.click(await screen.findByRole('button', { name: 'Setujui v2…' }));
    await user.keyboard('{Escape}');

    expect(screen.queryByTestId('decision-dialog')).not.toBeInTheDocument();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/versions/${V2_ID}/decisions`)).toHaveLength(0);
  });

  it('shows why the API refused a decision', async () => {
    const user = userEvent.setup();
    renderProject(
      owner,
      reviewProject,
      reviewRoutes({
        [`POST ${PROJECT_PATH}/versions/${V2_ID}/decisions`]: () =>
          jsonResponse({ code: 'VERSION_NOT_LATEST', message: 'x', request_id: 'req-1' }, { status: 409 }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Setujui v2…' }));
    await user.click(screen.getByRole('button', { name: 'Setujui v2' }));

    expect(await screen.findByText('Sudah ada versi yang lebih baru. Review versi terbaru. (ID permintaan: req-1)')).toBeInTheDocument();
    expect(screen.getByTestId('decision-dialog')).toBeInTheDocument();
  });

  it('opens on the tab in the address, keeps the tab there, and returns to it after a step-up', async () => {
    const user = userEvent.setup();
    const navigate = vi.fn();
    setNavigateForTesting(navigate);
    search.current = 'tab=delivery';
    renderProject(
      owner,
      reviewProject,
      reviewRoutes({
        [`GET ${PROJECT_PATH}/deliveries`]: () => page([]),
        [`POST ${PROJECT_PATH}/versions/${V2_ID}/decisions`]: () =>
          jsonResponse({ code: 'STEP_UP_REQUIRED', message: 'x', request_id: 'r' }, { status: 401 }),
      }),
    );

    expect(await screen.findByRole('tab', { name: 'Delivery' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByText(/Belum ada versi yang disetujui/)).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Versi & Review' }));
    expect(window.location.search).toBe('?tab=versions');

    await user.click(await screen.findByRole('button', { name: 'Setujui v2…' }));
    await user.click(screen.getByRole('button', { name: 'Setujui v2' }));

    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    expect(navigate).toHaveBeenCalledWith(
      `/api/v1/auth/login?step_up=1&return_to=${encodeURIComponent(`/studio/${PROJECT_ID}?tab=versions`)}`,
    );
  });

  it('ignores a tab in the address that does not exist', async () => {
    search.current = 'tab=semua';
    renderProject(producer, reviewProject, reviewRoutes());

    expect(await screen.findByRole('tab', { name: 'Versi & Review' })).toHaveAttribute('aria-selected', 'true');
  });

  it('lists the review history with notes and reasons as visible text', async () => {
    renderProject(
      producer,
      reviewProject,
      reviewRoutes({
        [`GET ${PROJECT_PATH}/decisions`]: () =>
          page([decision({ version_number: 1, version_id: VERSION_ID, decision: 'REQUEST_CHANGES', note: `Ganti${RLO}musik` })]),
        [`GET ${PROJECT_PATH}/reopenings`]: () => page([reopening({ reason: `Logo${RLO}baru`, approved_version_number: 1 })]),
      }),
    );

    const entry = await screen.findByTestId('decision-entry');
    expect(entry).toHaveTextContent('v1');
    expect(entry).toHaveTextContent('Minta perubahan');
    expect(entry.textContent).toContain('U+202E');
    expect(entry.textContent).not.toContain(RLO);
    const reopened = await screen.findByTestId('reopening-entry');
    expect(reopened).toHaveTextContent('Dari Disetujui (v1 disetujui) ke revisi ke-1');
    expect(reopened.textContent).not.toContain(RLO);
  });
});

describe('Rights checklist', () => {
  it('counts an archived input with confirmed rights as confirmed, as the API does', async () => {
    renderProject(
      producer,
      reviewProject,
      reviewRoutes({
        [`GET ${PROJECT_PATH}/versions/${V2_ID}`]: () =>
          jsonResponse(detailOf({ inputs: [versionInput(CLIP, { rights_status: 'CONFIRMED', archived: true }), versionInput(PHOTO, { rights_status: 'CONFIRMED' })] })),
      }),
    );

    expect(await screen.findByTestId('rights-summary')).toHaveTextContent('2 dari 2 input terkonfirmasi hak pakainya.');
    expect(screen.getByText('Diarsip')).toBeInTheDocument();
  });

  it('links every input without confirmed rights to its asset', async () => {
    renderProject(
      producer,
      reviewProject,
      reviewRoutes({
        [`GET ${PROJECT_PATH}/versions/${V2_ID}`]: () =>
          jsonResponse(detailOf({ inputs: [versionInput(CLIP, { rights_status: 'CONFIRMED' }), versionInput(SONG)] })),
      }),
    );

    expect(await screen.findByTestId('rights-summary')).toHaveTextContent(
      '1 dari 2 input terkonfirmasi hak pakainya: delivery diblokir sampai semuanya dikonfirmasi.',
    );
    const links = screen.getAllByRole('link', { name: 'Buka aset di Asset Library' });
    expect(links.map((link) => link.getAttribute('href'))).toEqual([`/assets/${SONG.id}`]);
  });
});

describe('Reopening', () => {
  it('reopens an approved project with a reason, which unfreezes it', async () => {
    const user = userEvent.setup();
    const editing = { ...approvedProject, status: 'EDITING', revision_round: 1, updated_at: LATER, version: 3 };
    const result = { project: editing, reopening: reopening() };
    expect(schemaErrors('ReopenedOut', result)).toEqual([]);
    const { calls } = renderProject(
      owner,
      approvedProject,
      deliveryRoutes([deliveryLink()], { [`POST ${PROJECT_PATH}/reopen`]: () => jsonResponse(result) }),
    );

    const banner = await screen.findByTestId('finalized-banner');
    await user.click(within(banner).getByRole('button', { name: 'Buka kembali untuk revisi…' }));
    expect(within(banner).getByTestId('reopen-form')).toHaveTextContent('ronde revisi ke-1');
    await user.click(within(banner).getByRole('button', { name: 'Buka kembali' }));
    expect(within(banner).getByText('Alasan wajib diisi.')).toBeInTheDocument();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/reopen`)).toHaveLength(0);

    await user.type(within(banner).getByLabelText('Alasan dibuka kembali'), ' Klien minta logo baru ');
    await user.click(within(banner).getByRole('button', { name: 'Buka kembali' }));

    expect(await screen.findByText(/Proyek dibuka kembali untuk revisi ke-1\./)).toBeInTheDocument();
    const bodies = sent(calls, 'POST', `${PROJECT_PATH}/reopen`);
    expect(bodies).toEqual([{ reason: 'Klien minta logo baru' }]);
    expect(schemaErrors('RequiredReasonBody', bodies[0])).toEqual([]);
    expect(screen.queryByTestId('finalized-banner')).not.toBeInTheDocument();
    expect(screen.getByTestId('project-status')).toHaveTextContent('Penyuntingan');
    // Links to the approved version keep working until another is approved; no new ones meanwhile.
    expect(screen.getByTestId('delivery-reopened')).toHaveTextContent('Proyek sedang direvisi (revisi ke-1)');
    expect(screen.queryByTestId('delivery-form')).not.toBeInTheDocument();
    expect(screen.getByTestId('delivery-link')).toHaveAttribute('data-state', 'ACTIVE');
  });

  it('gives focus to the reason, and back to the button when the reopening is cancelled', async () => {
    const user = userEvent.setup();
    renderProject(owner, approvedProject, deliveryRoutes([]));

    const banner = await screen.findByTestId('finalized-banner');
    await user.click(within(banner).getByRole('button', { name: 'Buka kembali untuk revisi…' }));
    expect(within(banner).getByLabelText('Alasan dibuka kembali')).toHaveFocus();
    await user.click(within(banner).getByRole('button', { name: 'Batal' }));

    expect(within(banner).queryByTestId('reopen-form')).not.toBeInTheDocument();
    expect(within(banner).getByRole('button', { name: 'Buka kembali untuk revisi…' })).toHaveFocus();
  });

  it('shows the API’s verdict on the reason next to it', async () => {
    const user = userEvent.setup();
    renderProject(
      owner,
      approvedProject,
      deliveryRoutes([], {
        [`POST ${PROJECT_PATH}/reopen`]: () =>
          jsonResponse(
            { code: 'VALIDATION_FAILED', message: 'x', request_id: 'r', field_errors: [{ field: 'reason', code: 'too_long' }] },
            { status: 422 },
          ),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Buka kembali untuk revisi…' }));
    await user.type(screen.getByLabelText('Alasan dibuka kembali'), 'x');
    await user.click(screen.getByRole('button', { name: 'Buka kembali' }));

    expect(await screen.findByText('Terlalu panjang.')).toBeInTheDocument();
    expect(screen.getByLabelText('Alasan dibuka kembali')).toHaveAttribute('aria-invalid', 'true');
  });

  it('offers no reopening without creative.approve', async () => {
    renderProject(producer, approvedProject, deliveryRoutes([]));

    expect(await screen.findByTestId('finalized-banner')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Buka kembali untuk revisi…' })).not.toBeInTheDocument();
  });
});

describe('Delivery tab', () => {
  const url = `http://localhost:3000/d/${LINK_ID}#${SECRET}`;

  it('opens on an approved project, makes a link and shows its address once', async () => {
    const user = userEvent.setup();
    const writeText = vi.fn(() => Promise.resolve());
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const delivered = { ...approvedProject, status: 'DELIVERED', updated_at: LATER, version: 3 };
    const created: DeliveryCreated = {
      link: deliveryLink({ max_downloads: 3, label: 'Tim pemasaran klien' }),
      url,
      project: delivered,
    };
    expect(schemaErrors('DeliveryCreatedOut', created)).toEqual([]);
    const { calls } = renderProject(
      owner,
      approvedProject,
      deliveryRoutes([], { [`POST ${PROJECT_PATH}/deliveries`]: () => jsonResponse(created, { status: 201 }) }),
    );

    expect(await screen.findByRole('tab', { name: 'Delivery' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByText('Belum ada link delivery.')).toBeInTheDocument();
    expect(await screen.findByTestId('rights-summary')).toHaveTextContent('3 dari 3 input terkonfirmasi hak pakainya.');
    expect(screen.getByText('v2')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Untuk siapa (opsional)'), ' Tim pemasaran klien ');
    await user.selectOptions(screen.getByLabelText('Berlaku selama'), '7 hari');
    await user.clear(screen.getByLabelText('Maksimal unduhan'));
    await user.type(screen.getByLabelText('Maksimal unduhan'), '3');
    await user.click(screen.getByRole('button', { name: 'Buat link delivery' }));

    const shown = await screen.findByTestId('delivery-url');
    expect(shown).toHaveValue(url);
    expect(screen.getByTestId('delivery-created')).toHaveTextContent('hanya ditampilkan sekali');
    const bodies = sent(calls, 'POST', `${PROJECT_PATH}/deliveries`);
    expect(bodies).toEqual([{ expires_in_hours: 168, max_downloads: 3, label: 'Tim pemasaran klien' }]);
    expect(schemaErrors('DeliveryIn', bodies[0])).toEqual([]);
    expect(screen.getByTestId('delivery-link')).toHaveAttribute('data-state', 'ACTIVE');
    expect(screen.getByTestId('project-status')).toHaveTextContent('Terkirim');

    await user.click(screen.getByRole('button', { name: 'Salin' }));
    expect(writeText).toHaveBeenCalledWith(url);
    expect(await screen.findByRole('button', { name: 'Tersalin' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Selesai' }));
    expect(screen.queryByTestId('delivery-url')).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue(url)).not.toBeInTheDocument();
    expect(screen.getByTestId('delivery-form')).toBeInTheDocument();
  });

  it('sends the default terms, and says so when the browser refuses to copy', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    const created: DeliveryCreated = { link: deliveryLink({ label: null }), url, project: { ...approvedProject, status: 'DELIVERED' } };
    const { calls } = renderProject(
      owner,
      approvedProject,
      deliveryRoutes([], { [`POST ${PROJECT_PATH}/deliveries`]: () => jsonResponse(created, { status: 201 }) }),
    );

    await screen.findByTestId('rights-summary');
    await user.click(screen.getByRole('button', { name: 'Buat link delivery' }));
    await user.click(await screen.findByRole('button', { name: 'Salin' }));

    expect(await screen.findByText(/Browser menolak menyalin otomatis/)).toBeInTheDocument();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/deliveries`)).toEqual([{ expires_in_hours: 72, max_downloads: 5, label: null }]);
  });

  it.each(['0', '21', '2.5', ''])('sends no link for %j downloads', async (value) => {
    const user = userEvent.setup();
    const { calls } = renderProject(owner, approvedProject, deliveryRoutes([]));

    await screen.findByTestId('rights-summary');
    await user.clear(screen.getByLabelText('Maksimal unduhan'));
    if (value) {
      await user.type(screen.getByLabelText('Maksimal unduhan'), value);
    }
    await user.click(screen.getByRole('button', { name: 'Buat link delivery' }));

    expect(screen.getByText('Isi bilangan bulat 1–20.')).toBeInTheDocument();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/deliveries`)).toHaveLength(0);
  });

  it('blocks a link until every input’s rights are confirmed', async () => {
    renderProject(
      owner,
      approvedProject,
      deliveryRoutes([], {
        [`GET ${PROJECT_PATH}/versions/${V2_ID}`]: () =>
          jsonResponse(detailOf({ inputs: [versionInput(CLIP, { rights_status: 'CONFIRMED' }), versionInput(PHOTO, { rights_status: 'CONFIRMED' }), versionInput(SONG)] })),
      }),
    );

    expect(await screen.findByTestId('delivery-blocked')).toHaveTextContent(
      'Hak pakai baru terkonfirmasi untuk 2 dari 3 input versi yang disetujui.',
    );
    expect(screen.getByRole('button', { name: 'Buat link delivery' })).toBeDisabled();
  });

  it('shows why the API refused a link', async () => {
    const user = userEvent.setup();
    renderProject(
      owner,
      approvedProject,
      deliveryRoutes([], {
        [`POST ${PROJECT_PATH}/deliveries`]: () =>
          jsonResponse({ code: 'RIGHTS_NOT_CONFIRMED', message: 'x', request_id: 'req-2' }, { status: 409 }),
      }),
    );

    await screen.findByTestId('rights-summary');
    await user.click(screen.getByRole('button', { name: 'Buat link delivery' }));

    expect(await screen.findByText(/Hak pakai setiap input versi yang disetujui harus dikonfirmasi lebih dulu/)).toBeInTheDocument();
    expect(screen.queryByTestId('delivery-url')).not.toBeInTheDocument();
  });

  it('revokes an active link after a confirmation', async () => {
    const user = userEvent.setup();
    const revoked = deliveryLink({ state: 'REVOKED', revoked_at: LATER, revoked_by: OWNER_REF, revoke_reason: 'MANUAL' });
    expect(schemaErrors('DeliveryLinkOut', revoked)).toEqual([]);
    const { calls } = renderProject(
      owner,
      approvedProject,
      deliveryRoutes([deliveryLink()], { [`DELETE ${PROJECT_PATH}/deliveries/${LINK_ID}`]: () => jsonResponse(revoked) }),
    );

    const row = await screen.findByTestId('delivery-link');
    await user.click(within(row).getByRole('button', { name: 'Cabut…' }));
    // The question takes the place of the button: focus goes to its safe answer, inside a labelled group.
    expect(within(row).getByRole('group', { name: /Cabut link ini\?/ })).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: 'Batal' })).toHaveFocus();
    await user.click(within(row).getByRole('button', { name: 'Batal' }));
    expect(within(row).queryByTestId('revoke-confirm')).not.toBeInTheDocument();
    expect(within(row).getByRole('button', { name: 'Cabut…' })).toHaveFocus();
    await user.click(within(row).getByRole('button', { name: 'Cabut…' }));
    await user.click(within(row).getByRole('button', { name: 'Cabut link' }));

    await waitFor(() => expect(screen.getByTestId('delivery-link')).toHaveAttribute('data-state', 'REVOKED'));
    await waitFor(() => expect(screen.getByTestId('delivery-link')).toHaveFocus()); // the row now says it is revoked
    expect(screen.getByTestId('delivery-link')).toHaveTextContent('oleh Owner Demo (dicabut manual)');
    expect(within(screen.getByTestId('delivery-link')).queryByRole('button', { name: 'Cabut…' })).not.toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'DELETE')).toHaveLength(1);
  });

  it('describes each state, with labels as visible text, and offers a revoke only for an active link', async () => {
    renderProject(
      owner,
      { ...approvedProject, status: 'DELIVERED' },
      deliveryRoutes([
        deliveryLink({ id: 'd2d2d2d2-d2d2-4d2d-8d2d-d2d2d2d2d2d2', label: `Klien${RLO}A`, state: 'LOCKED', failed_attempts: 10, locked_at: LATER }),
        deliveryLink({ id: 'd3d3d3d3-d3d3-4d3d-8d3d-d3d3d3d3d3d3', label: null, state: 'USED_UP', download_count: 5, last_redeemed_at: LATER }),
        deliveryLink({
          id: 'd4d4d4d4-d4d4-4d4d-8d4d-d4d4d4d4d4d4',
          state: 'REVOKED',
          revoked_at: LATER,
          revoked_by: OWNER_REF,
          revoke_reason: 'SUPERSEDED',
        }),
        deliveryLink({ id: 'd5d5d5d5-d5d5-4d5d-8d5d-d5d5d5d5d5d5', state: 'EXPIRED' }),
      ]),
    );

    const rows = await screen.findAllByTestId('delivery-link');
    expect(rows.map((row) => row.getAttribute('data-state'))).toEqual(['LOCKED', 'USED_UP', 'REVOKED', 'EXPIRED']);
    const [locked, usedUp, superseded, expired] = rows as [HTMLElement, HTMLElement, HTMLElement, HTMLElement];
    expect(locked.textContent).toContain('U+202E');
    expect(locked.textContent).not.toContain(RLO);
    expect(locked).toHaveTextContent('10 percobaan dengan kode salah');
    expect(locked).toHaveTextContent('Terkunci');
    expect(usedUp).toHaveTextContent('Tanpa label');
    expect(usedUp).toHaveTextContent('5 dari 5 unduhan');
    expect(superseded).toHaveTextContent('digantikan oleh versi yang baru disetujui');
    expect(expired).toHaveTextContent('Kedaluwarsa');
    expect(screen.queryByRole('button', { name: 'Cabut…' })).not.toBeInTheDocument();
  });

  it('says when an active link cannot be used yet, and why', async () => {
    renderProject(
      owner,
      { ...approvedProject, status: 'DELIVERED' },
      deliveryRoutes([
        deliveryLink({ blocked_reason: 'RIGHTS_NOT_CONFIRMED' }),
        deliveryLink({ id: 'd6d6d6d6-d6d6-4d6d-8d6d-d6d6d6d6d6d6', label: 'Klien lain', blocked_reason: 'SOMETHING_NEW' }),
        deliveryLink({ id: 'd7d7d7d7-d7d7-4d7d-8d7d-d7d7d7d7d7d7', label: 'Siap' }),
      ]),
    );

    const rows = await screen.findAllByTestId('delivery-link');
    const [rights, unknown, ready] = rows as [HTMLElement, HTMLElement, HTMLElement];
    expect(rows.map((row) => row.getAttribute('data-blocked'))).toEqual(['RIGHTS_NOT_CONFIRMED', 'SOMETHING_NEW', null]);
    expect(rights).toHaveTextContent('Tertahan');
    expect(rights).toHaveTextContent(
      'Klien belum bisa mengunduh lewat link ini: hak pakai salah satu input belum dikonfirmasi.',
    );
    expect(unknown).toHaveTextContent('Klien belum bisa mengunduh lewat link ini: ada pemeriksaan yang belum terpenuhi.');
    expect(ready).not.toHaveTextContent('Tertahan');
    expect(ready).not.toHaveTextContent('Klien belum bisa mengunduh');
    // Still active: it can be revoked, as any active link.
    expect(screen.getAllByRole('button', { name: 'Cabut…' })).toHaveLength(3);
  });

  it('shows the links to someone without deliveries.manage, with no way to make or revoke one', async () => {
    renderProject(producer, approvedProject, deliveryRoutes([deliveryLink()]));

    expect(await screen.findByTestId('delivery-link')).toBeInTheDocument();
    expect(screen.getByText('Membuat dan mencabut link delivery membutuhkan izin pengelola delivery.')).toBeInTheDocument();
    expect(screen.queryByTestId('delivery-form')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cabut…' })).not.toBeInTheDocument();
  });
});

describe('Client-linked studio projects', () => {
  const CLIENT_PROJECT = '77777777-7777-4777-8777-777777777777';
  const DECISIONS = `${PROJECT_PATH}/versions/${V2_ID}/decisions`;
  const QUESTION = 'Permintaan klien?';

  function linked(used: number, allowance = 2, internal = 0): StudioClientLink {
    return {
      linked: true,
      client_project_id: CLIENT_PROJECT,
      video_id: '78787878-7878-4787-8787-787878787878',
      code: 'PNW-2026-0001-V01',
      revisions: { allowance, used, internal },
    };
  }

  const editing = { ...reviewProject, status: 'EDITING', revision_round: 1, updated_at: LATER, version: 2 };
  const changesRequested = { decision: decision({ decision: 'REQUEST_CHANGES' }), project: editing, superseded_links: 0 };

  it('names the client video and how many of its revision rounds are used', async () => {
    expect(schemaErrors('StudioClientLinkOut', linked(1, 2, 1))).toEqual([]);
    renderProject(owner, reviewProject, reviewRoutes({ [`GET ${CLIENT_LINK_PATH}`]: () => jsonResponse(linked(1, 2, 1)) }));

    const banner = await screen.findByTestId('client-link-banner');
    expect(banner).toHaveTextContent('Video klien PNW-2026-0001-V01');
    expect(banner).toHaveTextContent('1 dari 2 revisi klien terpakai · 1 revisi internal');
    expect(within(banner).getByRole('link', { name: 'Buka proyek klien' })).toHaveAttribute('href', `/clients/projects/${CLIENT_PROJECT}`);
  });

  it('only says the project is for a client video to a reader without the client summary', async () => {
    renderProject(producer, reviewProject, reviewRoutes({ [`GET ${CLIENT_LINK_PATH}`]: () => jsonResponse({ ...UNLINKED, linked: true }) }));

    const banner = await screen.findByTestId('client-link-banner');
    expect(banner).toHaveTextContent('Proyek ini dikerjakan untuk video klien.');
    expect(within(banner).queryByRole('link')).not.toBeInTheDocument();
  });

  it('shows no client banner and asks nothing more on a project that is not linked', async () => {
    const user = userEvent.setup();
    renderProject(owner, reviewProject, reviewRoutes());

    await user.click(await screen.findByRole('button', { name: 'Minta perubahan…' }));
    expect(screen.queryByTestId('client-link-banner')).not.toBeInTheDocument();
    expect(within(screen.getByTestId('decision-dialog')).queryByRole('group', { name: QUESTION })).not.toBeInTheDocument();
  });

  it('asks whether the client requested the changes, sends the answer and reads the count again', async () => {
    const user = userEvent.setup();
    let usage = linked(0);
    const { calls } = renderProject(
      owner,
      reviewProject,
      reviewRoutes({
        [`GET ${CLIENT_LINK_PATH}`]: () => jsonResponse(usage),
        [`POST ${DECISIONS}`]: () => {
          usage = linked(1);
          return jsonResponse(changesRequested, { status: 201 });
        },
      }),
    );

    expect(await screen.findByTestId('client-link-banner')).toHaveTextContent('0 dari 2 revisi klien terpakai');
    await user.click(screen.getByRole('button', { name: 'Minta perubahan…' }));
    const dialog = screen.getByTestId('decision-dialog');
    const question = within(dialog).getByRole('group', { name: QUESTION });
    const yes = within(question).getByRole('radio', { name: /Ya, diminta klien/ });
    const no = within(question).getByRole('radio', { name: /Tidak, revisi internal/ });
    expect(yes).not.toBeChecked();
    expect(no).not.toBeChecked();
    expect(question).toHaveTextContent('0 dari 2 revisi klien terpakai');

    await user.click(within(dialog).getByRole('button', { name: 'Kirim permintaan perubahan' }));
    expect(within(dialog).getByText('Pilih apakah perubahan ini diminta klien.')).toBeInTheDocument();
    expect(sent(calls, 'POST', DECISIONS)).toHaveLength(0);

    await user.click(yes);
    await user.click(within(dialog).getByRole('button', { name: 'Kirim permintaan perubahan' }));

    expect(await screen.findByText('Perubahan diminta untuk v2. Proyek kembali ke penyuntingan (revisi ke-1).')).toBeInTheDocument();
    const bodies = sent(calls, 'POST', DECISIONS);
    expect(bodies).toEqual([{ decision: 'REQUEST_CHANGES', note: null, client_requested: true }]);
    expect(schemaErrors('DecisionIn', bodies[0])).toEqual([]);
    await waitFor(() => expect(screen.getByTestId('client-link-banner')).toHaveTextContent('1 dari 2 revisi klien terpakai'));
  });

  it('does not ask on approval', async () => {
    const user = userEvent.setup();
    renderProject(owner, reviewProject, reviewRoutes({ [`GET ${CLIENT_LINK_PATH}`]: () => jsonResponse(linked(0)) }));

    await screen.findByTestId('client-link-banner');
    await user.click(screen.getByRole('button', { name: 'Setujui v2…' }));
    expect(within(screen.getByTestId('decision-dialog')).queryByRole('group', { name: QUESTION })).not.toBeInTheDocument();
  });

  it('explains a client round beyond the allowance with the numbers, not the server text', async () => {
    const user = userEvent.setup();
    renderProject(
      owner,
      reviewProject,
      reviewRoutes({
        [`GET ${CLIENT_LINK_PATH}`]: () => jsonResponse(linked(2)),
        [`POST ${DECISIONS}`]: () =>
          jsonResponse(
            { code: 'REVISION_ALLOWANCE_EXCEEDED', message: 'Allowance of 2 client rounds used', request_id: 'req-9' },
            { status: 409 },
          ),
      }),
    );

    await screen.findByTestId('client-link-banner');
    await user.click(screen.getByRole('button', { name: 'Minta perubahan…' }));
    const dialog = screen.getByTestId('decision-dialog');
    await user.click(within(dialog).getByRole('radio', { name: /Ya, diminta klien/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Kirim permintaan perubahan' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Klien sudah memakai 2 dari 2 putaran revisi video ini. Tambah putaran lewat penawaran tambahan, atau minta override Owner untuk satu putaran. (ID permintaan: req-9)',
    );
    expect(dialog).not.toHaveTextContent('Allowance of 2');
  });

  it('asks when the API says the project has been linked since the page was opened', async () => {
    const user = userEvent.setup();
    let answers = 0;
    const { calls } = renderProject(
      owner,
      reviewProject,
      reviewRoutes({
        [`POST ${DECISIONS}`]: () =>
          answers++ === 0
            ? jsonResponse(
                { code: 'VALIDATION_FAILED', message: 'x', request_id: 'r', field_errors: [{ field: 'body.client_requested', code: 'required' }] },
                { status: 422 },
              )
            : jsonResponse(changesRequested, { status: 201 }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Minta perubahan…' }));
    const dialog = screen.getByTestId('decision-dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Kirim permintaan perubahan' }));
    const question = await within(dialog).findByRole('group', { name: QUESTION });
    expect(within(dialog).getByText('Pilih apakah perubahan ini diminta klien.')).toBeInTheDocument();
    await user.click(within(question).getByRole('radio', { name: /Tidak, revisi internal/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Kirim permintaan perubahan' }));

    expect(await screen.findByText(/Perubahan diminta untuk v2\./)).toBeInTheDocument();
    expect(sent(calls, 'POST', DECISIONS)).toEqual([
      { decision: 'REQUEST_CHANGES', note: null },
      { decision: 'REQUEST_CHANGES', note: null, client_requested: false },
    ]);
  });

  it('asks the same question when an approved linked project is reopened', async () => {
    const user = userEvent.setup();
    const reopened = { ...approvedProject, status: 'EDITING', revision_round: 1, updated_at: LATER, version: 3 };
    const result = { project: reopened, reopening: reopening() };
    const { calls } = renderProject(
      owner,
      approvedProject,
      deliveryRoutes([deliveryLink()], {
        [`GET ${CLIENT_LINK_PATH}`]: () => jsonResponse(linked(1)),
        [`POST ${PROJECT_PATH}/reopen`]: () => jsonResponse(result),
      }),
    );

    const banner = await screen.findByTestId('finalized-banner');
    await user.click(within(banner).getByRole('button', { name: 'Buka kembali untuk revisi…' }));
    const form = within(banner).getByTestId('reopen-form');
    expect(await within(form).findByRole('group', { name: QUESTION })).toHaveTextContent('1 dari 2 revisi klien terpakai');
    await user.type(within(form).getByLabelText('Alasan dibuka kembali'), 'Ganti musik');
    await user.click(within(form).getByRole('button', { name: 'Buka kembali' }));
    expect(within(form).getByText('Pilih apakah perubahan ini diminta klien.')).toBeInTheDocument();
    expect(sent(calls, 'POST', `${PROJECT_PATH}/reopen`)).toHaveLength(0);

    await user.click(within(form).getByRole('radio', { name: /Tidak, revisi internal/ }));
    await user.click(within(form).getByRole('button', { name: 'Buka kembali' }));

    expect(await screen.findByText(/Proyek dibuka kembali untuk revisi ke-1\./)).toBeInTheDocument();
    const bodies = sent(calls, 'POST', `${PROJECT_PATH}/reopen`);
    expect(bodies).toEqual([{ reason: 'Ganti musik', client_requested: false }]);
    expect(schemaErrors('ReopenIn', bodies[0])).toEqual([]);
  });

  it('explains a final download held until the client project is paid', async () => {
    const user = userEvent.setup();
    renderProject(
      owner,
      reviewProject,
      reviewRoutes({
        [`GET ${CLIENT_LINK_PATH}`]: () => jsonResponse(linked(0)),
        [`POST ${PROJECT_PATH}/versions/${V2_ID}/media-url`]: ({ init }) =>
          (JSON.parse(String(init?.body)) as { purpose: string }).purpose === 'DOWNLOAD'
            ? jsonResponse({ code: 'PAYMENT_REQUIRED', message: 'Client project unpaid', request_id: 'r' }, { status: 409 })
            : jsonResponse(signed('v2-play.mp4')),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Unduh MP4' }));
    expect(await screen.findByText(/Proyek klien belum lunas: file final menunggu semua invoice dibayar/)).toBeInTheDocument();
    expect(screen.queryByText(/Client project unpaid/)).not.toBeInTheDocument();
  });

  it('explains a final download held until an unlinked Client Services project is linked', async () => {
    const user = userEvent.setup();
    renderProject(
      owner,
      reviewProject,
      reviewRoutes({
        [`POST ${PROJECT_PATH}/versions/${V2_ID}/media-url`]: ({ init }) =>
          (JSON.parse(String(init?.body)) as { purpose: string }).purpose === 'DOWNLOAD'
            ? jsonResponse({ code: 'CLIENT_PROJECT_REQUIRED', message: 'Link it first', request_id: 'r' }, { status: 409 })
            : jsonResponse(signed('v2-play.mp4')),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Unduh MP4' }));
    expect(
      await screen.findByText(/File final proyek studio di unit Client Services hanya keluar lewat video klien: diunduh atau dikirim/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Link it first/)).not.toBeInTheDocument();
  });
});
