import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AssetDetailView } from '@/components/assets/AssetDetailView';
import { AppShell } from '@/components/AppShell';
import { setCsrfToken } from '@/lib/api';
import { setOpenerForTesting } from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import type { Asset, Me } from '@/lib/types';

import {
  ASSET_ID,
  assetFixture,
  assetVersion,
  BU,
  jsonResponse,
  makeMe,
  MEDIA_PRODUCER_PERMISSIONS,
  MEDIA_VIEWER_PERMISSIONS,
  NO_NOTIFICATIONS,
  signed,
  stubApi,
  unit,
} from './fixtures';

const ASSET_PATH = `/api/v1/assets/${ASSET_ID}`;
const RLO = String.fromCharCode(0x202e);
/** Fake timers for polling; Date, setImmediate and microtasks stay real. */
const TIMERS = ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] as const;
const realSetTimeout = globalThis.setTimeout;
/** Waits real milliseconds, whatever the timers are. */
const settle = (ms = 50) => new Promise((resolve) => realSetTimeout(resolve, ms));

const producer = makeMe({ global_permissions: [], business_units: [unit(BU.client, MEDIA_PRODUCER_PERMISSIONS)] });
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.client, MEDIA_VIEWER_PERMISSIONS)] });
const approver = makeMe({
  global_permissions: [],
  business_units: [unit(BU.client, [...MEDIA_PRODUCER_PERMISSIONS, 'creative.approve'])],
});

type Routes = Parameters<typeof stubApi>[0];

function renderDetail(me: Me, asset: Asset | (() => Asset), extra: Routes = {}, assetId = ASSET_ID) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${ASSET_PATH}`]: () => jsonResponse(typeof asset === 'function' ? asset() : asset),
    ...extra,
  });
  render(
    <SessionProvider>
      <AppShell>
        <AssetDetailView assetId={assetId} />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

function bodyOf(calls: ReturnType<typeof stubApi>['calls'], method: string, path: string): unknown {
  const call = calls.find((entry) => entry.method === method && entry.url.pathname === path);
  return call ? JSON.parse(String(call.init?.body)) : undefined;
}

afterEach(() => {
  vi.useRealTimers();
  setCsrfToken(null);
  setOpenerForTesting(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe('Asset detail for a reader', () => {
  it('shows the file facts, plays the preview on request and offers nothing a reader may not do', async () => {
    const user = userEvent.setup();
    const { calls } = renderDetail(viewer, assetFixture(), {
      [`GET ${ASSET_PATH}/preview-url`]: () => jsonResponse(signed('preview.mp4')),
    });

    expect(await screen.findByRole('heading', { name: 'Pagi di kebun' })).toBeInTheDocument();
    expect(screen.getByTestId('fact-duration')).toHaveTextContent('0:02');
    expect(screen.getByTestId('fact-resolution')).toHaveTextContent('320 × 240');
    expect(screen.getByTestId('asset-facts')).toHaveTextContent('53,9 KB');
    expect(screen.getByTestId('asset-status')).toHaveTextContent('Siap');
    expect(screen.queryByRole('button', { name: 'Unduh file asli' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('edit-asset')).not.toBeInTheDocument();
    expect(screen.queryByTestId('archive-asset')).not.toBeInTheDocument();
    expect(screen.queryByTestId('rights-form')).not.toBeInTheDocument();
    // Nothing is signed until the user asks to play.
    expect(calls.some((call) => call.url.pathname.endsWith('/preview-url'))).toBe(false);

    await user.click(screen.getByRole('button', { name: 'Putar pratinjau' }));

    const video = await screen.findByTestId('asset-preview');
    expect(video.tagName).toBe('VIDEO');
    expect(video).toHaveAttribute('src', signed('preview.mp4').url);
    const preview = calls.find((call) => call.url.pathname === `${ASSET_PATH}/preview-url`);
    expect(Object.fromEntries(preview?.url.searchParams ?? [])).toEqual({ variant: 'preview' });
  });

  it('re-signs a preview that stops playing, but only once a minute', async () => {
    const user = userEvent.setup();
    let signedCount = 0;
    const { calls } = renderDetail(viewer, assetFixture(), {
      [`GET ${ASSET_PATH}/preview-url`]: () => {
        signedCount += 1;
        return jsonResponse(signed(`preview-${signedCount}.mp4`));
      },
    });
    const now = vi.spyOn(Date, 'now').mockReturnValue(1_000_000);

    await user.click(await screen.findByRole('button', { name: 'Putar pratinjau' }));
    const first = await screen.findByTestId('asset-preview');

    now.mockReturnValue(1_000_000 + 61_000);
    fireEvent.error(first);
    await waitFor(() => expect(screen.getByTestId('asset-preview')).toHaveAttribute('src', signed('preview-2.mp4').url));

    now.mockReturnValue(1_000_000 + 65_000);
    fireEvent.error(screen.getByTestId('asset-preview'));
    expect(await screen.findByText('Pratinjau tidak dapat diputar. Coba lagi beberapa saat lagi.')).toBeInTheDocument();
    expect(screen.queryByTestId('asset-preview')).not.toBeInTheDocument();
    expect(calls.filter((call) => call.url.pathname.endsWith('/preview-url'))).toHaveLength(2);
  });

  it('never plays a preview URL from another origin', async () => {
    const user = userEvent.setup();
    renderDetail(viewer, assetFixture(), {
      [`GET ${ASSET_PATH}/preview-url`]: () =>
        jsonResponse({ url: 'https://evil.example/preview.mp4', expires_at: '2026-01-01T00:05:00Z', expires_in_seconds: 300 }),
    });

    await user.click(await screen.findByRole('button', { name: 'Putar pratinjau' }));

    expect(await screen.findByText('Pratinjau tidak dapat diputar. Coba lagi beberapa saat lagi.')).toBeInTheDocument();
    expect(screen.queryByTestId('asset-preview')).not.toBeInTheDocument();
  });

  it('explains that audio needs the original-file permission', async () => {
    renderDetail(
      viewer,
      assetFixture({
        kind: 'AUDIO',
        thumbnail: null,
        latest_version: assetVersion({ mime_type: 'audio/mpeg', display_width: null, display_height: null }),
      }),
    );

    expect(
      await screen.findByText('Audio diputar dari file aslinya; Anda memerlukan izin unduh file asli.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Putar audio' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('fact-resolution')).not.toBeInTheDocument();
  });

  it('shows hidden direction characters in the title as visible markers', async () => {
    renderDetail(viewer, assetFixture({ title: `Iklan ${RLO}4pm.exe` }));

    expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent('Iklan ⟦U+202E⟧4pm.exe');
  });

  it('refuses an id that is not a UUID without asking the API', async () => {
    const { calls } = renderDetail(viewer, assetFixture(), {}, '../users');

    expect(await screen.findByText('Data tidak ditemukan.')).toBeInTheDocument();
    await waitFor(() =>
      expect(calls.map((call) => call.url.pathname)).toEqual(['/api/v1/me', '/api/v1/notifications/summary']),
    );
  });
});

describe('Asset scan outcome', () => {
  it('keeps polling a file being scanned until the worker decides', async () => {
    let reads = 0;
    renderDetail(viewer, () => {
      reads += 1;
      return reads === 1
        ? assetFixture({ status: 'PROCESSING', version: 1, latest_version: null, thumbnail: null })
        : assetFixture();
    });

    expect(await screen.findByText(/File sedang dipindai antivirus/)).toBeInTheDocument();
    expect(screen.getByTestId('asset-status')).toHaveTextContent('Diproses');
    await waitFor(() => expect(screen.getByTestId('asset-status')).toHaveTextContent('Siap'), { timeout: 6000 });
    expect(screen.queryByText(/File sedang dipindai antivirus/)).not.toBeInTheDocument();
  }, 10_000);

  it('stops asking for an asset that is not found', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: [...TIMERS] });
    const { calls } = renderDetail(viewer, assetFixture(), {
      [`GET ${ASSET_PATH}`]: () => jsonResponse({ code: 'NOT_FOUND', message: 'x', request_id: 'req-f' }, { status: 404 }),
    });

    expect(await screen.findByText(/^Data tidak ditemukan\./)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(calls.filter((call) => call.url.pathname === ASSET_PATH)).toHaveLength(1);
  });

  it('waits for a slow answer instead of cancelling it and asking again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: [...TIMERS] });
    let answer: (response: Response) => void = () => undefined;
    let reads = 0;
    renderDetail(viewer, assetFixture(), {
      [`GET ${ASSET_PATH}`]: () => {
        reads += 1;
        return reads === 1
          ? jsonResponse(assetFixture({ status: 'PROCESSING', version: 1, latest_version: null, thumbnail: null }))
          : new Promise<Response>((resolve) => {
              answer = resolve;
            });
      },
    });
    expect(await screen.findByText(/File sedang dipindai antivirus/)).toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(3000));
    await act(() => vi.advanceTimersByTimeAsync(9000));
    expect(reads).toBe(2);

    await act(async () => {
      answer(jsonResponse(assetFixture()));
      await settle();
    });
    await waitFor(() => expect(screen.getByTestId('asset-status')).toHaveTextContent('Siap'));
  });

  it('says why a file was quarantined and offers no playback or download', async () => {
    renderDetail(
      producer,
      assetFixture({
        status: 'QUARANTINED',
        thumbnail: null,
        latest_version: assetVersion({ scan_status: 'INFECTED', reason_code: 'MALWARE_DETECTED' }),
      }),
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'File dikarantina: Pemindai antivirus menemukan malware di file ini. File tidak dapat diputar, diunduh atau dipakai.',
    );
    expect(screen.getByTestId('asset-status')).toHaveTextContent('Dikarantina');
    expect(screen.queryByRole('button', { name: 'Putar pratinjau' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Unduh file asli' })).not.toBeInTheDocument();
  });

  it.each([
    ['MULTIPLE_IMAGES', 'File PNG memuat lebih dari satu gambar.'],
    ['TOO_LONG', 'Durasi melebihi batas.'],
    ['DERIVATIVE_TOO_LARGE', 'Thumbnail atau pratinjau dari file ini melampaui batas ukuran.'],
    ['SOMETHING_NEW', 'Kode alasan: SOMETHING_NEW.'],
  ])('says why a file was rejected (%s)', async (code, reason) => {
    renderDetail(
      producer,
      assetFixture({
        status: 'REJECTED',
        thumbnail: null,
        latest_version: assetVersion({ scan_status: 'REJECTED', reason_code: code }),
      }),
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      `File ditolak: ${reason} Upload ulang file yang benar.`,
    );
    expect(screen.getByTestId('asset-status')).toHaveTextContent('Ditolak');
    expect(screen.queryByRole('button', { name: 'Putar pratinjau' })).not.toBeInTheDocument();
  });

  it('shows the ingest warnings of a ready file', async () => {
    renderDetail(viewer, assetFixture({ latest_version: assetVersion({ warnings: ['HDR_SOURCE'] }) }));

    expect(await screen.findByTestId('asset-warning')).toHaveTextContent(/^Sumber HDR: warna pratinjau dikonversi/);
  });
});

describe('Asset detail for a producer', () => {
  it('downloads the original through a signed, audited URL', async () => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    const { calls } = renderDetail(producer, assetFixture(), {
      [`POST ${ASSET_PATH}/original-url`]: () => jsonResponse(signed('original.mp4')),
    });

    await user.click(await screen.findByRole('button', { name: 'Unduh file asli' }));

    await waitFor(() => expect(opened).toEqual([signed('original.mp4').url]));
    expect(bodyOf(calls, 'POST', `${ASSET_PATH}/original-url`)).toEqual({ purpose: 'DOWNLOAD' });
    const headers = calls.find((call) => call.method === 'POST')?.init?.headers as Record<string, string>;
    expect(headers['X-CSRF-Token']).toBe('csrf-test-token');
  });

  it('opens no download URL from another origin', async () => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    renderDetail(producer, assetFixture(), {
      [`POST ${ASSET_PATH}/original-url`]: () =>
        jsonResponse({ url: 'https://evil.example/original.mp4', expires_at: '2026-01-01T00:05:00Z', expires_in_seconds: 300 }),
    });

    await user.click(await screen.findByRole('button', { name: 'Unduh file asli' }));

    expect(await screen.findByText('Tautan unduhan tidak valid. Muat ulang halaman lalu coba lagi.')).toBeInTheDocument();
    expect(opened).toEqual([]);
  });

  it('plays audio from the original with the PLAY purpose', async () => {
    const user = userEvent.setup();
    const { calls } = renderDetail(
      producer,
      assetFixture({ kind: 'AUDIO', thumbnail: null, latest_version: assetVersion({ mime_type: 'audio/mpeg' }) }),
      { [`POST ${ASSET_PATH}/original-url`]: () => jsonResponse(signed('original.mp3')) },
    );

    await user.click(await screen.findByRole('button', { name: 'Putar audio' }));

    const audio = await screen.findByTestId('asset-preview');
    expect(audio.tagName).toBe('AUDIO');
    expect(audio).toHaveAttribute('src', signed('original.mp3').url);
    expect(bodyOf(calls, 'POST', `${ASSET_PATH}/original-url`)).toEqual({ purpose: 'PLAY' });
  });

  it('saves only the changed metadata with the version the user saw', async () => {
    const user = userEvent.setup();
    const asset = assetFixture({ description: 'Kebun kopi', tags: ['kopi'] });
    const { calls } = renderDetail(producer, asset, {
      [`PATCH ${ASSET_PATH}`]: () => jsonResponse({ ...asset, title: 'Pagi di kebun kopi', tags: ['kopi', 'pagi'], version: 3 }),
    });
    const form = await screen.findByTestId('edit-asset');

    await user.click(within(form).getByRole('button', { name: 'Simpan perubahan' }));
    expect(within(form).getByText('Tidak ada perubahan untuk disimpan.')).toBeInTheDocument();
    expect(calls.some((call) => call.method === 'PATCH')).toBe(false);

    await user.type(within(form).getByLabelText('Judul'), ' kopi');
    await user.type(within(form).getByLabelText('Tag'), ', pagi');
    await user.click(within(form).getByRole('button', { name: 'Simpan perubahan' }));

    expect(await screen.findByText('Perubahan tersimpan.')).toBeInTheDocument();
    expect(bodyOf(calls, 'PATCH', ASSET_PATH)).toEqual({
      expected_version: 2,
      title: 'Pagi di kebun kopi',
      tags: ['kopi', 'pagi'],
    });
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Pagi di kebun kopi');
  });

  it('keeps what the user typed while the file was being scanned', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: [...TIMERS] });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    let reads = 0;
    const { calls } = renderDetail(
      producer,
      () => {
        reads += 1;
        return reads === 1
          ? assetFixture({ status: 'PROCESSING', version: 1, latest_version: null, thumbnail: null })
          : assetFixture({ tags: ['kopi'] }); // the scan finished and someone added a tag
      },
      { [`PATCH ${ASSET_PATH}`]: () => jsonResponse(assetFixture({ title: 'Pagi di kebun kopi', tags: ['kopi'], version: 3 })) },
    );
    const form = await screen.findByTestId('edit-asset');
    await user.type(within(form).getByLabelText('Judul'), ' kopi');

    await act(() => vi.advanceTimersByTimeAsync(3000));
    await waitFor(() => expect(screen.getByTestId('asset-status')).toHaveTextContent('Siap'));

    expect(within(form).getByLabelText('Judul')).toHaveValue('Pagi di kebun kopi');
    expect(within(form).getByLabelText('Tag')).toHaveValue('kopi');
    expect(within(form).queryByTestId('edit-asset-stale')).not.toBeInTheDocument();
    await user.click(within(form).getByRole('button', { name: 'Simpan perubahan' }));
    expect(await screen.findByText('Perubahan tersimpan.')).toBeInTheDocument();
    expect(bodyOf(calls, 'PATCH', ASSET_PATH)).toEqual({ expected_version: 2, title: 'Pagi di kebun kopi' });
  });

  it('does not hide a change someone else made to the field the user is editing', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: [...TIMERS] });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    let reads = 0;
    renderDetail(producer, () => {
      reads += 1;
      return reads === 1
        ? assetFixture({ status: 'PROCESSING', version: 1, latest_version: null, thumbnail: null })
        : assetFixture({ title: 'Kebun di pagi hari' });
    });
    const form = await screen.findByTestId('edit-asset');
    await user.type(within(form).getByLabelText('Judul'), ' kopi');

    await act(() => vi.advanceTimersByTimeAsync(3000));

    expect(await within(form).findByTestId('edit-asset-stale')).toHaveTextContent(
      'Metadata aset ini baru saja diubah di tempat lain',
    );
    expect(within(form).getByLabelText('Judul')).toHaveValue('Pagi di kebun kopi');
    expect(within(form).getByRole('button', { name: 'Simpan perubahan' })).toBeDisabled();

    await user.click(within(form).getByRole('button', { name: 'Buang perubahan saya dan muat versi terbaru' }));
    expect(within(form).getByLabelText('Judul')).toHaveValue('Kebun di pagi hari');
    expect(within(form).queryByTestId('edit-asset-stale')).not.toBeInTheDocument();
    expect(within(form).getByRole('button', { name: 'Simpan perubahan' })).toBeEnabled();
  });

  it('says nothing changed when the API found nothing to change', async () => {
    const user = userEvent.setup();
    const asset = assetFixture({ tags: ['kopi'] });
    renderDetail(producer, asset, { [`PATCH ${ASSET_PATH}`]: () => jsonResponse(asset) });
    const form = await screen.findByTestId('edit-asset');

    await user.type(within(form).getByLabelText('Tag'), ',');
    await user.click(within(form).getByRole('button', { name: 'Simpan perubahan' }));

    expect(await within(form).findByText('Tidak ada perubahan untuk disimpan.')).toBeInTheDocument();
    expect(within(form).getByLabelText('Tag')).toHaveValue('kopi');
    expect(screen.queryByText('Perubahan tersimpan.')).not.toBeInTheDocument();
  });

  it('explains a concurrent change in asset terms', async () => {
    const user = userEvent.setup();
    renderDetail(producer, assetFixture(), {
      [`PATCH ${ASSET_PATH}`]: () => jsonResponse({ code: 'VERSION_CONFLICT', message: 'x', request_id: 'req-v' }, { status: 409 }),
    });
    const form = await screen.findByTestId('edit-asset');

    await user.type(within(form).getByLabelText('Judul'), '!');
    await user.click(within(form).getByRole('button', { name: 'Simpan perubahan' }));

    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'Aset ini telah diubah oleh orang lain. Muat ulang halaman untuk melihat versi terbaru.',
    );
  });

  it('archives with a reason', async () => {
    const user = userEvent.setup();
    const { calls } = renderDetail(producer, assetFixture(), {
      [`POST ${ASSET_PATH}/archive`]: () =>
        jsonResponse(assetFixture({ archived_at: '2026-01-02T00:00:00Z', version: 3 })),
    });
    const form = await screen.findByTestId('archive-asset');
    expect(within(form).getByRole('button', { name: 'Arsipkan aset' })).toBeDisabled();

    await user.type(within(form).getByLabelText('Alasan'), 'Duplikat');
    await user.click(within(form).getByRole('button', { name: 'Arsipkan aset' }));

    expect(await screen.findByText('Aset diarsipkan.')).toBeInTheDocument();
    expect(bodyOf(calls, 'POST', `${ASSET_PATH}/archive`)).toEqual({ reason: 'Duplikat' });
    expect(screen.getByText(/Aset ini diarsipkan pada/)).toBeInTheDocument();
    expect(screen.queryByTestId('archive-asset')).not.toBeInTheDocument();
  });

  it('shows no rights decision form without creative.approve, but reminds what to check', async () => {
    renderDetail(producer, assetFixture({ source: 'LICENSED', license_note: 'Lisensi #123' }));

    const panel = await screen.findByTestId('rights-panel');
    expect(within(panel).getByTestId('rights-status')).toHaveTextContent('Belum dikonfirmasi');
    expect(within(panel).getByText(/Periksa bukti lisensi/)).toBeInTheDocument();
    expect(within(panel).getByTestId('license-note')).toHaveTextContent('Lisensi #123');
    expect(within(panel).queryByTestId('rights-form')).not.toBeInTheDocument();
  });
});

describe('Rights decisions', () => {
  it('lets a creative.approve holder confirm rights with a note', async () => {
    const user = userEvent.setup();
    const confirmed = assetFixture({
      rights_status: 'CONFIRMED',
      rights_decided_by: { id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd', display_name: 'Owner Demo' },
      rights_decided_at: '2026-01-02T00:00:00Z',
      rights_note: 'Direkam tim sendiri.',
      version: 3,
    });
    const { calls } = renderDetail(approver, assetFixture(), {
      [`POST ${ASSET_PATH}/rights`]: () => jsonResponse(confirmed),
    });
    const form = await screen.findByTestId('rights-form');
    expect(within(form).getByRole('radio', { name: 'Konfirmasi hak pakai' })).toBeChecked();
    expect(within(form).getByRole('button', { name: 'Simpan keputusan' })).toBeDisabled();

    await user.type(within(form).getByLabelText('Catatan keputusan'), 'Direkam tim sendiri.');
    await user.click(within(form).getByRole('button', { name: 'Simpan keputusan' }));

    expect(await screen.findByText('Keputusan hak pakai tersimpan.')).toBeInTheDocument();
    expect(bodyOf(calls, 'POST', `${ASSET_PATH}/rights`)).toEqual({
      decision: 'CONFIRM',
      note: 'Direkam tim sendiri.',
      expected_version: 2,
    });
    expect(screen.getByTestId('rights-status')).toHaveTextContent('Dikonfirmasi');
    expect(screen.getByTestId('rights-decision')).toHaveTextContent('Dikonfirmasi oleh Owner Demo');
    expect(screen.getByTestId('rights-note')).toHaveTextContent('Direkam tim sendiri.');
    // The form starts again from the new state: confirmed rights can only be revoked.
    const next = screen.getByTestId('rights-form');
    expect(within(next).getByRole('radio', { name: 'Cabut hak pakai' })).toBeChecked();
    expect(within(next).queryByRole('radio', { name: 'Konfirmasi hak pakai' })).not.toBeInTheDocument();
    expect(within(next).getByLabelText('Catatan keputusan')).toHaveValue('');
  });

  it.each([
    ['CONFIRMED', 'Cabut hak pakai', 'Konfirmasi hak pakai'],
    ['REVOKED', 'Konfirmasi hak pakai', 'Cabut hak pakai'],
  ] as const)('offers only the decision that changes %s rights', async (status, offered, withheld) => {
    renderDetail(approver, assetFixture({ rights_status: status }));

    const form = await screen.findByTestId('rights-form');
    expect(within(form).getByRole('radio', { name: offered })).toBeChecked();
    expect(within(form).queryByRole('radio', { name: withheld })).not.toBeInTheDocument();
  });

  it('keeps a typed decision note when another panel saves', async () => {
    const user = userEvent.setup();
    const { calls } = renderDetail(approver, assetFixture(), {
      [`PATCH ${ASSET_PATH}`]: () => jsonResponse(assetFixture({ title: 'Pagi di kebun kopi', version: 3 })),
      [`POST ${ASSET_PATH}/rights`]: () =>
        jsonResponse(assetFixture({ title: 'Pagi di kebun kopi', rights_status: 'CONFIRMED', version: 4 })),
    });
    const rights = await screen.findByTestId('rights-form');
    await user.type(within(rights).getByLabelText('Catatan keputusan'), 'Direkam tim sendiri.');

    const edit = screen.getByTestId('edit-asset');
    await user.type(within(edit).getByLabelText('Judul'), ' kopi');
    await user.click(within(edit).getByRole('button', { name: 'Simpan perubahan' }));
    expect(await screen.findByText('Perubahan tersimpan.')).toBeInTheDocument();

    expect(within(rights).getByLabelText('Catatan keputusan')).toHaveValue('Direkam tim sendiri.');
    expect(within(rights).queryByTestId('rights-form-stale')).not.toBeInTheDocument();
    await user.click(within(rights).getByRole('button', { name: 'Simpan keputusan' }));
    expect(await screen.findByText('Keputusan hak pakai tersimpan.')).toBeInTheDocument();
    expect(bodyOf(calls, 'POST', `${ASSET_PATH}/rights`)).toEqual({
      decision: 'CONFIRM',
      note: 'Direkam tim sendiri.',
      expected_version: 3,
    });
  });

  it('asks the approver to look again when the license note changed under the decision', async () => {
    const user = userEvent.setup();
    const { calls } = renderDetail(approver, assetFixture({ source: 'LICENSED', license_note: 'Lisensi #1' }), {
      [`PATCH ${ASSET_PATH}`]: () =>
        jsonResponse(assetFixture({ source: 'LICENSED', license_note: 'Lisensi #2', version: 3 })),
      [`POST ${ASSET_PATH}/rights`]: () =>
        jsonResponse(
          assetFixture({ source: 'LICENSED', license_note: 'Lisensi #2', rights_status: 'CONFIRMED', version: 4 }),
        ),
    });
    const rights = await screen.findByTestId('rights-form');
    await user.type(within(rights).getByLabelText('Catatan keputusan'), 'Lisensi diperiksa.');

    const edit = screen.getByTestId('edit-asset');
    await user.clear(within(edit).getByLabelText('Catatan lisensi'));
    await user.type(within(edit).getByLabelText('Catatan lisensi'), 'Lisensi #2');
    await user.click(within(edit).getByRole('button', { name: 'Simpan perubahan' }));

    expect(await within(rights).findByTestId('rights-form-stale')).toHaveTextContent(
      'Hak pakai atau catatan lisensi aset ini baru saja berubah.',
    );
    expect(within(rights).getByRole('button', { name: 'Simpan keputusan' })).toBeDisabled();
    await user.click(within(rights).getByRole('button', { name: 'Saya sudah memeriksa perubahannya' }));
    expect(within(rights).getByLabelText('Catatan keputusan')).toHaveValue('Lisensi diperiksa.');
    await user.click(within(rights).getByRole('button', { name: 'Simpan keputusan' }));

    expect(await screen.findByText('Keputusan hak pakai tersimpan.')).toBeInTheDocument();
    expect(bodyOf(calls, 'POST', `${ASSET_PATH}/rights`)).toEqual({
      decision: 'CONFIRM',
      note: 'Lisensi diperiksa.',
      expected_version: 3,
    });
  });

  it('offers no rights decision and no download for a render output, even to an approver', async () => {
    renderDetail(approver, assetFixture({ kind: 'RENDER_OUTPUT', source: 'RENDERED' }));

    const panel = await screen.findByTestId('rights-panel');
    expect(within(panel).getByText('Hak pakai hasil render mengikuti aset-aset sumbernya.')).toBeInTheDocument();
    expect(within(panel).queryByTestId('rights-form')).not.toBeInTheDocument();
    expect(within(panel).queryByTestId('rights-status')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Unduh file asli' })).not.toBeInTheDocument();
  });

  it('shows the field error the API returns for the note', async () => {
    const user = userEvent.setup();
    renderDetail(approver, assetFixture(), {
      [`POST ${ASSET_PATH}/rights`]: () =>
        jsonResponse(
          {
            code: 'VALIDATION_FAILED',
            message: 'x',
            request_id: 'req-n',
            field_errors: [{ field: 'note', code: 'bidi_control_characters' }],
          },
          { status: 400 },
        ),
    });
    const form = await screen.findByTestId('rights-form');

    await user.type(within(form).getByLabelText('Catatan keputusan'), 'oke');
    await user.click(within(form).getByRole('button', { name: 'Simpan keputusan' }));

    await waitFor(() => expect(within(form).getByLabelText('Catatan keputusan')).toHaveAttribute('aria-invalid', 'true'));
    expect(within(form).getByText('Mengandung karakter pengubah arah teks yang tidak diizinkan.')).toBeInTheDocument();
    // Focus moves to the refused field, so a screen reader reads its error.
    await waitFor(() => expect(within(form).getByLabelText('Catatan keputusan')).toHaveFocus());
    // The error is shown at its field, not repeated as a banner.
    expect(within(form).queryByText(/Periksa kembali isian formulir/)).not.toBeInTheDocument();
  });
});
