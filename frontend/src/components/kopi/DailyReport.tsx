'use client';

import Link from 'next/link';

import { useApiResource } from '@/lib/hooks';
import { BASE_UNIT_LABELS, CASH_KIND_LABELS, CASH_STATUS_LABELS, describeKopiError, differenceText, formatQuantity, formatValue, labelOf, PAYMENT_METHOD_LABELS } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiDailyReport, KopiReportList, KopiReportMethod, KopiReportStockLevel } from '@/lib/types';

import { CopyText } from '../CopyText';
import { EmptyState, ErrorBanner, LoadingState, Panel, UntrustedText } from '../ui';
import { GrossProfitNote, moneyCells, ProductTable, StatusChip, SummaryFacts, Table } from './ReportParts';

const WASTE_SOURCES = { WASTE: 'Pemborosan', ORDER_CANCEL: 'Pesanan batal' } as const;

function payoutText(method: KopiReportMethod): string {
  if (method.method !== 'MARKETPLACE') return '';
  return method.verified_by_payout ? 'Sudah ada pencairan yang mencakup tanggal ini' : 'Belum ada pencairan yang mencakup tanggal ini';
}

/** Said under a list the API cut at its row limit (M3 review I-4): the totals are complete, the list is not. */
function Truncated({ data, list }: { data: KopiDailyReport; list: KopiReportList }) {
  if (!data.truncated.includes(list)) return null;
  return (
    <p className="mt-2 text-xs text-amber-200" data-testid={`kopi-report-truncated-${list}`}>
      Hanya 200 baris pertama yang ditampilkan; jumlah di ringkasan dan per metode tetap lengkap.
    </p>
  );
}

function StockLevels({ levels, testId, empty }: { levels: KopiReportStockLevel[]; testId: string; empty: string }) {
  if (levels.length === 0) return <p className="text-sm text-slate-400" data-testid={testId}>{empty}</p>;
  return (
    <ul className="space-y-1 text-sm" data-testid={testId}>
      {levels.map((level) => (
        <li key={level.item_code}>
          {`${visibleText(level.item_name)} · ${formatQuantity(level.on_hand, labelOf(BASE_UNIT_LABELS, level.base_unit))} (minimum ${formatQuantity(level.min_stock, labelOf(BASE_UNIT_LABELS, level.base_unit))})`}
        </li>
      ))}
    </ul>
  );
}

/**
 * The daily report of one business date (DESIGN section 5.8): Sementara until the day is closed, then Final and
 * never changing. Every figure, difference and stock level is the API's; gross profit carries its note
 * wherever it shows.
 */
export function DailyReport({ businessUnitId, businessDate }: { businessUnitId: string; businessDate: string }) {
  const report = useApiResource<KopiDailyReport>(`/api/v1/kopi/reports/daily/${businessDate}`, { business_unit_id: businessUnitId });
  if (report.error) return <ErrorBanner message={describeKopiError(report.error)} />;
  const data = report.data;
  if (!data) return <LoadingState />;
  return (
    <div className="space-y-6">
      <Panel title={`Laporan harian ${data.business_date}`} titleId="kopi-daily-title" actions={<StatusChip status={data.status} testId="kopi-report-status" />}>
        {data.status === 'provisional' ? <p className="mb-3 text-xs text-amber-200">Sementara: hari usaha ini belum ditutup, angkanya masih bisa berubah.</p> : null}
        <SummaryFacts summary={data.summary} />
      </Panel>
      <Panel title="Ringkasan kalimat" titleId="kopi-daily-text-title" className="space-y-3">
        <UntrustedText text={data.summary_text} />
        <CopyText text={data.summary_text} done="Teks disalin. Periksa dulu sebelum dibagikan." />
      </Panel>
      <Panel title="Per produk">
        <ProductTable products={data.by_product} />
      </Panel>
      <Panel title="Per kanal">
        {data.by_channel.length === 0 ? (
          <EmptyState>Belum ada penjualan.</EmptyState>
        ) : (
          <>
            <Table head={['Kanal', 'Pesanan', 'Bersih', 'Potongan platform', 'HPP', 'Laba kotor']}>
              {data.by_channel.map((channel) => (
                <tr key={channel.channel_code} className="border-t border-white/5">
                  <td className="py-1 pr-3 text-white">{visibleText(channel.channel_name)}</td>
                  <td className="py-1 pr-3">{channel.order_count}</td>
                  {moneyCells(channel).map((value, index) => (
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
      <Panel title="Pembayaran per metode">
        <Table head={['Metode', 'Harapan', 'Dihitung', 'Selisih', 'Pencairan']}>
          {data.payments_by_method.map((method) => (
            <tr key={method.method} className="border-t border-white/5" data-testid={`kopi-report-method-${method.method}`}>
              <td className="py-1 pr-3 text-white">{labelOf(PAYMENT_METHOD_LABELS, method.method)}</td>
              <td className="py-1 pr-3">{formatValue(method.expected)}</td>
              <td className="py-1 pr-3">{formatValue(method.counted)}</td>
              <td className="py-1 pr-3">{method.method === 'MARKETPLACE' ? '—' : differenceText(method.difference)}</td>
              <td className="py-1 pr-3">{payoutText(method)}</td>
            </tr>
          ))}
        </Table>
      </Panel>
      <div className="grid gap-6 lg:grid-cols-2">
        <Panel title="Kas laci">
          {data.cash_movements.length === 0 ? (
            <EmptyState>Tidak ada entri kas laci.</EmptyState>
          ) : (
            <ul className="space-y-1 text-sm">
              {data.cash_movements.map((movement) => (
                <li key={movement.id} className={movement.status === 'DIBALIK' ? 'text-slate-500 line-through' : undefined}>
                  {`${CASH_KIND_LABELS[movement.kind]} · ${formatValue(movement.amount)} · ${visibleText(movement.reason)} · ${labelOf(CASH_STATUS_LABELS, movement.status)}`}
                </li>
              ))}
            </ul>
          )}
          <Truncated data={data} list="cash_movements" />
        </Panel>
        <Panel title="Belum lunas">
          {data.unpaid_orders.length === 0 ? (
            <EmptyState>Semua pesanan hari ini lunas.</EmptyState>
          ) : (
            <ul className="space-y-1 text-sm" data-testid="kopi-report-unpaid">
              {data.unpaid_orders.map((order) => (
                <li key={order.order_id}>
                  <Link href={`/kopi/orders/${order.order_id}`} className="text-violet-300 hover:text-violet-200">
                    {order.number ?? order.order_id}
                  </Link>
                  {` · ${formatValue(order.total)} · diterima ${formatValue(order.received)}${order.pay_later ? ' · bayar nanti' : ''}`}
                </li>
              ))}
            </ul>
          )}
          <Truncated data={data} list="unpaid_orders" />
        </Panel>
        <Panel title="Refund selesai">
          {data.refunds_completed.length === 0 ? (
            <EmptyState>Tidak ada refund.</EmptyState>
          ) : (
            <ul className="space-y-1 text-sm" data-testid="kopi-report-refunds">
              {data.refunds_completed.map((refund, index) => (
                <li key={`${refund.order_id}-${index}`}>
                  {`${refund.order_number ?? refund.order_id} · ${labelOf(PAYMENT_METHOD_LABELS, refund.method)} · ${formatValue(refund.amount)} · ${visibleText(refund.reason)}`}
                </li>
              ))}
            </ul>
          )}
          <Truncated data={data} list="refunds_completed" />
        </Panel>
        <Panel title="Pemborosan dan selisih opname">
          <ul className="space-y-1 text-sm" data-testid="kopi-report-waste">
            {data.waste.map((entry, index) => (
              <li key={`waste-${index}`}>
                {`${WASTE_SOURCES[entry.source]} · ${visibleText(entry.item_name)} · ${formatQuantity(entry.quantity, labelOf(BASE_UNIT_LABELS, entry.base_unit))} · ${formatValue(entry.value)}`}
              </li>
            ))}
            {data.waste.length === 0 ? <li className="text-slate-400">Tidak ada pemborosan.</li> : null}
          </ul>
          <Truncated data={data} list="waste" />
          <ul className="mt-2 space-y-1 text-sm" data-testid="kopi-report-adjustments">
            {data.adjustments.map((entry, index) => (
              <li key={`adjustment-${index}`}>
                {`Opname · ${visibleText(entry.item_name)} · ${formatQuantity(entry.quantity, labelOf(BASE_UNIT_LABELS, entry.base_unit))} · ${formatValue(entry.value)}`}
              </li>
            ))}
          </ul>
          <Truncated data={data} list="adjustments" />
        </Panel>
      </div>
      <Panel title="Stok saat ini">
        <p className="mb-2 text-xs text-slate-400">Posisi stok sekarang, bukan pada tanggal laporan.</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <h3 className="mb-1 text-sm font-medium text-white">Menipis</h3>
            <StockLevels levels={data.current_stock.low_stock} testId="kopi-report-low-stock" empty="Tidak ada stok menipis." />
          </div>
          <div>
            <h3 className="mb-1 text-sm font-medium text-white">Minus</h3>
            <StockLevels levels={data.current_stock.negative_stock} testId="kopi-report-negative-stock" empty="Tidak ada stok minus." />
          </div>
        </div>
        <Truncated data={data} list="current_stock" />
      </Panel>
    </div>
  );
}
