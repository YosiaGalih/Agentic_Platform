'use client';

import { useMemo } from 'react';

import { AGE_BUCKET_LABELS, AGE_BUCKETS, describeClientError, formatDate, formatRupiah } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import type { ReceivablesReport } from '@/lib/types';

import { EmptyState, ErrorBanner, LoadingState, Panel } from '../ui';
import { ReportCsvButton } from './ReportCsvButton';

const PATH = '/api/v1/client-reports/receivables';

/**
 * Receivables as of today (Jakarta): issued invoices that still ask for money, aged from their due date, with
 * totals per age and per client. Every figure is the API's; the page adds nothing up.
 */
export function ReceivablesReportPanel({ unitId }: { unitId: string }) {
  const query = useMemo(() => ({ business_unit_id: unitId }), [unitId]);
  const report = useApiResource<ReceivablesReport>(PATH, query);
  const data = report.data;
  return (
    <Panel title="Piutang" actions={<ReportCsvButton label="Unduh CSV piutang" path={PATH} query={query} fallbackName="piutang.csv" />}>
      {report.error ? <ErrorBanner message={describeClientError(report.error)} /> : null}
      {report.loading ? <LoadingState label="Memuat piutang…" /> : null}
      {data ? (
        <div className="space-y-4">
          <p className="text-xs text-slate-400">{`Per ${formatDate(data.as_of)}`}</p>
          <dl className="grid gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {AGE_BUCKETS.map((bucket) => (
              <div key={bucket} className="rounded-lg border border-white/10 px-3 py-2">
                <dt className="text-xs text-slate-400">{AGE_BUCKET_LABELS[bucket]}</dt>
                <dd className="text-sm font-medium text-slate-100">{formatRupiah(data.totals[bucket])}</dd>
              </div>
            ))}
            <div className="rounded-lg border border-violet-400/30 px-3 py-2" data-testid="receivables-total">
              <dt className="text-xs text-slate-400">Total piutang</dt>
              <dd className="text-sm font-semibold text-white">{formatRupiah(data.totals.ALL)}</dd>
            </div>
          </dl>
          {data.rows.length === 0 ? (
            <EmptyState>Tidak ada piutang.</EmptyState>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-xs uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="py-1 pr-3">Invoice</th>
                    <th className="py-1 pr-3">Klien</th>
                    <th className="py-1 pr-3">Jatuh tempo</th>
                    <th className="py-1 pr-3">Umur</th>
                    <th className="py-1 text-right">Sisa tagihan</th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row) => (
                    <tr key={row.invoice_id} data-testid="receivable-row" className="border-t border-white/5">
                      <td className="py-1 pr-3">{visibleText(row.number)}</td>
                      <td className="py-1 pr-3">{visibleText(row.client.display_name)}</td>
                      <td className="py-1 pr-3">{`${formatDate(row.due_on)}${row.days_overdue > 0 ? ` (${row.days_overdue} hari lewat)` : ''}`}</td>
                      <td className="py-1 pr-3">{AGE_BUCKET_LABELS[row.bucket] ?? visibleText(row.bucket)}</td>
                      <td className="py-1 text-right tabular-nums">{formatRupiah(row.outstanding)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {data.clients.length > 0 ? (
            <div>
              <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-400">Per klien</h3>
              <ul className="space-y-1 text-sm">
                {data.clients.map((client) => (
                  <li key={client.id} className="flex justify-between gap-3">
                    <span>{visibleText(client.display_name)}</span>
                    <span className="tabular-nums">{formatRupiah(client.outstanding)}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}
    </Panel>
  );
}
