import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { MarketingCalendar } from '@/components/marketing/MarketingCalendar';
import { NewPost } from '@/components/marketing/NewPost';
import { PostView } from '@/components/marketing/PostView';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Me, Post, PostFile } from '@/lib/types';

import { ASSET_ID, assetFixture, BU, jsonResponse, makeMe, NO_NOTIFICATIONS, signed, stubApi, unit } from './fixtures';
import { CAMPAIGN_ID, campaignRow, MARKETER_PERMISSIONS, photoFile, POST_ID, postFixture, postRow, reading } from './marketingFixtures';
import { schemaErrors } from './openapiSchema';
import { PUBLICATION_ID, publicationDetail } from './publicationFixtures';
import { VIDEO_OPERATOR_PERMISSIONS } from './videoFixtures';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }), usePathname: () => '/marketing' }));

const NOW = new Date('2026-12-31T05:00:00Z'); // a Thursday, noon in WIB
const CALENDAR = 'GET /api/v1/marketing/calendar';
const CAMPAIGNS = 'GET /api/v1/marketing/campaigns';
const POSTS = '/api/v1/marketing/posts';
const ONE = `${POSTS}/${POST_ID}`;
const SECOND = '66666666-6666-4666-8666-666666666662';
const CLIP = '66666666-6666-4666-8666-666666666663';
const PRODUCT = { id: '44444444-4444-4444-8444-444444444441', business_unit_id: BU.kopi.id, code: 'KOPI_SUSU', name: 'Kopi Susu', kind: 'RACIK', position: 1, status: 'ACTIVE', stock_item_id: null, version: 1, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z' };

const marketer = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, MARKETER_PERMISSIONS)] });
const reader = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['marketing.read', 'assets.read', 'kopi.catalog.read'])] });
const both = makeMe({ global_permissions: [], business_units: [unit(BU.stock, VIDEO_OPERATOR_PERMISSIONS), unit(BU.kopi, MARKETER_PERMISSIONS)] });

type Routes = Parameters<typeof stubApi>[0];
const errorResponse = (status: number, code: string, fields: { field: string; code: string }[] = []) =>
  jsonResponse({ code, message: 'x', request_id: 'r1', field_errors: fields.map((one) => ({ ...one, message: 'x' })) }, { status });
const page = (items: unknown[] = []) => jsonResponse({ items, next_cursor: null });
const photo = (id: string, title: string) =>
  assetFixture({ id, title, kind: 'IMAGE', business_unit_id: BU.kopi.id, rights_status: 'CONFIRMED', thumbnail: signed(`thumb/${id}.jpg`) });

function open(me: Me, view: React.ReactNode, routes: Routes = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/kopi/products': () => jsonResponse({ items: [PRODUCT] }),
    [CALENDAR]: () => jsonResponse({ items: [], truncated: false, missed: 0, undated: 0 }),
    [CAMPAIGNS]: () => jsonResponse({ items: [campaignRow()], truncated: false }),
    [`GET /api/v1/assets/${ASSET_ID}`]: () => jsonResponse(photo(ASSET_ID, 'Gelas kopi susu')),
    [`GET /api/v1/assets/${SECOND}`]: () => jsonResponse(photo(SECOND, 'Biji kopi')),
    [`GET /api/v1/assets/${CLIP}`]: () => jsonResponse(assetFixture({ id: CLIP, title: 'Klip pendek' })),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}
type Api = ReturnType<typeof stubApi>;
const bodies = (api: Api, method: string, path: string) =>
  api.calls.filter((call) => call.method === method && call.url.pathname === path).map((call) => (call.init?.body ? (JSON.parse(String(call.init.body)) as Record<string, unknown>) : undefined));
const asked = (api: Api, path: string) => api.calls.filter((call) => call.method === 'GET' && call.url.pathname === path).at(-1)?.url.searchParams;
const openPost = (me: Me, post: Post | (() => Post), routes: Routes = {}) =>
  open(me, <PostView postId={POST_ID} />, { [`GET ${ONE}`]: () => jsonResponse(typeof post === 'function' ? post() : post), ...routes });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: NOW });
  setCsrfToken('csrf');
});
afterEach(() => {
  vi.useRealTimers();
  setCsrfToken(null);
  push.mockReset();
  vi.restoreAllMocks();
});

describe('the calendar', () => {
  it('puts every post on its day in WIB, with its hour and how far it is', async () => {
    const api = open(marketer, <MarketingCalendar />, {
      [CALENDAR]: () =>
        jsonResponse({
          items: [
            postRow({ id: `${POST_ID.slice(0, -1)}2`, title: 'Biji baru', planned_at: '2026-12-29T23:30:00Z', missed: true }),
            postRow({ state: 'APPROVED', publication_id: PUBLICATION_ID }),
          ],
          truncated: false,
          missed: 4,
          undated: 2,
        }),
    });
    const wednesday = await screen.findByRole('listitem', { name: 'Rabu, 30 Des 2026' });
    expect(await within(wednesday).findByRole('link', { name: /Biji baru/ })).toHaveTextContent('06.30');
    expect(within(wednesday).getByRole('link', { name: 'Kiriman baru untuk Rabu, 30 Des 2026' })).toHaveAttribute('href', '/marketing/posts/new?day=2026-12-30');
    expect(wednesday).toHaveTextContent('Terlewat');
    const today = screen.getByRole('listitem', { name: 'Kamis, 31 Des 2026, hari ini' });
    expect(within(today).getByRole('link', { name: /Kopi susu sore/ })).toHaveAttribute('href', `/marketing/posts/${POST_ID}`);
    expect(today).toHaveTextContent('17.00');
    expect(today).toHaveTextContent('Siap diunggah');
    expect(asked(api, '/api/v1/marketing/calendar')?.toString()).toBe('from=2026-12-28&to=2027-01-03');
  });

  it('warns about what may not go online any more, or has to come down', async () => {
    open(marketer, <MarketingCalendar />, {
      [CALENDAR]: () =>
        jsonResponse({
          items: [
            postRow({ title: 'Harga lama', state: 'APPROVED', blocked: true }),
            postRow({ id: SECOND, title: 'Foto dicabut', state: 'PUBLISHED', needs_takedown: true }),
            postRow({ id: CLIP, title: 'Baik-baik saja', state: 'APPROVED' }),
          ],
          truncated: false,
          missed: 0,
          undated: 0,
        }),
    });
    expect(await screen.findByRole('link', { name: /Harga lama/ })).toHaveTextContent('Jangan diunggah');
    expect(screen.getByRole('link', { name: /Foto dicabut/ })).toHaveTextContent('Perlu diturunkan');
    expect(screen.getByRole('link', { name: /Baik-baik saja/ })).not.toHaveTextContent(/Jangan diunggah|Perlu diturunkan/);
  });

  it('turns to the next week and back to this one', async () => {
    const user = userEvent.setup();
    const api = open(marketer, <MarketingCalendar />);
    await user.click(await screen.findByRole('button', { name: 'Minggu berikutnya' }));
    await waitFor(() => expect(asked(api, '/api/v1/marketing/calendar')?.get('from')).toBe('2027-01-04'));
    expect(screen.getByText('4 Jan 2027 – 10 Jan 2027')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Minggu ini' }));
    await waitFor(() => expect(asked(api, '/api/v1/marketing/calendar')?.get('from')).toBe('2026-12-28'));
  });

  it('leads from what was missed to the list of it', async () => {
    const user = userEvent.setup();
    const api = open(marketer, <MarketingCalendar />, {
      [CALENDAR]: () => jsonResponse({ items: [], truncated: true, missed: 3, undated: 1 }),
      [`GET ${POSTS}`]: () => page([postRow({ missed: true })]),
    });
    expect(await screen.findByText(/hanya sebagian yang tampil/)).toBeVisible();
    expect(screen.getByRole('button', { name: '1 belum ada tanggal' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: '3 terlewat' }));
    expect(await screen.findByTestId('post-row')).toHaveTextContent('Kamis, 31 Des 2026, 17.00 WIB');
    expect(asked(api, POSTS)?.get('view')).toBe('MISSED');
    expect(screen.getByLabelText('Tampilkan')).toHaveValue('MISSED');
    await user.selectOptions(screen.getByLabelText('Tampilkan'), 'IDEAS');
    await waitFor(() => expect(asked(api, POSTS)?.get('view')).toBe('IDEAS'));
  });

  it('opens at the list a link asks for', async () => {
    const api = open(marketer, <MarketingCalendar view="MISSED" />, { [`GET ${POSTS}`]: () => page([postRow({ missed: true })]) });
    expect(await screen.findByTestId('post-row')).toBeVisible();
    expect(asked(api, POSTS)?.get('view')).toBe('MISSED');
  });

  it('opens at the unit a link counted, whatever the topbar shows', async () => {
    const api = open(both, <MarketingCalendar view="MISSED" unit={BU.kopi.id} />, { [`GET ${POSTS}`]: () => page([postRow({ missed: true })]) });
    expect(await screen.findByTestId('post-row')).toBeVisible();
    expect(asked(api, POSTS)?.get('business_unit_id')).toBe(BU.kopi.id);
    expect(screen.getByLabelText('Unit yang ditampilkan')).toHaveValue(BU.kopi.id);
  });

  it('offers a new post only to who may write one', async () => {
    open(reader, <MarketingCalendar />);
    expect(await screen.findByText('28 Des 2026 – 3 Jan 2027')).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Kiriman baru' })).not.toBeInTheDocument();
  });

  it('is closed to who reads the calendar of no unit', async () => {
    const api = open(makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['marketing.read', 'assets.read'])] }), <MarketingCalendar />);
    expect(await screen.findByRole('heading', { name: 'Akses ditolak' })).toBeVisible();
    expect(api.calls.some((call) => call.url.pathname.startsWith('/api/v1/marketing'))).toBe(false);
  });

  it('shows all units together, or one of them', async () => {
    const user = userEvent.setup();
    const api = open(both, <MarketingCalendar />);
    await screen.findByText('28 Des 2026 – 3 Jan 2027');
    expect(asked(api, '/api/v1/marketing/calendar')?.get('business_unit_id')).toBeNull();
    await user.selectOptions(screen.getByLabelText('Unit yang ditampilkan'), 'KOPI BUKA TUTUP');
    await waitFor(() => expect(asked(api, '/api/v1/marketing/calendar')?.get('business_unit_id')).toBe(BU.kopi.id));
  });
});

describe('writing a post', () => {
  const library = {
    'GET /api/v1/assets': ({ url }: { url: URL }) =>
      page(url.searchParams.get('kind') === 'IMAGE' ? [photo(ASSET_ID, 'Gelas kopi susu'), photo(SECOND, 'Biji kopi')] : [assetFixture({ id: CLIP, title: 'Klip pendek', business_unit_id: BU.kopi.id })]),
  };

  it('sends what the API declares: photos in their order, the hour in WIB, the price as a tag', async () => {
    const user = userEvent.setup();
    const api = open(marketer, <NewPost />, { ...library, [`POST ${POSTS}`]: () => jsonResponse(postFixture(), { status: 201 }) });
    await user.type(await screen.findByLabelText('Judul'), 'Kopi susu sore');
    await user.selectOptions(screen.getByLabelText('Diunggah ke'), 'instagram');
    await user.type(screen.getByLabelText('Nama akun atau halaman'), '@kopibukatutup');
    await user.type(screen.getByLabelText('Tanggal'), '2027-01-01');
    await user.type(screen.getByLabelText('Jam (WIB)'), '06:30');
    await user.selectOptions(await screen.findByLabelText('Produk yang diangkat (boleh kosong)'), 'Kopi Susu');
    await user.type(screen.getByLabelText('Teks unggahan'), 'Cuma ');
    await user.click(screen.getByRole('button', { name: 'Sisipkan harga Kopi Susu' }));
    expect(screen.getByLabelText('Teks unggahan')).toHaveValue('Cuma {{harga:KOPI_SUSU}}');
    await user.type(screen.getByLabelText('Tagar (boleh kosong)'), '#kopi');

    await user.click(screen.getByRole('button', { name: 'Pilih dari Aset…' }));
    await user.click(await screen.findByRole('button', { name: 'Pilih Gelas kopi susu' }));
    await user.click(screen.getByRole('button', { name: 'Pilih Biji kopi' }));
    await user.click(screen.getByRole('button', { name: 'Majukan Biji kopi' }));
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/marketing/posts/${POST_ID}`));

    const [sent] = bodies(api, 'POST', POSTS);
    expect(sent).toEqual({
      business_unit_id: BU.kopi.id,
      status: 'DRAFT',
      title: 'Kopi susu sore',
      note: null,
      platform: 'instagram',
      account_name: '@kopibukatutup',
      planned_at: '2026-12-31T23:30:00.000Z',
      product_id: PRODUCT.id,
      caption: 'Cuma {{harga:KOPI_SUSU}}',
      hashtags: ['#kopi'],
      visibility: 'PUBLIC',
      asset_ids: [SECOND, ASSET_ID],
      campaign_id: null,
    });
    expect(schemaErrors('PostCreate', sent)).toEqual([]);
  });

  it('belongs to the campaign it was started from', async () => {
    const user = userEvent.setup();
    const api = open(marketer, <NewPost campaign={CAMPAIGN_ID} />, { [`POST ${POSTS}`]: () => jsonResponse(postFixture(), { status: 201 }) });
    await waitFor(() => expect(screen.getByLabelText('Kampanye (boleh kosong)')).toHaveValue(CAMPAIGN_ID));
    await user.type(screen.getByLabelText('Judul'), 'Resep baru');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(bodies(api, 'POST', POSTS)[0]).toMatchObject({ campaign_id: CAMPAIGN_ID }));
  });

  it('shows a campaign that is not in the list, so it can be taken off', async () => {
    const user = userEvent.setup();
    const elsewhere = '66666666-6666-4666-8666-666666666669';
    const api = open(marketer, <NewPost campaign={elsewhere} />, { [`POST ${POSTS}`]: () => jsonResponse(postFixture(), { status: 201 }) });
    expect(await screen.findByRole('option', { name: 'Kampanye lain, tidak ada di daftar ini' })).toBeInTheDocument();
    expect(screen.getByLabelText('Kampanye (boleh kosong)')).toHaveValue(elsewhere);
    await user.selectOptions(screen.getByLabelText('Kampanye (boleh kosong)'), 'Tidak ada');
    await user.type(screen.getByLabelText('Judul'), 'Resep baru');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(bodies(api, 'POST', POSTS)[0]).toMatchObject({ campaign_id: null }));
  });

  it('keeps an idea with nothing but a title', async () => {
    const user = userEvent.setup();
    const api = open(marketer, <NewPost day="2027-01-02" />, { [`POST ${POSTS}`]: () => jsonResponse(postFixture({ state: 'IDEA' }), { status: 201 }) });
    expect(await screen.findByLabelText('Tanggal')).toHaveValue('2027-01-02'); // from the day of the calendar
    expect(screen.getByRole('button', { name: 'Simpan sebagai ide' })).toBeDisabled();
    await user.type(screen.getByLabelText('Judul'), 'Resep baru');
    await user.clear(screen.getByLabelText('Tanggal'));
    await user.click(screen.getByRole('button', { name: 'Simpan sebagai ide' }));
    await waitFor(() => expect(bodies(api, 'POST', POSTS)[0]).toMatchObject({ status: 'IDEA', title: 'Resep baru', platform: null, planned_at: null, asset_ids: [] }));
  });

  it('asks for the other half of a day without an hour', async () => {
    const user = userEvent.setup();
    open(marketer, <NewPost />, {});
    await user.type(await screen.findByLabelText('Judul'), 'Resep baru');
    await user.type(screen.getByLabelText('Tanggal'), '2027-01-01');
    expect(screen.getByLabelText('Jam (WIB)')).toHaveAccessibleDescription(/Isi tanggal dan jamnya, atau kosongkan keduanya/);
    expect(screen.getByRole('button', { name: 'Simpan draf' })).toBeDisabled();
  });

  it('takes one video or photos, never both, and has no products in the Stock unit', async () => {
    const user = userEvent.setup();
    open(both, <NewPost unitId={BU.stock.id} />, library);
    await user.click(await screen.findByRole('button', { name: 'Pilih dari Aset…' }));
    expect(screen.queryByLabelText('Produk yang diangkat (boleh kosong)')).not.toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Pilih Gelas kopi susu' }));
    await user.selectOptions(screen.getByLabelText('Jenis file'), 'VIDEO');
    await user.click(await screen.findByRole('button', { name: 'Pilih Klip pendek' }));
    const chosen = screen.getByRole('list', { name: 'File yang dipilih' });
    expect(within(chosen).getAllByRole('listitem')).toHaveLength(1);
    expect(chosen).toHaveTextContent('Klip pendek');
    await user.selectOptions(screen.getByLabelText('Untuk unit bisnis'), 'KOPI BUKA TUTUP');
    expect(await screen.findByLabelText('Produk yang diangkat (boleh kosong)')).toBeVisible();
    expect(screen.queryByRole('list', { name: 'File yang dipilih' })).not.toBeInTheDocument(); // the files stay in their unit
  });

  it('puts a refusal at its field', async () => {
    const user = userEvent.setup();
    open(marketer, <NewPost />, {
      [`POST ${POSTS}`]: () => errorResponse(400, 'VALIDATION_FAILED', [{ field: 'title', code: 'TOO_LONG' }, { field: 'hashtags', code: 'HASHTAG_INVALID' }]),
    });
    await user.type(await screen.findByLabelText('Judul'), 'Resep baru');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(screen.getByLabelText('Judul')).toHaveAccessibleDescription(/Terlalu panjang/));
    expect(screen.getByLabelText('Tagar (boleh kosong)')).toHaveAccessibleDescription(/Tagar hanya boleh huruf/);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('a draft', () => {
  it('shows the text as it would go online and changes only what was changed', async () => {
    const user = userEvent.setup();
    let post = postFixture();
    const api = openPost(marketer, () => post, {
      [`PATCH ${ONE}`]: () => {
        post = postFixture({ title: 'Kopi susu malam', version: 2 });
        return jsonResponse(post);
      },
    });
    expect(await screen.findByTestId('post-text')).toHaveTextContent('Rp 18.000 saja');
    await user.click(screen.getByRole('button', { name: 'Ubah' }));
    const title = screen.getByLabelText('Judul');
    await user.clear(title);
    await user.type(title, 'Kopi susu malam');
    await user.click(screen.getByRole('button', { name: 'Simpan perubahan' }));
    expect(await screen.findByRole('heading', { name: 'Kopi susu malam' })).toBeVisible();
    const [sent] = bodies(api, 'PATCH', ONE);
    expect(sent).toEqual({ expected_version: 1, title: 'Kopi susu malam' });
    expect(schemaErrors('PostUpdate', sent)).toEqual([]);
  });

  it('is sent once the promise about people is made, once however often the button is pressed', async () => {
    const user = userEvent.setup();
    let refuse = true;
    const api = openPost(marketer, postFixture(), {
      [`POST ${ONE}/request`]: () => (refuse ? errorResponse(503, 'SERVICE_UNAVAILABLE') : jsonResponse(publicationDetail(), { status: 201 })),
    });
    const send = await screen.findByRole('button', { name: 'Minta persetujuan' });
    expect(send).toBeDisabled();
    await user.click(screen.getByRole('checkbox', { name: /wajah atau data pelanggan/ }));
    await user.click(send);
    expect(await screen.findByRole('alert')).toBeVisible();
    refuse = false;
    await user.click(send);
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/publications/${PUBLICATION_ID}`));
    const sent = bodies(api, 'POST', `${ONE}/request`);
    expect(sent[1]).toEqual({ expected_version: 1, people_confirmed: true });
    expect(schemaErrors('PostSend', sent[1])).toEqual([]);
    const keys = api.calls.filter((call) => call.url.pathname === `${ONE}/request`).map((call) => new Headers(call.init?.headers).get('Idempotency-Key'));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it('says what is missing, what is wrong with a price, and why a file is not free', async () => {
    openPost(marketer, postFixture({ planned_at: null, account_name: null, text: null, text_problem: 'PRICE_UNKNOWN', files: [photoFile({ blocks: ['RIGHTS_NOT_CONFIRMED'] })] }));
    const send = await screen.findByTestId('send-post');
    expect(send).toHaveTextContent('Masih kurang: akun, tanggal dan jam.');
    expect(send).toHaveTextContent('daftar harga');
    expect(send).toHaveTextContent('Gelas kopi susu: Hak pakainya belum dikonfirmasi.');
    expect(within(send).queryByRole('button', { name: 'Minta persetujuan' })).not.toBeInTheDocument();
    expect(screen.getByTestId('post-text')).toHaveTextContent('{{harga:KOPI_SUSU}}');
  });

  it('asks again for the copy of a photo that failed', async () => {
    const user = userEvent.setup();
    let post = postFixture({ files: [photoFile({ copy_status: 'FAILED', copy_error: 'PHOTO_UNAVAILABLE', blocks: ['COPY_NOT_READY'], width: null, height: null })] });
    const api = openPost(marketer, () => post, {
      [`PATCH ${ONE}`]: () => {
        post = postFixture({ files: [photoFile({ copy_status: 'QUEUED', blocks: ['COPY_NOT_READY'] })] });
        return jsonResponse(post);
      },
    });
    expect(await screen.findByText(/Salinan untuk diunggah gagal dibuat/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Buat lagi salinannya' }));
    expect(await screen.findByText(/Salinan untuk diunggah sedang dibuat/)).toBeVisible();
    expect(bodies(api, 'PATCH', ONE)).toEqual([{ expected_version: 1, asset_ids: [ASSET_ID] }]);
  });

  it('offers a copy of a video chosen before videos had one, and only while it is a draft', async () => {
    const user = userEvent.setup();
    const video = (overrides: Partial<PostFile> = {}) => photoFile({ kind: 'VIDEO', title: 'Barista', copy_status: null, blocks: ['COPY_NOT_READY'], width: null, height: null, ...overrides });
    let post = postFixture({ files: [video()] });
    const api = openPost(marketer, () => post, {
      [`PATCH ${ONE}`]: () => {
        post = postFixture({ files: [video({ copy_status: 'QUEUED' })] });
        return jsonResponse(post);
      },
    });
    expect(await screen.findByText('Salinan untuk diunggah belum dibuat.')).toBeVisible();
    expect(screen.getByTestId('send-post')).toHaveTextContent('Barista: Salinan untuk diunggah belum jadi.');
    await user.click(screen.getByRole('button', { name: 'Buat lagi salinannya' }));
    expect(await screen.findByText(/Salinan untuk diunggah sedang dibuat/)).toBeVisible();
    expect(bodies(api, 'PATCH', ONE)).toEqual([{ expected_version: 1, asset_ids: [ASSET_ID] }]);
  });

  it.each([
    ['VIDEO_PLACE_LEFT', /menyimpan sebuah lokasi.*Jangan unggah video aslinya/],
    ['VIDEO_HIDES_PICTURES', /sudah dipotong.*masih ada di dalam filenya/],
    ['VIDEO_COPY_DIFFERS', /Ekspor ulang/],
    ['PHOTO_SOURCE_INVALID', /JPEG atau PNG/],
    ['VIDEO_SOURCE_MISSING', /tidak ada lagi di penyimpanan/],
    ['VIDEO_OUTPUT_INFECTED', /pemindai virus/],
    ['SOMETHING_NEW', /SOMETHING_NEW/],
  ])('says what to do about a copy that failed for good: %s', async (code, text) => {
    const kind = code.startsWith('PHOTO') ? 'PHOTO' : 'VIDEO';
    openPost(marketer, postFixture({ files: [photoFile({ kind, copy_status: 'FAILED', copy_error: code, blocks: ['COPY_NOT_READY'] })] }));
    expect(await screen.findByText(text)).toBeVisible();
    // The same file would fail in the same way.
    expect(screen.queryByRole('button', { name: 'Buat lagi salinannya' })).not.toBeInTheDocument();
  });

  it.each(['PUBLISHED', 'REMOVED', 'DISCARDED'])('says nothing of a copy once the post no longer goes out: %s', async (state) => {
    openPost(marketer, postFixture({ state, files: [photoFile({ kind: 'VIDEO', copy_status: null }), photoFile({ position: 2, copy_status: 'FAILED', copy_error: 'PHOTO_ERROR' })] }));
    expect(await screen.findByRole('list', { name: 'File kiriman ini' })).toBeVisible();
    expect(screen.queryByText(/Salinan untuk diunggah/)).not.toBeInTheDocument();
  });

  it('tells how a request that was sent without its copy gets one', async () => {
    openPost(marketer, postFixture({ state: 'WAITING', files: [photoFile({ kind: 'VIDEO', copy_status: null, blocks: ['COPY_NOT_READY'] })] }));
    expect(await screen.findByText(/belum dibuat. Batalkan dulu permintaannya/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Buat lagi salinannya' })).not.toBeInTheDocument();
  });

  it('can be copied for another platform and put away', async () => {
    const user = userEvent.setup();
    const copyId = `${POST_ID.slice(0, -1)}9`;
    const api = openPost(marketer, postFixture(), {
      [`POST ${ONE}/copy`]: () => jsonResponse(postFixture({ id: copyId }), { status: 201 }),
      [`POST ${ONE}/discard`]: () => jsonResponse(postFixture({ state: 'DISCARDED', version: 2 })),
    });
    await user.click(await screen.findByRole('button', { name: 'Salin ke platform lain…' }));
    await user.selectOptions(screen.getByLabelText('Salin ke'), 'tiktok');
    await user.click(screen.getByRole('button', { name: 'Buat salinannya' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/marketing/posts/${copyId}`));
    expect(bodies(api, 'POST', `${ONE}/copy`)).toEqual([{ platform: 'tiktok', account_name: null }]);
    await user.click(screen.getByRole('button', { name: 'Sisihkan' }));
    expect(await screen.findByRole('button', { name: 'Pakai lagi' })).toBeVisible();
    expect(screen.queryByTestId('send-post')).not.toBeInTheDocument();
  });

  it('is only read by who may not write', async () => {
    openPost(reader, postFixture());
    expect(await screen.findByTestId('post-text')).toBeVisible();
    for (const name of ['Ubah', 'Sisihkan', 'Salin ke platform lain…', 'Minta persetujuan']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    }
  });

  it('says that somebody else changed it and loads theirs', async () => {
    const user = userEvent.setup();
    let post = postFixture();
    openPost(marketer, () => post, {
      [`POST ${ONE}/discard`]: () => {
        post = postFixture({ title: 'Judul orang lain', version: 5 });
        return errorResponse(409, 'VERSION_CONFLICT');
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Sisihkan' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('diubah orang lain');
    await user.click(screen.getByRole('button', { name: 'Muat yang terbaru' }));
    expect(await screen.findByRole('heading', { name: 'Judul orang lain' })).toBeVisible();
  });
});

describe('two people at one post', () => {
  it('never writes over what somebody else saved, and keeps what was typed', async () => {
    const user = userEvent.setup();
    let post = postFixture({ files: [photoFile({ copy_status: 'QUEUED' })] }); // a page that looks again by itself
    const theirs = postFixture({ caption: 'Teks orang lain', hashtags: ['baru'], version: 2 });
    const api = openPost(marketer, () => post, {
      [`PATCH ${ONE}`]: ({ init }) => {
        const sent = JSON.parse(String(init?.body)) as { expected_version: number };
        if (sent.expected_version !== post.version) {
          return errorResponse(409, 'VERSION_CONFLICT');
        }
        post = { ...post, title: 'Judul saya', version: 3 };
        return jsonResponse(post);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Ubah' }));
    await user.clear(screen.getByLabelText('Judul'));
    await user.type(screen.getByLabelText('Judul'), 'Judul saya');
    post = theirs;
    const before = api.calls.length;
    await waitFor(() => expect(api.calls.length).toBeGreaterThan(before), { timeout: 6_000 }); // it knows version 2 now
    await user.click(screen.getByRole('button', { name: 'Simpan perubahan' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('diubah orang lain');
    expect(bodies(api, 'PATCH', ONE)).toEqual([{ expected_version: 1, title: 'Judul saya' }]);

    await user.click(screen.getByRole('button', { name: 'Muat yang terbaru' }));
    await waitFor(() => expect(screen.getByLabelText('Teks unggahan')).toHaveValue('Teks orang lain'));
    expect(screen.getByLabelText('Judul')).toHaveValue('Judul saya');
    await user.click(screen.getByRole('button', { name: 'Simpan perubahan' }));
    expect(await screen.findByRole('heading', { name: 'Judul saya' })).toBeVisible();
    expect(bodies(api, 'PATCH', ONE)[1]).toEqual({ expected_version: 2, title: 'Judul saya' });
  }, 15_000);
});

describe('a post that was sent', () => {
  const sent = (overrides: Partial<Post> = {}) =>
    postFixture({
      state: 'APPROVED',
      publications: [{ id: PUBLICATION_ID, status: 'APPROVED', requested_by: { id: 'x', display_name: 'Kopi Marketing Demo' }, requested_at: '2026-12-30T04:00:00Z', published_at: null, post_url: null, blocked: false, needs_takedown: false, note: null }],
      ...overrides,
    });

  it('leads to its publication, and only its hour can still move', async () => {
    const user = userEvent.setup();
    const api = openPost(marketer, sent(), { [`PATCH ${ONE}`]: () => jsonResponse(sent({ planned_at: '2027-01-01T01:00:00Z', version: 2 })) });
    expect(await screen.findByRole('link', { name: 'Buka langkah mengunggahnya' })).toHaveAttribute('href', `/publications/${PUBLICATION_ID}`);
    expect(screen.queryByRole('button', { name: 'Ubah' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Pindahkan jamnya…' }));
    await user.clear(screen.getByLabelText('Tanggal'));
    await user.type(screen.getByLabelText('Tanggal'), '2027-01-01');
    await user.clear(screen.getByLabelText('Jam (WIB)'));
    await user.type(screen.getByLabelText('Jam (WIB)'), '08:00');
    await user.click(screen.getByRole('button', { name: 'Simpan jamnya' }));
    expect(await screen.findByText('Jumat, 1 Jan 2027, 08.00 WIB')).toBeVisible();
    expect(bodies(api, 'PATCH', ONE)).toEqual([{ expected_version: 1, planned_at: '2027-01-01T01:00:00.000Z' }]);
  });

  it('can still be put into a campaign, and nothing else is sent', async () => {
    const user = userEvent.setup();
    const api = openPost(marketer, sent(), { [`PATCH ${ONE}`]: () => jsonResponse(sent({ campaign: { id: CAMPAIGN_ID, name: 'Tahun baru di kedai' }, version: 2 })) });
    await user.click(await screen.findByRole('button', { name: 'Ganti kampanye…' }));
    await screen.findByRole('option', { name: 'Tahun baru di kedai' });
    await user.selectOptions(screen.getByLabelText('Kampanye (boleh kosong)'), 'Tahun baru di kedai');
    await user.click(screen.getByRole('button', { name: 'Simpan kampanyenya' }));
    expect(await screen.findByRole('link', { name: 'Tahun baru di kedai' })).toHaveAttribute('href', `/marketing/campaigns/${CAMPAIGN_ID}`);
    const [change] = bodies(api, 'PATCH', ONE);
    expect(change).toEqual({ expected_version: 1, campaign_id: CAMPAIGN_ID });
    expect(schemaErrors('PostUpdate', change)).toEqual([]);
  });

  it('says that its text is the one that was sent, and what stands in the way now', async () => {
    openPost(marketer, sent({ publications: [{ ...sent().publications[0]!, blocked: true }] }));
    expect(await screen.findByRole('heading', { name: 'Teks yang dikirim' })).toBeVisible();
    expect(screen.getByText('Harga yang dikunci saat dikirim: KOPI_SUSU Rp 18.000.')).toBeVisible();
    expect(screen.getAllByText('Jangan diunggah')).toHaveLength(2); // at the top and in the list of what was sent
  });

  it('tells why it came back', async () => {
    openPost(marketer, sent({ state: 'DRAFT', publications: [{ ...sent().publications[0]!, status: 'DECLINED', note: 'Fotonya buram.' }] }));
    expect(await screen.findByText(/Fotonya buram\./)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Ubah' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Minta persetujuan' })).toBeVisible();
  });
});

describe('how a post did', () => {
  const online = (overrides: Partial<Post> = {}) => postFixture({ state: 'PUBLISHED', ...overrides });

  it('has no numbers before it is online', async () => {
    openPost(marketer, postFixture());
    expect(await screen.findByTestId('post-text')).toBeVisible();
    expect(screen.queryByTestId('post-numbers')).not.toBeInTheDocument();
  });

  it('says that nobody wrote them down, and takes those that are known', async () => {
    const user = userEvent.setup();
    const METRICS = `${ONE}/metrics`;
    let post = online();
    const api = openPost(marketer, () => post, { [`POST ${METRICS}`]: () => jsonResponse((post = online({ metrics: [reading()] })), { status: 201 }) });
    const panel = await screen.findByTestId('post-numbers');
    expect(panel).toHaveTextContent('Angkanya belum dicatat');
    await user.click(within(panel).getByRole('button', { name: 'Catat angka…' }));
    expect(within(panel).getByLabelText('Dibaca tanggal')).toHaveValue('2026-12-31');
    const save = within(panel).getByRole('button', { name: 'Simpan angkanya' });
    expect(save).toBeDisabled();
    await user.type(within(panel).getByLabelText('Dilihat'), '1.200');
    await user.type(within(panel).getByLabelText('Suka'), '90');
    await user.type(within(panel).getByLabelText('Klik'), '0');
    await user.type(within(panel).getByLabelText('Komentar'), 'banyak');
    await user.click(save);
    expect(within(panel).getByLabelText('Komentar')).toHaveAccessibleDescription(/angka bulat/);
    await waitFor(() => expect(within(panel).getByLabelText('Komentar')).toHaveFocus());
    expect(bodies(api, 'POST', METRICS)).toEqual([]);
    await user.clear(within(panel).getByLabelText('Komentar'));
    await user.click(save);
    await waitFor(() => expect(panel).toHaveTextContent('Dilihat1.200'));
    expect(panel).toHaveTextContent('Komentarbelum dicatat');
    expect(panel).toHaveTextContent('Klik0');
    const [sent] = bodies(api, 'POST', METRICS);
    expect(sent).toEqual({ read_on: '2026-12-31', views: 1200, likes: 90, comments: null, shares: null, clicks: 0 });
    expect(schemaErrors('ReadingCreate', sent)).toEqual([]);
  });

  it('shows what was saved, also when the page cannot be read again', async () => {
    const user = userEvent.setup();
    let saved = false;
    openPost(marketer, online(), {
      [`GET ${ONE}`]: () => (saved ? errorResponse(503, 'SERVICE_UNAVAILABLE') : jsonResponse(online())),
      [`POST ${ONE}/metrics`]: () => {
        saved = true;
        return jsonResponse(online({ metrics: [reading()] }), { status: 201 }); // a reading is no new version of the post
      },
    });
    const panel = await screen.findByTestId('post-numbers');
    await user.click(within(panel).getByRole('button', { name: 'Catat angka…' }));
    await user.type(within(panel).getByLabelText('Dilihat'), '1.200');
    await user.click(within(panel).getByRole('button', { name: 'Simpan angkanya' }));
    expect(await screen.findByText('Angkanya tercatat.')).toBeVisible();
    await waitFor(() => expect(panel).toHaveTextContent('Dilihat1.200'));
    expect(panel).not.toHaveTextContent('Angkanya belum dicatat');
  });

  it('keeps the older readings, and a reader adds none', async () => {
    openPost(reader, online({ metrics: [reading(), reading({ read_on: '2026-12-30', views: 700, likes: null, clicks: null })] }));
    const panel = await screen.findByTestId('post-numbers');
    expect(panel).toHaveTextContent('Dibaca 31 Des 2026 oleh Kopi Marketing Demo');
    expect(within(panel).getByTestId('older-reading')).toHaveTextContent('30 Des 2026: 700 dilihat; belum dicatat: suka, komentar, dibagikan, klik');
    expect(within(panel).queryByRole('button', { name: 'Catat angka…' })).not.toBeInTheDocument();
  });
});
