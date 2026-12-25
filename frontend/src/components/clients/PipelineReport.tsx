'use client';

import { useMemo } from 'react';

import { label } from '@/lib/assetFormat';
import { formatMonth, formatRupiah, QUOTE_STATUS_LABELS } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import type { PipelineReport } from '@/lib/types';

import { EmptyState, ErrorBanner, LoadingState, Panel } from '../ui';
import { ReportCsvButton, reportErrorText } from './ReportCsvButton';

const PATH = '/api/v1/client-reports/quote-pipeline';

/** Quotes per month and status: how many and their total, as the API counts them. */
export function PipelineReportPanel({ unitId, from, to }: { unitId: string; from: string; to: string }) {
  const query = useMemo(() => ({ business_unit_id: unitId, from, to }), [unitId, from, to]);
  const report = useApiResource<PipelineReport>(PATH, query);
  const data = report.data;
  return (
    <Panel title="Pipeline penawaran" actions={<ReportCsvButton label="Unduh CSV pipeline" path={PATH} query={query} fallbackName={`pipeline-${from}-${to}.csv`} />}>
      {report.error ? <ErrorBanner message={reportErrorText(report.error)} /> : null}
      {report.loading ? <LoadingState label="Memuat pipeline…" /> : null}
      {data && data.rows.length === 0 ? <EmptyState>Belum ada penawaran pada rentang ini.</EmptyState> : null}
      {data && data.rows.length > 0 ? (
        <table className="w-full text-left text-sm">
          <thead className="text-xs uppercase tracking-wide text-slate-400">
            <tr>
              <th className="py-1 pr-3">Bulan</th>
              <th className="py-1 pr-3">Status</th>
              <th className="py-1 pr-3 text-right">Jumlah</th>
              <th className="py-1 text-right">Total</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((row) => (
              <tr key={`${row.month}:${row.status}`} data-testid="pipeline-row" className="border-t border-white/5">
                <td className="py-1 pr-3">{formatMonth(row.month)}</td>
                <td className="py-1 pr-3">{visibleText(label(QUOTE_STATUS_LABELS, row.status))}</td>
                <td className="py-1 pr-3 text-right tabular-nums">{row.count}</td>
                <td className="py-1 text-right tabular-nums">{formatRupiah(row.total)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </Panel>
  );
}
