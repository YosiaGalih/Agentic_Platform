'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { formatDuration, label } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { describeStockError, ITEM_STATUS_LABELS, ORIGIN_LABELS } from '@/lib/stockFormat';
import { ITEM_STATUSES, type StockItem, type StockItemStatus } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { StockUnitSelect, useStockUnit } from './StockUnit';

function ItemRow({ item }: { item: StockItem }) {
  const facts = item.content.has_identifiable_people !== null;
  return (
    <li data-testid="item-row" data-item-id={item.id}>
      <Link
        href={`/stock/items/${item.id}`}
        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:border-violet-400/40 hover:bg-white/5"
      >
        <div className="min-w-0">
          <p className="truncate font-medium text-white" data-testid="item-title">
            {visibleText(item.asset_title)} · v{item.asset_version_number}
          </p>
          <p className="mt-1 text-xs text-slate-400">
            {visibleText(label(ORIGIN_LABELS, item.origin))} · {formatDuration(item.technical.duration_seconds)}
            {item.technical.width && item.technical.height ? ` · ${item.technical.width}×${item.technical.height}` : ''} ·
            diperbarui {formatDateTime(item.updated_at)}
          </p>
        </div>
        <div className="flex flex-wrap gap-1">
          {item.content.ai_generated ? <Chip tone="violet">AI</Chip> : null}
          <Chip tone={facts ? 'success' : 'warning'}>{facts ? 'Fakta terisi' : 'Fakta belum diisi'}</Chip>
          <Chip tone={item.current_metadata_version_id ? 'success' : 'warning'}>
            {item.current_metadata_version_id ? 'Metadata ada' : 'Belum ada metadata'}
          </Chip>
          <Chip tone={item.status === 'ARCHIVED' ? 'neutral' : 'info'}>
            <span data-testid="item-status">{visibleText(label(ITEM_STATUS_LABELS, item.status))}</span>
          </Chip>
        </div>
      </Link>
    </li>
  );
}

/** The stock catalogue of a STOCK_VIDEO unit; `ideaId` narrows it to one idea's items. */
export function ItemList({ ideaId }: { ideaId?: string }) {
  const { units, unitId, setUnitId } = useStockUnit(PERMISSIONS.stockRead);
  const [statusFilter, setStatusFilter] = useState<StockItemStatus | ''>('ACTIVE');
  const idea = ideaId && isUuid(ideaId) ? ideaId : undefined;
  const query = useMemo(
    () => ({ business_unit_id: unitId ?? undefined, status: statusFilter || undefined, idea_id: idea, limit: 50 }),
    [unitId, statusFilter, idea],
  );
  const list = usePaginatedList<StockItem>(unitId ? '/api/v1/stock/items' : null, query);

  if (!unitId) {
    return (
      <>
        <PageHeader title="Katalog item stock" />
        <Forbidden message="Anda belum memiliki akses Stock Video di unit bisnis mana pun." />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Katalog item stock"
        description="Setiap item adalah satu versi video yang bersih: upload terbaru, atau render yang disetujui. Buat item dari detail aset atau dari versi render yang disetujui."
        actions={<StockUnitSelect id="item-unit" units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <Panel
        title={idea ? 'Item dari satu ide' : 'Item'}
        titleId="item-list-heading"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {idea ? (
              <Link href="/stock/items" className={buttonClass.ghost}>
                Semua item
              </Link>
            ) : null}
            <label htmlFor="item-filter-status" className="sr-only">
              Filter status
            </label>
            <select
              id="item-filter-status"
              className={`${inputClass} w-40`}
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as StockItemStatus | '')}
            >
              <option value="">Semua status</option>
              {ITEM_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {ITEM_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {list.loading ? (
          <LoadingState label="Memuat item…" />
        ) : list.error ? (
          <ErrorBanner message={describeStockError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>Belum ada item stock. Buka aset video di Asset Library lalu pilih &quot;Jadikan item stock&quot;.</EmptyState>
        ) : (
          <>
            <ul className="space-y-2" data-testid="item-list">
              {list.items.map((item) => (
                <ItemRow key={item.id} item={item} />
              ))}
            </ul>
            {list.loadMoreError ? <ErrorBanner message={describeStockError(list.loadMoreError)} /> : null}
            {list.nextCursor ? (
              <div className="mt-4 flex justify-center">
                <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
                  {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
                </button>
              </div>
            ) : null}
          </>
        )}
      </Panel>
    </div>
  );
}
