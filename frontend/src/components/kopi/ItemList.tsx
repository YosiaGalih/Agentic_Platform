'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useId, useState } from 'react';

import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatQuantity, formatUnitCost, formatValue, ITEM_KIND_LABELS, labelOf } from '@/lib/kopiFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiStockRow } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { ItemForm } from './ItemForm';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';

/**
 * Bahan & Stok: every active item of the unit with its balance (from the stock ledger) and flags. The average
 * cost and the value columns exist only for kopi.costs.read (the API sends null to everyone else).
 */
export function ItemList() {
  const me = useMe();
  const router = useRouter();
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiCatalogRead);
  const [creating, setCreating] = useState(false);
  const selectId = useId();
  const stock = useApiResource<{ items: KopiStockRow[] }>(unitId ? '/api/v1/kopi/stock' : null, { business_unit_id: unitId ?? undefined });

  if (!unitId) {
    return <Forbidden message="Menu Bahan & Stok terbuka bagi peran yang dapat melihat katalog KOPI BUKA TUTUP." />;
  }
  const showCosts = canKopi(me, PERMISSIONS.kopiCostsRead, unitId);
  const mayCreate = canKopi(me, PERMISSIONS.kopiCatalogManage, unitId);
  const rows = stock.data?.items ?? [];
  return (
    <div className="space-y-6">
      <PageHeader
        title="Bahan & Stok"
        description="Saldo setiap barang dihitung dari kartu stok. Klik barang untuk melihat kartu stoknya."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <KopiUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />
            {mayCreate && !creating ? (
              <button type="button" className={buttonClass.primary} onClick={() => setCreating(true)}>
                Bahan baru
              </button>
            ) : null}
          </div>
        }
      />
      {creating ? (
        <Panel title="Barang baru">
          <ItemForm businessUnitId={unitId} onCancel={() => setCreating(false)} onSaved={(item) => router.push(`/kopi/items/${item.id}`)} />
        </Panel>
      ) : null}
      {stock.error ? <ErrorBanner message={describeKopiError(stock.error)} /> : null}
      {stock.loading && !stock.data ? <LoadingState /> : null}
      {stock.data && rows.length === 0 ? <EmptyState>Belum ada barang aktif.</EmptyState> : null}
      {rows.length > 0 ? (
        <Panel>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase text-slate-400">
                <tr>
                  <th scope="col" className="py-2 pr-3">Barang</th>
                  <th scope="col" className="py-2 pr-3">Jenis</th>
                  <th scope="col" className="py-2 pr-3 text-right">Stok</th>
                  <th scope="col" className="py-2 pr-3 text-right">Minimum</th>
                  {showCosts ? (
                    <>
                      <th scope="col" className="py-2 pr-3 text-right">Biaya rata-rata</th>
                      <th scope="col" className="py-2 pr-3 text-right">Nilai</th>
                    </>
                  ) : null}
                  <th scope="col" className="py-2">Tanda</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {rows.map((row) => (
                  <tr key={row.item_id} data-testid="kopi-stock-row" data-item-id={row.item_id}>
                    <td className="py-2 pr-3">
                      <Link href={`/kopi/items/${row.item_id}`} className="font-medium text-white hover:text-violet-200">
                        {visibleText(row.name)}
                      </Link>
                      <span className="block text-xs text-slate-500">{visibleText(row.code)}</span>
                    </td>
                    <td className="py-2 pr-3 text-slate-300">{labelOf(ITEM_KIND_LABELS, row.kind)}</td>
                    <td className="py-2 pr-3 text-right tabular-nums text-slate-100">{formatQuantity(row.on_hand, row.base_unit)}</td>
                    <td className="py-2 pr-3 text-right tabular-nums text-slate-400">{formatQuantity(row.min_stock, row.base_unit)}</td>
                    {showCosts ? (
                      <>
                        <td className="py-2 pr-3 text-right tabular-nums text-slate-300">{formatUnitCost(row.avg_cost)}</td>
                        <td className="py-2 pr-3 text-right tabular-nums text-slate-300">{formatValue(row.value)}</td>
                      </>
                    ) : null}
                    <td className="py-2">
                      <div className="flex flex-wrap gap-1">
                        {row.negative ? <Chip tone="danger">Negatif</Chip> : null}
                        {row.below_min && !row.negative ? <Chip tone="warning">Di bawah minimum</Chip> : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      ) : null}
    </div>
  );
}
