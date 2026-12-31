import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { DocumentText } from '@/components/knowledge/DocumentText';
import { DocumentView } from '@/components/knowledge/DocumentView';
import { EditDocument } from '@/components/knowledge/EditDocument';
import { KnowledgeHome } from '@/components/knowledge/KnowledgeHome';
import { NewDocument } from '@/components/knowledge/NewDocument';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { KnowledgeDocument, KnowledgeRow, Me } from '@/lib/types';

import { BU, jsonResponse, NO_NOTIFICATIONS, stubApi, makeMe } from './fixtures';
import { adminMe, BODY, DOCUMENT_ID, documentFixture, DRAFT_ID, draftFixture, OWNER, ownerMe, readerMe, rowFixture, textFixture, VERSION_ID, versionFixture, waitingFixture, WRITER, writerMe } from './knowledgeFixtures';
import { schemaErrors } from './openapiSchema';

const nav = vi.hoisted(() => ({ search: '', push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: nav.push }), usePathname: () => '/knowledge', useSearchParams: () => new URLSearchParams(nav.search) }));

const NOW = new Date('2026-12-31T05:00:00Z'); // noon in WIB
const ALL = '/api/v1/knowledge/documents';
const ONE = `${ALL}/${DOCUMENT_ID}`;
const SEARCH = '/api/v1/knowledge/search';

type Routes = Parameters<typeof stubApi>[0];
const refusal = (status: number, code: string, fields: { field: string; code: string }[] = []) =>
  jsonResponse({ code, message: 'x', request_id: 'r1', field_errors: fields.map((one) => ({ ...one, message: 'x' })) }, { status });
const list = (items: KnowledgeRow[], truncated = false) => jsonResponse({ items, truncated });

function open(me: Me, view: React.ReactNode, routes: Routes = {}, address = '') {
  nav.search = address;
  window.history.replaceState(null, '', `/knowledge${address === '' ? '' : `?${address}`}`);
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET ${ALL}`]: () => list([rowFixture()]),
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
const asked = (api: Api, path: string) => api.calls.filter((call) => call.method === 'GET' && call.url.pathname === path).map((call) => Object.fromEntries(call.url.searchParams));
const sent = (api: Api, path: string, method = 'POST') =>
  api.calls.filter((call) => call.method === method && call.url.pathname === path).map((call) => JSON.parse(String(call.init?.body)) as Record<string, unknown>);
const openOne = (me: Me, document: KnowledgeDocument, routes: Routes = {}, address = '') => open(me, <DocumentView id={DOCUMENT_ID} />, { [`GET ${ONE}`]: () => jsonResponse(document), ...routes }, address);
const editOne = (me: Me, document: KnowledgeDocument, routes: Routes = {}) => open(me, <EditDocument id={DOCUMENT_ID} />, { [`GET ${ONE}`]: () => jsonResponse(document), ...routes });
const actions = () => within(screen.getByTestId('knowledge-actions')).queryAllByRole('button').map((button) => button.textContent);

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ['Date'] });
  setCsrfToken('csrf-test-token');
  nav.push.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('builds on data the API declares', () => {
  expect(schemaErrors('KnowledgeDocumentOut', documentFixture({ open: waitingFixture() }))).toEqual([]);
  expect(schemaErrors('KnowledgeRowOut', rowFixture())).toEqual([]);
});

describe('the text of a document', () => {
  it('turns heading and list lines into headings and lists, and keeps the rest as it was written', () => {
    render(<DocumentText body={'Sebelum mulai.\nCuci tangan.\n\n# Takaran\n- Giling halus\n- Air 92 derajat\n\nSelesai.'} />);
    expect(screen.getByRole('heading', { name: 'Takaran' })).toBeVisible();
    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['Giling halus', 'Air 92 derajat']);
    expect(screen.getByText(/Sebelum mulai\.\s+Cuci tangan\./)).toHaveClass('whitespace-pre-wrap');
    expect(screen.getByText('Selesai.')).toBeVisible();
  });

  it('shows markup, addresses and hidden characters as text', () => {
    const { container } = render(<DocumentText body={`# <img src=x onerror=alert(1)>\n<b>tebal</b> https://jahat.test\n- a${String.fromCodePoint(0x202e)}b`} />);
    expect(screen.getByRole('heading')).toHaveTextContent('<img src=x onerror=alert(1)>');
    expect(container.querySelector('img, b, a')).toBeNull();
    expect(container.textContent).not.toContain(String.fromCodePoint(0x202e));
  });
});

describe('the list', () => {
  it('opens with what is in force and leads to each document', async () => {
    const api = open(readerMe, <KnowledgeHome />, { [`GET ${ALL}`]: () => list([rowFixture(), rowFixture({ id: DRAFT_ID, business_unit_id: null, kind: 'MEREK', title: 'Logo dan warna' })]) });
    const row = await screen.findByRole('link', { name: /Cara membuat espresso/ });
    expect(row).toHaveAttribute('href', `/knowledge/${DOCUMENT_ID}`);
    expect(row).toHaveTextContent('Cara kerja (SOP)');
    expect(row).toHaveTextContent('berlaku sejak 1 Des 2026');
    expect(screen.getByRole('link', { name: /Logo dan warna/ })).toHaveTextContent('Semua unit');
    expect(asked(api, ALL)).toEqual([{ state: 'IN_FORCE' }]);
  });

  it('asks by state, unit and kind, and keeps the choice in the address', async () => {
    const user = userEvent.setup();
    const api = open(writerMe, <KnowledgeHome />);
    await screen.findByRole('link', { name: /Cara membuat espresso/ });
    await user.selectOptions(screen.getByLabelText('Tampilkan'), 'Menunggu persetujuan');
    await user.selectOptions(screen.getByLabelText('Unit'), 'Semua unit');
    await user.selectOptions(screen.getByLabelText('Jenis'), 'Produk');
    await waitFor(() => expect(asked(api, ALL).at(-1)).toEqual({ state: 'WAITING', company: 'true', kind: 'PRODUK' }));
    expect(window.location.search).toContain('state=WAITING');
    await user.selectOptions(screen.getByLabelText('Unit'), BU.kopi.name);
    await waitFor(() => expect(asked(api, ALL).at(-1)).toEqual({ state: 'WAITING', business_unit_id: BU.kopi.id, kind: 'PRODUK' }));
  });

  it('offers drafts and writing to who may write only', async () => {
    open(readerMe, <KnowledgeHome />, {}, 'state=DRAFT');
    await screen.findByRole('link', { name: /Cara membuat espresso/ });
    expect(within(screen.getByLabelText('Tampilkan')).queryAllByRole('option').map((option) => option.textContent)).toEqual(['Yang berlaku', 'Akan berlaku', 'Tidak dipakai lagi']);
    expect(screen.queryByRole('link', { name: 'Tulis dokumen' })).not.toBeInTheDocument();
  });

  it('says of a document in force that a new version is on its way', async () => {
    open(writerMe, <KnowledgeHome />, { [`GET ${ALL}`]: () => list([rowFixture({ open: 'WAITING' })], true) });
    expect(await screen.findByRole('link', { name: /Cara membuat espresso/ })).toHaveTextContent('versi baru menunggu persetujuan');
    expect(screen.getByRole('link', { name: 'Tulis dokumen' })).toHaveAttribute('href', '/knowledge/new');
    expect(screen.getByText(/Tidak semuanya tampil/)).toBeVisible();
  });

  it('is empty until somebody writes', async () => {
    open(writerMe, <KnowledgeHome />, { [`GET ${ALL}`]: () => list([]) });
    expect(await screen.findByText(/Belum ada dokumen yang berlaku/)).toBeVisible();
  });

  it('is closed to who may not read it', async () => {
    const api = open(makeMe({ global_permissions: [] }), <KnowledgeHome />);
    expect(await screen.findByText(/Knowledge Base terbuka bagi/)).toBeVisible();
    expect(asked(api, ALL)).toEqual([]);
  });
});

describe('the search', () => {
  const found = { document_id: DOCUMENT_ID, business_unit_id: null, kind: 'SOP', title: 'Cara membuat espresso', heading: 'Takaran', excerpt: 'Tiga takar <b>kopi</b> untuk satu gelas.' };

  it('looks through what is in force and shows the part that has the words, as text', async () => {
    const user = userEvent.setup();
    const api = open(readerMe, <KnowledgeHome />, { [`GET ${SEARCH}`]: () => jsonResponse({ items: [found] }) });
    await user.type(await screen.findByLabelText('Cari di dokumen yang berlaku'), ' takar kopi {Enter}');
    const hit = await screen.findByRole('link', { name: /Takaran/ });
    expect(hit).toHaveAttribute('href', `/knowledge/${DOCUMENT_ID}`);
    expect(hit).toHaveTextContent('Tiga takar <b>kopi</b> untuk satu gelas.');
    expect(asked(api, SEARCH)).toEqual([{ q: 'takar kopi' }]);
    expect(window.location.search).toBe('?q=takar+kopi');
    expect(screen.queryByLabelText('Tampilkan')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Tutup pencarian' }));
    expect(await screen.findByLabelText('Tampilkan')).toBeVisible();
    expect(window.location.search).toBe('');
  });

  it('starts from the address, and says when nothing fits', async () => {
    open(readerMe, <KnowledgeHome />, { [`GET ${SEARCH}`]: () => jsonResponse({ items: [] }) }, 'q=resep');
    expect(await screen.findByText('Tidak ada dokumen berlaku yang memuat “resep”.')).toBeVisible();
    expect(screen.getByLabelText('Cari di dokumen yang berlaku')).toHaveValue('resep');
  });
});

describe('a document', () => {
  it('shows the version in force to who reads', async () => {
    openOne(readerMe, documentFixture({ current: textFixture({ source: 'Rapat 3 Desember' }) }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Cara membuat espresso' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Takaran' })).toBeVisible();
    expect(screen.getByText('Rapat 3 Desember')).toBeVisible();
    expect(screen.getByRole('region', { name: 'Yang berlaku sekarang' })).toHaveTextContent(/disetujui Owner Demo, 30 Nov 2026, 05[.:]00/);
    expect(screen.queryByTestId('knowledge-actions')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Tulis versi baru' })).not.toBeInTheDocument();
  });

  it('lets its writer change, send in and put away a draft, beside what is in force', async () => {
    const user = userEvent.setup();
    const waiting = documentFixture({ open: waitingFixture() });
    const api = openOne(writerMe, documentFixture({ open: draftFixture() }), { [`POST ${ONE}/draft/submit`]: () => jsonResponse(waiting) });
    const draft = await screen.findByRole('region', { name: 'Draf versi 2' });
    expect(within(draft).getByText('Empat takar kopi.')).toBeVisible();
    expect(within(screen.getByRole('region', { name: 'Yang berlaku sekarang' })).getByText('Tiga takar kopi untuk satu gelas.')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Ubah draf' })).toHaveAttribute('href', `/knowledge/${DOCUMENT_ID}/edit`);
    expect(actions()).toEqual(['Kirim untuk disetujui…', 'Buang draf…']);
    await user.click(screen.getByRole('button', { name: 'Kirim untuk disetujui…' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Kirim' }));
    expect(await screen.findByText(/Draf dikirim/)).toBeVisible();
    expect(sent(api, `${ONE}/draft/submit`)).toEqual([{ revision: 1 }]);
    expect(actions()).toEqual(['Tarik kembali…']);
    expect(screen.queryByRole('link', { name: 'Ubah draf' })).not.toBeInTheDocument();
  });

  it('lets somebody else approve it, and names what changes', async () => {
    const user = userEvent.setup();
    const now = documentFixture({ current: textFixture({ id: DRAFT_ID, number: 2, body: '# Takaran\nEmpat takar kopi.' }), versions: [versionFixture({ id: DRAFT_ID, number: 2 }), versionFixture({ standing: 'REPLACED' })] });
    const api = openOne(adminMe, documentFixture({ open: waitingFixture() }), { [`POST ${ONE}/draft/approve`]: () => jsonResponse(now) });
    await screen.findByRole('region', { name: 'Draf versi 2' });
    expect(actions()).toEqual(['Setujui…', 'Kembalikan…', 'Tarik kembali…']);
    await user.click(screen.getByRole('button', { name: 'Setujui…' }));
    expect(window.location.search).toContain('do=approve');
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('berlaku mulai 5 Jan 2027');
    expect(dialog).toHaveTextContent('menggantikan versi 1');
    expect(dialog).toHaveTextContent('AI');
    await user.click(within(dialog).getByRole('button', { name: 'Setujui' }));
    expect(await screen.findByText(/Versi 2 disetujui/)).toBeVisible();
    expect(sent(api, `${ONE}/draft/approve`)).toEqual([{ revision: 2 }]);
    expect(schemaErrors('KnowledgeStep', { revision: 2 })).toEqual([]);
  });

  it('does not offer the approval to its own writer, except the Owner', async () => {
    const own = waitingFixture({ written: { by: OWNER, at: '2026-12-30T03:00:00Z' }, submitted: { by: WRITER, at: '2026-12-30T04:00:00Z' } });
    openOne(ownerMe, documentFixture({ open: own }), {}, 'do=approve');
    expect(await screen.findByRole('dialog')).toHaveTextContent('Anda sendiri yang menulis atau mengirimnya, dan itu ikut tercatat.');
  });

  it('tells an administrator who wrote the draft that somebody else decides', async () => {
    const own = waitingFixture({ submitted: { by: { id: adminMe.user.id, display_name: 'Admin Demo' }, at: '2026-12-30T04:00:00Z' } });
    openOne(adminMe, documentFixture({ open: own }), {}, 'do=approve');
    await screen.findByRole('region', { name: 'Draf versi 2' });
    expect(actions()).toEqual(['Kembalikan…', 'Tarik kembali…']);
    expect(screen.getByText(/orang lain yang menyetujuinya/)).toBeVisible();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('leaves the documents for every unit to the Owner', async () => {
    openOne(adminMe, documentFixture({ business_unit_id: null, open: waitingFixture() }));
    await screen.findByRole('region', { name: 'Draf versi 2' });
    expect(actions()).toEqual(['Tarik kembali…']);
    expect(screen.getByText(/disetujui oleh Owner/)).toBeVisible();
  });

  it('returns a draft with a reason, which its writer reads', async () => {
    const user = userEvent.setup();
    const back = documentFixture({ open: draftFixture({ revision: 3, returned: { by: OWNER, at: '2026-12-31T04:00:00Z', reason: 'Takarannya belum pasti' } }) });
    const api = openOne(ownerMe, documentFixture({ open: waitingFixture() }), { [`POST ${ONE}/draft/return`]: () => jsonResponse(back) });
    await user.click(await screen.findByRole('button', { name: 'Kembalikan…' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'Kembalikan' })).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Alasan'), 'Takarannya belum pasti');
    await user.click(within(dialog).getByRole('button', { name: 'Kembalikan' }));
    expect(await screen.findByText(/Dikembalikan oleh Owner Demo/)).toHaveTextContent('Takarannya belum pasti');
    expect(sent(api, `${ONE}/draft/return`)).toEqual([{ revision: 2, reason: 'Takarannya belum pasti' }]);
  });

  it('is taken out of use with a reason, by who decides, when it has no draft', async () => {
    const user = userEvent.setup();
    const gone = documentFixture({ current: textFixture({ standing: 'RETIRED' }), retired: { by: OWNER, at: '2026-12-31T04:00:00Z', reason: 'Mesin lama dijual' } });
    const api = openOne(ownerMe, documentFixture(), { [`POST ${ONE}/retire`]: () => jsonResponse(gone) });
    await user.click(await screen.findByRole('button', { name: 'Berhenti dipakai…' }));
    await user.type(within(screen.getByRole('dialog')).getByLabelText('Alasan'), 'Mesin lama dijual');
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Berhenti dipakai' }));
    expect(await screen.findByText(/Tidak dipakai lagi sejak/)).toHaveTextContent('Mesin lama dijual');
    expect(sent(api, `${ONE}/retire`)).toEqual([{ reason: 'Mesin lama dijual' }]);
    expect(screen.queryByTestId('knowledge-actions')).not.toBeInTheDocument();
  });

  it('says that the draft has changed since, and reads it again', async () => {
    const user = userEvent.setup();
    let document = documentFixture({ open: waitingFixture() });
    openOne(ownerMe, document, { [`GET ${ONE}`]: () => jsonResponse(document), [`POST ${ONE}/draft/approve`]: () => refusal(409, 'VERSION_CONFLICT') });
    await user.click(await screen.findByRole('button', { name: 'Setujui…' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Setujui' }));
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('baru saja diubah');
    document = documentFixture({ open: waitingFixture({ revision: 5, body: 'Lima takar kopi.' }) });
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Muat yang terbaru' }));
    expect(await screen.findByText('Lima takar kopi.')).toBeVisible();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps every version, and opens an earlier one from the address', async () => {
    const versions = [versionFixture({ id: DRAFT_ID, number: 2 }), versionFixture({ standing: 'REPLACED' })];
    const api = openOne(readerMe, documentFixture({ current: textFixture({ id: DRAFT_ID, number: 2, body: 'Empat takar.' }), versions }), { [`GET ${ONE}/versions/${VERSION_ID}`]: () => jsonResponse(textFixture({ standing: 'REPLACED' })) }, `version=${VERSION_ID}`);
    expect(await screen.findByRole('region', { name: 'Versi 1' })).toHaveTextContent('Sudah diganti');
    expect(await screen.findByText('Tiga takar kopi untuk satu gelas.')).toBeVisible();
    expect(screen.queryByText('Empat takar.')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Lihat yang berlaku sekarang' })).toHaveAttribute('href', `/knowledge/${DOCUMENT_ID}`);
    const history = within(screen.getByRole('region', { name: 'Riwayat versi' }));
    expect(history.getByRole('link', { name: 'Versi 2' })).toHaveAttribute('href', `/knowledge/${DOCUMENT_ID}?version=${DRAFT_ID}`);
    expect(asked(api, `${ONE}/versions/${VERSION_ID}`)).toHaveLength(1);
  });

  it('shows the version in force as usual when a run names it', async () => {
    const api = openOne(readerMe, documentFixture(), {}, `version=${VERSION_ID}`);
    expect(await screen.findByRole('region', { name: 'Yang berlaku sekarang' })).toBeVisible();
    expect(asked(api, `${ONE}/versions/${VERSION_ID}`)).toEqual([]);
  });

  it('is not found for who may not see it', async () => {
    openOne(readerMe, documentFixture(), { [`GET ${ONE}`]: () => refusal(404, 'NOT_FOUND') });
    expect(await screen.findByRole('alert')).toHaveTextContent('Dokumen ini tidak ditemukan.');
  });
});

describe('writing', () => {
  it('writes a new document for a unit and leads to it', async () => {
    const user = userEvent.setup();
    const api = open(writerMe, <NewDocument />, { [`POST ${ALL}`]: () => jsonResponse(documentFixture({ current: null, open: draftFixture({ number: 1 }) }), { status: 201 }) });
    const form = within(await screen.findByRole('region', { name: 'Isi dokumen' }));
    expect(form.getByRole('button', { name: 'Simpan draf' })).toBeDisabled();
    expect(within(form.getByLabelText('Berlaku untuk')).queryAllByRole('option').map((option) => option.textContent)).toEqual([BU.kopi.name]);
    await user.type(form.getByLabelText('Judul'), 'Cara membuat espresso');
    await user.selectOptions(form.getByLabelText('Jenis'), 'Merek dan gaya');
    await user.click(form.getByLabelText('Isi'));
    await user.paste('# Takaran\nTiga takar.');
    expect(form.getByLabelText('Berlaku mulai')).toHaveValue('2026-12-31');
    expect(form.getByText('21 dari 20.000 huruf')).toBeVisible();
    await user.click(form.getByText('Lihat hasilnya'));
    expect(form.getByRole('heading', { name: 'Takaran' })).toBeVisible();
    await user.click(form.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith(`/knowledge/${DOCUMENT_ID}?saved=1`));
    const [body] = sent(api, ALL);
    expect(body).toEqual({ business_unit_id: BU.kopi.id, kind: 'MEREK', title: 'Cara membuat espresso', body: '# Takaran\nTiga takar.', source: null, effective_from: '2026-12-31' });
    expect(schemaErrors('KnowledgeCreate', body)).toEqual([]);
  });

  it('writes for every unit only for the roles over the whole company', async () => {
    const user = userEvent.setup();
    const api = open(adminMe, <NewDocument />, { [`POST ${ALL}`]: () => refusal(400, 'VALIDATION_FAILED', [{ field: 'body', code: 'no_text' }]) }, 'unit=company');
    const place = await screen.findByLabelText('Berlaku untuk');
    expect(within(place).getByRole('option', { name: 'Semua unit' })).toBeInTheDocument();
    expect(place).toHaveValue('company');
    await user.type(screen.getByLabelText('Judul'), 'Logo');
    await user.type(screen.getByLabelText('Isi'), '# Logo');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    expect(await screen.findByText(/di bawah judul bagian harus ada tulisan/)).toBeVisible();
    expect(screen.getByLabelText('Isi')).toHaveFocus();
    expect(sent(api, ALL)[0]).toMatchObject({ business_unit_id: null });
  });

  it('is closed to who only reads', async () => {
    open(readerMe, <NewDocument />);
    expect(await screen.findByText(/ditulis oleh/)).toBeVisible();
    expect(screen.queryByLabelText('Judul')).not.toBeInTheDocument();
  });

  it('starts a new version from the one in force', async () => {
    const user = userEvent.setup();
    const api = editOne(writerMe, documentFixture(), { [`PUT ${ONE}/draft`]: () => jsonResponse(documentFixture({ open: draftFixture() })) });
    const text = await screen.findByLabelText('Isi');
    expect(text).toHaveValue(BODY);
    expect(screen.getByRole('heading', { level: 1, name: 'Versi baru' })).toBeVisible();
    expect(screen.getByLabelText('Berlaku mulai')).toHaveValue('2026-12-31');
    expect(screen.queryByLabelText('Jenis')).not.toBeInTheDocument();
    await user.type(text, ' Selesai.');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith(`/knowledge/${DOCUMENT_ID}?saved=1`));
    const [body] = sent(api, `${ONE}/draft`, 'PUT');
    expect(body).toEqual({ revision: null, title: 'Cara membuat espresso', body: `${BODY} Selesai.`, source: null, effective_from: '2026-12-31' });
    expect(schemaErrors('KnowledgeSave', body)).toEqual([]);
  });

  it('keeps what was typed when somebody else saved first', async () => {
    const user = userEvent.setup();
    let document = documentFixture({ open: draftFixture() });
    let refused = true;
    const api = editOne(writerMe, document, {
      [`GET ${ONE}`]: () => jsonResponse(document),
      [`PUT ${ONE}/draft`]: () => (refused ? refusal(409, 'VERSION_CONFLICT') : jsonResponse(document)),
    });
    const text = await screen.findByLabelText('Isi');
    expect(text).toHaveValue('# Takaran\nEmpat takar kopi.');
    await user.type(text, ' Dari saya.');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('baru saja diubah orang lain');
    document = documentFixture({ open: draftFixture({ revision: 4, body: 'Dari orang lain.', written: { by: OWNER, at: '2026-12-31T04:00:00Z' } }) });
    refused = false;
    await user.click(screen.getByRole('button', { name: 'Muat yang terbaru' }));
    expect(await screen.findByText('Dari orang lain.')).toBeVisible();
    expect(screen.getByLabelText('Isi')).toHaveValue('# Takaran\nEmpat takar kopi. Dari saya.');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(sent(api, `${ONE}/draft`, 'PUT').map((body) => body.revision)).toEqual([1, 4]));
  });

  it('does not change what waits for a decision', async () => {
    editOne(writerMe, documentFixture({ open: waitingFixture() }));
    expect(await screen.findByText(/sedang menunggu persetujuan/)).toBeVisible();
    expect(screen.queryByLabelText('Isi')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Kembali ke dokumen' })).toHaveAttribute('href', `/knowledge/${DOCUMENT_ID}`);
  });
});
