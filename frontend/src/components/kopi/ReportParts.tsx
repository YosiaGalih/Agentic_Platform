import type { ReactNode } from 'react';

import { formatValue, GROSS_PROFIT_NOTE, REPORT_STATUS_LABELS, REPORT_STATUS_TONES } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiReportFigures, KopiReportProduct, KopiReportStatus, KopiReportSummary } from '@/lib/types';

import { Chip, EmptyState } from '../ui';

export function StatusChip({ status, testId }: { status: KopiReportStatus; testId?: string }) {
  return (
    <span data-testid={testId}>
      <Chip tone={REPORT_STATUS_TONES[status]}>{REPORT_STATUS_LABELS[status]}</Chip>
    </span>
  );
}

/** The note that goes with every gross profit figure: it is not net profit. */
export function GrossProfitNote() {
  return <p className="mt-2 text-xs text-slate-400">{GROSS_PROFIT_NOTE}</p>;
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-slate-400">{term}</dt>
      <dd className="text-base font-semibold text-white">{children}</dd>
    </div>
  );
}

/** The sales of a day or period; every figure is the API's. */
export function SummaryFacts({ summary }: { summary: KopiReportSummary }) {
  return (
    <div data-testid="kopi-report-summary">
      <dl className="grid gap-3 sm:grid-cols-4">
        <Fact term="Pesanan">{summary.order_count}</Fact>
        <Fact term="Penjualan kotor">{formatValue(summary.gross)}</Fact>
        <Fact term="Promo">{formatValue(summary.promo)}</Fact>
        <Fact term="Diskon">{formatValue(summary.discount)}</Fact>
        <Fact term="Penjualan bersih">{formatValue(summary.net)}</Fact>
        <Fact term="Potongan platform">{formatValue(summary.platform_fee)}</Fact>
        <Fact term="HPP">{formatValue(summary.hpp)}</Fact>
        <Fact term="Laba kotor">{formatValue(summary.gross_profit)}</Fact>
      </dl>
      <GrossProfitNote />
    </div>
  );
}

export function Table({ head, children, testId }: { head: string[]; children: ReactNode; testId?: string }) {
  return (
    <div className="overflow-x-auto" data-testid={testId}>
      <table className="w-full text-sm">
        <thead className="text-left text-xs uppercase tracking-wide text-slate-400">
          <tr>
            {head.map((label) => (
              <th key={label} className="py-1 pr-3">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

/** Bersih, potongan platform, HPP and laba kotor of a row, in whole rupiah. */
export function moneyCells(figures: KopiReportFigures) {
  return [formatValue(figures.net), formatValue(figures.platform_fee), formatValue(figures.hpp), formatValue(figures.gross_profit)];
}

/** Sales by product: the name the order line kept, so a renamed product reports under the name it sold with. */
export function ProductTable({ products }: { products: KopiReportProduct[] }) {
  if (products.length === 0) {
    return <EmptyState>Belum ada penjualan.</EmptyState>;
  }
  return (
    <>
      <Table head={['Produk', 'Jumlah', 'Bersih', 'Potongan platform', 'HPP', 'Laba kotor']}>
        {products.map((product) => (
          <tr key={`${product.product_code}-${product.product_name}`} className="border-t border-white/5">
            <td className="py-1 pr-3 text-white">{visibleText(product.product_name)}</td>
            <td className="py-1 pr-3">{product.quantity}</td>
            {moneyCells(product).map((value, index) => (
              <td key={index} className="py-1 pr-3">
                {value}
              </td>
            ))}
          </tr>
        ))}
      </Table>
      <GrossProfitNote />
    </>
  );
}
