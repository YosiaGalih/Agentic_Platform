import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { VideoDesk } from '@/components/stock/video/VideoDesk';
import { VideoView } from '@/components/stock/video/VideoView';
import { setCsrfToken } from '@/lib/api';
import { navigationFor } from '@/lib/nav';
import { canGenerateVideos } from '@/lib/permissions';
import { SessionProvider } from '@/lib/session';
import type { Me, StockVideo } from '@/lib/types';
import { elapsedText, estimateText, roundedUsd, titleText, typedUsd } from '@/lib/videoFormat';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { schemaErrors } from './openapiSchema';
import { STOCK_VIEWER_PERMISSIONS } from './stockFixtures';
import {
  estimateFixture,
  NEXT_VERSION_ID,
  runningVersion,
  sceneFixture,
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
const VIDEO = `/api/v1/stock/videos/${VIDEO_ID}`;
const VERSION = `/api/v1/stock/video-versions/${VIDEO_VERSION_ID}`;
const ESTIMATE = 'POST /api/v1/stock/videos/estimate';

const operator = makeMe({ global_permissions: [], business_units: [unit(BU.stock, VIDEO_OPERATOR_PERMISSIONS)] });
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.stock, STOCK_VIEWER_PERMISSIONS)] });

function renderWith(me: Me, view: ReactNode, routes: Parameters<typeof stubApi>[0]) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [ESTIMATE]: () => jsonResponse(estimateFixture()),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}

const page = (...items: ReturnType<typeof videoItemFixture>[]) => ({
  'GET /api/v1/stock/videos': () => jsonResponse({ items, next_cursor: null }),
});

function sent(api: ReturnType<typeof stubApi>, method: string, path: string) {
  const calls = api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
  return calls.map((call) => ({
    body: call.init?.body ? (JSON.parse(String(call.init.body)) as unknown) : undefined,
    key: new Headers(call.init?.headers).get('Idempotency-Key'),
  }));
}

afterEach(() => {
  setCsrfToken(null);
  push.mockReset();
  vi.useRealTimers();
});

describe('a server without an AI', () => {
  const without = { ...operator, ai_installed: false };

  it('says so instead of showing the forms that would be refused', async () => {
    renderWith(without, <VideoDesk />, page(videoItemFixture()));
    expect(await screen.findByText(/AI belum dipasang di server ini/)).toBeVisible();
    expect(screen.queryByLabelText('Naskah')).not.toBeInTheDocument();
  });

  it('still shows the videos that were made', async () => {
    renderWith(without, <VideoView videoId={VIDEO_ID} />, { [`GET ${VIDEO}`]: () => jsonResponse(videoFixture()) });
    expect(await screen.findByText(/AI belum dipasang di server ini/)).toBeVisible();
    expect(screen.queryByLabelText('Apa yang perlu diperbaiki?')).not.toBeInTheDocument();
  });
});

describe('who sees automatic video', () => {
  it('shows the menu to readers of the stock unit and the form to those who may spend', () => {
    const links = (me: Me) => navigationFor(me).flatMap((module) => (module.children ?? []).map((child) => child.href));
    expect(links(operator)).toContain('/stock/videos');
    expect(links(viewer)).toContain('/stock/videos');
    expect(links(makeMe({ business_units: [unit(BU.kopi)] }))).not.toContain('/stock/videos');
    expect(canGenerateVideos(operator, BU.stock.id)).toBe(true);
    expect(canGenerateVideos(viewer, BU.stock.id)).toBe(false);
  });

  it('lists videos without a form for a viewer', async () => {
    renderWith(viewer, <VideoDesk />, page(videoItemFixture(), videoItemFixture({ id: NEXT_VERSION_ID, title: null, status: 'WORKING', latest: { id: NEXT_VERSION_ID, number: 1, status: 'PLANNING', failure_code: null } })));
    const rows = await screen.findAllByTestId('video-row');
    expect(rows[0]).toHaveTextContent('Es kopi susu pagi');
    expect(rows[0]).toHaveTextContent('Siap ditonton');
    expect(rows[1]).toHaveTextContent('Judul menyusul');
    expect(screen.queryByLabelText('Naskah')).toBeNull();
  });
});

describe('a new video', () => {
  it('says the price before the button and sends what the API declares, once', async () => {
    const user = userEvent.setup();
    const api = renderWith(operator, <VideoDesk />, {
      ...page(),
      'POST /api/v1/stock/videos': () => jsonResponse(videoFixture({ versions: [runningVersion()] }), { status: 201 }),
    });
    await user.type(await screen.findByLabelText('Naskah'), 'Uap kopi pagi di atas meja kayu.');
    expect(await screen.findByTestId('video-estimate')).toHaveTextContent('Perkiraan biaya AI US$1.00–2.50, paling banyak US$5.00');
    expect(screen.getByTestId('video-estimate')).toHaveTextContent('Sisa hari ini US$6.76');
    await user.selectOptions(screen.getByLabelText('Kegunaan'), 'STOCK');
    // Marketplaces take no square clips.
    expect(within(screen.getByLabelText('Bentuk')).queryByText(/Kotak/)).toBeNull();
    await user.selectOptions(screen.getByLabelText('Bentuk'), 'landscape');
    await user.selectOptions(screen.getByLabelText('Durasi'), '30');
    await user.click(screen.getByRole('button', { name: 'Buat video' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/stock/videos/${VIDEO_ID}`));
    const [request, ...more] = sent(api, 'POST', '/api/v1/stock/videos');
    expect(more).toEqual([]);
    expect(request?.key).toMatch(/^[0-9a-f-]{36}$/);
    expect(request?.body).toEqual({
      business_unit_id: BU.stock.id,
      script: 'Uap kopi pagi di atas meja kayu.',
      purpose: 'STOCK',
      format: 'landscape',
      seconds: 30,
    });
    expect(schemaErrors('VideoCreate', request?.body)).toEqual([]);
    await waitFor(() => {
      const asked = sent(api, 'POST', '/api/v1/stock/videos/estimate').at(-1)?.body;
      expect(asked).toEqual({ business_unit_id: BU.stock.id, seconds: 30, base_version_id: null });
      expect(schemaErrors('VideoEstimateRequest', asked)).toEqual([]);
    });
  });

  it('keeps the same key when an answer was lost and takes a new one for a changed script', async () => {
    const user = userEvent.setup();
    let answers = 0;
    const api = renderWith(operator, <VideoDesk />, {
      ...page(),
      'POST /api/v1/stock/videos': () => {
        answers += 1;
        return jsonResponse({ code: 'SERVICE_UNAVAILABLE', message: 'x', request_id: 'r1' }, { status: 503 });
      },
    });
    await user.type(await screen.findByLabelText('Naskah'), 'Uap kopi pagi di meja.');
    const start = screen.getByRole('button', { name: 'Buat video' });
    await user.click(start);
    await waitFor(() => expect(answers).toBe(1));
    await user.click(await screen.findByRole('button', { name: 'Buat video' }));
    await waitFor(() => expect(answers).toBe(2));
    await user.type(screen.getByLabelText('Naskah'), ' Lalu tamat.');
    await user.click(await screen.findByRole('button', { name: 'Buat video' }));
    await waitFor(() => expect(answers).toBe(3));
    const keys = sent(api, 'POST', '/api/v1/stock/videos').map((request) => request.key);
    expect(keys[0]).toBe(keys[1]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it('names the field that was refused and says why nobody can start while the AI is paused', async () => {
    const user = userEvent.setup();
    let refusal: { status: number; body: unknown } = {
      status: 400,
      body: { code: 'VALIDATION_FAILED', message: 'x', request_id: 'r1', field_errors: [{ field: 'script', code: 'TOO_SHORT' }] },
    };
    renderWith(operator, <VideoDesk />, {
      ...page(),
      'POST /api/v1/stock/videos': () => jsonResponse(refusal.body, { status: refusal.status }),
    });
    await user.type(await screen.findByLabelText('Naskah'), 'kopi');
    await user.click(screen.getByRole('button', { name: 'Buat video' }));
    await waitFor(() => expect(screen.getByLabelText('Naskah')).toHaveAttribute('aria-invalid', 'true'));
    expect(screen.getByText('Terlalu pendek.')).toBeInTheDocument();
    refusal = { status: 409, body: { code: 'AGENTS_PAUSED', message: 'x', request_id: 'r2' } };
    await user.click(screen.getByRole('button', { name: 'Buat video' }));
    expect(await screen.findByText(/AI sedang dijeda/)).toBeInTheDocument();
  });
});

describe('a video that is being made', () => {
  const routes = (video: () => StockVideo) => ({ [`GET ${VIDEO}`]: () => jsonResponse(video()) });

  it('shows every scene with its state and what it costs so far', async () => {
    renderWith(operator, <VideoView videoId={VIDEO_ID} />, routes(() => videoFixture({ status: 'WORKING', versions: [runningVersion()] })));
    const scenes = await screen.findAllByTestId('video-scene');
    expect(scenes.map((scene) => scene.getAttribute('data-state'))).toEqual(['WRITTEN', 'WRITING', 'WAITING']);
    expect(screen.getByTestId('video-progress')).toHaveTextContent('Menggambar adegan: 1 dari 3 selesai');
    expect(screen.getByTestId('version-cost')).toHaveTextContent('US$1.24');
    expect(screen.queryByLabelText('Apa yang perlu diperbaiki?')).toBeNull();
  });

  it('refreshes by itself until the video is ready', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let video = videoFixture({ status: 'WORKING', versions: [runningVersion()] });
    const api = renderWith(operator, <VideoView videoId={VIDEO_ID} />, routes(() => video));
    await screen.findByTestId('video-progress');
    video = videoFixture();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(await screen.findByRole('button', { name: 'Putar versi 1' })).toBeInTheDocument();
    const asked = () => sent(api, 'GET', VIDEO).length;
    const settled = asked();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(asked()).toBe(settled);
  });

  it('stops only after a second click that says the money is gone', async () => {
    const user = userEvent.setup();
    let video = videoFixture({ status: 'WORKING', versions: [runningVersion()] });
    const api = renderWith(operator, <VideoView videoId={VIDEO_ID} />, {
      ...routes(() => video),
      [`POST ${VERSION}/cancel`]: () => {
        video = videoFixture({ versions: [videoVersionFixture({ status: 'CANCELLED', can_revise: false, duration_seconds: null })] });
        return jsonResponse(video);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Batalkan' }));
    expect(screen.getByText(/biaya yang sudah terpakai tidak kembali/i)).toBeInTheDocument();
    expect(sent(api, 'POST', `${VERSION}/cancel`)).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Ya, batalkan' }));
    expect(await screen.findByText('Dibatalkan')).toBeInTheDocument();
    expect(sent(api, 'POST', `${VERSION}/cancel`)).toHaveLength(1);
  });

  it('says that the AI is paused instead of looking busy', async () => {
    renderWith(operator, <VideoView videoId={VIDEO_ID} />, routes(() => videoFixture({ status: 'WORKING', ai_paused: true, versions: [runningVersion()] })));
    expect(await screen.findByText(/AI sedang dijeda oleh Owner atau Administrator/)).toBeInTheDocument();
  });

  it('says why a version stopped and goes on without paying twice', async () => {
    const user = userEvent.setup();
    let video = videoFixture({
      versions: [
        runningVersion({
          status: 'FAILED',
          can_cancel: false,
          can_retry: true,
          failure_code: 'VIDEO_DAILY_BUDGET_EXCEEDED',
          failure_message: 'Batas biaya video untuk hari ini tercapai. Coba lagi besok.',
        }),
      ],
    });
    const api = renderWith(operator, <VideoView videoId={VIDEO_ID} />, {
      ...routes(() => video),
      [`POST ${VERSION}/retry`]: () => {
        video = videoFixture({ status: 'WORKING', versions: [runningVersion()] });
        return jsonResponse(video);
      },
    });
    expect(await screen.findByText(/Batas biaya video untuk hari ini tercapai/)).toBeInTheDocument();
    expect(screen.getByText(/1 dari 3 adegan sudah selesai dan tidak dibayar lagi/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Coba lagi' }));
    expect(await screen.findByTestId('video-progress')).toBeInTheDocument();
    expect(sent(api, 'POST', `${VERSION}/retry`)).toHaveLength(1);
  });
});

describe('a video that reached what it may cost', () => {
  const routes = (video: () => ReturnType<typeof videoFixture>) => ({ [`GET ${VIDEO}`]: () => jsonResponse(video()) });
  const stopped = () =>
    videoFixture({
      versions: [
        runningVersion({
          status: 'FAILED',
          can_cancel: false,
          can_retry: true,
          failure_code: 'VIDEO_BUDGET_EXCEEDED',
          failure_message: 'Batas biaya untuk versi video ini tercapai.',
          cost_usd: '4.90000000',
          may_reach_usd: '8.00000000',
        }),
      ],
    });
  const owner = makeMe({
    global_permissions: [],
    business_units: [unit(BU.stock, [...VIDEO_OPERATOR_PERMISSIONS, 'stock.videos.raise_limit'])],
  });

  it('goes on once the Owner names a higher limit', async () => {
    const user = userEvent.setup();
    let video = stopped();
    const api = renderWith(owner, <VideoView videoId={VIDEO_ID} />, {
      ...routes(() => video),
      [`POST ${VERSION}/retry`]: () => {
        video = videoFixture({ status: 'WORKING', versions: [runningVersion()] });
        return jsonResponse(video);
      },
    });
    expect(await screen.findByText(/Terpakai US\$4\.90 dari batas US\$5\.00\. Paling tinggi US\$8\.00/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Coba lagi' })).not.toBeInTheDocument(); // it would stop at once
    const amount = screen.getByLabelText('Batas baru untuk video ini (US$)');
    await user.type(amount, 'tujuh');
    await user.click(screen.getByRole('button', { name: 'Naikkan dan lanjutkan' }));
    expect(amount).toHaveAccessibleDescription(/Tulis jumlah dolar/);
    expect(sent(api, 'POST', `${VERSION}/retry`)).toHaveLength(0);
    await user.clear(amount);
    await user.type(amount, '7,5');
    await user.click(screen.getByRole('button', { name: 'Naikkan dan lanjutkan' }));
    expect(await screen.findByTestId('video-progress')).toBeInTheDocument();
    expect(sent(api, 'POST', `${VERSION}/retry`).map((one) => one.body)).toEqual([{ limit_usd: '7.5' }]);
  });

  it.each([
    ['ALREADY_SPENT', /lebih besar dari yang sudah terpakai/],
    ['ABOVE_DAILY_LIMIT', /batas satu hari/],
  ])('says why %s is refused beside the amount', async (code, text) => {
    const user = userEvent.setup();
    renderWith(owner, <VideoView videoId={VIDEO_ID} />, {
      ...routes(stopped),
      [`POST ${VERSION}/retry`]: () =>
        jsonResponse({ code: 'VALIDATION_FAILED', message: 'x', field_errors: [{ field: 'limit_usd', code }] }, { status: 400 }),
    });
    const amount = await screen.findByLabelText('Batas baru untuk video ini (US$)');
    await user.type(amount, '9');
    await user.click(screen.getByRole('button', { name: 'Naikkan dan lanjutkan' }));
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it('tells others why it stopped and offers them nothing', async () => {
    renderWith(operator, <VideoView videoId={VIDEO_ID} />, routes(stopped));
    expect(await screen.findByText(/Batas biaya untuk versi video ini tercapai/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Batas baru/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Coba lagi' })).not.toBeInTheDocument();
  });

  it('reads the amounts people type', () => {
    expect(['7', ' 7,5 ', '7.50', '100'].map(typedUsd)).toEqual(['7', '7.5', '7.50', '100']);
    expect(['', '-1', '7.555', '1.000,00', 'US$7', '1e3'].map(typedUsd)).toEqual(Array(6).fill(null));
  });
});

describe('a finished video', () => {
  it('plays from a signed URL that is asked for only on play', async () => {
    const user = userEvent.setup();
    const api = renderWith(viewer, <VideoView videoId={VIDEO_ID} />, {
      [`GET ${VIDEO}`]: () => jsonResponse(videoFixture()),
      [`GET ${VERSION}/media-url`]: () =>
        jsonResponse({ url: '/storage/kbt-media/x?signature=1', expires_at: '2026-12-31T06:00:00Z', expires_in_seconds: 300 }),
    });
    const play = await screen.findByRole('button', { name: 'Putar versi 1' });
    expect(sent(api, 'GET', `${VERSION}/media-url`)).toEqual([]);
    await user.click(play);
    expect(await screen.findByTestId('video-player')).toHaveAttribute('src', '/storage/kbt-media/x?signature=1');
    // A viewer watches and spends nothing.
    expect(screen.queryByLabelText('Apa yang perlu diperbaiki?')).toBeNull();
    expect(sent(api, 'POST', '/api/v1/stock/videos/estimate')).toEqual([]);
  });

  it('turns a note into a revision of that scene and starts from the version on screen', async () => {
    const user = userEvent.setup();
    const first = videoVersionFixture({ notes: [{ scene: 3, note: 'contrast 2.1, needed 4.5', code: 'TEXT_LOW_CONTRAST' }] });
    const second = videoVersionFixture({
      id: NEXT_VERSION_ID,
      number: 2,
      base_number: 1,
      instruction: 'Gelasnya lebih besar',
      instruction_scene: 2,
      scenes: [sceneFixture(1, { action: 'TETAP', source_position: 1 }), sceneFixture(2, { action: 'UBAH', source_position: 2 })],
    });
    let video = videoFixture({ versions: [second, first] });
    const api = renderWith(operator, <VideoView videoId={VIDEO_ID} />, {
      [`GET ${VIDEO}`]: () => jsonResponse(video),
      [`POST ${VIDEO}/versions`]: () => {
        video = videoFixture({ status: 'WORKING', versions: [runningVersion({ id: VIDEO_ID, number: 3, base_number: 1 }), second, first] });
        return jsonResponse(video, { status: 201 });
      },
    });
    expect(await screen.findByText('Gelasnya lebih besar')).toBeInTheDocument();
    expect(screen.getAllByTestId('video-scene')[1]).toHaveTextContent('diubah');
    await user.selectOptions(screen.getByLabelText('Versi'), '1');
    expect(screen.getByTestId('video-note')).toHaveTextContent('Adegan 3');
    expect(screen.getByTestId('video-note')).toHaveTextContent('Tulisan kurang kontras');
    await user.click(screen.getByRole('button', { name: 'Perbaiki adegan 3' }));
    const box = screen.getByLabelText('Apa yang perlu diperbaiki?');
    expect(box).toHaveValue('Tulisan kurang kontras dengan gambar di belakangnya; buat lebih mudah dibaca.');
    expect(screen.getByLabelText('Tentang adegan')).toHaveValue('3');
    await waitFor(() => {
      expect(sent(api, 'POST', '/api/v1/stock/videos/estimate').at(-1)?.body).toEqual({
        business_unit_id: BU.stock.id,
        seconds: null,
        base_version_id: VIDEO_VERSION_ID,
      });
    });
    await user.click(screen.getByRole('button', { name: 'Buat versi 3 dari versi 1' }));
    await screen.findByTestId('video-progress');
    const [request] = sent(api, 'POST', `${VIDEO}/versions`);
    expect(request?.body).toEqual({
      base_version_id: VIDEO_VERSION_ID,
      text: 'Tulisan kurang kontras dengan gambar di belakangnya; buat lebih mudah dibaca.',
      scene: 3,
    });
    expect(schemaErrors('VideoRevise', request?.body)).toEqual([]);
    expect(request?.key).toBeTruthy();
    expect(screen.getByLabelText('Versi')).toHaveValue('3'); // the new one is on screen
  });

  it('is honest about a simulated video and a review that did not happen', async () => {
    renderWith(viewer, <VideoView videoId={VIDEO_ID} />, {
      [`GET ${VIDEO}`]: () => jsonResponse(videoFixture({ versions: [videoVersionFixture({ simulated: true, review: 'SKIPPED', omitted: 'Bagian harga.' })] })),
    });
    expect(await screen.findByText(/Video simulasi/)).toBeInTheDocument();
    expect(screen.getByText(/belum diperiksa AI/)).toBeInTheDocument();
    expect(screen.getByText(/Bagian harga\./)).toBeInTheDocument();
  });

  it('shows untrusted text as text and reveals hidden characters', async () => {
    renderWith(viewer, <VideoView videoId={VIDEO_ID} />, {
      [`GET ${VIDEO}`]: () =>
        jsonResponse(videoFixture({ title: '<b>judul</b>', versions: [videoVersionFixture({ scenes: [sceneFixture(1, { description: `aman${RLO}nama` })] })] })),
    });
    expect(await screen.findByRole('heading', { level: 1, name: '<b>judul</b>' })).toBeInTheDocument();
    expect(screen.getByTestId('video-scene').textContent).not.toContain(RLO);
  });

  it('refuses an id that is no id without asking the API', async () => {
    renderWith(viewer, <VideoView videoId="../me" />, {});
    expect(await screen.findByText(/tidak ditemukan/)).toBeInTheDocument();
  });
});

describe('texts', () => {
  it('names a video that has no title by what will become of it', () => {
    expect(titleText({ title: null, status: 'WORKING' })).toBe('Judul menyusul');
    expect(titleText({ title: null, status: 'REVIEW' })).toBe('Tanpa judul');
  });

  it('counts whole minutes', () => {
    expect(elapsedText('2026-12-31T05:00:00Z', Date.parse('2026-12-31T05:00:59Z'))).toBe('kurang dari satu menit');
    expect(elapsedText('2026-12-31T05:00:00Z', Date.parse('2026-12-31T05:12:30Z'))).toBe('12 menit');
  });
});

describe('amounts', () => {
  it('rounds up to a cent, without floating point', () => {
    expect(roundedUsd('0.00000000')).toBe('US$0.00');
    expect(roundedUsd('1.23450001')).toBe('US$1.24');
    expect(roundedUsd('4.99000000')).toBe('US$4.99');
    expect(roundedUsd('bukan angka')).toBe('—');
  });

  it('says what is free and when nothing is left', () => {
    expect(estimateText(estimateFixture({ basis: 'SIMULATED', low_usd: '0', high_usd: '0' }))).toBe('Mesin simulasi: gratis, tanpa AI.');
    expect(estimateText(estimateFixture({ spent_today_usd: '9.00000000' }))).toContain('Sisa hari ini US$0.00');
    expect(estimateText(estimateFixture())).not.toContain('Owner');
    expect(estimateText(estimateFixture({ high_usd: '7.50000000' }))).toContain('Owner bisa menaikkan batasnya');
    expect(estimateText(estimateFixture({ basis: 'AVERAGE', low_usd: '1.5', high_usd: '1.5' }))).toContain('Rata-rata biaya AI US$1.50');
  });
});
