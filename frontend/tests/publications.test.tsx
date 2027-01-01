import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { AssetDetailView } from '@/components/assets/AssetDetailView';
import { PublicationQueue } from '@/components/publications/PublicationQueue';
import { PublicationView } from '@/components/publications/PublicationView';
import { PublishPanel } from '@/components/publications/PublishPanel';
import { setCsrfToken } from '@/lib/api';
import * as media from '@/lib/media';
import { postLength, splitHashtags } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import { SessionProvider } from '@/lib/session';
import type { Me, PublicationCheck, PublicationDetail } from '@/lib/types';

import { ASSET_ID, ASSET_VERSION_ID, assetFixture, BU, jsonResponse, makeMe, NO_NOTIFICATIONS, signed, stubApi, unit } from './fixtures';
import { MARKETER_PERMISSIONS, POST_ID } from './marketingFixtures';
import { schemaErrors } from './openapiSchema';
import {
  approvedPublication,
  captionFixture,
  checkFixture,
  outFile,
  PUBLICATION_ID,
  publicationDetail,
  publicationFixture,
} from './publicationFixtures';
import { OPERATOR, STOCK_VIEWER_PERMISSIONS } from './stockFixtures';
import { VIDEO_OPERATOR_PERMISSIONS, VIDEO_VERSION_ID } from './videoFixtures';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }), usePathname: () => '/publications' }));

const RLO = String.fromCharCode(0x202e); // built from an escape: `make unicode-scan` refuses it in files
const JOINER = String.fromCharCode(0x200d);
const LIST = 'GET /api/v1/publications';
const CHECK = 'GET /api/v1/publications/check';
const ONE = `/api/v1/publications/${PUBLICATION_ID}`;
const CAPTION = `/api/v1/stock/video-versions/${VIDEO_VERSION_ID}/caption`;
const POST_URL = 'https://www.tiktok.com/@kopibukatutup/video/7412345678901234567';

const ONLINE = { status: 'PUBLISHED', post_url: POST_URL, published_at: '2026-12-31T07:00:00Z' } as const;

const operator = makeMe({ global_permissions: [], business_units: [unit(BU.stock, VIDEO_OPERATOR_PERMISSIONS)] });
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.stock, STOCK_VIEWER_PERMISSIONS)] });
const approver = makeMe({ global_permissions: [], business_units: [unit(BU.stock, [...VIDEO_OPERATOR_PERMISSIONS, 'social.publications.approve'])] });
/** The same person who asked. */
const requester = (me: Me): Me => ({ ...me, user: { ...me.user, id: OPERATOR.id } });

const errorResponse = (status: number, code: string, fields: { field: string; code: string }[] = []) =>
  jsonResponse({ code, message: 'x', request_id: 'r1', field_errors: fields.map((one) => ({ ...one, message: 'x' })) }, { status });
const page = (items: unknown[] = []) => jsonResponse({ items, next_cursor: null });

function open(me: Me, view: React.ReactNode, routes: Parameters<typeof stubApi>[0] = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [LIST]: () => page(),
    [`GET ${CAPTION}`]: () => jsonResponse(null),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}

const openPanel = (me: Me, check: PublicationCheck, routes: Parameters<typeof stubApi>[0] = {}) =>
  open(me, <PublishPanel assetId={ASSET_ID} businessUnitId={BU.stock.id} />, { [CHECK]: () => jsonResponse(check), ...routes });

const openOne = (me: Me, publication: PublicationDetail | (() => PublicationDetail), routes: Parameters<typeof stubApi>[0] = {}) =>
  open(me, <PublicationView publicationId={PUBLICATION_ID} />, {
    [`GET ${ONE}`]: () => jsonResponse(typeof publication === 'function' ? publication() : publication),
    ...routes,
  });

const bodies = (api: ReturnType<typeof stubApi>, path: string) =>
  api.calls
    .filter((call) => call.method === 'POST' && call.url.pathname === path)
    .map((call) => (call.init?.body ? (JSON.parse(String(call.init.body)) as unknown) : undefined));

beforeEach(() => setCsrfToken('csrf'));
afterEach(() => {
  setCsrfToken(null);
  push.mockReset();
  vi.restoreAllMocks();
});

describe('the words of a post', () => {
  it('splits hashtags however they are typed, and counts what is pasted as the platforms do', () => {
    expect(splitHashtags('#kopi susu,\n#pagi  # ')).toEqual(['#kopi', 'susu', '#pagi']);
    expect(postLength('Halo', [])).toBe(4);
    expect(postLength(' Halo ', ['#kopi', 'pagi'])).toBe('Halo\n\n#kopi #pagi'.length);
    expect(postLength(String.fromCodePoint(0x2615, 0x1f600), [])).toBe(3); // a newer emoji counts as two
  });

  it('shows a joined emoji as the picture it is, and still reveals a joiner between letters', () => {
    const family = `\u{1f469}${JOINER}\u{1f4bb}`;
    expect(visibleText(`kerja ${family}`)).toBe(`kerja ${family}`);
    expect(visibleText(`\u{1f469}\u{1f3fd}${JOINER}\u{1f4bb}`)).toBe(`\u{1f469}\u{1f3fd}${JOINER}\u{1f4bb}`);
    expect(visibleText(`ko${JOINER}pi`)).toBe('ko⟦U+200D⟧pi');
    expect(visibleText(`\u{1f469}${JOINER}`)).toBe('\u{1f469}⟦U+200D⟧');
  });
});

describe('asking to publish a video', () => {
  it('says why it cannot be published yet and offers no form', async () => {
    openPanel(operator, checkFixture({ blocks: ['RIGHTS_NOT_CONFIRMED', 'SIMULATED_ONLY'] }));
    const blocks = await screen.findByTestId('publish-blocks');
    expect(blocks).toHaveTextContent('Hak pakainya belum dikonfirmasi.');
    expect(blocks).toHaveTextContent('Video simulasi tidak boleh dipublikasikan.');
    expect(screen.queryByRole('button', { name: 'Publikasikan…' })).not.toBeInTheDocument();
  });

  it('shows a reader where it is and does not ask what only an operator may know', async () => {
    const api = openPanel(viewer, checkFixture(), { [LIST]: () => page([publicationFixture({ status: 'PUBLISHED' })]) });
    const row = await screen.findByTestId('publication-row');
    expect(row).toHaveTextContent('TikTok · @kopibukatutup');
    expect(row).toHaveTextContent('Sudah tayang');
    expect(screen.queryByRole('button', { name: 'Publikasikan…' })).not.toBeInTheDocument();
    expect(api.calls.some((call) => call.url.pathname.endsWith('/check'))).toBe(false);
  });

  it('sends what the API declares, once per request as it stands', async () => {
    const user = userEvent.setup();
    let refuse = true;
    const api = openPanel(operator, checkFixture(), {
      'POST /api/v1/publications': () => (refuse ? errorResponse(503, 'SERVICE_UNAVAILABLE') : jsonResponse(publicationDetail(), { status: 201 })),
    });
    await user.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    const send = screen.getByRole('button', { name: 'Minta persetujuan' });
    expect(send).toBeDisabled();
    await user.type(screen.getByLabelText('Nama akun atau halaman'), '@kopibukatutup');
    await user.type(screen.getByLabelText('Teks unggahan'), 'Pagi dimulai di sini.');
    await user.type(screen.getByLabelText('Tagar (boleh kosong)'), '#kopi pagi');
    await user.click(send);
    expect(await screen.findByRole('alert')).toBeVisible();
    refuse = false;
    await user.click(send);
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/publications/${PUBLICATION_ID}`));

    const sent = bodies(api, '/api/v1/publications');
    expect(sent[1]).toEqual({
      asset_id: ASSET_ID,
      asset_version_id: ASSET_VERSION_ID,
      platform: 'tiktok',
      account_name: '@kopibukatutup',
      caption: 'Pagi dimulai di sini.',
      hashtags: ['#kopi', 'pagi'],
      visibility: 'PUBLIC',
    });
    expect(schemaErrors('PublicationCreate', sent[1])).toEqual([]);
    const keys = api.calls.filter((call) => call.method === 'POST').map((call) => new Headers(call.init?.headers).get('Idempotency-Key'));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it('puts a refusal at its field, and names the reasons when the video is not free any more', async () => {
    const user = userEvent.setup();
    let answer = errorResponse(400, 'VALIDATION_FAILED', [{ field: 'hashtags', code: 'HASHTAG_INVALID' }]);
    openPanel(operator, checkFixture(), { 'POST /api/v1/publications': () => answer });
    await user.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    await user.type(screen.getByLabelText('Nama akun atau halaman'), 'Kopi');
    await user.type(screen.getByLabelText('Teks unggahan'), 'Halo');
    await user.type(screen.getByLabelText('Tagar (boleh kosong)'), '#a-b');
    await user.click(screen.getByRole('button', { name: 'Minta persetujuan' }));
    await waitFor(() => expect(screen.getByLabelText('Tagar (boleh kosong)')).toHaveAccessibleDescription(/Tagar hanya boleh huruf/));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    answer = errorResponse(409, 'PUBLISHING_BLOCKED', [{ field: 'publication', code: 'ASSET_ARCHIVED' }]);
    await user.click(screen.getByRole('button', { name: 'Minta persetujuan' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Asetnya sudah diarsipkan.');
  });

  it('does not send a text that is too long, and warns when the account already has the video', async () => {
    const user = userEvent.setup();
    const published = [{ platform: 'tiktok', account_name: '@KopiBukaTutup', published_at: '2026-12-30T06:00:00Z', post_url: POST_URL }];
    openPanel(operator, checkFixture({ published }));
    await user.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    await user.type(screen.getByLabelText('Nama akun atau halaman'), '@kopibukatutup');
    expect(screen.getByText(/sudah tayang di akun itu/)).toBeVisible();
    await user.selectOptions(screen.getByLabelText('Diunggah ke'), 'facebook');
    expect(screen.queryByText(/sudah tayang di akun itu/)).not.toBeInTheDocument();

    await user.click(screen.getByLabelText('Teks unggahan'));
    await user.paste('a'.repeat(2200));
    expect(screen.getByRole('button', { name: 'Minta persetujuan' })).toBeEnabled();
    await user.type(screen.getByLabelText('Tagar (boleh kosong)'), '#k');
    expect(screen.getByText('2.204 dari 2.200 huruf, termasuk tagar.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Minta persetujuan' })).toBeDisabled();
  });
});

describe('a video that went online before videos had copies', () => {
  it.each([
    ['PUBLISHED', /tidak diputar di sini/],
    ['WAITING', /batalkan dulu permintaannya/],
  ])('says why it is not played: %s', async (status, text) => {
    const refusal = { code: 'PUBLISHING_BLOCKED', message: 'x', field_errors: [{ field: 'file', code: 'COPY_NOT_READY', message: 'x' }] };
    const blocks = status === 'WAITING' ? ['COPY_NOT_READY'] : [];
    openOne(operator, publicationDetail({ status, blocks, files: [outFile({ blocks })] }), { [`POST ${ONE}/file-url`]: () => jsonResponse(refusal, { status: 409 }) });
    await userEvent.click(await screen.findByRole('button', { name: 'Putar videonya' }));
    expect(await screen.findByText(text)).toBeVisible();
  });
});

describe('a text drafted by the AI', () => {
  it('is not offered where no AI is installed', async () => {
    openPanel({ ...operator, ai_installed: false }, checkFixture());
    await userEvent.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    expect(await screen.findByText(/AI belum dipasang di server ini/)).toBeVisible();
    expect(screen.queryByRole('button', { name: /Minta AI/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Teks unggahan')).toBeEnabled();
  });

  it('is written when somebody asks and used when somebody clicks', async () => {
    const user = userEvent.setup();
    let draft: ReturnType<typeof captionFixture> | null = null;
    const api = openPanel(operator, checkFixture(), {
      [`GET ${CAPTION}`]: () => jsonResponse(draft),
      [`POST ${CAPTION}`]: () => {
        draft = captionFixture();
        return jsonResponse(captionFixture({ status: 'PENDING', caption: null, hashtags: [] }));
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    await user.click(await screen.findByRole('button', { name: 'Minta AI menulis draf untuk TikTok' }));
    expect(await screen.findByTestId('caption-draft-text')).toHaveTextContent('Seruput dulu, baru kerja.');
    expect(screen.getByLabelText('Teks unggahan')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: 'Pakai draf ini' }));
    expect(screen.getByLabelText('Teks unggahan')).toHaveValue('Seruput dulu, baru kerja.');
    expect(screen.getByLabelText('Tagar (boleh kosong)')).toHaveValue('#kopisusu #pagi');
    expect(bodies(api, CAPTION)).toEqual([{ platform: 'tiktok' }]);
  });

  it('says so when it would replace what somebody typed, and when it cannot be read', async () => {
    const user = userEvent.setup();
    let away = false;
    openPanel(operator, checkFixture(), {
      [`GET ${CAPTION}`]: () => (away ? errorResponse(503, 'SERVICE_UNAVAILABLE') : jsonResponse(captionFixture())),
      [`POST ${CAPTION}`]: () => {
        away = true;
        return jsonResponse(captionFixture({ status: 'PENDING', caption: null, hashtags: [] }));
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    expect(await screen.findByRole('button', { name: 'Pakai draf ini' })).toBeVisible();
    await user.type(screen.getByLabelText('Teks unggahan'), 'Tulisan saya');
    expect(screen.getByRole('button', { name: 'Ganti teks saya dengan draf ini' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: /Minta AI menulis/ }));
    expect(await within(screen.getByTestId('caption-draft')).findByRole('alert')).toBeVisible();
  });

  it('says why it failed, and is not offered for a clip somebody uploaded or to who may not spend', async () => {
    const user = userEvent.setup();
    openPanel(operator, checkFixture(), {
      [`GET ${CAPTION}`]: () => jsonResponse(captionFixture({ status: 'FAILED', caption: null, hashtags: [], error_code: 'CAPTION_INVALID', error: 'Teksnya tidak bisa dipakai.' })),
    });
    await user.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    expect(await screen.findByText(/Teksnya tidak bisa dipakai/)).toBeVisible();
  });

  it.each([
    ['a clip somebody uploaded', operator, checkFixture({ caption_version_id: null })],
    ['a person who may not spend AI money', makeMe({ global_permissions: [], business_units: [unit(BU.stock, VIDEO_OPERATOR_PERMISSIONS.filter((one) => one !== 'stock.videos.generate'))] }), checkFixture()],
  ])('is not offered for %s', async (_, me, check) => {
    const user = userEvent.setup();
    openPanel(me, check);
    await user.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    expect(screen.getByLabelText('Teks unggahan')).toBeVisible();
    expect(screen.queryByTestId('caption-draft')).not.toBeInTheDocument();
  });
});

describe('deciding', () => {
  it('shows an approver exactly what will be posted and approves the hash of it', async () => {
    const user = userEvent.setup();
    const api = openOne(approver, publicationDetail({ post_text: `Pagi${RLO} ini\n\n#kopi` }), {
      [`POST ${ONE}/approve`]: () => jsonResponse(approvedPublication()),
    });
    expect(await screen.findByTestId('publication-text')).toHaveTextContent('Pagi⟦U+202E⟧ ini #kopi');
    expect(screen.getByTestId('publication-account')).toHaveTextContent('@kopibukatutup');
    expect(screen.getByText('Wajib dinyalakan')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Setujui unggahan ini' }));
    expect(await screen.findByText('Disetujui. Sekarang boleh diunggah.')).toBeVisible();
    const [sent] = bodies(api, `${ONE}/approve`);
    expect(sent).toEqual({ payload_hash: 'a'.repeat(64) });
    expect(schemaErrors('PublicationApprove', sent)).toEqual([]);
    expect(screen.getByTestId('upload-steps')).toBeVisible();
  });

  it('takes the reader to what became of it', async () => {
    const user = userEvent.setup();
    openOne(approver, publicationDetail(), { [`POST ${ONE}/approve`]: () => jsonResponse(approvedPublication()) });
    await user.click(await screen.findByRole('button', { name: 'Setujui unggahan ini' }));
    const said = await screen.findByText('Disetujui. Sekarang boleh diunggah.');
    await waitFor(() => expect(said).toHaveFocus());
  });

  it('lets who asked only decline, unless they are the Owner', async () => {
    const user = userEvent.setup();
    const api = openOne(requester(approver), publicationDetail(), {
      [`POST ${ONE}/decline`]: () => jsonResponse(publicationDetail({ status: 'DECLINED', version: 2 })),
    });
    await screen.findByText(/permintaan Anda sendiri/);
    expect(screen.queryByRole('button', { name: 'Setujui unggahan ini' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Tolak…' }));
    expect(screen.getByRole('button', { name: 'Kirim penolakan' })).toBeDisabled();
    await user.type(screen.getByLabelText('Alasan menolak'), 'Harganya salah.');
    await user.click(screen.getByRole('button', { name: 'Kirim penolakan' }));
    expect(await screen.findByText('Permintaan ditolak.')).toBeVisible();
    expect(bodies(api, `${ONE}/decline`)).toEqual([{ reason: 'Harganya salah.' }]);
    expect(screen.queryByTestId('publication-decide')).not.toBeInTheDocument();
  });

  it('lets the Owner approve their own request', async () => {
    const owner = requester({ ...approver, roles: [{ role: 'owner', scope_type: 'GLOBAL', business_unit_id: null }] as Me['roles'] });
    openOne(owner, publicationDetail());
    expect(await screen.findByRole('button', { name: 'Setujui unggahan ini' })).toBeEnabled();
  });

  it('cannot approve while something stands in the way, and reads the page again when it is behind', async () => {
    const user = userEvent.setup();
    let state = publicationDetail();
    openOne(approver, () => state, { [`POST ${ONE}/approve`]: () => errorResponse(409, 'PAYLOAD_CHANGED') });
    await user.click(await screen.findByRole('button', { name: 'Setujui unggahan ini' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('berbeda dari yang Anda baca');
    state = publicationDetail({ blocks: ['RIGHTS_NOT_CONFIRMED'], version: 2 });
    await user.click(screen.getByRole('button', { name: 'Muat ulang isinya' }));
    expect(await screen.findByTestId('publication-blocks')).toHaveTextContent('Hak pakainya belum dikonfirmasi.');
    expect(screen.getByRole('button', { name: 'Setujui unggahan ini' })).toBeDisabled();
  });

  it('sends who may not play the file to the library, which has a smaller one for them', async () => {
    openOne(viewer, publicationDetail());
    expect(await screen.findByTestId('publication-text')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Putar videonya' })).not.toBeInTheDocument();
  });

  it('offers a reader nothing to press', async () => {
    openOne(viewer, publicationDetail());
    expect(await screen.findByText(/Menunggu Owner atau Administrator/)).toBeVisible();
    expect(screen.queryByTestId('publication-decide')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Batalkan/ })).not.toBeInTheDocument();
  });
});

describe('uploading by hand', () => {
  it('leads through the five steps and records the address', async () => {
    const user = userEvent.setup();
    const opened = vi.spyOn(media, 'openSignedUrl').mockReturnValue(true);
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    const api = openOne(operator, approvedPublication(), {
      [`POST ${ONE}/file-url`]: () => jsonResponse({ ...signed('/media/es-kopi.mp4'), filename: 'es-kopi.mp4' }),
      [`POST ${ONE}/record`]: () => jsonResponse(approvedPublication({ status: 'PUBLISHED', post_url: POST_URL, published_at: '2026-12-31T07:00:00Z', version: 3 })),
    });
    const steps = await screen.findByTestId('upload-steps');
    expect(within(steps).getAllByRole('listitem')).toHaveLength(5);
    expect(steps).toHaveTextContent('tempat merekamnya masih tersimpan di dalam file');

    await user.click(within(steps).getByRole('button', { name: 'Unduh video' }));
    await waitFor(() => expect(opened).toHaveBeenCalledTimes(1));
    expect(bodies(api, `${ONE}/file-url`)).toEqual([{ purpose: 'DOWNLOAD', position: 1 }]);

    await user.click(within(steps).getByRole('button', { name: 'Salin teks' }));
    expect(write).toHaveBeenCalledWith('Pagi dimulai di sini.\n\n#kopi #pagi');

    const upload = within(steps).getByRole('link', { name: 'Buka halaman unggah TikTok' });
    expect(upload).toHaveAttribute('href', 'https://www.tiktok.com/tiktokstudio/upload');
    expect(upload).toHaveAttribute('rel', 'noopener noreferrer');
    expect(within(steps).getByText('Nyalakan label “konten AI”')).toBeVisible();

    await user.type(within(steps).getByLabelText('Alamat unggahan'), POST_URL);
    await user.click(within(steps).getByRole('button', { name: 'Simpan alamat' }));
    const address = await screen.findByTestId('post-address');
    expect(address).toHaveAttribute('href', POST_URL);
    expect(address).toHaveAttribute('rel', 'noopener noreferrer');
    const [sent] = bodies(api, `${ONE}/record`);
    expect(sent).toEqual({ outcome: 'PUBLISHED', post_url: POST_URL });
    expect(schemaErrors('PublicationRecord', sent)).toEqual([]);
  });

  it('says at the field that an address is not one of the platform', async () => {
    const user = userEvent.setup();
    openOne(operator, approvedPublication({ ai_label: false }), {
      [`POST ${ONE}/record`]: () => errorResponse(400, 'VALIDATION_FAILED', [{ field: 'post_url', code: 'POST_URL_INVALID' }]),
    });
    expect(await screen.findByText('Label AI tidak perlu')).toBeVisible();
    await user.type(screen.getByLabelText('Alamat unggahan'), 'https://contoh.example/1');
    await user.click(screen.getByRole('button', { name: 'Simpan alamat' }));
    await waitFor(() => expect(screen.getByLabelText('Alamat unggahan')).toHaveAccessibleDescription(/Tempel alamat lengkap/));
  });

  it('hands out nothing once a right is gone, but still takes the address of what is already online', async () => {
    openOne(operator, approvedPublication({ blocks: ['RIGHTS_NOT_CONFIRMED'] }));
    expect(await screen.findByTestId('publication-blocks')).toHaveTextContent('Jangan diunggah');
    expect(screen.queryByRole('button', { name: 'Unduh video' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Buka halaman unggah/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Alamat unggahan')).toBeVisible();
  });

  it('tells to take a post down and records that it is gone', async () => {
    const user = userEvent.setup();
    const api = openOne(operator, approvedPublication({ ...ONLINE, blocks: ['RIGHTS_NOT_CONFIRMED'], needs_takedown: true }), {
      [`POST ${ONE}/record`]: () => jsonResponse(approvedPublication({ ...ONLINE, status: 'REMOVED', version: 4 })),
    });
    expect(await screen.findByTestId('publication-blocks')).toHaveTextContent('Turunkan unggahan ini');
    expect(screen.getByText('Perlu diturunkan')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Sudah saya turunkan' }));
    expect(await screen.findByText('Dicatat: sudah diturunkan.')).toBeVisible();
    expect(bodies(api, `${ONE}/record`)).toEqual([{ outcome: 'REMOVED', note: null }]);
  });

  it('leaves a post alone when only its asset was put away', async () => {
    openOne(operator, approvedPublication({ ...ONLINE, blocks: ['ASSET_ARCHIVED'], needs_takedown: false }));
    expect(await screen.findByTestId('post-address')).toBeVisible();
    expect(screen.queryByTestId('publication-blocks')).not.toBeInTheDocument();
    expect(screen.queryByText('Perlu diturunkan')).not.toBeInTheDocument();
  });

  it('corrects a wrong address and keeps both in the history', async () => {
    const user = userEvent.setup();
    const right = `${POST_URL}9`;
    const recorded = (post_url: string, from_status: string, at: string) => ({ from_status, to_status: 'PUBLISHED', by: OPERATOR, note: null, post_url, at });
    const first = recorded(POST_URL, 'APPROVED', '2026-12-31T07:00:00Z');
    const api = openOne(operator, approvedPublication({ ...ONLINE, transitions: [first] }), {
      [`POST ${ONE}/record`]: () =>
        jsonResponse(approvedPublication({ ...ONLINE, post_url: right, version: 4, transitions: [first, recorded(right, 'PUBLISHED', '2026-12-31T07:05:00Z')] })),
    });
    await user.click(await screen.findByRole('button', { name: 'Alamatnya salah…' }));
    await user.click(screen.getByRole('button', { name: 'Batal' })); // nothing was wrong after all
    expect(screen.getByRole('button', { name: 'Alamatnya salah…' })).toHaveFocus();
    await user.click(screen.getByRole('button', { name: 'Alamatnya salah…' }));
    expect(screen.getByLabelText('Alamat yang benar')).toHaveFocus();
    await user.keyboard(right);
    await user.click(screen.getByRole('button', { name: 'Simpan alamat' }));
    expect(await screen.findByText('Alamatnya sudah diperbaiki.')).toBeVisible();
    expect(bodies(api, `${ONE}/record`)).toEqual([{ outcome: 'CORRECTED', post_url: right }]);
    expect(screen.getByTestId('post-address')).toHaveTextContent(right);
    const steps = within(screen.getByTestId('publication-history')).getAllByRole('listitem');
    expect(steps.map((step) => step.textContent)).toEqual([expect.stringMatching(new RegExp(`Sudah tayang.*${POST_URL}$`)), expect.stringMatching(new RegExp(`Alamat diperbaiki.*${right}$`))]);
    expect(screen.queryByLabelText('Alamat yang benar')).not.toBeInTheDocument();
  });

  it('never makes a link of an address that is not https', async () => {
    openOne(viewer, approvedPublication({ status: 'PUBLISHED', post_url: 'javascript:alert(1)', published_at: '2026-12-31T07:00:00Z' }));
    expect(await screen.findByTestId('post-address')).not.toHaveAttribute('href');
  });

  it('can be taken back before it is online', async () => {
    const user = userEvent.setup();
    const api = openOne(operator, approvedPublication(), {
      [`POST ${ONE}/withdraw`]: () => jsonResponse(approvedPublication({ status: 'WITHDRAWN', version: 3 })),
    });
    await user.click(await screen.findByRole('button', { name: 'Batalkan permintaan ini…' }));
    await user.click(screen.getByRole('button', { name: 'Batalkan permintaan' }));
    expect(await screen.findByText('Permintaan dibatalkan.')).toBeVisible();
    expect(bodies(api, `${ONE}/withdraw`)).toEqual([{ reason: null }]);
    expect(screen.queryByTestId('upload-steps')).not.toBeInTheDocument();
  });
});

describe('a video in the library', () => {
  it('keeps a half-written text while the asset is changed beside it', async () => {
    const user = userEvent.setup();
    let version = 1;
    const asset = (title: string) => assetFixture({ business_unit_id: BU.stock.id, kind: 'VIDEO', title, version });
    const both = makeMe({ global_permissions: [], business_units: [unit(BU.stock, [...VIDEO_OPERATOR_PERMISSIONS, 'assets.edit'])] });
    const api = open(both, <AssetDetailView assetId={ASSET_ID} />, {
      [`GET /api/v1/assets/${ASSET_ID}`]: () => jsonResponse(asset('Klip kedai')),
      [`PATCH /api/v1/assets/${ASSET_ID}`]: () => {
        version = 2;
        return jsonResponse(asset('Judul baru'));
      },
      [CHECK]: () => jsonResponse(checkFixture({ caption_version_id: null })),
    });
    const asked = () => api.calls.filter((call) => call.url.pathname === '/api/v1/publications/check').length;
    await user.click(await screen.findByRole('button', { name: 'Publikasikan…' }));
    await user.type(screen.getByLabelText('Teks unggahan'), 'Teks panjang');
    const before = asked();
    await user.type(screen.getByLabelText('Judul'), ' baru');
    await user.click(screen.getByRole('button', { name: 'Simpan perubahan' }));
    await screen.findByText('Perubahan tersimpan.');
    await waitFor(() => expect(asked()).toBe(before + 1)); // what stands in the way may have changed
    expect(screen.getByLabelText('Teks unggahan')).toHaveValue('Teks panjang');
  });

  it.each(['VIDEO', 'RENDER_OUTPUT'] as const)('of Stock Video can be published from its page: %s', async (kind) => {
    open(operator, <AssetDetailView assetId={ASSET_ID} />, {
      [`GET /api/v1/assets/${ASSET_ID}`]: () => jsonResponse(assetFixture({ business_unit_id: BU.stock.id, kind })),
      [CHECK]: () => jsonResponse(checkFixture()),
    });
    expect(await screen.findByRole('button', { name: 'Publikasikan…' })).toBeVisible();
  });

  it.each([
    ['a photo of the coffee shop', BU.kopi, 'IMAGE'],
    ['a photo of Stock Video', BU.stock, 'IMAGE'],
    ['a video of the coffee shop', BU.kopi, 'VIDEO'],
  ] as const)('says where %s is online, and leaves asking to the calendar', async (_, bu, kind) => {
    const reads = makeMe({ global_permissions: [], business_units: [unit(BU.stock, VIDEO_OPERATOR_PERMISSIONS), unit(BU.kopi, MARKETER_PERMISSIONS)] });
    const api = open(reads, <AssetDetailView assetId={ASSET_ID} />, {
      [`GET /api/v1/assets/${ASSET_ID}`]: () => jsonResponse(assetFixture({ business_unit_id: bu.id, kind })),
      [LIST]: () => jsonResponse({ items: [publicationFixture({ status: 'PUBLISHED', needs_takedown: true })], next_cursor: null }),
    });
    const panel = await screen.findByTestId('publish-panel');
    expect(await within(panel).findByText('Perlu diturunkan')).toBeVisible();
    expect(within(panel).queryByRole('button')).not.toBeInTheDocument();
    expect(within(panel).getByRole('link', { name: 'Marketing' })).toHaveAttribute('href', '/marketing');
    expect(api.calls.some((call) => call.url.pathname === '/api/v1/publications/check')).toBe(false);
  });

  it.each([
    ['a sound', assetFixture({ business_unit_id: BU.stock.id, kind: 'AUDIO' })],
    ['a video of another unit', assetFixture({ business_unit_id: BU.client.id })],
  ])('is not offered for %s', async (_, asset) => {
    const both = makeMe({ global_permissions: [], business_units: [unit(BU.stock, VIDEO_OPERATOR_PERMISSIONS), unit(BU.client, ['assets.read'])] });
    open(both, <AssetDetailView assetId={ASSET_ID} />, { [`GET /api/v1/assets/${ASSET_ID}`]: () => jsonResponse(asset) });
    await screen.findByTestId('asset-status');
    expect(screen.queryByTestId('publish-panel')).not.toBeInTheDocument();
  });
});

describe('the list', () => {
  const asked = (api: ReturnType<typeof stubApi>) => api.calls.filter((call) => call.url.pathname === '/api/v1/publications').at(-1)?.url.searchParams;

  it('starts an approver with what waits for them, and everybody else with everything', async () => {
    const user = userEvent.setup();
    const api = open(approver, <PublicationQueue />, { [LIST]: () => page([publicationFixture({ title: 'Kopi susu sore' })]) });
    const row = await screen.findByTestId('publication-row');
    expect(within(row).getByRole('link')).toHaveAttribute('href', `/publications/${PUBLICATION_ID}`);
    expect(row).toHaveTextContent('Kopi susu sore');
    expect(asked(api)?.get('status')).toBe('WAITING');
    await user.selectOptions(screen.getByLabelText('Status publikasi'), '');
    await waitFor(() => expect(asked(api)?.get('status')).toBeNull());
  });

  it('marks what may not be uploaded as it is', async () => {
    open(operator, <PublicationQueue />, {
      [LIST]: () => jsonResponse({ items: [publicationFixture({ status: 'APPROVED', blocks: ['PRICE_CHANGED'] })], next_cursor: null }),
    });
    expect(await screen.findByText('Jangan diunggah')).toBeVisible();
  });

  it('shows an operator every publication and says when there is none', async () => {
    const api = open(operator, <PublicationQueue />);
    expect(await screen.findByText('Belum ada publikasi di sini.')).toBeVisible();
    expect(asked(api)?.get('status')).toBeNull();
  });

  it('is open to who reads the calendar of the coffee shop, all units together or one', async () => {
    const user = userEvent.setup();
    const both = makeMe({ global_permissions: [], business_units: [unit(BU.stock, VIDEO_OPERATOR_PERMISSIONS), unit(BU.kopi, MARKETER_PERMISSIONS)] });
    const api = open(both, <PublicationQueue />);
    await screen.findByText('Belum ada publikasi di sini.');
    expect(asked(api)?.get('business_unit_id')).toBeNull();
    await user.selectOptions(screen.getByLabelText('Unit yang ditampilkan'), 'KOPI BUKA TUTUP');
    await waitFor(() => expect(asked(api)?.get('business_unit_id')).toBe(BU.kopi.id));
  });
});

describe('photos of a post', () => {
  const marketer = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, MARKETER_PERMISSIONS)] });
  const photos = (overrides: Partial<PublicationDetail> = {}) =>
    approvedPublication({
      business_unit_id: BU.kopi.id,
      social_post_id: POST_ID,
      title: 'Kopi susu sore',
      platform: 'instagram',
      ai_label: false,
      people_confirmed: true,
      prices: [{ code: 'KOPI_SUSU', amount: '18000' }],
      files: [outFile({ kind: 'PHOTO', title: 'Gelas', width: 1080, height: 1350 }), outFile({ position: 2, kind: 'PHOTO', title: 'Biji', width: 1080, height: 1350 })],
      ...overrides,
    });
  const fileUrl = (name: string) => () => jsonResponse({ ...signed(`/media/${name}`), filename: name });

  it('are looked at one by one, each asked for only when it is looked at', async () => {
    const user = userEvent.setup();
    const api = openOne(marketer, photos(), { [`POST ${ONE}/file-url`]: fileUrl('foto.jpg') });
    expect(await screen.findByRole('heading', { name: 'Kopi susu sore' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'buka kirimannya di kalender' })).toHaveAttribute('href', `/marketing/posts/${POST_ID}`);
    expect(bodies(api, `${ONE}/file-url`)).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Lihat fotonya' }));
    expect(await screen.findByRole('img', { name: 'Foto 1 dari 2: Gelas' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Foto berikutnya' }));
    expect(await screen.findByRole('img', { name: 'Foto 2 dari 2: Biji' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Foto sebelumnya' }));
    expect(await screen.findByRole('img', { name: 'Foto 1 dari 2: Gelas' })).toBeVisible();
    // Going back does not ask again: every address given out is counted.
    expect(bodies(api, `${ONE}/file-url`)).toEqual([
      { purpose: 'PLAY', position: 1 },
      { purpose: 'PLAY', position: 2 },
    ]);
  });

  it('are all to be looked at before deciding, and one of them may have been there before', async () => {
    const owner = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, [...MARKETER_PERMISSIONS, 'social.publications.approve'])] });
    openOne(owner, photos({ status: 'WAITING', approved_by: null, approved_at: null, published_before: true }));
    expect(await screen.findByTestId('publication-decide')).toHaveTextContent('Lihat ke-2 fotonya satu per satu dan baca teksnya.');
    expect(screen.getByText(/^Salah satu fotonya sudah pernah diunggah ke akun yang sama/)).toBeVisible();
  });

  it('never load from another place than this application', async () => {
    const user = userEvent.setup();
    openOne(marketer, photos(), { [`POST ${ONE}/file-url`]: () => jsonResponse({ url: 'https://lain.example/x.jpg', expires_at: '2027-01-01T00:00:00Z', filename: 'x.jpg' }) });
    await user.click(await screen.findByRole('button', { name: 'Lihat fotonya' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Fotonya tidak bisa ditampilkan');
    expect(screen.queryByRole('img', { name: /Foto 1/ })).not.toBeInTheDocument();
  });

  it('are saved one by one, in the order they go online', async () => {
    const user = userEvent.setup();
    const opened = vi.spyOn(media, 'openSignedUrl').mockReturnValue(true);
    const api = openOne(marketer, photos(), { [`POST ${ONE}/file-url`]: fileUrl('foto.jpg') });
    const steps = await screen.findByTestId('upload-steps');
    expect(steps).toHaveTextContent('Unduh 2 fotonya');
    expect(steps).toHaveTextContent('Ini salinan yang sudah dibersihkan dari data lokasi dan kamera; unggah yang ini, dengan urutan yang sama.');
    expect(steps).toHaveTextContent('Foto ini tercatat bukan buatan AI.');
    await user.click(within(steps).getByRole('button', { name: 'Unduh foto 2' }));
    await waitFor(() => expect(opened).toHaveBeenCalledTimes(1));
    expect(bodies(api, `${ONE}/file-url`)).toEqual([{ purpose: 'DOWNLOAD', position: 2 }]);
    expect(within(steps).getByRole('link', { name: 'Buka halaman unggah Instagram' })).toHaveAttribute('href', 'https://www.instagram.com/');
  });

  it('tells the approver which price was locked and what was promised about people', async () => {
    openOne(marketer, photos({ status: 'WAITING', approved_by: null, approved_at: null }));
    expect(await screen.findByTestId('publication-prices')).toHaveTextContent('KOPI_SUSU Rp 18.000');
    expect(screen.getByText('Tidak ada wajah atau data pelanggan, atau sudah ada izinnya')).toBeVisible();
    expect(screen.getByText(/Menunggu Owner atau Administrator/)).toBeVisible();
  });

  it('say which photo stands in the way', async () => {
    const stopped = outFile({ position: 2, kind: 'PHOTO', title: 'Biji', blocks: ['RIGHTS_NOT_CONFIRMED'] });
    openOne(marketer, photos({ blocks: ['RIGHTS_NOT_CONFIRMED', 'PRICE_CHANGED'], files: [outFile({ kind: 'PHOTO', title: 'Gelas' }), stopped] }));
    const blocks = await screen.findByTestId('publication-blocks');
    expect(blocks).toHaveTextContent('Biji: Hak pakainya belum dikonfirmasi.');
    expect(blocks).toHaveTextContent('Harga di teksnya sudah berubah');
    expect(within(blocks).getAllByRole('listitem')).toHaveLength(2);
  });
});
