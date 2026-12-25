'use client';

import Link from 'next/link';
import { useId, useMemo, useState } from 'react';

import { apiGetDownload, fieldErrorFor } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { saveBlob } from '@/lib/media';
import { PERMISSIONS } from '@/lib/permissions';
import { defaultReportRange, describeRoyaltyError, formatMoney, REPORT_GROUP_LABELS, royaltyFieldErrorText } from '@/lib/royaltyFormat';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { REPORT_GROUPS, type ReportGroup, type StockReport, type StockReportRow } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, Forbidden, inputClass, labelClass, LoadingState, PageHeader, Panel } from '../ui';
import { StockUnitSelect, useStockUnit } from './StockUnit';

const REPORT = '/api/v1/stock/reports/performance';
const CELL = 'px-3 py-2 text-right tabular-nums';

const GROUP_COLUMN: Record<ReportGroup, string> = {
  month: 'Bulan',
  platform: 'Marketplace',
  item: 'Item',
  category: 'Kategori',
};

function RowLabel({ row, groupBy }: { row: StockReportRow; groupBy: ReportGroup }) {
  // Only an item row whose key is a UUID links to the item; unmatched lines (null key) have no page.
  if (groupBy === 'item' && row.key !== null && isUuid(row.key)) {
    return (
      <Link href={`/stock/items/${row.key}`} className="text-violet-200 hover:underline">
        {visibleText(row.label)}
      </Link>
    );
  }
  return <>{visibleText(row.label)}</>;
}

/** The report rows: one per group and currency, amounts as the API's decimal strings, never added up here. */
export function PerformanceTable({ rows, groupBy }: { rows: StockReportRow[]; groupBy: ReportGroup }) {
  if (rows.length === 0) {
    return <EmptyState>Belum ada royalti terposting pada rentang ini.</EmptyState>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm text-slate-200">
        <thead className="text-xs uppercase tracking-wide text-slate-400">
          <tr>
            <th scope="col" className="px-3 py-2 text-left">
              {GROUP_COLUMN[groupBy]}
            </th>
            <th scope="col" className="px-3 py-2 text-left">
              Mata uang
            </th>
            <th scope="col" className="px-3 py-2 text-right">
              Bruto
            </th>
            <th scope="col" className="px-3 py-2 text-right">
              Potongan
            </th>
            <th scope="col" className="px-3 py-2 text-right">
              Neto
            </th>
            <th scope="col" className="px-3 py-2 text-right">
              Unit
            </th>
            <th scope="col" className="px-3 py-2 text-right">
              Baris
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/10">
          {rows.map((row, index) => (
            <tr key={`${row.key ?? ''}:${row.currency}:${index}`} data-testid="report-row">
              <td className="px-3 py-2" data-testid="report-label">
                <RowLabel row={row} groupBy={groupBy} />
              </td>
              <td className="px-3 py-2" data-testid="report-currency">
                {visibleText(row.currency)}
              </td>
              <td className={CELL} data-testid="report-gross">
                {formatMoney(row.gross, row.currency)}
              </td>
              <td className={CELL} data-testid="report-withholding">
                {formatMoney(row.withholding, row.currency)}
              </td>
              <td className={CELL} data-testid="report-net">
                {formatMoney(row.net, row.currency)}
              </td>
              <td className={CELL} data-testid="report-units">
                {row.units}
              </td>
              <td className={CELL} data-testid="report-lines">
                {row.lines}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * `/stock/reports` (DESIGN section 12): posted royalties of a STOCK_VIDEO unit per month, marketplace, item or
 * category, per currency, for a range of months (the last twelve first), with the same report as CSV. The API
 * computes every sum; the page shows them as they come and decides nothing.
 */
export function PerformanceReport() {
  const me = useMe();
  const base = useId();
  const { units, unitId, setUnitId } = useStockUnit(PERMISSIONS.stockRoyaltiesRead);
  const [initial] = useState(() => defaultReportRange(new Date()));
  const [draft, setDraft] = useState(initial);
  const [range, setRange] = useState(initial);
  const [groupBy, setGroupBy] = useState<ReportGroup>('month');
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<unknown>(undefined);
  const query = useMemo(
    () => ({ business_unit_id: unitId ?? undefined, group_by: groupBy, from: range.from, to: range.to }),
    [unitId, groupBy, range],
  );
  const resource = useApiResource<StockReport>(unitId ? REPORT : null, query);

  if (!me) {
    return <LoadingState label="Memuat…" />;
  }
  if (!unitId) {
    return (
      <>
        <PageHeader title="Laporan performa" />
        <Forbidden message="Anda belum memiliki akses royalti di unit Stock Video mana pun." />
      </>
    );
  }

  const fromError = royaltyFieldErrorText(fieldErrorFor(resource.error, 'from'));
  const toError = royaltyFieldErrorText(fieldErrorFor(resource.error, 'to'));

  async function download() {
    setDownloading(true);
    setDownloadError(undefined);
    try {
      const { blob, filename } = await apiGetDownload(REPORT, { ...query, format: 'csv' }, `performa-${groupBy}.csv`);
      saveBlob(blob, filename);
    } catch (caught) {
      setDownloadError(caught);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Laporan performa"
        description="Royalti yang sudah diposting, per bulan penjualan, marketplace, item atau kategori. Impor yang di-void tidak dihitung."
        actions={<StockUnitSelect id="report-unit" units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <Panel title="Rentang dan kelompok" titleId="report-filter-heading">
        <form
          className="grid gap-3 md:grid-cols-4 md:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            setRange(draft);
          }}
        >
          <div>
            <label htmlFor={`${base}-from`} className={labelClass}>
              Dari bulan
            </label>
            <input
              id={`${base}-from`}
              type="month"
              className={inputClass}
              value={draft.from}
              placeholder="2026-01"
              onChange={(event) => setDraft((value) => ({ ...value, from: event.target.value }))}
              aria-invalid={fromError ? true : undefined}
              aria-describedby={fromError ? `${base}-from-error` : undefined}
            />
            {fromError ? (
              <p id={`${base}-from-error`} className="mt-1 text-xs text-rose-300">
                {fromError}
              </p>
            ) : null}
          </div>
          <div>
            <label htmlFor={`${base}-to`} className={labelClass}>
              Sampai bulan
            </label>
            <input
              id={`${base}-to`}
              type="month"
              className={inputClass}
              value={draft.to}
              placeholder="2026-12"
              onChange={(event) => setDraft((value) => ({ ...value, to: event.target.value }))}
              aria-invalid={toError ? true : undefined}
              aria-describedby={toError ? `${base}-to-error` : undefined}
            />
            {toError ? (
              <p id={`${base}-to-error`} className="mt-1 text-xs text-rose-300">
                {toError}
              </p>
            ) : null}
          </div>
          <div>
            <label htmlFor={`${base}-group`} className={labelClass}>
              Kelompokkan
            </label>
            <select id={`${base}-group`} className={inputClass} value={groupBy} onChange={(event) => setGroupBy(event.target.value as ReportGroup)}>
              {REPORT_GROUPS.map((group) => (
                <option key={group} value={group}>
                  {REPORT_GROUP_LABELS[group]}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="submit" className={buttonClass.primary}>
              Tampilkan
            </button>
            <button
              type="button"
              className={buttonClass.secondary}
              onClick={() => void download()}
              disabled={downloading || resource.loading || Boolean(resource.error)}
            >
              Unduh CSV
            </button>
          </div>
        </form>
      </Panel>
      {downloadError ? <ErrorBanner message={describeRoyaltyError(downloadError)} /> : null}
      <Panel title="Hasil" titleId="report-result-heading">
        {resource.error ? (
          fromError || toError ? (
            <p className="text-sm text-slate-400">Perbaiki rentang bulan lalu tampilkan lagi.</p>
          ) : (
            <ErrorBanner message={describeRoyaltyError(resource.error)} />
          )
        ) : resource.data ? (
          <div className="space-y-3">
            <PerformanceTable rows={resource.data.rows} groupBy={resource.data.group_by} />
            <p className="text-xs text-slate-400">Angka dijumlahkan per mata uang dan tidak dikonversi.</p>
          </div>
        ) : (
          <LoadingState label="Memuat laporan…" />
        )}
      </Panel>
    </div>
  );
}
