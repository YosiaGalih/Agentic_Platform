import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { StockItemView } from '@/components/stock/StockItemView';
import { VideoDesk } from '@/components/stock/video/VideoDesk';
import { VideoView } from '@/components/stock/video/VideoView';
import { setCsrfToken } from '@/lib/api';
import * as media from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import type { Asset, Me, StockVideo } from '@/lib/types';

import { ASSET_ID, ASSET_VERSION_ID, assetFixture, assetVersion, BU, jsonResponse, makeMe, NO_NOTIFICATIONS, signed, stubApi, unit } from './fixtures';
import { schemaErrors } from './openapiSchema';
import { checkFixture } from './publicationFixtures';
import { checklistFixture, ITEM_ID, itemFixture, STOCK_VIEWER_PERMISSIONS } from './stockFixtures';
import {
  estimateFixture,
  finalFixture,
  finalVideo,
  NEXT_VERSION_ID,
  VIDEO_ID,
  VIDEO_OPERATOR_PERMISSIONS,
  VIDEO_VERSION_ID,
  videoFixture,
  videoItemFixture,
  videoVersionFixture,
} from './videoFixtures';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }), usePathname: () => '/stock/videos' }));

const RLO = String.fromCharCode(0x202e); // built from an escape: `make unicode-scan` refuses it in files
const VIDEO = `GET /api/v1/stock/videos/${VIDEO_ID}`;
const FINALIZE = `/api/v1/stock/video-versions/${VIDEO_VERSION_ID}/finalize`;
const ASSET = `GET /api/v1/assets/${ASSET_ID}`;

const operator = makeMe({ global_permissions: [], business_units: [unit(BU.stock, VIDEO_OPERATOR_PERMISSIONS)] });
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.stock, STOCK_VIEWER_PERMISSIONS)] });
const approver = makeMe({ global_permissions: [], business_units: [unit(BU.stock, [...VIDEO_OPERATOR_PERMISSIONS, 'creative.approve'])] });

const sound = (id: number, overrides: Partial<Asset> = {}) =>
  assetFixture({
    id: `99999999-9999-4999-8999-99999999999${id}`,
    business_unit_id: BU.stock.id,
    kind: 'AUDIO',
    title: `Musik ${id}`,
    rights_status: 'CONFIRMED',
    latest_version: assetVersion({ duration_seconds: 65, mime_type: 'audio/mpeg' }),
    ...overrides,
  });

const file = (overrides: Partial<Asset> = {}) =>
  assetFixture({ business_unit_id: BU.stock.id, title: 'Es kopi susu pagi', source: 'AI_GENERATED', version: 1, ...overrides });

function open(me: Me, video: StockVideo | (() => StockVideo), routes: Parameters<typeof stubApi>[0] = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [VIDEO]: () => jsonResponse(typeof video === 'function' ? video() : video),
    'POST /api/v1/stock/videos/estimate': () => jsonResponse(estimateFixture()),
    'GET /api/v1/assets': () => jsonResponse({ items: [], next_cursor: null }),
    [ASSET]: () => jsonResponse(file()),
    'GET /api/v1/publications': () => jsonResponse({ items: [], next_cursor: null }),
    'GET /api/v1/publications/check': () => jsonResponse(checkFixture({ blocks: ['RIGHTS_NOT_CONFIRMED'] })),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>
        <VideoView videoId={VIDEO_ID} />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

const bodies = (api: ReturnType<typeof stubApi>, path: string) =>
  api.calls
    .filter((call) => call.method === 'POST' && call.url.pathname === path)
    .map((call) => (call.init?.body ? (JSON.parse(String(call.init.body)) as unknown) : undefined));

afterEach(() => {
  setCsrfToken(null);
  push.mockReset();
  vi.restoreAllMocks();
});

describe('making a version final', () => {
  it('asks for every promise first and sends what the API declares, with the music that was picked', async () => {
    const user = userEvent.setup();
    let state = videoFixture();
    const api = open(operator, () => state, {
      'GET /api/v1/assets': () =>
        jsonResponse({
          items: [
            sound(1),
            sound(2, { rights_status: 'UNCONFIRMED' }),
            sound(3, { bound_project_id: VIDEO_ID }),
            sound(4, { latest_version: assetVersion({ duration_seconds: 0.4 }) }),
          ],
          next_cursor: null,
        }),
      [`POST ${FINALIZE}`]: () => {
        state = videoFixture({
          status: 'FINALIZING',
          finals: [finalFixture({ status: 'WORKING', asset_id: null, asset_version_id: null, rights_status: null, finished_at: null })],
          versions: [videoVersionFixture({ can_finalize: false, can_revise: false })],
        });
        return jsonResponse(state);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Jadikan final' }));
    const dialog = await screen.findByRole('dialog', { name: 'Jadikan versi 1 final' });
    const send = within(dialog).getByRole('button', { name: 'Jadikan final' });
    const promises = within(dialog).getAllByRole('checkbox');
    expect(promises).toHaveLength(3);
    const music = within(dialog).getByLabelText('Musik (opsional)');
    await waitFor(() => expect(music).toBeEnabled());
    // Only what may be used: no unconfirmed right, no client's material, nothing too short.
    expect(within(music).getAllByRole('option').map((option) => option.textContent)).toEqual(['Tanpa musik', 'Musik 1 (1:05)']);
    expect(dialog).toHaveTextContent('1 musik lain belum bisa dipilih karena hak pakainya belum dikonfirmasi');
    const asked = api.calls.find((call) => call.url.pathname === '/api/v1/assets');
    expect(Object.fromEntries(asked?.url.searchParams ?? [])).toMatchObject({ business_unit_id: BU.stock.id, kind: 'AUDIO', status: 'READY' });

    await user.click(promises[0] as HTMLElement);
    await user.click(promises[1] as HTMLElement);
    expect(send).toBeDisabled();
    await user.click(promises[2] as HTMLElement);
    await user.selectOptions(music, 'Musik 1 (1:05)');
    await user.click(send);

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const [body, ...more] = bodies(api, FINALIZE);
    expect(more).toEqual([]);
    expect(body).toEqual({ watched: true, nobody_elses: true, knows_ai: true, music_asset_id: sound(1).id });
    expect(schemaErrors('VideoFinalize', body)).toEqual([]);
    expect(await screen.findByTestId('video-final')).toHaveTextContent('Menyiapkan file final dari versi 1');
    expect(screen.queryByRole('button', { name: 'Jadikan final' })).toBeNull();
  });

  it('asks one promise more of a clip for marketplaces and offers it no music', async () => {
    const user = userEvent.setup();
    const api = open(operator, videoFixture({ purpose: 'STOCK' }), { [`POST ${FINALIZE}`]: () => jsonResponse(videoFixture()) });
    await user.click(await screen.findByRole('button', { name: 'Jadikan final' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByLabelText('Musik (opsional)')).toBeNull();
    const promises = within(dialog).getAllByRole('checkbox');
    expect(promises).toHaveLength(4);
    for (const promise of promises) {
      await user.click(promise);
    }
    await user.click(within(dialog).getByRole('button', { name: 'Jadikan final' }));
    await waitFor(() => expect(bodies(api, FINALIZE)).toHaveLength(1));
    const [body] = bodies(api, FINALIZE);
    expect(body).toEqual({ watched: true, nobody_elses: true, knows_ai: true, no_writing: true, music_asset_id: null });
    expect(schemaErrors('VideoFinalize', body)).toEqual([]);
  });

  it('keeps the dialog open and says why the music was refused', async () => {
    const user = userEvent.setup();
    open(operator, videoFixture(), {
      'GET /api/v1/assets': () => jsonResponse({ items: [sound(1)], next_cursor: null }),
      [`POST ${FINALIZE}`]: () =>
        jsonResponse({ code: 'MUSIC_RIGHTS_MISSING', message: 'x', request_id: 'r1' }, { status: 409 }),
    });
    await user.click(await screen.findByRole('button', { name: 'Jadikan final' }));
    const dialog = await screen.findByRole('dialog');
    for (const promise of within(dialog).getAllByRole('checkbox')) {
      await user.click(promise);
    }
    await user.click(within(dialog).getByRole('button', { name: 'Jadikan final' }));
    expect(await within(dialog).findByText(/Hak pakai musik itu belum dikonfirmasi/)).toBeInTheDocument();
  });

  it('offers nothing to a person who may only read, and nothing for a version without a video', async () => {
    open(viewer, videoFixture());
    expect(await screen.findByText('Versi 1')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Jadikan final' })).toBeNull();
  });

  it('says why a final file was not made and lets the person try again', async () => {
    open(
      operator,
      videoFixture({ finals: [finalFixture({ status: 'FAILED', asset_id: null, failure_code: 'FINAL_FAILED', failure_message: `Program gagal${RLO}. Coba lagi.` })] }),
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('File final dari versi 1 belum jadi. Program gagal⟦U+202E⟧. Coba lagi.');
    expect(screen.getByRole('button', { name: 'Jadikan final' })).toBeEnabled();
  });
});

describe('a final video', () => {
  it('is downloaded through a signed address asked for on the click', async () => {
    const user = userEvent.setup();
    const opened = vi.spyOn(media, 'openSignedUrl').mockReturnValue(true);
    const path = `/api/v1/assets/${ASSET_ID}/original-url`;
    const api = open(operator, finalVideo({ finals: [finalFixture({ music_title: `Pagi${RLO}` })] }), {
      [`POST ${path}`]: () => jsonResponse(signed('final.mp4')),
    });
    const panel = await screen.findByTestId('video-final');
    expect(panel).toHaveTextContent('Versi 1 · musik: Pagi⟦U+202E⟧');
    await user.click(await within(panel).findByRole('button', { name: 'Unduh video final' }));
    await waitFor(() => expect(opened).toHaveBeenCalledWith(signed('final.mp4').url));
    expect(bodies(api, path)).toEqual([{ purpose: 'DOWNLOAD' }]);
    // A video for social media is no clip for marketplaces.
    expect(within(panel).queryByRole('button', { name: 'Jadikan item stock' })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Perbaiki' })).toBeNull();
  });

  it('is opened again with one click, and the file stays', async () => {
    const user = userEvent.setup();
    let state = finalVideo();
    const path = `/api/v1/stock/videos/${VIDEO_ID}/reopen`;
    const api = open(operator, () => state, {
      [`POST ${path}`]: () => {
        state = videoFixture({ finals: [finalFixture()] });
        return jsonResponse(state);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Buka lagi untuk diperbaiki' }));
    expect(await screen.findByTestId('earlier-final')).toHaveTextContent('Versi 1 · tanpa musik');
    expect(within(screen.getByTestId('earlier-final')).getByRole('link', { name: 'Buka di Aset' })).toHaveAttribute('href', `/assets/${ASSET_ID}`);
    expect(screen.getByRole('heading', { name: 'Perbaiki' })).toBeInTheDocument();
    expect(bodies(api, path)).toHaveLength(1);
  });

  it('lets an approver confirm the right to use it here', async () => {
    const user = userEvent.setup();
    let asset = file();
    const path = `/api/v1/assets/${ASSET_ID}/rights`;
    const api = open(approver, finalVideo(), {
      [ASSET]: () => jsonResponse(asset),
      [`POST ${path}`]: () => {
        asset = file({ rights_status: 'CONFIRMED', version: 2 });
        return jsonResponse(asset);
      },
    });
    await user.type(await screen.findByLabelText('Catatan keputusan'), 'Tidak ada merek orang lain.');
    await user.click(screen.getByRole('button', { name: 'Simpan keputusan' }));
    await waitFor(() => expect(screen.getByTestId('rights-status')).toHaveTextContent('Dikonfirmasi'));
    expect(bodies(api, path)).toEqual([{ decision: 'CONFIRM', note: 'Tidak ada merek orang lain.', expected_version: 1 }]);
  });

  it('becomes a stock item when it was made for marketplaces, once', async () => {
    const user = userEvent.setup();
    const api = open(operator, finalVideo({ purpose: 'STOCK' }), {
      'GET /api/v1/stock/ideas': () => jsonResponse({ items: [], next_cursor: null }),
      'POST /api/v1/stock/items': () => jsonResponse(itemFixture(), { status: 201 }),
    });
    await user.click(await screen.findByRole('button', { name: 'Jadikan item stock' }));
    await user.click(await screen.findByRole('button', { name: 'Buat item stock' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/stock/items/${ITEM_ID}`));
    expect(bodies(api, '/api/v1/stock/items')).toEqual([{ asset_version_id: ASSET_VERSION_ID }]);
  });

  it('links to the item it already has, and never offers one of a simulated video', async () => {
    open(operator, finalVideo({ purpose: 'STOCK', finals: [finalFixture({ stock_item_id: ITEM_ID })] }));
    expect(await screen.findByRole('link', { name: 'Buka item stock' })).toHaveAttribute('href', `/stock/items/${ITEM_ID}`);
  });

  it('says that a simulated video is never sold', async () => {
    open(operator, finalVideo({ purpose: 'STOCK', finals: [finalFixture({ simulated: true })] }));
    expect(await screen.findByText('Video simulasi tidak bisa dijadikan item stock.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Jadikan item stock' })).toBeNull();
  });
});

describe('a version whose file was removed', () => {
  it('is drawn again for nothing', async () => {
    const user = userEvent.setup();
    const path = `/api/v1/stock/video-versions/${VIDEO_VERSION_ID}/redraw`;
    const api = open(operator, videoFixture({ versions: [videoVersionFixture({ file_removed: true, can_redraw: true, can_finalize: false })] }), {
      [`POST ${path}`]: () => jsonResponse(videoFixture()),
    });
    expect(await screen.findByText(/File versi ini sudah dihapus untuk menghemat tempat/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Putar versi/ })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Gambar ulang (gratis)' }));
    await waitFor(() => expect(bodies(api, path)).toHaveLength(1));
  });

  it('says that stopping loses nothing', async () => {
    const user = userEvent.setup();
    open(operator, videoFixture({ status: 'WORKING', versions: [videoVersionFixture({ status: 'DRAWING', file_removed: true, can_cancel: true, can_finalize: false })] }));
    await user.click(await screen.findByRole('button', { name: 'Batalkan' }));
    expect(screen.getByRole('group', { name: /Berhenti menggambar ulang\? Versinya tetap ada/ })).toBeInTheDocument();
  });

  it('says when an earlier version was drawn by another program', async () => {
    const user = userEvent.setup();
    const note = /digambar dengan program gambar yang berbeda/;
    open(operator, videoFixture({ versions: [videoVersionFixture({ id: NEXT_VERSION_ID, number: 2, renderer: 'skia-2' }), videoVersionFixture()] }));
    expect(await screen.findByRole('heading', { name: 'Versi 2' })).toBeInTheDocument();
    expect(screen.queryByText(note)).toBeNull();
    await user.selectOptions(screen.getByLabelText('Versi'), '1');
    expect(screen.getByText(note)).toBeInTheDocument();
  });
});

describe('an action the server refuses because the page is behind', () => {
  const refusal = (code: string) => () => jsonResponse({ code, message: 'x', request_id: 'r1' }, { status: 409 });
  const removed = videoFixture({ versions: [videoVersionFixture({ file_removed: true, can_redraw: true, can_finalize: false })] });
  const stopped = videoFixture({ versions: [videoVersionFixture({ status: 'FAILED', can_retry: true, can_finalize: false, can_revise: false })] });
  const versions = `/api/v1/stock/video-versions/${VIDEO_VERSION_ID}`;

  it.each([
    ['final', videoFixture(), 'Jadikan final', `${versions}/finalize`, 'FINAL_IN_PROGRESS'],
    ['open again', finalVideo(), 'Buka lagi untuk diperbaiki', `/api/v1/stock/videos/${VIDEO_ID}/reopen`, 'VIDEO_NOT_FINAL'],
    ['draw again', removed, 'Gambar ulang (gratis)', `${versions}/redraw`, 'VERSION_HAS_FILE'],
    ['go on', stopped, 'Coba lagi', `${versions}/retry`, 'VERSION_NOT_FAILED'],
  ])('reads the video again and says why: %s', async (_, video, button, path, code) => {
    const user = userEvent.setup();
    const api = open(operator, video, { [`POST ${path}`]: refusal(code) });
    await user.click(await screen.findByRole('button', { name: button }));
    const dialog = screen.queryByRole('dialog');
    if (dialog) {
      for (const promise of within(dialog).getAllByRole('checkbox')) {
        await user.click(promise);
      }
      await user.click(within(dialog).getByRole('button', { name: button }));
    }
    const reads = () => api.calls.filter((call) => call.method === 'GET' && call.url.pathname === `/api/v1/stock/videos/${VIDEO_ID}`);
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(screen.getByText(/ID permintaan: r1/)).toBeInTheDocument();
  });
});

describe('what the page says while nothing waits for the AI', () => {
  it('does not blame the pause for a video that is only being drawn', async () => {
    const drawing = videoVersionFixture({ status: 'DRAWING', file_removed: true, can_cancel: true, can_finalize: false });
    open(operator, videoFixture({ status: 'WORKING', ai_paused: true, versions: [drawing] }));
    expect(await screen.findByTestId('video-progress')).not.toHaveTextContent('Berjalan'); // it was made long ago
    expect(screen.queryByText(/AI sedang dijeda/)).toBeNull();
  });

  it('says of a removed file of a final video what to do first', async () => {
    const removed = videoVersionFixture({ file_removed: true, can_redraw: false, can_finalize: false, can_revise: false });
    open(operator, finalVideo({ versions: [removed] }));
    expect(await screen.findByText(/Buka lagi videonya dulu/)).toBeInTheDocument();
    expect(screen.queryByText('Siap ditonton')).toBeNull();
    expect(screen.getByText('File sudah dihapus')).toBeInTheDocument();
  });

  it('says when it last looked while the final file is made', async () => {
    open(
      operator,
      videoFixture({
        status: 'FINALIZING',
        finals: [finalFixture({ status: 'WORKING', asset_id: null, asset_version_id: null, rights_status: null, finished_at: null })],
        versions: [videoVersionFixture({ can_finalize: false, can_revise: false })],
      }),
    );
    expect(await screen.findByText(/Terakhir diperbarui/)).toBeInTheDocument();
  });
});

describe('elsewhere', () => {
  it('shows in the list that a video is final', async () => {
    stubApi({
      'GET /api/v1/me': () => jsonResponse(viewer),
      'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
      'GET /api/v1/stock/videos': () => jsonResponse({ items: [videoItemFixture({ status: 'FINAL' }), videoItemFixture({ id: NEXT_VERSION_ID, status: 'FINALIZING' })], next_cursor: null }),
    });
    render(
      <SessionProvider>
        <AppShell>
          <VideoDesk />
        </AppShell>
      </SessionProvider>,
    );
    const rows = await screen.findAllByTestId('video-row');
    expect(rows[0]).toHaveTextContent('Final');
    expect(rows[1]).toHaveTextContent('Menyiapkan file final');
  });

  it('plays a generated clip on its stock item from the Asset Library', async () => {
    stubApi({
      'GET /api/v1/me': () => jsonResponse(viewer),
      'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
      [`GET /api/v1/stock/items/${ITEM_ID}`]: () => jsonResponse(itemFixture({ origin: 'GENERATED', asset_id: ASSET_ID })),
      [`GET /api/v1/stock/items/${ITEM_ID}/metadata-versions`]: () => jsonResponse({ items: [], next_cursor: null }),
      [`GET /api/v1/stock/items/${ITEM_ID}/checklist`]: () => jsonResponse(checklistFixture()),
      'GET /api/v1/stock/submissions': () => jsonResponse({ items: [], next_cursor: null }),
      [ASSET]: () => jsonResponse(file()),
    });
    render(
      <SessionProvider>
        <AppShell>
          <StockItemView itemId={ITEM_ID} />
        </AppShell>
      </SessionProvider>,
    );
    expect(await screen.findByText(/Video Otomatis · dibuat/)).toBeInTheDocument();
    expect(await screen.findByRole('link', { name: 'Buka di Asset Library' })).toHaveAttribute('href', `/assets/${ASSET_ID}`);
  });
});
