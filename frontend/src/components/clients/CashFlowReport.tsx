'use client';

import { useMemo } from 'react';

import { formatMonth, formatRupiah } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import type { CashFlowFigures, CashFlowReport } from '@/lib/types';

import { ErrorBanner, LoadingState, Panel } from '../ui';
import { ReportCsvButton, reportErrorText } from './ReportCsvButton';

const PATH = '/api/v1/client-reports/cash-flow';

function Figures({ figures }: { figures: CashFlowFigures }) {
  return (
    <>
      <td className="py-1 pr-3 text-right tabular-nums">{formatRupiah(figures.cash_in)}</td>
      <td className="py-1 pr-3 text-right tabular-nums">{formatRupiah(figures.withholding)}</td>
      <td className="py-1 pr-3 text-right tabular-nums">{formatRupiah(figures.withholding_without_ref)}</td>
      <td className="py-1 pr-3 text-right tabular-nums">{formatRupiah(figures.refunds)}</td>
      <td className="py-1 text-right tabular-nums">{formatRupiah(figures.net)}</td>
    </>
  );
}

/**
 * Money in per month: cash of verified payments by the day received, PPh 23 withheld apart (and the part still
 * without a slip number), completed refunds, and net (cash minus refunds; may be negative). From the API.
 */
export function CashFlowReportPanel({ unitId, from, to }: { unitId: string; from: string; to: string }) {
  const query = useMemo(() => ({ business_unit_id: unitId, from, to }), [unitId, from, to]);
  const report = useApiResource<CashFlowReport>(PATH, query);
  const data = report.data;
  return (
    <Panel title="Uang masuk" actions={<ReportCsvButton label="Unduh CSV uang masuk" path={PATH} query={query} fallbackName={`uang-masuk-${from}-${to}.csv`} />}>
      {report.error ? <ErrorBanner message={reportErrorText(report.error)} /> : null}
      {report.loading ? <LoadingState label="Memuat uang masuk…" /> : null}
      {data ? (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="py-1 pr-3">Bulan</th>
                <th className="py-1 pr-3 text-right">Uang diterima</th>
                <th className="py-1 pr-3 text-right">PPh 23 dipotong</th>
                <th className="py-1 pr-3 text-right">PPh 23 tanpa bukti potong</th>
                <th className="py-1 pr-3 text-right">Refund</th>
                <th className="py-1 text-right">Bersih</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={row.month} data-testid="cash-flow-row" className="border-t border-white/5">
                  <td className="py-1 pr-3">{formatMonth(row.month)}</td>
                  <Figures figures={row} />
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr data-testid="cash-flow-total" className="border-t border-white/20 font-semibold text-white">
                <td className="py-1 pr-3">Total</td>
                <Figures figures={data.totals} />
              </tr>
            </tfoot>
          </table>
        </div>
      ) : null}
    </Panel>
  );
}
