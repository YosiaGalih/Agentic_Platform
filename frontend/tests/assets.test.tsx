import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AssetsView } from '@/components/assets/AssetsView';
import { AppShell } from '@/components/AppShell';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Asset, Me } from '@/lib/types';

import { FakeXhr, installFakeXhr, openedRequests } from './fakeXhr';
import {
  ASSET_ID,
  assetFixture,
  BU,
  jsonResponse,
  makeMe,
  MEDIA_PRODUCER_PERMISSIONS,
  MEDIA_VIEWER_PERMISSIONS,
  NO_NOTIFICATIONS,
  stubApi,
  unit,
} from './fixtures';

const HELLO_SHA256 = '2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824';
const SCANNING_ID = '12121212-1212-4121-8121-121212121212';
const SCANNED_ID = '13131313-1313-4131-8131-131313131313';
/** Fake timers for the refresh loop; Date, setImmediate and microtasks stay real. */
const TIMERS = ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] as const;
const realSetTimeout = globalThis.setTimeout;
/** Waits real milliseconds, whatever the timers are. */
const settle = (ms = 50) => new Promise((resolve) => realSetTimeout(resolve, ms));
const INTENT_ID = '88888888-8888-4888-8888-888888888888';
const NEW_ASSET_ID = '99999999-9999-4999-8999-999999999999';
const RLO = String.fromCharCode(0x202e);

const producer = makeMe({
  user: { id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', email: 'client@kbt.test', display_name: 'Client Creative Demo', status: 'ACTIVE' },
  global_permissions: [],
  business_units: [unit(BU.client, MEDIA_PRODUCER_PERMISSIONS)],
});
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, MEDIA_VIEWER_PERMISSIONS)] });

const INTENT = {
  id: INTENT_ID,
  business_unit_id: BU.client.id,
  kind: 'VIDEO',
  status: 'PENDING',
  filename: 'Pagi di kebun.mp4',
  mime_type: 'video/mp4',
  size_bytes: 5,
  upload_url: `http://localhost:3000/kbt-incoming/intents/${INTENT_ID}?X-Amz-Signature=abc`,
  method: 'PUT',
  headers: { 'Content-Type': 'video/mp4' },
  upload_url_expires_at: '2026-01-01T00:05:00Z',
  expires_at: '2026-01-01T01:00:00Z',
  created_at: '2026-01-01T00:00:00Z',
};

type Routes = Parameters<typeof stubApi>[0];

function renderAssets(me: Me, items: Asset[], extra: Routes = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/assets': () => jsonResponse({ items, next_cursor: null }),
    ...extra,
  });
  const view = render(
    <SessionProvider>
      <AppShell>
        <AssetsView />
      </AppShell>
    </SessionProvider>,
  );
  return { ...api, unmount: view.unmount };
}

type Calls = ReturnType<typeof stubApi>['calls'];

function keyOf(call: Calls[number] | undefined): string | undefined {
  return (call?.init?.headers as Record<string, string> | undefined)?.['Idempotency-Key'];
}

function declarations(calls: Calls): Calls {
  return calls.filter((call) => call.method === 'POST' && call.url.pathname === '/api/v1/assets/upload-intents');
}

function processingPolls(calls: Calls): Calls {
  return calls.filter(
    (call) => call.url.pathname === '/api/v1/assets' && call.url.searchParams.get('status') === 'PROCESSING',
  );
}

function card(assetId: string): HTMLElement {
  const found = screen.getAllByTestId('asset-card').find((element) => element.dataset.assetId === assetId);
  if (!found) {
    throw new Error(`no card for ${assetId}`);
  }
  return found;
}

function videoFile(name = 'Pagi di kebun.mp4'): File {
  return new File(['hello'], name, { type: 'video/mp4' });
}

afterEach(() => {
  vi.useRealTimers();
  setCsrfToken(null);
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe('Asset Library list', () => {
  it('shows each asset with its thumbnail, scan status and rights', async () => {
    const processing = assetFixture({
      id: NEW_ASSET_ID,
      title: 'Masih dipindai',
      status: 'PROCESSING',
      latest_version: null,
      thumbnail: null,
    });
    const { calls } = renderAssets(producer, [assetFixture(), processing]);

    await screen.findAllByTestId('asset-card');
    const ready = card(ASSET_ID);
    expect(within(ready).getByTestId('asset-status')).toHaveTextContent('Siap');
    expect(within(ready).getByTestId('asset-thumbnail')).toHaveAttribute('src', assetFixture().thumbnail?.url);
    expect(ready).toHaveTextContent('Hak: Belum dikonfirmasi');
    expect(within(ready).getByRole('link')).toHaveAttribute('href', `/assets/${ASSET_ID}`);
    expect(within(card(NEW_ASSET_ID)).getByTestId('asset-status')).toHaveTextContent('Diproses');
    expect(within(card(NEW_ASSET_ID)).getByTestId('asset-placeholder')).toHaveTextContent('Video');
    const list = calls.find((call) => call.url.pathname === '/api/v1/assets');
    expect(Object.fromEntries(list?.url.searchParams ?? [])).toEqual({ limit: '24' });
  });

  it('never loads a thumbnail from another origin', async () => {
    renderAssets(producer, [assetFixture({ thumbnail: { url: 'https://evil.example/x.jpg', expires_at: '2026-01-01T00:05:00Z', expires_in_seconds: 300 } })]);

    await screen.findAllByTestId('asset-card');
    expect(within(card(ASSET_ID)).queryByTestId('asset-thumbnail')).not.toBeInTheDocument();
    expect(within(card(ASSET_ID)).getByTestId('asset-placeholder')).toBeInTheDocument();
  });

  it('shows hidden direction characters in a title as visible markers', async () => {
    renderAssets(producer, [assetFixture({ title: `Iklan ${RLO}4pm.exe` })]);

    expect(await screen.findByTestId('asset-title')).toHaveTextContent('Iklan ⟦U+202E⟧4pm.exe');
  });

  it('sends the filters and the search text to the API', async () => {
    const user = userEvent.setup();
    const { calls } = renderAssets(producer, [assetFixture()]);
    await screen.findAllByTestId('asset-card');

    await user.selectOptions(screen.getByLabelText('Filter jenis'), 'IMAGE');
    await user.selectOptions(screen.getByLabelText('Filter status'), 'QUARANTINED');
    await user.click(screen.getByLabelText('Tampilkan arsip'));
    await user.type(screen.getByLabelText('Cari judul atau tag'), '  kopi 50%  ');
    await user.click(screen.getByRole('button', { name: 'Cari' }));

    await waitFor(() => {
      const last = calls.filter((call) => call.url.pathname === '/api/v1/assets').at(-1);
      expect(Object.fromEntries(last?.url.searchParams ?? [])).toEqual({
        kind: 'IMAGE',
        status: 'QUARANTINED',
        q: 'kopi 50%',
        include_archived: 'true',
        limit: '24',
      });
    });
  });

  it('says access is denied and requests no assets without assets.read', async () => {
    const { calls } = renderAssets(makeMe({ global_permissions: [], business_units: [unit(BU.kopi)] }), []);

    expect(await screen.findByText('Akses ditolak')).toBeInTheDocument();
    await waitFor(() =>
      expect(calls.map((call) => call.url.pathname)).toEqual(['/api/v1/me', '/api/v1/notifications/summary']),
    );
  });

  it('shows the library but no upload form to a reader', async () => {
    renderAssets(viewer, [assetFixture({ business_unit_id: BU.kopi.id })]);

    await screen.findAllByTestId('asset-card');
    expect(screen.queryByTestId('upload-panel')).not.toBeInTheDocument();
  });

  it('says access is denied for the unit chosen in the top bar and requests no assets', async () => {
    window.localStorage.setItem('kbt.selectedBusinessUnit', BU.kopi.id);
    const member = makeMe({
      global_permissions: [],
      business_units: [unit(BU.client, MEDIA_PRODUCER_PERMISSIONS), unit(BU.kopi)],
    });
    const { calls } = renderAssets(member, [assetFixture()]);

    expect(
      await screen.findByText('Anda tidak memiliki akses untuk melihat aset di unit bisnis ini.'),
    ).toBeInTheDocument();
    expect(calls.some((call) => call.url.pathname === '/api/v1/assets')).toBe(false);
  });

  it('offers uploads only to the units where the user may upload', async () => {
    const member = makeMe({
      global_permissions: [],
      business_units: [unit(BU.client, MEDIA_PRODUCER_PERMISSIONS), unit(BU.kopi, MEDIA_VIEWER_PERMISSIONS)],
    });
    renderAssets(member, []);

    const picker = within(await screen.findByTestId('upload-panel')).getByLabelText('Unit bisnis');
    expect(within(picker).getAllByRole('option').map((option) => option.textContent)).toEqual([BU.client.name]);
  });
});

describe('Following assets being scanned', () => {
  const scanning = assetFixture({
    id: SCANNING_ID,
    title: 'Masih dipindai',
    status: 'PROCESSING',
    latest_version: null,
    thumbnail: null,
    version: 1,
  });
  const scanned = { ...scanning, id: SCANNED_ID, title: 'Selesai dipindai' };

  it('asks once for the assets still processing, and singly only for those that left that list', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: [...TIMERS] });
    const { calls } = renderAssets(producer, [scanning, scanned], {
      'GET /api/v1/assets': ({ url }) =>
        jsonResponse({
          items: url.searchParams.get('status') === 'PROCESSING' ? [scanning] : [scanning, scanned],
          next_cursor: null,
        }),
      [`GET /api/v1/assets/${SCANNED_ID}`]: () => jsonResponse({ ...scanned, status: 'READY', version: 2 }),
    });
    await screen.findAllByTestId('asset-card');

    await act(() => vi.advanceTimersByTimeAsync(3000));
    await waitFor(() => expect(within(card(SCANNED_ID)).getByTestId('asset-status')).toHaveTextContent('Siap'));

    const polls = processingPolls(calls);
    expect(polls).toHaveLength(1);
    expect(Object.fromEntries(polls[0]?.url.searchParams ?? [])).toEqual({ status: 'PROCESSING', limit: '100' });
    expect(calls.filter((call) => call.url.pathname === `/api/v1/assets/${SCANNED_ID}`)).toHaveLength(1);
    expect(calls.some((call) => call.url.pathname === `/api/v1/assets/${SCANNING_ID}`)).toBe(false);
    expect(within(card(SCANNING_ID)).getByTestId('asset-status')).toHaveTextContent('Diproses');
  });

  it('removes an asset the user may no longer see', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: [...TIMERS] });
    renderAssets(producer, [scanning, scanned], {
      'GET /api/v1/assets': ({ url }) =>
        jsonResponse({
          items: url.searchParams.get('status') === 'PROCESSING' ? [scanning] : [scanning, scanned],
          next_cursor: null,
        }),
      [`GET /api/v1/assets/${SCANNED_ID}`]: () =>
        jsonResponse({ code: 'NOT_FOUND', message: 'x', request_id: 'req-g' }, { status: 404 }),
    });
    await screen.findAllByTestId('asset-card');

    await act(() => vi.advanceTimersByTimeAsync(3000));
    await waitFor(() => expect(screen.getAllByTestId('asset-card')).toHaveLength(1));
    expect(card(SCANNING_ID)).toBeInTheDocument();
  });

  it('waits for a slow answer before asking again, and backs off while refreshing fails', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: [...TIMERS] });
    let answer: (response: Response) => void = () => undefined;
    const { calls } = renderAssets(producer, [scanning], {
      'GET /api/v1/assets': ({ url }) =>
        url.searchParams.get('status') === 'PROCESSING'
          ? new Promise<Response>((resolve) => {
              answer = resolve;
            })
          : jsonResponse({ items: [scanning], next_cursor: null }),
    });
    await screen.findAllByTestId('asset-card');

    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(processingPolls(calls)).toHaveLength(1);
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(processingPolls(calls)).toHaveLength(1); // still waiting for the first answer

    await act(async () => {
      answer(jsonResponse({ code: 'SERVICE_UNAVAILABLE', message: 'x', request_id: 'req-s' }, { status: 503 }));
      await settle();
    });
    await act(() => vi.advanceTimersByTimeAsync(4000));
    expect(processingPolls(calls)).toHaveLength(1); // after a failure the next try waits 6 seconds
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(processingPolls(calls)).toHaveLength(2);
  });
});

describe('Uploading an asset', () => {
  function uploadRoutes(options: { putStatus?: number } = {}): Routes {
    installFakeXhr(options.putStatus ?? 200);
    const created = assetFixture({
      id: NEW_ASSET_ID,
      status: 'PROCESSING',
      latest_version: null,
      thumbnail: null,
      version: 1,
    });
    return {
      'POST /api/v1/assets/upload-intents': () => jsonResponse(INTENT, { status: 201 }),
      [`POST /api/v1/assets/upload-intents/${INTENT_ID}/complete`]: () => jsonResponse(created),
      [`GET /api/v1/assets/${NEW_ASSET_ID}`]: () => jsonResponse({ ...created, status: 'READY', version: 2 }),
    };
  }

  it('hashes the file, declares it once, PUTs it with the signed headers, completes it and follows the scan', async () => {
    const user = userEvent.setup();
    const { calls } = renderAssets(producer, [], uploadRoutes());
    await screen.findByText('Belum ada aset.');

    await user.upload(screen.getByLabelText('File'), videoFile());
    expect(screen.getByLabelText('Judul')).toHaveValue('Pagi di kebun');
    await user.click(screen.getByRole('button', { name: 'Upload' }));

    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    const declare = calls.find((call) => call.url.pathname === '/api/v1/assets/upload-intents');
    expect(JSON.parse(String(declare?.init?.body))).toEqual({
      business_unit_id: BU.client.id,
      kind: 'VIDEO',
      filename: 'Pagi di kebun.mp4',
      mime_type: 'video/mp4',
      size_bytes: 5,
      sha256: HELLO_SHA256,
      title: 'Pagi di kebun',
      source: 'OWN',
    });
    const headers = declare?.init?.headers as Record<string, string>;
    expect(headers['Idempotency-Key']).toMatch(/^[0-9a-f-]{36}$/);
    expect(headers['X-CSRF-Token']).toBe('csrf-test-token');
    const [put] = openedRequests();
    expect([put?.method, put?.url, put?.headers]).toEqual(['PUT', INTENT.upload_url, INTENT.headers]);
    expect(calls.map((call) => `${call.method} ${call.url.pathname}`)).toContain(
      `POST /api/v1/assets/upload-intents/${INTENT_ID}/complete`,
    );
    // The new asset shows up as being processed, then follows the worker's verdict.
    expect(within(card(NEW_ASSET_ID)).getByTestId('asset-status')).toHaveTextContent('Diproses');
    await waitFor(() => expect(within(card(NEW_ASSET_ID)).getByTestId('asset-status')).toHaveTextContent('Siap'), {
      timeout: 6000,
    });
  }, 10_000);

  it('reports a refused transfer in Indonesian, completes nothing, and retries with the same key', async () => {
    const user = userEvent.setup();
    const { calls } = renderAssets(producer, [], uploadRoutes({ putStatus: 403 }));
    await screen.findByText('Belum ada aset.');
    const file = videoFile();
    const slice = vi.spyOn(file, 'slice');

    await user.upload(screen.getByLabelText('File'), file);
    await user.click(screen.getByRole('button', { name: 'Upload' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Penyimpanan menolak file ini (tautan kedaluwarsa atau tidak cocok dengan file). Mulai upload lagi.',
    );
    expect(calls.some((call) => call.url.pathname.endsWith('/complete'))).toBe(false);

    FakeXhr.autoStatus = 200;
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    // Declared again for a freshly signed URL, under the same key; the file is not hashed again.
    const keys = declarations(calls).map(keyOf);
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
    expect(openedRequests()).toHaveLength(2);
    expect(slice).toHaveBeenCalledTimes(1);
  });

  it('repeats only the completion when only the completion failed', async () => {
    const user = userEvent.setup();
    const routes = uploadRoutes();
    const completePath = `POST /api/v1/assets/upload-intents/${INTENT_ID}/complete`;
    const complete = routes[completePath];
    let completions = 0;
    const { calls } = renderAssets(producer, [], {
      ...routes,
      [completePath]: (request) => {
        completions += 1;
        return completions === 1 || !complete
          ? jsonResponse({ code: 'SERVICE_UNAVAILABLE', message: 'x', request_id: 'req-c' }, { status: 503 })
          : complete(request);
      },
    });
    await screen.findByText('Belum ada aset.');
    const file = videoFile();
    const slice = vi.spyOn(file, 'slice');

    await user.upload(screen.getByLabelText('File'), file);
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Layanan sedang tidak tersedia.');
    await user.click(screen.getByRole('button', { name: 'Upload' }));

    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    expect(completions).toBe(2);
    expect(declarations(calls)).toHaveLength(1);
    expect(openedRequests()).toHaveLength(1);
    expect(slice).toHaveBeenCalledTimes(1);
    expect(card(NEW_ASSET_ID)).toBeInTheDocument();
  });

  it('declares a changed form under a new key', async () => {
    const user = userEvent.setup();
    const { calls } = renderAssets(producer, [], uploadRoutes({ putStatus: 403 }));
    await screen.findByText('Belum ada aset.');
    await user.upload(screen.getByLabelText('File'), videoFile());
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    await screen.findByRole('alert');

    await user.type(screen.getByLabelText('Judul'), ' 2');
    FakeXhr.autoStatus = 200;
    await user.click(screen.getByRole('button', { name: 'Upload' }));

    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    const declared = declarations(calls);
    expect(declared).toHaveLength(2);
    expect(keyOf(declared[1])).not.toBe(keyOf(declared[0]));
    expect(JSON.parse(String(declared[1]?.init?.body))).toMatchObject({ title: 'Pagi di kebun 2' });
  });

  it('declares a new upload once the first one expired', async () => {
    const user = userEvent.setup();
    let declared = 0;
    const { calls } = renderAssets(producer, [], {
      ...uploadRoutes(),
      'POST /api/v1/assets/upload-intents': () => {
        declared += 1;
        return declared === 1
          ? jsonResponse({ code: 'UPLOAD_INTENT_EXPIRED', message: 'x', request_id: 'req-e' }, { status: 409 })
          : jsonResponse(INTENT, { status: 201 });
      },
    });
    await screen.findByText('Belum ada aset.');
    await user.upload(screen.getByLabelText('File'), videoFile());
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Waktu untuk menyelesaikan upload ini sudah habis.');

    await user.click(screen.getByRole('button', { name: 'Upload' }));

    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    const keys = declarations(calls).map(keyOf);
    expect(keys).toHaveLength(2);
    expect(keys[1]).not.toBe(keys[0]);
  });

  it('reloads the list when the upload turns out to be complete already', async () => {
    const user = userEvent.setup();
    const { calls } = renderAssets(producer, [], {
      ...uploadRoutes(),
      'POST /api/v1/assets/upload-intents': () =>
        jsonResponse({ code: 'UPLOAD_ALREADY_COMPLETED', message: 'x', request_id: 'req-d' }, { status: 409 }),
    });
    await screen.findByText('Belum ada aset.');
    const lists = () => calls.filter((call) => call.url.pathname === '/api/v1/assets').length;
    expect(lists()).toBe(1);

    await user.upload(screen.getByLabelText('File'), videoFile());
    await user.click(screen.getByRole('button', { name: 'Upload' }));

    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    await waitFor(() => expect(lists()).toBe(2));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Judul')).toHaveValue('');
    expect(calls.some((call) => call.url.pathname.endsWith('/complete'))).toBe(false);
  });

  it('reloads the list instead of guessing whether a new upload matches the search text', async () => {
    const user = userEvent.setup();
    const { calls } = renderAssets(producer, [], uploadRoutes());
    await screen.findByText('Belum ada aset.');
    await user.type(screen.getByLabelText('Cari judul atau tag'), 'kebun');
    await user.click(screen.getByRole('button', { name: 'Cari' }));
    await screen.findByText('Tidak ada aset yang cocok dengan pencarian.');
    const searches = () =>
      calls.filter((call) => call.url.pathname === '/api/v1/assets' && call.url.searchParams.get('q') === 'kebun');
    expect(searches()).toHaveLength(1);

    await user.upload(screen.getByLabelText('File'), videoFile());
    await user.click(screen.getByRole('button', { name: 'Upload' }));

    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    await waitFor(() => expect(searches()).toHaveLength(2));
  });

  it('applies the filters in force when the upload finishes', async () => {
    const user = userEvent.setup();
    const routes = uploadRoutes();
    FakeXhr.autoStatus = null; // the transfer waits for the test
    renderAssets(producer, [], routes);
    await screen.findByText('Belum ada aset.');
    await user.upload(screen.getByLabelText('File'), videoFile());
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    await screen.findByText('Mengirim file ke penyimpanan…');

    await user.selectOptions(screen.getByLabelText('Filter jenis'), 'IMAGE');
    await act(async () => {
      FakeXhr.last?.respond(200);
      await settle();
    });

    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    expect(screen.queryAllByTestId('asset-card')).toHaveLength(0); // a video does not belong in a list of images
  });

  it('refuses an unsupported or oversized file before reading or sending anything', async () => {
    const user = userEvent.setup({ applyAccept: false });
    const { calls } = renderAssets(producer, [], uploadRoutes());
    await screen.findByText('Belum ada aset.');

    await user.upload(screen.getByLabelText('File'), new File(['%PDF'], 'catatan.pdf', { type: 'application/pdf' }));
    expect(screen.getByText(/Jenis file tidak didukung/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();

    const huge = new File(['x'], 'poster.png', { type: 'image/png' });
    Object.defineProperty(huge, 'size', { value: 50 * 1024 ** 2 + 1 });
    await user.upload(screen.getByLabelText('File'), huge);
    expect(screen.getByText(/File terlalu besar/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
    expect(calls.some((call) => call.method === 'POST')).toBe(false);
    expect(openedRequests()).toHaveLength(0);
  });

  it('cancels a transfer in progress', async () => {
    const user = userEvent.setup();
    const routes = uploadRoutes();
    FakeXhr.autoStatus = null; // the transfer hangs until cancelled
    const { calls } = renderAssets(producer, [], routes);
    await screen.findByText('Belum ada aset.');

    await user.upload(screen.getByLabelText('File'), videoFile());
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    expect(await screen.findByText('Mengirim file ke penyimpanan…')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Mengirim file ke penyimpanan…' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Batalkan' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Upload dibatalkan.');
    expect(FakeXhr.last?.aborted).toBe(true);
    expect(calls.some((call) => call.url.pathname.endsWith('/complete'))).toBe(false);

    // Trying again continues the same upload: same key.
    FakeXhr.autoStatus = 200;
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    expect(await screen.findByText(/File terkirim/)).toBeInTheDocument();
    const keys = declarations(calls).map(keyOf);
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
  });

  it('stops the transfer when the user leaves the page', async () => {
    const user = userEvent.setup();
    const routes = uploadRoutes();
    FakeXhr.autoStatus = null;
    const { unmount } = renderAssets(producer, [], routes);
    await screen.findByText('Belum ada aset.');
    await user.upload(screen.getByLabelText('File'), videoFile());
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    await screen.findByText('Mengirim file ke penyimpanan…');

    unmount();

    expect(FakeXhr.last?.aborted).toBe(true);
  });
});
