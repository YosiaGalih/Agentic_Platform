import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { SearchBox } from '@/components/search/SearchBox';
import { SearchPage } from '@/components/search/SearchPage';
import { FOUND_KINDS } from '@/lib/searchFormat';
import type { FoundKind, SearchAnswer } from '@/lib/types';

import { BU, jsonResponse, makeMe, stubApi, unit } from './fixtures';
import { schemaEnum, schemaErrors } from './openapiSchema';

const nav = vi.hoisted(() => ({ push: vi.fn(), search: '', path: '/search' }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: nav.push }), usePathname: () => nav.path, useSearchParams: () => new URLSearchParams(nav.search) }));
const session = vi.hoisted(() => ({ me: null as unknown }));
vi.mock('@/lib/session', () => ({ useMe: () => session.me }));

const SEARCH = '/api/v1/search';
const ID = 'a0000000-0000-4000-8000-000000000001';
const PROJECT = 'a0000000-0000-4000-8000-000000000002';
const row = (title: string, more: Partial<SearchAnswer['groups'][number]['items'][number]> = {}) => ({ id: ID, opens: ID, business_unit_id: BU.kopi.id, title, number: null, also: null, day: null, archived: false, ...more });
const answer = (searched: FoundKind[], groups: SearchAnswer['groups'] = []): SearchAnswer => ({ searched, groups });

function show(search: string, body: unknown, status = 200) {
  nav.search = search;
  const api = stubApi({ [`GET ${SEARCH}`]: () => jsonResponse(body, { status }) });
  render(<SearchPage />);
  return api;
}

beforeEach(() => {
  nav.push.mockReset();
  nav.path = '/search';
  session.me = makeMe({ business_units: [unit(BU.kopi, ['tasks.read']), unit(BU.client, ['tasks.read'])] });
  window.history.replaceState(null, '', '/search');
});
afterEach(() => vi.unstubAllGlobals());

it('takes the question of the top bar to its own page', async () => {
  nav.path = '/tasks';
  render(<SearchBox />);
  const box = within(screen.getByRole('search', { name: 'Cari di seluruh kantor' }));
  await userEvent.type(box.getByLabelText('Cari di seluruh kantor'), 'x{Enter}');
  expect(nav.push).not.toHaveBeenCalled(); // one letter finds everything and says nothing
  expect(box.getByText('Tulis sedikitnya dua huruf.')).toBeInTheDocument();
  await userEvent.type(box.getByLabelText('Cari di seluruh kantor'), '{Backspace}  teh & melati 50%{Enter}');
  expect(nav.push).toHaveBeenCalledWith('/search?q=teh+%26+melati+50%25');
  expect(box.queryByText('Tulis sedikitnya dua huruf.')).toBeNull();
});

it('leaves the top bar to the page itself while searching', () => {
  render(<SearchBox />);
  expect(screen.queryByRole('search')).toBeNull();
});

it('shows what was found per kind, and each opens its own page', async () => {
  const body = answer(
    ['TASK', 'KOPI_ORDER', 'CLIENT_INVOICE', 'DOCUMENT'],
    [
      { kind: 'TASK', items: [row('Foto teh <b>melati</b>')], more: true },
      { kind: 'KOPI_ORDER', items: [row('Melati Putri', { number: 'KBT-20261231-0001', day: '2026-12-31', archived: true }), row('', { id: PROJECT, opens: PROJECT })], more: false },
      { kind: 'CLIENT_INVOICE', items: [row('Profil usaha', { opens: PROJECT, number: 'INV/2026/0001', also: 'Toko Melati', day: '2026-12-30', business_unit_id: BU.client.id, archived: true })], more: false },
      { kind: 'DOCUMENT', items: [row('Menyeduh teh', { business_unit_id: null })], more: false },
    ],
  );
  expect(schemaErrors('SearchOut', body)).toEqual([]);
  expect(schemaEnum('FoundKind')).toEqual(FOUND_KINDS);
  const api = show('q=melati', body);
  const tasks = within(await screen.findByRole('region', { name: 'Task' }));
  expect(tasks.getByRole('link', { name: /Foto teh <b>melati<\/b>/ })).toHaveAttribute('href', `/tasks/${ID}`);
  expect(tasks.getByText('Masih ada yang lain. Tulis lebih lengkap agar muncul.')).toBeInTheDocument();
  const orders = within(screen.getByRole('region', { name: 'Pesanan' }));
  const [named, nameless] = orders.getAllByRole('link');
  expect(named).toHaveAttribute('href', `/kopi/orders/${ID}`);
  expect(named).toHaveTextContent('KBT-20261231-0001 · Melati Putri');
  expect(named).toHaveTextContent('31 Des 2026');
  expect(named).toHaveTextContent('Dibatalkan'); // an order is called off, never put away
  expect(nameless).not.toHaveTextContent('Dibatalkan');
  expect(nameless).toHaveTextContent('Belum bernomor · tanpa nama pelanggan');
  expect(orders.queryByText(/Masih ada yang lain/)).toBeNull();
  const invoice = within(screen.getByRole('region', { name: 'Invoice' })).getByRole('link');
  expect(invoice).toHaveAttribute('href', `/clients/projects/${PROJECT}`);
  expect(invoice).toHaveTextContent('Dibatalkan');
  expect(invoice).toHaveTextContent('Toko Melati'); // why it is here: neither its name nor its number says so
  const document = within(screen.getByRole('region', { name: 'Dokumen' })).getByRole('link');
  expect(document).toHaveAttribute('href', `/knowledge/${ID}`);
  expect(document).toHaveTextContent('Semua unit');
  expect(api.calls.map((call) => call.url.searchParams.get('q'))).toEqual(['melati']);
  expect(screen.getByRole('status')).toHaveTextContent('5 hasil atau lebih'); // for who cannot see the page change
});

it('says where it looked when nothing was found', async () => {
  show('q=zzz', answer(['TASK', 'KOPI_ORDER', 'KOPI_CUSTOMER']));
  expect(await screen.findByText('Tidak ada yang cocok dengan “zzz”.')).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('Tidak ada yang cocok');
  expect(screen.getByText('Dicari di: task, pesanan, pelanggan. Yang dibandingkan: nama, judul, nomor, tag aset, dan isi dokumen. Nomor telepon, catatan, dan jumlah uang tidak ikut dicari.')).toBeInTheDocument();
});

it('asks again from the page, and keeps the question in the address', async () => {
  const api = show('', answer(['TASK']));
  expect(api.calls).toEqual([]);
  const box = within(screen.getByRole('search', { name: 'Cari di seluruh kantor' }));
  await userEvent.type(box.getByLabelText('Nama, judul, nomor, atau isi dokumen'), 'teh melati{Enter}');
  expect(await screen.findByText('Tidak ada yang cocok dengan “teh melati”.')).toBeInTheDocument();
  expect(window.location.search).toBe('?q=teh+melati');
});

it('says so when the question was refused or the answer does not come', async () => {
  show('q=teh', { code: 'INTERNAL', message: 'x' }, 500);
  expect(await screen.findByRole('alert')).toBeInTheDocument();
});

it('tells somebody without a module that there is nothing to search', async () => {
  show('q=teh', answer([]));
  expect(await screen.findByText('Belum ada bagian kantor yang boleh Anda baca. Minta role kepada Owner atau Administrator.')).toBeInTheDocument();
});
