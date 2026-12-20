import type { Metadata } from 'next';

import { PerformanceReport } from '@/components/stock/PerformanceReport';

export const metadata: Metadata = { title: 'Laporan performa — KOPI BUKA TUTUP' };

// Posted royalties of the reader's STOCK_VIDEO units; the API computes every sum and authorizes every request.
export default function StockReportsPage() {
  return <PerformanceReport />;
}
