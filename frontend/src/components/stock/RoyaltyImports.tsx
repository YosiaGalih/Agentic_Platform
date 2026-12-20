'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { canImportRoyalties, PERMISSIONS } from '@/lib/permissions';
import { describeRoyaltyError, IMPORT_KIND_LABELS, IMPORT_STATUS_LABELS, IMPORT_STATUS_TONES } from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { platformLabel } from '@/lib/stockFormat';
import { IMPORT_STATUSES, type RoyaltyImport } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { ImportUpload } from './ImportUpload';
import { ManualEntry } from './ManualEntry';
import { StockUnitSelect, useStockUnit } from './StockUnit';

function ImportRow({ entry }: { entry: RoyaltyImport }) {
  const counts = entry.line_counts;
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 px-4 py-3" data-testid="import-row">
      <div className="min-w-0 space-y-1">
        <Link href={`/stock/royalties/${entry.id}`} className="font-medium text-violet-200 hover:underline">
          {entry.original_filename ? visibleText(entry.original_filename) : label(IMPORT_KIND_LABELS, entry.kind)}
        </Link>
        <p className="text-xs text-slate-400">
          {platformLabel(entry.platform_key)} · {label(IMPORT_KIND_LABELS, entry.kind)} · {visibleText(entry.created_by.display_name)},{' '}
          {formatDateTime(entry.created_at)}
        </p>
        <p className="text-xs text-slate-400">
          OK {counts.OK ?? 0} · Error {counts.ERROR ?? 0} · Duplikat {counts.DUPLICATE ?? 0} · Dilewati {counts.SKIPPED ?? 0}
        </p>
      </div>
      <Chip tone={tone(IMPORT_STATUS_TONES, entry.status)}>{visibleText(label(IMPORT_STATUS_LABELS, entry.status))}</Chip>
    </li>
  );
}

/**
 * `/stock/royalties` (DESIGN section 12): the imports of a STOCK_VIDEO unit, newest first, and for holders of
 * `stock.royalties.import` the CSV upload with its mapping editor and the manual form. Posting, void and line
 * matching happen on each import's page; the API authorizes every step again.
 */
export function RoyaltyImports() {
  const me = useMe();
  const { units, unitId, setUnitId } = useStockUnit(PERMISSIONS.stockRoyaltiesRead);
  const [statusFilter, setStatusFilter] = useState('');
  const [manual, setManual] = useState(false);
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, status: statusFilter || undefined, limit: 50 }), [unitId, statusFilter]);
  const list = usePaginatedList<RoyaltyImport>(unitId ? '/api/v1/stock/royalties/imports' : null, query);

  if (!me) {
    return <LoadingState label="Memuat…" />;
  }
  if (!unitId) {
    return (
      <>
        <PageHeader title="Royalti" />
        <Forbidden message="Anda belum memiliki akses royalti di unit Stock Video mana pun." />
      </>
    );
  }
  const canImport = canImportRoyalties(me, unitId);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Royalti"
        description="Impor laporan penjualan marketplace ke pratinjau, ajukan posting, lalu orang lain (Finance atau Owner) menyetujuinya dengan verifikasi MFA. Baris yang diposting dicocokkan ke pengajuan yang diterima."
        actions={<StockUnitSelect id="royalty-unit" units={units} unitId={unitId} onChange={setUnitId} />}
      />
      {canImport ? (
        <Panel title="Impor laporan CSV" titleId="royalty-upload-heading">
          <ImportUpload key={unitId} businessUnitId={unitId} />
        </Panel>
      ) : null}
      {canImport ? (
        manual ? (
          <Panel
            title="Input manual"
            titleId="royalty-manual-heading"
            actions={
              <button type="button" className={buttonClass.ghost} onClick={() => setManual(false)}>
                Tutup
              </button>
            }
          >
            <ManualEntry key={unitId} businessUnitId={unitId} />
          </Panel>
        ) : (
          <button type="button" className={buttonClass.secondary} onClick={() => setManual(true)}>
            Input baris manual…
          </button>
        )
      ) : null}
      <Panel
        title="Daftar impor"
        titleId="royalty-imports-heading"
        actions={
          <>
            <label htmlFor="royalty-status" className="sr-only">
              Status impor
            </label>
            <select id="royalty-status" className={`${inputClass} w-48`} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="">Semua status</option>
              {IMPORT_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {IMPORT_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </>
        }
      >
        {list.error ? <ErrorBanner message={describeRoyaltyError(list.error)} /> : null}
        {list.loading ? <LoadingState label="Memuat impor…" /> : null}
        {!list.loading && !list.error && list.items.length === 0 ? <EmptyState>Belum ada impor royalti.</EmptyState> : null}
        {list.items.length > 0 ? (
          <ul className="divide-y divide-white/5 rounded-lg border border-white/10">
            {list.items.map((entry) => (
              <ImportRow key={entry.id} entry={entry} />
            ))}
          </ul>
        ) : null}
        {list.nextCursor ? (
          <button type="button" className={`${buttonClass.secondary} mt-3`} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
            {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
          </button>
        ) : null}
        {list.loadMoreError ? <ErrorBanner message={describeRoyaltyError(list.loadMoreError)} /> : null}
      </Panel>
    </div>
  );
}
