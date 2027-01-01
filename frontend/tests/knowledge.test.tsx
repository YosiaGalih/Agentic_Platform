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
import { ADMIN, adminMe, BODY, COMING_ID, comingFixture, DOCUMENT_ID, documentFixture, DRAFT_ID, draftFixture, OWNER, ownerMe, readerMe, rowFixture, textFixture, VERSION_ID, versionFixture, waitingFixture, withComing, WRITER, writerMe } from './knowledgeFixtures';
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
  window.sessionStorage.clear();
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
    expect(row).toHaveTextContent('tanggal berlaku 1 Des 2026'); // it may have been approved later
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

  it('tells who decides how many drafts wait, and shows them', async () => {
    const user = userEvent.setup();
    const waiting = [rowFixture({ standing: 'WAITING' }), rowFixture({ id: DRAFT_ID, business_unit_id: null, standing: 'WAITING' })];
    const api = open(adminMe, <KnowledgeHome />, { [`GET ${ALL}`]: ({ url }) => list(url.searchParams.get('state') === 'WAITING' ? waiting : [rowFixture()]) }, `unit=${BU.kopi.id}`);
    expect(await screen.findByText(/1 draf menunggu persetujuan/)).toBeVisible(); // the other one is for the Owner
    await user.click(screen.getByRole('button', { name: 'Lihat drafnya' }));
    expect(await screen.findByRole('region', { name: 'Menunggu persetujuan' })).toBeVisible();
    await waitFor(() => expect(asked(api, ALL).at(-1)).toEqual({ state: 'WAITING' }));
    expect(screen.queryByText(/draf menunggu persetujuan\./)).not.toBeInTheDocument();
  });

  it('does not count waiting drafts for who cannot approve', async () => {
    const api = open(writerMe, <KnowledgeHome />);
    await screen.findByRole('link', { name: /Cara membuat espresso/ });
    expect(asked(api, ALL)).toEqual([{ state: 'IN_FORCE' }]);
  });

  it('keeps the unit for a new document, and says where the documents for every unit are', async () => {
    const user = userEvent.setup();
    open(adminMe, <KnowledgeHome />);
    await screen.findByRole('link', { name: /Cara membuat espresso/ });
    expect(screen.queryByText(/juga berlaku di unit ini/)).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Unit'), BU.kopi.name);
    expect(screen.getByRole('link', { name: 'Tulis dokumen' })).toHaveAttribute('href', `/knowledge/new?unit=${BU.kopi.id}`);
    expect(screen.getByText(/Dokumen “Semua unit” juga berlaku di unit ini/)).toBeVisible();
  });

  it('finds what was put away before it ever counted, for who writes', async () => {
    const user = userEvent.setup();
    const api = open(writerMe, <KnowledgeHome />);
    await screen.findByRole('link', { name: /Cara membuat espresso/ });
    await user.selectOptions(screen.getByLabelText('Tampilkan'), 'Dibuang sebelum berlaku');
    await waitFor(() => expect(asked(api, ALL).at(-1)).toEqual({ state: 'DISCARDED' }));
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
    expect(sent(api, `${ONE}/draft/submit`)).toEqual([{ revision: 4 }]);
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
    expect(window.location.search).toContain('do=approve.2.5'); // the version and the revision that were read
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('berlaku mulai 5 Jan 2027');
    expect(dialog).toHaveTextContent('menggantikan versi 1');
    expect(dialog).toHaveTextContent('AI');
    await user.click(within(dialog).getByRole('button', { name: 'Setujui' }));
    expect(await screen.findByText(/Versi 2 disetujui/)).toBeVisible();
    expect(sent(api, `${ONE}/draft/approve`)).toEqual([{ revision: 5 }]);
    expect(schemaErrors('KnowledgeStep', { revision: 5 })).toEqual([]);
  });

  it('does not offer the approval to its own writer, except the Owner', async () => {
    const own = waitingFixture({ writers: [OWNER, WRITER] }); // the first writer, though not the last
    openOne(ownerMe, documentFixture({ open: own }), {}, 'do=approve.2.5');
    expect(await screen.findByRole('dialog')).toHaveTextContent('Anda sendiri yang menulis atau mengirimnya, dan itu ikut tercatat.');
  });

  it('tells an administrator who wrote the draft that somebody else decides', async () => {
    const own = waitingFixture({ writers: [ADMIN, WRITER] });
    openOne(adminMe, documentFixture({ open: own }), {}, 'do=approve.2.5');
    await screen.findByRole('region', { name: 'Draf versi 2' });
    expect(actions()).toEqual(['Kembalikan…', 'Tarik kembali…']);
    expect(screen.getByText(/orang lain yang menyetujuinya/)).toBeVisible();
    expect(screen.getByRole('region', { name: 'Draf versi 2' })).toHaveTextContent('Yang menulis: Admin Demo, Kopi Marketing Demo');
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
    const back = documentFixture({ open: draftFixture({ revision: 6, returned: { by: OWNER, at: '2026-12-31T04:00:00Z', reason: 'Takarannya belum pasti' } }) });
    const api = openOne(ownerMe, documentFixture({ open: waitingFixture() }), { [`POST ${ONE}/draft/return`]: () => jsonResponse(back) });
    await user.click(await screen.findByRole('button', { name: 'Kembalikan…' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'Kembalikan' })).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Alasan'), 'Takarannya belum pasti');
    await user.click(within(dialog).getByRole('button', { name: 'Kembalikan' }));
    expect(await screen.findByText(/Dikembalikan oleh Owner Demo/)).toHaveTextContent('Takarannya belum pasti');
    expect(sent(api, `${ONE}/draft/return`)).toEqual([{ revision: 5, reason: 'Takarannya belum pasti' }]);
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
    document = documentFixture({ open: waitingFixture({ revision: 8, body: 'Lima takar kopi.' }) });
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Muat yang terbaru' }));
    expect(await screen.findByText('Lima takar kopi.')).toBeVisible();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('does not go on with an approval after the draft was changed during the new sign-in', async () => {
    openOne(ownerMe, documentFixture({ open: waitingFixture({ revision: 8 }) }), {}, 'do=approve.2.5');
    expect(await screen.findByText(/berubah sejak Anda membacanya/)).toBeVisible();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(actions()).toContain('Setujui…');
  });

  it.each(['do=approve', 'do=approve.2', 'do=bayar.2.2'])('opens no dialog for %s', async (address) => {
    openOne(ownerMe, documentFixture({ open: waitingFixture() }), {}, address);
    await screen.findByRole('region', { name: 'Draf versi 2' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText(/berubah sejak Anda membacanya/)).not.toBeInTheDocument();
  });

  it('keeps a typed reason over the new sign-in, and forgets it with the dialog', async () => {
    const user = userEvent.setup();
    const document = documentFixture({ open: waitingFixture() });
    window.sessionStorage.setItem(`kbt.knowledge.return.${DOCUMENT_ID}`, 'Takarannya belum pasti');
    openOne(ownerMe, document, {}, 'do=return.2.5');
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText('Alasan')).toHaveValue('Takarannya belum pasti');
    await user.type(within(dialog).getByLabelText('Alasan'), ' juga');
    expect(window.sessionStorage.getItem(`kbt.knowledge.return.${DOCUMENT_ID}`)).toBe('Takarannya belum pasti juga');
    await user.click(within(dialog).getByRole('button', { name: 'Batal' }));
    expect(window.sessionStorage.getItem(`kbt.knowledge.return.${DOCUMENT_ID}`)).toBeNull();
  });

  it('says what comes after the version in force', async () => {
    openOne(readerMe, withComing());
    const now = await screen.findByRole('region', { name: 'Yang berlaku sekarang' });
    expect(now).toHaveTextContent('Diganti versi 2 mulai 5 Jan 2027.');
    expect(within(now).getByRole('link', { name: 'Baca versi 2' })).toHaveAttribute('href', `/knowledge/${DOCUMENT_ID}?version=${COMING_ID}`);
  });

  it('names the approved version an approval would cancel', async () => {
    openOne(ownerMe, withComing(waitingFixture({ number: 3, revision: 8, effective_from: '2026-12-31' })), {}, 'do=approve.3.8');
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Versi 3 langsung berlaku dan menggantikan versi 1.');
    expect(dialog).toHaveTextContent('Versi 2, yang sudah disetujui untuk 5 Jan 2027, tidak akan pernah berlaku.');
  });

  it('names the version that is really replaced when the draft counts later still', async () => {
    openOne(ownerMe, withComing(waitingFixture({ number: 3, revision: 8, effective_from: '2027-01-06' })), {}, 'do=approve.3.8');
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Versi 3 berlaku mulai 6 Jan 2027 dan menggantikan versi 2.');
    expect(dialog).not.toHaveTextContent('tidak akan pernah berlaku');
  });

  it('says why a document with a draft cannot be taken out of use yet', async () => {
    openOne(ownerMe, documentFixture({ open: draftFixture() }));
    expect(await screen.findByText(/Untuk berhenti memakai dokumen ini, buang dulu drafnya/)).toBeVisible();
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

  it('sends the same key again after a broken connection, and a new one for another text', async () => {
    const user = userEvent.setup();
    let broken = 2;
    const api = open(writerMe, <NewDocument />, {
      [`POST ${ALL}`]: () => {
        if (broken > 0) {
          broken -= 1;
          return refusal(503, 'UNAVAILABLE');
        }
        return jsonResponse(documentFixture({ current: null, open: draftFixture({ number: 1 }) }), { status: 201 });
      },
    });
    const form = within(await screen.findByRole('region', { name: 'Isi dokumen' }));
    await user.type(form.getByLabelText('Judul'), 'Cara membuat espresso');
    await user.type(form.getByLabelText('Isi'), 'Tiga takar.');
    await user.click(form.getByRole('button', { name: 'Simpan draf' }));
    await form.findByRole('alert');
    await user.click(form.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(sent(api, ALL)).toHaveLength(2));
    await user.type(form.getByLabelText('Isi'), ' Lalu seduh.');
    await user.click(await form.findByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(nav.push).toHaveBeenCalled());
    const keys = api.calls.filter((call) => call.method === 'POST').map((call) => new Headers(call.init?.headers).get('Idempotency-Key'));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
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

  it('asks for the unit when there is more than one, and says that it stays', async () => {
    const user = userEvent.setup();
    open(adminMe, <NewDocument />);
    const place = await screen.findByLabelText('Berlaku untuk');
    expect(place).toHaveValue('');
    await user.type(screen.getByLabelText('Judul'), 'Logo');
    await user.type(screen.getByLabelText('Isi'), 'Logo di kiri.');
    expect(screen.getByRole('button', { name: 'Simpan draf' })).toBeDisabled();
    expect(screen.getByText(/tidak bisa diganti setelah disimpan/)).toBeVisible();
    await user.selectOptions(place, BU.kopi.name);
    expect(screen.getByRole('button', { name: 'Simpan draf' })).toBeEnabled();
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
    expect(body).toEqual({ revision: 3, title: 'Cara membuat espresso', body: `${BODY} Selesai.`, source: null, effective_from: '2026-12-31' });
    expect(schemaErrors('KnowledgeSave', body)).toEqual([]);
  });

  const COMING = `GET ${ONE}/versions/${COMING_ID}`;
  const dropped = /Versi 2 sudah disetujui untuk 5 Jan 2027/;

  it('starts from the approved version that is still to come, and says what an earlier day does to it', async () => {
    const user = userEvent.setup();
    const api = editOne(writerMe, withComing(), { [COMING]: () => jsonResponse(comingFixture()), [`PUT ${ONE}/draft`]: () => jsonResponse(withComing(draftFixture({ number: 3 }))) });
    const text = await screen.findByLabelText('Isi');
    expect(text).toHaveValue('# Takaran\nLima takar kopi.');
    expect(screen.getByLabelText('Berlaku mulai')).toHaveValue('2027-01-05');
    expect(screen.getByText(dropped)).toHaveTextContent('tidak pernah berlaku');
    await user.clear(screen.getByLabelText('Berlaku mulai'));
    await user.type(screen.getByLabelText('Berlaku mulai'), '2027-01-06');
    expect(screen.queryByText(dropped)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(sent(api, `${ONE}/draft`, 'PUT')).toHaveLength(1));
    expect(sent(api, `${ONE}/draft`, 'PUT')[0]).toMatchObject({ revision: 6, body: '# Takaran\nLima takar kopi.', effective_from: '2027-01-06' });
  });

  it('can start from the version in force instead, until something was typed', async () => {
    const user = userEvent.setup();
    editOne(writerMe, withComing(), { [COMING]: () => jsonResponse(comingFixture()) });
    await user.selectOptions(await screen.findByLabelText('Mulai dari'), 'Versi 1, yang berlaku sekarang');
    expect(await screen.findByLabelText('Isi')).toHaveValue(BODY);
    expect(screen.getByLabelText('Berlaku mulai')).toHaveValue('2026-12-31');
    expect(screen.getByText(dropped)).toBeVisible();
    await user.type(screen.getByLabelText('Isi'), ' Lagi.');
    expect(screen.getByLabelText('Mulai dari')).toBeDisabled();
  });

  it('keeps the day of a document that does not count yet', async () => {
    const only = textFixture({ number: 1, standing: 'UPCOMING', effective_from: '2027-01-05' });
    editOne(writerMe, documentFixture({ current: only }));
    expect(await screen.findByLabelText('Berlaku mulai')).toHaveValue('2027-01-05');
    expect(screen.queryByLabelText('Mulai dari')).not.toBeInTheDocument();
  });

  it.each([
    ['INVALID_KNOWLEDGE_TRANSITION', /baru saja dikirim untuk disetujui/, 1],
    ['DOCUMENT_RETIRED', /baru saja berhenti dipakai/, 0],
  ])('never tells who typed to load the page again after %s', async (code, said, buttons) => {
    const user = userEvent.setup();
    editOne(writerMe, documentFixture({ open: draftFixture() }), { [`PUT ${ONE}/draft`]: () => refusal(409, code) });
    await user.type(await screen.findByLabelText('Isi'), ' Dari saya.');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(said);
    expect(alert).toHaveTextContent('Tulisan Anda masih ada di atas');
    expect(alert).not.toHaveTextContent('Muat ulang');
    expect(screen.queryAllByRole('button', { name: 'Muat yang terbaru' })).toHaveLength(buttons);
    expect(screen.getByLabelText('Isi')).toHaveValue('# Takaran\nEmpat takar kopi. Dari saya.');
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
    document = documentFixture({ open: draftFixture({ revision: 7, body: 'Dari orang lain.', written: { by: OWNER, at: '2026-12-31T04:00:00Z' } }) });
    refused = false;
    await user.click(screen.getByRole('button', { name: 'Muat yang terbaru' }));
    expect(await screen.findByText('Dari orang lain.')).toBeVisible();
    expect(screen.getByLabelText('Isi')).toHaveValue('# Takaran\nEmpat takar kopi. Dari saya.');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(sent(api, `${ONE}/draft`, 'PUT').map((body) => body.revision)).toEqual([4, 7]));
  });

  it('counts on from a draft that somebody put away', async () => {
    const user = userEvent.setup();
    let document = documentFixture({ open: draftFixture() });
    const api = editOne(writerMe, document, { [`GET ${ONE}`]: () => jsonResponse(document), [`PUT ${ONE}/draft`]: () => refusal(409, 'VERSION_CONFLICT') });
    await user.type(await screen.findByLabelText('Isi'), ' Dari saya.');
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    document = documentFixture({ versions: [versionFixture({ id: DRAFT_ID, number: 2, standing: 'DISCARDED', revision: 5 }), versionFixture()] });
    await user.click(await screen.findByRole('button', { name: 'Muat yang terbaru' }));
    await screen.findByText(/Tulisan Anda tetap ada di atas/);
    await user.click(screen.getByRole('button', { name: 'Simpan draf' }));
    await waitFor(() => expect(sent(api, `${ONE}/draft`, 'PUT').map((body) => body.revision)).toEqual([4, 5]));
  });

  it('does not change what waits for a decision', async () => {
    editOne(writerMe, documentFixture({ open: waitingFixture() }));
    expect(await screen.findByText(/sedang menunggu persetujuan/)).toBeVisible();
    expect(screen.queryByLabelText('Isi')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Kembali ke dokumen' })).toHaveAttribute('href', `/knowledge/${DOCUMENT_ID}`);
  });
});
