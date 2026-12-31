'use client';

import { useId, useState } from 'react';

import { useApiResource } from '@/lib/hooks';
import { COUNT_STATUS_LABELS, COUNT_STATUS_TONES, describeKopiError, formatQuantity, formatValue, labelOf, PAYMENT_SOURCE_LABELS } from '@/lib/kopiFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiItem, KopiProductionBatch, KopiReceipt, KopiSettings, KopiStockCountSummary, KopiSupplier, KopiWasteEntry } from '@/lib/types';

import { useAddressValue } from '../finance/address';
import { buttonClass, Chip, cx, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';
import { ProductionForm } from './ProductionForm';
import { ReceiptForm } from './ReceiptForm';
import { ReceiptVoidDialog } from './ReceiptVoidDialog';
import { StockCountForm } from './StockCountForm';
import { StockCountReview } from './StockCountReview';
import { WasteForm } from './WasteForm';

const NO_RECORD = 'Halaman ini terbuka bagi peran yang mencatat stok KOPI BUKA TUTUP.';

function useUnitItems(unitId: string | null) {
  return useApiResource<{ items: KopiItem[] }>(unitId ? '/api/v1/kopi/items' : null, { business_unit_id: unitId ?? undefined });
}

function Header({ title, description, units, unitId, onUnit }: { title: string; description: string; units: ReturnType<typeof useKopiUnit>['units']; unitId: string; onUnit: (id: string) => void }) {
  const id = useId();
  return <PageHeader title={title} description={description} actions={<KopiUnitSelect id={id} units={units} unitId={unitId} onChange={onUnit} />} />;
}

/** Pembelian: record goods received (with the cost check of ReceiptForm) and list recent receipts. */
export function ReceiptPage() {
  const me = useMe();
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiInventoryRecord);
  const items = useUnitItems(unitId);
  const suppliers = useApiResource<{ items: KopiSupplier[] }>(unitId ? '/api/v1/kopi/suppliers' : null, { business_unit_id: unitId ?? undefined });
  const settings = useApiResource<KopiSettings>(unitId ? '/api/v1/kopi/settings' : null, { business_unit_id: unitId ?? undefined });
  const receipts = useApiResource<{ receipts: KopiReceipt[]; truncated: boolean }>(unitId ? '/api/v1/kopi/receipts' : null, { business_unit_id: unitId ?? undefined });
  const [done, setDone] = useState<string | null>(null);
  const [voiding, setVoiding] = useAddressValue('void', (value) => (value !== null && isUuid(value) ? value : ''));
  if (!unitId) return <Forbidden message={NO_RECORD} />;
  const error = items.error ?? suppliers.error ?? settings.error;
  const mayVoid = (receipt: KopiReceipt) =>
    receipt.voided === null && canKopi(me, PERMISSIONS.kopiInventoryApprove, unitId) && (receipt.payment_source !== 'KAS_LACI' || canKopi(me, PERMISSIONS.kopiCashRecord, unitId));
  const wrong = receipts.data?.receipts.find((receipt) => receipt.id === voiding && mayVoid(receipt));
  return (
    <div className="space-y-6" key={unitId}>
      <Header title="Pembelian" description="Catat bahan yang diterima beserta total yang dibayar; biaya rata-rata dihitung server." units={units} unitId={unitId} onUnit={setUnitId} />
      <Panel title="Penerimaan baru">
        {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
        {items.data && suppliers.data && settings.data ? (
          <ReceiptForm
            businessUnitId={unitId}
            items={items.data.items}
            suppliers={suppliers.data.items}
            businessDate={settings.data.business_date}
            onRecorded={(receipt) => {
              setDone(`Penerimaan dicatat: total ${formatValue(receipt.total)}.`);
              receipts.reload();
            }}
          />
        ) : error ? null : (
          <LoadingState />
        )}
        {done ? <SuccessBanner message={done} /> : null}
      </Panel>
      <Panel title="Penerimaan terakhir">
        {receipts.error ? <ErrorBanner message={describeKopiError(receipts.error)} /> : null}
        {receipts.data?.receipts.length === 0 ? <EmptyState>Belum ada penerimaan.</EmptyState> : null}
        <ul className="divide-y divide-white/5">
          {(receipts.data?.receipts ?? []).map((receipt) => (
            <li key={receipt.id} className="py-2 text-sm" data-testid="kopi-receipt-row">
              <div className="flex flex-wrap items-center gap-2">
                <p className={receipt.voided ? 'text-slate-400 line-through' : 'text-white'}>{`${receipt.received_on} · ${labelOf(PAYMENT_SOURCE_LABELS, receipt.payment_source)} · ${formatValue(receipt.total)}`}</p>
                {receipt.voided ? <Chip tone="neutral">Dibatalkan</Chip> : null}
                {mayVoid(receipt) ? (
                  <button type="button" className={cx(buttonClass.secondary, 'ml-auto')} aria-label={`Batalkan penerimaan ${receipt.received_on}, ${formatValue(receipt.total)}`} onClick={() => setVoiding(receipt.id)}>
                    Batalkan…
                  </button>
                ) : null}
              </div>
              {receipt.voided ? <p className="text-xs text-slate-300">{`Dibatalkan ${receipt.voided.business_date}: ${visibleText(receipt.voided.reason)}`}</p> : null}
              <p className="text-xs text-slate-400">
                {receipt.lines.map((line) => `${visibleText(line.item_code)} ${formatQuantity(line.base_quantity, items.data?.items.find((item) => item.id === line.item_id)?.base_unit ?? '')}`).join(', ')}
              </p>
            </li>
          ))}
        </ul>
        {receipts.data?.truncated ? <p className="mt-2 text-xs text-slate-500">Menampilkan 200 penerimaan terbaru.</p> : null}
      </Panel>
      {wrong ? (
        <ReceiptVoidDialog
          receipt={wrong}
          onClose={() => setVoiding('')}
          onVoided={(receipt) => {
            setVoiding('');
            setDone(`Penerimaan ${formatValue(receipt.total)} dibatalkan. Catat yang benar sebagai penerimaan baru.`);
            receipts.reload();
          }}
        />
      ) : null}
      {canKopi(me, PERMISSIONS.kopiCostsRead, unitId) ? null : <p className="text-xs text-slate-500">Biaya per satuan rata-rata hanya terlihat oleh Finance dan Owner.</p>}
    </div>
  );
}

/** Produksi: record batches of syrups and bottled products, and list recent batches. */
export function ProductionPage() {
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiInventoryRecord);
  const items = useUnitItems(unitId);
  const batches = useApiResource<{ batches: KopiProductionBatch[]; truncated: boolean }>(unitId ? '/api/v1/kopi/production-batches' : null, { business_unit_id: unitId ?? undefined });
  const [done, setDone] = useState<string | null>(null);
  if (!unitId) return <Forbidden message={NO_RECORD} />;
  const unitOf = (id: string) => items.data?.items.find((item) => item.id === id)?.base_unit ?? '';
  return (
    <div className="space-y-6" key={unitId}>
      <Header title="Produksi" description="Catat batch dari resep produksi aktif; bahan berkurang dan hasil bertambah." units={units} unitId={unitId} onUnit={setUnitId} />
      <Panel title="Batch baru">
        {items.error ? <ErrorBanner message={describeKopiError(items.error)} /> : null}
        {items.data ? (
          <ProductionForm
            items={items.data.items}
            onRecorded={(batch) => {
              setDone(`Produksi dicatat: ${visibleText(batch.output_item_code)} ${formatQuantity(batch.actual_yield, unitOf(batch.output_item_id))}.`);
              batches.reload();
            }}
          />
        ) : items.error ? null : (
          <LoadingState />
        )}
        {done ? <SuccessBanner message={done} /> : null}
      </Panel>
      <Panel title="Batch terakhir">
        {batches.error ? <ErrorBanner message={describeKopiError(batches.error)} /> : null}
        {batches.data?.batches.length === 0 ? <EmptyState>Belum ada produksi.</EmptyState> : null}
        <ul className="divide-y divide-white/5">
          {(batches.data?.batches ?? []).map((batch) => (
            <li key={batch.id} className="py-2 text-sm" data-testid="kopi-batch-row">
              {`${batch.business_date} · ${visibleText(batch.output_item_name)} · ${batch.batch_count} batch · hasil ${formatQuantity(batch.actual_yield, unitOf(batch.output_item_id))} (standar ${formatQuantity(batch.standard_yield_total, unitOf(batch.output_item_id))})`}
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

/** Waste: record stock thrown away, and list recent entries. */
export function WastePage() {
  const me = useMe();
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiInventoryRecord);
  const items = useUnitItems(unitId);
  const entries = useApiResource<{ entries: KopiWasteEntry[]; truncated: boolean }>(unitId ? '/api/v1/kopi/waste' : null, { business_unit_id: unitId ?? undefined });
  const [done, setDone] = useState<string | null>(null);
  if (!unitId) return <Forbidden message={NO_RECORD} />;
  const showValues = canKopi(me, PERMISSIONS.kopiCostsRead, unitId);
  const unitOf = (id: string) => items.data?.items.find((item) => item.id === id)?.base_unit ?? '';
  return (
    <div className="space-y-6" key={unitId}>
      <Header title="Waste" description="Catat bahan yang terbuang dengan alasannya." units={units} unitId={unitId} onUnit={setUnitId} />
      <Panel title="Waste baru">
        {items.error ? <ErrorBanner message={describeKopiError(items.error)} /> : null}
        {items.data ? (
          <WasteForm
            items={items.data.items}
            onRecorded={(entry) => {
              setDone(`Waste dicatat: ${visibleText(entry.item_code)} ${formatQuantity(entry.quantity, unitOf(entry.item_id))}.`);
              entries.reload();
            }}
          />
        ) : items.error ? null : (
          <LoadingState />
        )}
        {done ? <SuccessBanner message={done} /> : null}
      </Panel>
      <Panel title="Waste terakhir">
        {entries.error ? <ErrorBanner message={describeKopiError(entries.error)} /> : null}
        {entries.data?.entries.length === 0 ? <EmptyState>Belum ada waste.</EmptyState> : null}
        <ul className="divide-y divide-white/5">
          {(entries.data?.entries ?? []).map((entry) => (
            <li key={entry.id} className="py-2 text-sm" data-testid="kopi-waste-row">
              {`${entry.business_date} · ${visibleText(entry.item_name)} ${formatQuantity(entry.quantity, unitOf(entry.item_id))} · ${visibleText(entry.reason)}`}
              {showValues && entry.value !== null ? ` · ${formatValue(entry.value)}` : ''}
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

/**
 * Stock Opname: a counter (kopi.inventory.record) submits a count; an approver (kopi.inventory.approve) opens a
 * pending count and decides it. Both see the list; each sees only the actions their role allows.
 */
export function StockCountPage() {
  const me = useMe();
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiInventoryRecord, PERMISSIONS.kopiInventoryApprove);
  const counts = useApiResource<{ counts: KopiStockCountSummary[]; truncated: boolean }>(unitId ? '/api/v1/kopi/stock-counts' : null, { business_unit_id: unitId ?? undefined });
  const [selected, setSelected] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  if (!unitId) return <Forbidden message="Stock opname terbuka bagi peran yang mencatat atau menyetujui stok KOPI BUKA TUTUP." />;
  const canRecord = canKopi(me, PERMISSIONS.kopiInventoryRecord, unitId);
  return (
    <div className="space-y-6" key={unitId}>
      <Header title="Stock Opname" description="Hitung stok fisik; orang lain dengan hak menyetujui memeriksa selisihnya." units={units} unitId={unitId} onUnit={setUnitId} />
      {canRecord ? (
        <Panel title="Ajukan opname">
          <StockCountForm
            businessUnitId={unitId}
            onSubmitted={(count) => {
              setDone('Opname diajukan dan menunggu persetujuan.');
              setSelected(count.id);
              counts.reload();
            }}
          />
          {done ? <SuccessBanner message={done} /> : null}
        </Panel>
      ) : null}
      <Panel title="Daftar opname">
        {counts.error ? <ErrorBanner message={describeKopiError(counts.error)} /> : null}
        {counts.data?.counts.length === 0 ? <EmptyState>Belum ada opname.</EmptyState> : null}
        <ul className="divide-y divide-white/5">
          {(counts.data?.counts ?? []).map((count) => (
            <li key={count.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm" data-testid="kopi-count-row" data-count-id={count.id}>
              <span>{`${count.business_date} · ${count.line_count} barang`}</span>
              <span className="flex items-center gap-2">
                <Chip tone={COUNT_STATUS_TONES[count.status]}>{COUNT_STATUS_LABELS[count.status]}</Chip>
                <button type="button" className="text-violet-300 underline" onClick={() => setSelected(count.id)}>
                  {`Buka opname ${count.business_date}`}
                </button>
              </span>
            </li>
          ))}
        </ul>
      </Panel>
      {selected ? (
        <Panel title="Rincian opname">
          <StockCountReview key={selected} countId={selected} onDecided={() => counts.reload()} />
        </Panel>
      ) : null}
    </div>
  );
}
