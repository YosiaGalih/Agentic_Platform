import type { Metadata } from 'next';

import { StockOverview } from '@/components/stock/StockOverview';

export const metadata: Metadata = { title: 'Stock Video Business — KOPI BUKA TUTUP' };

export default function StockPage() {
  return <StockOverview />;
}
