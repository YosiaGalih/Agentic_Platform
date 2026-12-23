'use client';

import { useState } from 'react';

import { downloadFile } from '@/lib/clientMoney';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, differenceText, formatValue } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiPeriodReport } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, LoadingState, Panel } from '../ui';
import { GrossProfitNote, moneyCells, ProductTable, StatusChip, SummaryFacts, Table } from './ReportParts';

/**
 * The sales of a period of at most 366 days (DESIGN section 5.8): by day, each with its Sementara or Final badge,
 * by product and the marketplace payouts recorded in it, with the CSV of the same period. Every figure is the
 * API's.
 */
export function PeriodReport({ businessUnitId, start, end }: { businessUnitId: string; start: string; end: string }) {
  const query = { business_unit_id: businessUnitId, from: start, to: end };
  const report = useApiResource<KopiPeriodReport>('/api/v1/kopi/reports/period', query);
  const [downloadError, setDownloadError] = useState<unknown>(undefined);
  const [busy, setBusy] = useState(false);

  async function download() {
    setBusy(true);
    setDownloadError(undefined);
    try {
      await downloadFile('/api/v1/kopi/reports/period.csv', query, 'kopi-laporan-periode.csv');
    } catch (caught) {
      setDownloadError(caught);
    } finally {
      setBusy(false);
    }
  }

  if (report.error) return <ErrorBanner message={describeKopiError(report.error)} />;
  const data = report.data;
  if (!data) return <LoadingState />;
  return (
    <div className="space-y-6">
      <Panel
        title={`Laporan ${data.start} – ${data.end}`}
        titleId="kopi-period-title"
        actions={
          <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void download()}>
            {busy ? 'Mengunduh…' : 'Unduh CSV'}
          </button>
        }
      >
        {downloadError ? <ErrorBanner message={describeKopiError(downloadError)} /> : null}
        <SummaryFacts summary={data.summary} />
      </Panel>
      <Panel title="Per hari">
        {data.by_day.length === 0 ? (
          <EmptyState>Belum ada penjualan di periode ini.</EmptyState>
        ) : (
          <>
            <Table head={['Tanggal', 'Status', 'Pesanan', 'Bersih', 'Potongan platform', 'HPP', 'Laba kotor']}>
              {data.by_day.map((day) => (
                <tr key={day.business_date} className="border-t border-white/5" data-testid="kopi-report-day">
                  <td className="py-1 pr-3 text-white">{day.business_date}</td>
                  <td className="py-1 pr-3">
                    <StatusChip status={day.status} />
                  </td>
                  <td className="py-1 pr-3">{day.order_count}</td>
                  {moneyCells(day).map((value, index) => (
                    <td key={index} className="py-1 pr-3">
                      {value}
                    </td>
                  ))}
                </tr>
              ))}
            </Table>
            <GrossProfitNote />
          </>
        )}
      </Panel>
      <Panel title="Per produk">
        <ProductTable products={data.by_product} />
      </Panel>
      <Panel title="Pencairan marketplace">
        {data.payouts.length === 0 ? (
          <EmptyState>Belum ada pencairan di periode ini.</EmptyState>
        ) : (
          <ul className="space-y-1 text-sm" data-testid="kopi-report-payouts">
            {data.payouts.map((payout) => (
              <li key={`${payout.channel_code}-${payout.period_start}`}>
                {`${visibleText(payout.channel_name)} · ${payout.period_start} – ${payout.period_end} · masuk ${formatValue(payout.amount)} · harapan ${formatValue(payout.expected)} · ${differenceText(payout.difference)}`}
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
