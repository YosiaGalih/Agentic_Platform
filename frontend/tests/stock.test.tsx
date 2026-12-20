import { readFileSync } from 'node:fs';
import { resolve as resolvePath } from 'node:path';

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { StockPlatforms } from '@/components/settings/StockPlatforms';
import { IdeaBoard } from '@/components/stock/IdeaBoard';
import { MakeStockItem } from '@/components/stock/MakeStockItem';
import { StockItemView } from '@/components/stock/StockItemView';
import { setCsrfToken } from '@/lib/api';
import {
  canApproveRoyalties,
  canApproveStock,
  canEditStock,
  canImportRoyalties,
  canManagePlatforms,
  canReadRoyalties,
  canReadStock,
} from '@/lib/permissions';
import { SessionProvider } from '@/lib/session';
import { CHECK_LABELS, checkMessage } from '@/lib/stockFormat';
import type { Me, StockIdea } from '@/lib/types';

import { assetFixture, BU, jsonResponse, makeMe, MEDIA_VIEWER_PERMISSIONS, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { schemaErrors } from './openapiSchema';
import {
  AGENT_VERSION_ID,
  ASSET_VERSION_ID,
  checklistFixture,
  IDEA_ID,
  ideaFixture,
  ITEM_ID,
  itemFixture,
  metadataFixture,
  platformFixture,
  RUN_ID,
  STOCK_ASSET_ID,
  STOCK_OPERATOR_PERMISSIONS,
  STOCK_VIEWER_PERMISSIONS,
  TASK_ID,
  taskFixture,
} from './stockFixtures';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/stock',
}));

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);
const SCRIPT = '<script>alert(1)</script>';

const operator = makeMe({ global_permissions: [], business_units: [unit(BU.stock, STOCK_OPERATOR_PERMISSIONS)] });
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.stock, STOCK_VIEWER_PERMISSIONS)] });
const owner = makeMe({
  global_permissions: [],
  business_units: [unit(BU.stock, [...STOCK_OPERATOR_PERMISSIONS, 'stock.approve', 'stock.platforms.manage'])],
});

type Routes = Parameters<typeof stubApi>[0];

function renderWith(me: Me, view: ReactNode, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string): unknown {
  const call = api.calls.find((entry) => entry.method === method && entry.url.pathname === path);
  if (!call) {
    throw new Error(`no ${method} ${path}`);
  }
  return JSON.parse(String(call.init?.body));
}

afterEach(() => {
  setCsrfToken(null);
  push.mockReset();
});

describe('stock permissions', () => {
  it('reads each stock permission in STOCK_VIDEO units only', () => {
    expect(canReadStock(operator)).toBe(true);
    expect(canEditStock(operator, BU.stock.id)).toBe(true);
    expect(canApproveStock(operator)).toBe(false);
    expect(canManagePlatforms(operator)).toBe(false);
    expect(canReadRoyalties(operator)).toBe(true);
    expect(canImportRoyalties(operator)).toBe(true);
    expect(canApproveRoyalties(operator)).toBe(false);
    expect(canManagePlatforms(owner, BU.stock.id)).toBe(true);
    // A stock role granted in another unit opens nothing: stock data lives only in STOCK_VIDEO units.
    const elsewhere = makeMe({ global_permissions: [], business_units: [unit(BU.client, STOCK_OPERATOR_PERMISSIONS)] });
    expect(canReadStock(elsewhere)).toBe(false);
    expect(canEditStock(elsewhere, BU.client.id)).toBe(false);
    expect(canEditStock(operator, BU.client.id)).toBe(false);
    expect(canReadStock(null)).toBe(false);
  });
});

describe('checklist texts', () => {
  it('has one Indonesian text for every message id of the backend checklist', () => {
    const source = readFileSync(resolvePath(process.cwd(), '../backend/app/domains/stock/checklist.py'), 'utf8');
    const block = source.slice(source.indexOf('MESSAGES: Mapping'), source.indexOf('\n}\n', source.indexOf('MESSAGES: Mapping')));
    const ids = [...block.matchAll(/^\s+"([A-Z0-9_]+\.[a-z_]+)":/gm)].map((match) => match[1]);
    expect(ids.length).toBeGreaterThan(40);
    expect(new Set(Object.keys(CHECK_LABELS))).toEqual(new Set(['METADATA_MISSING', ...ids]));
  });

  it('fills parameters as text and reveals hidden characters a file put in them', () => {
    expect(checkMessage({ message_id: 'RESOLUTION.ok', message: 'ignored', params: { width: 1920, height: 1080 } })).toBe(
      'Resolusi 1920x1080 diterima.',
    );
    const codec = checkMessage({ message_id: 'CODEC.unsupported', message: 'ignored', params: { codec: `vp9${RLO}gpj` } });
    expect(codec).toContain('U+202E');
    expect(codec).not.toContain(RLO);
    // An id the page does not know shows the server's sentence, also as revealed text.
    expect(checkMessage({ message_id: 'NEW.rule', message: `baru${RLO}`, params: {} })).toContain('U+202E');
  });
});

describe('idea board', () => {
  it('labels an agent idea exactly and renders untrusted text as text', async () => {
    renderWith(operator, <IdeaBoard />, {
      'GET /api/v1/stock/ideas': () =>
        jsonResponse({
          items: [
            ideaFixture({
              status: 'PROPOSED',
              source: 'AGENT',
              created_by: null,
              created_by_run_id: RUN_ID,
              title: SCRIPT,
              concept: `Konsep${RLO}gnp.exe`,
              rationale: 'Tren pencarian kopi.',
            }),
          ],
          next_cursor: null,
        }),
    });

    const card = await screen.findByTestId('idea-card');
    expect(within(card).getByTestId('agent-idea-label')).toHaveTextContent(
      /^Usulan agent dari pengetahuan umum model — bukan data pasar\.$/,
    );
    expect(within(card).getByTestId('idea-title')).toHaveTextContent(SCRIPT);
    expect(document.querySelector('script')).toBeNull();
    const concept = within(card).getByTestId('idea-concept');
    expect(concept.textContent).toContain('U+202E');
    expect(concept.textContent).not.toContain(RLO);
  });

  it('accepts a proposed idea with its version', async () => {
    const proposed = ideaFixture({ status: 'PROPOSED', source: 'AGENT', created_by: null, created_by_run_id: RUN_ID });
    const api = renderWith(operator, <IdeaBoard />, {
      'GET /api/v1/stock/ideas': () => jsonResponse({ items: [proposed], next_cursor: null }),
      [`POST /api/v1/stock/ideas/${IDEA_ID}/accept`]: () => jsonResponse({ ...proposed, status: 'ACCEPTED', version: 2 }),
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Terima' }));

    await waitFor(() => expect(screen.getByTestId('idea-status')).toHaveTextContent('Diterima'));
    const body = bodyOf(api, 'POST', `/api/v1/stock/ideas/${IDEA_ID}/accept`);
    expect(body).toEqual({ expected_version: 1 });
    expect(schemaErrors('StockIdeaMove', body)).toEqual([]);
  });

  it('creates an idea with a body the API declares', async () => {
    const api = renderWith(operator, <IdeaBoard />, {
      'GET /api/v1/stock/ideas': () => jsonResponse({ items: [], next_cursor: null }),
      'POST /api/v1/stock/ideas': () => jsonResponse(ideaFixture(), { status: 201 }),
    });

    await userEvent.type(await screen.findByLabelText('Judul ide'), 'Uap kopi pagi');
    await userEvent.type(screen.getByLabelText('Konsep'), 'Close-up uap kopi.');
    await userEvent.type(screen.getByLabelText(/Kata kunci awal/), 'kopi, uap');
    await userEvent.click(screen.getByLabelText('Adobe Stock'));
    await userEvent.click(screen.getByRole('button', { name: 'Tambah ide' }));

    await screen.findByTestId('idea-card');
    const body = bodyOf(api, 'POST', '/api/v1/stock/ideas');
    expect(body).toMatchObject({
      business_unit_id: BU.stock.id,
      title: 'Uap kopi pagi',
      keywords_seed: ['kopi', 'uap'],
      target_platforms: ['adobe_stock'],
    });
    expect(schemaErrors('StockIdeaCreate', body)).toEqual([]);
  });

  it('offers no form or moves to a reader', async () => {
    renderWith(viewer, <IdeaBoard />, {
      'GET /api/v1/stock/ideas': () => jsonResponse({ items: [ideaFixture({ status: 'PROPOSED' })], next_cursor: null }),
    });

    await screen.findByTestId('idea-card');
    expect(screen.queryByLabelText('Judul ide')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Terima' })).not.toBeInTheDocument();
  });
});

const ITEM = `/api/v1/stock/items/${ITEM_ID}`;

function itemRoutes(overrides: Routes = {}): Routes {
  return {
    [`GET ${ITEM}`]: () => jsonResponse(itemFixture({ current_metadata_version_id: metadataFixture().id })),
    [`GET ${ITEM}/metadata-versions`]: () =>
      jsonResponse({
        items: [
          metadataFixture({
            id: AGENT_VERSION_ID,
            version_number: 2,
            author: 'AGENT',
            created_by: null,
            created_by_run_id: RUN_ID,
            current: false,
            title: SCRIPT,
          }),
          metadataFixture(),
        ],
        next_cursor: null,
      }),
    [`GET ${ITEM}/checklist`]: () => jsonResponse(checklistFixture()),
    [`GET /api/v1/assets/${STOCK_ASSET_ID}`]: () =>
      jsonResponse(assetFixture({ id: STOCK_ASSET_ID, business_unit_id: BU.stock.id, thumbnail: null })),
    'GET /api/v1/tasks': () => jsonResponse({ items: [taskFixture()], next_cursor: null }),
    'GET /api/v1/stock/submissions': () => jsonResponse({ items: [], next_cursor: null }),
    'GET /api/v1/stock/platforms': () => jsonResponse({ items: [platformFixture()] }),
    ...overrides,
  };
}

describe('stock item page', () => {
  it('labels an agent draft, renders its text as text and saves it as the person’s version', async () => {
    const api = renderWith(operator, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`POST ${ITEM}/metadata-versions/${AGENT_VERSION_ID}/adopt`]: () =>
        jsonResponse(metadataFixture({ id: '77777777-7777-4777-8777-777777777778', version_number: 3, adopted_from_id: AGENT_VERSION_ID }), {
          status: 201,
        }),
    }));

    const versions = await screen.findAllByTestId('metadata-version');
    const draft = versions[0] as HTMLElement;
    expect(within(draft).getByTestId('agent-draft-label')).toHaveTextContent(/^Draf agent — belum ditinjau$/);
    expect(within(draft).getByTestId('metadata-title')).toHaveTextContent(SCRIPT);
    expect(document.querySelector('script')).toBeNull();
    expect(within(versions[1] as HTMLElement).queryByTestId('agent-draft-label')).not.toBeInTheDocument();

    await userEvent.click(within(draft).getByRole('button', { name: 'Simpan sebagai versi saya' }));
    await screen.findByText('Draf agent disimpan sebagai versi Anda.');
    expect(api.calls.some((call) => call.method === 'POST' && call.url.pathname.endsWith('/adopt'))).toBe(true);
  });

  it('shows the checklist with its disclaimer and the texts of its message ids', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes());

    expect(await screen.findByTestId('checklist-disclaimer')).toHaveTextContent(/^Checklist lulus tidak menjamin diterima marketplace\.$/);
    const items = screen.getAllByTestId('checklist-item');
    expect(items[0]).toHaveTextContent('Resolusi 1920x1080 diterima.');
    expect(items[1]).toHaveTextContent('Klip tidak di-upscale dari resolusi lebih rendah.');
    expect(items[1]).toHaveTextContent('Perlu dicentang');
    // A reader cannot write metadata, attest facts or adopt a draft.
    expect(screen.queryByRole('button', { name: 'Simpan sebagai versi saya' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Simpan versi metadata' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Simpan fakta konten' })).not.toBeInTheDocument();
  });

  it('says to withdraw the approved submission before the facts change', async () => {
    renderWith(operator, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`PATCH ${ITEM}/facts`]: () => jsonResponse({ code: 'SUBMISSION_APPROVED', message: 'x', request_id: 'r' }, { status: 409 }),
    }));

    const facts = await screen.findByTestId('content-facts-form');
    const [peopleNo, propertyNo] = within(facts).getAllByRole('radio', { name: 'Tidak' });
    await userEvent.click(peopleNo as HTMLElement);
    await userEvent.click(propertyNo as HTMLElement);
    await userEvent.click(within(facts).getByRole('button', { name: 'Simpan fakta konten' }));

    expect(
      await within(facts).findByText(/Pengajuan item ini sudah disetujui; fakta yang disetujui tidak bisa diubah\. Tarik pengajuannya dulu\./),
    ).toBeInTheDocument();
  });

  it('attests content facts and writes metadata with bodies the API declares', async () => {
    const api = renderWith(operator, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`PATCH ${ITEM}/facts`]: () =>
        jsonResponse(
          itemFixture({
            version: 2,
            content: { ...itemFixture().content, has_identifiable_people: false, has_identifiable_property: false },
          }),
        ),
      [`POST ${ITEM}/metadata-versions`]: () => jsonResponse(metadataFixture({ version_number: 3 }), { status: 201 }),
    }));

    const facts = await screen.findByTestId('content-facts-form');
    const [peopleNo, propertyNo] = within(facts).getAllByRole('radio', { name: 'Tidak' });
    await userEvent.click(peopleNo as HTMLElement);
    await userEvent.click(propertyNo as HTMLElement);
    await userEvent.click(within(facts).getByRole('button', { name: 'Simpan fakta konten' }));
    await screen.findByText('Fakta konten tersimpan.');
    const factsBody = bodyOf(api, 'PATCH', `${ITEM}/facts`);
    expect(factsBody).toEqual({
      expected_version: 1,
      has_identifiable_people: false,
      has_identifiable_property: false,
      release_names: [],
      content_note: null,
      ai_generated: false,
    });
    expect(schemaErrors('StockItemFactsUpdate', factsBody)).toEqual([]);

    const editor = screen.getByTestId('metadata-editor');
    // The editor starts from the current (person) version.
    expect(within(editor).getByLabelText(/^Judul/)).toHaveValue('Uap kopi di cangkir putih');
    await userEvent.click(within(editor).getByRole('button', { name: 'Simpan versi metadata' }));
    await screen.findByText('Versi metadata tersimpan.');
    const metadataBody = bodyOf(api, 'POST', `${ITEM}/metadata-versions`);
    expect(metadataBody).toEqual({
      title: 'Uap kopi di cangkir putih',
      description: 'Uap naik dari cangkir kopi panas di pagi hari.',
      keywords: ['kopi', 'uap', 'pagi'],
      categories: { adobe_stock: ['Food'] },
    });
    expect(schemaErrors('StockMetadataCreate', metadataBody)).toEqual([]);
  });

  it('warns when the marketplace rules were checked long ago', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`GET ${ITEM}/checklist`]: () => jsonResponse(checklistFixture({ rules_stale: true })),
    }));

    expect(await screen.findByTestId('checklist-stale')).toHaveTextContent(/periksa ulang aturan resmi/);
  });

  it('does not warn while the rules are recent', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes());

    await screen.findByTestId('checklist-disclaimer');
    expect(screen.queryByTestId('checklist-stale')).not.toBeInTheDocument();
  });

  it('links the item to an open task of its unit with a body the API declares', async () => {
    const closed = taskFixture({ id: '99999999-9999-4999-8999-999999999992', title: 'Sudah selesai', status: 'COMPLETED' });
    const api = renderWith(operator, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      'GET /api/v1/tasks': () => jsonResponse({ items: [taskFixture(), closed], next_cursor: null }),
      [`PUT ${ITEM}/task`]: () => jsonResponse(itemFixture({ version: 2, task_id: TASK_ID })),
      [`GET /api/v1/tasks/${TASK_ID}`]: () => jsonResponse(taskFixture()),
    }));

    const panel = await screen.findByTestId('item-task');
    const select = within(panel).getByLabelText('Task');
    await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(2));
    // A closed task takes no new work.
    expect(within(select).queryByRole('option', { name: /Sudah selesai/ })).not.toBeInTheDocument();
    expect(api.calls.find((call) => call.url.pathname === '/api/v1/tasks')?.url.searchParams.get('business_unit_id')).toBe(BU.stock.id);
    await userEvent.selectOptions(select, TASK_ID);
    await userEvent.click(within(panel).getByRole('button', { name: 'Simpan task' }));

    await screen.findByText('Task item tersimpan.');
    const body = bodyOf(api, 'PUT', `${ITEM}/task`);
    expect(body).toEqual({ expected_version: 1, task_id: TASK_ID });
    expect(schemaErrors('StockItemTaskLink', body)).toEqual([]);
    expect(await within(screen.getByTestId('item-task')).findByRole('link', { name: /Siapkan klip kopi pagi/ })).toHaveAttribute(
      'href',
      `/tasks/${TASK_ID}`,
    );
  });

  it('unlinks a task with a null task id', async () => {
    const api = renderWith(operator, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`GET ${ITEM}`]: () => jsonResponse(itemFixture({ task_id: TASK_ID })),
      [`GET /api/v1/tasks/${TASK_ID}`]: () => jsonResponse(taskFixture()),
      [`PUT ${ITEM}/task`]: () => jsonResponse(itemFixture({ version: 2, task_id: null })),
    }));

    const panel = await screen.findByTestId('item-task');
    const select = within(panel).getByLabelText('Task');
    await waitFor(() => expect(select).toHaveValue(TASK_ID));
    await userEvent.selectOptions(select, '');
    await userEvent.click(within(panel).getByRole('button', { name: 'Simpan task' }));

    await screen.findByText('Task item tersimpan.');
    const body = bodyOf(api, 'PUT', `${ITEM}/task`);
    expect(body).toEqual({ expected_version: 1, task_id: null });
    expect(schemaErrors('StockItemTaskLink', body)).toEqual([]);
  });

  it('shows a reader the linked task without a picker', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`GET ${ITEM}`]: () => jsonResponse(itemFixture({ task_id: TASK_ID })),
      [`GET /api/v1/tasks/${TASK_ID}`]: () => jsonResponse(taskFixture({ title: SCRIPT })),
    }));

    const panel = await screen.findByTestId('item-task');
    expect(await within(panel).findByRole('link', { name: SCRIPT })).toHaveAttribute('href', `/tasks/${TASK_ID}`);
    expect(document.querySelector('script')).toBeNull();
    expect(within(panel).queryByLabelText('Task')).not.toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: 'Simpan task' })).not.toBeInTheDocument();
  });

  it('shows why the rights gate refuses the clip', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`GET ${ITEM}`]: () => jsonResponse(itemFixture({ rights_blocks: ['RIGHTS_NOT_CONFIRMED', `NEW${RLO}`] })),
    }));

    const blocks = await screen.findByTestId('rights-blocks');
    expect(blocks).toHaveTextContent('Hak pakai aset belum dikonfirmasi, atau sudah dicabut.');
    expect(blocks.textContent).toContain('U+202E');
  });

  it('shows a royalty reader the posted royalties per currency, money from strings', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`GET ${ITEM}`]: () =>
        jsonResponse(
          itemFixture({
            royalties: [
              { currency: 'EUR', gross: null, withholding: null, net: '5.5000', units: 1, lines: 1 },
              { currency: 'USD', gross: '1234.5000', withholding: '30.0000', net: '1204.5000', units: 3, lines: 2 },
            ],
          }),
        ),
    }));

    const rows = await screen.findAllByTestId('item-royalty-row');
    expect(rows).toHaveLength(2);
    const usd = within(rows[1] as HTMLElement);
    expect(usd.getByTestId('item-royalty-gross')).toHaveTextContent('USD 1.234,50');
    expect(usd.getByTestId('item-royalty-withholding')).toHaveTextContent('USD 30,00');
    expect(usd.getByTestId('item-royalty-net')).toHaveTextContent('USD 1.204,50');
    expect(usd.getByTestId('item-royalty-units')).toHaveTextContent('3');
    expect(within(rows[0] as HTMLElement).getByTestId('item-royalty-gross')).toHaveTextContent('—');
    expect(screen.getByRole('link', { name: 'Laporan performa' })).toHaveAttribute('href', '/stock/reports');
  });

  it('says when an item has no posted royalty yet', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`GET ${ITEM}`]: () => jsonResponse(itemFixture({ royalties: [] })),
    }));
    expect(await screen.findByText('Belum ada royalti terposting.')).toBeInTheDocument();
  });

  it('hides the royalties of an item from a reader the API gave none', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`GET ${ITEM}`]: () => jsonResponse(itemFixture({ royalties: null })),
    }));
    await screen.findByTestId('timeline');
    expect(screen.queryByRole('heading', { name: 'Royalti' })).not.toBeInTheDocument();
    expect(screen.queryByText('Belum ada royalti terposting.')).not.toBeInTheDocument();
  });

  it('names posted and voided royalties on the timeline with their marketplace and line count', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes({
      [`GET ${ITEM}`]: () =>
        jsonResponse(
          itemFixture({
            timeline: [
              { at: '2026-12-01T08:00:00Z', event: 'IDEA_CREATED', by: null, ref_id: null, params: {} },
              { at: '2026-12-10T08:00:00Z', event: 'ROYALTY_POSTED', by: null, ref_id: null, params: { platform_key: 'adobe_stock', lines: 2 } },
              { at: '2026-12-11T08:00:00Z', event: 'ROYALTY_VOIDED', by: null, ref_id: null, params: { platform_key: `x${RLO}`, lines: 1 } },
            ],
          }),
        ),
    }));

    const entries = await screen.findAllByTestId('timeline-entry');
    expect(entries[1]).toHaveTextContent('Royalti diposting Adobe Stock: 2 baris');
    expect(entries[2]).toHaveTextContent('Royalti di-void x\u27e6U+202E\u27e7: 1 baris');
  });
});

describe('make a stock item', () => {
  it('creates an item from a version and opens it', async () => {
    const inProduction = ideaFixture({ id: '77777777-7777-4777-8777-77777777777a', status: 'IN_PRODUCTION', title: 'Sedang diproduksi' });
    const done = ideaFixture({ id: '77777777-7777-4777-8777-777777777779', status: 'DONE', title: 'Selesai' });
    // The API filters by status: the picker asks for exactly the statuses an item may link to (DESIGN 5.1), so
    // an open idea is offered however many newer finished ideas the unit has.
    const byStatus: Record<string, StockIdea[]> = { ACCEPTED: [ideaFixture()], IN_PRODUCTION: [inProduction], DONE: [done] };
    const api = renderWith(operator, <MakeStockItem assetVersionId={ASSET_VERSION_ID} businessUnitId={BU.stock.id} />, {
      'GET /api/v1/stock/ideas': ({ url }) => {
        const status = url.searchParams.get('status');
        return jsonResponse({ items: status ? (byStatus[status] ?? []) : [done], next_cursor: null });
      },
      'POST /api/v1/stock/items': () => jsonResponse(itemFixture(), { status: 201 }),
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Jadikan item stock' }));
    const select = await screen.findByLabelText('Ide stock (opsional)');
    await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(3));
    expect(within(select).getByRole('option', { name: /Sedang diproduksi/ })).toBeInTheDocument();
    // A finished idea cannot take items.
    expect(within(select).queryByRole('option', { name: /Selesai/ })).not.toBeInTheDocument();
    const asked = api.calls
      .filter((call) => call.url.pathname === '/api/v1/stock/ideas')
      .map((call) => [call.url.searchParams.get('status'), call.url.searchParams.get('business_unit_id')]);
    expect(asked).toEqual(
      expect.arrayContaining([
        ['ACCEPTED', BU.stock.id],
        ['IN_PRODUCTION', BU.stock.id],
      ]),
    );
    expect(asked).toHaveLength(2);
    await userEvent.selectOptions(select, IDEA_ID);
    await userEvent.click(screen.getByRole('button', { name: 'Buat item stock' }));

    await waitFor(() => expect(push).toHaveBeenCalledWith(`/stock/items/${ITEM_ID}`));
    const body = bodyOf(api, 'POST', '/api/v1/stock/items');
    expect(body).toEqual({ asset_version_id: ASSET_VERSION_ID, idea_id: IDEA_ID });
    expect(schemaErrors('StockItemCreate', body)).toEqual([]);
  });

  it('is not offered without stock.edit in the unit', async () => {
    renderWith(viewer, <MakeStockItem assetVersionId={ASSET_VERSION_ID} businessUnitId={BU.stock.id} />, {});
    await screen.findAllByRole('navigation', { name: 'Navigasi utama' });
    expect(screen.queryByRole('button', { name: 'Jadikan item stock' })).not.toBeInTheDocument();

    const creative = makeMe({ global_permissions: [], business_units: [unit(BU.stock, MEDIA_VIEWER_PERMISSIONS)] });
    expect(canEditStock(creative, BU.stock.id)).toBe(false);
  });
});

describe('marketplace settings', () => {
  it('lets the Owner enable a verified marketplace but not one with unverified categories', async () => {
    const api = renderWith(owner, <StockPlatforms />, {
      'GET /api/v1/stock/platforms': () =>
        jsonResponse({ items: [platformFixture(), platformFixture({ platform_key: 'shutterstock', enableable: false, stale: true })] }),
      'PUT /api/v1/stock/platforms/adobe_stock': () => jsonResponse(platformFixture({ enabled: true })),
    });

    const rows = await screen.findAllByTestId('platform-row');
    const [adobe, shutterstock] = rows as [HTMLElement, HTMLElement];
    expect(within(shutterstock).getByRole('button', { name: 'Aktifkan' })).toBeDisabled();
    expect(within(shutterstock).getByTestId('platform-stale')).toBeInTheDocument();
    await userEvent.click(within(adobe).getByRole('button', { name: 'Aktifkan' }));

    await waitFor(() => expect(within(adobe).getByTestId('platform-state')).toHaveTextContent('Aktif'));
    const body = bodyOf(api, 'PUT', '/api/v1/stock/platforms/adobe_stock');
    expect(body).toEqual({ business_unit_id: BU.stock.id, enabled: true });
    expect(schemaErrors('StockPlatformSet', body)).toEqual([]);
  });

  it('shows an operator the state without buttons', async () => {
    renderWith(operator, <StockPlatforms />, {
      'GET /api/v1/stock/platforms': () => jsonResponse({ items: [platformFixture({ enabled: true })] }),
    });

    const row = await screen.findByTestId('platform-row');
    expect(within(row).getByTestId('platform-state')).toHaveTextContent('Aktif');
    expect(within(row).queryByRole('button')).not.toBeInTheDocument();
  });
});
