import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { ProductionForm } from '@/components/kopi/ProductionForm';
import { ReceiptPage } from '@/components/kopi/InventoryPages';
import { ReceiptForm } from '@/components/kopi/ReceiptForm';
import { StockCountForm } from '@/components/kopi/StockCountForm';
import { StockCountReview } from '@/components/kopi/StockCountReview';
import { WasteForm } from '@/components/kopi/WasteForm';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { KopiReceipt, Me } from '@/lib/types';

import { BU, jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import {
  COUNT_ID,
  FINANCE_ID,
  finance,
  ITEM_IDS,
  itemFixture,
  kasir,
  KOPI,
  kopiOwner,
  recipeFixture,
  stockCountFixture,
  stockRowFixture,
} from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/kopi/receipts',
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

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

function callsTo(api: ReturnType<typeof stubApi>, method: string, path: string) {
  return api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
}

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string): unknown {
  const call = callsTo(api, method, path)[0];
  if (!call) {
    throw new Error(`no ${method} ${path}`);
  }
  return call.init?.body === undefined ? undefined : JSON.parse(String(call.init.body));
}

function keyOf(api: ReturnType<typeof stubApi>, method: string, path: string): string | undefined {
  return (callsTo(api, method, path)[0]?.init?.headers as Record<string, string> | undefined)?.['Idempotency-Key'];
}

const MILK = itemFixture();
const SYRUP = itemFixture({ id: ITEM_IDS.sirup, code: 'SIRUP_AREN', name: 'Sirup gula aren', kind: 'BAHAN_OLAHAN', purchase_unit_name: null, purchase_factor: null });
const SUGAR = itemFixture({ id: ITEM_IDS.gula, code: 'GULA_AREN', name: 'Gula aren', base_unit: 'GRAM', purchase_unit_name: 'KG', purchase_factor: '1000.000' });

function preview(costJump: boolean) {
  return {
    total: '36000',
    lines: [{ line_no: 1, item_id: MILK.id, base_quantity: '2000.000', unit_cost: '18.000000', avg_cost: null, cost_jump: costJump }],
  };
}

async function fillMilkLine(user: ReturnType<typeof userEvent.setup>) {
  await user.selectOptions(await screen.findByLabelText('Barang baris 1'), MILK.id);
  await user.selectOptions(screen.getByLabelText('Satuan baris 1'), 'PURCHASE');
  await user.type(screen.getByLabelText('Jumlah baris 1'), '2');
  await user.type(screen.getByLabelText('Total biaya baris 1 (Rp)'), '36.000');
}

afterEach(() => {
  setCsrfToken(null);
  setNavigateForTesting(null);
});

describe('receipt form (Review Focus 1)', () => {
  it('shows the unit cost per base unit from the preview and records only after a second confirmation', async () => {
    const user = userEvent.setup();
    const onRecorded = vi.fn();
    const api = renderWith(kasir, <ReceiptForm businessUnitId={BU.kopi.id} items={[MILK, SUGAR]} suppliers={[]} onRecorded={onRecorded} />, {
      [`POST ${KOPI}/receipts/preview`]: () => jsonResponse(preview(false)),
      [`POST ${KOPI}/receipts`]: () => jsonResponse({ id: 'r1' }, { status: 201 }),
    });

    await fillMilkLine(user);
    await user.click(screen.getByRole('button', { name: 'Periksa penerimaan' }));

    const line = await screen.findByTestId('kopi-receipt-preview-line');
    expect(line).toHaveTextContent('2.000 ml');
    expect(line).toHaveTextContent('Rp 18 per ml');
    expect(line).not.toHaveTextContent('jauh berbeda');
    expect(screen.getByTestId('kopi-receipt-preview')).toHaveTextContent('Rp 36.000');

    await user.click(screen.getByRole('button', { name: 'Simpan penerimaan' }));
    expect(callsTo(api, 'POST', `${KOPI}/receipts`)).toHaveLength(0);
    const confirm = screen.getByTestId('kopi-receipt-confirm');
    expect(confirm).toHaveTextContent('SUSU_SAPI: Rp 18 per ml');

    await user.click(screen.getByRole('button', { name: 'Ya, harga per satuan sudah benar' }));

    await waitFor(() => expect(onRecorded).toHaveBeenCalled());
    const body = bodyOf(api, 'POST', `${KOPI}/receipts`);
    expect(body).toMatchObject({
      business_unit_id: BU.kopi.id,
      supplier_id: null,
      payment_source: 'KAS_LACI',
      lines: [{ item_id: MILK.id, entered_in: 'PURCHASE', quantity: '2', total_cost: '36000' }],
    });
    expect(schemaErrors('KopiReceiptIn', body)).toEqual([]);
    expect(bodyOf(api, 'POST', `${KOPI}/receipts/preview`)).toEqual(body);
    expect(keyOf(api, 'POST', `${KOPI}/receipts`)).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('warns on a cost jump and keeps the warning in the confirmation', async () => {
    const user = userEvent.setup();
    renderWith(finance, <ReceiptForm businessUnitId={BU.kopi.id} items={[MILK]} suppliers={[]} onRecorded={vi.fn()} />, {
      [`POST ${KOPI}/receipts/preview`]: () => jsonResponse(preview(true)),
    });

    await fillMilkLine(user);
    await user.click(screen.getByRole('button', { name: 'Periksa penerimaan' }));

    const line = await screen.findByTestId('kopi-receipt-preview-line');
    expect(within(line).getByText('Harga per satuan jauh berbeda dari biasanya — periksa jumlah dan total')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Simpan penerimaan' }));
    expect(screen.getByTestId('kopi-receipt-confirm')).toHaveTextContent('jauh berbeda');
  });

  it('drops the preview when a line changes, so a stale unit cost is never confirmed', async () => {
    const user = userEvent.setup();
    renderWith(kasir, <ReceiptForm businessUnitId={BU.kopi.id} items={[MILK]} suppliers={[]} onRecorded={vi.fn()} />, {
      [`POST ${KOPI}/receipts/preview`]: () => jsonResponse(preview(false)),
    });

    await fillMilkLine(user);
    await user.click(screen.getByRole('button', { name: 'Periksa penerimaan' }));
    await screen.findByTestId('kopi-receipt-preview-line');

    await user.type(screen.getByLabelText('Total biaya baris 1 (Rp)'), '0');

    expect(screen.queryByTestId('kopi-receipt-preview')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Simpan penerimaan' })).not.toBeInTheDocument();
  });
});

describe('a goods receipt that was typed wrong', () => {
  const RECEIPT = '88888888-8888-4888-8888-888888888881';
  const receipt = (overrides: Partial<KopiReceipt> = {}): KopiReceipt => ({
    id: RECEIPT,
    business_unit_id: BU.kopi.id,
    supplier_id: null,
    received_on: '2026-12-24',
    business_date: '2026-12-24',
    payment_source: 'KAS_LACI',
    cash_movement_id: null,
    note: null,
    total: '400000',
    recorded_at: '2026-12-24T03:00:00Z',
    recorded_by: FINANCE_ID,
    lines: [{ line_no: 1, item_id: MILK.id, item_code: MILK.code, item_name: MILK.name, entered_in: 'BASE', entered_quantity: '1000', base_quantity: '1000', total_cost: '400000', unit_cost: '400' }],
    voided: null,
    ...overrides,
  });
  const voided = { voided_by: FINANCE_ID, voided_at: '2026-12-25T02:00:00Z', business_date: '2026-12-25', reason: 'Kelebihan satu nol', own_request: false };
  const PAGE = (rows: () => KopiReceipt[]): Routes => ({
    [`GET ${KOPI}/items`]: () => jsonResponse({ items: [MILK] }),
    [`GET ${KOPI}/suppliers`]: () => jsonResponse({ items: [] }),
    [`GET ${KOPI}/settings`]: () => jsonResponse({ business_unit_id: BU.kopi.id, business_date: '2026-12-25', day_cutoff_hour: 4, version: 1 }),
    [`GET ${KOPI}/receipts`]: () => jsonResponse({ receipts: rows(), truncated: false }),
  });
  afterEach(() => window.history.replaceState(null, '', '/kopi/receipts'));

  it('is what the API declares', () => {
    expect(schemaErrors('KopiReceiptOut', receipt())).toEqual([]);
    expect(schemaErrors('KopiReceiptOut', receipt({ voided }))).toEqual([]);
  });

  it('is called off by the Owner with a reason, and stays in the list', async () => {
    const user = userEvent.setup();
    let rows = [receipt()];
    const api = renderWith(kopiOwner, <ReceiptPage />, {
      ...PAGE(() => rows),
      [`POST ${KOPI}/receipts/${RECEIPT}/void`]: () => {
        rows = [receipt({ voided })];
        return jsonResponse(rows[0]);
      },
    });
    const row = await screen.findByTestId('kopi-receipt-row');
    await user.click(within(row).getByRole('button', { name: 'Batalkan penerimaan 2026-12-24, Rp 400.000' }));
    expect(window.location.search).toBe(`?void=${RECEIPT}`); // so a new sign-in returns to the dialog
    const dialog = screen.getByRole('dialog', { name: 'Batalkan penerimaan Rp 400.000?' });
    expect(within(dialog).getByRole('button', { name: 'Kembali' })).toHaveFocus();
    expect(within(dialog).getByRole('button', { name: 'Batalkan penerimaan' })).toBeDisabled();
    expect(dialog).toHaveTextContent('Uang yang keluar dari laci dikembalikan bila hari usahanya belum ditutup.');
    await user.type(within(dialog).getByLabelText('Alasan'), 'Kelebihan satu nol');
    await user.click(within(dialog).getByRole('button', { name: 'Batalkan penerimaan' }));
    await waitFor(() => expect(screen.getByTestId('kopi-receipt-row')).toHaveTextContent('Dibatalkan'));
    expect(screen.getByTestId('kopi-receipt-row')).toHaveTextContent('Dibatalkan 2026-12-25: Kelebihan satu nol');
    expect(within(screen.getByTestId('kopi-receipt-row')).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(bodyOf(api, 'POST', `${KOPI}/receipts/${RECEIPT}/void`)).toEqual({ reason: 'Kelebihan satu nol' });
    expect(window.location.search).toBe('');
  });

  it('says why it cannot be called off', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, '', `/kopi/receipts?void=${RECEIPT}`);
    renderWith(kopiOwner, <ReceiptPage />, {
      ...PAGE(() => [receipt({ payment_source: 'TRANSFER' })]),
      [`POST ${KOPI}/receipts/${RECEIPT}/void`]: () => jsonResponse({ code: 'ITEM_IN_PENDING_COUNT', message: 'x', request_id: 'r1', field_errors: [] }, { status: 409 }),
    });
    const dialog = await screen.findByRole('dialog', { name: 'Batalkan penerimaan Rp 400.000?' });
    expect(dialog).not.toHaveTextContent('laci');
    await user.type(within(dialog).getByLabelText('Alasan'), 'Dobel');
    await user.click(within(dialog).getByRole('button', { name: 'Batalkan penerimaan' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('stock opname yang menunggu persetujuan');
  });

  it('is not offered to the cashier, not even from the address', async () => {
    window.history.replaceState(null, '', `/kopi/receipts?void=${RECEIPT}`);
    renderWith(kasir, <ReceiptPage />, PAGE(() => [receipt()]));
    const row = await screen.findByTestId('kopi-receipt-row');
    expect(within(row).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('production form', () => {
  it("records a batch of the output item's active recipe with an idempotency key", async () => {
    const user = userEvent.setup();
    const recipe = recipeFixture({
      id: '30000000-0000-4000-8000-000000000009',
      product_id: null,
      output_item_id: SYRUP.id,
      purpose: 'PRODUKSI',
      standard_yield: '1000.000',
      groups: [],
      lines: [{ item_id: ITEM_IDS.gula, item_code: 'GULA_AREN', quantity: '500.000', position: 1 }],
    });
    const onRecorded = vi.fn();
    const api = renderWith(kasir, <ProductionForm items={[MILK, SYRUP]} onRecorded={onRecorded} />, {
      [`GET ${KOPI}/items/${SYRUP.id}/recipes`]: () => jsonResponse({ items: [recipe] }),
      [`POST ${KOPI}/production-batches`]: () => jsonResponse({ id: 'b1' }, { status: 201 }),
    });

    const output = await screen.findByLabelText('Barang hasil');
    expect(within(output).queryByRole('option', { name: /SUSU_SAPI/ })).not.toBeInTheDocument();
    await user.selectOptions(output, SYRUP.id);
    expect(await screen.findByText(/Hasil standar per batch: 1.000 ml/)).toBeInTheDocument();
    await user.clear(screen.getByLabelText('Jumlah batch'));
    await user.type(screen.getByLabelText('Jumlah batch'), '2');
    await user.type(screen.getByLabelText('Hasil sebenarnya (ml)'), '1950');
    await user.click(screen.getByRole('button', { name: 'Catat produksi' }));

    await waitFor(() => expect(onRecorded).toHaveBeenCalled());
    const body = bodyOf(api, 'POST', `${KOPI}/production-batches`);
    expect(body).toEqual({ recipe_id: recipe.id, batch_count: '2', actual_yield: '1950', note: null });
    expect(schemaErrors('KopiProductionBatchIn', body)).toEqual([]);
    expect(keyOf(api, 'POST', `${KOPI}/production-batches`)).toMatch(/^[0-9a-f-]{36}$/);
  });
});

describe('stock counts', () => {
  it('submits only the counted items, without showing the system balance to the counter', async () => {
    const user = userEvent.setup();
    const onSubmitted = vi.fn();
    const api = renderWith(kasir, <StockCountForm businessUnitId={BU.kopi.id} onSubmitted={onSubmitted} />, {
      [`GET ${KOPI}/stock`]: () =>
        jsonResponse({ items: [stockRowFixture(), stockRowFixture({ item_id: ITEM_IDS.gula, code: 'GULA_AREN', name: 'Gula aren', base_unit: 'GRAM', on_hand: '777.000' })] }),
      [`POST ${KOPI}/stock-counts`]: () => jsonResponse(stockCountFixture(), { status: 201 }),
    });

    await user.type(await screen.findByLabelText('Hitungan SUSU_SAPI (ml)'), '900');
    expect(screen.getByTestId('kopi-count-form')).not.toHaveTextContent('777');
    await user.click(screen.getByRole('button', { name: 'Ajukan opname' }));

    await waitFor(() => expect(onSubmitted).toHaveBeenCalled());
    const body = bodyOf(api, 'POST', `${KOPI}/stock-counts`);
    expect(body).toEqual({ business_unit_id: BU.kopi.id, lines: [{ item_id: ITEM_IDS.susu, counted_quantity: '900' }], note: null });
    expect(schemaErrors('KopiStockCountIn', body)).toEqual([]);
    expect(keyOf(api, 'POST', `${KOPI}/stock-counts`)).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('shows a refused line next to the item it names, not as a raw field path (M1 review #2)', async () => {
    const user = userEvent.setup();
    renderWith(kasir, <StockCountForm businessUnitId={BU.kopi.id} onSubmitted={vi.fn()} />, {
      [`GET ${KOPI}/stock`]: () =>
        jsonResponse({ items: [stockRowFixture(), stockRowFixture({ item_id: ITEM_IDS.gula, code: 'GULA_AREN', name: 'Gula aren', base_unit: 'GRAM' })] }),
      [`POST ${KOPI}/stock-counts`]: () =>
        jsonResponse(
          { code: 'VALIDATION_FAILED', message: 'x', request_id: 'req-1', field_errors: [{ field: 'lines[0].counted_quantity', code: 'no_opening_cost' }] },
          { status: 400 },
        ),
    });

    await user.type(await screen.findByLabelText('Hitungan GULA_AREN (g)'), '3000');
    await user.click(screen.getByRole('button', { name: 'Ajukan opname' }));

    const sugar = screen.getByLabelText('Hitungan GULA_AREN (g)').closest('[data-testid="kopi-count-input"]');
    expect(sugar).not.toBeNull();
    expect(await within(sugar as HTMLElement).findByText(/belum pernah diterima/)).toBeInTheDocument();
    const milk = screen.getByLabelText('Hitungan SUSU_SAPI (ml)').closest('[data-testid="kopi-count-input"]');
    expect(within(milk as HTMLElement).queryByText(/belum pernah diterima/)).toBeNull();
    expect(screen.getByTestId('kopi-count-form')).not.toHaveTextContent('lines[0]');
  });

  it("lets Finance approve another person's count with no body", async () => {
    const user = userEvent.setup();
    const api = renderWith(finance, <StockCountReview countId={COUNT_ID} />, {
      [`GET ${KOPI}/stock-counts/${COUNT_ID}`]: () => jsonResponse(stockCountFixture()),
      [`POST ${KOPI}/stock-counts/${COUNT_ID}/approve`]: () =>
        jsonResponse(stockCountFixture({ status: 'APPROVED', decided_by: FINANCE_ID, decided_at: '2026-12-20T05:00:00Z' })),
    });

    const line = await screen.findByTestId('kopi-count-line');
    expect(line).toHaveTextContent('900 ml');
    expect(line).toHaveTextContent('1.000 ml');
    expect(line).toHaveTextContent('\u2212100 ml');
    await user.click(screen.getByRole('button', { name: 'Setujui opname' }));

    expect(await screen.findByText('Disetujui')).toBeInTheDocument();
    expect(bodyOf(api, 'POST', `${KOPI}/stock-counts/${COUNT_ID}/approve`)).toBeUndefined();
  });

  it("hides the decision on a person's own count unless they are the Owner", async () => {
    renderWith(finance, <StockCountReview countId={COUNT_ID} />, {
      [`GET ${KOPI}/stock-counts/${COUNT_ID}`]: () => jsonResponse(stockCountFixture({ requested_by: FINANCE_ID })),
    });

    await screen.findByTestId('kopi-count-line');
    expect(screen.queryByRole('button', { name: 'Setujui opname' })).not.toBeInTheDocument();
    expect(screen.getByText('Pengajuan Anda sendiri harus disetujui orang lain.')).toBeInTheDocument();
  });

  it('lets the Owner decide their own count, and rejects with a reason', async () => {
    const user = userEvent.setup();
    const api = renderWith(kopiOwner, <StockCountReview countId={COUNT_ID} />, {
      [`GET ${KOPI}/stock-counts/${COUNT_ID}`]: () => jsonResponse(stockCountFixture({ requested_by: kopiOwner.user.id })),
      [`POST ${KOPI}/stock-counts/${COUNT_ID}/reject`]: () => jsonResponse(stockCountFixture({ status: 'REJECTED', decision_reason: 'Hitung ulang' })),
    });

    await user.click(await screen.findByRole('button', { name: 'Tolak opname' }));
    await user.type(screen.getByLabelText('Alasan penolakan'), 'Hitung ulang');
    await user.click(screen.getByRole('button', { name: 'Kirim penolakan' }));

    expect(await screen.findByText('Ditolak')).toBeInTheDocument();
    const body = bodyOf(api, 'POST', `${KOPI}/stock-counts/${COUNT_ID}/reject`);
    expect(body).toEqual({ reason: 'Hitung ulang' });
    expect(schemaErrors('KopiStockCountRejectIn', body)).toEqual([]);
  });
});

describe('waste form', () => {
  it('records waste with a reason and an idempotency key', async () => {
    const user = userEvent.setup();
    const onRecorded = vi.fn();
    const api = renderWith(kasir, <WasteForm items={[MILK]} onRecorded={onRecorded} />, {
      [`POST ${KOPI}/waste`]: () => jsonResponse({ id: 'w1' }, { status: 201 }),
    });

    await user.selectOptions(await screen.findByLabelText('Barang'), MILK.id);
    await user.type(screen.getByLabelText('Jumlah terbuang (ml)'), '250');
    await user.type(screen.getByLabelText('Alasan'), 'Susu basi');
    await user.click(screen.getByRole('button', { name: 'Catat waste' }));

    await waitFor(() => expect(onRecorded).toHaveBeenCalled());
    const body = bodyOf(api, 'POST', `${KOPI}/waste`);
    expect(body).toEqual({ item_id: MILK.id, quantity: '250', reason: 'Susu basi' });
    expect(schemaErrors('WasteIn', body)).toEqual([]);
    expect(keyOf(api, 'POST', `${KOPI}/waste`)).toMatch(/^[0-9a-f-]{36}$/);
  });
});
