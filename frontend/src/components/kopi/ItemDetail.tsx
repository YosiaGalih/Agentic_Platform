'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import {
  BASE_UNIT_LABELS,
  describeKopiError,
  formatQuantity,
  formatUnitCost,
  formatValue,
  ITEM_KIND_LABELS,
  labelOf,
  RECORD_STATUS_LABELS,
} from '@/lib/kopiFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiItem, KopiRecipe, KopiStockRow } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { ItemForm } from './ItemForm';
import { useKopiUnit } from './KopiUnit';
import { RecipeCost } from './RecipeCost';
import { RecipeEditor } from './RecipeEditor';
import { StockCard } from './StockCard';

const PRODUCED = new Set(['BAHAN_OLAHAN', 'PRODUK_JADI']);

/**
 * One item: its balance, its stock card and, for a produced item (BAHAN_OLAHAN or a STOK product's PRODUK_JADI),
 * its production recipe versions. Values and the HPP exist only for kopi.costs.read.
 */
export function ItemDetail({ itemId }: { itemId: string }) {
  const me = useMe();
  const { unitId: anyUnit } = useKopiUnit(PERMISSIONS.kopiCatalogRead);
  const valid = isUuid(itemId);
  const [editing, setEditing] = useState(false);
  const [archiveError, setArchiveError] = useState<unknown>(undefined);
  const items = useApiResource<{ items: KopiItem[] }>(anyUnit && valid ? '/api/v1/kopi/items' : null);
  const item = items.data?.items.find((entry) => entry.id === itemId) ?? null;
  const unitId = item?.business_unit_id ?? null;
  const stock = useApiResource<{ items: KopiStockRow[] }>(unitId ? '/api/v1/kopi/stock' : null, { business_unit_id: unitId ?? undefined });
  const produced = item !== null && PRODUCED.has(item.kind);
  const recipes = useApiResource<{ items: KopiRecipe[] }>(produced ? `/api/v1/kopi/items/${itemId}/recipes` : null);

  if (!anyUnit) {
    return <Forbidden message="Halaman barang terbuka bagi peran yang dapat melihat katalog KOPI BUKA TUTUP." />;
  }
  if (!valid) {
    return <EmptyState>Barang tidak ditemukan.</EmptyState>;
  }
  if (items.error) {
    return <ErrorBanner message={describeKopiError(items.error)} />;
  }
  if (!items.data) {
    return <LoadingState />;
  }
  if (!item) {
    return <EmptyState>Barang tidak ditemukan.</EmptyState>;
  }
  const manage = canKopi(me, PERMISSIONS.kopiCatalogManage, item.business_unit_id);
  const costs = canKopi(me, PERMISSIONS.kopiCostsRead, item.business_unit_id);
  const row = stock.data?.items.find((entry) => entry.item_id === item.id) ?? null;
  const versions = [...(recipes.data?.items ?? [])].sort((a, b) => b.version_number - a.version_number);
  const active = versions.find((recipe) => recipe.status === 'ACTIVE') ?? null;
  const draft = versions.find((recipe) => recipe.status === 'DRAFT') ?? null;
  const unitItems = items.data.items.filter((entry) => entry.business_unit_id === item.business_unit_id && entry.id !== item.id);
  const createPath = `/api/v1/kopi/items/${item.id}/recipes`;

  async function archive() {
    if (!item) return;
    setArchiveError(undefined);
    try {
      await api.patch<KopiItem>(`/api/v1/kopi/items/${item.id}`, { expected_version: item.version, status: 'ARCHIVED' });
      items.reload();
    } catch (caught) {
      setArchiveError(caught);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(item.name)}
        description={`${visibleText(item.code)} · ${labelOf(ITEM_KIND_LABELS, item.kind)} · ${labelOf(BASE_UNIT_LABELS, item.base_unit)}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone={item.status === 'ACTIVE' ? 'success' : 'neutral'}>{labelOf(RECORD_STATUS_LABELS, item.status)}</Chip>
            {manage && !editing && item.kind !== 'PRODUK_JADI' ? (
              <button type="button" className={buttonClass.secondary} onClick={() => setEditing(true)}>
                Ubah barang
              </button>
            ) : null}
            {manage && item.status === 'ACTIVE' && item.kind !== 'PRODUK_JADI' ? (
              <button type="button" className={buttonClass.danger} onClick={() => void archive()}>
                Arsipkan barang
              </button>
            ) : null}
          </div>
        }
      />
      {archiveError ? <ErrorBanner message={describeKopiError(archiveError)} /> : null}
      {editing ? (
        <Panel title="Ubah barang">
          <ItemForm
            businessUnitId={item.business_unit_id}
            item={item}
            onCancel={() => setEditing(false)}
            onSaved={() => {
              setEditing(false);
              items.reload();
              stock.reload();
            }}
          />
        </Panel>
      ) : null}
      <Panel title="Saldo">
        {row ? (
          <dl className="grid gap-3 text-sm sm:grid-cols-4" data-testid="kopi-item-balance">
            <div>
              <dt className="text-slate-400">Stok</dt>
              <dd className="text-lg font-semibold tabular-nums text-white">{formatQuantity(row.on_hand, row.base_unit)}</dd>
            </div>
            <div>
              <dt className="text-slate-400">Minimum</dt>
              <dd className="tabular-nums">{formatQuantity(row.min_stock, row.base_unit)}</dd>
            </div>
            {costs ? (
              <>
                <div>
                  <dt className="text-slate-400">Biaya rata-rata</dt>
                  <dd className="tabular-nums">{formatUnitCost(row.avg_cost)}</dd>
                </div>
                <div>
                  <dt className="text-slate-400">Nilai</dt>
                  <dd className="tabular-nums">{formatValue(row.value)}</dd>
                </div>
              </>
            ) : null}
          </dl>
        ) : (
          <p className="text-sm text-slate-400">{item.status === 'ACTIVE' ? 'Memuat saldo…' : 'Barang diarsipkan; saldo tidak ditampilkan.'}</p>
        )}
        {item.purchase_unit_name && item.purchase_factor ? (
          <p className="mt-2 text-xs text-slate-400">{`1 ${visibleText(item.purchase_unit_name)} = ${formatQuantity(item.purchase_factor, item.base_unit)}`}</p>
        ) : null}
      </Panel>
      {produced ? (
        <Panel title="Resep produksi">
          {recipes.error ? <ErrorBanner message={describeKopiError(recipes.error)} /> : null}
          {!recipes.data ? <LoadingState /> : null}
          {recipes.data ? (
            <div className="space-y-6">
              {active ? (
                <RecipeEditor
                  key={`${active.id}:${active.version}`}
                  recipe={active}
                  items={unitItems}
                  canManage={manage && draft === null}
                  createPath={createPath}
                  purpose="PRODUKSI"
                  outputUnit={item.base_unit}
                  onChanged={() => recipes.reload()}
                />
              ) : null}
              {draft ? (
                <RecipeEditor
                  key={`${draft.id}:${draft.version}`}
                  recipe={draft}
                  items={unitItems}
                  canManage={manage}
                  createPath={createPath}
                  purpose="PRODUKSI"
                  outputUnit={item.base_unit}
                  onChanged={() => recipes.reload()}
                />
              ) : null}
              {!active && !draft ? (
                manage ? (
                  <RecipeEditor recipe={null} items={unitItems} canManage createPath={createPath} purpose="PRODUKSI" outputUnit={item.base_unit} onChanged={() => recipes.reload()} />
                ) : (
                  <EmptyState>Belum ada resep produksi aktif.</EmptyState>
                )
              ) : null}
              {costs && (active ?? draft) ? <RecipeCost key={(active ?? draft)?.id} recipeId={(active ?? draft)?.id ?? ''} items={unitItems} /> : null}
            </div>
          ) : null}
        </Panel>
      ) : null}
      <Panel title="Kartu stok">
        <StockCard item={item} showCosts={costs} />
      </Panel>
    </div>
  );
}
